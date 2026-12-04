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
from django.conf import global_settings as g
import config.settings.production as p
print(json.dumps({
    "csrf_cookie_name": getattr(p, "CSRF_COOKIE_NAME", "csrftoken"),
    "csrf_cookie_httponly": p.CSRF_COOKIE_HTTPONLY,
    "trusted_proxy_count": p.ALLAUTH_TRUSTED_PROXY_COUNT,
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
    env.pop("ALLAUTH_TRUSTED_PROXY_COUNT", None)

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
    # Traefik đứng trước django ở production.
    assert values["trusted_proxy_count"] == 1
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
