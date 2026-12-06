"""Endpoint kiểm kết nối của API ngoài `/api/ext/v1` (story 7.1).

Mỗi phạm vi một router tạo bằng `ext_router` (mỗi operation đúng một phạm vi): hệ thống
nào thử đúng đường của mình, vd. AI gọi `GET /api/ext/v1/ai/ping`. Gọi bằng key khác
phạm vi thì 403 PERMISSION_DENIED. Router `optimizer` (gồm `GET /optimizer/ping`) nằm ở
`mis/optimization/ext_api.py` (story 7.3 phần A).
"""

from mis.common.ext import ExtScope
from mis.common.ext import ext_router
from mis.common.ext import ping_payload
from mis.common.schemas import ExtPingOut

ai_router = ext_router(ExtScope.AI)
unity_router = ext_router(ExtScope.UNITY)


@ai_router.get("/ping", response=ExtPingOut, operation_id="ping_ai")
def ping_ai(request):
    """Kiểm kết nối bằng key `ai`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)


@unity_router.get("/ping", response=ExtPingOut, operation_id="ping_unity")
def ping_unity(request):
    """Kiểm kết nối bằng key `unity`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)
