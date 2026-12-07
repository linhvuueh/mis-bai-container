"""API ngoài `GET /api/ext/v1/unity/replay` (story 8.6 phần B): API chỉ tuần tự hóa
`reporting.services.unity_replay`, key phạm vi `unity`. `ping_unity` đã chuyển về
`mis/reporting/ext_api.py`."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.test import Client

from mis.common import clock
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.common.scopes import ExtScope
from mis.identity import services as identity_services
from mis.identity.tests.factories import UserFactory
from mis.reporting import services
from mis.reporting.rules.replay import DEFAULT_LIMIT as UNITY_DEFAULT_LIMIT
from mis.reporting.rules.replay import SPAN_ERROR
from mis.reporting.schemas import UnityReplayPageOut
from mis.reporting.tests import unity_data
from mis.reporting.tests.ai_data import at
from mis.reporting.tests.unity_data import END
from mis.reporting.tests.unity_data import START

pytestmark = pytest.mark.django_db

URL = "/api/ext/v1/unity/replay"
PARAMS = {"from": START.isoformat(), "to": END.isoformat()}
EVENT_FIELDS = {
    "event_id",
    "kind",
    "cause",
    "occurred_at",
    "container_id",
    "container_number",
    "src_slot",
    "dst_slot",
    "order_code",
    "order_kind",
    "equipment_code",
    "suggestion_source",
    "fallback_version",
    "reverses_id",
    "exit_via",
    "simulated",
}
SNAPSHOT_FIELDS = {"at", "blocks", "occupied"}
BLOCK_FIELDS = {"code", "zone", "bays", "rows", "tiers"}
OCCUPIED_FIELDS = {"slot", "container_id", "container_number", "category"}
SLOT_FIELDS = {"code", "block_code", "bay", "row", "tier"}


@pytest.fixture(autouse=True)
def _rate_limits(settings):
    # Không vướng giới hạn tần suất khi một test gọi nhiều lần.
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture
def data() -> unity_data.UnityYard:
    return unity_data.build()


@pytest.fixture
def actor():
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


def headers(actor, scope: ExtScope = ExtScope.UNITY) -> dict[str, str]:
    key = identity_services.issue_api_key(actor, scope).key
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def key(actor) -> dict[str, str]:
    """Header Bearer của một key `unity`."""
    return headers(actor)


def get(auth: dict[str, str], params):
    return Client().get(URL, params, headers=auth)


def test_first_page_has_exact_fields_and_no_personal_data(data, key):
    response = get(key, PARAMS)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert list(body) == ["snapshot", "items", "next_cursor"]
    assert body["next_cursor"] is None
    snapshot = body["snapshot"]
    assert set(snapshot) == SNAPSHOT_FIELDS
    assert snapshot["at"] == "2026-11-20T06:00:00Z"
    for block in snapshot["blocks"]:
        assert set(block) == BLOCK_FIELDS
    for item in snapshot["occupied"]:
        assert set(item) == OCCUPIED_FIELDS
        assert set(item["slot"]) == SLOT_FIELDS
    assert [item["slot"]["code"] for item in snapshot["occupied"]] == [
        "F1-1-1-1",
        "F1-2-1-1",
    ]
    assert len(body["items"]) == len(data.window)
    for item in body["items"]:
        assert set(item) == EVENT_FIELDS
        for slot in (item["src_slot"], item["dst_slot"]):
            assert slot is None or set(slot) == SLOT_FIELDS
    assert body["items"][0]["dst_slot"] == {
        "code": "H2-1-1-1",
        "block_code": "H2",
        "bay": 1,
        "row": 1,
        "tier": 1,
    }
    text = response.content.decode()
    for secret in ("dieu.do", "actor", "correlation", "on_behalf_of"):
        assert secret not in text


def test_api_serializes_exactly_the_service_page(data, key):
    expected = services.unity_replay(START, END, limit=2)

    body = get(key, {**PARAMS, "limit": 2}).json()

    assert body == UnityReplayPageOut.model_validate(expected).model_dump(mode="json")
    assert body["next_cursor"] is not None


def test_pages_chain_through_the_api(data, key):
    ids: list[int] = []
    snapshots = []
    params = {**PARAMS, "limit": 2}
    while True:
        body = get(key, params).json()
        snapshots.append(body["snapshot"])
        ids.extend(item["event_id"] for item in body["items"])
        if body["next_cursor"] is None:
            break
        params = {**PARAMS, "limit": 2, "cursor": body["next_cursor"]}

    assert ids == [row.pk for row in data.window]
    assert snapshots[0] is not None
    assert snapshots[1:] == [None, None]


def test_without_key_is_401(data):
    response = Client().get(URL, PARAMS)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


def test_key_of_another_scope_is_403(data, actor):
    response = get(headers(actor, ExtScope.AI), PARAMS)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


def test_unsettled_to_is_422_on_to(data, key):
    now = clock.now()
    params = {
        "from": (now - timedelta(hours=1)).isoformat(),
        "to": now.isoformat(),
    }

    response = get(key, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == {
        "to": ["Khoảng chưa ổn định: `to` phải trước hiện tại trừ 10 phút."],
    }


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"from": END.isoformat(), "to": START.isoformat()}, "to"),
        ({"from": "2026-11-20T06:00:00", "to": END.isoformat()}, "from"),
        ({**PARAMS, "cursor": "rác"}, "cursor"),
    ],
)
def test_invalid_range_or_cursor_is_422_on_the_parameter(data, key, params, field):
    response = get(key, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert list(response.json()["fields"]) == [field]


def test_span_over_31_days_with_settled_end_is_422_on_to(data, key):
    params = {
        "from": (END - timedelta(days=31, seconds=1)).isoformat(),
        "to": END.isoformat(),
    }

    response = get(key, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"to": [SPAN_ERROR.format(days=31)]}


@pytest.mark.parametrize("limit", [0, 1001])
def test_limit_out_of_range_is_422_on_limit(data, key, limit):
    response = get(key, {**PARAMS, "limit": limit})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert list(response.json()["fields"]) == ["limit"]


def test_blank_cursor_and_limit_count_as_not_sent(data, key):
    response = get(key, {**PARAMS, "cursor": "", "limit": ""})

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["snapshot"] is not None
    assert [item["event_id"] for item in body["items"]] == [
        row.pk for row in data.window
    ]
    assert body["next_cursor"] is None


def test_default_page_size_is_500(data, key):
    # 510 mốc cổng trong khoảng (06:00-22:58, mỗi 2 phút), cùng một lượt.
    box = data.yard.container()
    for hour in range(6, 23):
        for minute in range(0, 60, 2):
            data.yard.event("GATE_IN", box, at(20, hour, minute))

    body = get(key, PARAMS).json()

    assert len(body["items"]) == UNITY_DEFAULT_LIMIT
    assert body["next_cursor"] is not None


def test_ping_unity_still_works(key):
    response = Client().get("/api/ext/v1/unity/ping", headers=key)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["scope"] == "unity"
