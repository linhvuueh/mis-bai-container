"""Lệnh dev `reset_e2e_work_orders` (story 4.3 phần A): xóa lệnh tác nghiệp của
container e2e (số `EZEU`, `EZGU`, `EZIU`, `EZYU`) sau khi nhả claim giữ chỗ, gỡ đánh dấu
lấy đi và gỡ cạnh phụ thuộc; chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO
from typing import TYPE_CHECKING

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))


def e2e_placed(serial: int, code: str, owner: str = "EZE") -> Container:
    box = create_container(container_number(serial, owner), vgm_kg=20_000)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=box.pk,
            slot=S(code),
            cause=EventCause.SEED,
        ),
    )
    return box


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_work_orders", stdout=out)
    return out.getvalue()


def test_deletes_e2e_orders_after_releasing_their_claims(settings, actor):
    settings.DEBUG = True
    below_box = e2e_placed(1, "F5-31-1-1", owner="EZG")
    above_box = e2e_placed(2, "F5-32-1-1", owner="EZY")
    below = move_to(actor, create(actor, below_box, "F6-12-1-1").order, RELEASED)
    # Lệnh e2e thứ hai tựa lên ô giữ chỗ của lệnh đầu (cạnh STACK, PROTECT).
    above = move_to(actor, create(actor, above_box, "F6-12-1-2").order, RELEASED)
    # Lệnh không phải e2e: giữ nguyên.
    other_box = placed(3, "F5-33-1-1")
    other = move_to(actor, create(actor, other_box, "F6-13-1-1").order, RELEASED)
    # `serves` trỏ tới lệnh e2e (PROTECT): được gỡ.
    WorkOrder.objects.filter(pk=other.id).update(serves_id=below.id)
    assert OrderDependency.objects.filter(order_id=above.id).exists()

    output = _run()

    assert list(WorkOrder.objects.values_list("pk", flat=True)) == [other.id]
    assert WorkOrder.objects.get(pk=other.id).serves_id is None
    assert not OrderDependency.objects.exists()
    assert reserved_at("F6-12-1-1") is None
    assert reserved_at("F6-12-1-2") is None
    assert reserved_at("F6-13-1-1").holder_order_id == other.id
    assert leaving_of(below_box) is None
    assert leaving_of(above_box) is None
    assert leaving_of(other_box) == other.id
    # Container không dời; mỗi lệnh e2e được hủy qua lõi (nhật ký kèm lý do).
    assert SlotClaim.objects.filter(kind="OCCUPIED").count() == 3  # noqa: PLR2004
    cancelled = AuditEntry.objects.filter(action="WORK_ORDER_CANCEL")
    assert sorted(cancelled.values_list("object_id", "reason")) == [
        (below.id, "Dọn dữ liệu e2e"),
        (above.id, "Dọn dữ liệu e2e"),
    ]
    assert (
        f"Đã xóa 2 lệnh tác nghiệp e2e ({', '.join(sorted([below.code, above.code]))})."
        in output
    )


def test_a_gated_in_gate_order_is_cancelled_and_deleted_too(settings, actor):
    """Retro Epic 5 A2: API không hủy được lệnh cổng của xe đã vào cổng, nhưng dọn e2e
    vẫn hủy (`cleanup=True`) rồi xóa nó."""
    settings.DEBUG = True
    box = e2e_placed(1, "F5-31-1-1", owner="EZG")
    order = move_to(actor, create(actor, box, "F6-12-1-1").order, RELEASED)
    WorkOrder.objects.filter(pk=order.id).update(
        origin=OrderOrigin.GATE.value,
        gated_in_at=timezone.now(),
    )

    _run()

    assert not WorkOrder.objects.filter(pk=order.id).exists()
    assert reserved_at("F6-12-1-1") is None
    assert leaving_of(box) is None
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_CANCEL")
    assert entry.reason == "Dọn dữ liệu e2e"

def test_a_non_e2e_order_resting_on_an_e2e_reservation_is_suspended(settings, actor):
    """Cạnh STACK non-e2e → e2e (PROTECT): lệnh hủy lệnh e2e qua lõi nên lệnh kia mất
    chỗ tựa và bị tạm dừng `HC_2` như mọi lần hủy, cạnh được gỡ."""
    settings.DEBUG = True
    e2e = move_to(
        actor,
        create(actor, e2e_placed(1, "F5-31-1-1"), "F6-12-1-1").order,
        RELEASED,
    )
    other = move_to(
        actor,
        create(actor, placed(2, "F5-32-1-1"), "F6-12-1-2").order,
        RELEASED,
    )
    assert OrderDependency.objects.filter(order_id=other.id, depends_on_id=e2e.id)

    _run()

    assert not OrderDependency.objects.exists()
    left = WorkOrder.objects.get()
    assert left.pk == other.id
    assert left.status == "SUSPENDED"
    assert [reason["code"] for reason in left.suspend_reasons] == ["HC_2"]
    assert reserved_at("F6-12-1-2").holder_order_id == other.id


def test_finished_orders_are_deleted_too_so_the_visit_can_go(settings, actor):
    """Lệnh đã hủy vẫn giữ lượt bằng PROTECT: lệnh xóa cả lệnh đó."""
    settings.DEBUG = True
    box = e2e_placed(1, "F5-31-1-1", owner="EZI")
    order = create(actor, box, "F6-12-1-1").order
    services.cancel_order(actor, order.id, order.version, "Thử")

    _run()

    assert not WorkOrder.objects.exists()


def test_only_e2e_prefixes_match(settings, actor):
    settings.DEBUG = True
    lookalike = placed(1, "F5-31-1-1")  # TCXU…
    order = create(actor, lookalike, "F6-12-1-1").order

    output = _run()

    assert list(WorkOrder.objects.values_list("pk", flat=True)) == [order.id]
    assert "Không có lệnh tác nghiệp e2e nào để xóa." in output


def test_refuses_when_debug_is_off(settings, actor):
    settings.DEBUG = False
    box = e2e_placed(1, "F5-31-1-1")
    move_to(actor, create(actor, box, "F6-12-1-1").order, RELEASED)

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert WorkOrder.objects.count() == 1
    assert reserved_at("F6-12-1-1") is not None
