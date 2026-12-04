"""Lớp services của `optimization` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Story 5.2 phần A: khung job tối ưu và luật dự phòng. Mỗi thao tác ghi có một hàm lõi
(`..._core`: `require_transaction()` ở đầu, không tự mở transaction; service điều phối
như `operations` gọi) và một vỏ `@entrypoint` mỏng cùng tên (worker, lệnh `manage.py`,
API của Epic 7 gọi).

Job (`OptimizationJob`, luật ở `rules/job.py`):
- `create_job_core`: mã `J-…`, `NEW`, payload là ảnh chụp bãi theo hợp đồng EXT/V1 mục
  3.4 (`rules/snapshot.py`), `created_at` là giờ CSDL, hạn = tạo + setting
  `MIS_JOB_DEADLINE_*_SECONDS` theo loại.
- `claim_job_core`, `submit_result_core`, `fail_job_core`, `expire_job_core`: khóa dòng
  job `FOR UPDATE`, đọc giờ CSDL (`statement_timestamp()`) ngay sau khi có khóa, hỏi
  `rules.job` trạng thái mới rồi ghi. Muộn thì job thành `EXPIRED` và `JobState.late`
  là True (ghi thành công, không ném lỗi, để trạng thái `EXPIRED` được lưu). Từ chối
  là `DomainError`, không ghi gì: job không có `NOT_FOUND`; sai token
  `JOB_TOKEN_INVALID`; job đã `EXPIRED` `JOB_EXPIRED`; còn lại `INVALID_TRANSITION`.
- `expire_overdue_jobs_core`: mọi job `NEW`/`CLAIMED` quá hạn theo giờ CSDL thành
  `EXPIRED` (`FOR UPDATE SKIP LOCKED`, cho vòng của `worker-realtime` ở phần B).
  Lưu nội dung kết quả của bộ tối ưu là việc của Epic 7.

Gợi ý vị trí (`PlacementSuggestion`):
- `record_suggestion_core`: ghi một gợi ý (`MIP` cần job, `MANUAL` không job,
  `FALLBACK` mang `FALLBACK_VERSION`).
- `suggest_fallback_core`: đọc bãi dự kiến cả bãi (`yard.services.projected_yard()`,
  không khóa), gọi luật dự phòng (`rules/fallback.py`), ghi một gợi ý `FALLBACK`; không
  còn ô thì None, không ghi gì. Gợi ý không giữ ô: giữ ô (`yard.reserve`, phần B) kiểm
  lại HC trong khóa block.

Thứ tự khóa (`common/locks.py`, bước 1d): dòng OptimizationJob sau dòng WorkOrder,
trước khóa block. Các hàm ở đây chỉ khóa dòng job, không khóa block.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.db.models import DateTimeField
from django.db.models import Func

from mis.catalog import services as catalog_services
from mis.common.codes import CodePrefix
from mis.common.codes import next_code
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers import services as containers_services
from mis.optimization.models import SUGGESTION_SLOT
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules import fallback as fallback_rules
from mis.optimization.rules import job as job_rules
from mis.optimization.rules import snapshot as snapshot_rules
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import Refusal
from mis.optimization.rules.job import SubjectKind
from mis.optimization.rules.job import SuggestionSource
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from mis.common.rules.slot import Slot


@dataclass(frozen=True, slots=True)
class JobState:
    """Trạng thái một job sau thao tác. `late`: thao tác vừa rồi xét lúc đã quá hạn
    (job thành `EXPIRED`). `claim_token` chỉ có khi job `CLAIMED`."""

    id: int
    code: str
    kind: JobKind
    subject_kind: SubjectKind
    subject_id: int
    status: JobStatus
    created_at: datetime
    deadline_at: datetime
    claim_token: UUID | None
    lease_until: datetime | None
    late: bool = False


@dataclass(frozen=True, slots=True)
class Suggestion:
    """Một gợi ý vị trí đã ghi."""

    id: int
    container_id: int
    slot: Slot
    source: SuggestionSource
    fallback_version: int | None
    job_id: int | None


def _db_now() -> datetime:
    """Giờ CSDL lúc câu lệnh chạy (`statement_timestamp()`): gọi sau khi đã có khóa
    dòng thì là giờ trong khóa (khác `now()`, giờ bắt đầu transaction)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT statement_timestamp()")
        (now,) = cursor.fetchone()
    return now


def _state(job: OptimizationJob, *, late: bool = False) -> JobState:
    return JobState(
        id=job.pk,
        code=job.code,
        kind=JobKind(job.kind),
        subject_kind=SubjectKind(job.subject_kind),
        subject_id=job.subject_id,
        status=JobStatus(job.status),
        created_at=job.created_at,
        deadline_at=job.deadline_at,
        claim_token=job.claim_token,
        lease_until=job.lease_until,
        late=late,
    )


def _deadline(kind: JobKind) -> timedelta:
    return timedelta(
        seconds=job_rules.deadline_seconds(
            kind,
            single=settings.MIS_JOB_DEADLINE_SINGLE_SECONDS,
            reshuffle=settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS,
            vessel_batch=settings.MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS,
        ),
    )


# ---------------------------------------------------------------------------
# Tạo job.
# ---------------------------------------------------------------------------


def build_payload(container_ids: Sequence[int], taken_at: datetime) -> dict:
    """Payload của job cho các container cần xếp (thứ tự giữ nguyên), trên bãi dự
    kiến cả bãi lúc này. Chỉ đọc, không khóa: bốn câu SQL của `projected_yard` và dữ
    kiện container, thêm một câu cho số container và chuyến tàu. Lượt không có:
    `NOT_FOUND`."""
    facts = containers_services.hc_facts_for(container_ids)
    if any(container_id not in facts for container_id in container_ids):
        raise DomainError(ErrorCode.NOT_FOUND)
    place = [facts[container_id] for container_id in container_ids]
    projection = yard_services.projected_yard()
    included = set(snapshot_rules.relevant_block_codes(projection, place))
    claim_ids = {
        claim.container.container_id
        for slot, claim in projection.claims.items()
        if slot.block_code in included
    }
    shipping = containers_services.shipping_facts_for({*container_ids, *claim_ids})
    return snapshot_rules.build_payload(
        projection,
        place=place,
        shipping=shipping,
        taken_at=taken_at,
    )


def create_job_core(
    kind: JobKind,
    subject_kind: SubjectKind,
    subject_id: int,
    container_ids: Sequence[int],
) -> JobState:
    """Tạo job `NEW` cho chủ thể, hỏi ô cho `container_ids` (hàm lõi).

    Loại job không đi được với loại chủ thể (`rules.job.subject_problem`) là ValueError
    (lỗi của service gọi). Bãi dự kiến đọc không khóa: payload là ảnh chụp, kết quả
    của bộ tối ưu luôn được kiểm lại trên bãi lúc áp dụng.
    """
    require_transaction()
    kind = JobKind(kind)
    subject_kind = SubjectKind(subject_kind)
    if (problem := job_rules.subject_problem(kind, subject_kind)) is not None:
        raise ValueError(problem)
    if not container_ids:
        msg = "Job phải có ít nhất một container cần xếp."
        raise ValueError(msg)
    now = _db_now()
    payload = build_payload(list(container_ids), now)
    job = OptimizationJob.objects.create(
        code=next_code(CodePrefix.J),
        kind=kind.value,
        subject_kind=subject_kind.value,
        subject_id=subject_id,
        status=JobStatus.NEW.value,
        payload=payload,
        created_at=now,
        deadline_at=now + _deadline(kind),
    )
    return _state(job)


@entrypoint
def create_job(
    kind: JobKind,
    subject_kind: SubjectKind,
    subject_id: int,
    container_ids: Sequence[int],
) -> JobState:
    return create_job_core(kind, subject_kind, subject_id, container_ids)


# ---------------------------------------------------------------------------
# Vòng đời job.
# ---------------------------------------------------------------------------


def _lock_job(job_id: int) -> OptimizationJob:
    job = OptimizationJob.objects.select_for_update().filter(pk=job_id).first()
    if job is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return job


def _refusal_error(job: OptimizationJob, refusal: Refusal) -> DomainError:
    if refusal is Refusal.TOKEN_INVALID:
        return DomainError(ErrorCode.JOB_TOKEN_INVALID)
    if refusal is Refusal.FINISHED and job.status == JobStatus.EXPIRED:
        return DomainError(ErrorCode.JOB_EXPIRED)
    return DomainError(ErrorCode.INVALID_TRANSITION)


def _apply(
    job: OptimizationJob,
    decision: job_rules.Decision,
    **changes: object,
) -> JobState:
    """Ghi trạng thái mới của `decision` (từ chối thì `DomainError`, không ghi gì)."""
    if decision.refusal is not None:
        raise _refusal_error(job, decision.refusal)
    assert decision.status is not None
    job.status = decision.status.value
    for name, value in changes.items():
        setattr(job, name, value)
    job.save(update_fields=["status", *changes])
    return _state(job, late=decision.late)


def claim_job_core(job_id: int) -> JobState:
    """Bộ tối ưu nhận job (hàm lõi): `NEW` còn hạn thành `CLAIMED` với `claim_token`
    mới, giữ job (`lease_until`) tới hạn của job; `NEW` đã quá hạn thành `EXPIRED`
    (`late`), không cấp token."""
    require_transaction()
    job = _lock_job(job_id)
    now = _db_now()
    decision = job_rules.claim_decision(
        JobStatus(job.status),
        now=now,
        deadline_at=job.deadline_at,
    )
    if decision.status is JobStatus.CLAIMED:
        return _apply(
            job,
            decision,
            claim_token=uuid4(),
            claimed_at=now,
            lease_until=job.deadline_at,
        )
    return _apply(job, decision)


@entrypoint
def claim_job(job_id: int) -> JobState:
    return claim_job_core(job_id)


def _token_matches(job: OptimizationJob, token: UUID | str) -> bool:
    if job.claim_token is None:
        return False
    try:
        return UUID(str(token)) == job.claim_token
    except ValueError:
        return False


def submit_result_core(job_id: int, claim_token: UUID | str) -> JobState:
    """Bộ tối ưu nộp kết quả (hàm lõi): job `CLAIMED`, đúng token. Đúng hạn
    `SUCCEEDED`; quá hạn theo giờ CSDL thì `EXPIRED` và `late` (kết quả không dùng)."""
    require_transaction()
    job = _lock_job(job_id)
    decision = job_rules.submit_decision(
        JobStatus(job.status),
        token_matches=_token_matches(job, claim_token),
        now=_db_now(),
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision)


@entrypoint
def submit_result(job_id: int, claim_token: UUID | str) -> JobState:
    return submit_result_core(job_id, claim_token)


def fail_job_core(job_id: int, claim_token: UUID | str) -> JobState:
    """Bộ tối ưu báo không giải được (hàm lõi): job `CLAIMED`, đúng token. Đúng hạn
    `FAILED` (dùng luật dự phòng ngay); quá hạn thì `EXPIRED` và `late`."""
    require_transaction()
    job = _lock_job(job_id)
    decision = job_rules.fail_decision(
        JobStatus(job.status),
        token_matches=_token_matches(job, claim_token),
        now=_db_now(),
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision)


@entrypoint
def fail_job(job_id: int, claim_token: UUID | str) -> JobState:
    return fail_job_core(job_id, claim_token)


def expire_job_core(job_id: int) -> JobState:
    """Đánh dấu một job hết hạn (hàm lõi): `NEW`/`CLAIMED` đã quá hạn theo giờ CSDL
    thành `EXPIRED`. Chưa tới hạn hoặc đã ở trạng thái cuối: `DomainError`."""
    require_transaction()
    job = _lock_job(job_id)
    decision = job_rules.expire_decision(
        JobStatus(job.status),
        now=_db_now(),
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision)


@entrypoint
def expire_job(job_id: int) -> JobState:
    return expire_job_core(job_id)


def expire_overdue_jobs_core() -> list[JobState]:
    """Mọi job `NEW`/`CLAIMED` đã quá hạn theo giờ CSDL thành `EXPIRED` (hàm lõi). Job
    đang bị transaction khác khóa thì để lần sau (`SKIP LOCKED`), không chờ."""
    require_transaction()
    overdue = list(
        OptimizationJob.objects.select_for_update(skip_locked=True)
        .filter(
            status__in=[status.value for status in job_rules.OPEN_STATUSES],
            # Cùng đồng hồ với `_db_now()` dùng để quyết định bên dưới.
            deadline_at__lt=Func(
                function="statement_timestamp",
                output_field=DateTimeField(),
            ),
        )
        .order_by("id"),
    )
    if not overdue:
        return []
    now = _db_now()
    states = []
    for job in overdue:
        decision = job_rules.expire_decision(
            JobStatus(job.status),
            now=now,
            deadline_at=job.deadline_at,
        )
        if decision.refused:
            continue
        states.append(_apply(job, decision))
    return states


@entrypoint
def expire_overdue_jobs() -> list[JobState]:
    return expire_overdue_jobs_core()


def get_job(job_id: int) -> JobState:
    """Trạng thái hiện tại của một job, không khóa. Không có: `NOT_FOUND`."""
    job = OptimizationJob.objects.filter(pk=job_id).first()
    if job is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _state(job)


# ---------------------------------------------------------------------------
# Gợi ý vị trí.
# ---------------------------------------------------------------------------


def record_suggestion_core(
    container_id: int,
    slot: Slot,
    source: SuggestionSource,
    *,
    job_id: int | None = None,
) -> Suggestion:
    """Ghi một gợi ý vị trí (hàm lõi). `MIP` phải có job, `MANUAL` không có job;
    `FALLBACK` mang `FALLBACK_VERSION` hiện hành. Sai các luật đó, hoặc block của ô
    không có, là ValueError (lỗi của service gọi). Không kiểm HC: bên gọi đã kiểm."""
    require_transaction()
    source = SuggestionSource(source)
    if source is SuggestionSource.MIP and job_id is None:
        msg = "Gợi ý MIP phải gắn với một job."
        raise ValueError(msg)
    if source is SuggestionSource.MANUAL and job_id is not None:
        msg = "Gợi ý gán tay không gắn với job."
        raise ValueError(msg)
    block_id = catalog_services.find_block_id(slot.block_code)
    if block_id is None:
        msg = f"Block {slot.block_code} không có trong bãi."
        raise ValueError(msg)
    version = (
        fallback_rules.FALLBACK_VERSION if source is SuggestionSource.FALLBACK else None
    )
    row = PlacementSuggestion.objects.create(
        job_id=job_id,
        container_id=container_id,
        block_id=block_id,
        **SUGGESTION_SLOT.values(slot),
        source=source.value,
        fallback_version=version,
    )
    return Suggestion(
        id=row.pk,
        container_id=container_id,
        slot=slot,
        source=source,
        fallback_version=version,
        job_id=job_id,
    )


@entrypoint
def record_suggestion(
    container_id: int,
    slot: Slot,
    source: SuggestionSource,
    *,
    job_id: int | None = None,
) -> Suggestion:
    return record_suggestion_core(container_id, slot, source, job_id=job_id)


def fallback_slot(container_id: int) -> Slot | None:
    """Ô dự phòng cho một lượt trên bãi dự kiến cả bãi lúc này (luật
    `rules.fallback.suggest_slot`), None khi không còn ô. Chỉ đọc, không khóa, không
    ghi. Lượt không có: `NOT_FOUND`."""
    facts = containers_services.hc_facts_for([container_id]).get(container_id)
    if facts is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    projection = yard_services.projected_yard()
    codes = set(fallback_rules.fallback_block_codes(projection, facts))
    claim_ids = {
        claim.container.container_id
        for slot, claim in projection.claims.items()
        if slot.block_code in codes
    }
    visits = containers_services.vessel_visit_ids({container_id, *claim_ids})
    return fallback_rules.suggest_slot(
        projection,
        facts,
        vessel_visit_id=visits.get(container_id),
        vessel_visits=visits,
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )


def suggest_fallback_core(
    container_id: int,
    *,
    job_id: int | None = None,
) -> Suggestion | None:
    """Gợi ý dự phòng cho một lượt (hàm lõi): tính ô bằng luật dự phòng và ghi một
    PlacementSuggestion `FALLBACK` (gắn `job_id` nếu có). Không còn ô: None, không ghi
    gì. Lượt không có: `NOT_FOUND`."""
    require_transaction()
    slot = fallback_slot(container_id)
    if slot is None:
        return None
    return record_suggestion_core(
        container_id,
        slot,
        SuggestionSource.FALLBACK,
        job_id=job_id,
    )


@entrypoint
def suggest_fallback(
    container_id: int,
    *,
    job_id: int | None = None,
) -> Suggestion | None:
    return suggest_fallback_core(container_id, job_id=job_id)
