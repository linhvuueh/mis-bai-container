from ninja import NinjaAPI

from mis.common.errors import register_error_handlers
from mis.common.ext import ApiKeyAuth
from mis.common.ext import register_ext_scopes
from mis.identity import services as identity_services

# API ngoài cho hệ thống của nhóm (MIP, AI, Unity), mount tại /api/ext/v1/ (AD-15,
# AD-16). Schema được xuất bằng `manage.py export_openapi_schema --api
# config.api_ext.ext_api` vào frontend/openapi/ext-v1.json (snapshot hợp đồng, CI so
# khác). Đã công bố thì không đổi phá vỡ: đổi lớn mở /api/ext/v2.
ext_api = NinjaAPI(
    title="MIS API ngoài",
    version="1",
    urls_namespace="api-ext",
    # Xác thực mặc định = `Authorization: Bearer <key>` + phạm vi của operation + giới
    # hạn tần suất. Endpoint không đặt `auth=`; router chỉ tạo bằng
    # mis.common.ext.ext_router(scope). Trang docs mở công khai: hợp đồng công bố cho
    # nhóm.
    auth=ApiKeyAuth(resolver=identity_services.resolve_api_key),
)

# Lỗi theo dạng chung {code, message, fields}: thiếu hoặc sai key là 401
# NOT_AUTHENTICATED, key khác phạm vi là 403 PERMISSION_DENIED, vượt tần suất là 429
# RATE_LIMITED (kèm `retry_after_s`, header Retry-After).
register_error_handlers(ext_api)
# Phạm vi key cho mọi operation, kể cả router thêm bên dưới: operation không thuộc
# đúng một ext_router là lỗi cấu hình lúc dựng.
register_ext_scopes(ext_api)

# Giao thức job của bộ tối ưu (story 7.3 phần A); dữ liệu lịch sử cho AI (story 8.5
# phần A); replay cho Unity (story 8.6 phần B).
ext_api.add_router("/optimizer", "mis.optimization.ext_api.optimizer_router")
ext_api.add_router("/ai", "mis.reporting.ext_api.ai_router")
ext_api.add_router("/unity", "mis.reporting.ext_api.unity_router")
