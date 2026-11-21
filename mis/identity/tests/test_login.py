"""I/O Matrix story 1.2: đăng nhập, khóa tạm, đăng xuất qua allauth headless (browser).

Lịch sử lần sai nằm trong DatabaseCache cùng CSDL test, nên mỗi test bắt đầu sạch
(transaction của test được hoàn tác).
"""

from __future__ import annotations

import re
import time
from http import HTTPStatus

import pytest
from allauth.core.internal import ratelimit as allauth_ratelimit
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.test import RequestFactory

from mis.common.roles import Role
from mis.identity.adapters import login_lock_minutes
from mis.identity.models import User
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

BASE = "/api/_allauth/browser/v1"
SESSION_URL = f"{BASE}/auth/session"
LOGIN_URL = f"{BASE}/auth/login"
SIGNUP_URL = f"{BASE}/auth/signup"

USERNAME = "miko.gate"
PASSWORD = "Mat-khau-dung-1"  # noqa: S105
WRONG = "Mat-khau-sai-1"
MISMATCH_MESSAGE = "Tên đăng nhập hoặc mật khẩu không đúng."
LOCKED_MESSAGE = re.compile(
    r"^Tài khoản tạm khóa\. Thử lại sau (\d+) phút hoặc liên hệ Điều độ/Quản trị\.$",
)
LOCK_WINDOW_MINUTES = 5


@pytest.fixture
def account() -> User:
    return UserFactory.create(
        username=USERNAME,
        password=PASSWORD,
        name="Nguyễn Văn Miko",
        role=Role.GATE,
    )


def login(client: Client, username: str, password: str, **extra):
    return client.post(
        LOGIN_URL,
        data={"username": username, "password": password},
        content_type="application/json",
        **extra,
    )


def only_error(response) -> dict:
    errors = response.json()["errors"]
    assert len(errors) == 1, errors
    return errors[0]


def locked_minutes(response) -> int:
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = only_error(response)
    assert error["code"] == "too_many_login_attempts"
    match = LOCKED_MESSAGE.match(error["message"])
    assert match, error["message"]
    return int(match.group(1))


def test_login_returns_user_with_role_and_display_name(client, account):
    response = login(client, USERNAME, PASSWORD)

    assert response.status_code == HTTPStatus.OK
    user = response.json()["data"]["user"]
    assert user["username"] == USERNAME
    assert user["display"] == "Nguyễn Văn Miko"
    assert user["role"] == "GATE"
    assert user["role_label"] == "GATE"

    session = client.get(SESSION_URL)
    assert session.status_code == HTTPStatus.OK
    assert session.json()["meta"]["is_authenticated"] is True


def test_display_falls_back_to_username(client):
    UserFactory.create(username="quantri", password=PASSWORD, name="")

    user = login(client, "quantri", PASSWORD).json()["data"]["user"]

    assert user["display"] == "quantri"
    assert user["role_label"] == "Điều độ/Quản trị"


def test_session_cookie_is_httponly_and_csrf_cookie_is_readable(client, account):
    login(client, USERNAME, PASSWORD)

    assert client.cookies["sessionid"]["httponly"]
    assert "csrftoken" in client.cookies
    assert not client.cookies["csrftoken"]["httponly"]


def test_anonymous_session_request_sets_csrf_cookie_for_the_spa():
    """SPA gọi GET session trước, lấy csrftoken rồi mới POST đăng nhập."""
    browser = Client(enforce_csrf_checks=True)

    response = browser.get(SESSION_URL)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["meta"]["is_authenticated"] is False
    assert "csrftoken" in response.cookies


def test_login_needs_csrf_header(account):
    browser = Client(enforce_csrf_checks=True)
    browser.get(SESSION_URL)

    without_header = login(browser, USERNAME, PASSWORD)
    with_header = login(
        browser,
        USERNAME,
        PASSWORD,
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )

    assert without_header.status_code == HTTPStatus.FORBIDDEN
    assert with_header.status_code == HTTPStatus.OK


def test_wrong_password_and_unknown_username_look_the_same(client, account):
    wrong_password = login(client, USERNAME, WRONG)
    unknown_user = login(client, "khong-co-tai-khoan", WRONG)

    assert wrong_password.status_code == HTTPStatus.BAD_REQUEST
    assert unknown_user.status_code == HTTPStatus.BAD_REQUEST
    assert only_error(wrong_password) == only_error(unknown_user)
    assert only_error(wrong_password)["code"] == "username_password_mismatch"
    assert only_error(wrong_password)["message"] == MISMATCH_MESSAGE
    assert client.get(SESSION_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_sixth_attempt_after_five_failures_is_locked_even_with_right_password(
    client,
    account,
    settings,
):
    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT):
        assert only_error(login(client, USERNAME, WRONG))["code"] == (
            "username_password_mismatch"
        )

    response = login(client, USERNAME, PASSWORD)

    # Các lần sai vừa xảy ra liền nhau: còn gần trọn cửa sổ 5 phút, làm tròn lên là 5.
    assert locked_minutes(response) == LOCK_WINDOW_MINUTES
    assert "sessionid" not in response.cookies
    assert client.get(SESSION_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_lock_is_per_username(client, account, settings):
    for _ in range(settings.MIS_LOGIN_FAILED_LIMIT):
        login(client, "ai-do-khac", WRONG)

    assert locked_minutes(login(client, "ai-do-khac", WRONG)) >= 1
    assert login(client, USERNAME, PASSWORD).status_code == HTTPStatus.OK


def test_lock_minutes_round_up_and_never_show_zero():
    request = RequestFactory().post(LOGIN_URL, REMOTE_ADDR="192.0.2.10")
    key = "testserver:miko.gate"
    now = time.time()
    rate = next(
        r
        for r in allauth_ratelimit.get_rates(
            app="allauth.account",
            action="login_failed",
        )
        if r.per == "key"
    )
    cache_key = allauth_ratelimit.get_cache_key(
        request,
        app="allauth.account",
        action="login_failed",
        rate=rate,
        key=key,
    )
    # Mới nhất đứng đầu, như allauth lưu. Lần cũ nhất còn 20 giây là hết hạn.
    history = [now - 10, now - 100, now - 200, now - 250, now - 280]
    cache.set(cache_key, history, rate.duration)

    assert login_lock_minutes(request, key, now=now) == 1
    assert login_lock_minutes(request, key, now=now - 100) == 2  # noqa: PLR2004
    assert login_lock_minutes(request, "testserver:khac", now=now) == 1


def test_signup_is_closed(client):
    response = client.post(
        SIGNUP_URL,
        data={
            "username": "tu-dang-ky",
            "email": "a@example.com",
            "password": "Mat-khau-dai-123",
        },
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not User.objects.filter(username="tu-dang-ky").exists()


def test_logout_destroys_the_session(client, account):
    login(client, USERNAME, PASSWORD)

    response = client.delete(SESSION_URL)

    # allauth trả 401 khi đã đăng xuất: đó là hành vi bình thường.
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["meta"]["is_authenticated"] is False
    assert client.get(SESSION_URL).status_code == HTTPStatus.UNAUTHORIZED


def test_ip_counter_follows_x_forwarded_for_behind_one_trusted_proxy(
    client,
    account,
    settings,
):
    settings.ALLAUTH_TRUSTED_PROXY_COUNT = 1
    attacker = {"HTTP_X_FORWARDED_FOR": "198.51.100.7"}
    other = {"HTTP_X_FORWARDED_FOR": "198.51.100.8"}
    # Mỗi lần một tên khác để chỉ chạm mức 10 lần mỗi phút theo IP.
    for i in range(10):
        login(client, f"do-mat-khau-{i}", WRONG, **attacker)

    assert locked_minutes(login(client, USERNAME, PASSWORD, **attacker)) >= 1
    assert login(client, USERNAME, PASSWORD, **other).status_code == HTTPStatus.OK


def test_x_forwarded_for_is_ignored_without_trusted_proxy(client, account, settings):
    settings.ALLAUTH_TRUSTED_PROXY_COUNT = 0
    for i in range(10):
        login(client, f"do-mat-khau-{i}", WRONG, HTTP_X_FORWARDED_FOR=f"203.0.113.{i}")

    spoofed = login(client, USERNAME, PASSWORD, HTTP_X_FORWARDED_FOR="203.0.113.99")

    assert locked_minutes(spoofed) >= 1


@pytest.mark.parametrize("client_type", ["browser", "app"])
@pytest.mark.parametrize("route", ["request", "reset"])
def test_password_recovery_by_email_is_not_available(
    client,
    account,
    client_type,
    route,
):
    """Không khôi phục mật khẩu qua email: hai route của allauth headless trả 404."""
    response = client.post(
        f"/api/_allauth/{client_type}/v1/auth/password/{route}",
        data={"email": "miko@example.com", "key": "x", "password": "Mat-khau-moi-1"},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert mail.outbox == []
