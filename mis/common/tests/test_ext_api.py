"""I/O Matrix story 7.1 phần A: API ngoài `/api/ext/v1` (xác thực bằng API key).

- Gọi API thật qua `django.test.Client` (chuỗi middleware thật): thiếu key, key sai,
  key đã thu hồi là 401; key khác phạm vi là 403; đúng phạm vi là 200; vượt tần suất là
  429 kèm `retry_after_s` và header Retry-After.
- OpenAPI ngoài: mỗi operation có đúng một phạm vi.
- NinjaAPI ngoài tạm: router thường, `auth=` riêng, operation khai thẳng là ConfigError.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.utils import timezone
from ninja import NinjaAPI
from ninja import Router
from ninja.errors import ConfigError
from ninja.security import SessionAuth

from config.api_ext import ext_api
from mis.common import ext
from mis.common.actors import ActorKind
from mis.common.actors import api_key_actor
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.errors import register_error_handlers
from mis.common.ext import EXT_SCOPES
from mis.common.ext import SCOPE_EXTRA_KEY
from mis.common.ext import ApiKeyAuth
from mis.common.ext import ResolvedApiKey
from mis.common.ext import ext_router
from mis.common.ext import rate_window
from mis.common.ext import register_ext_scopes
from mis.common.roles import Role
from mis.common.scopes import ExtScope
from mis.common.services import SESSION_ACTIVITY_KEY
from mis.identity import services as identity_services
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

BASE = "/api/ext/v1"
NOT_AUTHENTICATED_BODY = {
    "code": "NOT_AUTHENTICATED",
    "message": ERROR_MESSAGES[ErrorCode.NOT_AUTHENTICATED],
    "fields": {},
}
# Giờ cố định cho bộ đếm tần suất (giữa một cửa sổ 1 giây): cả loạt request rơi vào
# cùng một cửa sổ, còn 0,75 giây thì làm tròn lên 1.
FIXED_NOW = 1_800_000_000.25


@pytest.fixture
def actor():
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


def issue_key(actor, scope: str) -> str:
    return identity_services.issue_api_key(actor, scope).key


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def ping(scope: str, headers: dict[str, str] | None = None, client=None):
    return (client or Client()).get(f"{BASE}/{scope}/ping", headers=headers or {})


@pytest.fixture
def fixed_clock(monkeypatch):
    """Đồng hồ của bộ đếm tần suất đứng yên (chỉ trong `mis.common.ext`)."""
    monkeypatch.setattr(ext, "time", SimpleNamespace(time=lambda: FIXED_NOW))


# ---------------------------------------------------------------------------
# 401: thiếu key, header sai, key sai, key đã thu hồi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": ""},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer khong-phai-key"},
        {"X-Api-Key": "mis_" + "a" * 43},
    ],
    ids=[
        "khong-header",
        "rong",
        "basic",
        "bearer-rong",
        "sai-dinh-dang",
        "header-khac",
    ],
)
def test_missing_or_malformed_key_is_401(headers):
    response = ping("optimizer", headers)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


def test_unknown_key_is_401():
    response = ping("optimizer", bearer("mis_" + "a" * 43))

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


def test_revoked_key_is_refused_on_the_next_request(actor):
    issued = identity_services.issue_api_key(actor, "optimizer")
    assert ping("optimizer", bearer(issued.key)).status_code == HTTPStatus.OK

    identity_services.revoke_api_key(actor, issued.id)

    response = ping("optimizer", bearer(issued.key))
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


# ---------------------------------------------------------------------------
# 403: key khác phạm vi; 200: đúng phạm vi.
# ---------------------------------------------------------------------------


def test_key_of_another_scope_is_403(actor):
    key = issue_key(actor, "unity")

    response = ping("optimizer", bearer(key))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "PERMISSION_DENIED",
        "message": "Key unity không được gọi API optimizer.",
        "fields": {},
    }


@pytest.mark.parametrize("scope", EXT_SCOPES)
def test_ping_with_the_right_scope_returns_scope_and_prefix(actor, scope):
    key = issue_key(actor, scope)

    response = ping(scope, bearer(key))

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert (body["scope"], body["key_prefix"]) == (scope, key[:12])
    assert body["server_time"]


def test_bearer_scheme_is_case_insensitive(actor):
    key = issue_key(actor, "ai")

    response = ping("ai", {"Authorization": f"bearer {key}"})

    assert response.status_code == HTTPStatus.OK


def test_session_cookie_of_a_password_change_user_does_not_block(actor):
    """API ngoài bỏ qua hai middleware phiên: cookie phiên của người còn cờ phải đổi mật
    khẩu không làm 403 PASSWORD_CHANGE_REQUIRED, và không cứu được request thiếu key."""
    key = issue_key(actor, "optimizer")
    browser = Client()
    browser.force_login(
        UserFactory.create(
            username="phai.doi",
            role=Role.DISPATCHER_ADMIN,
            must_change_password=True,
        ),
    )
    assert browser.get("/api/accounts").status_code == HTTPStatus.FORBIDDEN

    with_key = ping("optimizer", bearer(key), client=browser)
    without_key = ping("optimizer", client=browser)

    assert with_key.status_code == HTTPStatus.OK
    assert without_key.status_code == HTTPStatus.UNAUTHORIZED
    assert without_key.json() == NOT_AUTHENTICATED_BODY


def test_docs_and_schema_are_public():
    assert Client().get(f"{BASE}/docs").status_code == HTTPStatus.OK
    assert Client().get(f"{BASE}/openapi.json").status_code == HTTPStatus.OK


# ---------------------------------------------------------------------------
# 429: giới hạn tần suất theo key.
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("fixed_clock")
def test_exceeding_the_rate_limit_is_429_and_other_keys_are_not_affected(
    actor,
    settings,
):
    limit, _window = settings.MIS_EXT_RATE_LIMITS["optimizer"]
    optimizer = issue_key(actor, "optimizer")
    unity = issue_key(actor, "unity")

    allowed = [ping("optimizer", bearer(optimizer)) for _ in range(limit)]
    refused = ping("optimizer", bearer(optimizer))

    assert [r.status_code for r in allowed] == [HTTPStatus.OK] * limit
    assert refused.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert refused.json() == {
        "code": "RATE_LIMITED",
        "message": ERROR_MESSAGES[ErrorCode.RATE_LIMITED],
        "fields": {},
        "retry_after_s": 1,
    }
    assert refused["Retry-After"] == "1"
    assert ping("unity", bearer(unity)).status_code == HTTPStatus.OK


@pytest.mark.usefixtures("fixed_clock")
def test_ai_limit_follows_the_configured_value(actor, settings):
    limit, _window = settings.MIS_EXT_RATE_LIMITS["ai"]
    key = issue_key(actor, "ai")

    statuses = [ping("ai", bearer(key)).status_code for _ in range(limit + 1)]

    assert statuses == [HTTPStatus.OK] * limit + [HTTPStatus.TOO_MANY_REQUESTS]


def test_rate_limit_setting_covers_every_scope_with_positive_pairs(settings):
    limits = settings.MIS_EXT_RATE_LIMITS

    assert set(limits) == set(EXT_SCOPES)
    for scope, value in limits.items():
        assert isinstance(value, tuple), scope
        assert len(value) == 2, scope  # noqa: PLR2004
        assert all(isinstance(n, int) and n > 0 for n in value), scope


@pytest.mark.usefixtures("fixed_clock")
def test_counter_row_expires_after_two_windows(actor, settings):
    """Mỗi lần đếm đặt lại timeout = 2 cửa sổ (không phải TIMEOUT mặc định 300 giây)."""
    key = issue_key(actor, "optimizer")
    _limit, window = settings.MIS_EXT_RATE_LIMITS["optimizer"]
    resolved = identity_services.resolve_api_key(key)
    index, _ = rate_window(FIXED_NOW, window)
    cache_key = ext.RATE_CACHE_KEY.format(key_id=resolved.id, window_index=index)

    before = timezone.now()
    for _ in range(3):
        ping("optimizer", bearer(key))

    assert cache.get(cache_key) == 3  # noqa: PLR2004
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT expires FROM django_cache WHERE cache_key = %s",
            [cache.make_and_validate_key(cache_key)],
        )
        (expires,) = cursor.fetchone()
    assert expires <= before + timedelta(seconds=window * 2 + 5)


# ---------------------------------------------------------------------------
# API ngoài bỏ qua middleware phiên (SessionActivityMiddleware).
# ---------------------------------------------------------------------------


@pytest.fixture
def session_clock(monkeypatch):
    """Đồng hồ của Django (`timezone.now`) đứng yên tới khi tiến tay, như
    test_session.py."""
    clock = SimpleNamespace(now=timezone.now().replace(microsecond=0))
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    return clock


def test_expired_session_does_not_affect_the_ext_api(settings, session_clock):
    settings.SESSION_IDLE_TIMEOUT_SECONDS = 60
    browser = Client()
    browser.force_login(UserFactory.create(username="het.phien", role=Role.GATE))
    session_key = browser.session.session_key
    session_clock.now += timedelta(seconds=61)

    response = ping("optimizer", client=browser)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY
    # Request API ngoài không kết thúc phiên; request nội bộ kế tiếp mới thấy hết hạn.
    assert Session.objects.filter(session_key=session_key).exists()
    assert browser.get("/api/me").json()["code"] == "SESSION_EXPIRED"


def test_ext_request_does_not_move_the_session_activity_mark(actor, session_clock):
    key = issue_key(actor, "optimizer")
    browser = Client()
    browser.force_login(UserFactory.create(username="con.phien", role=Role.GATE))
    mark = browser.session.get(SESSION_ACTIVITY_KEY)
    assert mark is not None
    session_clock.now += timedelta(seconds=10)

    response = ping("optimizer", bearer(key), client=browser)

    assert response.status_code == HTTPStatus.OK
    assert browser.session.get(SESSION_ACTIVITY_KEY) == mark


@pytest.mark.usefixtures("fixed_clock")
def test_wrong_scope_requests_do_not_use_up_the_limit(actor):
    key = issue_key(actor, "ai")

    for _ in range(5):
        assert ping("unity", bearer(key)).status_code == HTTPStatus.FORBIDDEN

    assert ping("ai", bearer(key)).status_code == HTTPStatus.OK


def test_a_new_window_resets_the_count(actor, monkeypatch):
    key = issue_key(actor, "unity")
    clock = {"now": FIXED_NOW}
    monkeypatch.setattr(ext, "time", SimpleNamespace(time=lambda: clock["now"]))

    statuses = [ping("unity", bearer(key)).status_code for _ in range(3)]
    clock["now"] += 1
    later = ping("unity", bearer(key))

    assert statuses[-1] == HTTPStatus.TOO_MANY_REQUESTS
    assert later.status_code == HTTPStatus.OK


@pytest.mark.parametrize(
    ("now", "window", "expected"),
    [
        (100.0, 1, (100, 1)),
        (100.25, 1, (100, 1)),
        (100.999, 1, (100, 1)),
        (100.5, 10, (10, 10)),
        (109.2, 10, (10, 1)),
    ],
)
def test_rate_window(now, window, expected):
    assert rate_window(now, window) == expected


# ---------------------------------------------------------------------------
# Tác nhân của ghi từ API ngoài.
# ---------------------------------------------------------------------------


def test_api_key_actor():
    actor = api_key_actor(
        ResolvedApiKey(id=7, scope="optimizer", prefix="mis_abcdefgh"),
    )

    assert (actor.kind, actor.id, actor.label) == (ActorKind.API_KEY, 7, "optimizer")


# ---------------------------------------------------------------------------
# OpenAPI ngoài: mỗi operation đúng một phạm vi.
# ---------------------------------------------------------------------------


def test_every_ext_operation_has_exactly_one_scope():
    schema = ext_api.get_openapi_schema()
    operations = [
        operation
        for path_item in schema["paths"].values()
        for operation in path_item.values()
    ]
    ids = [operation["operationId"] for operation in operations]

    assert operations
    assert len(ids) == len(set(ids)), "operation_id trùng trong API ngoài"
    for operation in operations:
        assert operation[SCOPE_EXTRA_KEY] in EXT_SCOPES, operation["operationId"]
        assert operation["security"] == [{"ApiKeyAuth": []}], operation["operationId"]
    assert schema["components"]["securitySchemes"] == {
        "ApiKeyAuth": {"type": "http", "scheme": "bearer"},
    }


def test_scope_values_match_the_enum():
    assert tuple(ExtScope) == EXT_SCOPES


# ---------------------------------------------------------------------------
# Kiểm lúc dựng: NinjaAPI ngoài tạm.
# ---------------------------------------------------------------------------


def make_api(name: str) -> NinjaAPI:
    api = NinjaAPI(urls_namespace=f"test-ext-{name}", auth=ApiKeyAuth(lambda _: None))
    register_error_handlers(api)
    register_ext_scopes(api)
    return api


def test_a_valid_temp_api_builds():
    api = make_api("hop-le")
    router = ext_router("ai")

    @router.get("/x", operation_id="test_ext_hop_le")
    def ok(request):
        return {}

    api.add_router("/ai", router)

    schema = api.get_openapi_schema(path_prefix="")
    assert schema["paths"]["/ai/x"]["get"][SCOPE_EXTRA_KEY] == "ai"


def test_unknown_scope_is_a_config_error():
    with pytest.raises(ConfigError, match="mip"):
        ext_router("mip")


def test_plain_router_on_the_ext_api_is_a_config_error():
    api = make_api("router-thuong")
    plain = Router()
    good = ext_router("ai")

    @plain.get("/thuong", operation_id="test_ext_thuong")
    def plain_view(request):
        return {}

    @good.get("/x", operation_id="test_ext_tot")
    def good_view(request):
        return {}

    api.add_router("/ai", good)
    api.add_router("/thuong", plain)

    with pytest.raises(ConfigError, match="router thường"):
        api.get_openapi_schema(path_prefix="")


def test_plain_router_faking_the_scope_extra_is_still_refused():
    api = make_api("gia-pham-vi")
    plain = Router()

    @plain.get(
        "/gia",
        operation_id="test_ext_gia",
        openapi_extra={SCOPE_EXTRA_KEY: "optimizer"},
    )
    def fake(request):
        return {}

    api.add_router("/gia", plain)

    with pytest.raises(ConfigError, match="router thường"):
        api.get_openapi_schema(path_prefix="")


def test_operation_declared_on_the_api_itself_is_a_config_error():
    api = make_api("khai-thang")

    @api.get("/thang", operation_id="test_ext_thang")
    def direct(request):
        return {}

    with pytest.raises(ConfigError, match="khai thẳng"):
        api.get_openapi_schema(path_prefix="")


@pytest.mark.parametrize(
    "auth",
    [None, SessionAuth(), ApiKeyAuth(lambda _: None)],
    ids=["none", "session", "apikey-khac"],
)
def test_own_auth_on_an_operation_is_a_config_error(auth):
    api = make_api(f"auth-rieng-{type(auth).__name__}")
    router = ext_router("unity")

    @router.get("/rieng", operation_id="test_ext_auth_rieng", auth=auth)
    def own(request):
        return {}

    api.add_router("/unity", router)

    with pytest.raises(ConfigError, match="test_ext_auth_rieng"):
        api.get_openapi_schema(path_prefix="")


def test_auth_on_the_mount_is_a_config_error():
    api = make_api("auth-gan")
    router = ext_router("unity")

    @router.get("/gan", operation_id="test_ext_auth_gan")
    def mounted(request):
        return {}

    api.add_router("/unity", router, auth=SessionAuth())

    with pytest.raises(ConfigError, match="auth="):
        api.get_openapi_schema(path_prefix="")


def test_missing_operation_id_is_a_config_error():
    api = make_api("thieu-id")
    router = ext_router("ai")

    @router.get("/khong-id")
    def without_operation_id(request):
        return {}

    api.add_router("/ai", router)

    with pytest.raises(ConfigError, match="without_operation_id"):
        api.get_openapi_schema(path_prefix="")


def test_api_without_api_key_auth_is_a_config_error():
    api = NinjaAPI(urls_namespace="test-ext-khong-auth")
    register_ext_scopes(api)
    router = ext_router("ai")

    @router.get("/x", operation_id="test_ext_khong_auth")
    def no_auth(request):
        return {}

    api.add_router("/ai", router)

    with pytest.raises(ConfigError, match="test_ext_khong_auth"):
        api.get_openapi_schema(path_prefix="")


def test_ext_routers_do_not_nest():
    with pytest.raises(ConfigError, match="không lồng"):
        ext_router("ai").add_router("/con", ext_router("ai"))


def test_declaring_another_scope_by_hand_is_a_config_error():
    router = ext_router("ai")

    with pytest.raises(ConfigError, match="unity"):

        @router.get(
            "/x",
            operation_id="test_ext_khai_tay",
            openapi_extra={SCOPE_EXTRA_KEY: "unity"},
        )
        def hand(request):
            return {}
