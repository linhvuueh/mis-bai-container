"""API ngoài `GET /api/ext/v1/ai/container-visits` (story 8.5 phần A): API chỉ tuần tự
hóa `reporting.services.ai_container_visits`, key phạm vi `ai`."""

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
from mis.reporting.schemas import AiContainerVisitOut
from mis.reporting.schemas import AiContainerVisitPageOut
from mis.reporting.tests import ai_data
from mis.reporting.tests.ai_data import END
from mis.reporting.tests.ai_data import START
from mis.reporting.tests.ai_data import at

pytestmark = pytest.mark.django_db

URL = "/api/ext/v1/ai/container-visits"
PARAMS = {"from": START.isoformat(), "to": END.isoformat()}
VISIT_FIELDS = [
    "visit_id",
    "container_number",
    "category",
    "direction",
    "vgm_kg",
    "vessel_visit",
    "vessel_visit_id",
    "pod",
    "yard_in_at",
    "yard_out_at",
    "exit",
    "dwell_hours",
    "simulated",
    "positions",
]
POSITION_FIELDS = [
    "slot",
    "from",
    "to",
    "cause",
    "suggestion_source",
    "fallback_version",
]


@pytest.fixture(autouse=True)
def _rate_limits(settings):
    # Không vướng giới hạn tần suất khi một test gọi nhiều lần.
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture
def data() -> ai_data.AiYard:
    return ai_data.build()


@pytest.fixture
def actor():
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


def headers(actor, scope: ExtScope = ExtScope.AI) -> dict[str, str]:
    key = identity_services.issue_api_key(actor, scope).key
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def key(actor) -> dict[str, str]:
    """Header Bearer của một key `ai` (mỗi phạm vi chỉ một key hoạt động)."""
    return headers(actor)


def get(auth: dict[str, str], params):
    return Client().get(URL, params, headers=auth)


def test_returns_visits_with_exact_fields(data, key):
    response = get(key, PARAMS)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert list(body) == ["items", "next_cursor"]
    assert body["next_cursor"] is None
    assert [item["visit_id"] for item in body["items"]] == sorted(
        [data.out, data.still, data.undone, data.moved],
    )
    for item in body["items"]:
        assert list(item) == VISIT_FIELDS
        for position in item["positions"]:
            assert list(position) == POSITION_FIELDS
    out = next(item for item in body["items"] if item["visit_id"] == data.out)
    assert (out["exit"], out["dwell_hours"], out["category"]) == ("TRUCK", 4.5, "GP")
    assert out["positions"][1] == {
        "slot": "F1-2-1-1",
        "from": "2026-11-20T10:00:00Z",
        "to": "2026-11-20T12:30:00Z",
        "cause": "ORDER",
        "suggestion_source": "FALLBACK",
        "fallback_version": "FB-1",
    }


def test_api_serializes_exactly_the_service_rows(data, key):
    params = {**PARAMS, "zone": "H", "block": ["H2", "H3"], "limit": 1}
    expected = services.ai_container_visits(
        services.KpiFilter(start=START, end=END, zone="H", block_codes={"H2", "H3"}),
        limit=1,
    )

    body = get(key, params).json()

    assert body == AiContainerVisitPageOut.model_validate(expected).model_dump(
        mode="json",
        by_alias=True,
    )
    assert body["next_cursor"] is not None


def test_no_personal_data_in_body(data, key):
    text = get(key, PARAMS).content.decode()

    for secret in (ai_data.PLATE, ai_data.DRIVER, ai_data.SEAL, "dieu.do"):
        assert secret not in text


def test_future_to_is_cut_at_now(data, key):
    now = clock.now()
    data.event(
        "MOVE",
        data.still,
        now + timedelta(minutes=30),
        source="H2-1-1-1",
        target="H2-2-1-1",
    )

    # Khoảng tính từ giờ thật (không cố định), để không vượt 366 ngày về sau.
    body = get(
        key,
        {
            "from": (now - timedelta(days=1)).isoformat(),
            "to": (now + timedelta(days=1)).isoformat(),
        },
    ).json()

    assert data.still in [item["visit_id"] for item in body["items"]]
    assert "H2-2-1-1" not in str(body)


def test_pages_chain(data, key):
    extra = data.container()
    data.event("PLACE", extra, at(20, 9), target="F4-1-1-1")

    seen: list[int] = []
    cursor = None
    pages = 0
    while True:
        params = {**PARAMS, "limit": 2, **({"cursor": cursor} if cursor else {})}
        body = get(key, params).json()
        pages += 1
        seen.extend(item["visit_id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert (pages, seen) == (
        3,
        sorted([data.out, data.still, data.undone, data.moved, extra]),
    )


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"from": at(20, 10).isoformat(), "to": at(20, 9).isoformat()}, "to"),
        (
            {
                "from": at(20, 10).isoformat(),
                "to": (at(20, 10) + timedelta(days=367)).isoformat(),
            },
            "to",
        ),
        ({**PARAMS, "block": "Z9"}, "block"),
        ({**PARAMS, "zone": "X"}, "zone"),
        ({**PARAMS, "cursor": "sai"}, "cursor"),
        ({**PARAMS, "limit": 0}, "limit"),
        ({"to": END.isoformat()}, "from"),
        ({"from": "2026-11-20T06:00:00", "to": END.isoformat()}, "from"),
        ({"from": START.isoformat(), "to": "2026-11-20T23:00:00"}, "to"),
        ({**PARAMS, "vessel_visit_id": 999_999_999}, "vessel_visit_id"),
    ],
)
def test_invalid_query_is_422(data, key, params, field):
    response = get(key, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert field in body["fields"]


def test_from_not_before_now_is_422(key):
    now = clock.now()
    response = get(
        key,
        {
            "from": (now + timedelta(hours=1)).isoformat(),
            "to": (now + timedelta(hours=2)).isoformat(),
        },
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "from" in response.json()["fields"]


def test_key_of_another_scope_is_403(actor):
    response = get(headers(actor, ExtScope.OPTIMIZER), PARAMS)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


def test_without_key_is_401():
    response = Client().get(URL, PARAMS)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


def test_ping_ai_still_works(key):
    response = Client().get("/api/ext/v1/ai/ping", headers=key)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["scope"] == "ai"


def test_schema_field_order_matches_contract():
    assert list(AiContainerVisitOut.model_fields) == VISIT_FIELDS


def test_naive_to_is_reported_before_a_bad_cursor(data, key):
    response = get(
        key,
        {"from": START.isoformat(), "to": "2026-11-20T23:00:00", "cursor": "sai"},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert list(response.json()["fields"]) == ["to"]


def test_span_and_filter_errors_come_in_one_response(data, key):
    response = get(
        key,
        {
            "from": at(20, 10).isoformat(),
            "to": (at(20, 10) + timedelta(days=367)).isoformat(),
            "block": "Z9",
        },
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"to", "block"}


def test_blank_block_and_limit_count_as_not_sent(data, key):
    body = get(key, {**PARAMS, "block": "", "limit": ""}).json()

    assert [item["visit_id"] for item in body["items"]] == sorted(
        [data.out, data.still, data.undone, data.moved],
    )
