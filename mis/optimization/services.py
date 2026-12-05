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
- `FallbackBatch` (story 6.2 phần A): gợi ý dự phòng cộng dồn cho một lô container theo
  thứ tự, bãi dự kiến đọc một lần (job `VESSEL_BATCH` của kế hoạch tàu).

Áp dụng job (story 5.2 phần B; vòng `worker-realtime` ở `realtime.py`, service điều
phối theo `subject_kind` gọi các hàm khóa và ghi):
- `lease_for_apply_core`: nhận quyền áp dụng (`apply_lease_until`) cho một lô job đã ở
  trạng thái cuối, chưa áp dụng (`FOR UPDATE SKIP LOCKED`, theo id tăng).
- `lock_for_apply`: khóa dòng job trong transaction áp dụng; None khi job đã áp dụng.
- `mark_applied`: ghi `applied_at` (giờ CSDL), `apply_result`, xóa `apply_lease_until`
  trong chính transaction áp dụng. Lần áp dụng lỗi thì rollback cả hai; job được áp
  dụng lại khi quyền áp dụng hết hạn.
- `find_suggestion`, `jobs_needing_fallback`: truy vấn đọc cho áp dụng và cho bước tính
  sẵn gợi ý dự phòng.

Thứ tự khóa (`common/locks.py`, bước 1d): dòng OptimizationJob sau dòng WorkOrder,
trước khóa block. Các hàm ở đây chỉ khóa dòng job, không khóa block.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any
from uuid import UUID
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.db.models import DateTimeField
from django.db.models import Exists
from django.db.models import Func
from django.db.models import OuterRef
from django.db.models import Q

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
    from collections.abc import Iterable
    from collections.abc import Mapping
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
    # Lúc job được áp dụng (story 5.6: yêu cầu chuỗi đảo chuyển giữ job chưa áp dụng);
    # None khi chưa.
    applied_at: datetime | None = None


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


def _statement_now() -> Func:
    """`statement_timestamp()` trong một bộ lọc: cùng đồng hồ với `_db_now()`."""
    return Func(function="statement_timestamp", output_field=DateTimeField())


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
        applied_at=job.applied_at,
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


def build_payload(
    container_ids: Sequence[int],
    taken_at: datetime,
    retrieve_id: int | None = None,
    *,
    exclude_holder_order_ids: Sequence[int] = (),
) -> dict:
    """Payload của job cho các container cần xếp (thứ tự giữ nguyên), trên bãi dự
    kiến cả bãi lúc này. `retrieve_id` (job `RESHUFFLE`, story 5.6): container cần lấy,
    thêm `request.retrieve` và chỉ đưa block của nó vào `snapshot.blocks`. Chỉ đọc,
    không khóa: bốn câu SQL của `projected_yard` và dữ kiện container, thêm một câu cho
    số container và chuyến tàu. Lượt không có: `NOT_FOUND`.

    `exclude_holder_order_ids` (story 6.6 phần A, job của kế hoạch thay thế): bãi dự
    kiến bỏ claim `RESERVED` của các lệnh này (`yard.projected_yard`)."""
    wanted = [*container_ids, *([] if retrieve_id is None else [retrieve_id])]
    facts = containers_services.hc_facts_for(wanted)
    if any(container_id not in facts for container_id in wanted):
        raise DomainError(ErrorCode.NOT_FOUND)
    place = [facts[container_id] for container_id in container_ids]
    retrieve = None if retrieve_id is None else facts[retrieve_id]
    projection = yard_services.projected_yard(
        exclude_holder_order_ids=exclude_holder_order_ids,
    )
    included = set(snapshot_rules.payload_block_codes(projection, place, retrieve))
    claim_ids = {
        claim.container.container_id
        for slot, claim in projection.claims.items()
        if slot.block_code in included
    }
    shipping = containers_services.shipping_facts_for({*wanted, *claim_ids})
    return snapshot_rules.build_payload(
        projection,
        place=place,
        shipping=shipping,
        taken_at=taken_at,
        retrieve=retrieve,
    )


def create_job_core(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    kind: JobKind,
    subject_kind: SubjectKind,
    subject_id: int,
    container_ids: Sequence[int],
    *,
    retrieve_id: int | None = None,
    exclude_holder_order_ids: Sequence[int] = (),
) -> JobState:
    """Tạo job `NEW` cho chủ thể, hỏi ô cho `container_ids` (hàm lõi).

    Job `RESHUFFLE` của chuỗi đảo chuyển (story 5.6) truyền `retrieve_id` (container cần
    lấy; `container_ids` là các container phía trên, từ trên xuống). Loại job không đi
    được với loại chủ thể (`rules.job.subject_problem`), hay `retrieve_id` với loại khác
    `RESHUFFLE`, là ValueError (lỗi của service gọi). Bãi dự kiến đọc không khóa:
    payload là ảnh chụp, kết quả của bộ tối ưu luôn được kiểm lại trên bãi lúc áp dụng.
    `exclude_holder_order_ids` (story 6.6 phần A): payload bỏ claim `RESERVED` của các
    lệnh này (`build_payload`).
    """
    require_transaction()
    kind = JobKind(kind)
    subject_kind = SubjectKind(subject_kind)
    if (problem := job_rules.subject_problem(kind, subject_kind)) is not None:
        raise ValueError(problem)
    if not container_ids:
        msg = "Job phải có ít nhất một container cần xếp."
        raise ValueError(msg)
    if retrieve_id is not None and kind is not JobKind.RESHUFFLE:
        msg = f"Chỉ job RESHUFFLE có container cần lấy, không phải job {kind}."
        raise ValueError(msg)
    now = _db_now()
    payload = build_payload(
        list(container_ids),
        now,
        retrieve_id,
        exclude_holder_order_ids=exclude_holder_order_ids,
    )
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
    *,
    retrieve_id: int | None = None,
) -> JobState:
    return create_job_core(
        kind,
        subject_kind,
        subject_id,
        container_ids,
        retrieve_id=retrieve_id,
    )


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
            deadline_at__lt=_statement_now(),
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
    job = find_job(job_id)
    if job is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return job


def find_job(job_id: int) -> JobState | None:
    """Trạng thái hiện tại của một job, không khóa, không nạp payload; None khi không
    có."""
    job = OptimizationJob.objects.filter(pk=job_id).defer("payload").first()
    return None if job is None else _state(job)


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


class FallbackBatch:
    """Gợi ý dự phòng cộng dồn cho một lô container theo thứ tự (story 6.2 phần A: áp
    dụng job `VESSEL_BATCH` của kế hoạch tàu; `operations` điều phối).

    Đọc bãi dự kiến cả bãi (`yard.services.projected_yard()`, không khóa) một lần lúc
    tạo, cùng dữ kiện HC của các container của lô và chuyến tàu của mọi container có
    claim. Rồi với từng container:
    - `suggest(container_id)`: ô của luật dự phòng (`rules.fallback.suggest_slot`) trên
      bãi trong bộ nhớ, ghi một PlacementSuggestion `FALLBACK` gắn job như
      `suggest_fallback_core` (hàm lõi: trong transaction). Không còn ô: None, không ghi
      gì. Container không thuộc lô: `NOT_FOUND`;
    - `accept(container_id, slot)`: ô đã giữ được (dự phòng hay MIP) cộng vào bãi trong
      bộ nhớ (`rules.fallback.reserve_in`), để container sau thấy ô của container trước.
      Ô đã có claim trong bộ nhớ, hay nằm ngoài bố cục đã đọc (bãi đã cũ), thì đọc lại
      cả bãi;
    - `refresh()`: đọc lại cả bãi (gồm các claim chính transaction vừa ghi), dùng khi ô
      dự phòng bị từ chối lúc giữ trong khóa.
    Bãi trong bộ nhớ chỉ để chọn ứng viên: `yard.reserve` vẫn kiểm HC trong khóa block.
    Không đọc lại cả bãi cho từng container (O(N lần cả bãi) dễ vượt quyền áp dụng)."""

    def __init__(self, container_ids: Iterable[int], *, job_id: int | None) -> None:
        self._ids = tuple(dict.fromkeys(container_ids))
        self._job_id = job_id
        self._facts = containers_services.hc_facts_for(self._ids)
        self._load()

    def _load(self) -> None:
        self._projection = yard_services.projected_yard()
        claim_ids = {
            claim.container.container_id for claim in self._projection.claims.values()
        }
        self._visits = containers_services.vessel_visit_ids({*self._ids, *claim_ids})

    def suggest(self, container_id: int) -> Suggestion | None:
        require_transaction()
        facts = self._facts.get(container_id)
        if facts is None:
            raise DomainError(ErrorCode.NOT_FOUND)
        slot = fallback_rules.suggest_slot(
            self._projection,
            facts,
            vessel_visit_id=self._visits.get(container_id),
            vessel_visits=self._visits,
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        if slot is None:
            return None
        return record_suggestion_core(
            container_id,
            slot,
            SuggestionSource.FALLBACK,
            job_id=self._job_id,
        )

    def accept(self, container_id: int, slot: Slot) -> None:
        facts = self._facts.get(container_id)
        if facts is None:
            raise DomainError(ErrorCode.NOT_FOUND)
        if slot in self._projection.claims:
            self._load()
            return
        try:
            self._projection = fallback_rules.reserve_in(self._projection, facts, slot)
        except ValueError:
            # Bãi trong bộ nhớ đã cũ (ô ngoài bố cục đã đọc): đọc lại, gồm ô vừa giữ.
            self._load()

    def refresh(self) -> None:
        self._load()


def _suggestion(row: PlacementSuggestion) -> Suggestion:
    block = catalog_services.block_snapshots([row.block_id])[row.block_id]
    slot = SUGGESTION_SLOT.to_slot(row, block.code)
    assert slot is not None
    return Suggestion(
        id=row.pk,
        container_id=row.container_id,
        slot=slot,
        source=SuggestionSource(row.source),
        fallback_version=row.fallback_version,
        job_id=row.job_id,
    )


def find_suggestion(
    job_id: int,
    container_id: int,
    source: SuggestionSource,
) -> Suggestion | None:
    """Gợi ý mới nhất của job cho container theo nguồn; None khi chưa có. Chỉ đọc."""
    row = (
        PlacementSuggestion.objects.filter(
            job_id=job_id,
            container_id=container_id,
            source=SuggestionSource(source).value,
        )
        .order_by("-pk")
        .first()
    )
    return None if row is None else _suggestion(row)


# ---------------------------------------------------------------------------
# Áp dụng job (story 5.2 phần B): truy vấn của vòng `worker-realtime`, quyền áp dụng,
# khóa áp dụng, đánh dấu đã áp dụng.
# ---------------------------------------------------------------------------


def _kind_values(subject_kinds: Iterable[SubjectKind]) -> list[str]:
    return sorted({SubjectKind(kind).value for kind in subject_kinds})


def jobs_needing_fallback(subject_kinds: Iterable[SubjectKind]) -> list[JobState]:
    """Job `SINGLE` còn mở (`NEW`/`CLAIMED`) của các loại chủ thể `subject_kinds`, chưa
    có gợi ý `FALLBACK` nào, theo id tăng: bước tính sẵn của vòng `worker-realtime`.
    Chỉ đọc, không khóa."""
    kinds = _kind_values(subject_kinds)
    if not kinds:
        return []
    has_fallback = PlacementSuggestion.objects.filter(
        job=OuterRef("pk"),
        source=SuggestionSource.FALLBACK.value,
    )
    jobs = (
        OptimizationJob.objects.filter(
            kind=JobKind.SINGLE.value,
            status__in=[status.value for status in job_rules.OPEN_STATUSES],
            subject_kind__in=kinds,
        )
        .exclude(Exists(has_fallback))
        .defer("payload")
        .order_by("id")
    )
    return [_state(job) for job in jobs]


def lease_for_apply_core(
    subject_kinds: Sequence[SubjectKind],
    limit: int,
) -> list[JobState]:
    """Nhận quyền áp dụng tối đa `limit` job (hàm lõi; vòng `worker-realtime`).

    Job được nhận: ở trạng thái cuối, `applied_at` rỗng, chủ thể thuộc `subject_kinds`,
    `apply_lease_until` rỗng hoặc đã qua theo giờ CSDL. Theo id tăng; job đang bị
    transaction khác khóa thì để lần sau (`SKIP LOCKED`, không chờ). Đặt
    `apply_lease_until` = giờ CSDL + `MIS_JOB_APPLY_LEASE_SECONDS`, nên tiến trình khác
    không nhận lại job đó tới khi hết hạn (lần áp dụng lỗi thì được thử lại sau đó).
    Quyền áp dụng không thay khóa: lần áp dụng vẫn khóa job (`lock_for_apply`) và kiểm
    lại `applied_at` trong khóa."""
    require_transaction()
    kinds = _kind_values(subject_kinds)
    if not kinds or limit <= 0:
        return []
    rows = list(
        OptimizationJob.objects.select_for_update(skip_locked=True)
        .filter(
            status__in=[status.value for status in job_rules.TERMINAL_STATUSES],
            applied_at__isnull=True,
            subject_kind__in=kinds,
        )
        .filter(
            Q(apply_lease_until__isnull=True)
            | Q(apply_lease_until__lt=_statement_now()),
        )
        .defer("payload")
        .order_by("id")[:limit],
    )
    if not rows:
        return []
    until = _db_now() + timedelta(seconds=settings.MIS_JOB_APPLY_LEASE_SECONDS)
    OptimizationJob.objects.filter(pk__in=[row.pk for row in rows]).update(
        apply_lease_until=until,
    )
    return [_state(row) for row in rows]


@entrypoint
def lease_for_apply(
    subject_kinds: Sequence[SubjectKind],
    limit: int,
) -> list[JobState]:
    return lease_for_apply_core(subject_kinds, limit)


def lock_for_apply(job_id: int) -> JobState | None:
    """Khóa dòng job `FOR UPDATE` cho lần áp dụng (hàm lõi; service áp dụng gọi sau khi
    khóa dòng chủ thể). Job đã áp dụng (`applied_at` có) thì None: bên gọi dừng, không
    ghi gì. Job chưa ở trạng thái cuối là ValueError (lỗi của bên gọi). Job không có:
    `NOT_FOUND`."""
    require_transaction()
    job = _lock_job(job_id)
    if job.applied_at is not None:
        return None
    if JobStatus(job.status) not in job_rules.TERMINAL_STATUSES:
        msg = f"Job {job.code} đang {job.status}, chưa áp dụng được."
        raise ValueError(msg)
    return _state(job)


def mark_applied(job_id: int, result: Mapping[str, Any]) -> None:
    """Đánh dấu job đã áp dụng (hàm lõi, không có vỏ: chỉ chạy trong transaction áp
    dụng, cùng commit hoặc cùng rollback với thay đổi của lần áp dụng). Kiểm lại trong
    khóa: job đã áp dụng hoặc chưa ở trạng thái cuối là ValueError. Ghi `applied_at`
    (giờ CSDL), `apply_result` = `result`, xóa `apply_lease_until`."""
    require_transaction()
    job = _lock_job(job_id)
    if job.applied_at is not None:
        msg = f"Job {job.code} đã áp dụng lúc {job.applied_at.isoformat()}."
        raise ValueError(msg)
    if JobStatus(job.status) not in job_rules.TERMINAL_STATUSES:
        msg = f"Job {job.code} đang {job.status}, chưa áp dụng được."
        raise ValueError(msg)
    job.applied_at = _db_now()
    job.apply_result = dict(result)
    job.apply_lease_until = None
    job.save(update_fields=["applied_at", "apply_result", "apply_lease_until"])
