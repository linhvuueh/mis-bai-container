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
    """Giao dịch cổng, mới nhất trước; lọc theo trạng thái; phân trang
    `limit`/`offset`. Khách hàng chỉ thấy giao dịch của doanh nghiệp mình; GATE, Điều
    độ/Quản trị, Quản lý thấy mọi doanh nghiệp. Chỉ đọc.

    Lọc sai: 422 VALIDATION_ERROR ở chính trường.
    """
    return services.list_transactions(
        user_actor(request.user),
        statuses=query.status,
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
