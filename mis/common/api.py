"""Lớp api của `common`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Router

from mis.common import services
from mis.common.schemas import MetaOut
from mis.common.schemas import SessionOut

router = Router(tags=["meta"])


# Công khai vì ma trận quyền khai `get_meta` là PUBLIC (mis/common/permissions.py).
@router.get("/meta", response=MetaOut, operation_id="get_meta")
def get_meta(request):
    """Cấu hình runtime công khai cho SPA (giờ máy chủ, ngưỡng phiên, luật mật khẩu)."""
    return services.get_meta()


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
