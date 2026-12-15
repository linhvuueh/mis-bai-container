"""API kế hoạch tàu D3 (story 6.2 phần A): `GET /api/vessel-plans`,
`GET /api/vessel-plans/{code}`, và mục `plan_items` của
`GET /api/attention/lane-and-alerts` (D1).

Gọi qua `django.test.Client` (chuỗi middleware thật). Kế hoạch dựng bằng các hàm lõi
của import danh sách dỡ/xếp (`tests/plans.py`).
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.tests.test_session import POLL
from mis.common.tests.test_session import Clock
from mis.common.tests.test_session import activity
from mis.common.tests.test_session import sets_session_cookie
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import client_for
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.plans import succeed_job

pytestmark = pytest.mark.django_db

URL = "/api/vessel-plans"
ATTENTION_URL = "/api/attention/lane-and-alerts"
ROW_FIELDS = {
    "code",
    "vessel_visit_id",
    "visit_code",
    "status",
    "status_label",
    "order_count",
    "discharge_count",
    "load_count",
    "created_at",
    "supersedes_code",
}
DETAIL_FIELDS = ROW_FIELDS | {
    "job_deadline",
    "fallback_used",
    "summary",
    "items",
    "cancel_count",
    "approve_count",
    "replacement_code",
    "failure",
    "latest_replacement",
    "gave_up",
    "open_replacement",
    "job",
}
ITEM_FIELDS = {
    "id",
    "code",
    "kind",
    "kind_label",
    "container",
    "status",
    "status_label",
    "target",
    "target_source",
    "issue",
    "version",
    "rtg_code",
    "proposed_target",
    "replaces_code",
    "optimizer",
}
OTHER_ROLES = [Role.MANAGER, Role.GATE, Role.RTG_OPERATOR, Role.CUSTOMER]


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage():
    return create_vessel_visit("SONGHAU", "2611W")


def pending_plan(voyage, *serials: int, load: int | None = None) -> VesselPlan:
    """Kế hoạch đã áp dụng job hết hạn (dự phòng): lệnh dỡ `PENDING_APPROVAL`; tùy chọn
    thêm một lệnh xếp (container chưa vào bãi: bị giữ)."""
    outbound = (
        []
        if load is None
        else [create_container(container_number(load, "MSC"), vessel_visit=voyage)]
    )
    plan = make_plan(
        voyage,
        [discharge_box(serial, voyage) for serial in serials],
        load=outbound,
    )
    apply_plan(plan, expire_job(plan))
    plan.refresh_from_db()
    return plan


def ok(response):
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


# ---------------------------------------------------------------------------
# Danh sách.
# ---------------------------------------------------------------------------


def test_list_newest_first_with_counts(voyage):
    older = pending_plan(voyage, 1, 2, load=9)
    newer = make_plan(voyage, [discharge_box(3, voyage)])
    VesselPlan.objects.filter(pk=older.pk).update(
        created_at=timezone.now() - timedelta(hours=1),
    )

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(URL))

    assert body["count"] == 2  # noqa: PLR2004
    assert [item["code"] for item in body["items"]] == [newer.code, older.code]
    first, second = body["items"]
    assert set(first) == ROW_FIELDS
    assert (first["status"], first["status_label"]) == ("COMPUTING", "Đang tạo gợi ý")
    assert second == {
        "code": older.code,
        "vessel_visit_id": voyage.pk,
        "visit_code": "SONGHAU / 2611W",
        "status": "PENDING_APPROVAL",
        "status_label": "Chờ duyệt",
        "order_count": 3,
        "discharge_count": 2,
        "load_count": 1,
        "created_at": second["created_at"],
        "supersedes_code": None,
    }


def test_list_filters_by_status_and_pages(voyage):
    pending = pending_plan(voyage, 1)
    make_plan(voyage, [discharge_box(2, voyage)])
    client = client_for(Role.DISPATCHER_ADMIN)

    filtered = ok(client.get(URL, {"status": "PENDING_APPROVAL"}))
    paged = ok(client.get(URL, {"limit": 1, "offset": 1}))

    assert [item["code"] for item in filtered["items"]] == [pending.code]
    assert filtered["count"] == 1
    assert [item["code"] for item in paged["items"]] == [pending.code]
    assert paged["count"] == 2  # noqa: PLR2004
    assert client.get(URL, {"status": "KHONG_CO"}).status_code == (
        HTTPStatus.UNPROCESSABLE_ENTITY
    )


def test_list_query_count_does_not_grow_with_plans(voyage):
    client = client_for(Role.DISPATCHER_ADMIN)
    pending_plan(voyage, 1)
    with CaptureQueriesContext(connection) as one:
        ok(client.get(URL))
    for serial in (2, 3, 4):
        pending_plan(voyage, serial)
    with CaptureQueriesContext(connection) as four:
        ok(client.get(URL))

    assert len(four) == len(one)


# ---------------------------------------------------------------------------
# Chi tiết.
# ---------------------------------------------------------------------------


def test_detail_lists_each_order_with_target_source_issue_and_summary(voyage):
    plan = pending_plan(voyage, 1, 2, load=9)
    job = plan_job(plan)
    discharge = [order for order in plan_orders(plan) if order.kind == "DISCHARGE"]
    load = next(order for order in plan_orders(plan) if order.kind == "LOAD")

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/{plan.code.lower()}"))

    assert set(body) == DETAIL_FIELDS
    assert body["code"] == plan.code
    assert body["job_deadline"] is None
    assert body["fallback_used"] is True
    assert body["approve_count"] == 3  # noqa: PLR2004
    assert body["summary"] == {
        "order_count": 3,
        "edited_count": 0,
        "fallback_count": 2,
        "warning_count": 1,
    }
    assert [item["id"] for item in body["items"]] == [
        *(order.pk for order in discharge),
        load.pk,
    ]
    head = body["items"][0]
    assert set(head) == ITEM_FIELDS
    first = WorkOrder.objects.get(pk=discharge[0].pk)
    assert head == {
        "id": first.pk,
        "code": first.code,
        "kind": "DISCHARGE",
        "kind_label": "Dỡ tàu",
        "container": {
            "id": first.container_id,
            "number": container_number(1, "MSC"),
            "number_display": format_number_display(container_number(1, "MSC")),
        },
        "status": "PENDING_APPROVAL",
        "status_label": "Chờ duyệt",
        "target": {
            "code": "F7-1-1-1",
            "block_code": "F7",
            "bay": 1,
            "row": 1,
            "tier": 1,
        },
        "target_source": "FALLBACK",
        "issue": None,
        "version": first.version,
        "rtg_code": None,
        "proposed_target": None,
        "replaces_code": None,
        # Job VESSEL_BATCH hết hạn, dòng dùng dự phòng (story 7.3 phần B).
        "optimizer": {
            "job_code": job.code,
            "job_status": "EXPIRED",
            "final_source": "FALLBACK",
            "reason_kind": "EXPIRED",
            "hc_violations": [],
            "fail_reason": None,
        },
    }
    last = body["items"][-1]
    assert (last["kind"], last["target"], last["target_source"]) == ("LOAD", None, None)
    assert last["issue"] == {
        "reason_code": "HELD",
        "message": "Container chưa vào bãi.",
    }
    assert job.status == "EXPIRED"


def test_detail_of_a_computing_plan_has_the_job_deadline(voyage):
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    job = plan_job(plan)

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/{plan.code}"))

    assert body["status"] == "COMPUTING"
    assert body["job_deadline"] is not None
    assert body["job_deadline"].startswith(job.deadline_at.strftime("%Y-%m-%dT%H:%M"))
    assert body["fallback_used"] is False
    assert body["items"][0]["status"] == "PLANNING"
    assert body["items"][0]["target"] is None


def test_detail_of_a_plan_applied_from_a_succeeded_job_has_no_fallback(voyage):
    box = discharge_box(1, voyage)
    plan = make_plan(voyage, [box])
    apply_plan(plan, succeed_job(plan, {box.pk: S("H8-5-2-1")}))

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/{plan.code}"))

    assert body["status"] == "PENDING_APPROVAL"
    assert body["fallback_used"] is False
    assert body["items"][0]["target_source"] == "SUGGESTION"


def test_detail_of_an_expired_job_not_applied_yet_has_no_fallback(voyage):
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    expire_job(plan)

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/{plan.code}"))

    assert body["status"] == "COMPUTING"
    assert body["job_deadline"] is not None
    assert body["fallback_used"] is False


def test_detail_hides_cancelled_orders(voyage):
    plan = pending_plan(voyage, 1, 2)
    victim = plan_orders(plan)[0]
    services.cancel_order(SYSTEM, victim.pk, victim.version, "Bỏ khỏi danh sách.")

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/{plan.code}"))

    assert len(body["items"]) == 1
    assert body["order_count"] == 1
    assert body["summary"]["order_count"] == 1


def test_unknown_code_is_404():
    response = client_for(Role.DISPATCHER_ADMIN).get(f"{URL}/KH-999999")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == ErrorCode.NOT_FOUND.value


@pytest.mark.parametrize("role", OTHER_ROLES, ids=str)
def test_other_roles_are_forbidden(voyage, role):
    plan = pending_plan(voyage, 1)
    client = client_for(role)

    for path in (URL, f"{URL}/{plan.code}"):
        response = client.get(path)
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"


def test_poll_does_not_extend_the_session(voyage, settings, monkeypatch):
    plan = pending_plan(voyage, 1)
    settings.SESSION_IDLE_TIMEOUT_SECONDS = 60
    clock = Clock()
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    client = client_for(Role.DISPATCHER_ADMIN)

    clock.advance(30)
    response = client.get(f"{URL}/{plan.code}", headers=POLL)

    assert response.status_code == HTTPStatus.OK
    assert not sets_session_cookie(response)
    assert activity(client) == clock.start.timestamp()


# ---------------------------------------------------------------------------
# D1: "Kế hoạch chờ duyệt" (`plan_items`).
# ---------------------------------------------------------------------------


def test_plan_items_list_pending_plans_for_the_dispatcher_oldest_first(voyage):
    newer = pending_plan(voyage, 1, 2)
    older = pending_plan(voyage, 3)
    make_plan(voyage, [discharge_box(4, voyage)])  # COMPUTING: chưa chờ duyệt.
    VesselPlan.objects.filter(pk=older.pk).update(
        updated_at=timezone.now() - timedelta(hours=1),
    )

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(ATTENTION_URL))

    assert [item["code"] for item in body["plan_items"]] == [older.code, newer.code]
    item = body["plan_items"][1]
    assert set(item) == {
        "code",
        "visit_code",
        "order_count",
        "updated_at",
        "supersedes_code",
    }
    assert (item["visit_code"], item["order_count"]) == ("SONGHAU / 2611W", 2)
    # Kế hoạch thường: không thay kế hoạch nào.
    assert item["supersedes_code"] is None


def test_plan_items_are_empty_for_the_manager(voyage):
    pending_plan(voyage, 1)

    body = ok(client_for(Role.MANAGER).get(ATTENTION_URL))

    assert body["plan_items"] == []
