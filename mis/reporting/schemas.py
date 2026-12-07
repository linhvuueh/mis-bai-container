"""Schema vào/ra của API `reporting` (JSON snake_case, enum chữ HOA)."""

import datetime as dt
from datetime import datetime
from typing import Annotated
from typing import Any
from typing import Literal

from ninja import Field
from ninja import Schema
from pydantic import AliasChoices
from pydantic import ValidationError
from pydantic import ValidatorFunctionWrapHandler
from pydantic import field_validator
from pydantic_core import PydanticCustomError

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import YardExit
from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.rules.lane import LaneDirection
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.rules.shifts import Shift
from mis.common.schemas import SlotSchema
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitOrdering
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.schemas import LANE_ATTEMPT_KIND_DESCRIPTION
from mis.gate.schemas import LANE_DIRECTION_DESCRIPTION
from mis.gate.schemas import LaneOut
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import TargetSource
from mis.reporting.rules.export import ExportFormat
from mis.reporting.rules.export import ExportStatus
from mis.reporting.rules.export import ReportFormat
from mis.reporting.rules.kpi import Dimension
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.replay import DEFAULT_LIMIT as UNITY_DEFAULT_LIMIT
from mis.reporting.rules.replay import MAX_LIMIT as UNITY_MAX_LIMIT
from mis.yard.rules.hc import ClaimKind


class MeShiftOut(Schema):
    """Phân công RTG của Lái RTG trong ca đang diễn ra lúc gọi (ca tính theo giờ địa
    phương của cảng, múi giờ MIS_TIME_ZONE, và giờ bắt đầu hai ca đã cấu hình)."""

    id: int = Field(description="Id phân công.")
    rtg_code: str
    rtg_status: EquipmentStatus = Field(
        description="Trạng thái hiện tại của RTG: hoạt động hoặc bảo trì.",
    )
    blocks: list[str] = Field(
        description="Mã các block RTG phụ trách, theo vị trí F1…F12 rồi H1…H12.",
    )
    blocks_label: str = Field(
        description=(
            'Nhãn block cho header cabin: block liền nhau cùng hàng gộp bằng "–" (vd. '  # noqa: RUF001
            '"F5–F6"), không liền nhau nối bằng ", "; không có block thì chuỗi rỗng.'  # noqa: RUF001
        ),
    )
    date: dt.date = Field(
        description=(
            "Ngày bắt đầu ca theo giờ địa phương của cảng (múi giờ MIS_TIME_ZONE); ca "
            "đêm qua nửa đêm thuộc ngày bắt đầu ca."
        ),
    )
    shift: Shift
    shift_label: str = Field(description='"Ca ngày" hoặc "Ca đêm".')


class MeOut(Schema):
    username: str
    # Tên người dùng, chưa có tên thì tên đăng nhập.
    display_name: str
    role: Role
    role_label: str
    must_change_password: bool
    # operation_id (sắp xếp) vai trò này được gọi, sinh từ ma trận quyền (AD-18),
    # không gồm API công khai. Frontend ẩn hành động và chặn route chỉ theo danh
    # sách này.
    permissions: list[str]
    shift: MeShiftOut | None = Field(
        description=(
            "Lái RTG: phân công RTG của ca hiện tại; null khi chưa được gán (và luôn "
            "null với vai trò khác)."
        ),
    )
    lane: LaneOut | None = Field(
        description=(
            "GATE: làn cổng đang chọn trong phiên đăng nhập (POST /api/gate/lane); "
            "null khi chưa chọn trong phiên đăng nhập hiện tại (vd. vừa đăng nhập "
            "lại), khi làn không còn, và luôn null với vai trò khác."
        ),
    )


# ---------------------------------------------------------------------------
# Tổng quan bãi (FR-09, màn D1; story 2.7): GET /api/yard/overview.
# ---------------------------------------------------------------------------


# Cận của bộ lọc: id chuyến là số nguyên an toàn của JavaScript (client đọc lại
# `filters`); mỗi loại lọc tối đa 50 giá trị; POD tối đa 20 ký tự (POD lưu là 5 ký
# tự, POD dài 6-20 ký tự hợp lệ về dạng nhưng không khớp container nào).
MAX_FILTER_VALUES = 50
MAX_VESSEL_VISIT_ID = 2**53 - 1
MAX_POD_LENGTH = 20

VesselVisitId = Annotated[int, Field(ge=1, le=MAX_VESSEL_VISIT_ID)]
Pod = Annotated[str, Field(max_length=MAX_POD_LENGTH)]


def first_error_only(value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
    """Thân của validator `mode="wrap"` cho trường danh sách lặp được: lỗi đầu tiên, báo
    ở chính trường, giữ loại lỗi và `ctx` để có câu tiếng Việt. Câu gốc đi qua `ctx`
    (mẫu cố định), không dùng làm mẫu: dấu ngoặc nhọn trong câu không bị hiểu là chỗ
    điền."""
    try:
        return handler(value)
    except ValidationError as error:
        first = error.errors()[0]
        raise PydanticCustomError(
            first["type"],
            "{msg}",
            {**(first.get("ctx") or {}), "msg": first["msg"]},
        ) from None


class YardOverviewQuery(Schema):
    """Bộ lọc của `GET /api/yard/overview`, đều không bắt buộc và lặp được (vd.
    `?kind=GP&kind=DG&pod=SGSIN`). Trong cùng một loại lọc thì OR, giữa các loại thì
    AND. Mỗi loại lọc tối đa 50 giá trị; vượt cận là 422 ở chính trường."""

    vessel_visit_id: list[VesselVisitId] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description=(
            "Id chuyến (1 đến 2^53 - 1); chuyến không tồn tại thì không khớp container "
            "nào."
        ),
    )
    pod: list[Pod] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description=(
            "Cảng đích, tối đa 20 ký tự; máy chủ viết hoa và bỏ khoảng trắng hai đầu."
        ),
    )
    kind: list[CargoKind] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description="Loại hàng: GP, RF, DG.",
    )

    @field_validator("vessel_visit_id", "pod", "kind", mode="wrap")
    @classmethod
    def one_error_per_field(
        cls,
        value: Any,
        handler: ValidatorFunctionWrapHandler,
    ) -> Any:
        """Giá trị sai ở lần lặp nào cũng báo lỗi ở chính trường (`kind`, không phải
        `kind.1`), xem `first_error_only`."""
        return first_error_only(value, handler)


class BlockOverviewOut(Schema):
    """Một block trên heatmap: loại khu, lấp đầy, bay đầy nhất, số khớp lọc."""

    code: str = Field(description="Mã block: F1-F12, H1-H12.")
    side: Literal["F", "H"] = Field(
        description="Khu: `F` (bên trái sơ đồ) hoặc `H` (bên phải).",
    )
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    special_zone: SpecialZone = Field(description="Khu đặc biệt: không, Reefer, DG.")
    capacity: int = Field(
        description="Số ô dùng được: rows x bays x tier_limit (vd. 6 x 75 x 4 = 1800).",
    )
    occupied: int = Field(description="Số container đang nằm (claim OCCUPIED).")
    fill_percent: float = Field(
        description="occupied / capacity x 100, làm tròn xuống 1 chữ số thập phân.",
    )
    max_bay: int | None = Field(
        description=(
            "Bay có nhiều container nhất (bằng nhau thì bay số nhỏ); block trống thì "
            "null."
        ),
    )
    max_bay_occupied: int = Field(description="Số container của bay đó.")
    max_bay_percent: float = Field(
        description=(
            "Số container của bay đó trên rows x tier_limit ô, làm tròn xuống 1 chữ "
            "số thập phân."
        ),
    )
    matching: int | None = Field(
        description="Số container đang nằm khớp bộ lọc; null khi không có lọc nào.",
    )


class ZoneOverviewOut(Schema):
    """Tổng một khu: phần trăm tính trên tổng của khu."""

    capacity: int
    occupied: int
    fill_percent: float


class ZonesOut(Schema):
    F: ZoneOverviewOut = Field(description="Khu F: F1-F12.")
    H: ZoneOverviewOut = Field(description="Khu H: H1-H12.")


class OverviewFiltersOut(Schema):
    """Bộ lọc máy chủ thật sự áp dụng, đã chuẩn hóa (không trùng, có thứ tự)."""

    vessel_visit_ids: list[int]
    pods: list[str]
    kinds: list[CargoKind]


class VesselVisitOptionOut(Schema):
    id: int
    label: str = Field(description="`TÊN TÀU / SỐ CHUYẾN`.")


class OverviewOptionsOut(Schema):
    """Lựa chọn để dựng chip lọc: chuyến và POD theo các container đang ở bãi; loại
    hàng là danh sách cố định."""

    vessel_visits: list[VesselVisitOptionOut] = Field(
        description="Chuyến có container đang ở bãi, sắp theo nhãn.",
    )
    pods: list[str] = Field(description="POD đang có ở bãi, sắp theo chữ cái.")
    kinds: list[CargoKind] = Field(
        description="Danh sách cố định GP, RF, DG (không phụ thuộc bãi).",
    )


class YardOverviewOut(Schema):
    blocks: list[BlockOverviewOut] = Field(
        description="Mọi block theo vị trí trên sơ đồ: F1…F12 rồi H1…H12.",
    )
    zones: ZonesOut
    filters: OverviewFiltersOut
    options: OverviewOptionsOut
    generated_at: datetime = Field(description="Giờ máy chủ lúc đếm.")


# ---------------------------------------------------------------------------
# Dải bay và mặt cắt (FR-09, màn D2; story 2.8): GET /api/yard/blocks/{code} và
# GET /api/yard/blocks/{code}/bays/{bay}.
# ---------------------------------------------------------------------------


class YardBlockSummaryOut(Schema):
    """Bố cục và lấp đầy của block, cùng luật với `GET /api/yard/overview`."""

    code: str = Field(description="Mã block: F1-F12, H1-H12.")
    side: Literal["F", "H"] = Field(
        description="Khu: `F` (bên trái sơ đồ) hoặc `H` (bên phải).",
    )
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    special_zone: SpecialZone = Field(description="Khu đặc biệt: không, Reefer, DG.")
    rows: int
    bays: int
    tier_limit: int = Field(description="Giới hạn tier (số tier dùng được).")
    capacity: int = Field(description="Số ô dùng được: rows x bays x tier_limit.")
    occupied: int = Field(description="Số container đang nằm (claim OCCUPIED).")
    fill_percent: float = Field(
        description="occupied / capacity x 100, làm tròn xuống 1 chữ số thập phân.",
    )


class BayFillOut(Schema):
    """Một bay trên dải bay."""

    bay: int
    capacity: int = Field(description="Số ô dùng được của bay: rows x tier_limit.")
    occupied: int = Field(description="Số container đang nằm (claim OCCUPIED).")
    reserved: int = Field(description="Số ô giữ chỗ (claim RESERVED).")
    fill_percent: float = Field(
        description=(
            "occupied / capacity x 100 (không tính ô giữ chỗ), làm tròn xuống 1 chữ "
            "số thập phân, không quá 100."
        ),
    )


class YardBlockOut(Schema):
    block: YardBlockSummaryOut
    bays: list[BayFillOut] = Field(description="Đủ các bay 1..bays, theo thứ tự.")
    generated_at: datetime = Field(description="Giờ máy chủ lúc đếm.")


class HoldReasonOut(Schema):
    """Một lý do bị giữ: mã và câu tiếng Việt."""

    code: HoldCode
    message: str


class OpenAlertOut(Schema):
    """Một cảnh báo đang mở."""

    id: int = Field(
        description=(
            "Id cảnh báo; dùng cho `POST /api/containers/{container_id}/alerts/"
            "{alert_id}/resolve` (gỡ cảnh báo)."
        ),
    )
    kind: AlertKind
    detail: str = Field(description="Câu tiếng Việt cho người đọc.")


class CellContainerOut(Schema):
    """Lượt container ở ô (đang nằm, hoặc được giữ chỗ) cho panel ô. Không có dữ liệu
    cá nhân, không có số seal."""

    id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    serial: str | None = Field(description="6 chữ số sê-ri, vd. `075954`.")
    kind: CargoKind = Field(description="Loại hàng: GP, RF, DG.")
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    vessel_visit: VesselVisitOptionOut | None = Field(
        description="Chuyến của lượt (`TÊN TÀU / SỐ CHUYẾN`); chưa gán thì null.",
    )
    pod: str | None = Field(description="Cảng đích; không có thì null.")
    vgm_kg: int | None
    imdg_class: str | None = Field(description="Lớp IMDG (chỉ hàng DG).")
    set_temperature_c: float | None = Field(
        description="Nhiệt độ cài đặt (°C, chỉ hàng RF).",
    )
    customs_status: CustomsStatus
    load_eligible: bool = Field(description="Đủ điều kiện xếp.")
    deliver_eligible: bool = Field(description="Đủ điều kiện giao.")
    held: bool = Field(
        description=(
            "Bị giữ: hàng xuất khi không đủ điều kiện xếp, hàng nhập và rỗng khi "
            "không đủ điều kiện giao."
        ),
    )
    held_reasons: list[HoldReasonOut] = Field(description="Rỗng khi không bị giữ.")
    open_alerts: list[OpenAlertOut] = Field(
        description="Cảnh báo đang mở, theo thứ tự mở.",
    )


class PositionOut(Schema):
    """Sự kiện PLACE/MOVE gần nhất đưa container tới đúng ô này."""

    cause: EventCause = Field(
        description="Nguồn thao tác: SEED, IMPORT, ORDER, CORRECTION, UNDO.",
    )
    suggestion_source: str | None = Field(
        description="Nguồn gợi ý ô (vd. OPTIMIZER); không có thì null.",
    )
    occurred_at: datetime


class CellOrderOut(Schema):
    """Một lệnh tác nghiệp gắn với ô (id và mã)."""

    id: int
    code: str = Field(description="Mã lệnh, vd. L-0931.")


class BayCellOut(Schema):
    """Một ô có claim trong mặt cắt."""

    slot: SlotSchema
    kind: ClaimKind = Field(
        description="OCCUPIED: container đang nằm; RESERVED: ô giữ chỗ cho một lệnh.",
    )
    holder_order_id: int | None = Field(
        description="Lệnh giữ ô (id); chỉ có ở RESERVED.",
    )
    container: CellContainerOut | None = Field(
        description="Lượt đang nằm ở ô (OCCUPIED) hoặc được giữ chỗ (RESERVED).",
    )
    position: PositionOut | None = Field(
        description="Nguồn vị trí; chỉ có ở OCCUPIED, không có sự kiện thì null.",
    )
    buried: bool = Field(
        description=(
            "Container bị đè: ô OCCUPIED có container ở tier cao hơn cùng row (chưa "
            "dời được). RESERVED luôn false."
        ),
    )
    active_order: CellOrderOut | None = Field(
        description=(
            "Lệnh đang hoạt động (chưa hoàn thành, chưa hủy) của lượt ở ô; không có "
            "thì null."
        ),
    )
    holder_order_code: str | None = Field(
        description="Mã lệnh giữ ô (vd. L-0931); chỉ có ở RESERVED.",
    )


class YardBayOut(Schema):
    block: YardBlockSummaryOut
    bay: int
    rows: int = Field(description="Số row của bố cục.")
    tier_limit: int = Field(description="Giới hạn tier (số tier dùng được).")
    tiers: int = Field(description="Số tier của bố cục.")
    cells: list[BayCellOut] = Field(
        description="Mọi ô có claim trong bay, sắp theo row rồi tier.",
    )
    generated_at: datetime = Field(description="Giờ máy chủ lúc đọc.")


# ---------------------------------------------------------------------------
# Tra cứu container và vòng đời (FR-18, NFR-01, màn D7; story 2.9):
# GET /api/containers và GET /api/containers/{number}.
# ---------------------------------------------------------------------------

# Cận trên của `offset`: `offset + limit` phải vừa bigint của PostgreSQL (vượt thì
# 422, không 500); cùng cận với danh sách tài khoản.
MAX_OFFSET = 2**63 - 1 - MAX_LIMIT


class ContainerListQuery(Schema):
    """Tham số query của `GET /api/containers`, đều không bắt buộc. Lọc lặp được (vd.
    `?stage=IN_YARD&stage=EXPECTED`): trong cùng một loại lọc thì OR, giữa các loại thì
    AND. Mỗi loại lọc tối đa 50 giá trị; sai thì 422 ở chính trường."""

    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)
    vessel_visit_id: list[VesselVisitId] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description=(
            "Id chuyến (1 đến 2^53 - 1); chuyến không tồn tại thì không khớp lượt nào."
        ),
    )
    stage: list[Stage] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description=(
            "Giai đoạn. Không truyền thì chỉ lượt chưa đóng (không DEPARTED/VOID); "
            "truyền thì đúng các giai đoạn đó, kể cả lượt đã đóng."
        ),
    )
    held: bool | None = Field(
        None,
        description=(
            "`true`: chỉ lượt bị giữ; `false`: chỉ lượt không bị giữ; không truyền "
            "thì không lọc."
        ),
    )
    q: str | None = Field(
        None,
        description=(
            "Đoạn số container gõ dở, khớp ở bất kỳ vị trí nào: máy chủ bỏ mọi khoảng "
            "trắng và viết hoa; cần 1-11 chữ cái không dấu hoặc chữ số, sai thì 422 ở "
            "`q`."
        ),
    )
    ordering: VisitOrdering = Field(
        VisitOrdering.CREATED_AT_DESC,
        description=(
            "Thứ tự: `number`, `-number`, `created_at`, `-created_at` (mặc định, mới "
            "nhất trước); `-` là giảm dần."
        ),
    )

    @field_validator("vessel_visit_id", "stage", mode="wrap")
    @classmethod
    def one_error_per_field(
        cls,
        value: Any,
        handler: ValidatorFunctionWrapHandler,
    ) -> Any:
        """Lỗi đầu tiên, ở chính trường (`first_error_only`)."""
        return first_error_only(value, handler)


class ContainerListItemOut(Schema):
    """Một dòng của danh sách container. Không có dữ liệu cá nhân, không có số seal."""

    id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    stage: Stage = Field(
        description="Giai đoạn: EXPECTED, IN_YARD, ON_TRUCK, DEPARTED, VOID.",
    )
    kind: CargoKind = Field(description="Loại hàng: GP, RF, DG.")
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    vessel_visit: VesselVisitOptionOut | None = Field(
        description="Chuyến của lượt (`TÊN TÀU / SỐ CHUYẾN`); chưa gán thì null.",
    )
    pod: str | None = Field(description="Cảng đích; không có thì null.")
    customs_status: CustomsStatus = Field(
        description="Hải quan: CLEARED (đã thông quan), NOT_CLEARED.",
    )
    slot: SlotSchema | None = Field(
        description="Ô container đang nằm (claim OCCUPIED); không ở ô nào thì null.",
    )
    load_eligible: bool = Field(description="Đủ điều kiện xếp.")
    deliver_eligible: bool = Field(description="Đủ điều kiện giao.")
    held: bool = Field(
        description=(
            "Bị giữ: hàng xuất khi không đủ điều kiện xếp, hàng nhập và rỗng khi "
            "không đủ điều kiện giao."
        ),
    )
    open_alert_count: int = Field(description="Số cảnh báo đang mở.")
    created_at: datetime = Field(description="Thời điểm tạo lượt.")


class ContainerPageOut(Schema):
    """Một trang lượt container."""

    items: list[ContainerListItemOut]
    count: int = Field(description="Tổng số lượt khớp lọc (mọi trang).")


class ContainerEventOut(Schema):
    """Một sự kiện vị trí của lượt. Không có tác nhân hay dữ liệu cá nhân."""

    id: int = Field(description="Id sự kiện (thứ tự ghi).")
    kind: EventKind = Field(
        description=(
            "PLACE (đặt), MOVE (dời), REMOVE (nhấc), GATE_IN (qua cổng vào, không "
            "có ô), GATE_OUT (rời cảng qua cổng trên xe lấy hàng, không có ô)."
        ),
    )
    cause: EventCause = Field(
        description="Nguồn thao tác: SEED, IMPORT, ORDER, CORRECTION, UNDO.",
    )
    src: SlotSchema | None = Field(
        description="Ô nguồn (MOVE, REMOVE); không thì null.",
    )
    dst: SlotSchema | None = Field(description="Ô đích (PLACE, MOVE); không thì null.")
    exit_via: YardExit | None = Field(
        description="Nơi rời bãi khi nhấc (REMOVE): VESSEL (lên tàu), TRUCK (lên xe).",
    )
    suggestion_source: str | None = Field(
        description="Nguồn gợi ý ô (vd. OPTIMIZER); không có thì null.",
    )
    reverses_id: int | None = Field(
        description="Sự kiện bị hoàn tác (id); chỉ có ở cause UNDO.",
    )
    occurred_at: datetime = Field(description="Thời điểm ghi sự kiện (giờ máy chủ).")


class LoadOrderOut(Schema):
    """Lệnh xếp tàu còn hoạt động mới nhất của lượt (story 6.5 phần A)."""

    code: str = Field(description="Mã lệnh, vd. L-0931.")
    status: OrderStatus = Field(
        description=(
            "Trạng thái hiện tại của lệnh LOAD mới nhất còn hoạt động; bất kỳ trạng "
            "thái nào chưa kết thúc (chưa DONE/CANCELLED)."
        ),
    )
    status_label: str = Field(description="Nhãn tiếng Việt của trạng thái.")
    held: bool = Field(
        description=(
            "Lệnh đang bị giữ vì container chưa đủ điều kiện: chưa phát hành mà bị giữ "
            "(chờ container vào bãi hoặc đủ điều kiện xếp; tự phát hành khi hết vướng "
            "nếu kế hoạch đã duyệt), hoặc đã phát hành rồi tạm dừng vì container bị giữ."
        ),
    )
    reasons: list[str] = Field(
        description=(
            "Các câu lý do (giữ, bị chặn, tạm dừng), vd. `Container chưa vào bãi.`; "
            "rỗng khi không có."
        ),
    )


class ContainerVisitOut(Schema):
    """Một lượt vào cảng của số container, kèm vòng đời."""

    id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    stage: Stage = Field(
        description="Giai đoạn: EXPECTED, IN_YARD, ON_TRUCK, DEPARTED, VOID.",
    )
    kind: CargoKind = Field(description="Loại hàng: GP, RF, DG.")
    direction: BlockDirection = Field(description="Hướng hàng: xuất, nhập, rỗng.")
    vessel_visit: VesselVisitOptionOut | None = Field(
        description="Chuyến của lượt (`TÊN TÀU / SỐ CHUYẾN`); chưa gán thì null.",
    )
    pod: str | None = Field(description="Cảng đích; không có thì null.")
    customs_status: CustomsStatus = Field(
        description="Hải quan: CLEARED (đã thông quan), NOT_CLEARED.",
    )
    slot: SlotSchema | None = Field(
        description="Ô container đang nằm (claim OCCUPIED); không ở ô nào thì null.",
    )
    load_eligible: bool = Field(description="Đủ điều kiện xếp.")
    deliver_eligible: bool = Field(description="Đủ điều kiện giao.")
    held: bool = Field(
        description=(
            "Bị giữ: hàng xuất khi không đủ điều kiện xếp, hàng nhập và rỗng khi "
            "không đủ điều kiện giao."
        ),
    )
    created_at: datetime = Field(description="Thời điểm tạo lượt.")
    exit_via: ExitVia | None = Field(
        description="Nơi rời cảng (chỉ khi DEPARTED): VESSEL (tàu), GATE (cổng).",
    )
    vgm_kg: int | None = Field(description="VGM (kg); chưa có thì null.")
    imdg_class: str | None = Field(description="Lớp IMDG (chỉ hàng DG).")
    set_temperature_c: float | None = Field(
        description="Nhiệt độ cài đặt (°C, chỉ hàng RF).",
    )
    held_reasons: list[HoldReasonOut] = Field(description="Rỗng khi không bị giữ.")
    open_alerts: list[OpenAlertOut] = Field(
        description="Cảnh báo đang mở, theo thứ tự mở.",
    )
    events: list[ContainerEventOut] = Field(
        description="Mọi sự kiện vị trí của lượt, theo thứ tự ghi (id tăng dần).",
    )
    load_order: LoadOrderOut | None = Field(
        default=None,
        description=(
            "Lệnh xếp tàu còn hoạt động mới nhất của lượt (chưa DONE/CANCELLED); "
            "không có thì null."
        ),
    )


class ContainerLookupOut(Schema):
    """Tra cứu một số container: mọi lượt vào cảng của số đó, mỗi lượt kèm vòng đời.
    Không có dữ liệu cá nhân, không có số seal."""

    number: str = Field(description="Số container đã chuẩn hóa: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    visits: list[ContainerVisitOut] = Field(
        description="Mọi lượt của số container, mới nhất trước.",
    )


# ---------------------------------------------------------------------------
# "Cần xử lý" của D1: lần thử ở làn và cảnh báo mở (story 5.5 phần A).
# ---------------------------------------------------------------------------


class LaneAttentionItemOut(Schema):
    """Một lần thử ở làn còn mở (xe chờ ở cổng). Không có biển số, tên tài xế, seal."""

    id: int = Field(description="Id lần thử ở làn.")
    kind: LaneAttemptKind = Field(description=LANE_ATTEMPT_KIND_DESCRIPTION)
    lane: str = Field(description="Mã làn, vd. `IN-3`.")
    lane_label: str = Field(description='Tên làn, vd. "Làn IN 3".')
    lane_direction: LaneDirection = Field(description=LANE_DIRECTION_DESCRIPTION)
    created_at: datetime = Field(description="Thời điểm mở (UTC).")
    truck_visit_code: str = Field(description="Mã lượt xe `LX-`.")
    container_number: str = Field(description="Số container của giao dịch.")
    container_number_display: str = Field(
        description="Số container dạng hiển thị, vd. `TCXU 075954 3`.",
    )
    order_code: str | None = Field(
        description=(
            "Mã lệnh lấy ra `L-` khi lần thử loại PICKUP_NOT_DONE (lệnh chưa xong); "
            "loại khác: null (mục ở đây luôn còn mở)."
        ),
    )


class AlertAttentionItemOut(Schema):
    """Một cảnh báo đang mở của container."""

    id: int = Field(description="Id cảnh báo; dùng để gỡ.")
    container_id: int = Field(description="Id lượt container (để gỡ cảnh báo).")
    container_number: str = Field(description="Số container.")
    container_number_display: str = Field(
        description="Số container dạng hiển thị, vd. `TCXU 075954 3`.",
    )
    kind: AlertKind
    kind_label: str = Field(description='Nhãn loại, vd. "Sai seal".')
    detail: str = Field(description="Câu tiếng Việt cho người đọc.")
    opened_at: datetime = Field(description="Thời điểm mở (UTC).")
    resolvable: bool = Field(
        description=(
            "Người dùng gỡ được (kèm lý do). false với HC_VIOLATION: hệ thống tự gỡ "
            "khi vi phạm hết."
        ),
    )


class PlanAttentionItemOut(Schema):
    """Một kế hoạch tàu chờ duyệt (D1: hành động duy nhất "Xem kế hoạch")."""

    code: str = Field(description="Mã kế hoạch `KH-`.")
    visit_code: str = Field(description="Mã chuyến, vd. `MSC ANNA / 245N`.")
    order_count: int = Field(description="Số lệnh chưa hủy của kế hoạch.")
    updated_at: datetime = Field(
        description="Lúc kế hoạch đổi gần nhất (vào Chờ duyệt), UTC.",
    )
    supersedes_code: str | None = Field(
        description=(
            "Mã kế hoạch cũ `KH-` khi đây là kế hoạch thay thế (tàu đổi lịch); null "
            "với kế hoạch thường."
        ),
    )


class ReplacementAttentionItemOut(Schema):
    """Một kế hoạch thay thế không có kết quả (D1: kế hoạch cũ vẫn chạy, chỉ báo Điều
    độ)."""

    code: str = Field(description="Mã kế hoạch thay thế `KH-` (đã hủy).")
    supersedes_code: str = Field(
        description="Mã kế hoạch cũ `KH-`, vẫn giữ nguyên và chạy theo lịch mới.",
    )
    vessel_visit_id: int = Field(description="Id chuyến.")
    visit_code: str = Field(description="Mã chuyến, vd. `MSC ANNA / 245N`.")
    failure_code: Literal["EXPIRED", "FAILED", "NO_RESULT"] = Field(
        description=(
            "EXPIRED (quá hạn), FAILED (bộ tối ưu báo lỗi) hay NO_RESULT (không gợi ý "
            "nào dùng được)."
        ),
    )
    message: str = Field(
        description=(
            'Câu lý do, vd. "Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên."'
        ),
    )
    updated_at: datetime = Field(description="Lúc kế hoạch thay thế bị hủy, UTC.")


class LaneAndAlertAttentionOut(Schema):
    """Mục "Cần xử lý" của D1 ngoài lệnh: các nhóm riêng, mỗi nhóm cũ nhất trước."""

    lane_items: list[LaneAttentionItemOut] = Field(
        description="Mọi lần thử ở làn còn mở (mọi làn, không lọc ca).",
    )
    alert_items: list[AlertAttentionItemOut] = Field(
        description="Mọi cảnh báo đang mở.",
    )
    plan_items: list[PlanAttentionItemOut] = Field(
        description=(
            "Kế hoạch tàu chờ duyệt, chờ lâu nhất trước. Chỉ Điều độ/Quản trị nhận "
            "danh sách; Quản lý nhận danh sách rỗng."
        ),
    )
    replacement_items: list[ReplacementAttentionItemOut] = Field(
        description=(
            "Kế hoạch thay thế không có kết quả (job lỗi hay quá hạn khi tàu đổi lịch; "
            "kế hoạch cũ vẫn mở và chưa có kế hoạch thay thế mới hơn), cũ nhất trước. "
            "Chỉ Điều độ/Quản trị nhận danh sách; Quản lý nhận danh sách rỗng."
        ),
    )


# ---------------------------------------------------------------------------
# Dashboard vận hành (FR-19, màn S1; story 8.2): GET /api/reports/dashboard.
# ---------------------------------------------------------------------------


class BreakdownRowOut(Schema):
    """Một dòng breakdown của KPI: `value` = `numerator` trên `denominator` theo cách
    tính của KPI (tỷ lệ đảo: lần đảo / lần nâng hạ; RTG: lần nâng hạ / giờ hoạt động;
    lấp đầy: container / sức chứa; trạng thái: `value` là số lệnh)."""

    dimension: Dimension = Field(description="Chiều: ZONE, BLOCK, RTG, STATUS.")
    key: str = Field(
        description="Khóa: khu F/H, mã block, id RTG, mã trạng thái lệnh.",
    )
    label: str = Field(description="Nhãn tiếng Việt để hiển thị.")
    value: float | None = Field(description="Giá trị dòng; null khi không có mẫu.")
    numerator: int
    denominator: int


class KpiOut(Schema):
    """Kết quả một KPI (`reporting.services.*_kpi`), cùng hàm với báo cáo S2."""

    code: KpiCode
    title: str = Field(description="Tên KPI tiếng Việt.")
    definition: str = Field(description="Câu định nghĩa tiếng Việt, hiện cạnh số.")
    value: float | None = Field(
        description=(
            "Giá trị, làm tròn 0,1 (lấp đầy làm tròn xuống); null khi không có mẫu."
        ),
    )
    unit: str = Field(description="Đơn vị: %, phút, lệnh/giờ, giờ, lệnh.")
    sample_size: int = Field(description="Số mẫu tính ra giá trị.")
    breakdown: list[BreakdownRowOut]
    ignored_filters: list[str] = Field(
        description="Tên bộ lọc có giá trị mà KPI không áp dụng được.",
    )
    extra: dict[str, float | None] = Field(
        description="Giá trị phụ: `p95` ở thời gian xe trong cảng và dwell time.",
    )


class PeriodOut(Schema):
    """Khoảng nửa mở `[start, end)`, ISO-8601 có múi giờ."""

    start: datetime
    end: datetime


class HourBucketOut(Schema):
    """Số lần nâng hạ theo lệnh (không tính cặp đã hoàn tác) trong một khung giờ đồng
    hồ theo múi giờ `MIS_TIME_ZONE` (giờ Việt Nam); khung không có lần nào là 0."""

    start: datetime = Field(description="Đầu khung giờ đồng hồ (giờ Việt Nam).")
    count: int = Field(description="Số lần nâng hạ theo lệnh trong khung giờ.")


class DashboardOut(Schema):
    """Dữ liệu màn S1 (`reporting.services.dashboard`), tính lại mỗi lần gọi: KPI cùng
    hàm với báo cáo S2, cho hôm nay và cả ngày hôm qua."""

    today: PeriodOut = Field(
        description=(
            "Hôm nay: 00:00 giờ Việt Nam tới `generated_at`. Vừa đúng 00:00 thì `end` "
            "là 00:00:01 (sau `generated_at` một giây) để khoảng không rỗng."
        ),
    )
    yesterday: PeriodOut = Field(description="Cả ngày hôm qua, giờ Việt Nam.")
    kpis_today: list[KpiOut] = Field(description="Sáu KPI của khoảng hôm nay.")
    kpis_yesterday: list[KpiOut] = Field(
        description="Sáu KPI của cả ngày hôm qua (cùng thứ tự).",
    )
    hourly_today: list[HourBucketOut] = Field(
        description="Nâng hạ theo giờ hôm nay, tới khung giờ hiện tại.",
    )
    hourly_yesterday: list[HourBucketOut] = Field(
        description="Nâng hạ theo giờ hôm qua, đủ 24 khung.",
    )
    blocks: list[BlockOverviewOut] = Field(
        description="Mọi block (như tổng quan bãi không lọc): F1…F12 rồi H1…H12.",
    )
    zones: ZonesOut
    simulated: bool = Field(
        description="Khoảng từ đầu hôm qua tới lúc đọc chạm dữ liệu giả lập.",
    )
    generated_at: datetime = Field(
        description=(
            "Giờ máy chủ làm mốc cho các khoảng (`today.end`), lấy ngay trước khi mở "
            "snapshot đọc."
        ),
    )


# ---------------------------------------------------------------------------
# Báo cáo KPI (FR-20, màn S2; story 8.3 phần A): GET /api/reports/kpi và
# GET /api/reports/events.
# ---------------------------------------------------------------------------


class KpiReportQuery(Schema):
    """Bộ lọc chung của báo cáo S2 (`reporting.rules.kpi.KpiFilter`): khoảng nửa mở
    `[start, end)` bắt buộc, block/khu, chuyến tàu. Có cả `block_codes` và `zone` thì
    lấy giao. Lỗi báo ở chính trường, mỗi trường một câu (vd. `start >= end` báo ở
    `end`, mã block lạ ở `block_codes`). Tham số để trống coi như không gửi."""

    start: datetime = Field(
        description="Từ thời điểm này, gồm cả nó (ISO-8601 có múi giờ).",
    )
    end: datetime = Field(
        description=(
            "Đến trước thời điểm này, không gồm nó (ISO-8601 có múi giờ); phải sau "
            "`start`."
        ),
    )
    block_codes: list[str] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description="Mã block (lặp được, vd. `?block_codes=F1&block_codes=H3`).",
    )
    zone: str | None = Field(None, description="Khu: `F` hoặc `H`.")
    vessel_visit_id: int | None = Field(
        None,
        description="Id chuyến tàu; chuyến không có là 422 ở trường này.",
    )

    @field_validator("zone", "vessel_visit_id", mode="before")
    @classmethod
    def blank_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("block_codes", mode="wrap")
    @classmethod
    def one_error_per_field(
        cls,
        value: Any,
        handler: ValidatorFunctionWrapHandler,
    ) -> Any:
        """Lỗi ở lần lặp nào cũng báo ở chính trường, xem `first_error_only`."""
        return first_error_only(value, handler)


class ReportEventQuery(KpiReportQuery):
    """Bộ lọc của nhật ký tác nghiệp (như `KpiReportQuery`) và trang keyset."""

    cursor: str | None = Field(
        None,
        description="`next_cursor` của trang trước; bỏ trống để lấy trang đầu.",
    )
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)

    @field_validator("cursor", mode="before")
    @classmethod
    def blank_cursor_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class KpiReportOut(Schema):
    """Phần KPI của báo cáo S2 (`reporting.services.kpi_report_page`): đúng một lời gọi
    `kpi_report`, cùng hàm với dashboard S1, nên cùng khoảng thì cùng số. Tồn bãi theo
    block/khu là breakdown của YARD_FILL (tại `period.end`)."""

    period: PeriodOut = Field(
        description=(
            "Khoảng tính KPI: khoảng của bộ lọc, `end` ở sau giờ máy chủ thì cắt ở giờ "
            "máy chủ (như hôm nay của dashboard S1)."
        ),
    )
    kpis: list[KpiOut] = Field(description="Sáu KPI theo thứ tự `KpiCode`.")
    simulated: bool = Field(description="Khoảng của bộ lọc chạm dữ liệu giả lập.")
    generated_at: datetime = Field(description="Giờ máy chủ lúc đọc.")


class ReportEventOut(Schema):
    """Một dòng nhật ký tác nghiệp: một sự kiện vị trí (PLACE/MOVE/REMOVE, mọi nguồn,
    kể cả đã bị hoàn tác). Không có tác nhân hay dữ liệu cá nhân."""

    id: int
    occurred_at: datetime = Field(
        description=(
            "Lúc transaction ghi bắt đầu (đồng hồ hệ thống), không phải lúc commit."
        ),
    )
    kind: EventKind = Field(description="Thao tác: PLACE, MOVE, REMOVE.")
    cause: EventCause = Field(
        description="Nguồn thao tác: ORDER, IMPORT, CORRECTION, UNDO, SEED.",
    )
    order_code: str | None = Field(
        description="Mã lệnh `L-…` khi thao tác theo lệnh; null nếu không.",
    )
    order_kind: OrderKind | None = Field(
        description="Loại lệnh khi thao tác theo lệnh; null nếu không.",
    )
    container_number: str = Field(description="Số container lúc ghi (11 ký tự).")
    src: str | None = Field(
        description="Ô nguồn `BLOCK-bay-row-tier` (MOVE, REMOVE); null nếu không có.",
    )
    dst: str | None = Field(
        description="Ô đích `BLOCK-bay-row-tier` (PLACE, MOVE); null nếu không có.",
    )
    rtg_code: str | None = Field(description="Mã RTG của lệnh; null nếu không có.")
    suggestion_source: TargetSource | None = Field(
        description=(
            "Nguồn ô đích của lệnh lúc ghi: SUGGESTION, FALLBACK, MANUAL; null nếu "
            "không có."
        ),
    )
    reversed: bool = Field(description="Đã bị bù bằng một sự kiện hoàn tác.")
    simulated: bool = Field(description="Ghi trong một lần nạp lịch sử giả lập.")


class ReportEventPageOut(Schema):
    """Một trang nhật ký tác nghiệp, mới nhất trước (keyset theo thời điểm, id)."""

    items: list[ReportEventOut]
    next_cursor: str | None = Field(
        description="Truyền lại làm `cursor` để lấy trang sau; null khi đã hết.",
    )


class ReportExportIn(KpiReportQuery):
    """Yêu cầu xuất báo cáo (story 8.3 phần B): định dạng file và cùng bộ lọc với
    `GET /api/reports/kpi`."""

    format: ReportFormat = Field(
        description=(
            "Định dạng file: `XLSX` hoặc `PDF` (xuất CSV cho AI qua "
            "`POST /api/reports/ai-exports`)."
        ),
    )


class AiHistoryExportIn(KpiReportQuery):
    """Yêu cầu "Xuất CSV cho AI" (story 8.5 phần B): cùng bộ lọc với
    `GET /api/reports/kpi`, không có định dạng (luôn `AI_CSV`)."""


class ReportExportStartedOut(Schema):
    """Việc xuất vừa xếp: id để hỏi trạng thái và tải file."""

    task_id: int


class ReportExportErrorOut(Schema):
    """Lỗi của việc xuất: mã `ErrorCode` (vd. `REPORT_NO_DATA`) và câu tiếng Việt."""

    code: str
    message: str


class ReportExportOut(Schema):
    """Trạng thái một việc xuất của chính người gọi."""

    id: int
    format: ExportFormat | None = Field(
        description="Định dạng file đã yêu cầu (`AI_CSV`: CSV dữ liệu lịch sử cho AI).",
    )
    status: ExportStatus = Field(
        description=(
            "QUEUED (chờ worker), RUNNING (đang dựng file), DONE (xong, có file), "
            "FAILED (xem `error`)."
        ),
    )
    progress_done: int = Field(description="Số trang dữ liệu đã đọc.")
    progress_total: int | None = Field(description="Tổng số trang; null khi chưa biết.")
    error: ReportExportErrorOut | None = Field(
        description="Lỗi khi FAILED, vd. REPORT_NO_DATA (khoảng không có dữ liệu).",
    )
    file_name: str | None = Field(
        description=(
            "Tên file tải về khi DONE: `bao-cao-kpi_<từ>_<đến>.xlsx|pdf`, hoặc "
            "`du-lieu-ai_<từ>_<đến>.csv` với `AI_CSV`."
        ),
    )
    rows: int | None = Field(
        description=(
            "XLSX/PDF: số dòng nhật ký tác nghiệp trong file. `AI_CSV`: số lượt "
            "container đã ghi (không phải số dòng CSV)."
        ),
    )
    truncated: bool = Field(
        description=(
            "Nhật ký bị cắt ở MIS_REPORT_EXPORT_MAX_EVENTS dòng; với `AI_CSV`: số lượt "
            "bị cắt ở MIS_AI_EXPORT_MAX_VISITS."
        ),
    )
    simulated: bool = Field(description="Khoảng xuất chạm dữ liệu giả lập.")
    ready: bool = Field(
        description="Có file để tải (DONE, chưa bị dọn, file còn trong kho riêng).",
    )
    expired: bool = Field(
        description=(
            "File đã bị dọn sau MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS ngày; xuất lại "
            "để có file mới."
        ),
    )


# ---------------------------------------------------------------------------
# Dữ liệu lịch sử cho AI (FR-21; story 8.5 phần A): GET /api/ext/v1/ai/container-visits.
# Danh sách trường này là danh sách trường của hợp đồng EXT/V1 mục 4.
# ---------------------------------------------------------------------------


class AiContainerVisitQuery(Schema):
    """Bộ lọc của dữ liệu lịch sử AI: khoảng nửa mở `[from, to)` bắt buộc, khu, block,
    chuyến tàu, trang keyset. Có cả `block` và `zone` thì lấy giao. Tham số để trống
    coi như không gửi."""

    from_: datetime = Field(
        alias="from",
        description=(
            "Từ thời điểm này, gồm cả nó (ISO-8601 có múi giờ); phải trước giờ máy chủ."
        ),
    )
    to: datetime = Field(
        description=(
            "Đến trước thời điểm này, không gồm nó (ISO-8601 có múi giờ); phải sau "
            "`from`, khoảng tối đa 366 ngày. Ở tương lai thì dữ liệu cắt ở giờ máy chủ."
        ),
    )
    zone: str | None = Field(None, description="Khu: `F` hoặc `H`.")
    block: list[str] = Field(
        default_factory=list,
        max_length=MAX_FILTER_VALUES,
        description="Mã block (lặp được, vd. `?block=F1&block=H3`).",
    )
    vessel_visit_id: int | None = Field(
        None,
        description="Id chuyến tàu; chuyến không có là 422 ở trường này.",
    )
    cursor: str | None = Field(
        None,
        description="`next_cursor` của trang trước; bỏ trống để lấy trang đầu.",
    )
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)

    @field_validator("zone", "vessel_visit_id", "cursor", mode="before")
    @classmethod
    def blank_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("limit", mode="before")
    @classmethod
    def blank_limit_is_default(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_LIMIT
        return value

    @field_validator("block", mode="wrap")
    @classmethod
    def one_error_per_field(
        cls,
        value: Any,
        handler: ValidatorFunctionWrapHandler,
    ) -> Any:
        """Bỏ giá trị trống (`?block=`); lỗi ở lần lặp nào cũng báo ở chính trường, xem
        `first_error_only`."""
        if isinstance(value, list):
            value = [
                item
                for item in value
                if not (isinstance(item, str) and not item.strip())
            ]
        return first_error_only(value, handler)


class AiPositionOut(Schema):
    """Một đoạn vị trí của lượt: mỗi lần đặt (PLACE) hay dời (MOVE) hợp lệ mở một đoạn
    ở ô đích. Không tính thao tác đã hoàn tác."""

    slot: str = Field(description="Mã ô `BLOCK-bay-row-tier`, vd. `F5-31-2-3`.")
    from_: datetime = Field(
        validation_alias=AliasChoices("from_", "from"),
        serialization_alias="from",
        description="Lúc đặt hay dời vào ô (ISO-8601 có múi giờ).",
    )
    to: datetime | None = Field(
        description=(
            "Lúc đoạn kế tiếp bắt đầu hoặc lúc rời bãi; null khi container còn ở ô này "
            "tại mốc cắt `min(to, giờ máy chủ)`."
        ),
    )
    cause: EventCause = Field(
        description="Nguồn thao tác mở đoạn: ORDER, IMPORT, CORRECTION, SEED.",
    )
    suggestion_source: TargetSource | None = Field(
        description=(
            "Nguồn ô đích của lệnh lúc ghi: MANUAL (gán tay), SUGGESTION (bộ tối ưu), "
            "FALLBACK (luật dự phòng); null khi không theo lệnh hoặc mã lạ."
        ),
    )
    fallback_version: str | None = Field(
        description=(
            "Phiên bản luật dự phòng khi ô từ luật dự phòng; null khi không có."
        ),
    )


class AiContainerVisitOut(Schema):
    """Một lượt container (một lần vào cảng) dựng từ sổ thao tác vị trí, tới mốc cắt
    `min(to, giờ máy chủ)`. Không có dữ liệu cá nhân (biển số, tài xế, seal, ảnh, người
    thao tác)."""

    visit_id: int = Field(description="Id lượt container; khóa phân trang.")
    container_number: str = Field(description="Số container (11 ký tự).")
    category: CargoKind = Field(description="Loại hàng: GP, RF (lạnh), DG (nguy hiểm).")
    direction: BlockDirection = Field(description="Hướng hàng: EXPORT, IMPORT, EMPTY.")
    vgm_kg: int | None = Field(
        description="VGM (kg), giá trị hiện tại của lượt; null khi chưa có.",
    )
    vessel_visit: str | None = Field(
        description=(
            "Mã chuyến tàu (`TÊN TÀU / số chuyến`), giá trị hiện tại; null khi lượt "
            "không gắn chuyến."
        ),
    )
    vessel_visit_id: int | None = Field(
        description=(
            "Id chuyến tàu (cùng id với tham số `vessel_visit_id`), giá trị hiện tại; "
            "null khi lượt không gắn chuyến."
        ),
    )
    pod: str | None = Field(
        description="Cảng đích (UN/LOCODE), giá trị hiện tại; null khi trống.",
    )
    yard_in_at: datetime | None = Field(
        description="Lúc đặt vào bãi lần đầu (PLACE hợp lệ đầu tiên).",
    )
    yard_out_at: datetime | None = Field(
        description="Lúc rời bãi (REMOVE hợp lệ); null khi chưa rời trước mốc cắt.",
    )
    exit: YardExit | None = Field(
        description="Nơi rời bãi: VESSEL (lên tàu), TRUCK (lên xe); null khi chưa rời.",
    )
    dwell_hours: float | None = Field(
        description=(
            "`yard_out_at - yard_in_at` theo giờ, làm tròn 2 chữ số; null khi chưa rời."
        ),
    )
    simulated: bool = Field(
        description="Lượt có sự kiện ghi trong một lần nạp lịch sử giả lập.",
    )
    positions: list[AiPositionOut] = Field(
        description="Các đoạn vị trí theo thứ tự ghi.",
    )


class AiContainerVisitPageOut(Schema):
    """Một trang lượt container, tăng dần theo `visit_id` (keyset)."""

    items: list[AiContainerVisitOut]
    next_cursor: str | None = Field(
        description="Truyền lại làm `cursor` để lấy trang sau; null khi đã hết.",
    )


# ---------------------------------------------------------------------------
# Replay nhật ký tác nghiệp cho Unity (FR-27; story 8.6 phần B): danh sách trường của
# hợp đồng, tuần tự hóa `reporting.services.unity_replay`.
# ---------------------------------------------------------------------------


class UnityReplayQuery(Schema):
    """Khoảng replay nửa mở `[from, to)` bắt buộc và trang keyset. Tham số để trống coi
    như không gửi."""

    from_: datetime = Field(
        alias="from",
        description="Từ thời điểm này, gồm cả nó (ISO-8601 có múi giờ).",
    )
    to: datetime = Field(
        description=(
            "Đến trước thời điểm này, không gồm nó (ISO-8601 có múi giờ); phải sau "
            "`from`, khoảng tối đa 31 ngày (setting), và không sau giờ máy chủ trừ cửa "
            "sổ ổn định (mặc định 10 phút)."
        ),
    )
    cursor: str | None = Field(
        None,
        description=(
            "`next_cursor` của trang trước (cùng `from`, `to`); bỏ trống để lấy trang "
            "đầu."
        ),
    )
    limit: int = Field(
        UNITY_DEFAULT_LIMIT,
        ge=1,
        le=UNITY_MAX_LIMIT,
        description=(
            f"Số sự kiện tối đa mỗi trang (mặc định {UNITY_DEFAULT_LIMIT}, tối đa "
            f"{UNITY_MAX_LIMIT})."
        ),
    )

    @field_validator("cursor", mode="before")
    @classmethod
    def blank_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("limit", mode="before")
    @classmethod
    def blank_limit_is_default(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return UNITY_DEFAULT_LIMIT
        return value


class UnityBlockOut(Schema):
    """Kích thước một block (giá trị hiện tại của danh mục)."""

    code: str = Field(description="Mã block, vd. `F5`.")
    zone: BlockDirection = Field(
        description=(
            "Hướng hàng của khu: EXPORT, IMPORT, EMPTY (cùng nghĩa `zone` trong "
            "snapshot của job tối ưu)."
        ),
    )
    bays: int = Field(description="Số bay.")
    rows: int = Field(description="Số row.")
    tiers: int = Field(description="Số tier.")


class UnityOccupiedOut(Schema):
    """Một ô có container trong ảnh chụp tồn bãi."""

    slot: SlotSchema = Field(description="Ô container đang nằm.")
    container_id: int = Field(
        description=(
            "Id lượt container (nội bộ MIS): khóa gộp ảnh chụp với `container_id` của "
            "sự kiện."
        ),
    )
    container_number: str = Field(
        description=(
            "Số container (11 ký tự), giá trị hiện tại của lượt; chỉ để hiển thị."
        ),
    )
    category: CargoKind = Field(
        description="Loại hàng: GP, RF (lạnh), DG (nguy hiểm); giá trị hiện tại.",
    )


class UnitySnapshotOut(Schema):
    """Ảnh chụp tồn bãi tại `from`: gộp mọi sự kiện vị trí có `event_id` ≤ mốc cắt
    của `from` (`event_id` lớn nhất trong các sự kiện có `occurred_at < from`)."""

    at: datetime = Field(description="Thời điểm của ảnh chụp (= `from`).")
    blocks: list[UnityBlockOut] = Field(description="Mọi block của bãi.")
    occupied: list[UnityOccupiedOut] = Field(
        description=(
            "Các ô có container, sắp theo block (chữ khu, số block), bay, row, tier."
        ),
    )


class UnityEventOut(Schema):
    """Một sự kiện của nhật ký tác nghiệp. Không có người thao tác, lời gọi hay dữ liệu
    cá nhân (biển số, tài xế, ảnh)."""

    event_id: int = Field(
        description="Id sự kiện: thứ tự ghi, khóa sắp xếp và gộp (tăng dần).",
    )
    kind: EventKind = Field(
        description=(
            "PLACE (đặt), MOVE (dời), REMOVE (nhấc), GATE_IN (qua cổng vào, không "
            "có ô), GATE_OUT (rời cảng qua cổng trên xe lấy hàng, không có ô)."
        ),
    )
    cause: EventCause = Field(
        description=(
            "Nguồn thao tác: ORDER (lệnh), IMPORT (nhập tồn bãi), CORRECTION (sửa tồn "
            "bãi), UNDO (hoàn tác), SEED (dữ liệu mẫu)."
        ),
    )
    occurred_at: datetime = Field(
        description=(
            "Thời điểm ghi (lúc transaction ghi bắt đầu). Chỉ để hiển thị: sắp và gộp "
            "theo `event_id`."
        ),
    )
    container_id: int | None = Field(
        description=(
            "Id lượt container (nội bộ MIS): khóa gộp với `container_id` của ảnh chụp; "
            "null khi sự kiện không gắn container."
        ),
    )
    container_number: str = Field(
        description="Số container ghi trên sự kiện (11 ký tự); chỉ để hiển thị.",
    )
    src_slot: SlotSchema | None = Field(
        description="Ô nguồn (MOVE, REMOVE); không có thì null.",
    )
    dst_slot: SlotSchema | None = Field(
        description="Ô đích (PLACE, MOVE); không có thì null.",
    )
    order_code: str | None = Field(
        description=(
            "Mã lệnh gây ra thao tác (vd. L-0931); chỉ cause ORDER, không thì null."
        ),
    )
    order_kind: OrderKind | None = Field(
        description="Loại lệnh; chỉ cause ORDER, mã lạ thì null.",
    )
    equipment_code: str | None = Field(
        description="Mã thiết bị (RTG) thực hiện lệnh; không có thì null.",
    )
    suggestion_source: TargetSource | None = Field(
        description=(
            "Nguồn ô đích của lệnh lúc ghi: MANUAL, SUGGESTION, FALLBACK; không có hay "
            "mã lạ thì null."
        ),
    )
    fallback_version: str | None = Field(
        description="Phiên bản luật dự phòng đã gợi ý ô; không có thì null.",
    )
    reverses_id: int | None = Field(
        description=(
            "`event_id` của sự kiện bị hoàn tác; chỉ cause UNDO, không thì null."
        ),
    )
    exit_via: YardExit | None = Field(
        description="Nơi rời bãi khi nhấc (REMOVE): VESSEL (lên tàu), TRUCK (lên xe).",
    )
    simulated: bool = Field(
        description="Sự kiện ghi trong một lần nạp lịch sử giả lập.",
    )


class UnityReplayPageOut(Schema):
    """Một trang replay: ảnh chụp tồn bãi tại `from` (chỉ trang đầu) và các sự kiện có
    mốc cắt của `from` < `event_id` ≤ mốc cắt của `to`, tăng dần theo `event_id`."""

    snapshot: UnitySnapshotOut | None = Field(
        description=(
            "Ảnh chụp tồn bãi tại `from`; chỉ có ở trang đầu, các trang sau null."
        ),
    )
    items: list[UnityEventOut]
    next_cursor: str | None = Field(
        description="Truyền lại làm `cursor` để lấy trang sau; null khi đã hết.",
    )
