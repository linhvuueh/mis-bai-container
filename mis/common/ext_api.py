"""Endpoint kiểm kết nối của API ngoài `/api/ext/v1` (story 7.1).

Mỗi phạm vi một router tạo bằng `ext_router` (mỗi operation đúng một phạm vi): hệ thống
nào thử đúng đường của mình, vd. bộ tối ưu gọi `GET /api/ext/v1/optimizer/ping`. Gọi
bằng key khác phạm vi thì 403 PERMISSION_DENIED.
"""

from django.utils import timezone

from mis.common.ext import ExtScope
from mis.common.ext import ext_router
from mis.common.schemas import ExtPingOut

optimizer_router = ext_router(ExtScope.OPTIMIZER)
ai_router = ext_router(ExtScope.AI)
unity_router = ext_router(ExtScope.UNITY)


def _ping(request) -> dict:
    resolved = request.auth
    return {
        "scope": resolved.scope,
        "key_prefix": resolved.prefix,
        "server_time": timezone.now(),
    }


@optimizer_router.get("/ping", response=ExtPingOut, operation_id="ping_optimizer")
def ping_optimizer(request):
    """Kiểm kết nối bằng key `optimizer`: trả phạm vi, prefix của key, giờ máy chủ."""
    return _ping(request)


@ai_router.get("/ping", response=ExtPingOut, operation_id="ping_ai")
def ping_ai(request):
    """Kiểm kết nối bằng key `ai`: trả phạm vi, prefix của key, giờ máy chủ."""
    return _ping(request)


@unity_router.get("/ping", response=ExtPingOut, operation_id="ping_unity")
def ping_unity(request):
    """Kiểm kết nối bằng key `unity`: trả phạm vi, prefix của key, giờ máy chủ."""
    return _ping(request)
