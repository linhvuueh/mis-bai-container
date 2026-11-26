from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI

from mis.common.auth import PermissionAuth
from mis.common.auth import register_permission_matrix
from mis.common.errors import register_error_handlers

# API nội bộ cho SPA, mount tại /api/ (AD-15). Schema được xuất bằng
# `manage.py export_openapi_schema --api config.api.api` để sinh client frontend.
api = NinjaAPI(
    title="MIS API nội bộ",
    urls_namespace="api",
    # Xác thực mặc định = phiên + ma trận quyền theo operation_id (AD-18). Endpoint
    # không đặt `auth=`; API mới thêm một dòng vào mis/common/permissions.py.
    auth=PermissionAuth(),
    docs_decorator=staff_member_required,
)

# Lỗi theo dạng chung {code, message, fields}: chưa đăng nhập là 401 NOT_AUTHENTICATED,
# service từ chối (DomainError) theo mã của nó, sai schema là 422 VALIDATION_ERROR.
register_error_handlers(api)
# Ma trận quyền cho mọi operation, kể cả router thêm bên dưới: vai trò không có quyền
# hoặc operation không có dòng là 403 PERMISSION_DENIED.
register_permission_matrix(api)

api.add_router("", "mis.common.api.router")
api.add_router("", "mis.identity.api.router")
api.add_router("", "mis.reporting.api.router")
api.add_router("", "mis.audit.api.router")
api.add_router("", "mis.catalog.api.router")
api.add_router("", "mis.yard.api.router")
api.add_router("", "mis.operations.api.router")
api.add_router("", "mis.gate.api.router")
