"""Lớp api của `gate`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM. Phạm vi "(r)" của
Khách hàng (chỉ giao dịch của doanh nghiệp mình) lọc ở services, không ở đây.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

from django.http import HttpResponse
from ninja import File
from ninja import Form
from ninja import Query
from ninja import Router
from ninja import Status
from ninja import UploadedFile

from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.common.middleware import is_poll_request
from mis.gate import services
from mis.gate.rules.facts import ResolveAlert
from mis.gate.rules.facts import SetCustoms
from mis.gate.rules.photos import PhotoSource  # noqa: TC001 (Ninja đọc annotation lúc chạy)
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import normalize_truck_visit_code

# Ninja đọc annotation của endpoint lúc chạy: schema phải import thật.
from mis.gate.schemas import AlertIdPath
from mis.gate.schemas import AlertResolveIn
from mis.gate.schemas import ContainerFactsOut
from mis.gate.schemas import ContainerIdPath
from mis.gate.schemas import CustomsStatusIn
from mis.gate.schemas import GateInConfirmIn
from mis.gate.schemas import GateInFingerprint
from mis.gate.schemas import GateInStatusOut
from mis.gate.schemas import GateOutConfirmIn
from mis.gate.schemas import GateOutFingerprint
from mis.gate.schemas import GateOutHoldFingerprint
from mis.gate.schemas import GateOutHoldOut
from mis.gate.schemas import GateOutResultOut
from mis.gate.schemas import GateOutStatusOut
from mis.gate.schemas import GatePhotoListOut
from mis.gate.schemas import GatePhotoOut
from mis.gate.schemas import GatePlateCheckIn
from mis.gate.schemas import GatePlateCheckOut
from mis.gate.schemas import LaneAttemptIdPath
from mis.gate.schemas import LaneAttemptListOut
from mis.gate.schemas import LaneAttemptOut
from mis.gate.schemas import LaneHoldFingerprint
from mis.gate.schemas import LaneHoldIn
from mis.gate.schemas import LaneHoldOut
from mis.gate.schemas import LaneListOut
from mis.gate.schemas import LaneOut
from mis.gate.schemas import LaneSelectIn
from mis.gate.schemas import PhotoIdPath
from mis.gate.schemas import PhotoUploadFingerprint
from mis.gate.schemas import TransactionCreateIn
from mis.gate.schemas import TransactionIdPath
from mis.gate.schemas import TransactionListQuery
from mis.gate.schemas import TransactionOut
from mis.gate.schemas import TransactionPageOut
from mis.gate.schemas import TransactionRejectIn
from mis.gate.schemas import TruckVisitCloseFingerprint
from mis.gate.schemas import TruckVisitCloseIn
from mis.gate.schemas import TruckVisitMonitorOut
from mis.gate.schemas import TruckVisitMonitorPageOut
from mis.gate.schemas import TruckVisitMonitorQuery
from mis.gate.schemas import TruckVisitOut
from mis.gate.schemas import TruckVisitUndoFingerprint

if TYPE_CHECKING:
    from mis.gate.services import ContainerFactsView
    from mis.gate.services import GateInStatusView
    from mis.gate.services import GateOutHoldView
    from mis.gate.services import GateOutResultView
    from mis.gate.services import GatePhotoView
    from mis.gate.services import LaneAttemptView
    from mis.gate.services import LaneHoldView
    from mis.gate.services import TransactionView
    from mis.gate.services import TruckVisitMonitorView
    from mis.gate.services import TruckVisitView

router = Router(tags=["gate-transactions"])

# Đăng ký không có đối tượng cụ thể trên đường dẫn: `route` của Idempotency-Key là
# `create_gate_transaction/0`.
NEW_TRANSACTION_TARGET = 0


def _transaction_body(view: TransactionView) -> dict[str, Any]:
    """Body JSON của `TransactionOut` (lưu được vào CSDL cho lần gửi lại)."""
    return TransactionOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/gate-transactions",
    response=TransactionOut,
    operation_id="create_gate_transaction",
)
def create_gate_transaction(
    request,
    idempotency_key: IdempotencyKeyHeader,
    payload: TransactionCreateIn,
):
    """Khách hàng đăng ký một giao dịch cổng cho doanh nghiệp của mình; trạng thái
    PENDING (chờ GATE duyệt). Hạ hàng tạo hoặc dùng lại lượt container EXPECTED.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không tạo giao dịch thứ hai. Sai hình thức: 422 VALIDATION_ERROR kèm `fields`. Kiểm
    tự động không đạt (chuyến không có hoặc quá cut-off, container không trong bãi hay
    sai hướng): 422 chỉ `message`. Lượt container xung đột: 409 VISIT_CONFLICT.
    Container đã có giao dịch cùng loại đang chờ duyệt hoặc đã duyệt: 409
    TRANSACTION_OPEN.
    """
    reply = services.create_transaction.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=NEW_TRANSACTION_TARGET,
            body=_transaction_body,
        ),
        user_actor(request.user),
        NewTransaction(**payload.model_dump()),
    )
    return Status(reply.status, reply.body)


@router.get(
    "/gate-transactions",
    response=TransactionPageOut,
    operation_id="list_gate_transactions",
)
def list_gate_transactions(request, query: Query[TransactionListQuery]):
    """Giao dịch cổng, mới nhất trước (hoặc cũ nhất trước với
    `ordering=created_at`, mới xử lý trước với `ordering=-decided_at`); lọc theo trạng
    thái và "của tôi" (`mine=true`: do chính người gọi duyệt/từ chối); phân trang
    `limit`/`offset`. Mỗi dòng có điều kiện hiện tại của container và người xử lý.
    Khách hàng chỉ thấy giao dịch của doanh nghiệp mình, không thấy người xử lý; GATE,
    Điều độ/Quản trị, Quản lý thấy mọi doanh nghiệp. Chỉ đọc.

    Lọc sai: 422 VALIDATION_ERROR ở chính trường.
    """
    return services.list_transactions(
        user_actor(request.user),
        statuses=query.status,
        ordering=query.ordering,
        mine=query.mine,
        limit=query.limit,
        offset=query.offset,
    )


@router.get(
    "/gate-transactions/{transaction_id}",
    response=TransactionOut,
    operation_id="get_gate_transaction",
)
def get_gate_transaction(request, transaction_id: TransactionIdPath):
    """Một giao dịch cổng. Không có, hoặc là giao dịch của doanh nghiệp khác (với
    Khách hàng): 404 NOT_FOUND như nhau. Chỉ đọc."""
    return services.get_transaction(user_actor(request.user), transaction_id)


@router.post(
    "/gate-transactions/{transaction_id}/approve",
    response=TransactionOut,
    operation_id="approve_gate_transaction",
)
def approve_gate_transaction(
    request,
    transaction_id: TransactionIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE duyệt giao dịch đang chờ: cấp mã giao dịch `GD-` và mã lượt xe `LX-`.
    Container đang "Bị giữ" vẫn duyệt được (GATE tự đánh giá).

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không cấp mã mới. Không có giao dịch: 404. Giao dịch đã duyệt hoặc từ chối (kể cả
    khi GATE khác vừa thao tác): 409 INVALID_TRANSITION.
    """
    reply = services.approve_transaction.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=transaction_id,
            body=_transaction_body,
        ),
        user_actor(request.user),
        transaction_id,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/gate-transactions/{transaction_id}/reject",
    response=TransactionOut,
    operation_id="reject_gate_transaction",
)
def reject_gate_transaction(
    request,
    transaction_id: TransactionIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: TransactionRejectIn | None = None,
):
    """GATE từ chối giao dịch đang chờ, kèm lý do. Lượt container chờ vào bãi do giao
    dịch tạo ra thì bị hủy (VOID).

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Lý do quá dài:
    422 VALIDATION_ERROR ở `reason`. Không có giao dịch: 404. Giao dịch đã duyệt hoặc
    từ chối: 409 INVALID_TRANSITION.
    """
    reply = services.reject_transaction.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=transaction_id,
            body=_transaction_body,
        ),
        user_actor(request.user),
        transaction_id,
        None if payload is None else payload.reason,
    )
    return Status(reply.status, reply.body)


# Đăng ký trước `/truck-visits/{code}` để "monitor" không bị bắt nhầm làm mã lượt.
@router.get(
    "/truck-visits/monitor",
    response=TruckVisitMonitorPageOut,
    operation_id="list_truck_visits_monitor",
    tags=["truck-visits"],
)
def list_truck_visits_monitor(request, query: Query[TruckVisitMonitorQuery]):
    """Danh sách lượt xe (D6) của mọi doanh nghiệp, mới nhất trước; lọc theo một
    trạng thái (`status`). Dòng không có biển số, tên tài xế hay ảnh nên giống nhau ở
    mọi vai trò. Chỉ đọc, không ghi nhật ký."""
    return services.list_truck_visits_monitor(
        status=query.status,
        limit=query.limit,
        offset=query.offset,
    )


@router.get(
    "/truck-visits/{code}/monitor",
    response=TruckVisitMonitorOut,
    operation_id="get_truck_visit_monitor",
    tags=["truck-visits"],
)
def get_truck_visit_monitor(request, code: str):
    """Chi tiết lượt xe (D6): như GET /api/truck-visits/{code}, thêm biển số, tên tài
    xế, ảnh đã xác nhận và các lần thử ở làn. Điều độ/Quản trị nhận đầy đủ và lần mở
    (không mang `X-MIS-Poll: 1`) ghi nhật ký "xem đầy đủ" (TRUCK_VISIT_VIEW_FULL); Quản
    lý nhận biển số đã che, không tên tài xế, không ảnh, không ghi nhật ký. Mã như
    GET /api/truck-visits/{code}; không có: 404 NOT_FOUND."""
    return services.get_truck_visit_monitor(
        user_actor(request.user),
        code,
        role=getattr(request.user, "role", None),
        poll=is_poll_request(request),
    )


# Mã lượt nằm trong `request_hash` (TruckVisitCloseFingerprint), không trong `route`:
# `route` của Idempotency-Key là `close_truck_visit/0`.
CLOSE_TRUCK_VISIT_TARGET = 0


def _monitor_body(view: TruckVisitMonitorView) -> dict[str, Any]:
    """Body JSON của `TruckVisitMonitorOut` (lưu được vào CSDL cho lần gửi lại)."""
    return TruckVisitMonitorOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/truck-visits/{code}/close",
    response=TruckVisitMonitorOut,
    operation_id="close_truck_visit",
    tags=["truck-visits"],
)
def close_truck_visit(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
    payload: TruckVisitCloseIn | None = None,
):
    """Điều độ/Quản trị đóng một lượt xe chưa ra cổng (lượt kẹt), kèm lý do. Lượt và
    giao dịch của lượt sang CLOSED (Khách hàng đăng ký lại cùng container được); lệnh
    cổng chưa bắt đầu bị hủy; container hạ hàng chờ vào bãi do giao dịch tạo thì bị hủy
    (VOID); container lấy hàng đã lên xe thì rời cảng qua cổng; container còn trong
    bãi giữ nguyên; lần thử ở làn còn mở bị bỏ. Ghi nhật ký TRUCK_VISIT_CLOSE kèm lý
    do. Trả chi tiết D6 của lượt, không dữ liệu cá nhân (`personal_data_hidden` true).

    Bắt buộc header `Idempotency-Key` (mã lượt so theo dạng chuẩn). Thiếu lý do: 422
    REASON_REQUIRED. Lý do quá dài: 422 VALIDATION_ERROR ở `reason`. Không có lượt:
    404. Lượt đã ra cổng hoặc đã đóng, hay lệnh cổng đang làm (RTG đang nâng
    container): 409 INVALID_TRANSITION. Bị từ chối thì không ghi gì.
    """
    reply = services.close_truck_visit.idempotent(
        idempotency(
            request,
            idempotency_key,
            TruckVisitCloseFingerprint(
                code=normalize_truck_visit_code(code),
                body=payload,
            ),
            target=CLOSE_TRUCK_VISIT_TARGET,
            body=_monitor_body,
        ),
        user_actor(request.user),
        code,
        None if payload is None else payload.reason,
    )
    return Status(reply.status, reply.body)


# Mã lượt nằm trong `request_hash` (TruckVisitUndoFingerprint), không trong `route`:
# `route` của Idempotency-Key là `undo_gate_in/0`.
UNDO_GATE_IN_TARGET = 0


def _truck_visit_body(view: TruckVisitView) -> dict[str, Any]:
    """Body JSON của `TruckVisitOut` (lưu được vào CSDL cho lần gửi lại)."""
    return TruckVisitOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/truck-visits/{code}/undo",
    response=TruckVisitOut,
    operation_id="undo_gate_in",
    tags=["truck-visits"],
)
def undo_gate_in(request, code: str, idempotency_key: IdempotencyKeyHeader):
    """GATE hoàn tác lần "Xác nhận gate-in" vừa bấm ở G3 (thao tác bù, không xóa lịch
    sử): hủy lệnh cổng chưa bắt đầu (nhả ô giữ chỗ, bỏ dấu lấy đi, hủy các lệnh đảo
    chưa bắt đầu phục vụ nó), ghi sự kiện GATE_IN bù (cause UNDO, reverses_id) và nhật
    ký GATE_IN_UNDO; lượt về APPROVED như chưa vào cổng (không còn giờ vào cổng, làn
    vào, lệnh cổng) để GATE xác nhận lại. Trả lượt như GET /api/truck-visits/{code}.

    Bắt buộc header `Idempotency-Key` (mã lượt so theo dạng chuẩn): một key thuộc về một
    lượt; gửi lại cùng key cho cùng lượt thì nhận đúng phản hồi lần đầu, dùng lại key đó
    cho lượt khác: 422 IDEMPOTENCY_MISMATCH, không ghi gì. Không có lượt: 404. Không hoàn tác được (lượt không ở
    GATED_IN, không phải người đã xác nhận, quá MIS_UNDO_WINDOW_SECONDS, lệnh cổng hay
    lệnh đảo phục vụ nó đã bắt đầu, đã hoàn tác rồi): 409 UNDO_NOT_ALLOWED kèm lý do,
    không ghi gì.
    """
    reply = services.undo_gate_in.idempotent(
        idempotency(
            request,
            idempotency_key,
            TruckVisitUndoFingerprint(code=normalize_truck_visit_code(code)),
            target=UNDO_GATE_IN_TARGET,
            body=_truck_visit_body,
        ),
        user_actor(request.user),
        code,
    )
    return Status(reply.status, reply.body)


@router.get(
    "/truck-visits/{code}",
    response=TruckVisitOut,
    operation_id="get_truck_visit",
    tags=["truck-visits"],
)
def get_truck_visit(request, code: str):
    """Một lượt xe theo mã `LX-` (bỏ khoảng trắng đầu/cuối, không phân biệt hoa
    thường: `lx-000001` như `LX-000001`), kèm giao dịch của lượt. Không có, hoặc là
    lượt của doanh nghiệp khác (với Khách hàng): 404 NOT_FOUND như nhau. Chỉ đọc."""
    return services.get_truck_visit(user_actor(request.user), code)


def _facts_body(view: ContainerFactsView) -> dict[str, Any]:
    """Body JSON của `ContainerFactsOut` (lưu được vào CSDL cho lần gửi lại)."""
    return ContainerFactsOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/containers/{container_id}/customs-status",
    response=ContainerFactsOut,
    operation_id="set_customs_status",
    tags=["containers"],
)
def set_customs_status(
    request,
    container_id: ContainerIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: CustomsStatusIn,
):
    """Đổi cờ hải quan của một lượt container (id lượt), kèm lý do. Trả cờ, điều kiện
    ("Bị giữ" kèm lý do) và cảnh báo đang mở sau khi đổi. Cờ không đổi thì trả như cũ,
    không ghi nhật ký.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Lý do quá dài:
    422 VALIDATION_ERROR ở `reason`. Không có lượt: 404. Lượt không còn mở (đã rời cảng,
    đã hủy, đang trên xe): 409 INVALID_TRANSITION.
    """
    reply = services.update_container_facts.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=container_id,
            body=_facts_body,
        ),
        user_actor(request.user),
        container_id,
        SetCustoms(status=payload.status),
        reason=payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/containers/{container_id}/alerts/{alert_id}/resolve",
    response=ContainerFactsOut,
    operation_id="resolve_container_alert",
    tags=["containers"],
)
def resolve_container_alert(
    request,
    container_id: ContainerIdPath,
    alert_id: AlertIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: AlertResolveIn | None = None,
):
    """Gỡ một cảnh báo đang mở của lượt container, kèm lý do. Trả cờ, điều kiện và
    cảnh báo còn mở sau khi gỡ. Gỡ được ở mọi giai đoạn của lượt (kể cả đã rời cảng,
    đã hủy, đang trên xe), khác với đổi cờ hải quan.

    Bắt buộc header `Idempotency-Key`. Thiếu lý do: 422 REASON_REQUIRED. Lý do quá dài:
    422 VALIDATION_ERROR ở `reason`. Không có lượt, hoặc cảnh báo không thuộc lượt: 404.
    Cảnh báo đã gỡ (kể cả khi người khác vừa gỡ): 409 INVALID_TRANSITION. Cảnh báo
    HC_VIOLATION mà container vẫn vi phạm HC ở ô hiện tại: 409 INVALID_TRANSITION (dời
    container sang ô hợp lệ, hệ thống tự gỡ).
    """
    reply = services.update_container_facts.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=alert_id,
            body=_facts_body,
        ),
        user_actor(request.user),
        container_id,
        ResolveAlert(alert_id=alert_id),
        reason=None if payload is None else payload.reason,
    )
    return Status(reply.status, reply.body)


# Làn cổng (story 5.1 phần A).
@router.get(
    "/gate/lanes",
    response=LaneListOut,
    operation_id="list_gate_lanes",
    tags=["gate-lanes"],
)
def list_gate_lanes(request):
    """Mọi làn cổng GATE chọn được, cho trang chọn làn: IN-1…IN-4 rồi OUT-1…OUT-4 (IN
    trước OUT, mỗi chiều theo số), mỗi làn kèm tên hiển thị. Chỉ đọc, không đổi làn
    đang chọn.

    `items` rỗng là trạng thái thật: CSDL chưa chạy `seed_demo` lẫn `seed_lanes`;
    tạo làn bằng `manage.py seed_lanes`."""
    return {"items": services.list_lanes()}


# Chọn làn không ghi CSDL nên không có Idempotency-Key: chọn lại
# cùng làn cho cùng kết quả. Middleware không bao giờ coi request này là poll
# (mis/common/middleware.py), nên phiên vừa ghi làn luôn được lưu.
@router.post(
    "/gate/lane",
    response=LaneOut,
    operation_id="select_gate_lane",
    tags=["gate-lanes"],
)
def select_gate_lane(request, payload: LaneSelectIn):
    """GATE chọn làn mình trực (đầu ca hoặc đổi làn). Làn đang chọn lưu trong phiên
    đăng nhập phía máy chủ; `GET /api/me` trả lại trong `lane`. Đăng xuất là bỏ làn.
    Nhiều GATE chọn được cùng một làn. Trả làn vừa chọn.

    Mã rỗng hoặc không có làn này: 422 VALIDATION_ERROR ở `lane_code`, làn đang chọn
    giữ nguyên.
    """
    return services.select_lane(request.session, payload.lane_code)


# ---------------------------------------------------------------------------
# Ảnh gate (FR-07, NFR-17; story 5.3 phần A). Tải lên, xóa: GATE. Liệt kê, tải file:
# GATE và Điều độ/Quản trị (ma trận quyền). File chỉ ra ngoài qua endpoint tải file.
# ---------------------------------------------------------------------------

# Tải ảnh không có id đối tượng số trên đường dẫn (mã lượt là chuỗi, đã nằm trong
# `request_hash`): `route` của Idempotency-Key là `upload_gate_photo/0`.
NEW_PHOTO_TARGET = 0

# OpenAPI của endpoint tải file: thân là JPEG.
PHOTO_FILE_RESPONSE: dict[str, Any] = {
    "responses": {
        HTTPStatus.OK: {
            "description": (
                "File JPEG đã mã hóa lại (không EXIF/GPS); Cache-Control: private, "
                "no-store."
            ),
            "content": {
                services.PHOTO_CONTENT_TYPE: {
                    "schema": {"type": "string", "format": "binary"},
                },
            },
        },
    },
}


def _photo_body(view: GatePhotoView) -> dict[str, Any]:
    """Body JSON của `GatePhotoOut` (lưu được vào CSDL cho lần gửi lại)."""
    return GatePhotoOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/gate/truck-visits/{code}/photos",
    response={HTTPStatus.CREATED: GatePhotoOut},
    operation_id="upload_gate_photo",
    tags=["gate-photos"],
)
def upload_gate_photo(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
    source: Form[PhotoSource],
    file: File[UploadedFile],
):
    """GATE tải một ảnh cho lượt xe (multipart: `source`, `file`); trả 201 kèm ảnh ở
    dạng chưa xác nhận. Máy chủ mã hóa lại ảnh thành JPEG (xoay theo EXIF, cạnh dài tối
    đa MIS_GATE_PHOTO_MAX_EDGE_PX, bỏ EXIF/GPS); không lưu nguyên file gửi lên.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key, cùng file thì nhận lại đúng
    ảnh đã tạo, không tạo ảnh thứ hai. Không có lượt: 404. Lượt không ở trạng thái
    nhận ảnh (chỉ APPROVED, GATED_IN): 409 TRUCK_VISIT_NOT_OPEN. File không phải ảnh
    đọc được (JPEG, PNG, WebP): 400 INVALID_IMAGE. Quá MIS_GATE_PHOTO_MAX_BYTES
    (GET /api/meta, `gate_photo_max_bytes`): 400 PHOTO_TOO_LARGE.
    """
    upload = services.read_photo_upload(file)
    reply = services.upload_photo(
        idempotency(
            request,
            idempotency_key,
            PhotoUploadFingerprint(code=code, source=source, sha256=upload.sha256),
            target=NEW_PHOTO_TARGET,
            body=_photo_body,
            status=HTTPStatus.CREATED,
        ),
        user_actor(request.user),
        code,
        source,
        upload,
    )
    return Status(reply.status, reply.body)


@router.get(
    "/gate/truck-visits/{code}/photos",
    response=GatePhotoListOut,
    operation_id="list_gate_photos",
    tags=["gate-photos"],
)
def list_gate_photos(request, code: str):
    """Mọi ảnh của lượt xe (đã và chưa xác nhận), cũ nhất trước. Không có lượt: 404.
    Chỉ đọc, không ghi nhật ký."""
    return {"items": services.list_photos(user_actor(request.user), code)}


@router.get(
    "/gate/photos/{photo_id}/file",
    operation_id="download_gate_photo",
    tags=["gate-photos"],
    openapi_extra=PHOTO_FILE_RESPONSE,
)
def download_gate_photo(request, photo_id: PhotoIdPath):
    """Nội dung JPEG của một ảnh (`Cache-Control: private, no-store`). Ghi nhật ký
    "xem đầy đủ" (GATE_PHOTO_VIEW_FULL), trừ khi chính người tải lên xem ảnh chưa xác
    nhận của mình. Không có ảnh: 404."""
    photo = services.open_photo_file(user_actor(request.user), photo_id)
    response = HttpResponse(photo.content, content_type=photo.content_type)
    response["Content-Disposition"] = f'inline; filename="{photo.file_name}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@router.delete(
    "/gate/photos/{photo_id}",
    response={HTTPStatus.NO_CONTENT: None},
    operation_id="delete_gate_photo",
    tags=["gate-photos"],
)
def delete_gate_photo(request, photo_id: PhotoIdPath):
    """GATE xóa một ảnh chưa xác nhận (chụp lại, chọn nhầm); trả 204. Không có ảnh:
    404. Ảnh đã xác nhận làm bằng chứng gate: 409 PHOTO_CONFIRMED."""
    services.delete_photo(user_actor(request.user), photo_id)
    return Status(HTTPStatus.NO_CONTENT, None)


@router.post(
    "/gate/truck-visits/{code}/plate-check",
    response=GatePlateCheckOut,
    operation_id="check_gate_plate",
    tags=["gate-photos"],
)
def check_gate_plate(request, code: str, payload: GatePlateCheckIn):
    """Bước Ảnh: AI tìm và đọc biển số trên các ảnh của lượt rồi so với biển số GATE đã
    nhập. Chỉ đọc, không ghi gì (POST để biển số không nằm trong URL). Xác nhận gate-in,
    gate-out tự so lại, không dựa vào kết quả này.

    Không có lượt: 404. Lượt không còn nhận ảnh: 409 TRUCK_VISIT_NOT_OPEN. Sai dạng
    biển số: 422 VALIDATION_ERROR. Không có ảnh, hoặc có ảnh của lượt khác: 422
    PHOTO_REQUIRED."""
    return services.check_plate(code, payload.plate_no, list(payload.photo_ids))


# ---------------------------------------------------------------------------
# Gate-in (FR-06, FR-07, FR-09, NFR-11; story 5.4 phần A: hạ hàng; story 5.7 phần A:
# lấy hàng).
# ---------------------------------------------------------------------------

# Mã lượt nằm trong `request_hash` (GateInFingerprint), không trong `route`: `route`
# của Idempotency-Key là `confirm_gate_in/0`.
GATE_IN_TARGET = 0


def _gate_in_body(view: GateInStatusView) -> dict[str, Any]:
    """Body JSON của `GateInStatusOut` (lưu được vào CSDL cho lần gửi lại)."""
    return GateInStatusOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/gate/truck-visits/{code}/gate-in",
    response=GateInStatusOut,
    operation_id="confirm_gate_in",
    tags=["gate-in"],
)
def confirm_gate_in(
    request,
    code: str,
    payload: GateInConfirmIn,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE xác nhận gate-in ở làn IN đang chọn.

    Xe hạ hàng (EXPORT_DROP, EMPTY_DROP): lượt sang GATE_IN_PENDING, MIS tạo lệnh hạ
    bãi và xin ô (bộ tối ưu, hết hạn thì luật dự phòng). Trả `stage`
    (WAITING_OPTIMIZER); G2 hỏi lặp GET /api/gate/truck-visits/{code}/gate-in tới khi
    PLACED hoặc NO_FEASIBLE_SLOT. Thiếu `container_number`: 422 VALIDATION_ERROR.

    Xe lấy hàng (IMPORT_PICKUP, EMPTY_PICKUP; xe vào rỗng): chỉ biển số, tên tài xế,
    ảnh có tác dụng. Container đủ điều kiện giao: MIS tạo và phát hành lệnh lấy ra,
    lượt GATED_IN, `stage` PLACED (kèm mã lệnh, ô container đang nằm, RTG; container
    bị đè thì lệnh chờ chuỗi đảo chuyển, RTG null). Chưa đủ (chưa thông quan, cảnh báo
    mở): `stage` HELD, lượt vẫn APPROVED, xe vào "Xe đang chờ"; khi G5/G6 làm container
    đủ điều kiện, MIS tự cho xe vào cổng. Xác nhận lại khi HELD thì đánh giá lại điều
    kiện.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không tạo lệnh thứ hai (mã lượt so theo dạng chuẩn: khác hoa thường, khoảng trắng
    vẫn là cùng yêu cầu); cùng key, body khác: 422 IDEMPOTENCY_MISMATCH. Không có lượt:
    404. Sai hình thức biển số, tên tài xế (mọi loại), số container, seal (chỉ hạ
    hàng): 422 VALIDATION_ERROR kèm `fields`. Chưa chọn làn hoặc đang ở làn OUT: 409
    GATE_LANE_REQUIRED. Lượt không ở APPROVED: 409 TRUCK_VISIT_NOT_OPEN. Chỉ hạ hàng:
    số container hoặc seal lệch hồ sơ: 409 GATE_IN_MISMATCH (`fields` nêu trường lệch);
    riêng khi chỉ seal lệch, gửi `seal_override_reason` thì MIS gỡ cảnh báo sai seal
    kèm lý do đó và gate-in tiếp (lý do rỗng: 422 REASON_REQUIRED). `photo_ids` rỗng
    hoặc có ảnh không thuộc lượt này: 422 PHOTO_REQUIRED (id trùng được gộp). Không ảnh
    nào cho thấy biển số đã nhập mà thiếu `plate_override_reason`: 409
    PLATE_NOT_VERIFIED. Container
    đã có lệnh khác đang hoạt động: 409 CONTAINER_HAS_ORDER. Lấy hàng mà container không
    còn ở ô nào: 409 INVALID_TRANSITION. Chờ khóa quá
    MIS_GATE_IN_LOCK_TIMEOUT_MS: 409 CONFLICT_RETRY. Bị từ chối thì không ghi gì.
    """
    reply = services.confirm_gate_in.idempotent(
        idempotency(
            request,
            idempotency_key,
            GateInFingerprint(code=normalize_truck_visit_code(code), body=payload),
            target=GATE_IN_TARGET,
            body=_gate_in_body,
        ),
        user_actor(request.user),
        code,
        services.current_lane(request.session),
        services.GateInConfirmation(
            container_number=payload.container_number,
            seal_no=payload.seal_no,
            plate_no=payload.plate_no,
            driver_name=payload.driver_name,
            photo_ids=list(payload.photo_ids),
            seal_override_reason=payload.seal_override_reason,
            plate_override_reason=payload.plate_override_reason,
        ),
        services.read_confirmed_plate(code, payload.plate_no, list(payload.photo_ids)),
    )
    return Status(reply.status, reply.body)


@router.get(
    "/gate/truck-visits/{code}/gate-in",
    response=GateInStatusOut,
    operation_id="get_gate_in_status",
    tags=["gate-in"],
)
def get_gate_in_status(request, code: str):
    """Trạng thái gate-in của lượt xe (G2 hỏi lặp): `stage` WAITING_OPTIMIZER, FALLBACK,
    PLACED (kèm ô, nguồn, RTG, mã lệnh, giờ vào cổng), NO_FEASIBLE_SLOT hoặc HELD (xe
    lấy hàng chờ container đủ điều kiện giao). Không có
    lượt: 404. Lượt chưa từng xác nhận gate-in: 409 GATE_IN_NOT_STARTED. Chỉ đọc."""
    return services.gate_in_status(code)


# ---------------------------------------------------------------------------
# Lỗi ở làn cổng và "Xe đang chờ" (FR-07, AD-24; story 5.5 phần A).
# ---------------------------------------------------------------------------

# Mã lượt nằm trong `request_hash` (LaneHoldFingerprint): `route` là `hold_at_lane/0`.
HOLD_TARGET = 0


def _hold_body(view: LaneHoldView) -> dict[str, Any]:
    """Body JSON của `LaneHoldOut` (lưu được vào CSDL cho lần gửi lại)."""
    return LaneHoldOut.model_validate(view).model_dump(mode="json")


def _lane_attempt_body(view: LaneAttemptView) -> dict[str, Any]:
    """Body JSON của `LaneAttemptOut` (lưu được vào CSDL cho lần gửi lại)."""
    return LaneAttemptOut.model_validate(view).model_dump(mode="json")


@router.post(
    "/gate/truck-visits/{code}/hold",
    response=LaneHoldOut,
    operation_id="hold_at_lane",
    tags=["gate-lane-attempts"],
)
def hold_at_lane(
    request,
    code: str,
    payload: LaneHoldIn,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE bấm "Cho xe chờ" ở làn IN đang chọn khi số container hoặc seal xe mang
    lệch hồ sơ giao dịch: MIS mở lần thử ở làn (vào "Xe đang chờ") và cảnh báo cùng
    loại trên container (CONTAINER_MISMATCH khi số container lệch, kể cả khi seal cũng
    lệch; SEAL_MISMATCH khi chỉ seal lệch). Lượt vẫn APPROVED. Gọi lại khi lần thử và
    cảnh báo cùng loại đang mở thì giữ chúng, không mở thêm.

    Bắt buộc header `Idempotency-Key`. Không có lượt: 404. Sai hình thức: 422
    VALIDATION_ERROR kèm `fields`. Chưa chọn làn hoặc đang ở làn OUT: 409
    GATE_LANE_REQUIRED. Lượt không phải hạ hàng hoặc không ở APPROVED: 409
    TRUCK_VISIT_NOT_OPEN. Số container và seal đều khớp: 409 NO_MISMATCH. Bị từ chối
    thì không ghi gì.
    """
    reply = services.hold_at_lane.idempotent(
        idempotency(
            request,
            idempotency_key,
            LaneHoldFingerprint(code=normalize_truck_visit_code(code), body=payload),
            target=HOLD_TARGET,
            body=_hold_body,
        ),
        user_actor(request.user),
        code,
        services.current_lane(request.session),
        services.LaneComparison(
            container_number=payload.container_number,
            seal_no=payload.seal_no,
        ),
    )
    return Status(reply.status, reply.body)


@router.get(
    "/gate/lane-attempts/waiting",
    response=LaneAttemptListOut,
    operation_id="list_waiting_lane_attempts",
    tags=["gate-lane-attempts"],
)
def list_waiting_lane_attempts(request):
    """Danh sách "Xe đang chờ" của làn GATE đang chọn: lần thử ở làn còn mở, mở trong
    ca hiện tại, cùng dòng HELD vừa RESOLVED (xe lấy hàng vừa vào cổng, trong 10 phút
    gần nhất, kèm `order_code`), xếp chung theo thời điểm mở, cũ nhất trước. Chưa chọn
    làn: 409 GATE_LANE_REQUIRED. Chỉ đọc."""
    lane = services.current_lane(request.session)
    return {"items": services.list_waiting_attempts(lane)}


@router.post(
    "/gate/lane-attempts/{attempt_id}/dismiss",
    response=LaneAttemptOut,
    operation_id="dismiss_lane_attempt",
    tags=["gate-lane-attempts"],
)
def dismiss_lane_attempt(
    request,
    attempt_id: LaneAttemptIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE bỏ một lần thử khỏi "Xe đang chờ", hoặc Điều độ/Quản trị bỏ trên thẻ "Ở làn
    cổng" của D1 (DISMISSED, mọi loại lần thử). Cảnh báo trên container giữ nguyên. Bắt buộc header `Idempotency-Key`. Không có lần thử: 404. Lần thử đã đóng
    (đã vào cổng hoặc đã bỏ): 409 LANE_ATTEMPT_CLOSED."""
    reply = services.dismiss_lane_attempt.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=attempt_id,
            body=_lane_attempt_body,
        ),
        user_actor(request.user),
        attempt_id,
    )
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# Gate-out (FR-07, FR-08, AD-8; story 5.8 phần A).
# ---------------------------------------------------------------------------

# Mã lượt nằm trong `request_hash` (GateOutFingerprint, GateOutHoldFingerprint), không
# trong `route`: `route` của Idempotency-Key là `confirm_gate_out/0`,
# `hold_at_gate_out/0`.
GATE_OUT_TARGET = 0


def _gate_out_body(view: GateOutResultView) -> dict[str, Any]:
    """Body JSON của `GateOutResultOut` (lưu được vào CSDL cho lần gửi lại)."""
    return GateOutResultOut.model_validate(view).model_dump(mode="json")


def _gate_out_hold_body(view: GateOutHoldView) -> dict[str, Any]:
    """Body JSON của `GateOutHoldOut` (lưu được vào CSDL cho lần gửi lại)."""
    return GateOutHoldOut.model_validate(view).model_dump(mode="json")


@router.get(
    "/gate/truck-visits/{code}/gate-out",
    response=GateOutStatusOut,
    operation_id="get_gate_out_status",
    tags=["gate-out"],
)
def get_gate_out_status(request, code: str):
    """Dữ liệu G4 của lượt xe đã vào cổng: biển số lúc gate-in (chỉ GATE thấy), số
    container, seal của container, điều kiện giao, lệnh lấy ra (xe lấy hàng) và điều
    chặn gate-out (`blocker`: lệnh lấy ra chưa xong, rồi bị giữ). Không có lượt: 404.
    Lượt chưa vào cổng: 409 TRUCK_VISIT_NOT_OPEN. Lượt đã ra cổng vẫn trả 200. Chỉ
    đọc."""
    return services.gate_out_status(code)


@router.post(
    "/gate/truck-visits/{code}/gate-out",
    response=GateOutResultOut,
    operation_id="confirm_gate_out",
    tags=["gate-out"],
)
def confirm_gate_out(
    request,
    code: str,
    payload: GateOutConfirmIn,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE xác nhận gate-out ở làn OUT đang chọn; trả kết quả ngay (không hỏi lặp):
    lượt GATED_OUT kèm giờ vào/ra cổng và làn ra.

    Xe lấy hàng: lệnh lấy ra phải xong (container đã lên xe) và container đủ điều kiện
    giao; container rời cảng qua cổng (DEPARTED). Xe hạ hàng: chỉ đối chiếu biển số và
    ảnh, container ở lại bãi.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu
    (mã lượt so theo dạng chuẩn); cùng key, body khác: 422 IDEMPOTENCY_MISMATCH. Không
    có lượt: 404. Sai hình thức biển số, số container, seal: 422 VALIDATION_ERROR kèm
    `fields`. Chưa chọn làn hoặc đang ở làn IN: 409 GATE_LANE_REQUIRED. Lượt chưa vào
    cổng hoặc đã ra cổng: 409 TRUCK_VISIT_NOT_OPEN. Biển số khác lúc gate-in, hoặc (lấy
    hàng) số container / seal lệch: 409 GATE_OUT_MISMATCH (`fields` nêu trường lệch).
    Không có ảnh mới của lượt (ảnh gate-in không tính): 422 PHOTO_REQUIRED. Không ảnh
    nào cho thấy biển số đã nhập mà thiếu `plate_override_reason`: 409
    PLATE_NOT_VERIFIED. Lệnh lấy ra
    chưa xong: 409 PICKUP_NOT_DONE. Container chưa đủ điều kiện giao: 409
    CONTAINER_HELD. Chờ khóa quá MIS_GATE_IN_LOCK_TIMEOUT_MS: 409 CONFLICT_RETRY. Bị từ
    chối thì không ghi gì.
    """
    reply = services.confirm_gate_out.idempotent(
        idempotency(
            request,
            idempotency_key,
            GateOutFingerprint(code=normalize_truck_visit_code(code), body=payload),
            target=GATE_OUT_TARGET,
            body=_gate_out_body,
        ),
        user_actor(request.user),
        code,
        services.current_lane(request.session),
        services.GateOutConfirmation(
            plate_no=payload.plate_no,
            photo_ids=list(payload.photo_ids),
            container_number=payload.container_number,
            seal_no=payload.seal_no,
            plate_override_reason=payload.plate_override_reason,
        ),
        services.read_confirmed_plate(code, payload.plate_no, list(payload.photo_ids)),
    )
    return Status(reply.status, reply.body)


@router.post(
    "/gate/truck-visits/{code}/gate-out/hold",
    response=GateOutHoldOut,
    operation_id="hold_at_gate_out",
    tags=["gate-out"],
)
def hold_at_gate_out(
    request,
    code: str,
    idempotency_key: IdempotencyKeyHeader,
):
    """GATE bấm "Cho xe chờ" ở làn OUT đang chọn khi xe lấy hàng chưa gate-out được:
    MIS mở lần thử ở làn (vào "Xe đang chờ" của làn), loại PICKUP_NOT_DONE khi lệnh lấy
    ra chưa xong, HELD khi container chưa đủ điều kiện giao. Lượt vẫn GATED_IN. Gọi lại
    khi lần thử cùng loại đang mở thì giữ nó (chuyển sang làn này). Không có body.

    Bắt buộc header `Idempotency-Key`. Không có lượt: 404. Chưa chọn làn hoặc đang ở
    làn IN: 409 GATE_LANE_REQUIRED. Lượt không ở GATED_IN, hoặc là xe hạ hàng: 409
    TRUCK_VISIT_NOT_OPEN. Không có gì chặn gate-out: 409 NO_MISMATCH. Bị từ chối thì
    không ghi gì.
    """
    reply = services.hold_at_gate_out.idempotent(
        idempotency(
            request,
            idempotency_key,
            GateOutHoldFingerprint(code=normalize_truck_visit_code(code)),
            target=GATE_OUT_TARGET,
            body=_gate_out_hold_body,
        ),
        user_actor(request.user),
        code,
        services.current_lane(request.session),
    )
    return Status(reply.status, reply.body)
