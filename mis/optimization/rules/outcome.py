"""Vì sao một lệnh có (hay không có) ô theo đề xuất của bộ tối ưu (story 7.3 phần B).

Python thuần (AD-2). `optimization.services.job_summaries` nạp job theo lô, rồi
`optimization.services.explain` gọi các hàm ở đây cho từng lệnh; D5 (hàng đợi) và D3
(chi tiết kế hoạch tàu) hiện kết quả.

- `reason_kind`: phân loại lý do theo trạng thái job, cờ muộn, đề xuất bị loại và nguồn
  cuối cùng của lệnh (bảng ở docstring của hàm).
- `rejections_by_number`: đề xuất bị loại trong `evaluation` của job, theo số container;
  bước của chuỗi bị loại vì bước khác vi phạm (`note = chain_rejected`) mang một mục
  `CHAIN_REJECTED`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SuggestionSource
from mis.optimization.rules.result import CHAIN_REJECTED

if TYPE_CHECKING:
    from collections.abc import Mapping

# Mã và câu của bước bị loại theo chuỗi (bước này không tự vi phạm).
CHAIN_REJECTED_CODE = "CHAIN_REJECTED"
CHAIN_REJECTED_MESSAGE = "Cả chuỗi bị loại vì một bước khác vi phạm."
# `apply_result.fallback_reason` khi đề xuất MIP bị loại (lúc nộp hay lúc áp dụng).
FALLBACK_MIP_REJECTED = "MIP_REJECTED"


class ReasonKind(StrEnum):
    """Lý do của nguồn cuối cùng một lệnh qua bộ tối ưu."""

    # Dùng đề xuất của bộ tối ưu.
    MIP_ACCEPTED = "MIP_ACCEPTED"
    # Đề xuất của bộ tối ưu bị loại (vi phạm ràng buộc lúc nộp hay lúc áp dụng).
    MIP_REJECTED = "MIP_REJECTED"
    # Kết quả (hay báo lỗi) về sau hạn: đã dùng luật dự phòng.
    LATE = "LATE"
    # Bộ tối ưu báo không giải được.
    FAILED = "FAILED"
    # Hết hạn, bộ tối ưu không trả gì.
    EXPIRED = "EXPIRED"
    # Bộ tối ưu trả kết quả nhưng không đề xuất cho container này.
    NO_MIP_RESULT = "NO_MIP_RESULT"
    # Job còn mở, hay đã có kết quả mà chưa áp dụng.
    PENDING = "PENDING"
    # Ô đích hiện tại do Điều độ đặt tay (nguồn MANUAL) sau khi tối ưu.
    MANUAL_OVERRIDE = "MANUAL_OVERRIDE"


@dataclass(frozen=True, slots=True)
class Violation:
    """Một vi phạm của đề xuất bị loại: mã (`HC-n`, mã riêng của chuỗi, hay
    `CHAIN_REJECTED`) và câu tiếng Việt."""

    code: str
    message: str


def reason_kind(  # noqa: PLR0911, PLR0913 (mỗi nhánh một lý do; tham số gọi bằng tên)
    *,
    status: JobStatus,
    late: bool,
    applied: bool,
    rejected: bool,
    final_source: SuggestionSource | None,
    fallback_reason: str | None,
) -> ReasonKind:
    """Lý do theo thứ tự (luật đầu tiên khớp thắng):

    1. Job còn mở (`NEW`/`CLAIMED`): `PENDING`.
    1b. Nguồn cuối là `MANUAL` (Điều độ đặt ô tay): `MANUAL_OVERRIDE`, trước mọi lý do
        có câu "đã dùng luật dự phòng".
    2. `late` (kết quả hay báo lỗi về sau hạn): `LATE`.
    3. `FAILED`: `FAILED`.
    4. `EXPIRED` (không có kết quả): `EXPIRED`.
    5. `SUCCEEDED`:
       - container có trong đề xuất bị loại (`rejected`): `MIP_REJECTED`;
       - nguồn cuối là `MIP`: `MIP_ACCEPTED`;
       - `fallback_reason` là `MIP_REJECTED` (bị loại lúc áp dụng, không có mục bị loại
         lúc nộp): `MIP_REJECTED`;
       - job chưa áp dụng: `PENDING`;
       - còn lại: `NO_MIP_RESULT`.
    """
    if status in {JobStatus.NEW, JobStatus.CLAIMED}:
        return ReasonKind.PENDING
    if final_source is SuggestionSource.MANUAL:
        return ReasonKind.MANUAL_OVERRIDE
    if late:
        return ReasonKind.LATE
    if status is JobStatus.FAILED:
        return ReasonKind.FAILED
    if status is JobStatus.EXPIRED:
        return ReasonKind.EXPIRED
    if rejected:
        return ReasonKind.MIP_REJECTED
    if final_source is SuggestionSource.MIP:
        return ReasonKind.MIP_ACCEPTED
    if fallback_reason == FALLBACK_MIP_REJECTED:
        return ReasonKind.MIP_REJECTED
    if not applied:
        return ReasonKind.PENDING
    return ReasonKind.NO_MIP_RESULT


def rejections_by_number(
    evaluation: Mapping[str, Any] | None,
) -> dict[str, tuple[Violation, ...]]:
    """Đề xuất bị loại của `evaluation`: số container -> vi phạm, theo thứ tự lưu. Bước
    bị loại theo chuỗi (`note = chain_rejected`, không có vi phạm riêng) mang một mục
    `CHAIN_REJECTED`. Rỗng khi không có đánh giá."""
    found: dict[str, tuple[Violation, ...]] = {}
    for entry in (evaluation or {}).get("rejected", []):
        number = entry.get("container_number")
        if not isinstance(number, str):
            continue
        violations = tuple(
            Violation(
                code=str(item.get("code", "")),
                message=str(item.get("message", "")),
            )
            for item in entry.get("hc_violations") or []
        )
        if not violations and entry.get("note") == CHAIN_REJECTED:
            violations = (Violation(CHAIN_REJECTED_CODE, CHAIN_REJECTED_MESSAGE),)
        found[number] = violations
    return found


def chain_violations(
    rejections: Mapping[int, tuple[Violation, ...]],
) -> tuple[Violation, ...]:
    """Vi phạm thật (bỏ `CHAIN_REJECTED`, không trùng, theo thứ tự gặp) của cả chuỗi
    bị loại: lý do cho lệnh được phục vụ của job `RESHUFFLE` (container của nó không
    nằm trong chuỗi)."""
    seen: dict[Violation, None] = {}
    for violations in rejections.values():
        for violation in violations:
            if violation.code != CHAIN_REJECTED_CODE:
                seen.setdefault(violation, None)
    return tuple(seen)
