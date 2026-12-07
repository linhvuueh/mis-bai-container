"""Endpoint kiểm kết nối của API ngoài `/api/ext/v1` (story 7.1).

Mỗi phạm vi một router tạo bằng `ext_router` (mỗi operation đúng một phạm vi): hệ thống
nào thử đúng đường của mình, vd. Unity gọi `GET /api/ext/v1/unity/ping`. Gọi bằng key
khác phạm vi thì 403 PERMISSION_DENIED. Router `optimizer` (gồm `GET /optimizer/ping`)
nằm ở `mis/optimization/ext_api.py` (story 7.3 phần A); router `ai` (gồm
`GET /ai/ping`) nằm ở `mis/reporting/ext_api.py` (story 8.5 phần A).
"""

from mis.common.ext import ExtScope
from mis.common.ext import ext_router
from mis.common.ext import ping_payload
from mis.common.schemas import ExtPingOut

unity_router = ext_router(ExtScope.UNITY)


@unity_router.get("/ping", response=ExtPingOut, operation_id="ping_unity")
def ping_unity(request):
    """Kiểm kết nối bằng key `unity`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)
