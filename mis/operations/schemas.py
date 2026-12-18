"""Schema vào/ra của API `operations` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
mã thiết bị (định dạng, trùng) kiểm ở `catalog/rules/equipment.py` và services, luật
tàu/chuyến (định dạng, thứ tự thời gian, trùng) ở `catalog/rules/vessel_visit.py` và
services; lỗi theo tên trường. Schema ra của thiết bị và chuyến nằm ở
`catalog/schemas.py` (dùng chung với `GET /api/equipment`, `GET /api/vessel-visits`).
"""

import datetime as dt
from typing import Annotated
from typing import Any
from typing import Literal

from ninja import Field
from ninja import P
from ninja import PathEx
from ninja import Schema
from pydantic import AliasChoices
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
from mis.catalog.schemas import VesselVisitOut
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.rules.shifts import Shift
from mis.common.rules.slot import MAX_NUMBER
from mis.common.rules.slot import MIN_NUMBER
from mis.common.schemas import SlotSchema
from mis.operations.rules.inventory_correction import CorrectionKind
from mis.operations.rules.vessel_plan import PlanStatus
from mis.operations.rules.work_order import AttentionAction
from mis.operations.rules.work_order import AttentionKind
from mis.operations.rules.work_order import CabinOutcome
from mis.operations.rules.work_order import IncidentKind
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import ReassignMode
from mis.operations.rules.work_order import TargetSource
from mis.optimization.schemas import OptimizerInfoOut
from mis.optimization.schemas import OptimizerJobOut
from mis.yard.services import SlotState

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


class VesselVisitRowOut(VesselVisitOut):
    """Một chuyến của danh sách D4: các trường của chuyến kèm số lệnh (story 6.1 phần
    A)."""

    order_count: int | None = Field(
        description=(
            "Số lệnh chưa hủy thuộc các kế hoạch tàu của chuyến (lệnh dỡ/xếp sinh từ "
            "import danh sách). Chỉ Điều độ/Quản trị và Quản lý nhận số; vai trò khác "
            "nhận null."
        ),
    )


class VesselVisitRowPageOut(Schema):
    """Một trang chuyến kèm số lệnh, theo ETA tăng, rồi tên tàu, số chuyến (`open=true`:
    theo cut-off tăng)."""

    items: list[VesselVisitRowOut]
    count: int = Field(description="Tổng số chuyến (mọi trang).")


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


# ---------------------------------------------------------------------------
# Phân công RTG theo ca (story 4.1 phần A).
# ---------------------------------------------------------------------------

# Id trên đường dẫn và trong body: số dương vừa bigint của PostgreSQL. Ngoài khoảng thì
# 422, không 500; trong khoảng mà không có thì 404 (đường dẫn) hoặc 422 (body).
MAX_ID = 2**63 - 1
ShiftAssignmentIdPath = PathEx[int, P(ge=1, le=MAX_ID)]
DATE_DESCRIPTION = (
    "Ngày bắt đầu ca (YYYY-MM-DD) theo giờ địa phương của cảng (múi giờ "
    "MIS_TIME_ZONE). Ca đêm qua nửa đêm thuộc ngày bắt đầu ca: sau nửa đêm, trước giờ "
    "bắt đầu ca ngày, là ca đêm của hôm trước."
)
SHIFT_DESCRIPTION = (
    "Ca: DAY (từ giờ bắt đầu ca ngày MIS_DAY_SHIFT_START tới giờ bắt đầu ca đêm) hoặc "
    "NIGHT (từ giờ bắt đầu ca đêm MIS_NIGHT_SHIFT_START tới giờ bắt đầu ca ngày hôm "
    "sau), theo giờ địa phương của cảng."
)


class ShiftAssignmentCreateIn(Schema):
    """Giao một RTG cho một Lái RTG trong một ca. Không cần lý do."""

    user_id: int = Field(
        ge=1,
        le=MAX_ID,
        description=(
            "Id tài khoản Lái RTG. Không có tài khoản hoặc không phải Lái RTG: 422 ở "
            "`user_id`. Người đã có RTG khác trong ca đó: 409 SHIFT_TAKEN."
        ),
    )
    rtg_code: str = Field(
        description=(
            "Mã RTG (không phân biệt hoa thường, vd. RTG-07). Không có hoặc không phải "
            "RTG: 422 ở `rtg_code`. RTG đang bảo trì vẫn gán được. RTG đã có người "
            "trong ca đó: 409 SHIFT_TAKEN."
        ),
    )
    date: dt.date = Field(
        description=DATE_DESCRIPTION + " Ca đã kết thúc: 422 ở `date`.",
    )
    shift: Shift = Field(
        description=SHIFT_DESCRIPTION,
    )


class ShiftAssignmentListQuery(Schema):
    """Tham số query của `GET /api/shift-assignments`."""

    user_id: int | None = Field(
        None,
        ge=1,
        le=MAX_ID,
        description=(
            "Chỉ phân công của tài khoản này. Lái RTG luôn chỉ nhận phân công của "
            "chính mình, bất kể giá trị này."
        ),
    )
    from_date: dt.date | None = Field(
        None,
        description=(
            "Từ ngày này (YYYY-MM-DD, ngày bắt đầu ca). Không truyền: ngày của ca hiện "
            "tại."
        ),
    )


class ShiftAssignmentRemoveIn(Schema):
    """Body của bỏ gán. Không gửi body (hoặc body null) cũng là thiếu lý do: 422
    REASON_REQUIRED."""

    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(
        None,
        description=(
            "Lý do bỏ gán, bắt buộc, tối đa 500 ký tự (bỏ khoảng trắng đầu/cuối); "
            "thiếu hoặc rỗng thì 422 REASON_REQUIRED. Ghi vào nhật ký kiểm toán."
        ),
    )


class ShiftUserOut(Schema):
    id: int
    name: str = Field(description="Tên hiển thị (chưa có tên thì tên đăng nhập).")


class ShiftAssignmentOut(Schema):
    """Một phân công RTG theo ca."""

    id: int
    user: ShiftUserOut = Field(description="Lái RTG được gán.")
    rtg_code: str
    rtg_status: EquipmentStatus = Field(
        description="Trạng thái hiện tại của RTG: hoạt động hoặc bảo trì.",
    )
    date: dt.date = Field(description=DATE_DESCRIPTION)
    shift: Shift
    shift_label: str = Field(description='"Ca ngày" hoặc "Ca đêm".')
    removable: bool = Field(
        description=(
            "Ca chưa kết thúc (POST …/remove còn nhận). Không phản ánh quyền của người "
            "gọi: chỉ Điều độ/Quản trị được bỏ gán (`permissions` của GET /api/me)."
        ),
    )


class ShiftAssignmentListOut(Schema):
    """Phân công theo ngày, ca (ngày trước đêm), rồi mã RTG."""

    items: list[ShiftAssignmentOut]
    count: int = Field(description="Số phân công.")


# ---------------------------------------------------------------------------
# Dời container bằng bộ chọn ô (story 4.3 phần A).
# ---------------------------------------------------------------------------

# Cận độ dài của mã ô gõ tay (`F5-31-2-3` dài nhất 12 ký tự; chừa khoảng trắng hai đầu).
SLOT_CODE_MAX_LENGTH = 32
CONTAINER_ID_DESCRIPTION = (
    "Id lượt container (trong bãi). Không có lượt: 404. Lượt không nằm trong bãi: 409 "
    "INVALID_TRANSITION."
)


class TransferSlotsQuery(Schema):
    """Tham số query của `GET /api/work-orders/transfer-slots`."""

    container_id: int = Field(ge=1, le=MAX_ID, description=CONTAINER_ID_DESCRIPTION)
    block: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=BLOCK_CODE_MAX_LENGTH,
        ),
    ] = Field(
        description=(
            "Mã block muốn xem (không phân biệt hoa thường, vd. F6); mọi block đều "
            "chọn được. Không có trong bãi: 422 ở `block`."
        ),
    )
    bay: int = Field(
        ge=MIN_NUMBER,
        le=MAX_NUMBER,
        description="Bay muốn xem, đánh số từ 1. Ngoài số bay của block: 422 ở `bay`.",
    )


class TransferSlotCheckQuery(Schema):
    """Tham số query của `GET /api/work-orders/transfer-slots/check`."""

    container_id: int = Field(ge=1, le=MAX_ID, description=CONTAINER_ID_DESCRIPTION)
    slot: str = Field(
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Mã ô gõ tay, dạng block-bay-row-tier (vd. F6-12-3-1; nhận chữ thường và "
            "khoảng trắng hai đầu). Sai dạng, block không có, hoặc bay, row, tier "
            "ngoài block: 422 ở `slot` kèm câu."
        ),
    )


class SlotIssueOut(Schema):
    """Một lý do ô không đạt."""

    code: str = Field(
        description=(
            "`HC-1`…`HC-8` (ràng buộc cứng, câu của nhân HC); `SOURCE` (ô container "
            "đang nằm); `ORDER_BLOCKED` (ô ngay dưới đang giữ chỗ cho một lệnh đang "
            "tạm dừng)."
        ),
    )
    message: str = Field(description="Câu tiếng Việt cho người đọc.")


class TransferSlotOut(Schema):
    """Đánh giá một ô làm ô đích dời container. Chỉ để gợi ý: máy chủ kiểm lại lúc
    tạo lệnh (`POST /api/work-orders/transfers`)."""

    slot: SlotSchema
    state: SlotState = Field(
        description=(
            "EMPTY: ô trống; OCCUPIED: có container; RESERVED: đang giữ chỗ cho một "
            "lệnh; SOURCE: container đang nằm ở ô này."
        ),
    )
    eligible: bool = Field(description="Ô đạt (không có lý do nào trong `violations`).")
    violations: list[SlotIssueOut] = Field(
        description="Lý do không đạt, mã HC theo số tăng; rỗng khi ô đạt.",
    )
    rests_on: int | None = Field(
        description=(
            "Id lệnh giữ chỗ ở ô ngay dưới (lệnh mới sẽ phụ thuộc lệnh đó); không có "
            "thì null."
        ),
    )
    warning: str | None = Field(
        None,
        description=(
            "Cảnh báo khi chọn ô này (vẫn chọn được). Chỉ có ở bộ chọn ô Sửa ô đích: "
            "lệnh đã bắt đầu giữ RTG cũ mà RTG đó không phụ trách block của ô."
        ),
    )


class WorkOrderContainerOut(Schema):
    id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")


class TransferContainerOut(Schema):
    """Container sắp dời và ô hiện tại của nó."""

    id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    slot: SlotSchema = Field(description="Ô hiện tại (ô nguồn).")


class TransferSlotsOut(Schema):
    """Mọi ô của một bay (mọi row, mọi tier tới số tier của block), sắp theo row rồi
    tier."""

    container: TransferContainerOut
    block_code: str
    bay: int
    rows: int = Field(description="Số row của bố cục.")
    tiers: int = Field(description="Số tier của bố cục.")
    tier_limit: int = Field(
        description="Giới hạn tier; ô vượt giới hạn không đạt (HC-3).",
    )
    slots: list[TransferSlotOut]

    @staticmethod
    def resolve_container(obj: Any) -> dict[str, Any]:
        """Từ `yard.services.BayEvaluation`: nhãn lượt và ô nguồn."""
        return {
            "id": obj.container.id,
            "number": obj.container.number,
            "number_display": obj.container.number_display,
            "slot": obj.source,
        }


class TargetContainerOut(WorkOrderContainerOut):
    """Container của lệnh đang sửa ô đích và ô hiện tại của nó."""

    slot: SlotSchema | None = Field(
        description=(
            "Ô hiện tại (ô nguồn); container chưa vào bãi (lệnh dỡ tàu, hạ bãi) thì "
            "null."
        ),
    )


class TargetSlotsOut(Schema):
    """Mọi ô của một bay (mọi row, mọi tier tới số tier của block), sắp theo row rồi
    tier, làm ô đích mới cho một lệnh có sẵn."""

    container: TargetContainerOut
    block_code: str
    bay: int
    rows: int = Field(description="Số row của bố cục.")
    tiers: int = Field(description="Số tier của bố cục.")
    tier_limit: int = Field(
        description="Giới hạn tier; ô vượt giới hạn không đạt (HC-3).",
    )
    slots: list[TransferSlotOut]

    @staticmethod
    def resolve_container(obj: Any) -> dict[str, Any]:
        """Từ `yard.services.BayEvaluation` hay `UnplacedBayEvaluation` (không có ô
        nguồn)."""
        return {
            "id": obj.container.id,
            "number": obj.container.number,
            "number_display": obj.container.number_display,
            "slot": getattr(obj, "source", None),
        }


class TransferCreateIn(Schema):
    """Tạo một lệnh dời container tới ô đích đã chọn. Không cần lý do."""

    container_id: int = Field(ge=1, le=MAX_ID, description=CONTAINER_ID_DESCRIPTION)
    target: str = Field(
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Mã ô đích (vd. F6-12-3-1). Sai dạng hoặc block không có: 422 ở `target`. "
            "Máy chủ kiểm lại lúc ghi: ô vừa bị giữ: 409 SLOT_TAKEN; vi phạm HC: 409 "
            "HC_VIOLATION kèm `hc_violations`; ô phụ thuộc lệnh đang tạm dừng: 409 "
            "ORDER_BLOCKED. Container bị đè: lệnh vẫn được tạo, ở Đang lập và chờ "
            "chuỗi đảo chuyển."
        ),
    )


class TargetChangeOut(Schema):
    """Lần đổi ô đích Lái RTG chưa bấm "Đã xem" (story 4.8). Endpoint trả schema này
    đặt `by_alias=True` để khóa ra là `from`."""

    from_: str = Field(
        validation_alias=AliasChoices("from_slot", "from"),
        serialization_alias="from",
        description=(
            "Mã ô đích Lái RTG đã biết (trước lần đổi đầu tiên chưa xem), vd. "
            "F5-31-2-3. Đổi nhiều lần liên tiếp vẫn giữ ô này."
        ),
    )
    by: str = Field(description="Tên hiển thị của người đổi gần nhất, vd. Misu.")
    at: dt.datetime = Field(description="Lúc đổi gần nhất.")


TARGET_CHANGE_DESCRIPTION = (
    "Ô đích đã đổi mà Lái RTG chưa bấm Đã xem; không có thì null. Còn thì Hoàn thành "
    "trả 409 TARGET_NOT_ACKED."
)


class WorkOrderOut(Schema):
    """Một lệnh tác nghiệp."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")
    kind: OrderKind
    status: OrderStatus
    container: WorkOrderContainerOut
    target: SlotSchema | None = Field(description="Ô đích; chưa có thì null.")
    target_source: TargetSource | None = Field(
        description="Nguồn ô đích: MANUAL (gán tay), SUGGESTION, FALLBACK.",
    )
    rtg_code: str | None = Field(
        description="Mã RTG được giao (theo block làm việc); chưa có RTG thì null.",
    )
    version: int
    target_change: TargetChangeOut | None = Field(
        description=TARGET_CHANGE_DESCRIPTION,
    )


# ---------------------------------------------------------------------------
# Hàng đợi tác nghiệp (story 4.4 phần A).
# ---------------------------------------------------------------------------

# Cận trên của `offset`: `offset + limit` phải vừa bigint (vượt thì 422, không 500), như
# các danh sách khác.
MAX_OFFSET = 2**63 - 1 - MAX_LIMIT
# Cận độ dài của `?rtg=` (mã RTG như `RTG-07`, hoặc `none`).
RTG_FILTER_MAX_LENGTH = 32


class WorkOrderQueueQuery(Schema):
    """Tham số query của `GET /api/work-orders/queue`."""

    rtg: str | None = Field(
        None,
        max_length=RTG_FILTER_MAX_LENGTH,
        description=(
            "Lọc theo mã RTG (không phân biệt hoa thường, vd. RTG-07); `none`: chỉ "
            "lệnh chưa có RTG; rỗng: không lọc. Mã không có: danh sách rỗng. Lái RTG "
            "chỉ nhận lệnh của RTG mình trong ca hiện tại; giá trị khác RTG đó: danh "
            "sách rỗng."
        ),
    )
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)


class WorkOrderQueueItemOut(Schema):
    """Một lệnh của hàng đợi, kèm dòng lý do ưu tiên do máy chủ tính lúc đọc."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")
    kind: OrderKind
    kind_label: str = Field(description='Nhãn loại lệnh, vd. "Dời container".')
    status: OrderStatus
    status_label: str = Field(description='Nhãn trạng thái, vd. "Đã phát hành".')
    container: WorkOrderContainerOut
    source: SlotSchema | None = Field(
        description="Ô nguồn: ô container đang nằm; không nằm trong bãi thì null.",
    )
    target: SlotSchema | None = Field(description="Ô đích; chưa có thì null.")
    rtg_code: str | None = Field(
        description="Mã RTG được giao; chưa có RTG thì null.",
    )
    rtg_pinned: bool = Field(
        description=(
            "RTG do Điều độ/Quản trị gán tay (Chuyển RTG): tính lại RTG tự động bỏ qua "
            "lệnh này."
        ),
    )
    reassign: ReassignMode = Field(
        description=(
            "Chuyển RTG của lệnh lúc này. ALLOWED: được. RESTART: được, nhưng lệnh đã "
            "bắt đầu (dỡ tàu, hạ bãi, ô đích ở block RTG hiện tại không phụ trách) nên "
            "về lại Đã phát hành, lái RTG mới phải bấm Bắt đầu. LOCKED: không được "
            "(lệnh khác đã bắt đầu)."
        ),
    )
    target_source: TargetSource | None = Field(
        description="Nguồn ô đích: MANUAL (gán tay), SUGGESTION, FALLBACK; null khi "
        "chưa có ô đích.",
    )
    priority_reason: str = Field(
        description=(
            'Dòng lý do của vị trí trong hàng đợi, vd. "Cut-off còn 4 giờ 20 phút", '
            '"Xe đã gate-in 10:38" (từ Epic 5), "Lệnh dỡ tàu", "Tạo lúc 10:38", '
            '"Đảo chuyển cho lệnh L-0931". Frontend hiển thị nguyên văn.'
        ),
    )
    issue: str | None = Field(
        description=(
            "Câu tóm tắt lý do lệnh bị chặn hoặc tạm dừng (vi phạm HC, container bị "
            "giữ hoặc bị đè, chờ lệnh khác); không có thì null."
        ),
    )
    held: bool = Field(
        description=(
            "Lệnh bị giữ vì container chưa đủ điều kiện: chưa phát hành mà "
            "`blocked_reason` mã HELD (vd. lệnh xếp tàu của container chưa vào bãi hay "
            "chưa thông quan), hoặc đang tạm dừng mà có lý do tạm dừng mã HELD. D5 hiện "
            'chip "Bị giữ" trước câu `issue`.'
        ),
    )
    resumable: bool = Field(
        description=(
            'Lệnh tạm dừng vì sự cố "Khác" của Lái RTG: Điều độ/Quản trị cho chạy tiếp '
            "được (POST /api/work-orders/{id}/resume). Lệnh có thể còn lý do tạm dừng "
            "khác."
        ),
    )
    created_at: dt.datetime
    version: int
    target_change: TargetChangeOut | None = Field(
        description=(
            "Ô đích đã đổi mà Lái RTG chưa bấm Đã xem (D5: Chờ lái xem ô mới · Ô cũ "
            "`from` · `by`); không có thì null."
        ),
    )
    optimizer: OptimizerInfoOut | None = Field(
        description=(
            "Lệnh qua bộ tối ưu: job, nguồn cuối cùng và lý do (đề xuất bị loại kèm mã "
            "HC, kết quả về muộn, bộ tối ưu báo lỗi…); lệnh không qua bộ tối ưu (gán "
            "tay): null."
        ),
    )


class WorkOrderQueueOut(Schema):
    """Một trang hàng đợi: các lệnh đã theo thứ tự ưu tiên (hạng 1: lệnh xếp tàu còn ≤
    ngưỡng giờ tới cut-off; 2: lệnh cổng của xe đã gate-in, giờ gate-in do Epic 5 cấp
    nên tới lúc đó hạng này luôn trống; 3: lệnh dỡ tàu; 4: còn lại theo thời điểm tạo;
    lệnh đảo chuyển đứng ngay trước lệnh nó phục vụ)."""

    count: int = Field(description="Số lệnh của cả hàng đợi (sau lọc), mọi trang.")
    items: list[WorkOrderQueueItemOut]


# ---------------------------------------------------------------------------
# Cabin RTG: danh sách lệnh, Bắt đầu, Hoàn thành (story 4.5 phần A).
# ---------------------------------------------------------------------------

WorkOrderIdPath = PathEx[int, P(ge=1, le=MAX_ID)]


class CabinReshuffleOut(Schema):
    """Vị trí của lệnh đảo chuyển trong chuỗi của nó (story 5.6)."""

    step: int = Field(description="Bước thứ mấy của chuỗi, từ 1 (theo id tăng).")
    total: int = Field(description="Số lệnh đảo chuyển không hủy của chuỗi.")
    serves_code: str = Field(description="Mã lệnh mà chuỗi phục vụ, vd. L-0931.")


class CabinReshuffledOut(Schema):
    """Chuỗi đảo chuyển phục vụ lệnh đã xong (story 5.6)."""

    total: int = Field(description="Số lệnh đảo chuyển không hủy đã hoàn thành.")


class CabinOrderOut(Schema):
    """Một lệnh trên màn cabin, theo thứ tự hàng đợi."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")
    kind: OrderKind
    kind_label: str = Field(description='Nhãn loại lệnh, vd. "Dời container".')
    status: OrderStatus
    status_label: str = Field(description='Nhãn trạng thái, vd. "Đang làm".')
    container: WorkOrderContainerOut
    source: SlotSchema | None = Field(
        description="Ô nguồn: ô container đang nằm; không nằm trong bãi thì null.",
    )
    target: SlotSchema | None = Field(description="Ô đích; chưa có thì null.")
    target_version: int = Field(
        description=(
            "Phiên bản ô đích: gửi lại nguyên giá trị này khi Bắt đầu/Hoàn thành; lệch "
            "thì 409 TARGET_CHANGED."
        ),
    )
    rtg_id: int | None = Field(
        description="Id RTG của lệnh: gửi lại khi Bắt đầu/Hoàn thành (giá trị bảo vệ).",
    )
    target_source: TargetSource | None = Field(
        description="Nguồn ô đích: MANUAL (gán tay), SUGGESTION, FALLBACK; null khi "
        "chưa có ô đích.",
    )
    priority_reason: str = Field(
        description="Dòng lý do của vị trí trong hàng đợi (máy chủ tính lúc đọc).",
    )
    issue: str | None = Field(
        description="Câu tóm tắt lý do lệnh tạm dừng; không có thì null.",
    )
    cut_off: dt.datetime | None = Field(
        description="Cut-off của chuyến tàu; chỉ lệnh xếp tàu (LOAD), còn lại null.",
    )
    sts: str | None = Field(
        description="Mã STS của lệnh xếp/dỡ tàu; luôn null vì file danh sách dỡ/xếp "
        "không có cột STS.",
    )
    started_by_me: bool = Field(
        description="Chính người gọi đã bấm Bắt đầu lệnh này.",
    )
    version: int
    target_change: TargetChangeOut | None = Field(
        description=(
            "Ô đích đã đổi mà chưa bấm Đã xem (dòng Ô đích đổi: `from` → `target` · "
            "`by`); không có thì null. Còn thì Hoàn thành trả 409 TARGET_NOT_ACKED."
        ),
    )
    reshuffle: CabinReshuffleOut | None = Field(
        description=(
            "Chỉ lệnh Đảo chuyển: vị trí trong chuỗi đảo chuyển (bước `step` trên "
            "`total`, phục vụ lệnh `serves_code`); lệnh khác null."
        ),
    )
    reshuffled: CabinReshuffledOut | None = Field(
        description=(
            "Lệnh có ít nhất một lệnh Đảo chuyển không hủy phục vụ nó và tất cả đã "
            "Hoàn thành: số lệnh đó; còn lại null."
        ),
    )


class CabinOrdersOut(Schema):
    """Màn cabin của Lái RTG: lệnh của RTG trong phân công ca hiện tại."""

    rtg_code: str | None = Field(
        description="Mã RTG của ca hiện tại; chưa được gán RTG thì null.",
    )
    current: CabinOrderOut | None = Field(
        description=(
            "Lệnh hiện tại: lệnh Đang làm nếu có; không thì lệnh tạm dừng khi đang "
            "làm; không nữa thì lệnh đầu tiên không tạm dừng; mọi lệnh đều tạm dừng "
            "thì lệnh đầu; không có lệnh thì null."
        ),
    )
    next: list[CabinOrderOut] = Field(
        description="Tối đa 3 lệnh kế tiếp theo thứ tự hàng đợi (bỏ lệnh hiện tại).",
    )
    count: int = Field(
        description="Số lệnh của RTG (Đã phát hành, Đang làm, Tạm dừng).",
    )


class CabinActionIn(Schema):
    """Giá trị bảo vệ của Bắt đầu/Hoàn thành: đúng như lệnh đang hiện trên cabin."""

    target_version: StrictInt = Field(
        ge=0,
        description="`target_version` của lệnh đang hiện; lệch thì 409 TARGET_CHANGED.",
    )
    rtg_id: StrictInt = Field(
        ge=1,
        le=MAX_ID,
        description="`rtg_id` của lệnh đang hiện; lệch thì 409 TARGET_CHANGED.",
    )


class CabinReasonOut(Schema):
    code: ReasonCode = Field(
        description=(
            "Mã lý do: HELD, BURIED, CASCADE, HC_1…HC_8 (sự cố cabin: "
            "INCIDENT_SLOT_TAKEN, INCIDENT_WRONG_POSITION, INCIDENT_OTHER; lệnh cổng "
            "bị hủy: NO_FEASIBLE_SLOT)."
        ),
    )
    message: str = Field(description="Câu tiếng Việt của lý do.")


class CabinActionOut(Schema):
    """Kết quả của Bắt đầu/Hoàn thành."""

    outcome: CabinOutcome = Field(
        description=(
            "STARTED: lệnh Đang làm; SUSPENDED: kiểm lại lúc bắt đầu không đạt, lệnh "
            "Tạm dừng (xem `reason`); DONE: lệnh Hoàn thành, tồn bãi đã cập nhật."
        ),
    )
    order: WorkOrderOut
    reason: CabinReasonOut | None = Field(
        description="Lý do tạm dừng khi `outcome` là SUSPENDED; còn lại null.",
    )


class CabinUndoOut(Schema):
    """Kết quả của Hoàn tác: lệnh quay lại Đang làm, container về ô nguồn."""

    order: WorkOrderOut


# ---------------------------------------------------------------------------
# Báo sự cố, "Cần xử lý", chọn ô mới (story 4.7 phần A).
# ---------------------------------------------------------------------------


class IncidentIn(Schema):
    """Báo sự cố ở cabin, kèm giá trị bảo vệ của lệnh đang hiện."""

    kind: IncidentKind = Field(
        description=(
            "SLOT_TAKEN: ô đích đã có container; WRONG_POSITION: container không đúng "
            "vị trí; OTHER: khác (bắt buộc `note`)."
        ),
    )
    # Không đặt ràng buộc ở schema: thiếu ghi chú khi OTHER, hay quá dài, là 422 ở
    # `note` do services kiểm.
    note: str | None = Field(
        None,
        description=(
            "Ghi chú, tối đa 500 ký tự (bỏ khoảng trắng đầu/cuối); bắt buộc khi `kind` "
            "là OTHER, thiếu thì 422 ở `note`."
        ),
    )
    target_version: StrictInt = Field(
        ge=0,
        description="`target_version` của lệnh đang hiện; lệch thì 409 TARGET_CHANGED.",
    )
    rtg_id: StrictInt = Field(
        ge=1,
        le=MAX_ID,
        description="`rtg_id` của lệnh đang hiện; lệch thì 409 TARGET_CHANGED.",
    )


class IncidentOut(Schema):
    """Kết quả của Báo sự cố: lệnh đã Tạm dừng."""

    order: WorkOrderOut


class AttentionOrderOut(Schema):
    """Lệnh của một mục "Cần xử lý"."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")
    kind: OrderKind
    kind_label: str = Field(description='Nhãn loại lệnh, vd. "Dời container".')
    status: OrderStatus
    status_label: str = Field(description='Nhãn trạng thái, vd. "Tạm dừng".')
    container: WorkOrderContainerOut
    source: SlotSchema | None = Field(
        description="Ô nguồn: ô container đang nằm; không nằm trong bãi thì null.",
    )
    target: SlotSchema | None = Field(description="Ô đích; chưa có thì null.")
    rtg_code: str | None = Field(
        description="Mã RTG được giao; chưa có RTG thì null.",
    )
    version: int = Field(description="Gửi lại khi Chọn ô mới; lệch thì 409.")
    target_version: int = Field(description="Phiên bản ô đích.")


class AttentionItemOut(Schema):
    """Một mục "Cần xử lý": đúng một hành động."""

    order: AttentionOrderOut
    kind: AttentionKind = Field(
        description=(
            "SUSPENDED: lệnh Tạm dừng vì lý do riêng (sự cố, HC, container bị giữ hay "
            "bị đè); BLOCKED: lệnh bị chặn lúc phát hành; NO_RTG: lệnh đã phát hành "
            "chưa có RTG."
        ),
    )
    reason: str = Field(
        description="Câu lý do tiếng Việt; frontend hiển thị nguyên văn.",
    )
    action: AttentionAction = Field(
        description=(
            "CHOOSE_SLOT: Chọn ô mới; OPEN_MAP: Mở trên sơ đồ bãi; OPEN_QUEUE: Mở hàng "
            "đợi."
        ),
    )
    cascade_count: int = Field(
        description="Số lệnh phụ thuộc đang Tạm dừng theo lệnh này.",
    )


class AttentionListOut(Schema):
    """Danh sách "Cần xử lý": SUSPENDED trước, rồi BLOCKED, rồi NO_RTG; trong mỗi nhóm,
    mục mới trước."""

    count: int = Field(description="Số mục.")
    items: list[AttentionItemOut]


class TargetSlotsQuery(Schema):
    """Tham số query của `GET /api/work-orders/{id}/target-slots`."""

    block: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=BLOCK_CODE_MAX_LENGTH,
        ),
    ] = Field(
        description=(
            "Mã block muốn xem (không phân biệt hoa thường, vd. F6). Không có trong "
            "bãi: 422 ở `block`."
        ),
    )
    bay: int = Field(
        ge=MIN_NUMBER,
        le=MAX_NUMBER,
        description="Bay muốn xem, đánh số từ 1. Ngoài số bay của block: 422 ở `bay`.",
    )


class TargetSlotCheckQuery(Schema):
    """Tham số query của `GET /api/work-orders/{id}/target-slots/check`."""

    slot: str = Field(
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Mã ô gõ tay, dạng block-bay-row-tier (vd. F6-12-3-1). Sai dạng, block "
            "không có, hoặc bay, row, tier ngoài block: 422 ở `slot` kèm câu."
        ),
    )


class RetargetIn(Schema):
    """Chọn ô mới cho lệnh Tạm dừng vì ô đích. Bắt buộc lý do."""

    target: str = Field(
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Mã ô đích mới (vd. F6-12-3-1). Sai dạng hoặc ngoài bãi: 422 ở `target`. "
            "Ô vừa bị giữ: 409 SLOT_TAKEN; vi phạm HC: 409 HC_VIOLATION kèm "
            "`hc_violations`; ô phụ thuộc lệnh đang tạm dừng: 409 ORDER_BLOCKED."
        ),
    )
    version: StrictInt = Field(
        description="`version` đọc được lần trước; khác bản hiện tại thì 409 "
        "STALE_VERSION.",
    )
    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(
        None,
        description=(
            "Lý do, bắt buộc, tối đa 500 ký tự; thiếu hoặc rỗng thì 422 "
            "REASON_REQUIRED. Ghi vào nhật ký kiểm toán."
        ),
    )


# ---------------------------------------------------------------------------
# Chuyển RTG, hủy lệnh, "Đã xem" (story 4.8 phần A).
# ---------------------------------------------------------------------------

VERSION_DESCRIPTION = (
    "`version` đọc được lần trước; khác bản hiện tại thì 409 STALE_VERSION."
)
REASON_DESCRIPTION = (
    "Lý do, bắt buộc, tối đa 500 ký tự; thiếu hoặc rỗng thì 422 REASON_REQUIRED. Ghi "
    "vào nhật ký kiểm toán."
)


class ReassignIn(Schema):
    """Chuyển lệnh sang RTG khác (gán tay). Bắt buộc lý do."""

    rtg_id: StrictInt = Field(
        ge=1,
        le=MAX_ID,
        description=(
            "Id RTG mới. Không có hoặc không phải RTG: 422 ở `rtg_id`; RTG không hoạt "
            "động, hoặc là RTG hiện tại của lệnh: 409 INVALID_TRANSITION."
        ),
    )
    version: StrictInt = Field(description=VERSION_DESCRIPTION)
    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class CancelIn(Schema):
    """Hủy lệnh. Bắt buộc lý do."""

    version: StrictInt = Field(description=VERSION_DESCRIPTION)
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class ResumeIn(Schema):
    """Tiếp tục lệnh tạm dừng vì sự cố "Khác". Bắt buộc lý do."""

    version: StrictInt = Field(description=VERSION_DESCRIPTION)
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class TargetAckIn(Schema):
    """Lái RTG bấm "Đã xem" lần đổi ô đích, kèm phiên bản ô đích đang hiện."""

    target_version: StrictInt = Field(
        ge=0,
        description=(
            "`target_version` của lệnh đang hiện; lệch (ô đích lại vừa đổi) thì 409 "
            "TARGET_CHANGED."
        ),
    )


# ---------------------------------------------------------------------------
# Sửa tồn bãi (story 4.9 phần A).
# ---------------------------------------------------------------------------

# Cận độ dài của số container gõ tay (11 ký tự; chừa khoảng trắng như `TCXU 075954 3`).
CONTAINER_NUMBER_MAX_LENGTH = 32


class InventoryCorrectionIn(Schema):
    """Sửa tồn bãi khi container thực tế nằm khác hệ thống. Bắt buộc lý do."""

    kind: CorrectionKind = Field(
        description=(
            "MOVE: dời container từ `expected_slot` (ô hiện tại) sang `slot`. PLACE: "
            "ghi nhận container đang thực sự nằm ở `slot` (container đang ở ô khác thì "
            "dời, chưa vào bãi thì đặt vào). REMOVE: gỡ container ở `expected_slot` "
            "khỏi bãi (rời cảng qua cổng)."
        ),
    )
    container_number: str = Field(
        max_length=CONTAINER_NUMBER_MAX_LENGTH,
        description=(
            "Số container ISO 6346 (nhận khoảng trắng và chữ thường). Sai: 422 ở "
            "`container_number`; chưa có lượt mở (PLACE: lượt không Dự kiến, không "
            "Trong bãi): 422 ở `container_number`."
        ),
    )
    slot: str | None = Field(
        None,
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Ô mới (MOVE) hoặc ô container đang thực sự nằm (PLACE); REMOVE không gửi. "
            "Thiếu, thừa, sai dạng, ngoài bãi, trùng ô hiện tại: 422 ở `slot`. Vi phạm "
            "HC: 409 HC_VIOLATION kèm `hc_violations`."
        ),
    )
    expected_slot: str | None = Field(
        None,
        max_length=SLOT_CODE_MAX_LENGTH,
        description=(
            "Ô hiện tại của container mà người sửa đang thấy (MOVE, REMOVE); PLACE "
            "không gửi. Thiếu, thừa, sai dạng: 422 ở `expected_slot`. Container không "
            "còn ở ô này: 409 STALE_VERSION."
        ),
    )
    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class InventoryCorrectionOut(Schema):
    """Kết quả sửa tồn bãi. Endpoint đặt `by_alias=True` để khóa ra là `from`."""

    kind: CorrectionKind
    container_number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    from_: SlotSchema | None = Field(
        validation_alias=AliasChoices("from_slot", "from"),
        serialization_alias="from",
        description="Ô của container trước khi sửa; chưa ở ô nào (PLACE) thì null.",
    )
    to: SlotSchema | None = Field(
        validation_alias=AliasChoices("to_slot", "to"),
        description="Ô của container sau khi sửa; gỡ khỏi bãi (REMOVE) thì null.",
    )
    suspended: list[str] = Field(
        description=(
            "Mã các lệnh vừa bị Tạm dừng: lệnh giữ chỗ ở ô mới (HC-1, hiện ở Cần xử "
            "lý), lệnh có ô giữ chỗ mất chỗ tựa (HC-2)."
        ),
    )
    resumed: list[str] = Field(
        description=(
            "Mã các lệnh của container vừa được gỡ lý do Container không đúng vị trí "
            "(chạy tiếp nếu không còn lý do khác)."
        ),
    )
    cancelled: list[str] = Field(
        description=(
            "Mã các lệnh dỡ tàu, hạ bãi vừa bị Hủy vì container đã được ghi nhận ở "
            "trong bãi (PLACE container chờ vào bãi)."
        ),
    )


# ---------------------------------------------------------------------------
# Kế hoạch tàu D3 (story 6.2 phần A).
# ---------------------------------------------------------------------------


class VesselPlanListQuery(Schema):
    """Tham số query của `GET /api/vessel-plans`."""

    status: PlanStatus | None = Field(
        None,
        description="Lọc theo trạng thái kế hoạch; rỗng: mọi trạng thái.",
    )
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)


class VesselPlanRowOut(Schema):
    """Một kế hoạch tàu của danh sách D3."""

    code: str = Field(description="Mã kế hoạch, vd. KH-000012.")
    vessel_visit_id: int = Field(description="Id chuyến của kế hoạch.")
    visit_code: str = Field(
        description="Mã chuyến cho người đọc, vd. `MSC ANNA / 245N`.",
    )
    status: PlanStatus
    status_label: str = Field(description='Nhãn trạng thái, vd. "Chờ duyệt".')
    order_count: int = Field(description="Số lệnh chưa hủy của kế hoạch.")
    discharge_count: int = Field(description="Số lệnh dỡ chưa hủy.")
    load_count: int = Field(description="Số lệnh xếp chưa hủy.")
    created_at: dt.datetime
    supersedes_code: str | None = Field(
        description=(
            "Kế hoạch thay thế (tàu đổi lịch): mã kế hoạch mà kế hoạch này thay; kế "
            "hoạch thường: null."
        ),
    )


class VesselPlanPageOut(Schema):
    """Một trang kế hoạch tàu, mới nhất trước."""

    items: list[VesselPlanRowOut]
    count: int = Field(description="Tổng số kế hoạch (sau lọc), mọi trang.")


class VesselPlanIssueOut(Schema):
    """Vấn đề của một dòng kế hoạch (lý do lệnh bị chặn, hay đang tạm dừng)."""

    reason_code: ReasonCode
    message: str = Field(
        description='Câu tiếng Việt, vd. "Không còn ô hợp lệ cho container".',
    )


class VesselPlanItemOut(Schema):
    """Một lệnh chưa hủy của kế hoạch, theo thứ tự kế hoạch (thứ tự file)."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")
    kind: OrderKind
    kind_label: str = Field(description='Nhãn loại lệnh, vd. "Dỡ tàu".')
    container: WorkOrderContainerOut
    status: OrderStatus
    status_label: str = Field(description='Nhãn trạng thái lệnh, vd. "Chờ duyệt".')
    target: SlotSchema | None = Field(
        description="Ô đích (lệnh dỡ); chưa có ô hoặc lệnh xếp thì null.",
    )
    target_source: TargetSource | None = Field(
        description=(
            "Nguồn ô đích: SUGGESTION (bộ tối ưu, MIP), FALLBACK (luật dự phòng), "
            "MANUAL (sửa tay); null khi không có ô đích."
        ),
    )
    issue: VesselPlanIssueOut | None = Field(
        description=(
            "Vấn đề của dòng (vd. không còn ô hợp lệ, container bị giữ), cả của lệnh "
            "đang tạm dừng; không có thì null."
        ),
    )
    version: int = Field(
        description=(
            "Phiên bản của lệnh; sửa dòng gửi lại giá trị này (lệch thì 409 "
            "STALE_VERSION)."
        ),
    )
    rtg_code: str | None = Field(
        description=(
            "Mã RTG nhận lệnh, vd. RTG-07 (có sau khi duyệt phát hành lệnh); chưa gán "
            "thì null."
        ),
    )
    proposed_target: str | None = Field(
        description=(
            "Dòng của kế hoạch thay thế: mã ô đề xuất (chưa giữ chỗ; duyệt thì thành ô "
            "đích), vd. F7-1-1-1; không có thì null."
        ),
    )
    replaces_code: str | None = Field(
        description=(
            "Dòng của kế hoạch thay thế: mã lệnh cũ mà dòng này thay cho; không có thì "
            "null."
        ),
    )
    optimizer: OptimizerInfoOut | None = Field(
        description=(
            "Lệnh qua bộ tối ưu: job, nguồn cuối cùng và lý do (đề xuất bị loại kèm mã "
            "HC, kết quả về muộn, bộ tối ưu báo lỗi…); lệnh không qua bộ tối ưu (gán "
            "tay): null."
        ),
    )


class VesselPlanSummaryOut(Schema):
    """Thanh tóm tắt của kế hoạch."""

    order_count: int = Field(description="Số lệnh chưa hủy.")
    edited_count: int = Field(description="Số dòng sửa tay (nguồn MANUAL).")
    fallback_count: int = Field(description="Số dòng theo luật dự phòng (FALLBACK).")
    warning_count: int = Field(description="Số lệnh chưa hủy có vấn đề (`issue`).")


class VesselPlanFailureOut(Schema):
    """Vì sao job của kế hoạch thay thế không có kết quả."""

    code: Literal["EXPIRED", "FAILED", "NO_RESULT"] = Field(
        description=(
            "EXPIRED (quá hạn), FAILED (bộ tối ưu báo lỗi) hay NO_RESULT (không gợi ý "
            "nào dùng được)."
        ),
    )
    message: str = Field(
        description='Câu tiếng Việt, vd. "Bộ tối ưu không trả kết quả; kế hoạch cũ giữ '
        'nguyên."',
    )


class VesselPlanLatestReplacementOut(Schema):
    """Kế hoạch thay thế mới nhất của một kế hoạch (mọi trạng thái)."""

    code: str = Field(description="Mã kế hoạch thay thế `KH-`.")
    status: PlanStatus
    failure_code: Literal["EXPIRED", "FAILED", "NO_RESULT"] | None = Field(
        description=(
            "Kế hoạch thay thế bị hủy vì bộ tối ưu không trả kết quả: mã lý do; "
            "không có: null."
        ),
    )


class VesselPlanDetailOut(VesselPlanRowOut):
    """Chi tiết kế hoạch tàu: phần đầu như dòng danh sách, kèm tóm tắt và các lệnh."""

    job_deadline: dt.datetime | None = Field(
        description=(
            "Hạn của job gợi ý vị trí hiện hành khi kế hoạch đang COMPUTING; trạng "
            "thái khác: null."
        ),
    )
    fallback_used: bool = Field(
        description=(
            "Kế hoạch có ô từ luật dự phòng: job hiện hành kết thúc ở EXPIRED hoặc "
            "FAILED và MIS đã áp dụng xong. Còn COMPUTING, MIS đã thôi áp dụng, hay kế "
            "hoạch thay thế bị hủy vì job lỗi: false."
        ),
    )
    summary: VesselPlanSummaryOut
    items: list[VesselPlanItemOut]
    cancel_count: int = Field(
        description=(
            "Số lệnh sẽ bị hủy nếu hủy kế hoạch lúc này (lệnh chưa bắt đầu: Đang lập, "
            "Chờ duyệt, Đã phát hành, Tạm dừng khi chưa làm); 0 khi kế hoạch không còn "
            "hủy được."
        ),
    )
    approve_count: int = Field(
        description=(
            "Số dòng mà duyệt lúc này sẽ xét (lệnh chưa phát hành: Đang lập, Chờ "
            "duyệt); 0 khi kế hoạch không Chờ duyệt hay Đã duyệt, hoặc đang có kế "
            "hoạch thay thế chờ duyệt."
        ),
    )
    replacement_code: str | None = Field(
        description=(
            "Mã kế hoạch thay thế đang mở (đang tạo gợi ý hay chờ duyệt) của kế hoạch "
            "này; khi có, sửa dòng, tính lại và duyệt kế hoạch này bị từ chối (409). "
            "Không có: null."
        ),
    )
    failure: VesselPlanFailureOut | None = Field(
        description=(
            "Kế hoạch thay thế bị hủy vì bộ tối ưu không trả kết quả: mã và câu lý do; "
            "không có: null."
        ),
    )
    latest_replacement: VesselPlanLatestReplacementOut | None = Field(
        description=(
            "Kế hoạch thay thế mới nhất của kế hoạch này (mọi trạng thái: đang mở, đã "
            "duyệt, bị hủy); chưa từng có: null."
        ),
    )
    gave_up: bool = Field(
        description=(
            "Kế hoạch còn COMPUTING nhưng MIS đã thôi áp dụng kết quả của job (áp dụng "
            "lỗi nhiều lần): không còn gì chạy, cần hủy kế hoạch."
        ),
    )
    open_replacement: bool = Field(
        description=(
            "Chính kế hoạch này là kế hoạch thay thế chưa duyệt: sửa dòng và tính lại "
            "bị từ chối (409), chỉ duyệt hay hủy được."
        ),
    )
    job: OptimizerJobOut | None = Field(
        description=(
            "Job tối ưu hiện hành của kế hoạch (mã, trạng thái, về muộn, lý do lỗi, "
            "giờ kết thúc); kế hoạch chưa có job: null."
        ),
    )


# ---------------------------------------------------------------------------
# Sửa dòng, tính lại, hủy kế hoạch tàu (story 6.3 phần A).
# ---------------------------------------------------------------------------


class PlanItemSlotsOut(Schema):
    """Mọi ô của một bay (mọi row, mọi tier tới số tier của block), sắp theo row rồi
    tier, làm ô đích cho một dòng dỡ của kế hoạch. Container còn trên tàu nên không có
    ô nguồn."""

    container: WorkOrderContainerOut
    block_code: str
    bay: int
    rows: int = Field(description="Số row của bố cục.")
    tiers: int = Field(description="Số tier của bố cục.")
    tier_limit: int = Field(
        description="Giới hạn tier; ô vượt giới hạn không đạt (HC-3).",
    )
    slots: list[TransferSlotOut]


class PlanRecomputeIn(Schema):
    """Yêu cầu tính lại kế hoạch. Lý do không bắt buộc."""

    # Không đặt ràng buộc ở schema: quá dài là 422 VALIDATION_ERROR ở `reason`, do
    # services kiểm.
    reason: str | None = Field(
        None,
        description=(
            "Lý do, không bắt buộc, tối đa 500 ký tự. Ghi vào nhật ký kiểm toán."
        ),
    )


class PlanCancelIn(Schema):
    """Hủy kế hoạch. Bắt buộc lý do."""

    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


# ---------------------------------------------------------------------------
# Hủy chuyến (story 6.6 phần B).
# ---------------------------------------------------------------------------


class VesselVisitCancelIn(Schema):
    """Hủy một chuyến, kèm `version` (đọc từ xem trước ảnh hưởng hay danh sách) và lý
    do bắt buộc."""

    version: StrictInt = Field(
        description="`version` của chuyến đọc được lần trước; khác bản hiện tại thì "
        "409 STALE_VERSION.",
    )
    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm.
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class VesselVisitCancelImpactOut(Schema):
    """Xem trước ảnh hưởng của hủy chuyến (đọc lúc gọi, không khóa): số kế hoạch, số
    lệnh bị hủy hay được giữ, số lượt container bị hủy, số giao dịch cổng còn mở."""

    vessel_visit_id: int = Field(description="Id của chuyến.")
    version: int = Field(
        description="`version` hiện tại của chuyến; gửi lại khi hủy.",
    )
    cancelled_at: dt.datetime | None = Field(
        description=(
            "Thời điểm hủy (UTC) nếu chuyến đã hủy (khi đó mọi số bằng 0); rỗng là "
            "chưa hủy."
        ),
    )
    plan_count: int = Field(
        description=(
            "Số kế hoạch tàu còn sống (Đang tạo gợi ý, Chờ duyệt, Đã duyệt; gồm kế "
            "hoạch thay thế đang mở) sẽ bị hủy."
        ),
    )
    cancel_order_count: int = Field(
        description=(
            "Số lệnh chưa bắt đầu của các kế hoạch đó (Đang lập, Chờ duyệt, Đã phát "
            "hành, Tạm dừng khi chưa làm) sẽ bị hủy và nhả ô giữ chỗ."
        ),
    )
    kept_order_count: int = Field(
        description=(
            "Số lệnh của các kế hoạch đó đang làm (kể cả tạm dừng khi đang làm) được "
            "giữ nguyên."
        ),
    )
    container_count: int = Field(
        description=(
            "Số container chờ vào (lượt EXPECTED) của chuyến sẽ bị hủy lượt; lượt còn "
            "lệnh chưa kết thúc được giữ."
        ),
    )
    kept_container_count: int = Field(
        description=(
            "Số container chờ vào (lượt EXPECTED) của chuyến được giữ lượt vì còn lệnh "
            "chưa kết thúc."
        ),
    )
    open_gate_count: int = Field(
        description=(
            "Số giao dịch cổng đang mở (Chờ duyệt, Đã duyệt) của chuyến có container "
            "chờ vào. Khác 0 thì hủy chuyến bị từ chối (409)."
        ),
    )


# ---------------------------------------------------------------------------
# Duyệt kế hoạch tàu (story 6.4 phần A).
# ---------------------------------------------------------------------------


class VesselPlanApproveOut(Schema):
    """Kết quả duyệt kế hoạch: chi tiết kế hoạch sau khi duyệt và hai con số."""

    plan: VesselPlanDetailOut
    released_count: int = Field(description="Số lệnh vừa phát hành ở lần duyệt này.")
    kept_count: int = Field(
        description=(
            "Số dòng ở lại chưa phát hành (bị chặn kèm lý do, không có ô đích, hay lỗi "
            "khác); xem `issue` của từng dòng."
        ),
    )
