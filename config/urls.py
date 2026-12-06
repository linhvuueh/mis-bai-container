from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import Http404
from django.urls import include
from django.urls import path
from django.urls import re_path
from django.views import defaults as default_views
from django.views.decorators.csrf import csrf_exempt

from .api import api
from .api_ext import ext_api

# Giao diện người dùng là SPA (frontend/); Django chỉ phục vụ API và admin.
urlpatterns = [
    # Django Admin, use {% url 'admin:index' %}
    path(settings.ADMIN_URL, admin.site.urls),
    # Media files
    *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT),
]


@csrf_exempt
def password_recovery_disabled(request, *args, **kwargs):
    """Không khôi phục mật khẩu qua email; quên thì liên hệ Điều độ/Quản trị."""
    raise Http404


# API URLS
urlpatterns += [
    # Che hai route khôi phục mật khẩu của allauth headless (mọi client), trả 404.
    re_path(
        r"^api/_allauth/[^/]+/v1/auth/password/(?:request|reset)$",
        password_recovery_disabled,
    ),
    # Đăng nhập, phiên, đăng xuất qua allauth headless (client `browser`). Đặt trước
    # "api/" để NinjaAPI không giành tiền tố này.
    path("api/_allauth/", include("allauth.headless.urls")),
    # API ngoài cho hệ thống của nhóm (AD-15, AD-16): xác thực bằng API key. Đặt trước
    # "api/" để NinjaAPI nội bộ không giành tiền tố này.
    path("api/ext/v1/", ext_api.urls),
    # API nội bộ cho SPA (AD-15)
    path("api/", api.urls),
]

if settings.DEBUG:
    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
            *urlpatterns,
        ]
