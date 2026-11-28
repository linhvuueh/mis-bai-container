"""Hàm trợ giúp cho test lệnh tác nghiệp (story 4.2): tạo, chuyển, phát hành lệnh và
bất biến claim (AD-6, AD-9)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.rules.events import EventCause
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import ORDER_TARGET
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import HOLDS_TARGET
from mis.operations.rules.work_order import UNRELEASED
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import TargetSource
from mis.yard import services as yard_services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.common.actors import Actor
    from mis.containers.models import Container

S = Slot.parse
TRANSFER = OrderKind.TRANSFER
MANUAL = TargetSource.MANUAL
RELEASED = OrderStatus.RELEASED
SUSPENDED = OrderStatus.SUSPENDED
HELD_REASON = Reason(code=ReasonCode.HELD, params={"message": "Thử"})


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def assert_claims_match_orders() -> None:
    """Bất biến (AD-6, AD-9): lệnh ở `HOLDS_TARGET` có ô đích thì có đúng một claim
    `RESERVED` cùng ô, cùng container, `holder_order_id` là lệnh; lệnh ngoài tập đó thì
    không có claim; mọi claim `RESERVED` thuộc một lệnh."""
    reserved = list(SlotClaim.objects.filter(kind="RESERVED").select_related("block"))
    orders = list(WorkOrder.objects.select_related("target_block"))
    for order in orders:
        held = [claim for claim in reserved if claim.holder_order_id == order.pk]
        if order.status in HOLDS_TARGET and order.target_block_id is not None:
            assert len(held) == 1, order.code
            (claim,) = held
            assert CLAIM_SLOT.to_slot(claim, claim.block.code) == ORDER_TARGET.to_slot(
                order,
                order.target_block.code,
            ), order.code
            assert claim.container_id == order.container_id
        else:
            assert held == [], order.code
    assert {claim.holder_order_id for claim in reserved} <= {
        order.pk for order in orders
    }


def placed(serial: int, code: str, **values: Any) -> Container:
    box = create_container(container_number(serial), **{"vgm_kg": 20_000, **values})
    run(
        lambda: yard_services.place(
            user_actor(UserFactory.create()),
            container_id=box.pk,
            slot=S(code),
            cause=EventCause.SEED,
        ),
    )
    return box


def create(
    actor: Actor,
    container: Container,
    target: str | None,
    kind: OrderKind = TRANSFER,
) -> services.OrderOutcome:
    return services.create_order(
        actor,
        kind,
        container.pk,
        OrderOrigin.DISPATCHER,
        None if target is None else S(target),
        None if target is None else MANUAL,
    )


def move_to(
    actor: Actor,
    order: services.WorkOrderView,
    *statuses: OrderStatus,
) -> services.WorkOrderView:
    """Đưa lệnh qua các trạng thái: vào `RELEASED` từ lệnh chưa phát hành qua
    `release_order` (phải đạt), vào `SUSPENDED` qua `suspend_orders` (lý do `HELD`),
    ra `SUSPENDED` về `suspended_from` qua `unsuspend_order`; còn lại
    `transition_order`."""
    for status in statuses:
        if status is RELEASED and order.status in UNRELEASED:
            outcome = services.release_order(actor, order.id, order.version)
            assert outcome.released, outcome.order.blocked_reason
            order = outcome.order
        elif status is SUSPENDED:
            suspend([order.id], HELD_REASON)
            order = view(order.id)
        elif order.status is SUSPENDED and status is order.suspended_from:
            order = unsuspend(order.id, HELD_REASON.code, order.id).order
        else:
            order = services.transition_order(
                actor,
                order.id,
                status,
                order.version,
            ).order
    return order


def suspend(order_ids: list[int], reason: Reason) -> tuple[int, ...]:
    """`suspend_orders` với tác nhân SYSTEM (như tạm dừng tự động)."""
    return services.suspend_orders(order_ids, reason, actor=SYSTEM)


def unsuspend(order_id: int, code: ReasonCode, root: int) -> services.OrderOutcome:
    """`unsuspend_order` với tác nhân SYSTEM."""
    return services.unsuspend_order(order_id, code, root, actor=SYSTEM)


def view(order_id: int) -> services.WorkOrderView:
    """Lệnh đọc lại từ CSDL."""
    return services._view(WorkOrder.objects.get(pk=order_id))  # noqa: SLF001


def refused(call: Callable[[], object]) -> DomainError:
    with pytest.raises(DomainError) as caught:
        call()
    return caught.value


def reserved_at(code: str) -> SlotClaim | None:
    slot = S(code)
    return SlotClaim.objects.filter(
        kind="RESERVED",
        block__code=slot.block_code,
        **CLAIM_SLOT.lookup(slot),
    ).first()


def leaving_of(container: Container) -> int | None:
    return SlotClaim.objects.get(container=container, kind="OCCUPIED").leaving_order_id


def row(order: services.WorkOrderView) -> dict[str, Any]:
    return WorkOrder.objects.filter(pk=order.id).values().get()
