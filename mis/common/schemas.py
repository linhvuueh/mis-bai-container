"""Schema vào/ra của API `common` (JSON snake_case, enum chữ HOA)."""

from datetime import datetime

from ninja import Field
from ninja import Schema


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


class SessionOut(Schema):
    """Hạn phiên: SPA tính giờ còn lại theo `expires_at` trừ `server_now` (không lấy
    đồng hồ máy khách làm mốc)."""

    expires_at: datetime
    server_now: datetime
