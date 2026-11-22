from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI
from ninja.security import SessionAuth

from mis.common.errors import register_error_handlers

# API nội bộ cho SPA, mount tại /api/ (AD-15). Schema được xuất bằng
# `manage.py export_openapi_schema --api config.api.api` để sinh client frontend.
api = NinjaAPI(
    title="MIS API nội bộ",
    urls_namespace="api",
    auth=SessionAuth(),
    docs_decorator=staff_member_required,
)

# Lỗi theo dạng chung {code, message, fields}: chưa đăng nhập là 401 NOT_AUTHENTICATED,
# service từ chối (DomainError) theo mã của nó, sai schema là 422 VALIDATION_ERROR.
register_error_handlers(api)

api.add_router("", "mis.common.api.router")
api.add_router("", "mis.identity.api.router")
api.add_router("", "mis.reporting.api.router")
