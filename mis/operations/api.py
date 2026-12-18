"""Lớp api của `operations`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

from ninja import Query
from ninja import Router
from ninja import Status

from mis.catalog.rules.equipment import BlockAssignment
from mis.catalog.rules.equipment import EquipmentChanges
from mis.catalog.rules.equipment import NewEquipment
from mis.catalog.rules.vessel_visit import NewVesselVisit
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.schemas import EquipmentListOut
from mis.catalog.schemas import EquipmentOut
from mis.catalog.schemas import VesselVisitOut
from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.operations import services
from mis.operations.rules.shift_assignment import NewShiftAssignment
from mis.operations.rules.work_order import CabinGuard

# Ninja đọc annotation của endpoint lúc chạy: schema body phải import thật.
from mis.operations.schemas import AttentionListOut
from mis.operations.schemas import CabinActionIn
from mis.operations.schemas import CabinActionOut
from mis.operations.schemas import CabinOrdersOut
from mis.operations.schemas import CabinUndoOut
from mis.operations.schemas import CancelIn
from mis.operations.schemas import EquipmentCreateIn
from mis.operations.schemas import EquipmentStatusIn
from mis.operations.schemas import EquipmentUpdateIn
from mis.operations.schemas import IncidentIn
from mis.operations.schemas import IncidentOut
from mis.operations.schemas import InventoryCorrectionIn
from mis.operations.schemas import InventoryCorrectionOut
from mis.operations.schemas import PlanCancelIn
from mis.operations.schemas import PlanItemSlotsOut
from mis.operations.schemas import PlanRecomputeIn
from mis.operations.schemas import ReassignIn
from mis.operations.schemas import ResumeIn
from mis.operations.schemas import RetargetIn
from mis.operations.schemas import RtgBlocksIn
from mis.operations.schemas import ShiftAssignmentCreateIn
from mis.operations.schemas import ShiftAssignmentIdPath
from mis.operations.schemas import ShiftAssignmentListOut
from mis.operations.schemas import ShiftAssignmentListQuery
from mis.operations.schemas import ShiftAssignmentOut
from mis.operations.schemas import ShiftAssignmentRemoveIn
from mis.operations.schemas import TargetAckIn
from mis.operations.schemas import TargetSlotCheckQuery
from mis.operations.schemas import TargetSlotsOut
from mis.operations.schemas import TargetSlotsQuery
from mis.operations.schemas import TransferCreateIn
from mis.operations.schemas import TransferSlotCheckQuery
from mis.operations.schemas import TransferSlotOut
from mis.operations.schemas import TransferSlotsOut
from mis.operations.schemas import TransferSlotsQuery
from mis.operations.schemas import VesselPlanApproveOut
from mis.operations.schemas import VesselPlanDetailOut
from mis.operations.schemas import VesselPlanItemOut
from mis.operations.schemas import VesselPlanListQuery
from mis.operations.schemas import VesselPlanPageOut
from mis.operations.schemas import VesselVisitCancelImpactOut
from mis.operations.schemas import VesselVisitCancelIn
from mis.operations.schemas import VesselVisitCreateIn
from mis.operations.schemas import VesselVisitIdPath
from mis.operations.schemas import VesselVisitListQuery
from mis.operations.schemas import VesselVisitRowOut
from mis.operations.schemas import VesselVisitRowPageOut
from mis.operations.schemas import VesselVisitUpdateIn
from mis.operations.schemas import WorkOrderIdPath
from mis.operations.schemas import WorkOrderOut
from mis.operations.schemas import WorkOrderQueueOut
from mis.operations.schemas import WorkOrderQueueQuery

if TYPE_CHECKING:
    from mis.catalog.services import EquipmentView
    from mis.operations.services import CabinActionResult
    from mis.operations.services import CabinUndoResult
    from mis.operations.services import IncidentResult
    from mis.operations.services import InventoryCorrection
    from mis.operations.services import PlanApproval
    from mis.operations.services import ShiftAssignmentView
    from mis.operations.services import VesselPlanDetail
    from mis.operations.services import VesselPlanItem
    from mis.operations.services import VesselVisitRow
    from mis.operations.services import WorkOrderSummary

router = Router(tags=["equipment"])

# ---------------------------------------------------------------------------
# Thiết bị (FR-03; story 2.2): danh sách; thêm, sửa mã, đổi trạng thái, gán block cho
# RTG (chỉ Điều độ/Quản trị, ma trận quyền). Không có thiết bị: 404.
#
# Danh sách (GET /api/equipment) đọc dữ liệu của `catalog` qua `catalog.services`,
# nhưng phải mount ở router này: Ninja dựng mỗi router thành URL pattern riêng, nên GET
# ở router `catalog` và POST cùng đường dẫn ở router này thì Django chỉ khớp pattern
# đầu tiên, phương thức kia nhận 405.
# ---------------------------------------------------------------------------

# Id đối tượng của `Idempotency-Key` khi không có thiết bị mang mã trên đường dẫn: id
# thật bắt đầu từ 1, và service trả 404 (không lưu phản hồi) nên không có lần gửi lại.
MISSING_TARGET = 0


def _equipment_body(equipment: EquipmentView) -> dict[str, Any]:
    """Body JSON của `EquipmentOut` (lưu được vào CSDL cho lần gửi lại)."""
    return EquipmentOut.model_validate(equipment).model_dump(mode="json")


@router.get("/equipment", response=EquipmentListOut, operation_id="list_equipment")
def list_equipment(request):
    """Mọi thiết bị: STS trước RTG, trong mỗi loại theo mã; mỗi mục kèm mã các block
    RTG phụ trách theo vị trí F1…H12 (STS rỗng; RTG bảo trì vẫn giữ block). Chưa có
    thiết bị thì danh sách rỗng.

    Lái RTG chỉ nhận RTG của mình (RTG trong phân công của ca hiện tại), chưa được gán
    thì danh sách rỗng."""
    return services.list_equipment(user_actor(request.user))


@router.post("/equipment", response=EquipmentOut, operation_id="create_equipment")
def create_equipment(request, payload: EquipmentCreateIn):
    """Thêm một STS hoặc RTG; trạng thái bắt đầu là ACTIVE, `version` 1, chưa phụ trách
    block nào. Không cần lý do.

    Mã sai định dạng, hoặc đã có (kể cả khác hoa thường): 422 VALIDATION_ERROR ở `code`.
    """
    return services.create_equipment(
        user_actor(request.user),
        NewEquipment(code=payload.code, type=payload.type),
    )


@router.get(
    "/equipment/{code}",
    response=EquipmentOut,
    operation_id="get_equipment",
)
def get_equipment(request, code: str):
    """Một thiết bị theo mã (không phân biệt hoa thường), kèm block RTG phụ trách.
    Không có thiết bị: 404. Lái RTG chỉ đọc được RTG của mình (phân công của ca hiện
    tại); thiết bị khác cũng là 404."""
    return services.get_equipment(user_actor(request.user), code)


@router.patch(
    "/equipment/{code}",
    response=EquipmentOut,
    operation_id="update_equipment",
)
def update_equipment(request, code: str, payload: EquipmentUpdateIn):
    """Sửa mã một thiết bị (kèm `version`); không cần lý do, không đổi được loại.

    Không có thiết bị: 404. `version` cũ: 409 STALE_VERSION. Mã sai định dạng hoặc đã
    có: 422 VALIDATION_ERROR ở `code`. Không có gì thay đổi: 200, `version` giữ nguyên.
    """
    return services.update_equipment(
        user_actor(request.user),
        code,
        EquipmentChanges(version=payload.version, code=payload.code),
    )


@router.post(
    "/equipment/{code}/status",
    response=EquipmentOut,
    operation_id="set_equipment_status",
)
def set_equipment_status(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
    payload: EquipmentStatusIn,
):
    """Chuyển thiết bị sang ACTIVE hoặc MAINTENANCE; không cần lý do. RTG bảo trì vẫn
    giữ block phụ trách.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không đổi lần hai. Đang ở đúng trạng thái này: 409 INVALID_TRANSITION. Không có
    thiết bị: 404.
    """
    reply = services.set_equipment_status.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=services.find_equipment_id(code) or MISSING_TARGET,
            body=_equipment_body,
        ),
        user_actor(request.user),
        code,
        payload.status,
    )
    return Status(reply.status, reply.body)


@router.put(
    "/equipment/{code}/blocks",
    response=EquipmentListOut,
    operation_id="assign_rtg_blocks",
)
def assign_rtg_blocks(request, code: str, payload: RtgBlocksIn):
    """Đặt tập block RTG này phụ trách (thay hẳn tập cũ), kèm `version` của RTG; trả
    danh sách thiết bị như GET /api/equipment.

    Block đang do RTG khác phụ trách thì chuyển sang RTG này (version của RTG kia cũng
    tăng). Tập rỗng là bỏ gán hết. Không có thiết bị: 404. STS: 409
    INVALID_TRANSITION. `version` cũ: 409 STALE_VERSION. Mã block không có trong bãi:
    422 VALIDATION_ERROR ở `blocks`.
    """
    return services.assign_rtg_blocks(
        user_actor(request.user),
        code,
        BlockAssignment(version=payload.version, blocks=tuple(payload.blocks)),
    )


# ---------------------------------------------------------------------------
# Tàu/chuyến (FR-01; story 2.3): danh sách (Điều độ/Quản trị, Quản lý, Khách hàng,
# GATE); thêm, sửa, xem trước và hủy chuyến (story 6.6 phần B) chỉ Điều độ/Quản trị (ma
# trận quyền). Không có chuyến: 404. Không xóa chuyến; chuyến đã hủy vẫn có trong danh
# sách.
#
# Danh sách mount ở router này (cùng đường dẫn với lệnh thêm), như danh sách thiết bị.
# ---------------------------------------------------------------------------


@router.get(
    "/vessel-visits",
    response=VesselVisitRowPageOut,
    operation_id="list_vessel_visits",
    tags=["vessel-visits"],
)
def list_vessel_visits(request, query: Query[VesselVisitListQuery]):
    """Mọi chuyến, theo ETA tăng, rồi tên tàu, số chuyến; phân trang `limit`/`offset`.
    Chưa có chuyến thì danh sách rỗng.

    `open=true`: chỉ chuyến còn trước cut-off (cut-off sau giờ máy chủ), sắp theo
    cut-off tăng, cho ô chọn chuyến khi đăng ký hạ hàng xuất.

    `order_count` (story 6.1): số lệnh chưa hủy thuộc kế hoạch tàu của chuyến; chỉ Điều
    độ/Quản trị và Quản lý nhận số, Khách hàng và GATE nhận null."""
    return services.list_vessel_visit_rows(
        user_actor(request.user),
        limit=query.limit,
        offset=query.offset,
        open_only=bool(query.open),
    )


@router.post(
    "/vessel-visits",
    response=VesselVisitOut,
    operation_id="create_vessel_visit",
    tags=["vessel-visits"],
)
def create_vessel_visit(request, payload: VesselVisitCreateIn):
    """Thêm một chuyến; `version` bắt đầu là 1. Không cần lý do.

    Thiếu trường, sai định dạng (kể cả thời điểm không có múi giờ) hay sai thứ tự thời
    gian (ETA ≤ ETB ≤ ETD, cut-off trước ETB): 422 VALIDATION_ERROR theo trường. Tàu đã
    có chuyến cùng số chuyến (kể cả khác hoa thường): 422 ở `voyage_no`.
    """
    # Schema và `NewVesselVisit` có cùng tập trường (test giữ khớp).
    return services.create_vessel_visit(
        user_actor(request.user),
        NewVesselVisit(**payload.model_dump()),
    )


@router.patch(
    "/vessel-visits/{vessel_visit_id}",
    response=VesselVisitOut,
    operation_id="update_vessel_visit",
    tags=["vessel-visits"],
)
def update_vessel_visit(
    request,
    vessel_visit_id: VesselVisitIdPath,
    payload: VesselVisitUpdateIn,
):
    """Sửa một chuyến: gửi các trường muốn đổi kèm `version`; không cần lý do. Luật
    kiểm trên bản sau khi sửa.

    Không có chuyến: 404. `version` cũ: 409 STALE_VERSION. Sai luật hay trùng: 422
    VALIDATION_ERROR theo trường. Không có gì thay đổi: 200, `version` giữ nguyên.
    """
    # Schema và `VesselVisitChanges` có cùng tập trường (test giữ khớp).
    return services.update_vessel_visit(
        user_actor(request.user),
        vessel_visit_id,
        VesselVisitChanges(**payload.model_dump()),
    )


@router.get(
    "/vessel-visits/{vessel_visit_id}/cancel-impact",
    response=VesselVisitCancelImpactOut,
    operation_id="get_vessel_visit_cancel_impact",
    tags=["vessel-visits"],
)
def get_vessel_visit_cancel_impact(request, vessel_visit_id: VesselVisitIdPath):
    """Xem trước hủy chuyến (câu xác nhận ở D4): số kế hoạch còn sống, số lệnh sẽ bị
    hủy, số lệnh đang làm được giữ, số container chờ vào sẽ bị hủy lượt hay được giữ
    lượt, số giao dịch cổng còn mở (khác 0 thì không hủy được), kèm `version` để gửi
    khi hủy. Chỉ đọc.

    Không có chuyến: 404. Chuyến đã hủy vẫn trả 200, kèm `cancelled_at`, mọi số bằng 0.
    """
    return services.vessel_visit_cancel_impact(
        user_actor(request.user),
        vessel_visit_id,
    )


def _visit_row_body(row: VesselVisitRow) -> dict[str, Any]:
    """Body JSON của `VesselVisitRowOut` (lưu được vào CSDL cho lần gửi lại)."""
    return VesselVisitRowOut.model_validate(row).model_dump(mode="json")


@router.post(
    "/vessel-visits/{vessel_visit_id}/cancel",
    response=VesselVisitRowOut,
    operation_id="cancel_vessel_visit",
    tags=["vessel-visits"],
)
def cancel_vessel_visit(
    request,
    vessel_visit_id: VesselVisitIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: VesselVisitCancelIn,
):
    """Hủy chuyến, kèm `version` và lý do. Mọi kế hoạch tàu còn sống của chuyến (kể cả
    đã duyệt) bị hủy: lệnh chưa bắt đầu bị hủy và nhả ô giữ chỗ, lệnh đang làm giữ
    nguyên. Container chờ vào của chuyến bị hủy lượt, trừ lượt còn lệnh chưa kết thúc.
    Chuyến được đánh dấu đã hủy (không xóa): không còn ở ô chọn chuyến K2, không import
    hay đăng ký giao dịch được. Trả 200 kèm hàng của chuyến; ghi nhật ký cho chuyến, kế
    hoạch, từng lệnh và từng lượt container kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Không có
    chuyến: 404. Chuyến đã hủy, hoặc còn giao dịch cổng chưa xong có container chờ vào:
    409 INVALID_TRANSITION. `version` cũ: 409 STALE_VERSION.
    """
    reply = services.cancel_vessel_visit.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=vessel_visit_id,
            body=_visit_row_body,
        ),
        user_actor(request.user),
        vessel_visit_id,
        payload.version,
        payload.reason,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Phân công RTG theo ca (FR-23, UX-DR51; story 4.1 phần A): gán, bỏ gán (chỉ Điều
# độ/Quản trị); xem (Điều độ/Quản trị, Quản lý, Lái RTG chỉ của mình). Ma trận quyền.
# ---------------------------------------------------------------------------

# Gán không có đối tượng cụ thể trên đường dẫn: `route` của Idempotency-Key là
# `assign_shift/0`.
NEW_ASSIGNMENT_TARGET = 0


def _assignment_body(view: ShiftAssignmentView) -> dict[str, Any]:
    """Body JSON của `ShiftAssignmentOut` (lưu được vào CSDL cho lần gửi lại)."""
    return ShiftAssignmentOut.model_validate(view).model_dump(mode="json")


@router.get(
    "/shift-assignments",
    response=ShiftAssignmentListOut,
    operation_id="list_shift_assignments",
    tags=["shift-assignments"],
)
def list_shift_assignments(request, query: Query[ShiftAssignmentListQuery]):
    """Phân công từ `from_date` (mặc định ngày của ca hiện tại), lọc theo `user_id`;
    theo ngày, ca (ngày trước đêm), rồi mã RTG. Mỗi dòng có người, RTG và trạng thái
    hiện tại của RTG, ca, cờ `removable` (ca chưa kết thúc). Chỉ đọc.

    Lái RTG chỉ nhận phân công của chính mình, bất kể `user_id`.
    """
    return services.list_shift_assignments(
        user_actor(request.user),
        user_id=query.user_id,
        from_date=query.from_date,
    )


@router.post(
    "/shift-assignments",
    response={HTTPStatus.CREATED: ShiftAssignmentOut},
    operation_id="assign_shift",
    tags=["shift-assignments"],
)
def assign_shift(
    request,
    idempotency_key: IdempotencyKeyHeader,
    payload: ShiftAssignmentCreateIn,
):
    """Giao một RTG cho một Lái RTG trong một ca (ngày, DAY/NIGHT); trả 201 kèm phân
    công. Không cần lý do. RTG đang bảo trì vẫn gán được.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không gán lần hai. Tài khoản không có hay không phải Lái RTG: 422 ở `user_id`. RTG
    không có hay không phải RTG: 422 ở `rtg_code`. Ca đã kết thúc: 422 ở `date`. RTG đã
    có người, hoặc người đã có RTG, trong ca đó: 409 SHIFT_TAKEN kèm câu nêu ai hoặc RTG
    nào đang giữ ca.
    """
    reply = services.assign_shift.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=NEW_ASSIGNMENT_TARGET,
            body=_assignment_body,
            status=HTTPStatus.CREATED,
        ),
        user_actor(request.user),
        NewShiftAssignment(
            user_id=payload.user_id,
            rtg_code=payload.rtg_code,
            date=payload.date,
            shift=payload.shift,
        ),
    )
    return Status(reply.status, reply.body)


@router.post(
    "/shift-assignments/{assignment_id}/remove",
    response={HTTPStatus.NO_CONTENT: None},
    operation_id="remove_shift_assignment",
    tags=["shift-assignments"],
)
def remove_shift_assignment(
    request,
    assignment_id: ShiftAssignmentIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: ShiftAssignmentRemoveIn | None = None,
):
    """Bỏ một phân công, kèm lý do (ghi vào nhật ký kiểm toán); trả 204.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại 204. Thiếu lý do:
    422 REASON_REQUIRED. Lý do quá dài: 422 VALIDATION_ERROR ở `reason`. Không có phân
    công: 404. Ca đã kết thúc: 409 INVALID_TRANSITION.
    """
    reply = services.remove_shift_assignment.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=assignment_id,
            body=lambda _: None,
            status=HTTPStatus.NO_CONTENT,
        ),
        user_actor(request.user),
        assignment_id,
        None if payload is None else payload.reason,
    )
    return Status(reply.status, None)


# ---------------------------------------------------------------------------
# Dời container bằng bộ chọn ô (FR-10, FR-11, NFR-05; story 4.3 phần A): đánh giá một
# bay, một mã ô gõ tay (chỉ đọc), tạo lệnh TRANSFER (tạo và phát hành trong một
# transaction). Chỉ Điều độ/Quản trị (ma trận quyền).
# ---------------------------------------------------------------------------


def _work_order_body(summary: WorkOrderSummary) -> dict[str, Any]:
    """Body JSON của `WorkOrderOut` (lưu được vào CSDL cho lần gửi lại). `by_alias`:
    khóa `target_change.from` (story 4.8); mọi endpoint trả lệnh đặt `by_alias=True`."""
    return WorkOrderOut.model_validate(summary).model_dump(mode="json", by_alias=True)


# Hàng đợi tác nghiệp (story 4.4 phần A): đặt trước mọi đường dẫn `/work-orders/{id}`
# để `queue` không bị hiểu là một id.
@router.get(
    "/work-orders/queue",
    response=WorkOrderQueueOut,
    operation_id="list_work_order_queue",
    by_alias=True,
    tags=["work-orders"],
)
def list_work_order_queue(request, query: Query[WorkOrderQueueQuery]):
    """Hàng đợi tác nghiệp: mọi lệnh chưa xong (chưa DONE/CANCELLED) theo thứ tự ưu
    tiên, mỗi lệnh kèm một dòng lý do (máy chủ tính lúc đọc, không lưu): lệnh xếp tàu
    còn ≤ 6 giờ (setting) tới cut-off, kể cả đã quá; lệnh cổng của xe đã gate-in (giờ
    gate-in do Epic 5 cấp, tới lúc đó hạng này luôn trống); lệnh dỡ tàu; còn lại theo
    thời điểm tạo. Lệnh đảo chuyển đứng ngay trước lệnh nó phục vụ.
    Sắp cả hàng đợi rồi mới cắt trang (`offset`, `limit`). Chỉ đọc.

    `rtg` lọc theo mã RTG (`none`: chỉ lệnh chưa có RTG; mã không có: rỗng). Lái RTG chỉ
    nhận lệnh của RTG mình trong ca hiện tại (chưa được gán: rỗng; `rtg` khác RTG mình:
    rỗng).
    """
    return services.list_work_order_queue(
        user_actor(request.user),
        rtg=query.rtg,
        limit=query.limit,
        offset=query.offset,
    )


@router.get(
    "/work-orders/attention",
    response=AttentionListOut,
    operation_id="list_attention",
    tags=["work-orders"],
)
def list_attention(request):
    """Cột "Cần xử lý" (D1): lệnh Tạm dừng vì lý do riêng (sự cố, HC, container bị giữ
    hay bị đè; lệnh chỉ dừng theo lệnh khác không thành mục riêng), lệnh bị chặn lúc
    phát hành, lệnh đã phát hành chưa có RTG. Mỗi lệnh tối đa một mục, mỗi mục đúng
    một hành động (`CHOOSE_SLOT`, `OPEN_MAP`, `OPEN_QUEUE`) và số lệnh phụ thuộc đang
    dừng theo nó. Tạm dừng trước, rồi bị chặn, rồi chưa có RTG; trong mỗi nhóm, mục
    mới trước. Chỉ đọc."""
    return services.list_attention()


@router.get(
    "/work-orders/transfer-slots",
    response=TransferSlotsOut,
    operation_id="list_transfer_slots",
    tags=["work-orders"],
)
def list_transfer_slots(request, query: Query[TransferSlotsQuery]):
    """Bộ chọn ô của lệnh dời container: đánh giá mọi ô của một bay (mọi block, mọi bay
    chọn được) làm ô đích cho container `container_id`, kèm container và ô hiện tại.
    Mỗi ô có trạng thái, cờ đạt, lý do không đạt (mã HC và câu), lệnh giữ chỗ ngay dưới.
    Chỉ đọc, không khóa: máy chủ kiểm lại lúc tạo lệnh.

    Không có lượt: 404. Lượt không nằm trong bãi: 409 INVALID_TRANSITION. Block không
    có: 422 ở `block`. Bay ngoài block: 422 ở `bay`.
    """
    return services.list_transfer_slots(query.container_id, query.block, query.bay)


@router.get(
    "/work-orders/transfer-slots/check",
    response=TransferSlotOut,
    operation_id="check_transfer_slot",
    tags=["work-orders"],
)
def check_transfer_slot(request, query: Query[TransferSlotCheckQuery]):
    """Đánh giá một mã ô gõ tay (vd. `F6-12-3-1`) như một ô của bộ chọn ô. Chỉ đọc.

    Không có lượt: 404. Lượt không nằm trong bãi: 409 INVALID_TRANSITION. Mã ô sai
    dạng, block không có, hoặc bay, row, tier ngoài block: 422 ở `slot` kèm câu.
    """
    return services.check_transfer_slot(query.container_id, query.slot)


@router.post(
    "/work-orders/transfers",
    response={HTTPStatus.CREATED: WorkOrderOut},
    operation_id="create_transfer",
    by_alias=True,
    tags=["work-orders"],
)
def create_transfer(
    request,
    idempotency_key: IdempotencyKeyHeader,
    payload: TransferCreateIn,
):
    """Tạo lệnh dời container (TRANSFER, nguồn ô đích MANUAL) và phát hành ngay; trả 201
    kèm lệnh (RELEASED, RTG theo block nguồn hoặc null). Không cần lý do; ghi nhật ký.
    Container bị đè (story 5.6): vẫn 201 nhưng lệnh ở PLANNING (chưa giữ ô đích); MIS
    đã yêu cầu chuỗi đảo chuyển, lệnh phát hành khi chuỗi được áp dụng.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không tạo lần hai. Máy chủ kiểm lại lúc ghi; bị từ chối thì không tạo lệnh nào:
    ô vừa bị lệnh khác giữ: 409 SLOT_TAKEN; vi phạm HC khác: 409 HC_VIOLATION kèm
    `hc_violations`; ô phụ thuộc lệnh đang tạm dừng: 409 ORDER_BLOCKED nêu mã lệnh đó;
    container đã có lệnh đang hoạt động: 409 CONTAINER_HAS_ORDER nêu mã lệnh; không
    nằm trong bãi: 409 INVALID_TRANSITION; không có lượt: 404; mã ô sai: 422 ở
    `target`. Hai yêu cầu cùng ô đích: đúng một 201. Lệnh của container bị đè chưa giữ
    ô đích cho tới khi chuỗi đảo chuyển được áp dụng (lần phát hành đó có thể bị chặn
    vì HC/SLOT_TAKEN).
    """
    reply = services.create_transfer.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=payload.container_id,
            body=_work_order_body,
            status=HTTPStatus.CREATED,
        ),
        user_actor(request.user),
        payload.container_id,
        payload.target,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Cabin RTG (FR-13, FR-14, AD-9, AD-26; story 4.5 phần A): danh sách lệnh của RTG mình,
# Bắt đầu, Hoàn thành. Chỉ Lái RTG (ma trận quyền).
# ---------------------------------------------------------------------------


def _cabin_action_body(result: CabinActionResult) -> dict[str, Any]:
    """Body JSON của `CabinActionOut` (lưu được vào CSDL cho lần gửi lại)."""
    return CabinActionOut.model_validate(result).model_dump(mode="json", by_alias=True)


@router.get(
    "/cabin/orders",
    response=CabinOrdersOut,
    operation_id="list_cabin_orders",
    by_alias=True,
    tags=["cabin"],
)
def list_cabin_orders(request):
    """Màn cabin của Lái RTG: lệnh (Đã phát hành, Đang làm, Tạm dừng) của RTG trong
    phân công ca hiện tại, theo thứ tự hàng đợi. `current` là lệnh Đang làm nếu có,
    không thì lệnh tạm dừng khi đang làm, không nữa thì lệnh đầu tiên không tạm dừng
    (mọi lệnh đều tạm dừng: lệnh đầu); `next` là tối đa 3 lệnh kế tiếp (gồm lệnh tạm
    dừng); `count` là số lệnh của RTG. Chưa được gán RTG: `rtg_code` null, danh sách
    rỗng. Chỉ đọc."""
    return services.list_cabin_orders(user_actor(request.user))


@router.post(
    "/work-orders/{order_id}/start",
    response=CabinActionOut,
    operation_id="start_work_order",
    by_alias=True,
    tags=["cabin"],
)
def start_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: CabinActionIn,
):
    """Lái RTG bấm "Bắt đầu", kèm giá trị bảo vệ (`target_version`, `rtg_id`) của lệnh
    đang hiện. Máy chủ kiểm lại như lúc phát hành (lệnh phục vụ nó còn tạm dừng, ô
    đích theo HC, điều kiện, container bị đè): đạt thì 200 `outcome` STARTED (lệnh
    Đang làm); không đạt thì lệnh Tạm dừng và 200 `outcome` SUSPENDED kèm `reason`
    (không phải lỗi).

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu
    (kể cả SUSPENDED). Không có lệnh: 404. Không có phân công ca hiện tại trên RTG của
    lệnh: 403. Lệnh không ở Đã phát hành, hoặc RTG đang làm lệnh khác (câu nêu mã lệnh
    đó): 409 INVALID_TRANSITION. Ô đích hoặc RTG đã đổi: 409 TARGET_CHANGED. Còn chờ
    lệnh khác (chưa hoàn thành hay hủy): 409 ORDER_WAITING nêu mã lệnh đó.
    """
    reply = services.start_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_cabin_action_body,
        ),
        user_actor(request.user),
        order_id,
        CabinGuard(target_version=payload.target_version, rtg_id=payload.rtg_id),
    )
    return Status(reply.status, reply.body)


@router.post(
    "/work-orders/{order_id}/complete",
    response=CabinActionOut,
    operation_id="complete_work_order",
    by_alias=True,
    tags=["cabin"],
)
def complete_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: CabinActionIn,
):
    """Lái RTG bấm "Hoàn thành", kèm giá trị bảo vệ. Trong một transaction: container
    vào ô đích (giữ chỗ thành chiếm ô), một OperationEvent MOVE, lệnh Hoàn thành; trả
    200 `outcome` DONE. Lỗi giữa chừng thì không ghi gì.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận đúng phản hồi lần đầu
    (không 409). Không có lệnh: 404. Lệnh không ở Đang làm, hoặc không phải lệnh dời
    container (Epic 4): 409 INVALID_TRANSITION. Không có phân công ca hiện tại trên RTG
    của lệnh và không phải người đã bấm Bắt đầu: 403. Ô đích hoặc RTG đã đổi: 409
    TARGET_CHANGED. Vi phạm ràng buộc cứng lúc này: 409 HC_VIOLATION.
    """
    reply = services.complete_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_cabin_action_body,
        ),
        user_actor(request.user),
        order_id,
        CabinGuard(target_version=payload.target_version, rtg_id=payload.rtg_id),
    )
    return Status(reply.status, reply.body)


def _cabin_undo_body(result: CabinUndoResult) -> dict[str, Any]:
    """Body JSON của `CabinUndoOut` (lưu được vào CSDL cho lần gửi lại)."""
    return CabinUndoOut.model_validate(result).model_dump(mode="json", by_alias=True)


@router.post(
    "/work-orders/{order_id}/undo",
    response=CabinUndoOut,
    operation_id="undo_work_order",
    by_alias=True,
    tags=["cabin"],
)
def undo_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """Lái RTG bấm "Hoàn tác" ngay sau "Hoàn thành" (story 4.11). Không cần body.
    Trong một transaction: container về ô nguồn bằng một OperationEvent MOVE bù
    (`cause` UNDO, trỏ sự kiện gốc; lịch sử không bị xóa), lệnh quay lại Đang làm, giữ
    lại ô đích như trước khi hoàn thành. Trả 200 kèm lệnh.

    Chỉ lệnh Dời container và Đảo chuyển, chỉ người đã bấm Hoàn thành, trong cửa sổ
    hoàn tác của máy chủ (`MIS_UNDO_WINDOW_SECONDS`), khi chưa lệnh nào chờ lệnh này
    bắt đầu và chưa có thao tác hay giữ chỗ nào khác chạm container hoặc chồng nguồn,
    chồng đích sau đó; sai điều nào cũng 409 UNDO_NOT_ALLOWED kèm câu nêu lý do, lệnh
    giữ Hoàn thành, không ghi gì. Không có lệnh: 404.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận đúng phản hồi lần đầu.
    """
    reply = services.undo_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=order_id,
            body=_cabin_undo_body,
        ),
        user_actor(request.user),
        order_id,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Báo sự cố, chọn ô mới (FR-15, AD-9, UX-DR52; story 4.7 phần A). Báo sự cố: chỉ Lái
# RTG; bộ chọn ô và chọn ô mới: chỉ Điều độ/Quản trị (ma trận quyền).
# ---------------------------------------------------------------------------


def _incident_body(result: IncidentResult) -> dict[str, Any]:
    """Body JSON của `IncidentOut` (lưu được vào CSDL cho lần gửi lại)."""
    return IncidentOut.model_validate(result).model_dump(mode="json", by_alias=True)


@router.post(
    "/work-orders/{order_id}/incident",
    response=IncidentOut,
    operation_id="report_incident",
    by_alias=True,
    tags=["cabin"],
)
def report_incident(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: IncidentIn,
):
    """Lái RTG báo sự cố (ô đích đã có container, container không đúng vị trí, khác
    kèm ghi chú), kèm giá trị bảo vệ. Lệnh Tạm dừng, lệnh phụ thuộc nó cũng tạm dừng;
    lệnh hiện ở "Cần xử lý". Trả 200 kèm lệnh.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận đúng phản hồi lần đầu.
    Sự cố Khác thiếu ghi chú, hay ghi chú quá 500 ký tự: 422 ở `note`. Không có lệnh:
    404. Lệnh không ở Đã phát hành/Đang làm: 409 INVALID_TRANSITION. Không có phân
    công ca hiện tại trên RTG của lệnh và không phải người đã bấm Bắt đầu: 403. Ô đích
    hoặc RTG đã đổi: 409 TARGET_CHANGED.
    """
    reply = services.report_incident.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_incident_body,
        ),
        user_actor(request.user),
        order_id,
        payload.kind,
        payload.note,
        CabinGuard(target_version=payload.target_version, rtg_id=payload.rtg_id),
    )
    return Status(reply.status, reply.body)


@router.get(
    "/work-orders/{order_id}/target-slots",
    response=TargetSlotsOut,
    operation_id="list_target_slots",
    tags=["work-orders"],
)
def list_target_slots(
    request,
    order_id: WorkOrderIdPath,
    query: Query[TargetSlotsQuery],
):
    """Bộ chọn ô của "Sửa ô đích": đánh giá mọi ô của một bay làm ô đích mới cho một
    lệnh chưa xong (cùng dạng với bộ chọn ô dời container). Ô giữ chỗ của chính lệnh
    coi như trống. Lệnh dỡ tàu, hạ bãi có container chưa vào bãi: `container.slot` là
    null. Chỉ đọc, không khóa: máy chủ kiểm lại lúc ghi.

    Không có lệnh: 404. Lệnh đã Hoàn thành/Đã hủy, loại lệnh không có ô đích trong bãi,
    dòng chưa phát hành của kế hoạch tàu (sửa ở kế hoạch), hoặc lệnh dời hay đảo mà
    container không nằm trong bãi: 409 INVALID_TRANSITION. Block không có: 422 ở `block`. Bay ngoài block:
    422 ở `bay`.
    """
    return services.list_target_slots(order_id, query.block, query.bay)


@router.get(
    "/work-orders/{order_id}/target-slots/check",
    response=TransferSlotOut,
    operation_id="check_target_slot",
    tags=["work-orders"],
)
def check_target_slot(
    request,
    order_id: WorkOrderIdPath,
    query: Query[TargetSlotCheckQuery],
):
    """Đánh giá một mã ô gõ tay như một ô của bộ chọn ô "Sửa ô đích". Chỉ đọc.

    Mã ô sai dạng, block không có, hoặc bay, row, tier ngoài block: 422 ở `slot`. Không
    có lệnh: 404. Lệnh đã Hoàn thành/Đã hủy, loại lệnh không có ô đích trong bãi, dòng
    chưa phát hành của kế hoạch tàu (sửa ở kế hoạch), hoặc lệnh dời hay đảo mà container
    không nằm trong bãi: 409 INVALID_TRANSITION.
    """
    return services.check_target_slot(order_id, query.slot)


@router.post(
    "/work-orders/{order_id}/retarget",
    response=WorkOrderOut,
    operation_id="retarget_work_order",
    by_alias=True,
    tags=["work-orders"],
)
def retarget_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: RetargetIn,
):
    """Sửa ô đích của một lệnh chưa xong (cả lệnh Đang làm), kèm `version` và lý do
    ("Chọn ô mới" cho lệnh Tạm dừng vì ô đích cũng dùng endpoint này). Ô giữ chỗ chuyển
    sang ô mới. Lệnh Tạm dừng: lý do thuộc ô đích (sự cố ô đích đã có container, sự cố
    khác, vi phạm HC) được gỡ, lệnh chạy tiếp (về trạng thái trước khi dừng) và lệnh
    phụ thuộc cũng chạy tiếp, trừ khi còn lý do khác (vd. container bị giữ: lệnh vẫn
    Tạm dừng, ô vẫn đổi). Lệnh đang ở cabin (Đã phát hành, Đang làm, Tạm dừng) thì ghi
    `target_change` cho Lái RTG bấm Đã xem. Lệnh dỡ tàu, hạ bãi chưa bắt đầu mà ô sang
    block khác thì chọn lại RTG theo block mới, trừ lệnh đã gán RTG bằng tay; block đó
    không có RTG hoạt động thì lệnh chưa có RTG và hiện ở Cần xử lý. Đổi RTG thì không
    còn `target_change`. Trả 200 kèm lệnh; ghi nhật ký kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Mã ô sai: 422
    ở `target`. Không có lệnh: 404. `version` cũ: 409 STALE_VERSION. Lệnh đã Hoàn
    thành/Đã hủy, loại lệnh không có ô đích trong bãi, hoặc dòng chưa phát hành
    của kế hoạch tàu (sửa ở kế hoạch): 409 INVALID_TRANSITION. Ô vừa bị giữ: 409
    SLOT_TAKEN. Vi phạm HC: 409 HC_VIOLATION kèm `hc_violations`. Ô phụ thuộc lệnh đang
    tạm dừng: 409 ORDER_BLOCKED.
    """
    reply = services.retarget_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_work_order_body,
        ),
        user_actor(request.user),
        order_id,
        payload.target,
        payload.version,
        payload.reason,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Chuyển RTG, hủy lệnh (chỉ Điều độ/Quản trị), "Đã xem" ô đích đổi (chỉ Lái RTG)
# (FR-12c, AD-9, UX-DR19; story 4.8 phần A).
# ---------------------------------------------------------------------------


@router.post(
    "/work-orders/{order_id}/reassign",
    response=WorkOrderOut,
    operation_id="reassign_work_order",
    by_alias=True,
    tags=["work-orders"],
)
def reassign_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: ReassignIn,
):
    """Chuyển lệnh sang RTG khác (gán tay, kể cả RTG không phụ trách block), kèm
    `version` và lý do. Được cho lệnh chưa bắt đầu, và lệnh dỡ tàu, hạ bãi đã bắt đầu
    mà RTG hiện tại không phụ trách block của ô đích: lệnh đó về lại Đã phát hành để lái
    RTG mới bấm Bắt đầu (đang Tạm dừng thì vẫn Tạm dừng, hết lý do thì về Đã phát hành),
    ô đích và ô giữ chỗ giữ nguyên. Lệnh giữ RTG này (tính lại RTG tự động bỏ qua);
    cabin RTG mới thấy lệnh, cabin RTG cũ thì không; lần đổi ô đích chưa xem
    (`target_change`) bị xóa. Trả 200 kèm lệnh; ghi nhật ký kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Không có lệnh:
    404. `version` cũ: 409 STALE_VERSION. Lệnh Đang làm hay tạm dừng khi đang làm
    ngoài trường hợp trên, lệnh Hoàn thành hay Đã hủy: 409 INVALID_TRANSITION. RTG
    không có hoặc không phải RTG: 422 ở `rtg_id`. RTG không hoạt động, hoặc lệnh đã ở
    RTG đó: 409 INVALID_TRANSITION.
    """
    reply = services.reassign_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_work_order_body,
        ),
        user_actor(request.user),
        order_id,
        payload.rtg_id,
        payload.version,
        payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/work-orders/{order_id}/cancel",
    response=WorkOrderOut,
    operation_id="cancel_work_order",
    by_alias=True,
    tags=["work-orders"],
)
def cancel_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: CancelIn,
):
    """Hủy một lệnh chưa xong, kèm `version` và lý do. Ô giữ chỗ được nhả, container
    giữ nguyên chỗ cũ; lệnh tựa lên ô giữ chỗ đó bị Tạm dừng (mất chỗ tựa, HC-2); lệnh
    đang dừng theo lệnh này được gỡ lý do đó. Trả 200 kèm lệnh (Đã hủy); ghi nhật ký
    kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Không có lệnh:
    404. `version` cũ: 409 STALE_VERSION. Lệnh đã Hoàn thành hay Đã hủy: 409
    INVALID_TRANSITION.
    """
    reply = services.cancel_work_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_work_order_body,
        ),
        user_actor(request.user),
        order_id,
        payload.version,
        payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/work-orders/{order_id}/resume",
    response=WorkOrderOut,
    operation_id="resume_work_order",
    by_alias=True,
    tags=["work-orders"],
)
def resume_work_order(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: ResumeIn,
):
    """Cho lệnh tạm dừng vì sự cố "Khác" chạy tiếp khi sự cố đã xử lý xong, kèm
    `version` và lý do. Lệnh về trạng thái trước khi tạm dừng, lệnh đang dừng theo nó cũng được
    gỡ; lệnh còn lý do tạm dừng khác thì vẫn Tạm dừng. Trả 200 kèm lệnh; ghi nhật ký
    kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Không có lệnh:
    404. `version` cũ: 409 STALE_VERSION. Lệnh không tạm dừng vì sự cố "Khác": 409
    INVALID_TRANSITION.
    """
    reply = services.resume_work_order.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_work_order_body,
        ),
        user_actor(request.user),
        order_id,
        payload.version,
        payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/work-orders/{order_id}/ack-target",
    response=WorkOrderOut,
    operation_id="ack_target_change",
    by_alias=True,
    tags=["cabin"],
)
def ack_target_change(
    request,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: TargetAckIn,
):
    """Lái RTG bấm "Đã xem" lần đổi ô đích của lệnh, kèm `target_version` đang hiện.
    `target_change` của lệnh thành null; sau đó Hoàn thành được. Trả 200 kèm lệnh.

    Bắt buộc header `Idempotency-Key`. Không có lệnh: 404. Không có phân công ca hiện
    tại trên RTG của lệnh và không phải người đã bấm Bắt đầu: 403. `target_version`
    lệch (ô đích lại vừa đổi): 409 TARGET_CHANGED, kiểm trước cả khi lệnh không có lần
    đổi chưa xem. `target_version` đúng mà không có lần đổi chưa xem: 200, không ghi
    gì.
    """
    reply = services.ack_target.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_work_order_body,
        ),
        user_actor(request.user),
        order_id,
        payload.target_version,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Sửa tồn bãi (chỉ Điều độ/Quản trị; FR-15, AD-4, NFR-06; story 4.9 phần A).
# ---------------------------------------------------------------------------

# Đối tượng của khóa Idempotency: lượt sửa chưa có id (khóa theo người gửi + key).
NEW_CORRECTION_TARGET = 0


def _correction_body(result: InventoryCorrection) -> dict[str, Any]:
    """Body JSON của `InventoryCorrectionOut` (lưu được vào CSDL cho lần gửi lại).
    `by_alias`: khóa `from`."""
    return InventoryCorrectionOut.model_validate(result).model_dump(
        mode="json",
        by_alias=True,
    )


@router.post(
    "/inventory-corrections",
    response=InventoryCorrectionOut,
    operation_id="correct_inventory",
    by_alias=True,
    tags=["inventory-corrections"],
)
def correct_inventory(
    request,
    idempotency_key: IdempotencyKeyHeader,
    payload: InventoryCorrectionIn,
):
    """Sửa tồn bãi khi container thực tế nằm khác hệ thống, kèm lý do: dời container
    sang ô khác (MOVE), ghi nhận container đang nằm ở một ô (PLACE), gỡ container khỏi
    bãi (REMOVE). Lệnh đang giữ chỗ ở ô mới bị Tạm dừng (hiện ở Cần xử lý để chọn ô
    khác); lệnh có ô giữ chỗ mất chỗ tựa bị Tạm dừng; lệnh của container dừng vì
    "Container không đúng vị trí" được gỡ lý do đó. Trả 200 kèm ô trước/sau và mã các
    lệnh bị tạm dừng, được gỡ lý do; ghi một sự kiện vị trí (nguồn CORRECTION) và nhật
    ký kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Trường thừa,
    thiếu hay sai theo kiểu sửa: 422 ở trường đó. Container chưa có lượt mở: 422 ở
    `container_number`. Container không còn ở `expected_slot`: 409 STALE_VERSION. Vi
    phạm HC: 409 HC_VIOLATION kèm `hc_violations`. Container đang được một lệnh làm,
    hoặc gỡ khỏi bãi khi container còn lệnh chưa xong: 409 INVALID_TRANSITION nêu mã
    lệnh. Bị từ chối thì không ghi gì.
    """
    reply = services.correct_inventory.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=NEW_CORRECTION_TARGET,
            body=_correction_body,
        ),
        user_actor(request.user),
        kind=payload.kind,
        container_number=payload.container_number,
        slot=payload.slot,
        expected_slot=payload.expected_slot,
        reason=payload.reason,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Kế hoạch tàu D3 (FR-14, AD-13; story 6.2 phần A): danh sách và chi tiết, chỉ Điều
# độ/Quản trị (ma trận quyền). Sửa dòng, tính lại, hủy: story 6.3 (dưới); duyệt: story
# 6.4 (cuối).
# ---------------------------------------------------------------------------


@router.get(
    "/vessel-plans",
    response=VesselPlanPageOut,
    operation_id="list_vessel_plans",
    tags=["vessel-plans"],
)
def list_vessel_plans(request, query: Query[VesselPlanListQuery]):
    """Kế hoạch tàu, mới nhất trước; lọc tùy chọn theo `status`; phân trang
    `limit`/`offset`. Mỗi dòng có mã, chuyến, trạng thái và số lệnh chưa hủy (tổng, dỡ,
    xếp). Chỉ đọc; poll (`X-MIS-Poll: 1`) không gia hạn phiên."""
    return services.list_vessel_plans(
        status=query.status,
        limit=query.limit,
        offset=query.offset,
    )


@router.get(
    "/vessel-plans/{code}",
    response=VesselPlanDetailOut,
    operation_id="get_vessel_plan",
    tags=["vessel-plans"],
)
def get_vessel_plan(request, code: str):
    """Chi tiết một kế hoạch tàu theo mã `KH-` (nhận chữ thường): phần đầu như dòng danh
    sách, hạn của job gợi ý vị trí khi đang COMPUTING, đã dùng luật dự phòng chưa, thanh
    tóm tắt (số lệnh, số dòng sửa tay, số dòng dự phòng, số cảnh báo) và mọi lệnh chưa
    hủy theo thứ tự kế hoạch (ô đích, nguồn ô, vấn đề). Không có kế hoạch: 404
    NOT_FOUND. Chỉ đọc; poll (`X-MIS-Poll: 1`) không gia hạn phiên."""
    return services.get_vessel_plan(code)


# ---------------------------------------------------------------------------
# Sửa dòng, tính lại, hủy kế hoạch tàu (FR-14, AD-6, AD-13; story 6.3 phần A): chỉ Điều
# độ/Quản trị (ma trận quyền). Mọi POST bắt buộc `Idempotency-Key`.
# ---------------------------------------------------------------------------


def _plan_item_body(item: VesselPlanItem) -> dict[str, Any]:
    """Body JSON của `VesselPlanItemOut` (lưu được vào CSDL cho lần gửi lại)."""
    return VesselPlanItemOut.model_validate(item).model_dump(mode="json")


def _plan_detail_body(detail: VesselPlanDetail) -> dict[str, Any]:
    """Body JSON của `VesselPlanDetailOut` (lưu được vào CSDL cho lần gửi lại)."""
    return VesselPlanDetailOut.model_validate(detail).model_dump(mode="json")


@router.get(
    "/vessel-plans/{code}/items/{order_id}/target-slots",
    response=PlanItemSlotsOut,
    operation_id="list_plan_item_slots",
    tags=["vessel-plans"],
)
def list_plan_item_slots(
    request,
    code: str,
    order_id: WorkOrderIdPath,
    query: Query[TargetSlotsQuery],
):
    """Bộ chọn ô của dòng dỡ trong kế hoạch tàu: đánh giá mọi ô của một bay làm ô đích
    mới cho dòng (container còn trên tàu, không có ô nguồn). Ô giữ chỗ của chính lệnh
    coi như trống. Chỉ đọc, không khóa: máy chủ kiểm lại lúc ghi.

    Không có kế hoạch, không có lệnh, hoặc lệnh không thuộc kế hoạch: 404. Kế hoạch
    không Chờ duyệt hay Đã duyệt, hoặc dòng không phải lệnh dỡ Chờ duyệt: 409
    INVALID_TRANSITION.
    Block không có: 422 ở `block`. Bay ngoài block: 422 ở `bay`.
    """
    return services.list_plan_item_slots(code, order_id, query.block, query.bay)


@router.get(
    "/vessel-plans/{code}/items/{order_id}/target-slots/check",
    response=TransferSlotOut,
    operation_id="check_plan_item_slot",
    tags=["vessel-plans"],
)
def check_plan_item_slot(
    request,
    code: str,
    order_id: WorkOrderIdPath,
    query: Query[TargetSlotCheckQuery],
):
    """Đánh giá một mã ô gõ tay như một ô của bộ chọn ô dòng kế hoạch. Chỉ đọc.

    Mã ô sai dạng, block không có, hoặc bay, row, tier ngoài block: 422 ở `slot`. Không
    có kế hoạch hay lệnh của kế hoạch: 404. Kế hoạch không Chờ duyệt hay Đã duyệt, hoặc
    dòng không phải lệnh dỡ Chờ duyệt: 409 INVALID_TRANSITION.
    """
    return services.check_plan_item_slot(code, order_id, query.slot)


@router.post(
    "/vessel-plans/{code}/items/{order_id}/retarget",
    response=VesselPlanItemOut,
    operation_id="retarget_vessel_plan_item",
    tags=["vessel-plans"],
)
def retarget_vessel_plan_item(
    request,
    code: str,
    order_id: WorkOrderIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: RetargetIn,
):
    """Sửa ô đích của một dòng dỡ chưa phát hành trong kế hoạch Chờ duyệt hoặc Đã duyệt,
    kèm `version` và lý do. Sửa dòng không phát hành lệnh: dòng của kế hoạch Đã duyệt
    được phát hành ở lần duyệt lại. Ô giữ chỗ chuyển sang ô mới; nguồn ô thành MANUAL
    (lần tính lại sau không đổi ô của dòng này); cảnh báo "không còn ô hợp lệ" của dòng
    được gỡ. Trả 200 kèm dòng; ghi nhật ký kèm lý do và mã kế hoạch.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Mã ô sai: 422
    ở `target`. Không có kế hoạch, không có lệnh, hoặc lệnh không thuộc kế hoạch: 404.
    Kế hoạch không Chờ duyệt hay Đã duyệt, hoặc dòng không phải lệnh dỡ Chờ duyệt: 409
    INVALID_TRANSITION. `version` cũ: 409 STALE_VERSION. Ô vừa bị giữ: 409 SLOT_TAKEN.
    Vi phạm HC: 409 HC_VIOLATION kèm `hc_violations`. Ô phụ thuộc lệnh đang tạm dừng:
    409 ORDER_BLOCKED.
    """
    reply = services.retarget_vessel_plan_item.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=order_id,
            body=_plan_item_body,
        ),
        user_actor(request.user),
        code,
        order_id,
        target=payload.target,
        version=payload.version,
        reason=payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/vessel-plans/{code}/recompute",
    response=VesselPlanDetailOut,
    operation_id="recompute_vessel_plan",
    tags=["vessel-plans"],
)
def recompute_vessel_plan(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
    payload: PlanRecomputeIn,
):
    """Yêu cầu tính lại kế hoạch Chờ duyệt: các dòng dỡ không sửa tay nhả ô giữ chỗ và
    được gợi ý lại bằng một job mới; dòng sửa tay giữ nguyên. Kế hoạch sang Đang tạo
    gợi ý (COMPUTING) tới khi job áp dụng xong. Lý do không bắt buộc. Trả 200 kèm chi
    tiết kế hoạch; ghi nhật ký.

    Bắt buộc header `Idempotency-Key`. Lý do quá 500 ký tự: 422 ở `reason`. Không có kế
    hoạch: 404. Kế hoạch không Chờ duyệt, hoặc không có dòng nào để tính lại (mọi dòng
    dỡ đã sửa tay, hay kế hoạch chỉ có lệnh xếp): 409 INVALID_TRANSITION.
    """
    reply = services.recompute_vessel_plan.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=services.vessel_plan_id(code),
            body=_plan_detail_body,
        ),
        user_actor(request.user),
        code,
        payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/vessel-plans/{code}/cancel",
    response=VesselPlanDetailOut,
    operation_id="cancel_vessel_plan",
    tags=["vessel-plans"],
)
def cancel_vessel_plan(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
    payload: PlanCancelIn,
):
    """Hủy kế hoạch Đang tạo gợi ý hoặc Chờ duyệt, kèm lý do. Các lệnh chưa bắt đầu
    (Đang lập, Chờ duyệt, Đã phát hành, Tạm dừng khi chưa làm) bị hủy và nhả ô giữ chỗ;
    lệnh Đang làm giữ nguyên. Trả 200 kèm chi tiết kế hoạch (Đã hủy); ghi nhật ký cho
    kế hoạch và từng lệnh kèm lý do.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Không có kế
    hoạch: 404. Kế hoạch đã duyệt, đã hủy hoặc đã thay thế: 409 INVALID_TRANSITION.
    """
    reply = services.cancel_vessel_plan.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=services.vessel_plan_id(code),
            body=_plan_detail_body,
        ),
        user_actor(request.user),
        code,
        payload.reason,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Duyệt kế hoạch tàu (FR-14, AD-13, NFR-08; story 6.4 phần A): chỉ Điều độ/Quản trị
# (ma trận quyền), bắt buộc `Idempotency-Key`.
# ---------------------------------------------------------------------------


def _plan_approve_body(approval: PlanApproval) -> dict[str, Any]:
    """Body JSON của `VesselPlanApproveOut` (lưu được vào CSDL cho lần gửi lại)."""
    return VesselPlanApproveOut(
        plan=VesselPlanDetailOut.model_validate(approval.detail),
        released_count=approval.released_count,
        kept_count=approval.kept_count,
    ).model_dump(mode="json")


@router.post(
    "/vessel-plans/{code}/approve",
    response=VesselPlanApproveOut,
    operation_id="approve_vessel_plan",
    tags=["vessel-plans"],
)
def approve_vessel_plan(request, code: str, idempotency_key: IdempotencyKeyHeader):
    """Duyệt kế hoạch Chờ duyệt: phát hành từng lệnh chưa phát hành, mỗi lệnh kiểm lại
    HC của ô đích, điều kiện xếp và bị đè; lệnh đạt tới cabin của RTG phụ trách block.
    Dòng không đạt (hay chưa có ô đích, hay lệnh xếp có container chưa vào bãi hoặc bị
    giữ, hay tựa lên một dòng ở lại) ở lại Chờ duyệt kèm lý do; các dòng khác vẫn phát
    hành. Kế hoạch sang Đã duyệt khi có lệnh phát hành; không lệnh nào phát hành thì vẫn
    Chờ duyệt. Gọi lại trên kế hoạch Đã duyệt thì phát hành tiếp các dòng còn lại (sau
    khi sửa dòng). Không cần lý do. Trả 200 kèm chi tiết kế hoạch, số lệnh vừa phát hành
    và số dòng ở lại; ghi nhật ký.

    Kế hoạch thay thế (tàu đổi lịch, `supersedes_code`): trong cùng lần ghi, MIS hủy các
    lệnh chưa bắt đầu của kế hoạch cũ, trừ lệnh đang có sự cố, có RTG gán tay hay ô đích
    sửa tay (và lệnh mà ô của chúng tựa lên): các lệnh đó giữ nguyên, chuyển sang kế
    hoạch này. Rồi MIS giữ ô đề xuất của từng dòng (dòng vi phạm HC ở lại kèm lý do;
    dòng có lệnh cũ đã bắt đầu hay được giữ thì bị hủy), kế hoạch cũ sang Đã thay thế,
    và phát hành như trên.

    Bắt buộc header `Idempotency-Key`. Không có kế hoạch: 404. Kế hoạch đang tạo gợi ý,
    đã hủy hoặc đã thay thế, đang có kế hoạch thay thế chờ duyệt, kế hoạch cũ của kế
    hoạch thay thế không còn mở, hoặc không còn lệnh nào chờ phát hành: 409
    INVALID_TRANSITION.
    """
    reply = services.approve_vessel_plan.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=services.vessel_plan_id(code),
            body=_plan_approve_body,
        ),
        user_actor(request.user),
        code,
    )
    return Status(reply.status, reply.body)
