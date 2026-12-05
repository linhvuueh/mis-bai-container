"""Luật dữ liệu cá nhân của lượt xe (NFR-17, AD-10, AD-21; story 5.10 phần A).

- `mask_plate`: bản che của biển số cho vai trò không được xem đầy đủ (Quản lý ở D6).
- `shows_personal_data`: vai trò nào nhận biển số, tên tài xế, ảnh đầy đủ (GATE và Điều
  độ/Quản trị; vai trò khác nhận bản che, mặc định là che).
- `view_full_audit`: `after` của nhật ký "xem đầy đủ" (`TRUCK_VISIT_VIEW_FULL`): chỉ tên
  các trường đã thật sự trả, không bao giờ giá trị.

Python thuần: không import django.
"""

from __future__ import annotations

from typing import Any

from mis.common.roles import Role

PLATE_MASK = "***"
# Giữ tối đa chừng này ký tự đầu (tới hết dấu `-` đầu tiên nếu nó nằm trong đó).
PLATE_MAX_HEAD = 4
# Không có dấu `-`: giữ chừng này ký tự đầu.
PLATE_KEPT_HEAD = 3
# Giữ chừng này ký tự chữ/số cuối.
PLATE_KEPT_TAIL = 2
# Phải che ít nhất chừng này ký tự chữ/số, không thì che hết (`***`).
PLATE_MIN_HIDDEN = 2
PLATE_SERIES_SEPARATOR = "-"
# Một dấu phân cách đứng ngay trước đuôi được giữ cùng đuôi (`51C-123.45` →
# `51C-***.45`).
PLATE_TAIL_SEPARATORS = frozenset(".- ")

# Trường dữ liệu cá nhân của chi tiết lượt xe (D6), theo thứ tự ghi nhật ký.
PERSONAL_FIELDS = ("plate_no", "driver_name", "photos")


def mask_plate(plate: str) -> str:
    """Bản che của biển số: phần đầu, `***`, rồi 2 ký tự chữ/số cuối (kèm một dấu phân
    cách đứng ngay trước chúng): `51C-123.45` → `51C-***.45`, `51C-12345` →
    `51C-***45`, `51C12345` → `51C***45`.

    Phần đầu: tới hết dấu `-` đầu tiên nhưng tối đa 4 ký tự (`ABCDEFGHIJ-123` →
    `ABCD***23`); không có `-` thì 3 ký tự đầu. Che được ít hơn 2 ký tự chữ/số (biển
    ngắn hay lạ, vd. `51C-12`, `AB-123`) thì trả `***`.
    """
    dash = plate.find(PLATE_SERIES_SEPARATOR)
    head_length = min(dash + 1, PLATE_MAX_HEAD) if dash >= 0 else PLATE_KEPT_HEAD
    alnum_positions = [index for index, char in enumerate(plate) if char.isalnum()]
    if len(alnum_positions) < PLATE_KEPT_TAIL:
        return PLATE_MASK
    tail_start = alnum_positions[-PLATE_KEPT_TAIL]
    if tail_start - 1 >= head_length and plate[tail_start - 1] in PLATE_TAIL_SEPARATORS:
        tail_start -= 1
    hidden = sum(char.isalnum() for char in plate[head_length:tail_start])
    if hidden < PLATE_MIN_HIDDEN:
        return PLATE_MASK
    return f"{plate[:head_length]}{PLATE_MASK}{plate[tail_start:]}"


def shows_personal_data(role: object) -> bool:
    """Vai trò nhận biển số, tên tài xế, ảnh đầy đủ: GATE và Điều độ/Quản trị. Vai trò
    khác (Quản lý, giá trị lạ) nhận bản che."""
    return role in (Role.GATE, Role.DISPATCHER_ADMIN)


def view_full_audit(fields: list[str]) -> dict[str, Any]:
    """`after` của nhật ký `TRUCK_VISIT_VIEW_FULL`: tên các trường dữ liệu cá nhân đã
    thật sự trả (theo thứ tự `PERSONAL_FIELDS`), không có giá trị."""
    unknown = set(fields) - set(PERSONAL_FIELDS)
    if unknown:
        msg = f"Trường lạ trong nhật ký xem đầy đủ: {sorted(unknown)}."
        raise ValueError(msg)
    return {"fields": [name for name in PERSONAL_FIELDS if name in fields]}
