"""I/O Matrix story 4.8 phần A: "Đã xem" ô đích đổi (`POST
/api/work-orders/{id}/ack-target`) và chặn "Hoàn thành" khi chưa xem (409
`TARGET_NOT_ACKED`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5, RTG-03 phụ trách F4. Giờ máy chủ đóng băng ở 10:00 ngày 30/11/2026. Bất
biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import login
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtgs() -> dict[str, Equipment]:
    return {
        "RTG-07": create_equipment("RTG-07", blocks=("F5",)),
        "RTG-03": create_equipment("RTG-03", blocks=("F4",)),
    }


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def admin() -> Client:
    return client_of(Role.DISPATCHER_ADMIN, name="Misu")


@pytest.fixture
def operator(rtgs) -> Client:
    client, _ = operator_on(rtgs["RTG-07"])
    return client


def guard(order: WorkOrderView) -> dict[str, int | None]:
    return {"target_version": order.target_version, "rtg_id": order.rtg_id}


def ack(
    client: Client,
    order: WorkOrderView,
    target_version: int | None = None,
    key: str | None = None,
):
    body = {
        "target_version": (
            order.target_version if target_version is None else target_version
        ),
    }
    return post(client, f"/api/work-orders/{order.id}/ack-target", body, key)


@pytest.fixture
def changed(actor, admin, operator, rtgs) -> WorkOrderView:
    """Lệnh đang làm của RTG-07, ô đích vừa đổi F5-24-1-1 → F5-28-1-1 (chưa xem)."""
    order = transfer(actor, 1, "F5-31-1-1", "F5-24-1-1")
    ok(post(operator, f"/api/work-orders/{order.id}/start", guard(order)))
    ok(retarget(admin, view(order.id), "F5-28-1-1"))
    return view(order.id)


def test_io_complete_with_an_unacknowledged_change_is_409(operator, changed):
    before = written()

    body = refused(
        post(operator, f"/api/work-orders/{changed.id}/complete", guard(changed)),
        ErrorCode.TARGET_NOT_ACKED,
    )

    assert body["message"] == 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.'
    assert written() == before


def test_complete_with_the_old_target_version_is_still_target_changed(
    operator,
    changed,
):
    """Giá trị bảo vệ kiểm trước: cabin còn ô cũ thì 409 TARGET_CHANGED."""
    stale = {**guard(changed), "target_version": changed.target_version - 1}

    refused(
        post(operator, f"/api/work-orders/{changed.id}/complete", stale),
        ErrorCode.TARGET_CHANGED,
    )


def test_io_ack_clears_the_change_then_complete_passes(operator, changed):
    key = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
    cabin = ok(operator.get("/api/cabin/orders"))
    assert cabin["current"]["target_change"] == {
        "from": "F5-24-1-1",
        "by": "Misu",
        "at": cabin["current"]["target_change"]["at"],
    }
    assert cabin["current"]["target"]["code"] == "F5-28-1-1"

    body = ok(ack(operator, changed, key=key))

    assert body["target_change"] is None
    assert body["version"] == changed.version
    assert WorkOrder.objects.get(pk=changed.id).target_change is None
    entry = AuditEntry.objects.get(
        object_id=changed.id,
        action="WORK_ORDER_TARGET_ACK",
    )
    assert entry.before["target_change"]["from"] == "F5-24-1-1"
    assert entry.after["target_change"] is None
    assert ok(operator.get("/api/cabin/orders"))["current"]["target_change"] is None
    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    assert ack(operator, changed, key=key).json() == body
    assert written() == before

    done = ok(
        post(operator, f"/api/work-orders/{changed.id}/complete", guard(changed)),
    )

    assert done["outcome"] == "DONE"
    assert OperationEvent.objects.filter(order_id=changed.id).count() == 1
    assert reserved_at("F5-28-1-1") is None


def test_io_stale_target_version_is_409_target_changed(admin, operator, changed):
    ok(retarget(admin, changed, "F5-30-1-1"))
    before = written()

    refused(ack(operator, changed), ErrorCode.TARGET_CHANGED)

    assert written() == before
    # `from` vẫn là ô Lái RTG đã biết; xem với `target_version` mới thì được.
    again = view(changed.id)
    assert again.target_change.from_slot == "F5-24-1-1"
    ok(ack(operator, again))
    assert view(changed.id).target_change is None


def test_ack_without_a_change_is_200_and_writes_nothing(actor, operator, rtgs):
    order = transfer(actor, 2, "F5-32-1-1", "F5-25-1-1")
    before = written()

    body = ok(ack(operator, order))

    assert body["target_change"] is None
    assert written() == before


def test_starter_acks_after_the_shift_changed(admin, actor, rtgs):
    """Như "Hoàn thành": người đã bấm Bắt đầu vẫn bấm "Đã xem" được khi hết phân
    công."""
    client, user = operator_on(rtgs["RTG-07"])
    order = transfer(actor, 3, "F5-33-1-1", "F5-26-1-1")
    ok(post(client, f"/api/work-orders/{order.id}/start", guard(order)))
    ok(retarget(admin, view(order.id), "F5-28-1-1"))
    ShiftAssignment.objects.filter(user=user).delete()

    ok(ack(login(user), view(order.id)))

    assert view(order.id).target_change is None


def test_io_operator_of_another_rtg_is_denied(changed, rtgs):
    other, _ = operator_on(rtgs["RTG-03"])
    before = written()

    refused(ack(other, changed), ErrorCode.PERMISSION_DENIED)

    assert written() == before


@pytest.mark.parametrize("role", [Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE])
def test_io_other_roles_are_denied(changed, role):
    before = written()

    refused(ack(client_of(role), changed), ErrorCode.PERMISSION_DENIED)

    assert written() == before


def test_missing_order_is_404(operator):
    refused(
        post(operator, "/api/work-orders/999999999/ack-target", {"target_version": 0}),
        ErrorCode.NOT_FOUND,
    )


# ---------------------------------------------------------------------------
# Khóa `target_change.from` (by_alias) trong phản hồi của các thao tác cabin.
# ---------------------------------------------------------------------------


def test_start_response_carries_target_change_from(actor, admin, operator, rtgs):
    order = transfer(actor, 4, "F5-34-1-1", "F5-27-1-1")
    ok(retarget(admin, order, "F5-29-1-1"))
    changed = view(order.id)

    body = ok(post(operator, f"/api/work-orders/{order.id}/start", guard(changed)))

    assert body["outcome"] == "STARTED"
    assert body["order"]["target_change"]["from"] == "F5-27-1-1"
    assert body["order"]["target_change"]["by"] == "Misu"


def test_incident_response_carries_target_change_from(operator, changed):
    body = ok(
        post(
            operator,
            f"/api/work-orders/{changed.id}/incident",
            {"kind": "OTHER", "note": "Cẩu kẹt", **guard(changed)},
        ),
    )

    assert body["order"]["status"] == "SUSPENDED"
    assert body["order"]["target_change"]["from"] == "F5-24-1-1"
