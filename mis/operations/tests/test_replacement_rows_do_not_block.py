"""Dòng của kế hoạch thay thế chưa duyệt không chặn việc thật (retro Epic 6, B2/R2).

Tàu đổi lịch sinh kế hoạch thay thế chờ duyệt; mỗi dòng là bản sao một lệnh cũ chưa bắt
đầu. Lệnh dỡ cũ làm xong, container đã vào bãi, thì bản sao không được tính là "lệnh
đang hoạt động" của container: lấy hàng, "Dời container" (bộ chọn ô và tạo lệnh) và
chuỗi đảo chuyển đi tiếp như thường. Giữ nguyên: lệnh cũ còn hoạt động vẫn chặn kèm mã
của nó; kế hoạch thay thế đã duyệt là lệnh thật nên chặn. Duyệt kế hoạch thay thế sau đó
hủy bản sao và không đụng lệnh mới. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import ok
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.plans import succeed_job
from mis.operations.tests.test_held_load_release import approved_plan
from mis.operations.tests.test_held_load_release import in_yard
from mis.operations.tests.test_reshuffle_chain import apply as apply_reshuffle
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import expire
from mis.operations.tests.test_reshuffle_chain import job_of
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.operations.tests.test_transfer_api import check_slot
from mis.operations.tests.test_transfer_api import list_slots
from mis.operations.tests.test_transfer_api import post_transfer
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.operations.tests.test_vessel_plan_replacement import change_schedule
from mis.operations.tests.test_vessel_plan_replacement import later_cutoff
from mis.operations.tests.test_vessel_plan_replacement import proposed_replacement
from mis.operations.tests.test_vessel_plan_replacement import replacement_of

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.operations.models import VesselPlan

pytestmark = pytest.mark.django_db

BOTTOM = "F7-20-1-1"
TOP = "F7-20-1-2"
OTHER = "F7-22-1-1"
TARGET = "F7-24-1-1"
PROPOSED = ("F7-5-1-1", "F7-5-2-1")


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    create_equipment("RTG-07", blocks=("F7",))
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage() -> VesselVisit:
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture(autouse=True)
def below(_yard) -> Container:
    """Container nhập ở `BOTTOM`, dưới ô `TOP` của container dỡ đầu tiên."""
    return placed(9, BOTTOM, direction="IMPORT", customs_status="CLEARED")


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def rescheduled(
    voyage: VesselVisit,
    actor: Actor,
    admin: Client,
) -> tuple[VesselPlan, list[Container]]:
    """Kế hoạch dỡ hai container (ô `TOP`, `OTHER`) đã duyệt, rồi tàu đổi lịch: kế hoạch
    thay thế đã có ô đề xuất, chờ duyệt. Trả (kế hoạch cũ, hai container)."""
    boxes = [
        discharge_box(serial, voyage, customs_status="CLEARED") for serial in (1, 2)
    ]
    plan = make_plan(voyage, boxes)
    mip = {boxes[0].pk: S(TOP), boxes[1].pk: S(OTHER)}
    apply_plan(plan, succeed_job(plan, mip))
    ok(approve(admin, plan))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, PROPOSED)
    assert replacement.status == "PENDING_APPROVAL"
    return plan, boxes


def discharged(plan: VesselPlan, box: Container, slot: str) -> None:
    """Lái RTG làm xong lệnh dỡ cũ của `box`: container vào bãi ở `slot`, dòng bản sao
    trong kế hoạch thay thế vẫn chờ duyệt."""
    [old] = [order for order in plan_orders(plan) if order.container_id == box.pk]
    assert complete(start(view(old.pk))).status.value == "DONE"
    assert source_of(box) == slot
    assert copy_of(plan, box).status == "PENDING_APPROVAL"


def copy_of(plan: VesselPlan, box: Container) -> WorkOrder:
    """Dòng bản sao của `box` trong kế hoạch thay thế mới nhất của `plan`."""
    return WorkOrder.objects.get(vessel_plan=replacement_of(plan), container=box)


def transferred(admin: Client, box: Container, target: str) -> dict[str, Any]:
    """Lệnh "Dời container" của D5 tạo được (201); trả body."""
    response = post_transfer(admin, box, target)
    assert response.status_code == HTTPStatus.CREATED, response.content
    return response.json()


def pickup(actor: Actor, box: Container) -> services.PickupOrder:
    return run(lambda: services.ensure_pickup_order(actor, box.pk))


# ---------------------------------------------------------------------------
# Lệnh cũ đã xong: bản sao chờ duyệt không chặn.
# ---------------------------------------------------------------------------


def test_discharged_container_can_be_picked_up_and_the_copy_is_cancelled_on_approval(
    voyage,
    actor,
    admin,
):
    """Duyệt kế hoạch thay thế sau khi đã có lệnh lấy ra: bản sao bị hủy, lệnh lấy ra
    giữ nguyên và làm tới cùng; dòng còn lại của kế hoạch được duyệt."""
    plan, (box, other) = rescheduled(voyage, actor, admin)
    discharged(plan, box, TOP)

    outcome = pickup(actor, box)

    order = view(outcome.order_id)
    assert outcome.created is True
    assert (order.kind.value, order.status.value) == ("YARD_OUT", "RELEASED")

    ok(approve(admin, replacement_of(plan)))

    assert copy_of(plan, box).status == "CANCELLED"
    assert copy_of(plan, other).status == "RELEASED"
    after = view(order.id)
    assert (after.status, after.version) == (order.status, order.version)
    assert complete(start(after)).status.value == "DONE"
    box.refresh_from_db()
    assert box.stage == "ON_TRUCK"


def test_approval_after_the_container_left_the_yard(voyage, actor, admin):
    """Xe đã lấy xong container (không còn ô nào) rồi Điều độ mới duyệt kế hoạch thay
    thế: duyệt được, bản sao bị hủy, dòng còn lại phát hành."""
    plan, (box, other) = rescheduled(voyage, actor, admin)
    discharged(plan, box, TOP)
    order = view(pickup(actor, box).order_id)
    assert complete(start(order)).status.value == "DONE"

    ok(approve(admin, replacement_of(plan)))

    assert copy_of(plan, box).status == "CANCELLED"
    assert copy_of(plan, other).status == "RELEASED"
    assert view(order.id).status.value == "DONE"
    box.refresh_from_db()
    assert box.stage == "ON_TRUCK"


def test_discharged_container_can_be_transferred(voyage, actor, admin):
    """Bộ chọn ô (cả bay và mã gõ tay) rồi tạo lệnh dời; duyệt sau đó không đụng lệnh
    dời."""
    plan, (box, _) = rescheduled(voyage, actor, admin)
    discharged(plan, box, TOP)

    ok(list_slots(admin, box, "F7", 24))
    assert ok(check_slot(admin, box, TARGET))["eligible"] is True
    created = transferred(admin, box, TARGET)

    claim = reserved_at(TARGET)
    assert claim is not None
    order = WorkOrder.objects.get(pk=claim.holder_order_id)
    assert (order.code, order.kind, order.status) == (
        created["code"],
        "TRANSFER",
        "RELEASED",
    )

    ok(approve(admin, replacement_of(plan)))

    assert copy_of(plan, box).status == "CANCELLED"
    assert view(order.pk).status.value == "RELEASED"
    assert reserved_at(TARGET).holder_order_id == order.pk


def test_reshuffle_chain_moves_a_discharged_container(voyage, actor, admin, below):
    """Container vừa dỡ nằm trên container cần lấy: job đảo chuyển áp dụng được, dời nó
    đi rồi lệnh lấy ra phát hành."""
    plan, (box, _) = rescheduled(voyage, actor, admin)
    discharged(plan, box, TOP)
    order = view(pickup(actor, below).order_id)
    assert order.blocked_reason.code.value == "BURIED"
    job = job_of(order)
    expire(job)

    result = apply_reshuffle(order, job)

    assert result.outcome.value == "CHAIN_CREATED"
    [step] = chain(order)
    assert step.container_id == box.pk
    assert complete(start(step)).status.value == "DONE"
    assert source_of(box) != TOP
    assert view(order.id).status.value == "RELEASED"

    ok(approve(admin, replacement_of(plan)))

    assert copy_of(plan, box).status == "CANCELLED"
    assert view(order.id).status.value == "RELEASED"


def test_container_of_a_cancelled_load_order_can_be_transferred(voyage, actor, admin):
    """Lệnh xếp cũ bị hủy khi kế hoạch thay thế chờ duyệt: container dời được; duyệt sau
    đó hủy bản sao, giữ lệnh dời."""
    box = in_yard(3, voyage, customs_status="CLEARED")
    plan = approved_plan(voyage, actor, box)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    old = view(WorkOrder.objects.get(vessel_plan=plan, container=box).pk)
    services.cancel_order(actor, old.id, old.version, "Hãng tàu rút container")
    assert copy_of(plan, box).status == "PENDING_APPROVAL"

    created = transferred(admin, box, "F5-30-1-1")
    ok(approve(admin, replacement_of(plan)))

    assert copy_of(plan, box).status == "CANCELLED"
    order = WorkOrder.objects.get(code=created["code"])
    assert order.status == "RELEASED"
    assert reserved_at("F5-30-1-1").holder_order_id == order.pk


# ---------------------------------------------------------------------------
# Giữ nguyên: lệnh thật vẫn chặn.
# ---------------------------------------------------------------------------


def test_the_old_order_still_blocks_with_its_own_code(voyage, actor, admin):
    """Lệnh cũ chưa xong: vẫn 409, nêu mã lệnh cũ chứ không phải mã bản sao."""
    plan, (box, _) = rescheduled(voyage, actor, admin)
    [old, _] = plan_orders(plan)

    for call in (
        lambda: services.list_transfer_slots(box.pk, "F7", 24),
        lambda: services.check_transfer_slot(box.pk, TARGET),
        lambda: pickup(actor, box),
    ):
        error = refused(call)
        assert error.code == ErrorCode.CONTAINER_HAS_ORDER
        assert old.code in error.message
        assert copy_of(plan, box).code not in error.message


def test_rows_of_an_approved_replacement_block(voyage, actor, admin):
    """Duyệt rồi thì dòng của kế hoạch thay thế là lệnh thật: chặn kèm mã của nó."""
    plan, (box, _) = rescheduled(voyage, actor, admin)
    ok(approve(admin, replacement_of(plan)))
    row = copy_of(plan, box)
    assert row.status == "RELEASED"

    for call in (
        lambda: services.list_transfer_slots(box.pk, "F7", 24),
        lambda: services.check_transfer_slot(box.pk, TARGET),
        lambda: pickup(actor, box),
    ):
        error = refused(call)
        assert error.code == ErrorCode.CONTAINER_HAS_ORDER
        assert row.code in error.message
