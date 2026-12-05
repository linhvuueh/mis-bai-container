"""`GET /api/attention/lane-and-alerts` (story 5.5 phần A): lần thử ở làn còn mở và
cảnh báo mở cho mục "Cần xử lý" của D1, gộp ở `reporting` từ `gate` và `containers`."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.utils import timezone

from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import drop_code
from mis.gate.tests.test_gate_in_pickup import assert_gated_in
from mis.gate.tests.test_gate_in_pickup import confirmed_pickup
from mis.gate.tests.test_gate_in_pickup import pickup_code

pytestmark = pytest.mark.django_db

URL = "/api/attention/lane-and-alerts"
LANE_FIELDS = {
    "id",
    "kind",
    "lane",
    "lane_label",
    "lane_direction",
    "created_at",
    "truck_visit_code",
    "container_number",
    "container_number_display",
    "order_code",
}
ALERT_FIELDS = {
    "id",
    "container_id",
    "container_number",
    "container_number_display",
    "kind",
    "kind_label",
    "detail",
    "opened_at",
    "resolvable",
}


@pytest.fixture(autouse=True)
def _limits(settings):
    _settings(settings)


def _attempt(code: str, *, kind: str, status: str = "OPEN", lane: str = "IN-2"):
    return LaneAttempt.objects.create(
        truck_visit=TruckVisit.objects.get(code=code),
        lane=lane,
        kind=kind,
        status=status,
        closed_at=None if status == "OPEN" else timezone.now(),
    )


@pytest.mark.parametrize("role", [Role.DISPATCHER_ADMIN, Role.MANAGER])
def test_io_lane_items_and_alert_items(role):
    code = drop_code()
    open_attempt = _attempt(code, kind="NO_FEASIBLE_SLOT")
    _attempt(code, kind="SEAL_MISMATCH", status="DISMISSED")
    box = create_container(container_number(31))
    now = timezone.now()
    hc = create_alert(box, "HC_VIOLATION", detail="Vi phạm HC-2.")
    seal = create_alert(box, "SEAL_MISMATCH", detail="Sai seal ở làn IN 1 (LX-1)")
    # Cũ nhất trước: cảnh báo sai seal mở trước.
    type(seal).objects.filter(pk=seal.pk).update(opened_at=now - timedelta(hours=1))
    type(hc).objects.filter(pk=hc.pk).update(opened_at=now)
    create_alert(box, "VGM_EXCEEDED", status="RESOLVED")

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.OK, response.content
    payload = response.json()
    assert set(payload) == {
        "lane_items",
        "alert_items",
        "plan_items",
        "replacement_items",
    }
    [lane_item] = payload["lane_items"]
    assert set(lane_item) == LANE_FIELDS
    number = TruckVisit.objects.get(code=code).transaction.container.number
    assert lane_item == {
        "id": open_attempt.pk,
        "kind": "NO_FEASIBLE_SLOT",
        "lane": "IN-2",
        "lane_label": "Làn IN 2",
        "lane_direction": "IN",
        "created_at": lane_item["created_at"],
        "truck_visit_code": code,
        "container_number": number,
        "container_number_display": "TCXU 075954 3",
        "order_code": None,
    }
    assert [item["id"] for item in payload["alert_items"]] == [seal.pk, hc.pk]
    seal_item, hc_item = payload["alert_items"]
    assert set(seal_item) == ALERT_FIELDS
    assert seal_item["container_id"] == box.pk
    assert seal_item["container_number"] == box.number
    assert (seal_item["kind"], seal_item["kind_label"]) == ("SEAL_MISMATCH", "Sai seal")
    assert seal_item["detail"] == "Sai seal ở làn IN 1 (LX-1)"
    assert seal_item["resolvable"] is True
    assert hc_item["kind"] == "HC_VIOLATION"
    assert hc_item["resolvable"] is False


def test_lane_items_cover_every_lane_and_shift_oldest_first():
    first, second = (drop_code(container_number=container_number(n)) for n in (41, 42))
    newer = _attempt(first, kind="CONTAINER_MISMATCH", lane="IN-1")
    older = _attempt(second, kind="SEAL_MISMATCH", lane="IN-4")
    LaneAttempt.objects.filter(pk=older.pk).update(
        created_at=timezone.now() - timedelta(days=2),
    )

    payload = client_for(Role.DISPATCHER_ADMIN).get(URL).json()

    assert [item["id"] for item in payload["lane_items"]] == [older.pk, newer.pk]
    assert payload["alert_items"] == []


def test_out_lane_pickup_not_done_item_has_its_direction_and_order():
    _yard()
    code, box = pickup_code(1, slot="F7-10-1-1", customs_status="CLEARED")
    confirmed_pickup(code)
    order = assert_gated_in(code, box)
    attempt = _attempt(code, kind="PICKUP_NOT_DONE", lane="OUT-1")

    payload = client_for(Role.DISPATCHER_ADMIN).get(URL).json()

    [item] = payload["lane_items"]
    assert set(item) == LANE_FIELDS
    assert (item["id"], item["kind"], item["lane"]) == (
        attempt.pk,
        "PICKUP_NOT_DONE",
        "OUT-1",
    )
    assert item["lane_direction"] == "OUT"
    assert item["order_code"] == order.code


def test_empty_when_nothing_needs_attention():
    payload = client_for(Role.MANAGER).get(URL).json()

    assert payload == {
        "lane_items": [],
        "alert_items": [],
        "plan_items": [],
        "replacement_items": [],
    }


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.GATE, Role.RTG_OPERATOR])
def test_other_roles_are_forbidden(role):
    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
