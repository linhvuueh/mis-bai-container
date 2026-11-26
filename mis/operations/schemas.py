"""Schema vào/ra của API `operations` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
mã thiết bị (định dạng, trùng) kiểm ở `catalog/rules/equipment.py` và services, luật
tàu/chuyến (định dạng, thứ tự thời gian, trùng) ở `catalog/rules/vessel_visit.py` và
services; lỗi theo tên trường. Schema ra của thiết bị và chuyến nằm ở
`catalog/schemas.py` (dùng chung với `GET /api/equipment`, `GET /api/vessel-visits`).
"""

from typing import Annotated

from ninja import Field
from ninja import P
from ninja import PathEx
from ninja import Schema
from pydantic import StrictInt
from pydantic import StringConstraints
from pydantic import WithJsonSchema

from mis.catalog.rules.equipment import BLOCK_CODE_MAX_LENGTH
from mis.catalog.rules.equipment import BLOCKS_MAX_ITEMS
from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.vessel_visit import LINE_MAX_LENGTH
from mis.catalog.rules.vessel_visit import VESSEL_NAME_MAX_LENGTH
from mis.catalog.rules.vessel_visit import VOYAGE_NO_MAX_LENGTH
from mis.common.pagination import MAX_LIMIT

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


# ---------------------------------------------------------------------------
# Tàu/chuyến (story 2.3).
# ---------------------------------------------------------------------------

# Cận trên của `offset`: `offset + limit` phải vừa bigint của PostgreSQL (vượt thì 422,
# không 500), như danh sách tài khoản.
MAX_OFFSET = 2**63 - 1 - MAX_LIMIT

# Id chuyến trên đường dẫn: số dương vừa bigint của PostgreSQL. Ngoài khoảng thì 422,
# không 500; trong khoảng mà không có chuyến thì 404.
MAX_VESSEL_VISIT_ID = 2**63 - 1
VesselVisitIdPath = PathEx[int, P(ge=1, le=MAX_VESSEL_VISIT_ID)]

VESSEL_NAME_DESCRIPTION = (
    f"Tên tàu, 1-{VESSEL_NAME_MAX_LENGTH} ký tự (vd. MSC ANNA). Bỏ khoảng trắng "
    "đầu/cuối, gộp khoảng trắng giữa, lưu chữ hoa."
)
VOYAGE_NO_DESCRIPTION = (
    f"Số chuyến, 1-{VOYAGE_NO_MAX_LENGTH} ký tự: chữ không dấu, số, `-`, `/`, có ít "
    "nhất một chữ hoặc số (vd. 245N). Bỏ khoảng trắng đầu/cuối, lưu chữ hoa. Tàu đã có "
    "chuyến cùng số chuyến (kể cả khác hoa thường): 422 ở `voyage_no`."
)
LINE_DESCRIPTION = (
    f"Hãng tàu, 1-{LINE_MAX_LENGTH} ký tự; bỏ khoảng trắng đầu/cuối, giữ nguyên chữ."
)
BERTH_DESCRIPTION = "Bến: 1 (QC15-QC17, phía F) hoặc 2 (QC18-QC21, phía H)."
MOMENT_DESCRIPTION = (
    "Ngày giờ ISO-8601 có múi giờ (vd. 2026-11-15T14:00:00+07:00); không có múi giờ "
    "thì 422. Lưu và trả về theo UTC, tới mili-giây (phần lẻ nhỏ hơn bị cắt)."
)
ETA_DESCRIPTION = "ETA, giờ tàu dự kiến đến. " + MOMENT_DESCRIPTION
ETB_DESCRIPTION = (
    "ETB, giờ tàu dự kiến cập bến: bằng hoặc sau ETA (sai thì 422 ở `etb`). "
    + MOMENT_DESCRIPTION
)
ETD_DESCRIPTION = (
    "ETD, giờ tàu dự kiến rời bến: bằng hoặc sau ETB (sai thì 422 ở `etd`). "
    + MOMENT_DESCRIPTION
)
CUTOFF_DESCRIPTION = (
    "Cut-off nhận hàng xuất: trước ETB (bằng hoặc sau ETB thì 422 ở `cutoff`). "
    + MOMENT_DESCRIPTION
)
# Thời điểm vào là chuỗi (OpenAPI ghi `date-time`): luật ISO-8601 có múi giờ nằm ở
# `catalog/rules/vessel_visit.py` (import dùng lại), không để pydantic nhận cả số giây
# epoch hay giờ không có múi giờ.
IsoMoment = Annotated[str, WithJsonSchema({"type": "string", "format": "date-time"})]


class VesselVisitListQuery(Schema):
    """Tham số query của `GET /api/vessel-visits`."""

    limit: int = Field(MAX_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)
    open: bool | None = Field(
        None,
        description=(
            "`true`: chỉ chuyến còn trước cut-off (cut-off sau giờ máy chủ), sắp theo "
            "cut-off tăng; `count` cũng chỉ đếm các chuyến đó. Không truyền hoặc "
            "`false`: mọi chuyến, theo ETA tăng."
        ),
    )


class VesselVisitCreateIn(Schema):
    """Thêm một chuyến: mọi trường bắt buộc. Không cần lý do."""

    vessel_name: str = Field(description=VESSEL_NAME_DESCRIPTION)
    voyage_no: str = Field(description=VOYAGE_NO_DESCRIPTION)
    line: str = Field(description=LINE_DESCRIPTION)
    berth: StrictInt = Field(description=BERTH_DESCRIPTION)
    eta: IsoMoment = Field(description=ETA_DESCRIPTION)
    etb: IsoMoment = Field(description=ETB_DESCRIPTION)
    etd: IsoMoment = Field(description=ETD_DESCRIPTION)
    cutoff: IsoMoment = Field(description=CUTOFF_DESCRIPTION)


class VesselVisitUpdateIn(Schema):
    """Sửa một chuyến: chỉ gửi trường muốn đổi; bỏ qua (hoặc null) là giữ nguyên. Luật
    kiểm trên bản sau khi sửa. Trường lạ (vd. `id`) gửi kèm bị bỏ qua. Không cần lý
    do."""

    version: StrictInt = Field(
        description="`version` đọc được lần trước; khác bản hiện tại thì 409 "
        "STALE_VERSION.",
    )
    vessel_name: str | None = Field(None, description=VESSEL_NAME_DESCRIPTION)
    voyage_no: str | None = Field(None, description=VOYAGE_NO_DESCRIPTION)
    line: str | None = Field(None, description=LINE_DESCRIPTION)
    berth: StrictInt | None = Field(None, description=BERTH_DESCRIPTION)
    eta: IsoMoment | None = Field(None, description=ETA_DESCRIPTION)
    etb: IsoMoment | None = Field(None, description=ETB_DESCRIPTION)
    etd: IsoMoment | None = Field(None, description=ETD_DESCRIPTION)
    cutoff: IsoMoment | None = Field(None, description=CUTOFF_DESCRIPTION)
