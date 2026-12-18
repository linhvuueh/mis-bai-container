"""Role app của PostgreSQL production (story 10.1; mục hoãn spec 1.6A).

Gọi `apply()` của `compose/production/django/app_role.py` trên kết nối của CSDL test,
trong transaction của test (pytest-django rollback khi xong): CREATE/ALTER ROLE, GRANT,
REVOKE đều theo transaction trong PostgreSQL, nên không role nào còn lại trong cụm
PostgreSQL sau test. Tên role ngẫu nhiên để các lần chạy không đụng nhau.
"""

from __future__ import annotations

import importlib.util
import secrets
from pathlib import Path

import pytest
from django.db import connection

APP_ROLE_PATH = (
    Path(__file__).resolve().parent.parent
    / "compose"
    / "production"
    / "django"
    / "app_role.py"
)

pytestmark = pytest.mark.django_db


def _app_role_module():
    spec = importlib.util.spec_from_file_location("app_role", APP_ROLE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _privilege(role: str, table: str, privilege: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT has_table_privilege(%s, %s, %s)",
            [role, table, privilege],
        )
        return cursor.fetchone()[0]


def _apply(module, role: str) -> None:
    connection.ensure_connection()
    settings_dict = connection.settings_dict
    module.apply(
        connection.connection,
        settings_dict["USER"],
        role,
        secrets.token_urlsafe(24),
        settings_dict["NAME"],
    )


def test_app_role_cannot_rewrite_the_append_only_logs():
    module = _app_role_module()
    role = f"mis_app_test_{secrets.token_hex(4)}"

    _apply(module, role)
    # Chạy lại được: lần hai là ALTER ROLE, quyền không đổi.
    _apply(module, role)

    for table in module.APPEND_ONLY_TABLES:
        for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
            assert not _privilege(role, table, privilege), (table, privilege)
        for privilege in ("SELECT", "INSERT"):
            assert _privilege(role, table, privilege), (table, privilege)
    # Bảng thường: đọc ghi được, không TRUNCATE.
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert _privilege(role, "identity_user", privilege), privilege
    assert not _privilege(role, "identity_user", "TRUNCATE")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles "
            "WHERE rolname = %s",
            [role],
        )
        assert cursor.fetchone() == (False, False, False)
