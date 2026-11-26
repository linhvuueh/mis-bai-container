"""Lớp api của `operations`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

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
from mis.catalog.schemas import VesselVisitPageOut
from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.operations import services

# Ninja đọc annotation của endpoint lúc chạy: schema body phải import thật.
from mis.operations.schemas import EquipmentCreateIn  # noqa: TC001
from mis.operations.schemas import EquipmentStatusIn  # noqa: TC001
from mis.operations.schemas import EquipmentUpdateIn  # noqa: TC001
from mis.operations.schemas import RtgBlocksIn  # noqa: TC001
from mis.operations.schemas import VesselVisitCreateIn  # noqa: TC001
from mis.operations.schemas import VesselVisitIdPath  # noqa: TC001
from mis.operations.schemas import VesselVisitListQuery  # noqa: TC001
from mis.operations.schemas import VesselVisitUpdateIn  # noqa: TC001

if TYPE_CHECKING:
    from mis.catalog.services import EquipmentView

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
    thiết bị thì danh sách rỗng."""
    return services.list_equipment()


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
# GATE); thêm, sửa (chỉ Điều độ/Quản trị, ma trận quyền). Không có chuyến: 404. Không
# xóa, không hủy chuyến (Epic 6).
#
# Danh sách mount ở router này (cùng đường dẫn với lệnh thêm), như danh sách thiết bị.
# ---------------------------------------------------------------------------


@router.get(
    "/vessel-visits",
    response=VesselVisitPageOut,
    operation_id="list_vessel_visits",
    tags=["vessel-visits"],
)
def list_vessel_visits(request, query: Query[VesselVisitListQuery]):
    """Mọi chuyến, theo ETA tăng, rồi tên tàu, số chuyến; phân trang `limit`/`offset`.
    Chưa có chuyến thì danh sách rỗng.

    `open=true`: chỉ chuyến còn trước cut-off (cut-off sau giờ máy chủ), sắp theo
    cut-off tăng, cho ô chọn chuyến khi đăng ký hạ hàng xuất."""
    return services.list_vessel_visits(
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
