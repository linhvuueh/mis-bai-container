"""I/O Matrix story 1.2: tạo tài khoản gốc (Tạo gốc, Chạy lại, Thiếu biến).

Story 1.6: tạo tài khoản gốc ghi đúng một bản ghi nhật ký `USER_CREATE`, tác nhân
SYSTEM, không có mật khẩu.
"""

from __future__ import annotations

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import AuditEntry
from mis.common.actors import SYSTEM
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import User
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

USERNAME = "quantri"
PASSWORD = "Mat-khau-goc-1"  # noqa: S105


@pytest.fixture
def root_env(monkeypatch):
    monkeypatch.setenv("MIS_ROOT_USERNAME", USERNAME)
    monkeypatch.setenv("MIS_ROOT_PASSWORD", PASSWORD)


def _run() -> str:
    out = StringIO()
    call_command("ensure_root_admin", stdout=out)
    return out.getvalue()


def test_fresh_db_creates_one_root_admin(root_env):
    output = _run()

    user = User.objects.get()
    assert user.username == USERNAME
    assert user.name == "Mina"
    assert user.role == Role.DISPATCHER_ADMIN
    assert user.must_change_password is True
    assert user.password != PASSWORD
    assert user.check_password(PASSWORD)
    assert f"Đã tạo tài khoản gốc '{USERNAME}'" in output


def test_rerun_with_changed_password_creates_nothing_and_keeps_password(
    root_env,
    monkeypatch,
):
    _run()
    monkeypatch.setenv("MIS_ROOT_PASSWORD", "Mat-khau-khac-2")

    output = _run()

    user = User.objects.get()
    assert user.check_password(PASSWORD)
    assert not user.check_password("Mat-khau-khac-2")
    assert "không tạo tài khoản gốc" in output


def test_existing_admin_with_other_username_blocks_root(root_env):
    UserFactory.create(username="misu", role=Role.DISPATCHER_ADMIN)

    _run()

    assert list(User.objects.values_list("username", flat=True)) == ["misu"]
    assert not AuditEntry.objects.exists()


def test_fresh_db_writes_one_user_create_entry_by_system(root_env):
    _run()

    user = User.objects.get()
    entry = AuditEntry.objects.get()
    assert entry.action == "USER_CREATE"
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "SYSTEM",
        None,
        "Hệ thống",
    )
    assert entry.on_behalf_of is None
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        user.pk,
        USERNAME,
    )
    assert entry.before is None
    assert entry.after == {"role": "DISPATCHER_ADMIN", "must_change_password": True}
    assert entry.reason == ""


def test_user_create_entry_has_no_password(root_env):
    _run()

    stored = json.dumps(AuditEntry.objects.values().get(), default=str)
    assert PASSWORD not in stored
    assert User.objects.get().password not in stored
    assert '"password"' not in stored


def test_rerun_writes_no_second_entry(root_env):
    _run()
    _run()

    assert AuditEntry.objects.count() == 1


def test_core_function_needs_the_entrypoint_transaction():
    """Hàm lõi không tự mở transaction (AD-28): gọi thẳng là lỗi lập trình."""
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.ensure_root_admin_core(SYSTEM, username=USERNAME, password=PASSWORD)

    assert not User.objects.exists()


def test_non_admin_accounts_do_not_count_as_root(root_env):
    UserFactory.create(username="miko", role=Role.GATE)

    _run()

    assert User.objects.filter(role=Role.DISPATCHER_ADMIN).get().username == USERNAME


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({"MIS_ROOT_USERNAME": USERNAME}, "MIS_ROOT_PASSWORD"),
        ({"MIS_ROOT_PASSWORD": PASSWORD}, "MIS_ROOT_USERNAME"),
        (
            {"MIS_ROOT_USERNAME": USERNAME, "MIS_ROOT_PASSWORD": "  "},
            "MIS_ROOT_PASSWORD",
        ),
        ({}, "MIS_ROOT_USERNAME, MIS_ROOT_PASSWORD"),
    ],
    ids=["thieu-mat-khau", "thieu-ten", "mat-khau-chi-khoang-trang", "thieu-ca-hai"],
)
def test_missing_variable_fails_and_creates_nothing(monkeypatch, env, missing):
    monkeypatch.delenv("MIS_ROOT_USERNAME", raising=False)
    monkeypatch.delenv("MIS_ROOT_PASSWORD", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == f"Thiếu biến môi trường {missing}"
    # manage.py thoát với mã này, nên `set -o errexit` trong start dừng container.
    assert excinfo.value.returncode != 0
    assert not User.objects.exists()


def test_service_returns_whether_it_created():
    assert services.ensure_root_admin(SYSTEM, username=USERNAME, password=PASSWORD)
    assert not services.ensure_root_admin(SYSTEM, username="khac", password=PASSWORD)
    assert User.objects.count() == 1


def test_base_settings_hash_root_password_with_argon2(settings):
    """test.py dùng MD5 cho nhanh, nên kiểm hasher của settings base (NFR-07)."""
    from config.settings import base  # noqa: PLC0415

    assert base.PASSWORD_HASHERS[0].endswith(".Argon2PasswordHasher")
    settings.PASSWORD_HASHERS = base.PASSWORD_HASHERS

    services.ensure_root_admin(SYSTEM, username=USERNAME, password=PASSWORD)

    user = User.objects.get()
    assert user.password.startswith("argon2$")
    assert user.check_password(PASSWORD)
