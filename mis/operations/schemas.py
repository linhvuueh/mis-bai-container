"""Schema vào/ra của API `operations` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
mã thiết bị (định dạng, trùng) kiểm ở `catalog/rules/equipment.py` và services, lỗi
theo tên trường. Schema ra của thiết bị nằm ở `catalog/schemas.py` (dùng chung với
`GET /api/equipment`).
"""

from typing import Annotated

from ninja import Field
from ninja import Schema
from pydantic import StrictInt
from pydantic import StringConstraints

from mis.catalog.rules.equipment import BLOCK_CODE_MAX_LENGTH
from mis.catalog.rules.equipment import BLOCKS_MAX_ITEMS
from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.rules.equipment import EquipmentType

# Một mã block trong body gán block: chuỗi tối đa `BLOCK_CODE_MAX_LENGTH` ký tự.
BlockCode = Annotated[str, StringConstraints(max_length=BLOCK_CODE_MAX_LENGTH)]

CODE_DESCRIPTION = (
    "Mã thiết bị: chữ, số, `-`, 2-20 ký tự (vd. QC15, RTG-07). Nhận chữ thường và "
    "khoảng trắng đầu/cuối; lưu chữ hoa. Trùng mã đã có (kể cả khác hoa thường): 422 ở "
    "`code`."
)


class EquipmentCreateIn(Schema):
    """Thêm một thiết bị: mã và loại. Trạng thái bắt đầu là ACTIVE."""

    code: str = Field(description=CODE_DESCRIPTION)
    type: EquipmentType = Field(
        description="Loại: STS hoặc RTG. Chọn khi thêm, không đổi được sau.",
    )


class EquipmentUpdateIn(Schema):
    """Sửa mã một thiết bị. Không đổi được loại: trường `type` (hay trường lạ khác)
    gửi kèm bị bỏ qua. Không cần lý do."""

    version: StrictInt = Field(
        description="`version` đọc được lần trước; khác bản hiện tại thì 409 "
        "STALE_VERSION.",
    )
    code: str | None = Field(
        None,
        description=CODE_DESCRIPTION + " Bỏ qua (hoặc null) là giữ nguyên.",
    )


class EquipmentStatusIn(Schema):
    """Chuyển trạng thái thiết bị. Không cần lý do."""

    status: EquipmentStatus = Field(
        description=(
            "Trạng thái mới. Đang ở đúng trạng thái này thì 409 INVALID_TRANSITION."
        ),
    )


class RtgBlocksIn(Schema):
    """Tập block mới của một RTG, thay hẳn tập cũ."""

    version: StrictInt = Field(
        description="`version` của RTG đọc được lần trước; khác bản hiện tại thì 409 "
        "STALE_VERSION.",
    )
    blocks: list[BlockCode] = Field(
        max_length=BLOCKS_MAX_ITEMS,
        description=(
            "Mã block, đúng như danh sách block (vd. F5). Mã trùng tính một lần; rỗng "
            "là bỏ gán hết. Block đang do RTG khác phụ trách thì chuyển sang RTG này. "
            f"Mã không có trong bãi: 422 ở `blocks`. Tối đa {BLOCKS_MAX_ITEMS} mã, mỗi "
            f"mã tối đa {BLOCK_CODE_MAX_LENGTH} ký tự."
        ),
    )
