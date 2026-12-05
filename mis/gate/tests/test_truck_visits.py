"""I/O Matrix story 3.3: `GET /api/truck-visits/{code}` (`get_truck_visit`) và cách ly
doanh nghiệp của lượt xe trên cả danh sách giao dịch (K3 đọc `list_gate_transactions`)
lẫn chi tiết lượt.

Gọi qua `django.test.Client` (chuỗi middleware thật). Lượt xe tạo bằng API duyệt thật
của GATE (story 3.2), không ghi thẳng ORM.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.common.roles import Role
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import ITEM_FIELDS
from mis.gate.tests.test_api import URL
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import make_transactions
from mis.gate.tests.test_approve_reject import approve
from mis.gate.tests.test_approve_reject import gate
from mis.gate.tests.test_approve_reject import import_pickup

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

VISIT_URL = "/api/truck-visits"
VISIT_FIELDS = {
    "code",
    "status",
    "created_at",
    "transaction",
    "gated_in_at",
    "lane_in",
    "gated_out_at",
    "lane_out",
    "slot",
}
STAFF_READERS = (Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER)


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30


def approved_code(transaction_id: int) -> str:
    """GATE duyệt giao dịch; trả mã lượt `LX-` vừa cấp."""
    client, _ = gate()
    response = approve(client, transaction_id)
    assert response.status_code == HTTPStatus.OK, response.json()
    return response.json()["truck_visit_code"]


def two_companies() -> tuple[tuple[Client, int, str], tuple[Client, int, str]]:
    """Customer A và B, mỗi bên một giao dịch đã duyệt; trả (client, id, mã LX)."""
    (client_a, _, a_id), (client_b, _, b_id) = make_transactions()
    return (
        (client_a, a_id, approved_code(a_id)),
        (client_b, b_id, approved_code(b_id)),
    )


def test_customer_reads_its_own_truck_visit_with_the_transaction():
    (client_a, a_id, a_code), _ = two_companies()

    response = client_a.get(f"{VISIT_URL}/{a_code}")

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == VISIT_FIELDS
    assert body["code"] == a_code
    assert body["status"] == "APPROVED"
    assert body["created_at"]
    # Chưa xác nhận gate-in (story 5.5 phần A): chưa có giờ vào cổng, làn vào.
    assert body["gated_in_at"] is None
    assert body["lane_in"] is None
    assert set(body["transaction"]) == ITEM_FIELDS
    assert body["transaction"]["id"] == a_id
    assert body["transaction"]["status"] == "APPROVED"
    assert body["transaction"]["truck_visit_code"] == a_code
    # Cùng dạng với chi tiết giao dịch (dùng lại `_views`).
    assert body["transaction"] == client_a.get(f"{URL}/{a_id}").json()


def test_another_companys_code_is_404_like_a_missing_code():
    (client_a, _, a_code), (client_b, _, b_code) = two_companies()

    foreign = client_a.get(f"{VISIT_URL}/{b_code}")
    missing = client_a.get(f"{VISIT_URL}/LX-999999")
    other_way = client_b.get(f"{VISIT_URL}/{a_code}")

    assert foreign.status_code == missing.status_code == HTTPStatus.NOT_FOUND
    assert other_way.status_code == HTTPStatus.NOT_FOUND
    assert foreign.json() == missing.json() == other_way.json()
    assert foreign.json()["code"] == "NOT_FOUND"


def test_customer_lists_only_its_own_truck_visits():
    (client_a, a_id, a_code), (client_b, b_id, b_code) = two_companies()

    items_a = client_a.get(URL).json()["items"]
    items_b = client_b.get(URL).json()["items"]

    assert [(item["id"], item["truck_visit_code"]) for item in items_a] == [
        (a_id, a_code),
    ]
    assert [(item["id"], item["truck_visit_code"]) for item in items_b] == [
        (b_id, b_code),
    ]


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param(str.lower, id="lowercase"),
        pytest.param(lambda code: f"  {code.lower()} ", id="spaces"),
        pytest.param(lambda code: code[:1] + code[1:].lower(), id="mixed"),
    ],
)
def test_code_is_trimmed_and_case_insensitive(variant):
    (client_a, _, a_code), _ = two_companies()

    response = client_a.get(f"{VISIT_URL}/{variant(a_code)}")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["code"] == a_code


def test_rtg_operator_is_403():
    (_, _, a_code), _ = two_companies()

    response = client_for(Role.RTG_OPERATOR).get(f"{VISIT_URL}/{a_code}")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("role", STAFF_READERS, ids=str)
def test_staff_read_every_companys_truck_visit(role: Role):
    (_, a_id, a_code), (_, b_id, b_code) = two_companies()
    client = client_for(role)

    a_body = client.get(f"{VISIT_URL}/{a_code}").json()
    b_body = client.get(f"{VISIT_URL}/{b_code}").json()

    assert a_body["transaction"]["id"] == a_id
    assert b_body["transaction"]["id"] == b_id
    # Nhân viên thấy người duyệt (story 3.2 phần D).
    assert a_body["transaction"]["decided_by"]["id"] is not None
    assert a_body["transaction"]["decided_by"]["label"]


def test_customer_does_not_see_who_approved_the_truck_visit():
    """Story 3.2 phần D: người xử lý không lộ cho Khách hàng, kể cả ở lượt xe."""
    (client_a, a_id, a_code), _ = two_companies()

    body = client_a.get(f"{VISIT_URL}/{a_code}").json()
    staff_body = client_for(Role.GATE).get(f"{VISIT_URL}/{a_code}").json()

    assert body["transaction"]["id"] == a_id
    assert body["transaction"]["decided_by"] is None
    assert staff_body["transaction"]["decided_by"] is not None


def test_pending_transaction_has_no_truck_visit():
    (client_a, _, a_id), (_, _, b_id) = make_transactions()
    # Giao dịch khác đã duyệt (có lượt xe thật): 404 dưới đây không do bảng trống.
    other_code = approved_code(b_id)
    pending = client_a.get(f"{URL}/{a_id}").json()

    assert pending["truck_visit_code"] is None
    assert not TruckVisit.objects.filter(transaction_id=a_id).exists()
    assert TruckVisit.objects.filter(transaction_id=b_id, code=other_code).exists()
    assert client_a.get(f"{VISIT_URL}/{other_code}").status_code == HTTPStatus.NOT_FOUND


def test_held_container_shows_on_the_truck_visit():
    client, transaction_id = import_pickup(customs_status="NOT_CLEARED")
    code = approved_code(transaction_id)

    condition = client.get(f"{VISIT_URL}/{code}").json()["transaction"][
        "container_condition"
    ]

    assert condition["held"] is True
    assert [reason["code"] for reason in condition["held_reasons"]] == [
        "NOT_CLEARED",
    ]


def query_count(client: Client, path: str) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    return len(queries)


def test_reading_a_truck_visit_costs_the_same_queries_as_reading_its_transaction():
    """Một câu đọc dòng giao dịch kèm lượt xe (join), điều kiện container theo lô: như
    chi tiết giao dịch, không thêm câu nào."""
    (client_a, a_id, a_code), _ = two_companies()
    client_a.get(f"{VISIT_URL}/{a_code}")  # Làm nóng phiên.

    assert query_count(client_a, f"{VISIT_URL}/{a_code}") == query_count(
        client_a,
        f"{URL}/{a_id}",
    )
