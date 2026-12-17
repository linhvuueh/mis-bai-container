"""Chuyển RTG của lệnh đã bắt đầu (spec-chuyen-rtg-lenh-dang-lam): lệnh dỡ tàu, hạ bãi
mà Điều độ đã sửa ô đích sang block RTG hiện tại không phụ trách.

Bãi có 24 block mặc định; RTG-07 phụ trách F5, RTG-09 phụ trách F4. Lái RTG-07 bấm "Bắt
đầu" qua API, rồi Điều độ sửa ô đích và chuyển RTG. Giờ máy chủ đóng băng ở 10:00 ngày
30/11/2026. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import IN_PROGRESS
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

KINDS = [OrderKind.DISCHARGE, OrderKind.YARD_IN]
OLD = "F5-41-1-1"
NEW = "F4-5-1-1"
HELD = Reason(code=ReasonCode.HELD, params={"message": "Container đang bị giữ."})
IN_PROGRESS_REFUSED = "Lệnh đang ở trạng thái Đang làm; không chuyển RTG được."
SUSPENDED_REFUSED = (
    "Lệnh tạm dừng khi đang làm (container có thể đang trên RTG); không chuyển RTG "
    "được."
)


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg07() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def rtg09() -> Equipment:
    return create_equipment("RTG-09", blocks=("F4",))


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))


@pytest.fixture
def admin() -> Client:
    return client_of(Role.DISPATCHER_ADMIN)


@pytest.fixture
def on_07(rtg07) -> Client:
    return operator_on(rtg07)[0]


@pytest.fixture
def on_09(rtg09) -> Client:
    return operator_on(rtg09)[0]


def act(client: Client, order: WorkOrderView, action: str):
    guard = {"target_version": order.target_version, "rtg_id": order.rtg_id}
    return post(client, f"/api/work-orders/{order.id}/{action}", guard)


def reassign(client: Client, order: WorkOrderView, rtg: Equipment):
    body = {"rtg_id": rtg.pk, "version": order.version, "reason": "Ô sang block F4"}
    return post(client, f"/api/work-orders/{order.id}/reassign", body)


def started(
    actor: Actor,
    driver: Client,
    kind: OrderKind = OrderKind.YARD_IN,
    serial: int = 1,
    target: str = OLD,
) -> WorkOrderView:
    """Lệnh đưa container vào bãi mà lái của `driver` đã bấm "Bắt đầu"."""
    box = create_container(container_number(serial), vgm_kg=20_000)
    order = move_to(actor, create(actor, box, target, kind).order, RELEASED)
    ok(act(driver, order, "start"))
    return view(order.id)


def moved(admin: Client, order: WorkOrderView, target: str = NEW) -> WorkOrderView:
    """Điều độ sửa ô đích của lệnh sang `target`."""
    ok(retarget(admin, order, target))
    return view(order.id)


def not_yours(response) -> None:
    body = refused(response, ErrorCode.PERMISSION_DENIED)
    assert body["message"] == "Lệnh này không thuộc RTG của bạn trong ca hiện tại."


def queue_modes(client: Client) -> dict[int, str]:
    items = ok(client.get("/api/work-orders/queue"))["items"]
    return {item["id"]: item["reassign"] for item in items}


@pytest.mark.parametrize("kind", KINDS)
def test_started_order_goes_back_to_released_on_the_new_rtg(  # noqa: PLR0913, PLR0917
    admin,
    actor,
    on_07,
    rtg07,
    rtg09,
    kind,
):
    order = moved(admin, started(actor, on_07, kind))
    assert order.status is IN_PROGRESS
    assert order.target_change is not None

    body = ok(reassign(admin, order, rtg09))

    assert (body["status"], body["rtg_code"]) == ("RELEASED", "RTG-09")
    assert body["version"] == order.version + 1
    row = WorkOrder.objects.get(pk=order.id)
    assert (row.status, row.suspended_from) == ("RELEASED", None)
    assert (row.rtg_id, row.rtg_pinned) == (rtg09.pk, True)
    assert (row.started_by_id, row.started_at) == (None, None)
    assert row.target_change is None
    # Ô đích và claim giữ nguyên.
    assert view(order.id).target == S(NEW)
    assert row.target_version == order.target_version
    claim = reserved_at(NEW)
    assert claim is not None
    assert claim.holder_order_id == order.id
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_REASSIGN")
    assert (entry.before["status"], entry.after["status"]) == (
        "IN_PROGRESS",
        "RELEASED",
    )
    assert (entry.before["rtg_id"], entry.after["rtg_id"]) == (rtg07.pk, rtg09.pk)
    assert entry.before["started_by"] is not None
    assert entry.before["started_at"] is not None
    assert (entry.after["started_by"], entry.after["started_at"]) == (None, None)
    assert entry.reason == "Ô sang block F4"


@pytest.mark.parametrize("kind", KINDS)
def test_the_new_driver_finishes_the_order_at_the_new_slot(  # noqa: PLR0913, PLR0917
    admin,
    actor,
    on_07,
    on_09,
    rtg09,
    kind,
):
    order = moved(admin, started(actor, on_07, kind))
    ok(reassign(admin, order, rtg09))

    ok(act(on_09, view(order.id), "start"))
    body = ok(act(on_09, view(order.id), "complete"))

    assert body["outcome"] == "DONE"
    assert Container.objects.get(pk=order.container_id).stage == "IN_YARD"
    assert yard_services.occupied_slots([order.container_id]) == {
        order.container_id: S(NEW),
    }
    event = OperationEvent.objects.get(order_id=order.id)
    assert event.equipment_id == rtg09.pk


def test_the_old_driver_is_refused_and_can_start_another_order(
    admin,
    actor,
    on_07,
    rtg09,
):
    order = moved(admin, started(actor, on_07))
    waiting = transfer(actor, 2, "F5-31-1-1", "F5-45-1-1")
    ok(reassign(admin, order, rtg09))
    before = written()

    # Cabin cũ chưa tải lại (giá trị bảo vệ cũ), và cả khi đã có giá trị mới.
    for seen in (order, view(order.id)):
        for action in ("complete", "start", "ack-target"):
            not_yours(act(on_07, seen, action))
        not_yours(incident(on_07, seen))

    assert written() == before
    cabin = ok(on_07.get("/api/cabin/orders"))
    assert cabin["current"]["id"] == waiting.id
    assert cabin["count"] == 1
    assert ok(act(on_07, waiting, "start"))["outcome"] == "STARTED"


def test_suspended_order_stays_suspended_then_is_released_on_the_new_rtg(
    admin,
    actor,
    on_07,
    on_09,
    rtg09,
):
    order = started(actor, on_07)
    suspend([order.id], HELD)
    order = moved(admin, view(order.id))
    assert (order.status, order.suspended_from) == (SUSPENDED, IN_PROGRESS)
    assert queue_modes(admin)[order.id] == "RESTART"

    body = ok(reassign(admin, order, rtg09))

    assert body["status"] == "SUSPENDED"
    row = WorkOrder.objects.get(pk=order.id)
    assert (row.status, row.suspended_from) == ("SUSPENDED", "RELEASED")
    assert row.suspend_reasons
    assert (row.started_by_id, row.started_at) == (None, None)
    # Lái RTG cũ báo sự cố: câu "không thuộc RTG", không phải câu về trạng thái.
    before = written()
    for seen in (order, view(order.id)):
        not_yours(incident(on_07, seen))
    assert written() == before
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_REASSIGN")
    assert (entry.before["suspended_from"], entry.after["suspended_from"]) == (
        "IN_PROGRESS",
        "RELEASED",
    )

    unsuspend(order.id, ReasonCode.HELD, order.id)

    after = view(order.id)
    assert (after.status, after.rtg_id) == (RELEASED, rtg09.pk)
    assert ok(act(on_09, after, "start"))["outcome"] == "STARTED"


@pytest.mark.parametrize("paused", [False, True])
def test_rtg_still_covering_the_target_block_keeps_the_order(
    admin,
    actor,
    on_07,
    rtg09,
    paused,
):
    order = moved(admin, started(actor, on_07), "F5-45-1-1")
    if paused:
        suspend([order.id], HELD)
        order = view(order.id)
    assert queue_modes(admin)[order.id] == "LOCKED"
    before = written()

    body = refused(reassign(admin, order, rtg09), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (SUSPENDED_REFUSED if paused else IN_PROGRESS_REFUSED)
    assert written() == before


@pytest.mark.parametrize("kind", [OrderKind.TRANSFER, OrderKind.RESHUFFLE])
def test_other_kinds_keep_their_rtg_in_another_block(
    admin,
    actor,
    on_07,
    rtg09,
    kind,
):
    """Lệnh dời, đảo làm việc ở block nguồn: ô đích ở block khác là bình thường."""
    box = placed(1, "F5-31-1-1")
    order = move_to(actor, create(actor, box, OLD, kind).order, RELEASED)
    ok(act(on_07, order, "start"))
    order = moved(admin, view(order.id))
    assert queue_modes(admin)[order.id] == "LOCKED"
    before = written()

    body = refused(reassign(admin, order, rtg09), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == IN_PROGRESS_REFUSED
    assert written() == before


def test_queue_reports_how_each_order_can_be_reassigned(
    admin,
    actor,
    on_07,
    on_09,
    rtg09,
):
    outside = moved(admin, started(actor, on_07))
    inside = started(actor, on_09, serial=2, target="F4-9-1-1")
    waiting = transfer(actor, 3, "F5-31-1-1", "F5-45-1-1")
    planned = create(actor, placed(4, "F5-33-1-1"), "F5-47-1-1").order

    assert queue_modes(admin) == {
        outside.id: "RESTART",
        inside.id: "LOCKED",
        waiting.id: "ALLOWED",
        planned.id: "ALLOWED",
    }

    # Chuyển xong: lệnh chưa bắt đầu, chuyển tiếp được như mọi lệnh đã phát hành.
    ok(reassign(admin, outside, rtg09))
    assert queue_modes(admin)[outside.id] == "ALLOWED"


def test_started_orders_add_no_queue_queries(admin, actor, on_07):
    def queries() -> int:
        with CaptureQueriesContext(connection) as captured:
            ok(admin.get("/api/work-orders/queue"))
        return len(captured.captured_queries)

    moved(admin, started(actor, on_07))
    small = queries()
    for serial in range(2, 6):
        # RTG gán tay không phụ trách block nào: lệnh bắt đầu rồi vẫn chuyển được.
        spare = create_equipment(f"RTG-1{serial}")
        box = create_container(container_number(serial), vgm_kg=20_000)
        target = f"F5-{41 + 4 * serial}-1-1"
        order = create(actor, box, target, OrderKind.YARD_IN).order
        order = move_to(actor, order, RELEASED)
        ok(reassign(admin, order, spare))
        move_to(actor, view(order.id), IN_PROGRESS)

    assert queries() == small
    assert list(queue_modes(admin).values()) == ["RESTART"] * 5
