"""I/O Matrix story 1.5, các dòng backend: hết phiên vì không hoạt động (AD-17, NFR-07).

- Quá hạn: request đầu tiên trả 401 SESSION_EXPIRED và phiên bị hủy ở máy chủ; request
  sau là chưa đăng nhập (NOT_AUTHENTICATED).
- Chưa đăng nhập: 401 NOT_AUTHENTICATED như cũ.
- Poll (`X-MIS-Poll: 1`, kể cả allauth `auth/session`) không gia hạn: phiên vẫn hết hạn,
  response poll không có Set-Cookie phiên.
- Request thường dời mốc hoạt động, `expires_at` dời theo; POST /api/session/extend cũng
  vậy; GET /api/session không bao giờ gia hạn.

Chạy qua chuỗi middleware thật (Client của Django) với SESSION_IDLE_TIMEOUT_SECONDS nhỏ.
Đồng hồ của Django (`timezone.now`) được thay bằng đồng hồ của test để bước qua thời hạn
mà không phải chờ; riêng `test_real_clock_*` chờ thật với thời hạn 1 giây.
"""

from __future__ import annotations

import time
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.contrib.sessions.models import Session
from django.test import Client
from django.test import RequestFactory
from django.utils import timezone

from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.middleware import is_poll_request
from mis.common.roles import Role
from mis.common.services import SESSION_ACTIVITY_KEY
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from django.http import HttpResponseBase

pytestmark = pytest.mark.django_db

TIMEOUT = 60
POLL = {"X-MIS-Poll": "1"}
ALLAUTH_SESSION = "/api/_allauth/browser/v1/auth/session"
PASSWORD = "Mat-khau-tam-123"  # noqa: S105


def error(code: ErrorCode) -> dict:
    return {"code": code.value, "message": ERROR_MESSAGES[code], "fields": {}}


class Clock:
    """Đồng hồ của test: đứng yên cho tới khi `advance`. Mốc làm tròn giây để so khớp
    chính xác với giờ đọc lại từ JSON."""

    def __init__(self) -> None:
        self.now = timezone.now().replace(microsecond=0)
        self.start = self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def at(self, seconds: float) -> datetime:
        """Giờ cách lúc bắt đầu `seconds` giây."""
        return self.start + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def short_timeout(settings) -> None:
    settings.SESSION_IDLE_TIMEOUT_SECONDS = TIMEOUT


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    return clock


@pytest.fixture
def logged_in(clock: Clock) -> Client:
    """Đăng nhập lúc `clock.start`: mốc hoạt động được ghi ngay lúc đăng nhập."""
    client = Client()
    client.force_login(UserFactory.create(role=Role.GATE))
    return client


def activity(client: Client) -> float | None:
    """Mốc hoạt động đang lưu trong phiên (đọc lại từ CSDL)."""
    return client.session.get(SESSION_ACTIVITY_KEY)


def sets_session_cookie(response: HttpResponseBase) -> bool:
    return "sessionid" in response.cookies


def body_times(response: HttpResponseBase) -> tuple[datetime, datetime]:
    body = response.json()
    assert set(body) == {"expires_at", "server_now"}
    return (
        datetime.fromisoformat(body["expires_at"]),
        datetime.fromisoformat(body["server_now"]),
    )


# ------------------------------------------------------------------------------------
# Quá hạn và chưa đăng nhập.
# ------------------------------------------------------------------------------------


def test_login_through_allauth_records_activity(clock: Clock):
    UserFactory.create(username="miko.gate", password=PASSWORD, role=Role.GATE)
    client = Client()

    response = client.post(
        "/api/_allauth/browser/v1/auth/login",
        data={"username": "miko.gate", "password": PASSWORD},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.OK
    assert activity(client) == clock.start.timestamp()


def test_expired_session_is_session_expired_once_then_not_authenticated(
    logged_in: Client,
    clock: Clock,
):
    session_key = logged_in.session.session_key
    clock.advance(TIMEOUT - 1)
    # Còn một giây: vẫn đăng nhập (request poll để không dời mốc).
    assert logged_in.get("/api/me", headers=POLL).status_code == HTTPStatus.OK

    clock.advance(1)
    expired = logged_in.get("/api/me")

    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json() == error(ErrorCode.SESSION_EXPIRED)
    # Phiên đã bị hủy ở máy chủ, cookie phiên bị xóa.
    assert not Session.objects.filter(session_key=session_key).exists()
    assert expired.cookies["sessionid"].value == ""

    again = logged_in.get("/api/me")
    assert again.status_code == HTTPStatus.UNAUTHORIZED
    assert again.json() == error(ErrorCode.NOT_AUTHENTICATED)


def test_get_session_after_expiry_is_session_expired(logged_in: Client, clock: Clock):
    clock.advance(TIMEOUT + 5)

    expired = logged_in.get("/api/session", headers=POLL)
    again = logged_in.get("/api/session", headers=POLL)

    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json() == error(ErrorCode.SESSION_EXPIRED)
    assert again.json() == error(ErrorCode.NOT_AUTHENTICATED)


def test_expiry_noticed_by_allauth_ends_the_session_too(
    logged_in: Client,
    clock: Clock,
):
    clock.advance(TIMEOUT)

    allauth = logged_in.get(ALLAUTH_SESSION)

    # allauth trả 401 theo dạng của nó: đã là người chưa đăng nhập.
    assert allauth.status_code == HTTPStatus.UNAUTHORIZED
    assert allauth.json()["meta"]["is_authenticated"] is False
    assert logged_in.get("/api/me").json() == error(ErrorCode.NOT_AUTHENTICATED)


def test_public_operation_still_answers_on_the_expiring_request(
    logged_in: Client,
    clock: Clock,
):
    """Dòng công khai (/api/meta) không đòi đăng nhập nên vẫn trả 200; phiên vẫn bị
    hủy."""
    clock.advance(TIMEOUT)

    assert logged_in.get("/api/meta").status_code == HTTPStatus.OK
    assert logged_in.get("/api/me").json() == error(ErrorCode.NOT_AUTHENTICATED)


def test_expired_session_with_password_flag_is_session_expired(clock: Clock):
    """Tài khoản còn cờ đổi mật khẩu: phiên quá hạn vẫn là hết phiên."""
    client = Client()
    client.force_login(UserFactory.create(must_change_password=True))
    clock.advance(TIMEOUT)

    response = client.post("/api/session/extend")

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == error(ErrorCode.SESSION_EXPIRED)


@pytest.mark.parametrize("headers", [{}, POLL])
@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/me"), ("get", "/api/session"), ("post", "/api/session/extend")],
)
def test_anonymous_is_not_authenticated(client: Client, method, path, headers):
    response = getattr(client, method)(path, headers=headers)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == error(ErrorCode.NOT_AUTHENTICATED)


# ------------------------------------------------------------------------------------
# Poll không gia hạn; request thường và gia hạn dời mốc.
# ------------------------------------------------------------------------------------


def test_polls_never_extend_so_the_session_still_expires(
    logged_in: Client,
    clock: Clock,
):
    start = clock.start.timestamp()

    for _ in range(3):
        clock.advance(TIMEOUT / 4)
        polls = [
            logged_in.get("/api/me", headers=POLL),
            logged_in.get(ALLAUTH_SESSION, headers=POLL),
            # Xem hạn phiên luôn là poll, kể cả khi không gửi header.
            logged_in.get("/api/session"),
        ]
        for response in polls:
            assert response.status_code == HTTPStatus.OK
            assert not sets_session_cookie(response)
        assert polls[1].json()["meta"]["is_authenticated"] is True
        assert activity(logged_in) == start

    clock.advance(TIMEOUT / 4)
    expired = logged_in.get("/api/me", headers=POLL)

    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json() == error(ErrorCode.SESSION_EXPIRED)


def test_get_session_returns_expiry_without_extending(logged_in: Client, clock: Clock):
    clock.advance(10)

    for headers in ({}, POLL):
        response = logged_in.get("/api/session", headers=headers)

        assert response.status_code == HTTPStatus.OK
        assert body_times(response) == (clock.at(TIMEOUT), clock.at(10))
        assert not sets_session_cookie(response)
    assert activity(logged_in) == clock.start.timestamp()


def test_regular_request_moves_activity_and_expiry(logged_in: Client, clock: Clock):
    clock.advance(40)
    me = logged_in.get("/api/me")

    assert me.status_code == HTTPStatus.OK
    # Phiên được lưu, cookie gửi lại (gia hạn).
    assert sets_session_cookie(me)
    assert activity(logged_in) == clock.at(40).timestamp()
    expires_at, _ = body_times(logged_in.get("/api/session", headers=POLL))
    assert expires_at == clock.at(40 + TIMEOUT)

    # Đã qua thời hạn tính từ lúc đăng nhập, nhưng chưa qua thời hạn tính từ mốc mới.
    clock.advance(40)
    assert logged_in.get("/api/me", headers=POLL).status_code == HTTPStatus.OK


def test_regular_allauth_request_moves_activity_too(logged_in: Client, clock: Clock):
    clock.advance(30)

    response = logged_in.get(ALLAUTH_SESSION)

    assert response.status_code == HTTPStatus.OK
    assert activity(logged_in) == clock.at(30).timestamp()


@pytest.mark.parametrize("headers", [{}, POLL], ids=["thuong", "co-header-poll"])
def test_extend_records_activity_and_returns_the_new_expiry(
    logged_in: Client,
    clock: Clock,
    headers,
):
    """Gia hạn không bao giờ là poll, kể cả khi lỡ gửi header poll."""
    clock.advance(50)

    response = logged_in.post("/api/session/extend", headers=headers)

    assert response.status_code == HTTPStatus.OK
    assert body_times(response) == (clock.at(50 + TIMEOUT), clock.at(50))
    assert sets_session_cookie(response)
    assert activity(logged_in) == clock.at(50).timestamp()


def test_real_clock_polls_let_the_session_expire(settings):
    """Đồng hồ thật, thời hạn 3 giây: chỉ có poll thì phiên vẫn hết. Mỗi lần gọi cách
    mốc thời hạn ít nhất 1 giây để CI chậm không làm lệch kết quả."""
    settings.SESSION_IDLE_TIMEOUT_SECONDS = 3
    client = Client()
    client.force_login(UserFactory.create())

    first = client.get("/api/me", headers=POLL)
    time.sleep(1)
    second = client.get("/api/me", headers=POLL)
    time.sleep(3)
    expired = client.get("/api/me", headers=POLL)

    assert first.status_code == HTTPStatus.OK
    assert second.status_code == HTTPStatus.OK
    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json() == error(ErrorCode.SESSION_EXPIRED)


# ------------------------------------------------------------------------------------
# Phiên chưa có mốc (tạo trước story 1.5).
# ------------------------------------------------------------------------------------


def drop_activity(client: Client) -> None:
    """Bỏ mốc hoạt động khỏi phiên đã lưu, như phiên tạo trước middleware phiên."""
    session = client.session
    del session[SESSION_ACTIVITY_KEY]
    session.save()


@pytest.mark.parametrize(
    ("path", "headers"),
    [("/api/me", POLL), ("/api/session", {})],
    ids=["poll", "get-session"],
)
def test_poll_on_a_session_without_mark_records_it_once_then_expires(
    logged_in: Client,
    clock: Clock,
    path,
    headers,
):
    drop_activity(logged_in)
    clock.advance(TIMEOUT + 100)

    # Chưa có mốc: chưa hết hạn; mốc được ghi ngay (lần lưu phiên duy nhất của poll).
    first = logged_in.get(path, headers=headers)
    assert first.status_code == HTTPStatus.OK
    assert activity(logged_in) == clock.at(TIMEOUT + 100).timestamp()

    # Từ đó poll không dời mốc nữa, và phiên hết hạn tính từ mốc vừa ghi.
    clock.advance(TIMEOUT - 1)
    still = logged_in.get(path, headers=headers)
    assert still.status_code == HTTPStatus.OK
    assert not sets_session_cookie(still)
    clock.advance(1)
    expired = logged_in.get(path, headers=headers)
    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json() == error(ErrorCode.SESSION_EXPIRED)


def test_regular_request_on_a_session_without_mark_records_it(
    logged_in: Client,
    clock: Clock,
):
    drop_activity(logged_in)
    clock.advance(20)

    response = logged_in.get("/api/me")

    assert response.status_code == HTTPStatus.OK
    assert sets_session_cookie(response)
    assert activity(logged_in) == clock.at(20).timestamp()


# ------------------------------------------------------------------------------------
# Cấu hình middleware.
# ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "headers", "poll"),
    [
        ("get", "/api/me", POLL, True),
        ("get", "/api/me", {}, False),
        ("get", "/api/me", {"X-MIS-Poll": "0"}, False),
        ("get", "/api/me", {"X-MIS-Poll": "true"}, False),
        ("get", ALLAUTH_SESSION, POLL, True),
        ("get", "/api/session", {}, True),
        ("post", "/api/session/extend", POLL, False),
        ("post", "/api/gate/lane", POLL, False),
    ],
)
def test_is_poll_request(method, path, headers, poll):
    request = getattr(RequestFactory(), method)(path, headers=headers)

    assert is_poll_request(request) is poll


def test_session_middleware_sits_between_authentication_and_password_flag(settings):
    middleware = settings.MIDDLEWARE
    ours = middleware.index("mis.common.middleware.SessionActivityMiddleware")

    assert ours > middleware.index(
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    )
    assert ours < middleware.index(
        "mis.common.middleware.PasswordChangeRequiredMiddleware",
    )


def test_anonymous_request_does_not_touch_the_session(client: Client):
    """Không có cookie phiên thì middleware không nạp phiên (không thêm
    `Vary: Cookie`)."""
    response = client.get("/api/meta")

    assert response.status_code == HTTPStatus.OK
    assert "Cookie" not in response.get("Vary", "")
