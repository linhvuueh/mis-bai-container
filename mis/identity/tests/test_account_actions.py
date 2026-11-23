"""I/O Matrix story 1.8 phần A: khóa, mở khóa, đặt lại mật khẩu tài khoản.

Mỗi dòng của I/O Matrix có ít nhất một test (đánh dấu bằng tiêu đề mục). Gọi qua
`django.test.Client` (chuỗi middleware thật) bằng phiên của một Điều độ/Quản trị, kèm
header `Idempotency-Key`. Đăng nhập của người bị khóa đi qua endpoint allauth headless.
Các ca đồng thời chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng
(mỗi luồng một kết nối), chờ nhau bằng `threading.Barrier`, gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import UUID
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.idempotency import Idempotency
from mis.common.idempotency import IdempotentRequest
from mis.common.models import IdempotencyRecord
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import User
from mis.identity.rules import accounts
from mis.identity.rules import passwords
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

URL = "/api/accounts"
LOGIN_URL = "/api/_allauth/browser/v1/auth/login"
ME_URL = "/api/me"
PASSWORD = "Mat-khau-cua-cong-1"  # noqa: S105
WRONG = "Mat-khau-sai-1"
REASON = "Nghỉ việc từ 23/11"

# Thông điệp do spec quy định (chép nguyên văn).
LOCKED_LOGIN = "Tài khoản này đã bị khóa. Liên hệ Điều độ/Quản trị."
TEMPORARY_LOCKOUT = re.compile(
    r"^Tài khoản tạm khóa\. Thử lại sau \d+ phút hoặc liên hệ Điều độ/Quản trị\.$",
)
MISMATCH_LOGIN = "Tên đăng nhập hoặc mật khẩu không đúng."
LAST_ACTIVE_ADMIN = (
    "Không khóa được: đây là tài khoản Điều độ/Quản trị cuối cùng còn hoạt động."
)
RESET_OWN_LAST_ACTIVE_ADMIN = (
    "Không tự đặt lại mật khẩu được: đây là tài khoản Điều độ/Quản trị cuối cùng còn "
    "hoạt động."
)

# Giá trị mặc định của `key`: sinh một UUID mới cho mỗi lần gọi.
NEW_KEY = object()


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


@pytest.fixture
def gate() -> User:
    return UserFactory.create(username="an.cong", role=Role.GATE, password=PASSWORD)


@pytest.fixture
def gate_client(gate) -> Client:
    """Client A: tài khoản Cổng đang đăng nhập (qua allauth headless)."""
    client = Client()
    assert login(client, gate.username, PASSWORD).status_code == HTTPStatus.OK
    assert client.get(ME_URL).status_code == HTTPStatus.OK
    return client


def act(
    client: Client,
    account_id: int | str,
    verb: str,
    body: dict[str, Any] | str | None = None,
    *,
    key: Any = NEW_KEY,
):
    """POST /api/accounts/{id}/{verb}; `key=None` thì không gửi `Idempotency-Key`.
    `body` None thì không gửi body; chuỗi thì gửi nguyên (vd. "null")."""
    headers = {}
    if key is NEW_KEY:
        headers["Idempotency-Key"] = str(uuid4())
    elif key is not None:
        headers["Idempotency-Key"] = str(key)
    if body is None:
        # Body rỗng thật (như fetch không có body), không phải multipart rỗng.
        return client.post(
            f"{URL}/{account_id}/{verb}",
            data="",
            content_type="application/json",
            headers=headers,
        )
    return client.post(
        f"{URL}/{account_id}/{verb}",
        data=body,
        content_type="application/json",
        headers=headers,
    )


def lock(client: Client, account_id: int | str, reason: Any = REASON, **kwargs):
    return act(client, account_id, "lock", {"reason": reason}, **kwargs)


def unlock(client: Client, account_id: int | str, reason: Any = REASON, **kwargs):
    return act(client, account_id, "unlock", {"reason": reason}, **kwargs)


def reset(client: Client, account_id: int | str, **kwargs):
    return act(client, account_id, "reset-password", **kwargs)


def login(client: Client, username: str, password: str):
    return client.post(
        LOGIN_URL,
        data={"username": username, "password": password},
        content_type="application/json",
    )


def login_error(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.content
    errors = response.json()["errors"]
    assert len(errors) == 1, errors
    return errors[0]


def assert_error(response, status: HTTPStatus, code: str, message: str, fields=None):
    assert response.status_code == status, response.json()
    assert response.json() == {"code": code, "message": message, "fields": fields or {}}


def assert_unchanged(user: User, *, is_active: bool = True, version: int = 1) -> None:
    user.refresh_from_db()
    assert (user.is_active, user.version) == (is_active, version)


def audit_json() -> str:
    return json.dumps(list(AuditEntry.objects.values()), default=str)


def sessions_of(user: User) -> int:
    return sum(
        1
        for session in Session.objects.all()
        if session.get_decoded().get("_auth_user_id") == str(user.pk)
    )


# ---------------------------------------------------------------------------
# Khóa.
# ---------------------------------------------------------------------------


def test_lock_returns_the_locked_account_and_bumps_version(admin, gate):
    response = lock(admin, gate.pk)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert (body["id"], body["username"], body["status"], body["version"]) == (
        gate.pk,
        "an.cong",
        "LOCKED",
        2,
    )
    assert set(body) == {
        "id",
        "username",
        "name",
        "role",
        "company",
        "status",
        "last_login",
        "version",
        "is_last_active_admin",
    }
    assert_unchanged(gate, is_active=False, version=2)


def test_lock_writes_user_lock_with_the_reason(admin, dispatcher, gate):
    lock(admin, gate.pk, reason=f"  {REASON}  ")

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_LOCK"
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        dispatcher.pk,
        "dieu.do",
    )
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        gate.pk,
        "an.cong",
    )
    assert entry.reason == REASON
    assert (entry.before, entry.after) == ({"is_active": True}, {"is_active": False})


def test_lock_keeps_the_password_change_flag(admin):
    flagged = UserFactory.create(role=Role.GATE, must_change_password=True)

    lock(admin, flagged.pk)

    flagged.refresh_from_db()
    assert (flagged.is_active, flagged.must_change_password) == (False, True)


def test_lock_ends_every_open_session_of_the_account(admin, gate, gate_client):
    """Request tiếp theo của người bị khóa (client A) nhận 401; phiên của người khóa
    còn nguyên."""
    other_browser = Client()
    other_browser.force_login(gate)
    assert sessions_of(gate) == 2  # noqa: PLR2004

    assert lock(admin, gate.pk).status_code == HTTPStatus.OK

    for client in (gate_client, other_browser):
        assert_error(
            client.get(ME_URL),
            HTTPStatus.UNAUTHORIZED,
            "NOT_AUTHENTICATED",
            ERROR_MESSAGES[ErrorCode.NOT_AUTHENTICATED],
        )
    assert sessions_of(gate) == 0
    assert admin.get(ME_URL).status_code == HTTPStatus.OK


def test_lock_missing_account_is_404(admin):
    response = lock(admin, 999999)

    assert_error(
        response,
        HTTPStatus.NOT_FOUND,
        "NOT_FOUND",
        ERROR_MESSAGES[ErrorCode.NOT_FOUND],
    )
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Thiếu lý do, lý do dài.
# ---------------------------------------------------------------------------

REASON_REQUIRED_FIELDS = {"reason": [ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]]}


@pytest.mark.parametrize("verb", ["lock", "unlock"])
@pytest.mark.parametrize(
    "body",
    [None, "null", {}, {"reason": None}, {"reason": ""}, {"reason": "   \n\t "}],
    ids=["khong-body", "body-null", "thieu", "null", "rong", "khoang-trang"],
)
def test_missing_reason_is_422_and_nothing_changes(admin, gate, verb, body):
    if verb == "unlock":
        User.objects.filter(pk=gate.pk).update(is_active=False)

    response = act(admin, gate.pk, verb, body)

    assert_error(
        response,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "REASON_REQUIRED",
        ERROR_MESSAGES[ErrorCode.REASON_REQUIRED],
        REASON_REQUIRED_FIELDS,
    )
    assert_unchanged(gate, is_active=verb == "lock")
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()


@pytest.mark.parametrize("verb", ["lock", "unlock"])
def test_reason_longer_than_500_is_422_on_the_reason_field(admin, gate, verb):
    if verb == "unlock":
        User.objects.filter(pk=gate.pk).update(is_active=False)

    response = act(admin, gate.pk, verb, {"reason": "x" * 501})

    assert_error(
        response,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
        ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        {"reason": ["Tối đa 500 ký tự."]},
    )
    assert_unchanged(gate, is_active=verb == "lock")
    assert not AuditEntry.objects.exists()


def test_reason_of_exactly_500_characters_is_accepted(admin, gate):
    response = lock(admin, gate.pk, reason="x" * 500)

    assert response.status_code == HTTPStatus.OK
    assert AuditEntry.objects.get().reason == "x" * 500


def test_reason_with_a_nul_character_is_422(admin, gate):
    response = lock(admin, gate.pk, reason="có\x00ký tự lạ")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"reason": [accounts.INVALID_CHARACTER]}
    assert_unchanged(gate)


# ---------------------------------------------------------------------------
# Đăng nhập khi bị khóa.
# ---------------------------------------------------------------------------


def test_locked_account_with_the_right_password_gets_the_locked_message(admin, gate):
    lock(admin, gate.pk)

    browser = Client()
    response = login(browser, gate.username, PASSWORD)

    error = login_error(response)
    assert error["message"] == LOCKED_LOGIN
    assert error["code"] == "account_inactive"
    assert "sessionid" not in response.cookies
    assert browser.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_locked_account_with_a_wrong_password_gets_the_generic_message(admin, gate):
    lock(admin, gate.pk)

    wrong = login_error(login(Client(), gate.username, "Mat-khau-sai-1"))
    unknown = login_error(login(Client(), "khong-co-ai", "Mat-khau-sai-1"))

    assert wrong == unknown
    assert wrong["message"] == MISMATCH_LOGIN


def test_right_password_on_a_locked_account_is_not_counted_as_a_failure(admin, gate):
    """Đăng nhập đúng mật khẩu khi bị khóa, nhiều hơn ngưỡng khóa tạm, vẫn chỉ nhận câu
    "đã bị khóa": các lần đó không tính là lần sai."""
    lock(admin, gate.pk)

    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT + 2):
        assert login_error(login(Client(), gate.username, PASSWORD))["message"] == (
            LOCKED_LOGIN
        )


def test_temporary_lockout_still_applies_to_a_locked_account(admin, gate):
    """Tài khoản đang khóa, nhập sai đủ ngưỡng: mật khẩu đúng nhận câu khóa tạm (luật
    NFR-15 không đổi), không nhận câu "đã bị khóa"."""
    lock(admin, gate.pk)
    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT):
        assert login_error(login(Client(), gate.username, WRONG))["message"] == (
            MISMATCH_LOGIN
        )

    error = login_error(login(Client(), gate.username, PASSWORD))

    assert error["code"] == "too_many_login_attempts"
    assert TEMPORARY_LOCKOUT.match(error["message"]), error["message"]
    assert error["message"] != LOCKED_LOGIN


# ---------------------------------------------------------------------------
# Khóa lại, mở khóa khi chưa khóa.
# ---------------------------------------------------------------------------


def test_locking_a_locked_account_is_409(admin, gate):
    assert lock(admin, gate.pk).status_code == HTTPStatus.OK

    response = lock(admin, gate.pk)

    assert_error(
        response,
        HTTPStatus.CONFLICT,
        "INVALID_TRANSITION",
        ERROR_MESSAGES[ErrorCode.INVALID_TRANSITION],
    )
    assert_unchanged(gate, is_active=False, version=2)
    assert AuditEntry.objects.count() == 1


def test_unlocking_an_active_account_is_409(admin, gate):
    response = unlock(admin, gate.pk)

    assert_error(
        response,
        HTTPStatus.CONFLICT,
        "INVALID_TRANSITION",
        ERROR_MESSAGES[ErrorCode.INVALID_TRANSITION],
    )
    assert_unchanged(gate)
    assert not AuditEntry.objects.exists()


def test_unlock_missing_account_is_404(admin):
    assert unlock(admin, 999999).status_code == HTTPStatus.NOT_FOUND


# ---------------------------------------------------------------------------
# Quản trị cuối.
# ---------------------------------------------------------------------------


def test_locking_the_last_active_admin_is_409(admin, dispatcher):
    response = lock(admin, dispatcher.pk)

    assert_error(response, HTTPStatus.CONFLICT, "LAST_ACTIVE_ADMIN", LAST_ACTIVE_ADMIN)
    assert_unchanged(dispatcher)
    assert not AuditEntry.objects.exists()
    assert admin.get(ME_URL).status_code == HTTPStatus.OK


def test_a_locked_admin_does_not_count_when_locking_an_admin(admin, dispatcher):
    UserFactory.create(username="da.khoa", role=Role.DISPATCHER_ADMIN, is_active=False)

    response = lock(admin, dispatcher.pk)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "LAST_ACTIVE_ADMIN"


def test_an_admin_can_be_locked_while_another_admin_is_active(admin, dispatcher):
    other = UserFactory.create(username="quan.tri.2", role=Role.DISPATCHER_ADMIN)

    response = lock(admin, other.pk)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "LOCKED"
    # Người còn lại giờ là quản trị cuối.
    assert admin.get(f"{URL}/{dispatcher.pk}").json()["is_last_active_admin"] is True


def test_an_admin_can_lock_themself_and_is_logged_out(admin, dispatcher):
    """Không chặn riêng việc tự khóa (luật quản trị cuối đã giữ hệ thống còn người quản
    trị). Phiên đang dùng bị hủy: phản hồi vẫn 200, request sau là 401."""
    UserFactory.create(username="quan.tri.2", role=Role.DISPATCHER_ADMIN)

    response = lock(admin, dispatcher.pk)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "LOCKED"
    assert admin.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED
    assert sessions_of(dispatcher) == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_locks_of_the_last_two_admins_only_one_succeeds(monkeypatch):
    """Hai Điều độ/Quản trị cuối cùng khóa nhau cùng lúc. Cả hai đã khóa dòng của tài
    khoản đích và đứng trước khóa `(ADMIN_SET, 0)` rồi mới đi tiếp (Barrier), nên nếu
    không có khóa advisory thì cả hai cùng đếm thấy còn một quản trị và cùng qua."""
    first = UserFactory.create(username="quan.tri.1", role=Role.DISPATCHER_ADMIN)
    second = UserFactory.create(username="quan.tri.2", role=Role.DISPATCHER_ADMIN)
    barrier = threading.Barrier(2)
    real_lock = services.advisory_xact_lock

    def lock_after_both_arrive(namespace, key) -> None:
        barrier.wait(timeout=10)
        real_lock(namespace, key)

    monkeypatch.setattr(services, "advisory_xact_lock", lock_after_both_arrive)

    def lock_other(actor_user: User, target: User) -> Callable[[], Any]:
        return lambda: services.lock_account(user_actor(actor_user), target.pk, REASON)

    successes, errors = split_outcomes(
        run_together(lock_other(second, first), lock_other(first, second)),
    )

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.LAST_ACTIVE_ADMIN
    assert errors[0].message == LAST_ACTIVE_ADMIN
    assert User.objects.filter(role=Role.DISPATCHER_ADMIN, is_active=True).count() == 1
    assert AuditEntry.objects.filter(action="USER_LOCK").count() == 1


# ---------------------------------------------------------------------------
# Mở khóa.
# ---------------------------------------------------------------------------


def test_unlock_restores_the_state_before_locking(admin, dispatcher):
    flagged = UserFactory.create(
        username="cho.doi",
        role=Role.GATE,
        must_change_password=True,
        password=PASSWORD,
    )
    lock(admin, flagged.pk)

    response = unlock(admin, flagged.pk)

    assert response.status_code == HTTPStatus.OK
    assert (response.json()["status"], response.json()["version"]) == (
        "PENDING_PASSWORD_CHANGE",
        3,
    )
    entry = AuditEntry.objects.get(action="USER_UNLOCK")
    assert (entry.actor_id, entry.object_id, entry.reason) == (
        dispatcher.pk,
        flagged.pk,
        REASON,
    )
    assert (entry.before, entry.after) == ({"is_active": False}, {"is_active": True})
    browser = Client()
    assert login(browser, "cho.doi", PASSWORD).status_code == HTTPStatus.OK
    assert browser.get(ME_URL).json()["must_change_password"] is True


def test_unlock_does_not_revive_old_sessions(admin, gate, gate_client):
    lock(admin, gate.pk)
    unlock(admin, gate.pk)

    assert gate_client.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_unlock_ends_a_session_saved_while_the_account_was_locked(admin, gate):
    """Lần đăng nhập đã xác thực trước khi khóa commit có thể lưu phiên sau lần xóa
    phiên của khóa. Mở khóa xóa cả phiên đó, không để nó sống lại."""
    lock(admin, gate.pk)
    late = Client()
    late.force_login(gate)
    assert sessions_of(gate) == 1

    assert unlock(admin, gate.pk).status_code == HTTPStatus.OK

    assert sessions_of(gate) == 0
    assert late.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED


# ---------------------------------------------------------------------------
# Đặt lại mật khẩu.
# ---------------------------------------------------------------------------


def test_reset_returns_a_new_temporary_password_and_sets_the_flag(admin, gate):
    response = reset(admin, gate.pk)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    password = body.pop("temporary_password")
    assert body.pop("replayed") is False
    assert (body["status"], body["version"]) == ("PENDING_PASSWORD_CHANGE", 2)
    assert len(password) == passwords.TEMPORARY_PASSWORD_LENGTH
    assert set(password) <= set(passwords.TEMPORARY_PASSWORD_ALPHABET)
    gate.refresh_from_db()
    assert gate.must_change_password is True
    assert password not in gate.password
    assert gate.check_password(password)
    assert not gate.check_password(PASSWORD)


def test_reset_ends_sessions_and_the_old_password(admin, gate, gate_client):
    password = reset(admin, gate.pk).json()["temporary_password"]

    # Phiên bị xóa hẳn (trước cả khi Django tự hủy phiên vì hash mật khẩu đổi).
    assert sessions_of(gate) == 0
    assert gate_client.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED
    assert login_error(login(Client(), gate.username, PASSWORD))["message"] == (
        MISMATCH_LOGIN
    )
    browser = Client()
    assert login(browser, gate.username, password).status_code == HTTPStatus.OK
    assert browser.get(ME_URL).json()["must_change_password"] is True
    # Còn cờ: API khác bị chặn tới khi đặt mật khẩu mới.
    assert browser.get(URL).json()["code"] == "PASSWORD_CHANGE_REQUIRED"


def test_reset_writes_user_password_reset_without_any_password(admin, dispatcher, gate):
    password = reset(admin, gate.pk).json()["temporary_password"]

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_PASSWORD_RESET"
    assert (entry.actor_id, entry.object_id, entry.object_code) == (
        dispatcher.pk,
        gate.pk,
        "an.cong",
    )
    assert entry.before is None
    assert entry.after == {"must_change_password": True}
    assert entry.reason == ""
    gate.refresh_from_db()
    stored = audit_json()
    for secret in (password, gate.password, PASSWORD):
        assert secret not in stored


def test_reset_works_on_a_locked_account_and_keeps_it_locked(admin, gate):
    lock(admin, gate.pk)

    response = reset(admin, gate.pk)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "LOCKED"
    gate.refresh_from_db()
    assert (gate.is_active, gate.must_change_password) == (False, True)
    password = response.json()["temporary_password"]
    assert login_error(login(Client(), gate.username, password))["message"] == (
        LOCKED_LOGIN
    )


def test_reset_missing_account_is_404(admin):
    assert reset(admin, 999999).status_code == HTTPStatus.NOT_FOUND


def test_last_active_admin_cannot_reset_their_own_password(admin, dispatcher):
    response = reset(admin, dispatcher.pk)

    assert_error(
        response,
        HTTPStatus.CONFLICT,
        "LAST_ACTIVE_ADMIN",
        RESET_OWN_LAST_ACTIVE_ADMIN,
    )
    dispatcher.refresh_from_db()
    assert (dispatcher.version, dispatcher.must_change_password) == (1, False)
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()
    assert admin.get(ME_URL).status_code == HTTPStatus.OK


def test_last_active_admin_can_still_reset_another_account(admin, dispatcher, gate):
    """Chặn chỉ áp cho việc tự đặt lại: quản trị cuối vẫn đặt lại tài khoản khác."""
    assert reset(admin, gate.pk).status_code == HTTPStatus.OK


def test_admin_resetting_their_own_password_is_logged_out(admin, dispatcher):
    """Còn một Điều độ/Quản trị khác hoạt động thì tự đặt lại được."""
    UserFactory.create(username="quan.tri.2", role=Role.DISPATCHER_ADMIN)

    response = reset(admin, dispatcher.pk)

    assert response.status_code == HTTPStatus.OK
    assert admin.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED
    dispatcher.refresh_from_db()
    assert dispatcher.check_password(response.json()["temporary_password"])


# ---------------------------------------------------------------------------
# Gửi lại cùng key, cùng key khác body.
# ---------------------------------------------------------------------------


def test_lock_resent_with_the_same_key_returns_the_stored_response(admin, gate):
    key = uuid4()
    first = lock(admin, gate.pk, key=key)

    again = lock(admin, gate.pk, key=key)

    assert again.status_code == first.status_code == HTTPStatus.OK
    assert again.content == first.content
    assert_unchanged(gate, is_active=False, version=2)
    assert AuditEntry.objects.count() == 1


def test_unlock_resent_with_the_same_key_runs_once(admin, gate):
    lock(admin, gate.pk)
    key = uuid4()
    first = unlock(admin, gate.pk, key=key)

    again = unlock(admin, gate.pk, key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.content == first.content
    assert AuditEntry.objects.filter(action="USER_UNLOCK").count() == 1


def test_reset_resent_with_the_same_key_has_no_password_and_says_replayed(admin, gate):
    key = uuid4()
    first = reset(admin, gate.pk, key=key).json()

    again = reset(admin, gate.pk, key=key)

    assert again.status_code == HTTPStatus.OK
    body = again.json()
    assert body["temporary_password"] is None
    assert body["replayed"] is True
    assert {**body, "temporary_password": None, "replayed": None} == {
        **first,
        "temporary_password": None,
        "replayed": None,
    }
    # Không đặt lại lần hai: mật khẩu tạm của lần đầu vẫn dùng được.
    gate.refresh_from_db()
    assert gate.check_password(first["temporary_password"])
    assert gate.version == 2  # noqa: PLR2004
    assert AuditEntry.objects.count() == 1
    # CSDL không giữ mật khẩu tạm.
    record = IdempotencyRecord.objects.get()
    assert first["temporary_password"] not in json.dumps(record.response_body)


def test_same_key_with_a_different_body_is_422(admin, gate):
    key = uuid4()
    lock(admin, gate.pk, key=key)
    unlock(admin, gate.pk)

    response = lock(admin, gate.pk, reason="Lý do khác", key=key)

    assert_error(
        response,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "IDEMPOTENCY_MISMATCH",
        ERROR_MESSAGES[ErrorCode.IDEMPOTENCY_MISMATCH],
    )
    assert_unchanged(gate, is_active=True, version=3)
    assert AuditEntry.objects.count() == 2  # noqa: PLR2004


def test_same_key_on_another_account_is_a_different_key(admin, gate):
    other = UserFactory.create(role=Role.GATE)
    key = uuid4()
    lock(admin, gate.pk, key=key)

    response = lock(admin, other.pk, key=key)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["id"] == other.pk
    assert AuditEntry.objects.count() == 2  # noqa: PLR2004


def test_key_check_runs_before_every_other_check(admin, gate):
    """Cùng key nhưng body thiếu lý do: 422 IDEMPOTENCY_MISMATCH, không phải
    REASON_REQUIRED (bước giành key chạy trước mọi kiểm khác)."""
    key = uuid4()
    lock(admin, gate.pk, key=key)

    response = lock(admin, gate.pk, reason="", key=key)

    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"


@pytest.mark.django_db(transaction=True)
def test_concurrent_locks_with_the_same_key_run_once(monkeypatch):
    """Hai yêu cầu khóa cùng key chạy cùng lúc. Luồng giành được key vào hàm lõi và chờ
    luồng kia ở Barrier (timeout ngắn); luồng kia đang chờ ở INSERT nên không tới được.
    Luồng đầu commit, luồng sau nhận phản hồi đã lưu; không có idempotency thì luồng sau
    cũng vào hàm lõi và nhận 409 INVALID_TRANSITION."""
    dispatcher = UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)
    staff = UserFactory.create(username="an.cong", role=Role.GATE)
    actor = user_actor(dispatcher)
    barrier = threading.Barrier(2)
    original = accounts.normalize_reason

    def normalize_after_both_arrive(reason: str | None) -> str:
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return original(reason)

    monkeypatch.setattr(accounts, "normalize_reason", normalize_after_both_arrive)
    idem: Idempotency[services.AccountView] = Idempotency(
        request=IdempotentRequest(
            user_id=dispatcher.pk,
            route=f"{URL}/{staff.pk}/lock",
            key=uuid4(),
            request_hash="cung-noi-dung",
        ),
        body=lambda view: {"status": view.status.value, "version": view.version},
    )
    calls = [
        lambda: services.lock_account.idempotent(idem, actor, staff.pk, REASON)
        for _ in range(2)
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert errors == []
    assert sorted(reply.replayed for reply in successes) == [False, True]
    assert successes[0].body == successes[1].body == {"status": "LOCKED", "version": 2}
    staff.refresh_from_db()
    assert (staff.is_active, staff.version) == (False, 2)
    assert AuditEntry.objects.filter(action="USER_LOCK").count() == 1


# ---------------------------------------------------------------------------
# Thiếu key.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "message"),
    [(None, "Bắt buộc nhập."), ("khong-phai-uuid", "Giá trị không hợp lệ.")],
    ids=["thieu", "khong-phai-uuid"],
)
@pytest.mark.parametrize("verb", ["lock", "unlock", "reset-password"])
def test_missing_or_invalid_key_is_422_and_nothing_happens(
    admin,
    gate,
    verb,
    key,
    message,
):
    response = act(admin, gate.pk, verb, {"reason": REASON}, key=key)

    assert_error(
        response,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
        ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        {"Idempotency-Key": [message]},
    )
    assert_unchanged(gate)
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()


@pytest.mark.parametrize("verb", ["lock", "unlock", "reset-password"])
@pytest.mark.parametrize(
    "account_id",
    ["9" * 300, str(2**63), "0", "-1"],
    ids=["300-chu-so", "vuot-bigint", "khong", "am"],
)
def test_account_id_out_of_range_is_422_not_500(admin, verb, account_id):
    response = act(admin, account_id, verb, {"reason": REASON})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert list(response.json()["fields"]) == ["account_id"]
    assert not IdempotencyRecord.objects.exists()


def test_largest_account_id_is_404(admin):
    assert reset(admin, str(2**63 - 1)).status_code == HTTPStatus.NOT_FOUND


def test_same_key_with_the_id_written_differently_is_the_same_key(admin, gate):
    """Key tính theo thao tác + id đã phân tích, không theo đường dẫn thô: gửi lại với
    `000<id>` thay cho `<id>` nhận phản hồi đã lưu, không đặt lại lần hai."""
    key = uuid4()
    first = reset(admin, gate.pk, key=key).json()

    again = reset(admin, f"000{gate.pk}", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json()["replayed"] is True
    assert again.json()["temporary_password"] is None
    gate.refresh_from_db()
    assert gate.check_password(first["temporary_password"])
    assert AuditEntry.objects.count() == 1
    assert IdempotencyRecord.objects.get().route == f"reset_account_password/{gate.pk}"


def test_customer_lock_replay_and_reset_keep_the_company(admin):
    customer = UserFactory.create(username="minhlong", role=Role.CUSTOMER)
    key = uuid4()

    first = lock(admin, customer.pk, key=key)
    again = lock(admin, customer.pk, key=key)
    reset_response = reset(admin, customer.pk)

    assert first.status_code == again.status_code == HTTPStatus.OK
    assert again.content == first.content
    company = first.json()["company"]
    assert set(company) == {"name", "tax_code", "contact_person", "contact_phone"}
    assert company["tax_code"] == customer.company.tax_code
    assert reset_response.status_code == HTTPStatus.OK
    assert reset_response.json()["company"] == company
    assert reset_response.json()["status"] == "LOCKED"
    assert AuditEntry.objects.count() == 2  # noqa: PLR2004


def test_reset_clears_the_temporary_lockout_of_wrong_passwords(
    admin,
    gate,
    django_capture_on_commit_callbacks,
):
    """Quên mật khẩu: thử sai tới khi bị khóa tạm, rồi nhờ đặt lại. Đặt lại xong (sau
    commit) thì đăng nhập được ngay bằng mật khẩu tạm."""
    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT):
        login_error(login(Client(), gate.username, WRONG))
    assert login_error(login(Client(), gate.username, PASSWORD))["code"] == (
        "too_many_login_attempts"
    )

    with django_capture_on_commit_callbacks(execute=True):
        password = reset(admin, gate.pk).json()["temporary_password"]

    assert login(Client(), gate.username, password).status_code == HTTPStatus.OK


def test_key_is_accepted_in_any_uuid_spelling(admin, gate):
    key = uuid4()
    first = lock(admin, gate.pk, key=str(key))

    again = lock(admin, gate.pk, key=str(key).upper())

    assert again.content == first.content
    assert IdempotencyRecord.objects.get().key == UUID(str(key))


# ---------------------------------------------------------------------------
# Key quá 24 giờ.
# ---------------------------------------------------------------------------


def test_key_older_than_24_hours_counts_as_a_new_key(admin, gate):
    key = uuid4()
    lock(admin, gate.pk, key=key)
    unlock(admin, gate.pk)
    IdempotencyRecord.objects.filter(key=key).update(
        created_at=timezone.now() - timedelta(hours=24, minutes=1),
    )

    response = lock(admin, gate.pk, key=key)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["version"] == 4  # noqa: PLR2004
    assert AuditEntry.objects.filter(action="USER_LOCK").count() == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Lỗi nghiệp vụ.
# ---------------------------------------------------------------------------


def test_refused_request_stores_nothing_and_the_same_key_runs_again(admin, gate):
    key = uuid4()
    refused = unlock(admin, gate.pk, key=key)
    assert refused.status_code == HTTPStatus.CONFLICT
    assert not IdempotencyRecord.objects.exists()
    lock(admin, gate.pk)

    response = unlock(admin, gate.pk, key=key)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "ACTIVE"
    assert IdempotencyRecord.objects.filter(key=key).count() == 1


# ---------------------------------------------------------------------------
# Tiêu chí nghiệm thu: Cổng đang đăng nhập bị khóa, rồi mở khóa.
# ---------------------------------------------------------------------------


def test_locked_gate_is_logged_out_then_can_log_in_after_unlock(
    admin,
    gate,
    gate_client,
):
    assert lock(admin, gate.pk).status_code == HTTPStatus.OK

    assert gate_client.get(ME_URL).status_code == HTTPStatus.UNAUTHORIZED
    assert login_error(login(gate_client, gate.username, PASSWORD))["message"] == (
        LOCKED_LOGIN
    )

    assert unlock(admin, gate.pk).status_code == HTTPStatus.OK

    assert login(gate_client, gate.username, PASSWORD).status_code == HTTPStatus.OK
    assert gate_client.get(ME_URL).status_code == HTTPStatus.OK


# ---------------------------------------------------------------------------
# Hủy phiên.
# ---------------------------------------------------------------------------


def test_sessions_live_in_the_database():
    """`end_user_sessions` xóa dòng `django_session`; engine có cache sẽ còn giữ phiên
    đã xóa (AD-1: không cache server)."""
    assert settings.SESSION_ENGINE == "django.contrib.sessions.backends.db"
