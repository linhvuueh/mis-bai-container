"""Luật của sửa tồn bãi (story 4.9 phần A; FR-15, AD-4, NFR-06).

- `CorrectionKind`: ba kiểu sửa. `MOVE` dời container từ ô hiện tại (`expected_slot`)
  sang ô mới (`slot`); `PLACE` ghi nhận container đang thực sự nằm ở `slot`; `REMOVE`
  gỡ container khỏi bãi (`expected_slot` là ô hiện tại).
- `field_errors`: trường thừa hoặc thiếu theo kiểu sửa (422 tại trường đó).
- Câu lỗi và câu của lý do tạm dừng mà `operations.services.correct_inventory_core`
  dùng.

Python thuần: không import django.
"""

from __future__ import annotations

from enum import StrEnum

from mis.common.rules.reason import REASON_MAX_LENGTH


class CorrectionKind(StrEnum):
    """Kiểu sửa tồn bãi."""

    MOVE = "MOVE"
    PLACE = "PLACE"
    REMOVE = "REMOVE"


# Tên trường của body (lỗi 422 theo trường).
CONTAINER_NUMBER = "container_number"
SLOT = "slot"
EXPECTED_SLOT = "expected_slot"

# Trường mỗi kiểu sửa cần (có giá trị) và không được gửi (phải null hoặc vắng).
REQUIRED_FIELDS: dict[CorrectionKind, frozenset[str]] = {
    CorrectionKind.MOVE: frozenset({SLOT, EXPECTED_SLOT}),
    CorrectionKind.PLACE: frozenset({SLOT}),
    CorrectionKind.REMOVE: frozenset({EXPECTED_SLOT}),
}
SLOT_FIELDS = (SLOT, EXPECTED_SLOT)

FIELD_REQUIRED = "Cần trường này khi sửa kiểu {kind}."
FIELD_NOT_ALLOWED = "Không gửi trường này khi sửa kiểu {kind}."
SAME_SLOT = "Ô mới trùng ô hiện tại {slot}. Chọn ô khác."
ALREADY_THERE = "Container {number} đang ở ô {slot}."
NOT_REGISTERED = "Container {number} chưa có trong hệ thống. Đăng ký qua import trước."
# 409 `STALE_VERSION`: container không còn ở ô bên gọi thấy.
STALE_SLOT = "Container {number} không còn ở {slot}. Tải lại ô."
# 409 `INVALID_TRANSITION`.
ORDER_IN_PROGRESS = (
    "Container đang được lệnh {code} làm. Báo sự cố hoặc hủy lệnh trước."
)
TRUCK_AT_GATE = (
    "Xe chở container này đang làm thủ tục ở cổng vào (lệnh {code}). Đợi xe vào cổng "
    "xong rồi sửa tồn bãi."
)
ORDER_PENDING = "Container còn lệnh {code}. Hủy lệnh trước."
# Lý do `HC_1` của lệnh giữ chỗ ở ô đích sửa.
SLOT_NOW_OCCUPIED = "Ô {slot} có container sau khi sửa tồn bãi."
# Lý do `HC_2` của lệnh có ô giữ chỗ tựa lên ô container vừa rời.
ORPHANED_BY_CORRECTION = "Ô giữ chỗ mất chỗ tựa do sửa tồn bãi container {number}."


# Lý do hủy lệnh đưa container vào bãi khi "Ghi nhận" container đã ở trong bãi.
ENTRY_CANCELLED = "Sửa tồn bãi: container đã ở trong bãi. {reason}"


def entry_cancel_reason(reason: str) -> str:
    """Lý do ghi ở lệnh `DISCHARGE`/`YARD_IN` bị hủy khi "Ghi nhận" container chờ vào
    bãi (retro Epic 6 B5), kèm lý do sửa tồn bãi; cắt ở `REASON_MAX_LENGTH`."""
    return ENTRY_CANCELLED.format(reason=reason)[:REASON_MAX_LENGTH]


def field_errors(
    kind: CorrectionKind,
    values: dict[str, str | None],
) -> dict[str, list[str]]:
    """Lỗi theo trường của `slot`/`expected_slot` cho kiểu sửa `kind`: thiếu trường
    cần hay gửi trường không dùng (null, rỗng hoặc chỉ khoảng trắng là không gửi). Rỗng
    khi đạt. Định dạng mã ô kiểm sau, ở services (`Slot.parse`)."""
    kind = CorrectionKind(kind)
    required = REQUIRED_FIELDS[kind]
    errors: dict[str, list[str]] = {}
    for name in SLOT_FIELDS:
        present = bool((values.get(name) or "").strip())
        if name in required and not present:
            errors[name] = [FIELD_REQUIRED.format(kind=kind.value)]
        elif name not in required and present:
            errors[name] = [FIELD_NOT_ALLOWED.format(kind=kind.value)]
    return errors
