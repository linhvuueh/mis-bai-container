"""Schema vào/ra của API `yard` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
giá trị của bố cục (cận, giới hạn tier, số ổ reefer) kiểm ở `catalog/rules/layout.py`,
lỗi theo tên trường.
"""

from ninja import Field
from ninja import Schema
from pydantic import StrictInt

from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone


class BlockLayoutPatchIn(Schema):
    """Sửa bố cục một block: chỉ gửi trường muốn đổi; bỏ qua (hoặc null) là giữ
    nguyên. Không cần lý do.

    Không sửa được mã block: trường `code` (hay trường lạ khác) gửi kèm bị bỏ qua. Số
    phải là số nguyên JSON (`"4"`, `4.0`, `true` là 422).
    """

    layout_version: StrictInt = Field(
        description=(
            "`layout_version` đọc được lần trước; khác bản hiện tại thì 409 "
            "STALE_VERSION."
        ),
    )
    rows: StrictInt | None = Field(None, description="Số row (1-99).")
    bays: StrictInt | None = Field(None, description="Số bay (1-99).")
    tiers: StrictInt | None = Field(None, description="Số tier (1-99).")
    tier_limit: StrictInt | None = Field(
        None,
        description="Giới hạn tier, từ 1 đến số tier sau khi sửa.",
    )
    direction: BlockDirection | None = Field(None, description="Hướng hàng.")
    special_zone: SpecialZone | None = Field(None, description="Khu đặc biệt.")
    reefer_plugs: StrictInt | None = Field(
        None,
        description=(
            "Số ổ cắm reefer: 0 khi khu đặc biệt (sau khi sửa) khác REEFER; với REEFER "
            "từ 0 đến rows x bays x tier_limit."
        ),
    )
