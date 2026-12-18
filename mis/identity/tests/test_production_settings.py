"""Settings production giữ cookie CSRF mà SPA đọc được (AD-17), phiên lưu ở CSDL, và
kho file riêng không có URL công khai (story 5.3 phần A).

Nạp `config.settings.production` trong tiến trình con: settings test đang chạy không bị
đổi, và production chỉ cần đủ biến môi trường bắt buộc (giá trị giả).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from django.conf import settings

SCRIPT = """
import json
import logging
import logging.config
import runpy
from django.conf import global_settings as g
import config.settings.production as p
# Story 10.1: chạy đúng hai cấu hình log JSON (Django và gunicorn) như lúc khởi động.
logging.config.dictConfig(p.LOGGING)
django_formatter = type(logging.getLogger().handlers[0].formatter)
dj = f"{django_formatter.__module__}.{django_formatter.__name__}"
gunicorn_conf = runpy.run_path("compose/production/django/gunicorn.conf.py")
# Gộp như gunicorn (glogging.Logger.setup): mặc định của gunicorn rồi update nông.
from gunicorn.glogging import CONFIG_DEFAULTS
gunicorn_logging = {**CONFIG_DEFAULTS, **gunicorn_conf["logconfig_dict"]}
logging.config.dictConfig(gunicorn_logging)
gunicorn_formatter = type(logging.getLogger("gunicorn.error").handlers[0].formatter)
gu = f"{gunicorn_formatter.__module__}.{gunicorn_formatter.__name__}"
print(json.dumps({
    "django_formatter": dj,
    "gunicorn_formatter": gu,
    "gunicorn_accesslog": gunicorn_conf["accesslog"],
    "csrf_cookie_name": getattr(p, "CSRF_COOKIE_NAME", "csrftoken"),
    "csrf_cookie_httponly": p.CSRF_COOKIE_HTTPONLY,
    "trusted_proxy_count": p.ALLAUTH_TRUSTED_PROXY_COUNT,
    "trusted_client_ip_header": p.ALLAUTH_TRUSTED_CLIENT_IP_HEADER,
    "allowed_hosts": p.ALLOWED_HOSTS,
    "csrf_trusted_origins": p.CSRF_TRUSTED_ORIGINS,
    "hsts_seconds": p.SECURE_HSTS_SECONDS,
    "session_engine": getattr(p, "SESSION_ENGINE", g.SESSION_ENGINE),
    "private_storage": p.STORAGES["private"],
    "private_files_root": p.MIS_PRIVATE_FILES_ROOT,
}))
"""


def test_production_csrf_cookie_is_readable_by_the_spa():
    env = {
        **os.environ,
        "DJANGO_SECRET_KEY": "khong-phai-bi-mat",
        "DJANGO_ADMIN_URL": "quan-tri/",
        "DATABASE_URL": "postgres://u:p@localhost:5432/mis",
    }
    for name in (
        "ALLAUTH_TRUSTED_PROXY_COUNT",
        "ALLAUTH_TRUSTED_CLIENT_IP_HEADER",
        "DJANGO_ALLOWED_HOSTS",
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "MIS_PROD_LOCAL_PORT",
    ):
        env.pop(name, None)

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT],
        cwd=settings.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["csrf_cookie_name"] == "csrftoken"
    assert values["csrf_cookie_httponly"] is False
    # Story 10.1: Cloudflare quick tunnel -> Traefik -> django. IP thật lấy từ
    # CF-Connecting-IP (Traefik đặt cứng 127.0.0.1 ở cửa local), không đếm proxy trong
    # X-Forwarded-For.
    assert values["trusted_client_ip_header"] == "CF-Connecting-IP"
    assert values["trusted_proxy_count"] == 0
    # URL tunnel đổi mỗi lần bật; cửa kiểm trên máy 127.0.0.1:8090.
    assert values["allowed_hosts"] == [".trycloudflare.com", "localhost", "127.0.0.1"]
    assert values["csrf_trusted_origins"] == [
        "https://*.trycloudflare.com",
        "http://127.0.0.1:8090",
        "http://localhost:8090",
    ]
    # HSTS do Traefik đặt cho mọi route, Django không đặt lần hai.
    assert values["hsts_seconds"] == 0
    # Log JSON một dòng (config/logging.py), gunicorn không ghi access log.
    assert values["django_formatter"] == "config.logging.JsonFormatter"
    assert values["gunicorn_formatter"] == "config.logging.JsonFormatter"
    assert values["gunicorn_accesslog"] is None
    # Khóa tài khoản, đặt lại mật khẩu xóa phiên trong bảng django_session
    # (`end_user_sessions`); engine có cache sẽ còn giữ phiên đã xóa, mở khóa làm phiên
    # cũ sống lại.
    assert values["session_engine"] == "django.contrib.sessions.backends.db"
    # Kho file riêng (story 5.3 phần A): FileSystemStorage trên volume private_files,
    # không URL công khai.
    private = values["private_storage"]
    assert private["BACKEND"] == "django.core.files.storage.FileSystemStorage"
    assert private["OPTIONS"]["location"] == values["private_files_root"]
    assert private["OPTIONS"]["base_url"] == ""
