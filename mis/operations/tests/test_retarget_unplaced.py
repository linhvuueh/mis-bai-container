"""Retro Epic 6 B1 (R1, R10): "Sửa ô đích" và bộ chọn ô của nó cho lệnh đưa container
vào bãi (`DISCHARGE`, `YARD_IN`) khi container chưa vào bãi; sang block khác thì chọn
lại RTG; dòng chưa phát hành của kế hoạch tàu (kể cả kế hoạch thay thế) bị từ chối.

Bãi có 24 block mặc định; RTG-07 phụ trách F5, RTG-03 phụ trách F4, F6 chưa có RTG. Giờ
máy chủ đóng băng ở 10:00 ngày 30/11/2026. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import login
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
from mis.operations.tests.orders import run
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

UNPLACED_KINDS = [OrderKind.DISCHARGE, OrderKind.YARD_IN]
OLD = "F5-30-1-1"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def other_rtg() -> Equipment:
    return create_equipment("RTG-03", blocks=("F4",))


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(name="Điều độ Một", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def admin(dispatcher) -> Client:
    return login(dispatcher)


@pytest.fixture
def operator(rtg) -> Client:
    client, _ = operator_on(rtg)
    return client


def released(actor: Actor, kind: OrderKind, target: str = OLD) -> WorkOrderView:
    """Lệnh `kind` đã phát hành của một lượt `EXPECTED`, giữ ô `target`."""
    box = create_container(container_number(1), vgm_kg=20_000)
    return move_to(actor, create(actor, box, target, kind).order, RELEASED)


def slots_path(order_id: int, rest: str) -> str:
    return f"/api/work-orders/{order_id}/{rest}"


@pytest.mark.parametrize("kind", UNPLACED_KINDS)
def test_slot_taken_incident_is_resolved_from_picker_to_completion(
    admin,
    operator,
    actor,
    kind,
):
    """Cả luồng R1: báo "Ô đích đã có container" → bộ chọn ô → lưu → làm xong."""
    order = released(actor, kind)
    ok(incident(operator, order, "SLOT_TAKEN"))

    body = ok(admin.get(slots_path(order.id, "target-slots?block=f5&bay=30")))

    assert body["container"]["id"] == order.container_id
    assert body["container"]["slot"] is None
    by_code = {item["slot"]["code"]: item for item in body["slots"]}
    assert by_code[OLD]["state"] == "EMPTY"
    assert by_code[OLD]["eligible"] is True
    assert "SOURCE" not in {item["state"] for item in body["slots"]}
    checked = ok(
        admin.get(slots_path(order.id, "target-slots/check?slot=F5-34-1-1")),
    )
    assert checked["eligible"] is True

    saved = ok(retarget(admin, view(order.id), "F5-34-1-1"))

    assert saved["status"] == "RELEASED"
    after = view(order.id)
    assert after.suspend_reasons == ()
    assert after.rtg_id == order.rtg_id  # cùng block: giữ RTG
    claim = reserved_at("F5-34-1-1")
    assert claim is not None
    assert claim.holder_order_id == order.id
    assert reserved_at(OLD) is None
    change = WorkOrder.objects.get(pk=order.id).target_change
    assert change is not None
    assert change["from"] == OLD

    for action in ("ack-target", "start", "complete"):
        current = view(order.id)
        guard = {"target_version": current.target_version, "rtg_id": current.rtg_id}
        ok(post(operator, slots_path(order.id, action), guard))
    assert Container.objects.get(pk=order.container_id).stage == "IN_YARD"
    placed_claim = SlotClaim.objects.get(container_id=order.container_id)
    assert (placed_claim.kind, placed_claim.bay) == ("OCCUPIED", 34)


def test_picker_still_shows_the_source_when_the_container_is_already_in_the_yard(
    admin,
    rtg,
    actor,
):
    """Sửa tồn bãi đã đặt container vào ô: bộ chọn ô vẫn có ô nguồn như trước."""
    order = released(actor, OrderKind.YARD_IN)
    run(
        lambda: yard_services.place(
            actor,
            container_id=order.container_id,
            slot=S("F5-31-1-1"),
            cause=EventCause.SEED,
        ),
    )

    body = ok(admin.get(slots_path(order.id, "target-slots?block=F5&bay=31")))

    assert body["container"]["slot"]["code"] == "F5-31-1-1"
    assert body["slots"][0]["state"] == "SOURCE"


@pytest.mark.parametrize("kind", UNPLACED_KINDS)
def test_moving_to_another_block_picks_the_rtg_of_that_block(
    admin,
    rtg,
    other_rtg,
    actor,
    kind,
):
    order = released(actor, kind)
    assert order.rtg_id == rtg.pk

    ok(retarget(admin, order, "F4-5-1-1"))

    row = WorkOrder.objects.get(pk=order.id)
    assert row.rtg_id == other_rtg.pk
    assert row.rtg_pinned is False
    # Lái RTG mới chưa từng biết ô cũ: không phải bấm "Đã xem".
    assert row.target_change is None
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_RETARGET")
    assert entry.before["rtg_id"] == rtg.pk
    assert entry.after["rtg_id"] == other_rtg.pk


def test_incident_resolved_in_another_block_resumes_on_the_new_rtg(
    admin,
    operator,
    other_rtg,
    actor,
):
    order = released(actor, OrderKind.DISCHARGE)
    ok(incident(operator, order, "SLOT_TAKEN"))

    ok(retarget(admin, view(order.id), "F4-5-1-1"))

    after = view(order.id)
    assert after.status is RELEASED
    assert after.rtg_id == other_rtg.pk


def test_moving_to_a_block_without_an_rtg_leaves_the_order_without_one(
    admin,
    rtg,
    actor,
):
    """Lệnh hiện ở "Cần xử lý" là chưa có RTG, không nằm lại ở RTG của block cũ."""
    order = released(actor, OrderKind.YARD_IN)

    ok(retarget(admin, order, "F6-5-1-1"))

    assert view(order.id).rtg_id is None
    items = ok(admin.get("/api/work-orders/attention"))["items"]
    assert [(item["order"]["id"], item["kind"]) for item in items] == [
        (order.id, "NO_RTG"),
    ]


def test_a_pinned_rtg_is_kept_in_another_block(admin, rtg, other_rtg, actor):
    order = released(actor, OrderKind.YARD_IN)
    spare = create_equipment("RTG-09", blocks=())
    services.reassign_order(actor, order.id, spare.pk, order.version, "Gán tay")

    ok(retarget(admin, view(order.id), "F4-5-1-1"))

    row = WorkOrder.objects.get(pk=order.id)
    assert (row.rtg_id, row.rtg_pinned) == (spare.pk, True)
    assert row.target_change is not None


def test_a_started_order_keeps_its_rtg_in_another_block(
    admin,
    operator,
    rtg,
    other_rtg,
    actor,
):
    """AD-9: chỉ lệnh chưa bắt đầu được chọn lại RTG, kể cả khi lệnh đang làm bị tạm
    dừng vì sự cố."""
    order = move_to(actor, released(actor, OrderKind.DISCHARGE), IN_PROGRESS)
    ok(incident(operator, order, "SLOT_TAKEN"))

    ok(retarget(admin, view(order.id), "F4-5-1-1"))

    after = view(order.id)
    assert after.status is IN_PROGRESS
    assert after.rtg_id == rtg.pk
    assert WorkOrder.objects.get(pk=order.id).target_change is not None


def _warnings(client, order_id: int, block: str) -> set[str | None]:
    """Cảnh báo của mọi ô một bay và của một ô gõ tay ở `block`."""
    bay = ok(client.get(slots_path(order_id, f"target-slots?block={block}&bay=5")))
    one = ok(
        client.get(slots_path(order_id, f"target-slots/check?slot={block}-5-1-1")),
    )
    return {item["warning"] for item in bay["slots"]} | {one["warning"]}


@pytest.mark.parametrize("paused", [False, True])
def test_picker_warns_when_a_started_order_leaves_the_blocks_of_its_rtg(
    admin,
    operator,
    other_rtg,
    actor,
    paused,
):
    order = move_to(actor, released(actor, OrderKind.DISCHARGE), IN_PROGRESS)
    if paused:
        ok(incident(operator, order, "SLOT_TAKEN"))

    assert _warnings(admin, order.id, "f4") == {
        (
            "Lệnh đã bắt đầu nên vẫn do RTG-07 làm, nhưng RTG-07 không phụ trách block "
            'F4. Lưu ô xong, bấm "Chuyển RTG" ở Hàng đợi để giao lệnh cho RTG khác.'
        ),
    }
    assert _warnings(admin, order.id, "F5") == {None}


def test_picker_does_not_warn_when_the_rtg_follows_the_block(
    admin,
    rtg,
    other_rtg,
    actor,
):
    """Lệnh chưa bắt đầu được chọn lại RTG; lệnh dời làm việc ở block nguồn."""
    waiting = released(actor, OrderKind.YARD_IN)
    moving = move_to(actor, transfer(actor, 2, "F5-31-1-1", "F5-34-1-1"), IN_PROGRESS)

    assert _warnings(admin, waiting.id, "F4") == {None}
    assert _warnings(admin, moving.id, "F4") == {None}


def test_a_transfer_keeps_the_rtg_of_its_source_block(admin, rtg, other_rtg, actor):
    order = transfer(actor, 1, "F5-31-1-1", OLD)

    ok(retarget(admin, order, "F4-5-1-1"))

    assert view(order.id).rtg_id == rtg.pk


def test_an_unreleased_order_gets_its_rtg_at_release(admin, rtg, other_rtg, actor):
    box = create_container(container_number(1), vgm_kg=20_000)
    order = create(actor, box, OLD, OrderKind.YARD_IN).order

    ok(retarget(admin, order, "F4-5-1-1"))

    planned = view(order.id)
    assert planned.rtg_id is None
    assert move_to(actor, planned, RELEASED).rtg_id == other_rtg.pk


def test_picker_reports_why_a_slot_is_refused_for_an_unplaced_container(
    admin,
    rtg,
    actor,
):
    """Ô có container (HC-1), ô lơ lửng (HC-2), ô tựa lên lệnh đang tạm dừng."""
    order = released(actor, OrderKind.DISCHARGE)
    placed(2, "F5-34-1-1")
    paused = move_to(actor, transfer(actor, 3, "F5-33-1-1", "F5-34-2-1"), SUSPENDED)

    body = ok(admin.get(slots_path(order.id, "target-slots?block=F5&bay=34")))

    codes = {
        item["slot"]["code"]: [issue["code"] for issue in item["violations"]]
        for item in body["slots"]
    }
    assert "HC-1" in codes["F5-34-1-1"]
    assert "HC-2" in codes["F5-34-3-2"]
    assert codes["F5-34-2-2"] == ["ORDER_BLOCKED"]
    checked = ok(
        admin.get(slots_path(order.id, "target-slots/check?slot=F5-34-2-2")),
    )
    assert checked["eligible"] is False
    assert paused.code in checked["violations"][0]["message"]


def test_an_unreleased_plan_row_is_edited_in_the_plan_only(admin, actor):
    """D5 cũng liệt kê dòng dỡ chờ duyệt: sửa từ đó sẽ lách luật của kế hoạch tàu (kế
    hoạch thay thế, gỡ cảnh báo của dòng), nên bị từ chối kèm câu chỉ chỗ sửa."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    apply_plan(plan, expire_job(plan))
    [row] = plan_orders(plan)
    assert row.status == "PENDING_APPROVAL"
    before = written()

    for response in (
        admin.get(slots_path(row.pk, "target-slots?block=F5&bay=30")),
        admin.get(slots_path(row.pk, f"target-slots/check?slot={OLD}")),
        retarget(admin, view(row.pk), OLD),
    ):
        body = refused(response, ErrorCode.INVALID_TRANSITION)
        assert plan.code in body["message"]
        assert "Kế hoạch tàu" in body["message"]

    assert written() == before


def test_rows_of_an_open_replacement_plan_are_refused(admin, actor):
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    apply_plan(plan, expire_job(plan))
    voyage.refresh_from_db()
    services.update_vessel_visit(
        actor,
        voyage.pk,
        VesselVisitChanges(
            version=voyage.version,
            cutoff=(voyage.cutoff + timedelta(minutes=30)).isoformat(),
        ),
    )
    replacement = VesselPlan.objects.get(supersedes=plan)
    [row] = plan_orders(replacement)
    before = written()

    for response in (
        admin.get(slots_path(row.pk, "target-slots?block=F5&bay=30")),
        admin.get(slots_path(row.pk, f"target-slots/check?slot={OLD}")),
        retarget(admin, view(row.pk), OLD),
    ):
        body = refused(response, ErrorCode.INVALID_TRANSITION)
        assert replacement.code in body["message"]

    assert written() == before
