"""Lớp api của `gate`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM. Phạm vi "(r)" của
Khách hàng (chỉ giao dịch của doanh nghiệp mình) lọc ở services, không ở đây.
"""

from typing import TYPE_CHECKING
from typing import Any

from ninja import Query
from ninja import Router
from ninja import Status

from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.gate import services
from mis.gate.rules.transaction import NewTransaction

# Ninja đọc annotation của endpoint lúc chạy: schema phải import thật.
from mis.gate.schemas import TransactionCreateIn
from mis.gate.schemas import TransactionIdPath
from mis.gate.schemas import TransactionListQuery
from mis.gate.schemas import TransactionOut
from mis.gate.schemas import TransactionPageOut
from mis.gate.schemas import TransactionRejectIn
from mis.gate.schemas import TruckVisitOut

if TYPE_CHECKING:
    from mis.gate.services import TransactionView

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
