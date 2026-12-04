"""Job tối ưu: loại, chủ thể, vòng đời và hạn (AD-13, AD-14; story 5.2 phần A).

Python thuần (AD-2): không django, không CSDL, không đọc giờ hệ thống. `optimization.
services` khóa dòng job `FOR UPDATE`, đọc giờ CSDL ngay trong khóa rồi hỏi các hàm ở đây
trạng thái mới.

Vòng đời: `NEW → CLAIMED → SUCCEEDED | EXPIRED | FAILED`, và `NEW → EXPIRED`.
- "Muộn" là giờ CSDL lúc xét (trong khóa) sau `deadline_at` (`is_late`).
- Nhận job (`claim_decision`): job `NEW` còn hạn thành `CLAIMED`; job `NEW` đã muộn
  thành `EXPIRED` (báo muộn), không cấp token.
- Nộp kết quả (`submit_decision`) và báo không giải được (`fail_decision`) cần job
  `CLAIMED` và đúng `claim_token`. Đúng hạn thì `SUCCEEDED` / `FAILED`; muộn thì
  `EXPIRED` và báo muộn (hợp đồng EXT/V1 mục 3.6: kết quả về muộn không được dùng).
  Sai token thì từ chối, không đổi gì, kể cả khi đã muộn.
- Hết hạn (`expire_decision`): job `NEW` hoặc `CLAIMED` đã muộn thành `EXPIRED`.
- Trạng thái cuối (`SUCCEEDED`, `EXPIRED`, `FAILED`) không đổi nữa.

Từ chối là `Refusal`; services đổi sang `DomainError` (không ghi gì).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


class JobKind(StrEnum):
    """Loại job (hợp đồng EXT/V1 mục 3.2)."""

    VESSEL_BATCH = "VESSEL_BATCH"
    SINGLE = "SINGLE"
    RESHUFFLE = "RESHUFFLE"


class SubjectKind(StrEnum):
    """Chủ thể của job: lệnh cổng (gate-in hạ hàng), lệnh tác nghiệp, kế hoạch tàu.
    `subject_id` là id trơn của chủ thể (không khóa ngoại, AD-29)."""

    GATE_ORDER = "GATE_ORDER"
    ORDER = "ORDER"
    VESSEL_PLAN = "VESSEL_PLAN"


class JobStatus(StrEnum):
    NEW = "NEW"
    CLAIMED = "CLAIMED"
    SUCCEEDED = "SUCCEEDED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"


class SuggestionSource(StrEnum):
    """Nguồn của một gợi ý vị trí (PlacementSuggestion)."""

    MIP = "MIP"
    FALLBACK = "FALLBACK"
    MANUAL = "MANUAL"


# Trạng thái cuối: không đổi nữa.
TERMINAL_STATUSES = frozenset(
    {JobStatus.SUCCEEDED, JobStatus.EXPIRED, JobStatus.FAILED},
)
# Trạng thái còn chạy: hết hạn thì thành `EXPIRED`.
OPEN_STATUSES = frozenset({JobStatus.NEW, JobStatus.CLAIMED})


class Refusal(StrEnum):
    """Lý do từ chối một thao tác trên job (không đổi gì)."""

    # Job đã ở trạng thái cuối.
    FINISHED = "FINISHED"
    # Nhận job đã có bộ tối ưu nhận.
    ALREADY_CLAIMED = "ALREADY_CLAIMED"
    # Nộp hoặc báo lỗi cho job chưa ai nhận.
    NOT_CLAIMED = "NOT_CLAIMED"
    # `claim_token` không khớp lần nhận.
    TOKEN_INVALID = "TOKEN_INVALID"  # noqa: S105 (mã lý do, không phải mật khẩu)
    # Đánh dấu hết hạn khi job chưa tới hạn.
    NOT_DUE = "NOT_DUE"


@dataclass(frozen=True, slots=True)
class Decision:
    """Kết quả xét một thao tác: trạng thái mới (None khi từ chối), thao tác về muộn
    hay không, lý do từ chối (None khi được)."""

    status: JobStatus | None
    late: bool = False
    refusal: Refusal | None = None

    @property
    def refused(self) -> bool:
        return self.refusal is not None


def _refuse(refusal: Refusal) -> Decision:
    return Decision(status=None, refusal=refusal)


def subject_problem(kind: JobKind, subject_kind: SubjectKind) -> str | None:
    """Câu lỗi khi loại job không đi được với loại chủ thể; None khi hợp lệ.

    `RESHUFFLE` chỉ cho lệnh tác nghiệp (`ORDER`); lệnh cổng (`GATE_ORDER`) chỉ có job
    `SINGLE`. CSDL giữ cùng hai luật bằng CheckConstraint.
    """
    if kind is JobKind.RESHUFFLE and subject_kind is not SubjectKind.ORDER:
        return f"Job RESHUFFLE chỉ dành cho chủ thể ORDER (nhận {subject_kind})."
    if subject_kind is SubjectKind.GATE_ORDER and kind is not JobKind.SINGLE:
        return f"Chủ thể GATE_ORDER chỉ có job SINGLE (nhận {kind})."
    return None


def deadline_seconds(
    kind: JobKind,
    *,
    single: int,
    reshuffle: int,
    vessel_batch: int,
) -> int:
    """Hạn của job tính từ lúc tạo, theo loại (setting `MIS_JOB_DEADLINE_*_SECONDS` do
    services truyền vào). Số không dương là ValueError (lỗi cấu hình)."""
    seconds = {
        JobKind.SINGLE: single,
        JobKind.RESHUFFLE: reshuffle,
        JobKind.VESSEL_BATCH: vessel_batch,
    }[JobKind(kind)]
    if seconds <= 0:
        msg = f"Hạn của job {kind} phải dương (nhận {seconds} giây)."
        raise ValueError(msg)
    return seconds


def is_late(now: datetime, deadline_at: datetime) -> bool:
    """Muộn khi `now` (giờ CSDL đọc trong khóa) sau hạn; đúng bằng hạn vẫn kịp."""
    return now > deadline_at


def claim_decision(
    status: JobStatus,
    *,
    now: datetime,
    deadline_at: datetime,
) -> Decision:
    """Nhận job: `NEW` còn hạn thành `CLAIMED`; `NEW` đã muộn thành `EXPIRED` (báo
    muộn)."""
    if status in TERMINAL_STATUSES:
        return _refuse(Refusal.FINISHED)
    if status is JobStatus.CLAIMED:
        return _refuse(Refusal.ALREADY_CLAIMED)
    if is_late(now, deadline_at):
        return Decision(status=JobStatus.EXPIRED, late=True)
    return Decision(status=JobStatus.CLAIMED)


def _finish_decision(
    status: JobStatus,
    success: JobStatus,
    *,
    token_matches: bool,
    now: datetime,
    deadline_at: datetime,
) -> Decision:
    if status in TERMINAL_STATUSES:
        return _refuse(Refusal.FINISHED)
    if status is not JobStatus.CLAIMED:
        return _refuse(Refusal.NOT_CLAIMED)
    if not token_matches:
        return _refuse(Refusal.TOKEN_INVALID)
    if is_late(now, deadline_at):
        return Decision(status=JobStatus.EXPIRED, late=True)
    return Decision(status=success)


def submit_decision(
    status: JobStatus,
    *,
    token_matches: bool,
    now: datetime,
    deadline_at: datetime,
) -> Decision:
    """Nộp kết quả: job `CLAIMED`, đúng token. Đúng hạn `SUCCEEDED`, muộn `EXPIRED`."""
    return _finish_decision(
        status,
        JobStatus.SUCCEEDED,
        token_matches=token_matches,
        now=now,
        deadline_at=deadline_at,
    )


def fail_decision(
    status: JobStatus,
    *,
    token_matches: bool,
    now: datetime,
    deadline_at: datetime,
) -> Decision:
    """Bộ tối ưu báo không giải được: job `CLAIMED`, đúng token. Đúng hạn `FAILED`,
    muộn `EXPIRED`."""
    return _finish_decision(
        status,
        JobStatus.FAILED,
        token_matches=token_matches,
        now=now,
        deadline_at=deadline_at,
    )


def expire_decision(
    status: JobStatus,
    *,
    now: datetime,
    deadline_at: datetime,
) -> Decision:
    """Đánh dấu hết hạn: job `NEW` hoặc `CLAIMED` đã muộn thành `EXPIRED`."""
    if status in TERMINAL_STATUSES:
        return _refuse(Refusal.FINISHED)
    if not is_late(now, deadline_at):
        return _refuse(Refusal.NOT_DUE)
    return Decision(status=JobStatus.EXPIRED, late=True)
