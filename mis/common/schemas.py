"""Schema vào/ra của API `common` (JSON snake_case, enum chữ HOA).

`SlotSchema` (AD-6, AD-29) là dạng JSON duy nhất của một ô: mọi API trả ô dùng nó.
"""

from datetime import datetime
from typing import TYPE_CHECKING
from typing import Literal

from ninja import Field
from ninja import Schema

if TYPE_CHECKING:
    from mis.common.rules.slot import Slot


class MetaOut(Schema):
    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    session_heartbeat_interval_seconds: int
    password_min_length: int
    cutoff_warning_hours: int = Field(
        description=(
            "Cut-off của chuyến còn ≤ chừng này giờ thì màn Tàu/chuyến cảnh báo "
            "(setting MIS_CUTOFF_WARNING_HOURS)."
        ),
    )


class WorkerHealthOut(Schema):
    name: str = Field(description="Tên worker, một mục của MIS_EXPECTED_WORKERS.")
    last_beat_at: datetime | None = Field(
        description="Heartbeat mới nhất (giờ CSDL); null khi worker chưa từng ghi.",
    )
    age_seconds: float | None = Field(
        description="Tuổi heartbeat mới nhất, giây; null khi chưa từng ghi.",
    )
    stale: bool = Field(
        description=(
            "Worker coi như chết: chưa từng ghi heartbeat, hoặc heartbeat cũ hơn "
            "MIS_WORKER_STALE_SECONDS."
        ),
    )


class HealthOut(Schema):
    """Sức khỏe của các tiến trình worker (AD-12). HTTP 200 khi `status` là OK, 503
    (cùng body) khi STALE."""

    status: Literal["OK", "STALE"]
    server_now: datetime = Field(description="Giờ CSDL lúc đo tuổi heartbeat.")
    workers: list[WorkerHealthOut]


class SessionOut(Schema):
    """Hạn phiên: SPA tính giờ còn lại theo `expires_at` trừ `server_now` (không lấy
    đồng hồ máy khách làm mốc)."""

    expires_at: datetime
    server_now: datetime


class SlotSchema(Schema):
    """Một ô của bãi (AD-6): mã `F5-31-2-3` (qua `common.rules.slot.Slot`) và bốn
    phần của nó, đánh số từ 1. Dựng từ `Slot` bằng `SlotSchema.from_slot`; Ninja cũng
    đọc thẳng được một `Slot` (cùng tên thuộc tính, `code` là thuộc tính của `Slot`)."""

    code: str = Field(description="Mã ô block-bay-row-tier, ví dụ F5-31-2-3.")
    block_code: str = Field(description="Mã block, ví dụ F5.")
    bay: int = Field(description="Bay, đánh số từ 1.")
    row: int = Field(description="Row, đánh số từ 1.")
    tier: int = Field(description="Tier, đánh số từ 1 (tier 1 ở dưới cùng).")

    @classmethod
    def from_slot(cls, slot: Slot) -> SlotSchema:
        return cls(
            code=slot.code,
            block_code=slot.block_code,
            bay=slot.bay,
            row=slot.row,
            tier=slot.tier,
        )
