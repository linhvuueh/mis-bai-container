from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI
from ninja.security import SessionAuth

# API nội bộ cho SPA, mount tại /api/ (AD-15). Schema được xuất bằng
# `manage.py export_openapi_schema --api config.api.api` để sinh client frontend.
api = NinjaAPI(
    title="MIS API nội bộ",
    urls_namespace="api",
    auth=SessionAuth(),
    docs_decorator=staff_member_required,
)

api.add_router("", "mis.common.api.router")
