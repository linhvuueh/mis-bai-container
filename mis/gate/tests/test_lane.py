"""I/O Matrix story 5.1 phần A: GATE xem danh sách làn (GET /api/gate/lanes), chọn làn
cổng (POST /api/gate/lane), làn lưu trong phiên phía máy chủ, GET /api/me trả `lane`."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.catalog.models import Lane
from mis.catalog.rules.lane import STANDARD_LANES
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.gate.services import SESSION_LANE_KEY
from mis.identity.tests.factories import CompanyFactory
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/api/gate/lane"
LANES = "/api/gate/lanes"
ME = "/api/me"
ALLAUTH = "/api/_allauth/browser/v1"
PASSWORD = "Mat-khau-gate-123"  # noqa: S105

IN_3 = {"code": "IN-3", "direction": "IN", "label": "Làn IN 3"}
OUT_2 = {"code": "OUT-2", "direction": "OUT", "label": "Làn OUT 2"}


@pytest.fixture(autouse=True)
def lanes() -> None:
    """8 làn chuẩn, ghi thẳng bằng ORM."""
    Lane.objects.bulk_create(
        Lane(code=spec.code, direction=spec.direction.value) for spec in STANDARD_LANES
    )


def client_for(role: Role) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


@pytest.fixture
def gate() -> Client:
    return client_for(Role.GATE)


def select(client: Client, body: object, **headers: str):
    return client.post(URL, data=body, content_type="application/json", headers=headers)


def me_lane(client: Client) -> dict | None:
    response = client.get(ME)
    assert response.status_code == HTTPStatus.OK
    return response.json()["lane"]


def assert_lane_error(response, message: str) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {"lane_code": [message]},
    }


# ---------------------------------------------------------------------------
# Danh sách làn.
# ---------------------------------------------------------------------------


def test_gate_lists_the_lanes_in_before_out_then_by_number(gate):
    response = gate.get(LANES)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "items": [
            {
                "code": f"{direction}-{number}",
                "direction": direction,
                "label": f"Làn {direction} {number}",
            }
            for direction in ("IN", "OUT")
            for number in range(1, 5)
        ],
    }


def test_listing_the_lanes_does_not_change_the_selected_lane(gate):
    select(gate, {"lane_code": "OUT-2"})

    assert gate.get(LANES).status_code == HTTPStatus.OK

    assert me_lane(gate) == OUT_2


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.GATE],
    ids=str,
)
def test_other_roles_cannot_list_the_lanes(role):
    response = client_for(role).get(LANES)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


def test_anonymous_cannot_list_the_lanes(client):
    response = client.get(LANES)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


# ---------------------------------------------------------------------------
# Chọn làn.
# ---------------------------------------------------------------------------


def test_gate_selects_a_lane_with_a_lower_case_code(gate):
    response = select(gate, {"lane_code": " in-3 "})

    assert response.status_code == HTTPStatus.OK
    assert response.json() == IN_3
    assert gate.session[SESSION_LANE_KEY] == "IN-3"
    assert me_lane(gate) == IN_3


def test_selecting_writes_no_audit_entry_and_selecting_again_is_the_same(gate):
    first = select(gate, {"lane_code": "IN-3"})
    again = select(gate, {"lane_code": "IN-3"})

    assert first.json() == again.json() == IN_3
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.GATE],
    ids=str,
)
def test_other_roles_are_denied(role):
    client = client_for(role)

    response = select(client, {"lane_code": "IN-3"})

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert SESSION_LANE_KEY not in client.session


def test_anonymous_is_not_authenticated(client):
    response = select(client, {"lane_code": "IN-3"})

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


def test_unknown_lane_is_422_and_keeps_the_current_lane(gate):
    select(gate, {"lane_code": "IN-3"})

    response = select(gate, {"lane_code": "in-9"})

    assert_lane_error(response, "Không có làn IN-9. Chọn một làn trong danh sách.")
    assert me_lane(gate) == IN_3


@pytest.mark.parametrize("code", ["", "   "])
def test_empty_code_is_422(gate, code):
    select(gate, {"lane_code": "OUT-2"})

    response = select(gate, {"lane_code": code})

    assert_lane_error(response, "Bắt buộc chọn làn.")
    assert me_lane(gate) == OUT_2


@pytest.mark.parametrize(
    "body",
    [{}, {"lane_code": None}, {"lane_code": 3}, {"lane_code": "I" * 21}],
    ids=["missing", "null", "number", "too-long"],
)
def test_malformed_body_is_422_on_lane_code(gate, body):
    response = select(gate, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"lane_code"}
    assert me_lane(gate) is None


def test_selection_is_saved_even_with_the_poll_header(gate):
    response = select(gate, {"lane_code": "IN-3"}, **{"X-MIS-Poll": "1"})

    assert response.status_code == HTTPStatus.OK
    assert me_lane(gate) == IN_3


def test_two_gate_users_can_select_the_same_lane(gate):
    other = client_for(Role.GATE)

    assert select(gate, {"lane_code": "IN-3"}).status_code == HTTPStatus.OK
    assert select(other, {"lane_code": "IN-3"}).status_code == HTTPStatus.OK

    assert me_lane(gate) == me_lane(other) == IN_3


# ---------------------------------------------------------------------------
# `lane` của GET /api/me.
# ---------------------------------------------------------------------------


def test_me_lane_is_null_before_selecting(gate):
    assert me_lane(gate) is None


def test_me_lane_follows_a_lane_change(gate):
    select(gate, {"lane_code": "IN-3"})
    assert me_lane(gate) == IN_3

    select(gate, {"lane_code": "OUT-2"})

    assert me_lane(gate) == OUT_2


def test_logging_out_drops_the_lane():
    UserFactory.create(username="miko.gate", role=Role.GATE, password=PASSWORD)
    client = Client()

    def login() -> None:
        response = client.post(
            f"{ALLAUTH}/auth/login",
            data={"username": "miko.gate", "password": PASSWORD},
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK

    login()
    select(client, {"lane_code": "IN-3"})
    assert me_lane(client) == IN_3

    client.delete(f"{ALLAUTH}/auth/session")
    assert client.get(ME).status_code == HTTPStatus.UNAUTHORIZED
    login()

    assert me_lane(client) is None


def test_me_lane_is_null_when_the_lane_was_deleted(gate):
    select(gate, {"lane_code": "IN-3"})

    Lane.objects.filter(code="IN-3").delete()

    assert me_lane(gate) is None


def test_me_lane_is_null_when_the_session_holds_garbage(gate):
    session = gate.session
    session[SESSION_LANE_KEY] = ["IN-3"]
    session.save()

    assert me_lane(gate) is None


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.GATE],
    ids=str,
)
def test_other_roles_always_have_null_lane_without_reading_lanes(role):
    """Tài khoản từng là GATE (phiên còn làn) rồi đổi vai trò: làn không hiện, không
    truy vấn bảng làn."""
    user = UserFactory.create(role=Role.GATE)
    client = Client()
    client.force_login(user)
    select(client, {"lane_code": "IN-3"})
    user.role = role
    # Khách hàng khi và chỉ khi có doanh nghiệp (CheckConstraint).
    user.company = CompanyFactory.create() if role is Role.CUSTOMER else None
    user.save(update_fields=["role", "company"])

    with CaptureQueriesContext(connection) as queries:
        lane = me_lane(client)

    assert lane is None
    assert not [query for query in queries if "catalog_lane" in query["sql"]]
