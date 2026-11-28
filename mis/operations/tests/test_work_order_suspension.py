"""Tạm dừng, CASCADE và gỡ lý do của lệnh (story 4.2 phần B): `suspend_core`,
`unsuspend_core`, lệnh `orphaned` tự tạm dừng, `transition_core` từ chối vào hay ra
`SUSPENDED`, khóa NOWAIT.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F5, F6 là khu xuất); container đặt vào ô
qua `yard.services.place`. Bất biến claim của phần A kiểm sau mọi test.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest
from django.db import connections
from django.db import transaction

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from mis.common.actors import Actor

pytestmark = pytest.mark.django_db

RELEASED = OrderStatus.RELEASED
SUSPENDED = OrderStatus.SUSPENDED
PLANNING = OrderStatus.PLANNING
HC_5 = Reason(code=ReasonCode.HC_5, params={"message": "Vi phạm HC-5: …"})


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


def released(actor: Actor, serial: int, source: str, target: str):
    return move_to(actor, create(actor, placed(serial, source), target).order, RELEASED)


def depends(order_id: int, on: int) -> None:
    """Cạnh phụ thuộc ghi thẳng bằng ORM (lệnh chưa phát hành không có claim nên
    `reserve` không sinh cạnh)."""
    OrderDependency.objects.create(order_id=order_id, depends_on_id=on, cause="STACK")


def reasons(order_id: int) -> list[tuple[str, int]]:
    return [
        (reason.code.value, reason.root) for reason in view(order_id).suspend_reasons
    ]


def actions(order_id: int) -> list[str]:
    return list(
        AuditEntry.objects.filter(object_type="WorkOrder", object_id=order_id)
        .order_by("pk")
        .values_list("action", flat=True),
    )


@pytest.fixture
def chain(actor):
    """B và C đã phát hành, C tựa lên ô giữ chỗ của B (cạnh C→B); D ở PLANNING, phụ
    thuộc C."""
    b = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    c = released(actor, 2, "F5-32-2-1", "F6-12-3-2")
    d = create(actor, placed(3, "F5-33-2-1"), "F6-12-3-3").order
    depends(d.id, c.id)
    edges = OrderDependency.objects.filter(order_id=c.id)
    assert list(edges.values_list("depends_on_id", flat=True)) == [b.id]
    return b, c, d


# ---------------------------------------------------------------------------
# Bảng I/O của spec.
# ---------------------------------------------------------------------------


def test_io_orphaned_order_is_suspended_when_the_order_below_is_cancelled(actor):
    a = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    b = released(actor, 2, "F5-32-2-1", "F6-12-3-2")

    outcome = services.cancel_order(actor, a.id, a.version, "Đổi kế hoạch")

    assert outcome.orphaned == (b.id,)
    after = view(b.id)
    assert after.status is SUSPENDED
    assert after.suspended_from is RELEASED
    assert after.version == b.version + 1
    (reason,) = after.suspend_reasons
    assert reason.code is ReasonCode.HC_2
    assert reason.root == b.id
    assert reason.params["order_code"] == a.code
    assert actions(b.id)[-1] == "WORK_ORDER_SUSPEND"
    entry = AuditEntry.objects.filter(object_id=b.id).order_by("pk").last()
    assert entry.before["status"] == "RELEASED"
    assert entry.after["status"] == "SUSPENDED"
    assert entry.after["suspend_reasons"][0]["code"] == "HC_2"
    # Lệnh tạm dừng vẫn giữ claim.
    assert reserved_at("F6-12-3-2").holder_order_id == b.id


def test_io_cascade_reaches_dependents_transitively(chain):
    b, c, d = chain

    changed = suspend([b.id], HELD_REASON)

    assert changed == (b.id, c.id, d.id)
    assert view(b.id).status is SUSPENDED
    assert reasons(b.id) == [("HELD", b.id)]
    after_c = view(c.id)
    assert after_c.status is SUSPENDED
    assert after_c.suspended_from is RELEASED
    assert reasons(c.id) == [("CASCADE", b.id)]
    assert after_c.suspend_reasons[0].params["root_code"] == b.code
    after_d = view(d.id)
    assert after_d.status is PLANNING
    assert after_d.blocked_reason.code is ReasonCode.CASCADE
    assert after_d.blocked_reason.root == b.id
    assert after_d.version == d.version + 1
    assert actions(d.id)[-1] == "WORK_ORDER_BLOCK"


def test_io_releasing_the_root_lifts_its_cascade(chain):
    b, c, d = chain
    suspend([b.id], HELD_REASON)
    versions = {order_id: view(order_id).version for order_id in (b.id, c.id, d.id)}

    outcome = unsuspend(b.id, ReasonCode.HELD, b.id)

    assert outcome.order.status is RELEASED
    assert outcome.order.suspended_from is None
    after_c = view(c.id)
    assert after_c.status is RELEASED
    assert after_c.suspend_reasons == ()
    assert after_c.suspended_from is None
    assert view(d.id).blocked_reason is None
    assert {order_id: view(order_id).version for order_id in versions} == {
        order_id: version + 1 for order_id, version in versions.items()
    }
    assert actions(c.id)[-1] == "WORK_ORDER_UNSUSPEND"


def test_io_order_with_another_reason_stays_suspended(chain):
    b, c, _ = chain
    suspend([b.id], HELD_REASON)
    suspend([c.id], HC_5)
    assert reasons(c.id) == [("CASCADE", b.id), ("HC_5", c.id)]

    unsuspend(b.id, ReasonCode.HELD, b.id)

    after_c = view(c.id)
    assert after_c.status is SUSPENDED
    assert after_c.suspended_from is RELEASED
    assert reasons(c.id) == [("HC_5", c.id)]

    # Gỡ lý do cuối: C về RELEASED.
    unsuspend(c.id, ReasonCode.HC_5, c.id)
    assert view(c.id).status is RELEASED


def test_io_manual_transition_into_or_out_of_suspended_is_refused(actor):
    order = released(actor, 1, "F5-31-2-1", "F6-12-3-1")

    error = refused(
        lambda: services.transition_order(actor, order.id, SUSPENDED, order.version),
    )
    assert error.code == ErrorCode.INVALID_TRANSITION

    suspend([order.id], HELD_REASON)
    suspended = view(order.id)
    error = refused(
        lambda: services.transition_order(
            actor,
            order.id,
            RELEASED,
            suspended.version,
        ),
    )
    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "Tạm dừng chỉ qua" in error.message
    assert view(order.id).status is SUSPENDED


def test_manual_transition_straight_to_released_is_refused(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    error = refused(
        lambda: services.transition_order(actor, order.id, RELEASED, order.version),
    )

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "chỉ qua phát hành" in error.message
    assert view(order.id).status is PLANNING


# ---------------------------------------------------------------------------
# Các nhánh khác.
# ---------------------------------------------------------------------------


def test_suspending_again_with_the_same_reason_writes_nothing(actor):
    order = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    suspend([order.id], HELD_REASON)
    before = view(order.id)
    count = AuditEntry.objects.count()

    assert suspend([order.id], HELD_REASON) == ()

    assert view(order.id) == before
    assert AuditEntry.objects.count() == count


def test_in_progress_order_resumes_to_in_progress(actor):
    order = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    order = move_to(actor, order, OrderStatus.IN_PROGRESS)

    suspend([order.id], HELD_REASON)
    assert view(order.id).suspended_from is OrderStatus.IN_PROGRESS

    assert unsuspend(
        order.id,
        ReasonCode.HELD,
        order.id,
    ).order.status is (OrderStatus.IN_PROGRESS)


def test_cascade_follows_the_order_served(actor):
    reshuffle = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    served = released(actor, 2, "F5-32-2-1", "F6-13-3-1")
    WorkOrder.objects.filter(pk=reshuffle.id).update(serves_id=served.id)

    suspend([reshuffle.id], HELD_REASON)

    assert reasons(served.id) == [("CASCADE", reshuffle.id)]


def test_unreleased_order_gets_a_blocked_reason_and_no_suspension(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    other = released(actor, 2, "F5-32-2-1", "F6-13-3-1")
    depends(other.id, order.id)

    suspend([order.id], HELD_REASON)

    after = view(order.id)
    assert after.status is PLANNING
    assert after.blocked_reason.code is ReasonCode.HELD
    # Lệnh chưa phát hành không lan CASCADE.
    assert view(other.id).suspend_reasons == ()
    # Gỡ được cả `blocked_reason`.
    unsuspend(order.id, ReasonCode.HELD, order.id)
    assert view(order.id).blocked_reason is None


def test_unsuspending_a_reason_it_does_not_have_writes_nothing(actor):
    order = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    count = AuditEntry.objects.count()

    outcome = unsuspend(order.id, ReasonCode.HELD, order.id)

    assert outcome.order == view(order.id)
    assert outcome.order.version == order.version
    assert AuditEntry.objects.count() == count


def test_unsuspending_a_missing_order_is_404():
    error = refused(lambda: unsuspend(999_999_999, ReasonCode.HELD, 1))

    assert error.code == ErrorCode.NOT_FOUND


def test_cancelling_a_suspended_root_lifts_its_cascade_and_orphans_its_dependent(
    chain,
    actor,
):
    b, c, d = chain
    suspend([b.id], HELD_REASON)
    suspended_b = view(b.id)

    services.cancel_order(actor, b.id, suspended_b.version, "Đổi kế hoạch")

    after_b = view(b.id)
    assert after_b.status is OrderStatus.CANCELLED
    assert after_b.suspend_reasons == ()
    # C mất chỗ tựa (HC_2) và không còn CASCADE của B.
    after_c = view(c.id)
    assert after_c.status is SUSPENDED
    assert reasons(c.id) == [("HC_2", c.id)]
    # `blocked_reason` CASCADE của B ở D được gỡ, thay bằng CASCADE của C (C vẫn tạm
    # dừng, D phụ thuộc C).
    blocked = view(d.id).blocked_reason
    assert blocked.code is ReasonCode.CASCADE
    assert blocked.root == c.id
    assert blocked.params["root_code"] == c.code


def test_lifting_a_root_keeps_blocked_dependents_blocked_by_another_root(chain):
    b, c, d = chain
    suspend([b.id], HELD_REASON)
    suspend([c.id], HC_5)
    assert view(d.id).blocked_reason.root == b.id

    unsuspend(b.id, ReasonCode.HELD, b.id)

    # C còn HC_5: D vẫn bị chặn, gốc là C.
    assert view(d.id).blocked_reason.root == c.id
    unsuspend(c.id, ReasonCode.HC_5, c.id)
    assert view(d.id).blocked_reason is None


def test_cancelling_a_blocked_unreleased_order_clears_its_blocked_reason(chain, actor):
    b, _, d = chain
    suspend([b.id], HELD_REASON)
    blocked = view(d.id)
    assert blocked.blocked_reason.root == b.id

    cancelled = services.cancel_order(
        actor, d.id, blocked.version, "Đổi kế hoạch",
    ).order

    assert cancelled.status is OrderStatus.CANCELLED
    assert cancelled.blocked_reason is None
    assert WorkOrder.objects.get(pk=d.id).blocked_reason == {}
    entries = actions(d.id)

    unsuspend(b.id, ReasonCode.HELD, b.id)

    assert view(d.id).version == cancelled.version
    assert actions(d.id) == entries


def test_cascade_passes_through_an_unreleased_order_in_the_middle(chain, actor):
    b, _, d = chain
    e = released(actor, 4, "F5-34-2-1", "F6-13-3-1")
    depends(e.id, d.id)

    suspend([b.id], HELD_REASON)

    assert view(d.id).blocked_reason.root == b.id
    after_e = view(e.id)
    assert after_e.status is SUSPENDED
    assert reasons(e.id) == [("CASCADE", b.id)]

    unsuspend(b.id, ReasonCode.HELD, b.id)

    assert view(e.id).status is RELEASED
    assert reasons(e.id) == []
    assert view(d.id).blocked_reason is None


def test_blocked_reason_changes_are_logged_as_block_and_unblock(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    suspend([order.id], HELD_REASON)
    unsuspend(order.id, ReasonCode.HELD, order.id)

    assert actions(order.id)[-2:] == ["WORK_ORDER_BLOCK", "WORK_ORDER_UNBLOCK"]


# ---------------------------------------------------------------------------
# Khóa NOWAIT lệnh `orphaned`.
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_io_orphaned_order_locked_elsewhere_gives_conflict_retry(actor):
    a = released(actor, 1, "F5-31-2-1", "F6-12-3-1")
    b = released(actor, 2, "F5-32-2-1", "F6-12-3-2")
    before = {order_id: view(order_id) for order_id in (a.id, b.id)}
    count = AuditEntry.objects.count()
    holding = threading.Event()
    done = threading.Event()

    def hold() -> None:
        try:
            with transaction.atomic():
                list(WorkOrder.objects.select_for_update().filter(pk=b.id))
                holding.set()
                done.wait(timeout=30)
        finally:
            connections.close_all()

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(timeout=10)
        error = refused(
            lambda: services.cancel_order(actor, a.id, a.version, "Đổi kế hoạch"),
        )
    finally:
        done.set()
        thread.join(timeout=30)
    assert not thread.is_alive(), "Luồng bị treo."

    assert error.code == ErrorCode.CONFLICT_RETRY
    assert {order_id: view(order_id) for order_id in before} == before
    assert AuditEntry.objects.count() == count
