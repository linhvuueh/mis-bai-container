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
  job `FOR UPDATE`, đọc giờ CSDL (`mis_statement_now()`) ngay sau khi có khóa, hỏi
  `rules.job` trạng thái mới rồi ghi. Muộn thì job thành `EXPIRED` và `JobState.late`
  là True (ghi thành công, không ném lỗi, để trạng thái `EXPIRED` được lưu). Từ chối
  là `DomainError`, không ghi gì: job không có `NOT_FOUND`; sai token
  `JOB_TOKEN_INVALID`; job đã `EXPIRED` `JOB_EXPIRED`; còn lại `INVALID_TRANSITION`.
- `expire_overdue_jobs_core`: mọi job `NEW`/`CLAIMED` quá hạn theo giờ CSDL thành
  `EXPIRED` (`FOR UPDATE SKIP LOCKED`, cho vòng của `worker-realtime` ở phần B).
- Mọi chuyển vào trạng thái cuối đặt `finished_at` (giờ CSDL trong khóa).
- `submit_result_by_id_core`, `fail_job_by_id_core`: đổi trạng thái theo id, không nhận
  nội dung (test và đường nội bộ).

Giao thức của bộ tối ưu qua `/api/ext/v1` (story 7.3 phần A; `ext_api.py`), theo mã job,
tác nhân `API_KEY`:
- `claim_next_job_core`: nhận job `NEW` còn hạn cũ nhất (`FOR UPDATE SKIP LOCKED`).
- `submit_result_core`: lưu kết quả, idempotent theo digest; đúng hạn thì kiểm cấu trúc,
  đánh giá HC (`rules/result.py`) và ghi gợi ý `MIP` trong cùng transaction với
  `SUCCEEDED`; muộn thì lưu là kết quả muộn (`late`, lớp API trả 409 `JOB_EXPIRED`).
- `fail_job_core`: lưu lý do; đúng hạn `FAILED`, muộn `EXPIRED`.
- `rejections`: mã vi phạm của các đề xuất bị loại (cho áp dụng job).

Đọc cho giao diện (story 7.3 phần B): `job_summaries` (theo lô, hai câu SQL) và
`explain` (job, nguồn cuối cùng, lý do của một lệnh; luật ở `rules/outcome.py`) cho D5
và D3.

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
  trạng thái cuối, chưa áp dụng (`FOR UPDATE SKIP LOCKED`, theo id tăng); tăng
  `apply_attempts`, không vượt `APPLY_ATTEMPTS_CAP`.
- `lock_for_apply`: khóa dòng job trong transaction áp dụng; None khi job đã áp dụng.
- `mark_applied`: ghi `applied_at` (giờ CSDL), `apply_result`, xóa `apply_lease_until`
  trong chính transaction áp dụng. Lần áp dụng lỗi thì rollback cả hai; job được áp
  dụng lại khi quyền áp dụng hết hạn.
- `abandon_apply_core`: bỏ hẳn job mà cả bước bỏ cuộc (`Applier.give_up`) cũng lỗi mãi
  (retro Epic 5 A4, mục hoãn): chỉ đánh dấu job đã áp dụng với `APPLY_ABANDONED`,
  không chạm chủ thể.
- `find_suggestion`, `jobs_needing_fallback`: truy vấn đọc cho áp dụng và cho bước tính
  sẵn gợi ý dự phòng.

Thứ tự khóa (`common/locks.py`, bước 1d): dòng OptimizationJob sau dòng WorkOrder,
trước khóa block. Các hàm ở đây chỉ khóa dòng job, không khóa block.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any
from uuid import UUID
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.db.models import DateTimeField
from django.db.models import DurationField
from django.db.models import Exists
from django.db.models import ExpressionWrapper
from django.db.models import F
from django.db.models import Func
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Value
from django.db.models.functions import Least

from mis.audit import services as audit_services
from mis.catalog import services as catalog_services
from mis.common.codes import CodePrefix
from mis.common.codes import next_code
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.optimization.models import SUGGESTION_SLOT
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules import fallback as fallback_rules
from mis.optimization.rules import job as job_rules
from mis.optimization.rules import outcome as outcome_rules
from mis.optimization.rules import result as result_rules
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

    from mis.common.actors import Actor

logger = logging.getLogger(__name__)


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
    # Số lần đã nhận quyền áp dụng (retro Epic 5 A4); với kết quả của
    # `lease_for_apply_core` là giá trị sau khi tăng.
    apply_attempts: int = 0
    # `apply_result.outcome` của job đã áp dụng (chuỗi trống khi chưa áp dụng).
    apply_outcome: str = ""

    @property
    def gave_up(self) -> bool:
        """`worker-realtime` đã thôi áp dụng job này: không còn gì chạy, chủ thể giữ
        nguyên (retro Epic 6 B7)."""
        return self.apply_outcome in {APPLY_FAILED, APPLY_ABANDONED}


@dataclass(frozen=True, slots=True)
class Suggestion:
    """Một gợi ý vị trí đã ghi."""

    id: int
    container_id: int
    slot: Slot
    source: SuggestionSource
    fallback_version: int | None
    job_id: int | None
    # Thứ tự bước của chuỗi `RESHUFFLE` từ bộ tối ưu (story 7.3 phần A); None với gợi ý
    # khác.
    seq: int | None = None


def _db_now() -> datetime:
    """Giờ CSDL lúc câu lệnh chạy (`mis_statement_now()`, đồng hồ hệ thống AD-10): gọi
    sau khi đã có khóa dòng thì là giờ trong khóa (khác `mis_now()`, giờ bắt đầu
    transaction)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT mis_statement_now()")
        (now,) = cursor.fetchone()
    return now


def _statement_now() -> Func:
    """`mis_statement_now()` trong một bộ lọc: cùng đồng hồ với `_db_now()`."""
    return Func(function="mis_statement_now", output_field=DateTimeField())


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
        apply_attempts=job.apply_attempts,
        apply_outcome=str((job.apply_result or {}).get("outcome") or ""),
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
    avoid_slots: Sequence[Slot] = (),
) -> JobState:
    """Tạo job `NEW` cho chủ thể, hỏi ô cho `container_ids` (hàm lõi).

    Job `RESHUFFLE` của chuỗi đảo chuyển (story 5.6) truyền `retrieve_id` (container cần
    lấy; `container_ids` là các container phía trên, từ trên xuống). Loại job không đi
    được với loại chủ thể (`rules.job.subject_problem`), hay `retrieve_id` với loại khác
    `RESHUFFLE`, là ValueError (lỗi của service gọi). Bãi dự kiến đọc không khóa:
    payload là ảnh chụp, kết quả của bộ tối ưu luôn được kiểm lại trên bãi lúc áp dụng.
    `exclude_holder_order_ids` (story 6.6 phần A): payload bỏ claim `RESERVED` của các
    lệnh này (`build_payload`).

    `context` (story 7.3 phần A; nội bộ, không trả ra API) giữ những gì đánh giá kết
    quả lúc nộp cần: `exclude_holder_order_ids`, `container_ids` (số container -> id
    của `request.place`), `retrieve_container_id` và `avoid_slots` (job `RESHUFFLE`: ô
    đích của lệnh được phục vụ, chuỗi không được dùng).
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
    # `request.place` giữ thứ tự `container_ids` (`rules.snapshot.build_payload`).
    place = payload["request"]["place"]
    context: dict[str, Any] = {
        "exclude_holder_order_ids": sorted(set(exclude_holder_order_ids)),
        "container_ids": {
            entry["container_number"]: container_id
            for entry, container_id in zip(place, container_ids, strict=True)
        },
    }
    if retrieve_id is not None:
        context["retrieve_container_id"] = retrieve_id
    if avoid_slots:
        context["avoid_slots"] = [str(slot) for slot in avoid_slots]
    job = OptimizationJob.objects.create(
        code=next_code(CodePrefix.J),
        kind=kind.value,
        subject_kind=subject_kind.value,
        subject_id=subject_id,
        status=JobStatus.NEW.value,
        payload=payload,
        context=context,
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


def _lock_job_by_code(job_code: str) -> OptimizationJob:
    job = (
        OptimizationJob.objects.select_for_update()
        .filter(code=str(job_code).strip().upper())
        .first()
    )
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
    now: datetime,
    **changes: object,
) -> JobState:
    """Ghi trạng thái mới của `decision` (từ chối thì `DomainError`, không ghi gì).
    Trạng thái mới là trạng thái cuối thì đặt `finished_at` = `now` (giờ CSDL trong
    khóa) nếu chưa có."""
    if decision.refusal is not None:
        raise _refusal_error(job, decision.refusal)
    assert decision.status is not None
    job.status = decision.status.value
    if decision.status in job_rules.TERMINAL_STATUSES and job.finished_at is None:
        changes.setdefault("finished_at", now)
    for name, value in changes.items():
        setattr(job, name, value)
    job.save(update_fields=["status", *changes])
    return _state(job, late=decision.late)


def claim_job_core(job_id: int) -> JobState:
    """Nhận một job theo id (hàm lõi; test và đường nội bộ, bộ tối ưu dùng
    `claim_next_job_core`): `NEW` còn hạn thành `CLAIMED` với `claim_token` mới, giữ
    job (`lease_until`) tới hạn của job; `NEW` đã quá hạn thành `EXPIRED` (`late`),
    không cấp token."""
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
            now,
            claim_token=uuid4(),
            claimed_at=now,
            lease_until=job.deadline_at,
        )
    return _apply(job, decision, now)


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


def submit_result_by_id_core(job_id: int, claim_token: UUID | str) -> JobState:
    """Đổi trạng thái job như một lần nộp kết quả, theo id, không nhận nội dung (hàm
    lõi; test và đường nội bộ, bộ tối ưu nộp qua `submit_result_core`): job `CLAIMED`,
    đúng token. Đúng hạn `SUCCEEDED`; quá hạn theo giờ CSDL thì `EXPIRED` và `late`."""
    require_transaction()
    job = _lock_job(job_id)
    now = _db_now()
    decision = job_rules.submit_decision(
        JobStatus(job.status),
        token_matches=_token_matches(job, claim_token),
        now=now,
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision, now)


@entrypoint
def submit_result_by_id(job_id: int, claim_token: UUID | str) -> JobState:
    return submit_result_by_id_core(job_id, claim_token)


def fail_job_by_id_core(job_id: int, claim_token: UUID | str) -> JobState:
    """Đổi trạng thái job như một lần báo lỗi, theo id, không lý do (hàm lõi; test và
    đường nội bộ, bộ tối ưu báo qua `fail_job_core`): job `CLAIMED`, đúng token. Đúng
    hạn `FAILED` (dùng luật dự phòng ngay); quá hạn thì `EXPIRED` và `late`."""
    require_transaction()
    job = _lock_job(job_id)
    now = _db_now()
    decision = job_rules.fail_decision(
        JobStatus(job.status),
        token_matches=_token_matches(job, claim_token),
        now=now,
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision, now)


@entrypoint
def fail_job_by_id(job_id: int, claim_token: UUID | str) -> JobState:
    return fail_job_by_id_core(job_id, claim_token)


def expire_job_core(job_id: int) -> JobState:
    """Đánh dấu một job hết hạn (hàm lõi): `NEW`/`CLAIMED` đã quá hạn theo giờ CSDL
    thành `EXPIRED`. Chưa tới hạn hoặc đã ở trạng thái cuối: `DomainError`."""
    require_transaction()
    job = _lock_job(job_id)
    now = _db_now()
    decision = job_rules.expire_decision(
        JobStatus(job.status),
        now=now,
        deadline_at=job.deadline_at,
    )
    return _apply(job, decision, now)


@entrypoint
def expire_job(job_id: int) -> JobState:
    return expire_job_core(job_id)


def expire_overdue_jobs_core() -> list[JobState]:
    """Mọi job `NEW`/`CLAIMED` đã quá hạn theo giờ CSDL thành `EXPIRED` (hàm lõi), đặt
    `finished_at`. Job đang bị transaction khác khóa thì để lần sau (`SKIP LOCKED`),
    không chờ."""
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
        states.append(_apply(job, decision, now))
    return states


@entrypoint
def expire_overdue_jobs() -> list[JobState]:
    return expire_overdue_jobs_core()


# ---------------------------------------------------------------------------
# Giao thức job của bộ tối ưu qua `/api/ext/v1` (story 7.3 phần A): nhận job kế tiếp,
# nộp kết quả, báo lỗi; theo mã job `J-…`, tác nhân `API_KEY`.
# ---------------------------------------------------------------------------

AUDIT_OBJECT_OPTIMIZATION_JOB = "OptimizationJob"
# Bộ tối ưu nộp kết quả (đúng hạn hay muộn) cho một job.
ACTION_OPTIMIZATION_JOB_RESULT = "OPTIMIZATION_JOB_RESULT"
# Bộ tối ưu báo không giải được một job.
ACTION_OPTIMIZATION_JOB_FAIL = "OPTIMIZATION_JOB_FAIL"
# Độ dài tối đa của lý do báo lỗi (cột `fail_reason`).
FAIL_REASON_MAX_LENGTH = 500
FAIL_REASON_INVALID = (
    f"Cần nêu lý do không giải được job (1 đến {FAIL_REASON_MAX_LENGTH} ký tự)."
)


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    """Job bộ tối ưu vừa nhận: mã, loại, hạn, mã nhận job, payload (`snapshot`,
    `request`) đúng như đã lưu. Không mang id nội bộ hay `context`."""

    code: str
    kind: JobKind
    deadline_at: datetime
    claim_token: UUID
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SubmitOutcome:
    """Kết quả một lần nộp hay báo lỗi. `late`: về sau hạn (đã lưu là kết quả muộn,
    job `EXPIRED`; lớp API trả 409 `JOB_EXPIRED`). `evaluation`: `{accepted,
    rejected}` của lần nộp đúng hạn (None khi muộn hay khi báo lỗi)."""

    code: str
    status: JobStatus
    late: bool = False
    evaluation: dict[str, Any] | None = None


def claim_next_job_core(
    actor: Actor,
    kinds: Sequence[str] | None = None,
) -> ClaimedJob | None:
    """Bộ tối ưu nhận job kế tiếp (hàm lõi): job `NEW` còn hạn theo giờ CSDL, loại
    thuộc `kinds` (None hay rỗng: mọi loại), cũ nhất trước (`created_at`, `id`). Khóa
    `FOR UPDATE SKIP LOCKED`: hai lời gọi đồng thời không bao giờ nhận cùng job (job
    đang bị lời gọi kia khóa thì bỏ qua). Chuyển sang `CLAIMED` như `claim_job_core`.
    Không có job: None."""
    require_transaction()
    wanted = [JobKind(kind).value for kind in kinds or ()]
    while True:
        rows = OptimizationJob.objects.select_for_update(skip_locked=True).filter(
            status=JobStatus.NEW.value,
            deadline_at__gt=_statement_now(),
        )
        if wanted:
            rows = rows.filter(kind__in=wanted)
        job = rows.order_by("created_at", "id").first()
        if job is None:
            return None
        now = _db_now()
        decision = job_rules.claim_decision(
            JobStatus(job.status),
            now=now,
            deadline_at=job.deadline_at,
        )
        if decision.status is not JobStatus.CLAIMED:
            # Vừa quá hạn giữa hai câu lệnh: đánh dấu hết hạn, tìm job sau.
            _apply(job, decision, now)
            continue
        token = uuid4()
        _apply(
            job,
            decision,
            now,
            claim_token=token,
            claimed_at=now,
            lease_until=job.deadline_at,
        )
        logger.info("Bộ tối ưu (key %s) nhận job %s.", actor.id, job.code)
        return ClaimedJob(
            code=job.code,
            kind=JobKind(job.kind),
            deadline_at=job.deadline_at,
            claim_token=token,
            payload=job.payload,
        )


@entrypoint
def claim_next_job(
    actor: Actor,
    kinds: Sequence[str] | None = None,
) -> ClaimedJob | None:
    return claim_next_job_core(actor, kinds)


def _stored_outcome(job: OptimizationJob) -> SubmitOutcome:
    return SubmitOutcome(
        code=job.code,
        status=JobStatus(job.status),
        late=job.result_late,
        evaluation=None if job.result_late else job.evaluation,
    )


def _is_late_finish(job: OptimizationJob, now: datetime) -> bool:
    """Lần nộp/báo lỗi (token khớp, chưa có kết quả hay lý do) là muộn: job `CLAIMED`
    đã quá hạn, hoặc đã `EXPIRED` (do quét hay do nhận job muộn)."""
    status = JobStatus(job.status)
    if status is JobStatus.EXPIRED:
        return True
    return status is JobStatus.CLAIMED and job_rules.is_late(now, job.deadline_at)


def _record_job_audit(  # noqa: PLR0913 (đủ các phần của bản ghi, gọi bằng tên)
    actor: Actor,
    job: OptimizationJob,
    action: str,
    *,
    before_status: str,
    after: dict[str, Any],
    reason: str = "",
) -> None:
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_OPTIMIZATION_JOB,
        object_id=job.pk,
        object_code=job.code,
        before={"status": before_status},
        after=after,
        reason=reason,
    )


def _container_ids(job: OptimizationJob) -> dict[str, int]:
    """Số container -> id của `request.place` (`context.container_ids`, ghi lúc tạo
    job)."""
    mapping = (job.context or {}).get("container_ids") or {}
    return {str(number): int(container_id) for number, container_id in mapping.items()}


def _evaluate(
    job: OptimizationJob,
    result: Mapping[str, Any],
) -> result_rules.Evaluation:
    """Kiểm cấu trúc (422 `VALIDATION_ERROR`, không ghi gì) rồi đánh giá HC trên bãi dự
    kiến cả bãi lúc này (bỏ claim `RESERVED` của `context.exclude_holder_order_ids`)."""
    context = job.context or {}
    container_ids = _container_ids(job)
    projection = yard_services.projected_yard(
        exclude_holder_order_ids=context.get("exclude_holder_order_ids", ()),
    )
    kind = JobKind(job.kind)
    errors = result_rules.structure_errors(
        kind,
        result,
        place_numbers=container_ids.keys(),
        projection=projection,
    )
    if errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if kind is JobKind.RESHUFFLE:
        retrieve_id = context.get("retrieve_container_id")
        retrieve_slot = None
        if retrieve_id is not None:
            retrieve_slot = yard_services.occupied_slots([retrieve_id]).get(retrieve_id)
        return result_rules.evaluate_moves(
            projection,
            result[result_rules.MOVES],
            container_ids=container_ids,
            retrieve_slot=retrieve_slot,
            retrieve_missing=retrieve_id is not None and retrieve_slot is None,
            avoid=[Slot.parse(code) for code in context.get("avoid_slots", ())],
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
    return result_rules.evaluate_placements(
        projection,
        result[result_rules.PLACEMENTS],
        container_ids=container_ids,
        facts=containers_services.hc_facts_for(container_ids.values()),
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )


def submit_result_core(
    actor: Actor,
    job_code: str,
    claim_token: UUID | str,
    body: Mapping[str, Any],
) -> SubmitOutcome:
    """Bộ tối ưu nộp kết quả cho job `job_code` (hàm lõi).

    Thứ tự xét, trong khóa dòng job, giờ CSDL đọc sau khi có khóa:
    1. job không có: 404; sai token: `JOB_TOKEN_INVALID` (thắng muộn);
    2. job đã có kết quả: cùng digest thì trả lại đúng kết quả đã lưu (kết quả muộn vẫn
       `late`), khác digest thì 409 `JOB_PAYLOAD_MISMATCH`; job đã báo lỗi:
       `JOB_PAYLOAD_MISMATCH`;
    3. muộn (`CLAIMED` quá hạn, hay đã `EXPIRED`): lưu `result`, `result_digest`,
       `result_late`, `EXPIRED`, `finished_at`; không đánh giá, không ghi gợi ý; log;
       trả `late=True` (ghi thành công: lớp API đổi thành 409 `JOB_EXPIRED`);
    4. đúng hạn (`CLAIMED`): kiểm cấu trúc (422, job giữ `CLAIMED`), đánh giá HC, ghi
       gợi ý `MIP` cho mỗi đề xuất đạt (cùng transaction với `SUCCEEDED`), lưu
       `result`, `result_digest`, `evaluation`, `SUCCEEDED`, `finished_at`.
    Trạng thái khác: 409 `INVALID_TRANSITION`. Nhánh 3 và 4 ghi nhật ký
    `OPTIMIZATION_JOB_RESULT` bằng `actor`."""
    require_transaction()
    job = _lock_job_by_code(job_code)
    if not _token_matches(job, claim_token):
        raise DomainError(ErrorCode.JOB_TOKEN_INVALID)
    result = result_rules.normalize(body)
    result_digest = result_rules.digest(result)
    if job.result is not None:
        if job.result_digest != result_digest:
            raise DomainError(ErrorCode.JOB_PAYLOAD_MISMATCH)
        return _stored_outcome(job)
    if job.fail_reason is not None:
        raise DomainError(ErrorCode.JOB_PAYLOAD_MISMATCH)
    now = _db_now()
    before_status = job.status
    if _is_late_finish(job, now):
        job.status = JobStatus.EXPIRED.value
        job.result = result
        job.result_digest = result_digest
        job.result_late = True
        job.finished_at = job.finished_at or now
        job.save(
            update_fields=[
                "status",
                "result",
                "result_digest",
                "result_late",
                "finished_at",
            ],
        )
        logger.info("Job %s: bộ tối ưu nộp kết quả muộn (đã lưu, không dùng).", job.code)
        _record_job_audit(
            actor,
            job,
            ACTION_OPTIMIZATION_JOB_RESULT,
            before_status=before_status,
            # Kết quả muộn không được đánh giá: không ghi số nhận/loại.
            after={"status": job.status, "late": True},
        )
        return _stored_outcome(job)
    if JobStatus(job.status) is not JobStatus.CLAIMED:
        raise DomainError(ErrorCode.INVALID_TRANSITION)
    evaluation = _evaluate(job, result)
    for accepted in evaluation.accepted:
        record_suggestion_core(
            accepted.container_id,
            accepted.slot,
            SuggestionSource.MIP,
            job_id=job.pk,
            seq=accepted.seq,
        )
    job.status = JobStatus.SUCCEEDED.value
    job.result = result
    job.result_digest = result_digest
    job.evaluation = evaluation.to_json()
    job.finished_at = now
    job.save(
        update_fields=["status", "result", "result_digest", "evaluation", "finished_at"],
    )
    _record_job_audit(
        actor,
        job,
        ACTION_OPTIMIZATION_JOB_RESULT,
        before_status=JobStatus.CLAIMED.value,
        after={
            "status": job.status,
            "late": False,
            "accepted": len(evaluation.accepted_entries),
            "rejected": len(evaluation.rejected_entries),
        },
    )
    return _stored_outcome(job)


@entrypoint
def submit_result(
    actor: Actor,
    job_code: str,
    claim_token: UUID | str,
    body: Mapping[str, Any],
) -> SubmitOutcome:
    return submit_result_core(actor, job_code, claim_token, body)


def fail_job_core(
    actor: Actor,
    job_code: str,
    claim_token: UUID | str,
    reason: str,
) -> SubmitOutcome:
    """Bộ tối ưu báo không giải được job `job_code` (hàm lõi).

    Job không có: 404; sai token: `JOB_TOKEN_INVALID`; `reason` rỗng hay dài quá 500
    ký tự: 422 `VALIDATION_ERROR` ở trường `reason`. Job đã có kết quả: `JOB_PAYLOAD_MISMATCH`; đã báo lỗi
    thì cùng lý do trả lại kết quả cũ, khác lý do `JOB_PAYLOAD_MISMATCH`. Đúng hạn:
    `FAILED`, `fail_reason`, `finished_at` (áp dụng job dùng luật dự phòng ngay). Muộn:
    lưu `fail_reason`, `result_late`, `EXPIRED`, log, `late=True`. Trạng thái khác: 409
    `INVALID_TRANSITION`. Nhật ký `OPTIMIZATION_JOB_FAIL` bằng `actor`, lý do là
    `reason`."""
    require_transaction()
    job = _lock_job_by_code(job_code)
    if not _token_matches(job, claim_token):
        raise DomainError(ErrorCode.JOB_TOKEN_INVALID)
    clean = (reason or "").strip() if isinstance(reason, str) else ""
    if not clean or len(clean) > FAIL_REASON_MAX_LENGTH:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={"reason": [FAIL_REASON_INVALID]},
        )
    if job.result is not None:
        raise DomainError(ErrorCode.JOB_PAYLOAD_MISMATCH)
    if job.fail_reason is not None:
        if job.fail_reason != clean:
            raise DomainError(ErrorCode.JOB_PAYLOAD_MISMATCH)
        return _stored_outcome(job)
    now = _db_now()
    late = _is_late_finish(job, now)
    if not late and JobStatus(job.status) is not JobStatus.CLAIMED:
        raise DomainError(ErrorCode.INVALID_TRANSITION)
    before_status = job.status
    job.status = (JobStatus.EXPIRED if late else JobStatus.FAILED).value
    job.fail_reason = clean
    job.result_late = late
    job.finished_at = job.finished_at or now
    job.save(update_fields=["status", "fail_reason", "result_late", "finished_at"])
    if late:
        logger.info("Job %s: bộ tối ưu báo lỗi muộn (đã lưu, không dùng).", job.code)
    _record_job_audit(
        actor,
        job,
        ACTION_OPTIMIZATION_JOB_FAIL,
        before_status=before_status,
        after={"status": job.status, "late": late},
        reason=clean,
    )
    return _stored_outcome(job)


@entrypoint
def fail_job(
    actor: Actor,
    job_code: str,
    claim_token: UUID | str,
    reason: str,
) -> SubmitOutcome:
    return fail_job_core(actor, job_code, claim_token, reason)


def rejections(job_id: int) -> dict[int, list[str]]:
    """Đề xuất bị loại trong `evaluation` của job: id container -> mã vi phạm (áp dụng
    job ghi `fallback_reason = MIP_REJECTED` kèm `hc_codes`). Rỗng khi job không có
    đánh giá. Một câu SQL, chỉ đọc."""
    row = (
        OptimizationJob.objects.filter(pk=job_id)
        .values("evaluation", "context")
        .first()
    )
    if row is None or not row["evaluation"]:
        return {}
    ids = (row["context"] or {}).get("container_ids") or {}
    found: dict[int, list[str]] = {}
    for entry in row["evaluation"].get("rejected", []):
        container_id = ids.get(entry.get("container_number"))
        if container_id is not None:
            found[int(container_id)] = [
                violation["code"] for violation in entry.get("hc_violations", [])
            ]
    return found


# ---------------------------------------------------------------------------
# Đọc kết quả bộ tối ưu cho giao diện (story 7.3 phần B: D5, D3).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class JobSummary:
    """Tóm tắt một job cho phần "Chi tiết tối ưu" của D5/D3 (chỉ đọc).

    `late`: kết quả hay báo lỗi về sau hạn (`result_late`). `applied`: đã áp dụng.
    `apply_order_id`, `apply_source`, `fallback_reason`: phần của `apply_result` (job
    áp dụng lên một lệnh: `SINGLE`, `RESHUFFLE`; None với job của kế hoạch).
    `rejections`: id container -> vi phạm của đề xuất bị loại (`evaluation.rejected`,
    qua `context.container_ids`). `mip_container_ids`: container có gợi ý `MIP` của job
    (đề xuất đạt lúc nộp)."""

    id: int
    code: str
    kind: JobKind
    status: JobStatus
    finished_at: datetime | None
    late: bool
    fail_reason: str | None
    applied: bool
    apply_order_id: int | None
    apply_source: SuggestionSource | None
    fallback_reason: str | None
    rejections: Mapping[int, tuple[outcome_rules.Violation, ...]]
    mip_container_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class OptimizerInfo:
    """Job, nguồn cuối cùng và lý do của một lệnh qua bộ tối ưu (`OptimizerInfoOut`)."""

    job_code: str
    job_status: JobStatus
    final_source: SuggestionSource | None
    reason_kind: outcome_rules.ReasonKind
    hc_violations: tuple[outcome_rules.Violation, ...]
    fail_reason: str | None


def _apply_source(value: object) -> SuggestionSource | None:
    try:
        return SuggestionSource(value) if isinstance(value, str) else None
    except ValueError:
        return None


def job_summaries(job_ids: Iterable[int]) -> dict[int, JobSummary]:
    """Tóm tắt các job theo id (id không có thì bỏ). Hai câu SQL dù bao nhiêu job (job,
    rồi gợi ý `MIP` của chúng); không có id nào thì không truy vấn. Chỉ đọc, không
    khóa, không nạp payload hay kết quả thô."""
    ids = {int(job_id) for job_id in job_ids}
    if not ids:
        return {}
    rows = list(
        OptimizationJob.objects.filter(pk__in=ids).values(
            "pk",
            "code",
            "kind",
            "status",
            "finished_at",
            "result_late",
            "fail_reason",
            "applied_at",
            "apply_result",
            "evaluation",
            "context",
        ),
    )
    mip: dict[int, set[int]] = {}
    for job_id, container_id in PlacementSuggestion.objects.filter(
        job_id__in=[row["pk"] for row in rows],
        source=SuggestionSource.MIP.value,
    ).values_list("job_id", "container_id"):
        mip.setdefault(job_id, set()).add(container_id)
    found: dict[int, JobSummary] = {}
    for row in rows:
        numbers = (row["context"] or {}).get("container_ids") or {}
        rejections = {
            int(numbers[number]): violations
            for number, violations in outcome_rules.rejections_by_number(
                row["evaluation"],
            ).items()
            if number in numbers
        }
        applied = row["apply_result"] if isinstance(row["apply_result"], dict) else {}
        order_id = applied.get("order_id")
        reason = applied.get("fallback_reason")
        found[row["pk"]] = JobSummary(
            id=row["pk"],
            code=row["code"],
            kind=JobKind(row["kind"]),
            status=JobStatus(row["status"]),
            finished_at=row["finished_at"],
            late=row["result_late"],
            fail_reason=row["fail_reason"],
            applied=row["applied_at"] is not None,
            apply_order_id=order_id if isinstance(order_id, int) else None,
            apply_source=_apply_source(applied.get("source")),
            fallback_reason=reason if isinstance(reason, str) else None,
            rejections=rejections,
            mip_container_ids=frozenset(mip.get(row["pk"], ())),
        )
    return found


def explain(
    summary: JobSummary,
    *,
    order_id: int,
    container_id: int,
    target_source: SuggestionSource | None,
) -> OptimizerInfo:
    """Job, nguồn cuối cùng và lý do của một lệnh (`order_id`, container `container_id`)
    qua job `summary`. `target_source`: nguồn ô đích hiện tại của lệnh (None khi chưa có
    ô). Luật phân loại ở `rules.outcome.reason_kind`.

    - Nguồn cuối: nguồn ô đích của lệnh; lệnh được phục vụ của job `RESHUFFLE` (job áp
      dụng lên chính lệnh này) lấy nguồn của chuỗi (`apply_result.source`): ô đích của
      lệnh đó do Điều độ đặt tay (MANUAL) từ trước khi có job, nên không phải "đổi tay
      sau khi tối ưu"; lệnh chưa có ô mà job áp dụng lên nó thì cũng lấy
      `apply_result.source`. Nguồn cuối MANUAL: lý do `MANUAL_OVERRIDE`.
    - Vi phạm: của container trong `evaluation.rejected`; lệnh được phục vụ của job
      `RESHUFFLE` (container không có trong chuỗi) mang vi phạm thật của cả chuỗi khi
      chuỗi bị loại.
    - `fallback_reason`: của `apply_result` khi job áp dụng lên lệnh này; job của kế
      hoạch (không có `apply_result` theo lệnh): `MIP_REJECTED` khi container có gợi ý
      `MIP` mà nguồn cuối không phải `MIP` (bị loại lúc áp dụng).
    """
    own = summary.apply_order_id == order_id
    final = target_source
    if own and (summary.kind is JobKind.RESHUFFLE or final is None):
        final = summary.apply_source
    violations = summary.rejections.get(container_id)
    if (
        violations is None
        and own
        and summary.kind is JobKind.RESHUFFLE
        and summary.rejections
    ):
        violations = outcome_rules.chain_violations(summary.rejections)
    rejected = violations is not None
    if own:
        fallback_reason = summary.fallback_reason
    elif (
        container_id in summary.mip_container_ids
        and summary.applied
        and final is not SuggestionSource.MIP
    ):
        fallback_reason = outcome_rules.FALLBACK_MIP_REJECTED
    else:
        fallback_reason = None
    kind = outcome_rules.reason_kind(
        status=summary.status,
        late=summary.late,
        applied=summary.applied,
        rejected=rejected,
        final_source=final,
        fallback_reason=fallback_reason,
    )
    return OptimizerInfo(
        job_code=summary.code,
        job_status=summary.status,
        final_source=final,
        reason_kind=kind,
        hc_violations=(
            (violations or ())
            if kind is outcome_rules.ReasonKind.MIP_REJECTED
            else ()
        ),
        fail_reason=summary.fail_reason,
    )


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


@dataclass(frozen=True, slots=True)
class ReshuffleOutcome:
    """Lần áp dụng của một job `RESHUFFLE` (`reshuffle_outcomes`): `outcome` là
    `apply_result.outcome` (chuỗi rỗng khi kết quả không có mã), `age` là thời gian đã
    qua từ `applied_at`, tính ở CSDL bằng đồng hồ đã ghi `applied_at`."""

    outcome: str
    age: timedelta


def reshuffle_outcomes(job_ids: Iterable[int]) -> dict[int, ReshuffleOutcome]:
    """Lần áp dụng của các job `RESHUFFLE` đã áp dụng trong `job_ids`, theo id; job loại
    khác hay chưa áp dụng thì không có khóa. Chỉ đọc, không khóa, không nạp payload;
    không có id nào thì không truy vấn."""
    ids = sorted(set(job_ids))
    if not ids:
        return {}
    rows = OptimizationJob.objects.filter(
        pk__in=ids,
        kind=JobKind.RESHUFFLE.value,
        applied_at__isnull=False,
    ).values_list(
        "pk",
        "apply_result",
        ExpressionWrapper(
            _statement_now() - F("applied_at"),
            output_field=DurationField(),
        ),
    )
    return {
        job_id: ReshuffleOutcome(
            outcome=(
                str(result.get("outcome", "")) if isinstance(result, dict) else ""
            ),
            age=age,
        )
        for job_id, result, age in rows
    }


def unsettled_jobs() -> list[JobState]:
    """Mọi job chưa áp dụng (`applied_at` rỗng): còn mở (`NEW`/`CLAIMED`) hoặc đã ở
    trạng thái cuối mà vòng `worker-realtime` chưa áp dụng, theo id tăng. Chỉ đọc,
    không khóa, không nạp payload. Lệnh nạp lịch sử giả lập (story 8.7 phần B) chạy
    vòng worker trong tiến trình tới khi danh sách này rỗng."""
    jobs = (
        OptimizationJob.objects.filter(applied_at__isnull=True)
        .defer("payload")
        .order_by("id")
    )
    return [_state(job) for job in jobs]


# ---------------------------------------------------------------------------
# Gợi ý vị trí.
# ---------------------------------------------------------------------------


def record_suggestion_core(
    container_id: int,
    slot: Slot,
    source: SuggestionSource,
    *,
    job_id: int | None = None,
    seq: int | None = None,
) -> Suggestion:
    """Ghi một gợi ý vị trí (hàm lõi). `MIP` phải có job, `MANUAL` không có job;
    `FALLBACK` mang `FALLBACK_VERSION` hiện hành. Sai các luật đó, hoặc block của ô
    không có, là ValueError (lỗi của service gọi). Không kiểm HC: bên gọi đã kiểm.
    `seq`: thứ tự bước của chuỗi `RESHUFFLE` từ bộ tối ưu (story 7.3 phần A)."""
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
        seq=seq,
    )
    return Suggestion(
        id=row.pk,
        container_id=container_id,
        slot=slot,
        source=source,
        fallback_version=version,
        job_id=job_id,
        seq=seq,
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
        seq=row.seq,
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


# Trần của `OptimizationJob.apply_attempts` (`PositiveSmallIntegerField`): bộ đếm dừng ở
# đây thay vì làm câu UPDATE của lease tràn số và hỏng cả lô.
APPLY_ATTEMPTS_CAP = 32767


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
    Cùng câu UPDATE tăng `apply_attempts` (retro Epic 5 A4): lần áp dụng rollback vẫn
    được đếm; `JobState.apply_attempts` của kết quả là giá trị sau khi tăng. Bộ đếm
    dừng ở `APPLY_ATTEMPTS_CAP` (không tràn số, job khác trong lô vẫn được nhận).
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
        # Lấy min trước rồi mới cộng: phép cộng không bao giờ vượt trần, kể cả khi
        # tham số được gửi kiểu smallint (server-side binding).
        apply_attempts=Least(F("apply_attempts"), Value(APPLY_ATTEMPTS_CAP - 1)) + 1,
    )
    for row in rows:
        # Dòng đã khóa `FOR UPDATE`: giá trị sau UPDATE là giá trị đọc cộng một (tới
        # trần).
        row.apply_attempts = min(row.apply_attempts + 1, APPLY_ATTEMPTS_CAP)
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


# `apply_result.outcome` khi `worker-realtime` bỏ hẳn job (`abandon_apply_core`).
APPLY_ABANDONED = "APPLY_ABANDONED"
# `apply_result.outcome` khi bỏ cuộc mà chủ thể giữ nguyên (giá trị chép từ
# `operations.ApplyOutcome`; `optimization` không import `operations`, AD-4).
APPLY_FAILED = "APPLY_FAILED"


def abandon_apply_core(job_id: int) -> bool:
    """Bỏ hẳn job (hàm lõi; retro Epic 5 A4, mục hoãn): vòng `worker-realtime` gọi khi
    bước bỏ cuộc (`Applier.give_up`) lỗi quá số lần thử. Chỉ chạm dòng job: khóa
    (`lock_for_apply`), job đã áp dụng ở nơi khác thì không ghi gì, trả False; không
    thì `mark_applied` với `{"outcome": "APPLY_ABANDONED"}` (job ra khỏi hàng lease),
    trả True. Chủ thể (lệnh, lượt, kế hoạch) giữ nguyên."""
    require_transaction()
    if lock_for_apply(job_id) is None:
        return False
    mark_applied(job_id, {"outcome": APPLY_ABANDONED})
    return True


@entrypoint
def abandon_apply(job_id: int) -> bool:
    return abandon_apply_core(job_id)
