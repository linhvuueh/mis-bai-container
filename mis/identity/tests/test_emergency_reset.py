"""I/O Matrix story 1.9: lệnh `emergency_reset_password` (đặt lại mật khẩu khẩn cấp).

Mỗi dòng backend của I/O Matrix có ít nhất một test (đánh dấu bằng tiêu đề mục). Gọi
lệnh bằng `call_command`; đăng nhập qua endpoint allauth headless.
"""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from io import StringIO

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from config.api import api as internal_api
from mis.audit.models import AuditEntry
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import User
from mis.identity.rules import passwords
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "Mat-khau-quan-tri-1"  # noqa: S105
WRONG = "Mat-khau-sai-1"
LOGIN_URL = "/api/_allauth/browser/v1/auth/login"
ME_URL = "/api/me"
ACCOUNTS_URL = "/api/accounts"
INITIAL_PASSWORD_URL = "/api/password/initial"  # noqa: S105 (đường dẫn API)
TEMPORARY_LINE = re.compile(r"^Mật khẩu tạm \(chỉ hiện một lần\): (\S+)$", re.MULTILINE)


@pytest.fixture
def quantri() -> User:
    """Điều độ/Quản trị duy nhất, đang mở khóa, không còn ai đăng nhập được."""
    return UserFactory.create(
        username="quantri",
        role=Role.DISPATCHER_ADMIN,
        password=PASSWORD,
    )


def _run(username: str) -> str:
    out = StringIO()
    call_command("emergency_reset_password", username, stdout=out)
    return out.getvalue()


def login(client: Client, username: str, password: str):
    return client.post(
        LOGIN_URL,
        data={"username": username, "password": password},
        content_type="application/json",
    )


def sessions_of(user: User) -> int:
    return sum(
        1
        for session in Session.objects.all()
        if session.get_decoded().get("_auth_user_id") == str(user.pk)
    )


def temporary_password(output: str) -> str:
    matches = TEMPORARY_LINE.findall(output)
    assert len(matches) == 1, output
    return matches[0]


def assert_unchanged(user: User) -> None:
    password_hash, version = user.password, user.version
    user.refresh_from_db()
    assert (user.password, user.version) == (password_hash, version)
    assert user.must_change_password is False
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Đặt lại khẩn cấp.
# ---------------------------------------------------------------------------


def test_prints_a_new_temporary_password_exactly_once_and_sets_the_flag(quantri):
    output = _run("quantri")

    password = temporary_password(output)
    assert output.count(password) == 1
    assert len(password) == max(
        passwords.TEMPORARY_PASSWORD_LENGTH,
        settings.PASSWORD_MIN_LENGTH,
    )
    assert set(password) <= set(passwords.TEMPORARY_PASSWORD_ALPHABET)
    assert "Đã đặt lại mật khẩu của 'quantri'" in output
    quantri.refresh_from_db()
    assert quantri.must_change_password is True
    assert quantri.check_password(password)
    assert not quantri.check_password(PASSWORD)
    assert password not in quantri.password
    assert (quantri.is_active, quantri.version) == (True, 2)


def test_ends_every_open_session_of_the_account(quantri):
    client = Client()
    assert login(client, "quantri", PASSWORD).status_code == HTTPStatus.OK
    assert sessions_of(quantri) == 1

    _run("quantri")

    assert sessions_of(quantri) == 0
    assert client.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_login_with_the_temporary_password_goes_to_the_new_password_step(quantri):
    password = temporary_password(_run("quantri"))
    client = Client()

    response = login(client, "quantri", password)

    assert response.status_code == HTTPStatus.OK
    me = client.get(ME_URL).json()
    assert (me["role"], me["must_change_password"]) == ("DISPATCHER_ADMIN", True)
    # Còn cờ: API khác bị chặn tới khi đặt mật khẩu mới.
    assert client.get(ACCOUNTS_URL).json()["code"] == "PASSWORD_CHANGE_REQUIRED"
    saved = client.post(
        INITIAL_PASSWORD_URL,
        data={
            "new_password": "Mat-khau-moi-sau-khan-cap",
            "new_password_confirm": "Mat-khau-moi-sau-khan-cap",
        },
        content_type="application/json",
    )
    assert saved.status_code == HTTPStatus.NO_CONTENT, saved.content
    assert client.get(ACCOUNTS_URL).status_code == HTTPStatus.OK


def test_writes_user_password_reset_by_system_without_any_password(quantri):
    output = _run("quantri")
    password = temporary_password(output)

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_PASSWORD_RESET"
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "SYSTEM",
        None,
        "Hệ thống",
    )
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        quantri.pk,
        "quantri",
    )
    assert entry.after == {"must_change_password": True}
    # Lý do phân biệt với đặt lại trên màn Tài khoản (API của 1.8 không có lý do).
    assert entry.reason == "Đặt lại khẩn cấp bằng lệnh emergency_reset_password"
    quantri.refresh_from_db()
    stored = json.dumps(list(AuditEntry.objects.values()), default=str)
    for secret in (password, quantri.password, PASSWORD):
        assert secret not in stored


def test_api_reset_still_has_no_reason(quantri):
    """Đường API của 1.8 (gọi hàm lõi không truyền lý do) giữ nguyên `reason` rỗng."""
    gate = UserFactory.create(username="an.cong", role=Role.GATE)

    services.reset_account_password(user_actor(quantri), gate.pk)

    assert AuditEntry.objects.get().reason == ""


def test_temporary_password_is_not_logged(quantri, caplog):
    with caplog.at_level("DEBUG"):
        password = temporary_password(_run("quantri"))

    assert password not in caplog.text


def test_resets_the_last_active_admin(quantri):
    """Lối cứu: luật "quản trị cuối tự đặt lại" của 1.8 không áp cho tác nhân SYSTEM."""
    assert User.objects.filter(role=Role.DISPATCHER_ADMIN, is_active=True).count() == 1

    password = temporary_password(_run("quantri"))

    assert login(Client(), "quantri", password).status_code == HTTPStatus.OK


def test_clears_the_temporary_lockout_of_wrong_passwords(
    quantri,
    django_capture_on_commit_callbacks,
):
    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT):
        assert login(Client(), "quantri", WRONG).status_code == HTTPStatus.BAD_REQUEST
    locked = login(Client(), "quantri", PASSWORD)
    assert locked.json()["errors"][0]["code"] == "too_many_login_attempts"

    with django_capture_on_commit_callbacks(execute=True):
        password = temporary_password(_run("quantri"))

    assert login(Client(), "quantri", password).status_code == HTTPStatus.OK


def test_username_argument_is_trimmed(quantri):
    temporary_password(_run("  quantri "))

    quantri.refresh_from_db()
    assert quantri.must_change_password is True


# ---------------------------------------------------------------------------
# Sai đích.
# ---------------------------------------------------------------------------


def test_unknown_username_fails_and_changes_nothing(quantri):
    with pytest.raises(CommandError) as excinfo:
        _run("khong-co")

    assert str(excinfo.value) == "Không có tài khoản 'khong-co'. Không đổi gì."
    assert excinfo.value.returncode != 0
    assert_unchanged(quantri)


def test_username_is_matched_without_case_like_the_login(quantri):
    output = _run("QuanTri")

    assert "Đã đặt lại mật khẩu của 'quantri'" in output
    quantri.refresh_from_db()
    assert quantri.check_password(temporary_password(output))


def test_case_variants_without_an_exact_match_are_refused(quantri):
    """Tên trùng khi bỏ hoa thường chỉ có khi ghi không qua services (admin)."""
    other = UserFactory.create(
        username="QuanTri",
        role=Role.DISPATCHER_ADMIN,
        password=PASSWORD,
    )

    with pytest.raises(CommandError) as excinfo:
        _run("QUANTRI")

    assert str(excinfo.value) == (
        "Có nhiều tài khoản tên 'QUANTRI' khi không phân biệt hoa thường. Ghi đúng chữ "
        "hoa, chữ thường của tài khoản cần đặt lại. Không đổi gì."
    )
    assert_unchanged(quantri)
    other.refresh_from_db()
    assert other.must_change_password is False


def test_case_variants_with_an_exact_match_reset_that_account(quantri):
    other = UserFactory.create(
        username="QuanTri",
        role=Role.DISPATCHER_ADMIN,
        password=PASSWORD,
    )

    output = _run("QuanTri")

    assert "Đã đặt lại mật khẩu của 'QuanTri'" in output
    other.refresh_from_db()
    assert other.must_change_password is True
    quantri.refresh_from_db()
    assert quantri.must_change_password is False


@pytest.mark.parametrize("value", ["", "   "], ids=["rong", "khoang-trang"])
def test_empty_username_is_a_usage_error(quantri, value):
    with pytest.raises(CommandError) as excinfo:
        _run(value)

    assert str(excinfo.value) == (
        "Thiếu tên đăng nhập. Dùng: python manage.py emergency_reset_password "
        "<tên đăng nhập>. Không đổi gì."
    )
    assert excinfo.value.returncode != 0
    assert_unchanged(quantri)


@pytest.mark.parametrize(
    "role",
    [Role.CUSTOMER, Role.GATE, Role.RTG_OPERATOR, Role.MANAGER],
)
def test_account_that_is_not_an_admin_fails_and_changes_nothing(quantri, role):
    other = UserFactory.create(username="nguoi-khac", role=role, password=PASSWORD)

    with pytest.raises(CommandError) as excinfo:
        _run("nguoi-khac")

    message = str(excinfo.value)
    assert message.startswith(
        "Tài khoản 'nguoi-khac' không phải Điều độ/Quản trị.",
    )
    assert message.endswith("Không đổi gì.")
    assert excinfo.value.returncode != 0
    assert_unchanged(other)


def test_locked_admin_fails_is_not_unlocked_and_changes_nothing(quantri):
    locked = UserFactory.create(
        username="quantri-cu",
        role=Role.DISPATCHER_ADMIN,
        password=PASSWORD,
        is_active=False,
    )

    with pytest.raises(CommandError) as excinfo:
        _run("quantri-cu")

    message = str(excinfo.value)
    assert message.startswith("Tài khoản 'quantri-cu' đang bị khóa.")
    assert excinfo.value.returncode != 0
    assert_unchanged(locked)
    assert locked.is_active is False


def test_locked_account_that_is_not_an_admin_is_refused_as_not_an_admin(quantri):
    locked_gate = UserFactory.create(
        username="cong-cu",
        role=Role.GATE,
        password=PASSWORD,
        is_active=False,
    )

    with pytest.raises(CommandError) as excinfo:
        _run("cong-cu")

    message = str(excinfo.value)
    assert message.startswith("Tài khoản 'cong-cu' không phải Điều độ/Quản trị.")
    assert "đang bị khóa" not in message
    assert excinfo.value.returncode != 0
    assert_unchanged(locked_gate)
    assert locked_gate.is_active is False


def test_refused_reset_keeps_open_sessions(quantri):
    client = Client()
    assert login(client, "quantri", PASSWORD).status_code == HTTPStatus.OK
    UserFactory.create(username="an.cong", role=Role.GATE)

    with pytest.raises(CommandError):
        _run("an.cong")

    assert sessions_of(quantri) == 1
    assert client.get(ME_URL).status_code == HTTPStatus.OK


def test_missing_username_argument_is_an_error():
    with pytest.raises(CommandError, match="username"):
        call_command("emergency_reset_password")


# ---------------------------------------------------------------------------
# Không có API.
# ---------------------------------------------------------------------------


def test_no_api_operation_offers_the_emergency_reset():
    """Đặt lại mật khẩu qua API chỉ có thao tác của 1.8 (cần phiên Điều độ/Quản trị và
    luật quản trị cuối); không operation nào gọi tới lệnh khẩn cấp."""
    schema = internal_api.get_openapi_schema()
    operations = {
        operation["operationId"]
        for path in schema["paths"].values()
        for operation in path.values()
    }
    assert not {op for op in operations if "emergency" in op}


def test_core_function_needs_the_entrypoint_transaction(quantri):
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.emergency_reset_password_core(SYSTEM, "quantri")

    assert_unchanged(quantri)
