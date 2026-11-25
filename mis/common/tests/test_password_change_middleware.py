"""I/O Matrix story 1.3: cờ bắt đổi mật khẩu chặn API ngoài danh sách cho phép (AD-17).

Chạy qua cả chuỗi middleware thật (Client của Django), với tài khoản có và không có cờ.
Test được import `identity` (import-linter bỏ qua tests/), middleware thì không.
"""

from __future__ import annotations

from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.http import HttpResponse
from django.test import Client
from django.test import RequestFactory

from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.middleware import PasswordChangeRequiredMiddleware
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

ALLAUTH = "/api/_allauth/browser/v1"
PASSWORD = "Mat-khau-tam-123"  # noqa: S105
BLOCKED_BODY = {
    "code": "PASSWORD_CHANGE_REQUIRED",
    "message": ERROR_MESSAGES[ErrorCode.PASSWORD_CHANGE_REQUIRED],
    "fields": {},
}


FLAGGED_USERNAME = "milo.quanly"


def login(client: Client, username: str):
    return client.post(
        f"{ALLAUTH}/auth/login",
        data={"username": username, "password": PASSWORD},
        content_type="application/json",
    )


def logged_in_client(*, must_change_password: bool) -> Client:
    user = UserFactory.create(
        username=FLAGGED_USERNAME if must_change_password else "miko.gate",
        password=PASSWORD,
        must_change_password=must_change_password,
    )
    client = Client()
    assert login(client, user.username).status_code == HTTPStatus.OK
    return client


@pytest.fixture
def flagged() -> Client:
    return logged_in_client(must_change_password=True)


@pytest.fixture
def unflagged() -> Client:
    return logged_in_client(must_change_password=False)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/x"),
        ("post", "/api/x"),
        # API có thật nhưng không thuộc danh sách, kể cả sai phương thức.
        ("post", "/api/me"),
        ("get", "/api/password/initial"),
        ("get", "/api/docs"),
        ("get", "/api/openapi.json"),
        # Đổi mật khẩu của allauth đòi mật khẩu hiện tại; bước của MIS thay nó.
        ("post", f"{ALLAUTH}/auth/password/change"),
        ("get", f"{ALLAUTH}/account/email"),
        ("get", f"{ALLAUTH}/config"),
    ],
)
def test_flagged_session_is_blocked_outside_the_allowlist(flagged, method, path):
    response = getattr(flagged, method)(path, content_type="application/json")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == BLOCKED_BODY


def test_flagged_session_can_read_me_and_meta(flagged):
    me = flagged.get("/api/me")
    meta = flagged.get("/api/meta")

    assert me.status_code == HTTPStatus.OK
    assert me.json()["must_change_password"] is True
    assert meta.status_code == HTTPStatus.OK


def test_flagged_session_can_read_health(flagged):
    """GET /api/health (story 2.10) gọi được khi còn cờ: 503 là của health (chưa có
    heartbeat), không phải 403 của middleware."""
    response = flagged.get("/api/health")

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json()["status"] == "STALE"


def test_flagged_session_reaches_the_initial_password_endpoint(flagged):
    response = flagged.post(
        "/api/password/initial",
        data={"new_password": "ngan", "new_password_confirm": "ngan"},
        content_type="application/json",
    )

    # Tới được endpoint: lỗi là của luật mật khẩu, không phải của middleware.
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/session"), ("post", "/api/session/extend")],
)
def test_flagged_session_can_track_and_extend_the_session(flagged, method, path):
    """Theo dõi và gia hạn phiên (story 1.5) vẫn gọi được khi còn cờ."""
    response = getattr(flagged, method)(path, content_type="application/json")

    assert response.status_code == HTTPStatus.OK
    assert set(response.json()) == {"expires_at", "server_now"}


def test_flagged_session_can_view_session_and_log_out_through_allauth(flagged):
    session = flagged.get(f"{ALLAUTH}/auth/session")
    assert session.status_code == HTTPStatus.OK
    assert session.json()["meta"]["is_authenticated"] is True

    logout = flagged.delete(f"{ALLAUTH}/auth/session")

    # allauth trả 401 sau khi đã hủy phiên: đăng xuất thành công.
    assert logout.status_code == HTTPStatus.UNAUTHORIZED
    assert flagged.get("/api/me").json()["code"] == "NOT_AUTHENTICATED"


def test_flagged_session_can_post_login_again(flagged):
    response = login(flagged, FLAGGED_USERNAME)

    # allauth trả 409 khi đã đăng nhập; SPA dùng luôn phiên đó (src/lib/auth.ts).
    assert response.status_code == HTTPStatus.CONFLICT


def test_unflagged_session_is_not_blocked(unflagged):
    assert unflagged.get("/api/x").status_code == HTTPStatus.NOT_FOUND
    assert unflagged.get("/api/me").status_code == HTTPStatus.OK


def test_anonymous_request_is_not_blocked(client):
    assert client.get("/api/x").status_code == HTTPStatus.NOT_FOUND
    assert client.get("/api/me").json()["code"] == "NOT_AUTHENTICATED"


def test_paths_outside_api_are_not_blocked(flagged):
    # Admin của Django tự xử lý quyền (chuyển tới trang đăng nhập admin).
    assert flagged.get("/admin/").status_code == HTTPStatus.FOUND


def test_middleware_reads_the_flag_without_importing_identity():
    """Middleware chỉ đọc `must_change_password` bằng getattr: user nào không có thuộc
    tính đó (AnonymousUser, user giả) thì không bị chặn."""
    middleware = PasswordChangeRequiredMiddleware(lambda request: HttpResponse("qua"))
    factory = RequestFactory()

    def call(user):
        request = factory.get("/api/x")
        request.user = user
        return middleware(request)

    blocked = call(SimpleNamespace(is_authenticated=True, must_change_password=True))
    assert blocked.status_code == HTTPStatus.FORBIDDEN
    assert call(SimpleNamespace(is_authenticated=True)).content == b"qua"
    assert (
        call(
            SimpleNamespace(is_authenticated=False, must_change_password=True),
        ).content
        == b"qua"
    )


def test_middleware_is_installed_after_authentication(settings):
    middleware = settings.MIDDLEWARE
    ours = middleware.index("mis.common.middleware.PasswordChangeRequiredMiddleware")

    assert ours > middleware.index(
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    )
