"""Luật ghi idempotent (AD-26): băm yêu cầu và hạn giữ bản ghi.

Một yêu cầu mang `Idempotency-Key` được nhận diện bằng (người gửi, route, key); `route`
là thao tác + id đối tượng đã phân tích (vd. `lock_account/12`), không phải đường dẫn
thô, nên cùng key viết id khác (`007`) vẫn là một key.
Gửi lại cùng key thì so `request_hash`: cùng hash là cùng yêu cầu (trả lại phản hồi đã
lưu), khác hash là dùng lại key cho yêu cầu khác (422 `IDEMPOTENCY_MISMATCH`).

Python thuần: giờ hiện tại do services truyền vào (rules không đọc giờ hệ thống).
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    from datetime import datetime

# Bản ghi giữ 24 giờ; quá hạn thì coi như chưa có (kiểm lúc đọc). `worker-tasks` xóa bản
# ghi quá hạn lúc khởi động và mỗi MIS_PURGE_INTERVAL_SECONDS (NFR-17, story 2.10).
RECORD_TTL = timedelta(hours=24)

# Mã HTTP được lưu để trả lại: chỉ 2xx.
SUCCESS_MIN = 200
SUCCESS_MAX = 299


def canonical_json(body: Any) -> str:
    """JSON chuẩn hóa của body: khóa sắp xếp, không khoảng trắng thừa, chỉ ký tự ASCII
    (ký tự khác viết dạng `\\uXXXX`), nên hai body cùng nội dung cho cùng một chuỗi."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def request_hash(method: str, route: str, body: Any) -> str:
    """SHA-256 (hex) của method + route (thao tác + id) + JSON chuẩn hóa của body.
    Không có body thì `body` là None."""
    raw = f"{method.upper()}\n{route}\n{canonical_json(body)}"
    return hashlib.sha256(raw.encode("ascii", errors="backslashreplace")).hexdigest()


def is_expired(
    created_at: datetime,
    now: datetime,
    ttl: timedelta = RECORD_TTL,
) -> bool:
    """Bản ghi đã quá `ttl` (mặc định 24 giờ) kể từ lúc tạo: coi như không có."""
    return now - created_at > ttl


def is_success(status: int) -> bool:
    return SUCCESS_MIN <= status <= SUCCESS_MAX
