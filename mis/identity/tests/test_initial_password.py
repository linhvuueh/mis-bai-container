"""I/O Matrix story 1.3: bước "Đặt mật khẩu mới" (POST /api/password/initial).

Đăng nhập thật qua allauth headless (client `browser`) để phiên có hash mật khẩu như khi
chạy thật; nhờ vậy kiểm được phiên hiện tại còn sống và phiên khác bị hủy.

Story 1.6: lưu thành công ghi đúng một bản ghi nhật ký `USER_INITIAL_PASSWORD_SET`
(tác nhân là chính người đó, trước/sau chỉ có cờ); bị từ chối (422, 403) thì không ghi.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.test import Client

from mis.audit.models import AuditEntry
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.identity import services
from mis.identity.rules import passwords
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

LOGIN_URL = "/api/_allauth/browser/v1/auth/login"
URL = "/api/password/initial"
USERNAME = "milo.quanly"
TEMPORARY = "Mat-khau-tam-2026"
NEW = "Mat-khau-moi-cua-milo"


@pytest.fixture
def account() -> User:
    return UserFactory.create(
        username=USERNAME,
        password=TEMPORARY,
        must_change_password=True,
    )


def login(client: Client, password: str = TEMPORARY):
    return client.post(
        LOGIN_URL,
        data={"username": USERNAME, "password": password},
        content_type="application/json",
    )


@pytest.fixture
def session(account) -> Client:
    client = Client()
    assert login(client).status_code == HTTPStatus.OK
    return client


def submit(client: Client, new_password: str, confirm: str | None = None):
    return client.post(
        URL,
        data={
            "new_password": new_password,
            "new_password_confirm": new_password if confirm is None else confirm,
        },
        content_type="application/json",
    )


def test_valid_password_turns_the_flag_off_and_swaps_the_password(session, account):
    response = submit(session, NEW)

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert response.content == b""
    account.refresh_from_db()
    assert account.must_change_password is False
    assert account.check_password(NEW)
    assert not account.check_password(TEMPORARY)


def test_valid_password_writes_one_entry_by_the_account_itself(session, account):
    submit(session, NEW)

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_INITIAL_PASSWORD_SET"
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        account.pk,
        USERNAME,
    )
    assert entry.on_behalf_of is None
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        account.pk,
        USERNAME,
    )
    assert entry.before == {"must_change_password": True}
    assert entry.after == {"must_change_password": False}
    assert entry.reason == ""


def test_entry_has_no_password_nor_personal_data(session, account):
    submit(session, NEW)

    account.refresh_from_db()
    stored = json.dumps(AuditEntry.objects.values().get(), default=str)
    for secret in (NEW, TEMPORARY, account.password, account.name, account.email):
        assert secret not in stored


@pytest.mark.parametrize(
    ("new_password", "confirm"),
    [(NEW, NEW + "x"), ("Ngan-9", "Ngan-9"), (TEMPORARY, TEMPORARY)],
    ids=["khong-khop", "qua-ngan", "trung-mat-khau-tam"],
)
def test_refused_password_writes_no_entry(session, new_password, confirm):
    response = submit(session, new_password, confirm)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert not AuditEntry.objects.exists()


def test_permission_denied_writes_no_entry(session):
    submit(session, NEW)

    again = submit(session, "Mat-khau-khac-nua-1")

    assert again.status_code == HTTPStatus.FORBIDDEN
    assert AuditEntry.objects.count() == 1


def test_temporary_password_no_longer_logs_in_but_the_new_one_does(session):
    submit(session, NEW)

    assert login(Client(), TEMPORARY).status_code == HTTPStatus.BAD_REQUEST
    assert login(Client(), NEW).status_code == HTTPStatus.OK


def test_current_session_survives_and_other_sessions_are_ended(session, account):
    other = Client()
    assert login(other).status_code == HTTPStatus.OK

    submit(session, NEW)

    me = session.get("/api/me")
    assert me.status_code == HTTPStatus.OK
    assert me.json()["must_change_password"] is False
    # Phiên này gọi được API khác (không còn bị chặn theo cờ).
    assert session.get("/api/x").status_code == HTTPStatus.NOT_FOUND

    other_me = other.get("/api/me")
    assert other_me.status_code == HTTPStatus.UNAUTHORIZED
    assert other_me.json()["code"] == "NOT_AUTHENTICATED"


@pytest.mark.parametrize(
    ("new_password", "confirm", "fields"),
    [
        (
            NEW,
            NEW + "x",
            {"new_password_confirm": [passwords.CONFIRM_MISMATCH]},
        ),
        (
            "Ngan-9",
            "Ngan-9",
            {"new_password": ["Mật khẩu mới cần ít nhất 10 ký tự."]},
        ),
        (
            TEMPORARY,
            TEMPORARY,
            {"new_password": [passwords.SAME_AS_TEMPORARY]},
        ),
    ],
    ids=["khong-khop", "qua-ngan", "trung-mat-khau-tam"],
)
def test_invalid_password_is_422_with_errors_under_the_right_field(
    session,
    account,
    new_password,
    confirm,
    fields,
):
    response = submit(session, new_password, confirm)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }
    account.refresh_from_db()
    assert account.must_change_password is True
    assert account.check_password(TEMPORARY)


def test_all_errors_are_reported_together(session):
    response = submit(session, "", "khac")

    assert response.json()["fields"] == {
        "new_password": ["Mật khẩu mới cần ít nhất 10 ký tự."],
        "new_password_confirm": [passwords.CONFIRM_MISMATCH],
    }


def test_min_length_comes_from_settings(session, settings):
    settings.PASSWORD_MIN_LENGTH = 30

    response = submit(session, NEW)

    assert response.json()["fields"] == {
        "new_password": ["Mật khẩu mới cần ít nhất 30 ký tự."],
    }


def test_missing_field_is_422_validation_error(session):
    response = session.post(
        URL,
        data={"new_password": NEW},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == {"new_password_confirm": ["Bắt buộc nhập."]}


def test_without_the_flag_the_endpoint_is_permission_denied(session):
    assert submit(session, NEW).status_code == HTTPStatus.NO_CONTENT

    again = submit(session, "Mat-khau-khac-nua-1")

    assert again.status_code == HTTPStatus.FORBIDDEN
    assert again.json() == {
        "code": "PERMISSION_DENIED",
        "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
        "fields": {},
    }


def test_account_that_never_had_the_flag_is_permission_denied():
    UserFactory.create(username=USERNAME, password=TEMPORARY)
    client = Client()
    login(client)

    response = submit(client, NEW)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


def test_anonymous_is_401(client):
    response = submit(client, NEW)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


def test_endpoint_needs_csrf_token(account):
    browser = Client(enforce_csrf_checks=True)
    browser.get("/api/_allauth/browser/v1/auth/session")
    logged_in = browser.post(
        LOGIN_URL,
        data={"username": USERNAME, "password": TEMPORARY},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )
    assert logged_in.status_code == HTTPStatus.OK

    without_header = submit(browser, NEW)
    with_header = browser.post(
        URL,
        data={"new_password": NEW, "new_password_confirm": NEW},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )

    assert without_header.status_code == HTTPStatus.FORBIDDEN
    assert with_header.status_code == HTTPStatus.NO_CONTENT


def test_operation_id():
    from config.api import api  # noqa: PLC0415

    schema = api.get_openapi_schema()

    assert schema["paths"]["/api/password/initial"]["post"]["operationId"] == (
        "set_initial_password"
    )


def test_service_refuses_without_writing(account):
    actor = Actor(kind=ActorKind.USER, id=account.pk)

    with pytest.raises(DomainError) as excinfo:
        services.set_initial_password(actor, "ngan", "ngan")

    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    account.refresh_from_db()
    assert account.must_change_password is True
    assert account.check_password(TEMPORARY)


class TestRules:
    """Luật thuần (rules/passwords.py)."""

    def test_valid(self):
        assert (
            passwords.check_new_password(
                "a" * 10,
                "a" * 10,
                min_length=10,
                same_as_temporary=False,
            )
            == {}
        )

    def test_length_counts_characters_not_bytes(self):
        # 10 chữ có dấu: 10 ký tự dù hơn 10 byte UTF-8.
        word = "ấấấấấấấấấấ"
        assert (
            passwords.check_new_password(
                word,
                word,
                min_length=10,
                same_as_temporary=False,
            )
            == {}
        )
        assert passwords.NEW_PASSWORD in passwords.check_new_password(
            word[:-1],
            word[:-1],
            min_length=10,
            same_as_temporary=False,
        )

    def test_short_and_same_as_temporary_both_listed(self):
        assert passwords.check_new_password(
            "ngan",
            "ngan",
            min_length=10,
            same_as_temporary=True,
        ) == {
            "new_password": [
                "Mật khẩu mới cần ít nhất 10 ký tự.",
                passwords.SAME_AS_TEMPORARY,
            ],
        }
