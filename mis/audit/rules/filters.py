"""Luật của bộ lọc danh sách nhật ký (`GET /api/audit-entries`).

Bộ lọc mơ hồ bị từ chối thay vì trả kết quả lẫn lộn hoặc rỗng mà không báo:
- id tác nhân phải đi kèm loại tác nhân (id của USER và API_KEY có thể trùng nhau);
- id đối tượng phải đi kèm loại đối tượng (id của User và Block có thể trùng nhau);
- `from` phải trước `to` (khoảng nửa mở [from, to)).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

ACTOR_KIND_REQUIRED = "Chọn loại tác nhân khi lọc theo id tác nhân."
OBJECT_TYPE_REQUIRED = "Chọn loại đối tượng khi lọc theo id đối tượng."
TO_NOT_AFTER_FROM = "Thời điểm kết thúc phải sau thời điểm bắt đầu."


def check_filters(  # noqa: PLR0913 (đủ các bộ lọc, gọi bằng tên)
    *,
    actor_kind: object,
    actor_id: int | None,
    object_type: str | None,
    object_id: int | None,
    from_: datetime | None,
    to: datetime | None,
) -> dict[str, list[str]]:
    """Lỗi theo tên trường của API; dict rỗng là bộ lọc hợp lệ."""
    fields: dict[str, list[str]] = {}
    if actor_id is not None and actor_kind is None:
        fields["actor_kind"] = [ACTOR_KIND_REQUIRED]
    if object_id is not None and object_type is None:
        fields["object_type"] = [OBJECT_TYPE_REQUIRED]
    if from_ is not None and to is not None and from_ >= to:
        fields["to"] = [TO_NOT_AFTER_FROM]
    return fields
