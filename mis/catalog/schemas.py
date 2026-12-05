"""Schema vào/ra của API `catalog` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo.
"""

from datetime import datetime

from ninja import Field
from ninja import Schema

from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone


class BlockOut(Schema):
    """Một block của bãi với nhóm trường bố cục. Ô là giá trị ảo (block, bay, row,
    tier đánh số từ 1), không có danh sách ô."""

    code: str = Field(description="Mã block: F1-F12, H1-H12. Không sửa được.")
    rows: int = Field(description="Số row (1-99).")
    bays: int = Field(description="Số bay (1-99).")
    tiers: int = Field(description="Số tier (1-99).")
    tier_limit: int = Field(
        description="Giới hạn tier: không xếp cao hơn tier này (1 đến `tiers`).",
    )
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    special_zone: SpecialZone = Field(description="Khu đặc biệt: không, Reefer, DG.")
    reefer_plugs: int = Field(
        description=(
            "Số ổ cắm reefer: 0 khi khu đặc biệt khác REEFER; tối đa rows x bays x "
            "tier_limit."
        ),
    )
    layout_version: int = Field(
        description="Gửi lại khi sửa bố cục (PATCH); tăng mỗi lần bố cục đổi.",
    )
    is_code_locked: bool = Field(
        description=(
            "Mã block đã được dùng: đã từng có container đặt hay dời vào block này. "
            "Mã block không bao giờ sửa được qua API; cờ chỉ để biết mã đã được dùng."
        ),
    )


class BlockListOut(Schema):
    """Mọi block của bãi, sắp theo vị trí: F1…F12 rồi H1…H12."""

    items: list[BlockOut]
    count: int = Field(description="Số block.")


class EquipmentOut(Schema):
    """Một thiết bị (STS hoặc RTG) kèm các block RTG phụ trách."""

    id: int = Field(description="Id thiết bị (gửi làm `rtg_id` khi Chuyển RTG).")
    code: str = Field(
        description=(
            "Mã thiết bị, duy nhất: chữ hoa, số, `-`, 2-20 ký tự (vd. QC15, RTG-07)."
        ),
    )
    type: EquipmentType = Field(
        description="Loại: STS (cẩu bờ) hoặc RTG (cẩu bãi). Không đổi được.",
    )
    status: EquipmentStatus = Field(description="Trạng thái: hoạt động hoặc bảo trì.")
    version: int = Field(
        description=(
            "Gửi lại khi sửa mã (PATCH) hay gán block (PUT …/blocks); tăng mỗi lần mã, "
            "trạng thái hoặc tập block phụ trách đổi."
        ),
    )
    blocks: list[str] = Field(
        description=(
            "Mã các block RTG này phụ trách, theo vị trí F1…F12 rồi H1…H12. STS luôn "
            "rỗng. RTG bảo trì vẫn giữ block."
        ),
    )


class EquipmentListOut(Schema):
    """Mọi thiết bị: STS trước RTG, trong mỗi loại theo mã."""

    items: list[EquipmentOut]
    count: int = Field(description="Số thiết bị.")


class VesselVisitOut(Schema):
    """Một chuyến tàu: tên tàu, số chuyến, hãng tàu, bến và lịch (UTC)."""

    id: int = Field(description="Id của chuyến; dùng trên đường dẫn khi sửa.")
    vessel_name: str = Field(description="Tên tàu, chữ hoa (vd. MSC ANNA).")
    voyage_no: str = Field(
        description=(
            "Số chuyến, chữ hoa (vd. 245N). Cặp tên tàu + số chuyến là duy nhất."
        ),
    )
    line: str = Field(description="Hãng tàu.")
    berth: int = Field(description="Bến: 1 hoặc 2.")
    eta: datetime = Field(description="ETA, giờ tàu dự kiến đến (UTC).")
    etb: datetime = Field(description="ETB, giờ tàu dự kiến cập bến (UTC).")
    etd: datetime = Field(description="ETD, giờ tàu dự kiến rời bến (UTC).")
    cutoff: datetime = Field(
        description=(
            "Cut-off nhận hàng xuất (UTC), trước ETB. Còn ≤ `cutoff_warning_hours` "
            "của GET /api/meta thì màn Tàu/chuyến cảnh báo."
        ),
    )
    version: int = Field(
        description="Gửi lại khi sửa (PATCH); tăng mỗi lần chuyến đổi.",
    )
    cancelled_at: datetime | None = Field(
        description=(
            "Thời điểm hủy chuyến (UTC); rỗng là chuyến còn dùng được. Chuyến đã hủy "
            "không sửa được, không chọn được ở K2 hay import."
        ),
    )
