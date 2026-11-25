"""Lớp api của `common`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.

Cũng chứa phần HTTP của `Idempotency-Key` (AD-26) cho lớp api của mọi module: kiểu
header `IdempotencyKeyHeader` và hàm dựng `idempotency(...)` (phần chạy trong
transaction ở `mis/common/idempotency.py`).
"""

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import UUID

from ninja import HeaderEx
from ninja import P
from ninja import Router
from ninja import Schema
from ninja import Status

from mis.common import services
from mis.common.auth import OPERATION_ID_ATTR
from mis.common.idempotency import Idempotency
from mis.common.idempotency import IdempotentRequest
from mis.common.rules import idempotency as idempotency_rules
from mis.common.schemas import HealthOut
from mis.common.schemas import MetaOut
from mis.common.schemas import SessionOut

if TYPE_CHECKING:
    from collections.abc import Callable

router = Router(tags=["meta"])

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"

# Kiểu của tham số header trong endpoint: `idempotency_key: IdempotencyKeyHeader`.
IdempotencyKeyHeader = HeaderEx[
    UUID,
    P(
        alias=IDEMPOTENCY_KEY_HEADER,
        description=(
            "UUID do client sinh cho mỗi lần bấm; gửi lại (vd. sau lỗi mạng) thì giữ "
            "nguyên. Key tính theo người gửi + thao tác + đối tượng (vd. tài khoản): "
            "cùng key, cùng nội dung trong 24 giờ thì trả lại phản hồi đã lưu, không "
            "làm lần hai; cùng key, khác nội dung thì 422 IDEMPOTENCY_MISMATCH."
        ),
    ),
]


def idempotency[R](  # noqa: PLR0913 (mỗi phần của Idempotency một tham số, gọi bằng tên)
    request,
    key: UUID,
    payload: Schema | None,
    *,
    target: int,
    body: Callable[[R], Any],
    replay_body: Callable[[R], Any] | None = None,
) -> Idempotency[R]:
    """Dựng `Idempotency` cho một endpoint ghi (thành công là 200).

    - Người gửi là `request.user`.
    - `route` là `operation_id` của endpoint + id đối tượng đã phân tích (`target`), vd.
      `lock_account/12`; không lấy đường dẫn thô, nên cùng key viết id khác (`007`) vẫn
      là một key, và độ dài có cận.
    - `request_hash` băm method + `route` + body đã qua schema (`payload`, None khi
      endpoint không có body).
    """
    operation_id = getattr(request, OPERATION_ID_ATTR, None)
    if not operation_id:
        msg = (
            "Không biết operation_id của request: endpoint phải đi qua ma trận quyền "
            "(register_permission_matrix) của API nội bộ."
        )
        raise AssertionError(msg)
    route = f"{operation_id}/{target}"
    data = None if payload is None else payload.model_dump(mode="json")
    return Idempotency(
        request=IdempotentRequest(
            user_id=request.user.pk,
            route=route,
            key=key,
            request_hash=idempotency_rules.request_hash(
                request.method or "",
                route,
                data,
            ),
        ),
        body=body,
        replay_body=replay_body,
    )


# Công khai vì ma trận quyền khai `get_meta` là PUBLIC (mis/common/permissions.py).
@router.get("/meta", response=MetaOut, operation_id="get_meta")
def get_meta(request):
    """Cấu hình runtime công khai cho SPA (giờ máy chủ, ngưỡng phiên, luật mật khẩu,
    ngưỡng cảnh báo cut-off `cutoff_warning_hours` của màn Tàu/chuyến)."""
    return services.get_meta()


# Công khai (PUBLIC) và gọi được khi cờ bắt đổi mật khẩu đang bật: công cụ giám sát
# gọi không cần đăng nhập.
@router.get(
    "/health",
    response={HTTPStatus.OK: HealthOut, HTTPStatus.SERVICE_UNAVAILABLE: HealthOut},
    operation_id="get_health",
    tags=["health"],
)
def get_health(request):
    """Tuổi heartbeat của mỗi worker (AD-12). 200 khi mọi worker còn tươi; 503 (cùng
    body) khi có worker chưa từng ghi heartbeat hoặc heartbeat cũ hơn
    MIS_WORKER_STALE_SECONDS."""
    health = services.get_health()
    status = HTTPStatus.OK if health.healthy else HTTPStatus.SERVICE_UNAVAILABLE
    return Status(status, health)


# Hai endpoint phiên (AD-17). Middleware luôn coi GET /api/session là poll (không gia
# hạn) và POST /api/session/extend không bao giờ là poll (mis/common/middleware.py).
@router.get(
    "/session",
    response=SessionOut,
    operation_id="get_session",
    tags=["session"],
)
def get_session(request):
    """Hạn phiên hiện tại, không gia hạn. Phiên vừa quá hạn: 401 SESSION_EXPIRED."""
    return services.get_session_status(request.session)


@router.post(
    "/session/extend",
    response=SessionOut,
    operation_id="extend_session",
    tags=["session"],
)
def extend_session(request):
    """Gia hạn phiên (nút "Gia hạn", heartbeat màn hiện trường) rồi trả hạn mới."""
    return services.extend_session(request.session)
