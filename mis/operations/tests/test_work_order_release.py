"""Phát hành lệnh (story 4.2 phần B): `release_order` kiểm HC của ô đích, điều kiện,
bị đè; chọn RTG (`pick_rtg`, Equipment `FOR SHARE`); bị chặn thì ở lại với
`blocked_reason`, không ném lỗi.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F5, F6 là khu xuất); container đặt vào ô
qua `yard.services.place`. Bất biến claim của phần A kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.catalog.models import Equipment
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.common.actors import Actor
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

RELEASED = OrderStatus.RELEASED
PLANNING = OrderStatus.PLANNING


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


def placed_with(serial: int, code: str, **values: Any) -> Container:
    box = create_container(container_number(serial), **values)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=box.pk,
            slot=S(code),
            cause=EventCause.SEED,
        ),
    )
    return box


def release(actor: Actor, order: services.WorkOrderView) -> services.OrderOutcome:
    return services.release_order(actor, order.id, order.version)


def last_action(order_id: int) -> AuditEntry:
    return (
        AuditEntry.objects.filter(object_type="WorkOrder", object_id=order_id)
        .order_by("pk")
        .last()
    )


# ---------------------------------------------------------------------------
# Bảng I/O của spec.
# ---------------------------------------------------------------------------


def test_io_release_picks_the_active_rtg_of_the_source_block(actor):
    rtg = create_equipment("RTG-07", blocks=("F5",))
    create_equipment("RTG-08", blocks=("F6",))
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    outcome = release(actor, order)

    assert outcome.released is True
    assert outcome.order.status is RELEASED
    assert outcome.order.rtg_id == rtg.pk
    assert outcome.order.blocked_reason is None
    assert outcome.order.version == order.version + 1
    assert reserved_at("F6-12-3-1").holder_order_id == order.id
    entry = last_action(order.id)
    assert entry.action == "WORK_ORDER_RELEASE"
    assert entry.before["status"] == "PLANNING"
    assert entry.after["status"] == "RELEASED"
    assert entry.after["rtg_id"] == rtg.pk
    assert entry.after["rtg_pinned"] is False


def test_yard_in_picks_the_rtg_of_the_target_block(actor):
    create_equipment("RTG-07", blocks=("F5",))
    rtg = create_equipment("RTG-08", blocks=("F6",))
    incoming = create_container(container_number(1), vgm_kg=20_000)
    order = create(actor, incoming, "F6-12-3-1", kind=OrderKind.YARD_IN).order

    assert release(actor, order).order.rtg_id == rtg.pk


@pytest.mark.parametrize("status", ["ACTIVE", "MAINTENANCE"])
def test_io_no_active_rtg_releases_without_an_rtg(actor, status):
    if status == "MAINTENANCE":
        create_equipment("RTG-07", status="MAINTENANCE", blocks=("F5",))
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    outcome = release(actor, order)

    assert outcome.released is True
    assert outcome.order.status is RELEASED
    assert outcome.order.rtg_id is None


def test_pinned_rtg_is_kept_on_release(actor):
    create_equipment("RTG-07", blocks=("F5",))
    pinned = create_equipment("RTG-09")
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    WorkOrder.objects.filter(pk=order.id).update(rtg=pinned, rtg_pinned=True)

    outcome = release(actor, view(order.id))

    assert outcome.order.rtg_id == pinned.pk
    assert outcome.order.rtg_pinned is True


def test_io_buried_container_stays_planning_without_a_claim(actor):
    box = placed(1, "F5-31-2-1")
    placed(2, "F5-31-2-2")
    order = create(actor, box, "F6-12-3-1").order

    outcome = release(actor, order)

    assert outcome.released is False
    assert outcome.order.status is PLANNING
    blocked = outcome.order.blocked_reason
    assert blocked.code is ReasonCode.BURIED
    assert blocked.root == order.id
    assert blocked.params["above"] == ["F5-31-2-2"]
    assert outcome.order.version == order.version + 1
    assert reserved_at("F6-12-3-1") is None
    entry = last_action(order.id)
    assert entry.action == "WORK_ORDER_BLOCK"
    assert entry.after["blocked_reason"]["code"] == "BURIED"
    assert entry.after["status"] == "PLANNING"


def test_release_after_the_container_on_top_is_gone_clears_the_blocked_reason(actor):
    box = placed(1, "F5-31-2-1")
    top = placed(2, "F5-31-2-2")
    order = release(actor, create(actor, box, "F6-12-3-1").order).order
    run(
        lambda: yard_services.remove(
            SYSTEM,
            container_id=top.pk,
            exit_via=YardExit.TRUCK,
            cause=EventCause.CORRECTION,
        ),
    )

    outcome = release(actor, order)

    assert outcome.released is True
    assert outcome.order.blocked_reason is None
    assert WorkOrder.objects.get(pk=order.id).blocked_reason == {}


def test_io_held_load_order_gets_held_with_its_reasons(actor):
    box = placed_with(1, "F5-31-2-1", vgm_kg=20_000, customs_status="NOT_CLEARED")
    order = create(actor, box, None, kind=OrderKind.LOAD).order

    outcome = release(actor, order)

    assert outcome.released is False
    blocked = outcome.order.blocked_reason
    assert blocked.code is ReasonCode.HELD
    assert [item["code"] for item in blocked.params["held_reasons"]] == [
        "NOT_CLEARED",
    ]


def test_eligible_load_order_releases(actor):
    box = placed_with(
        1,
        "F5-31-2-1",
        vgm_kg=20_000,
        seal_no="SL-01",
        customs_status="CLEARED",
    )
    order = create(actor, box, None, kind=OrderKind.LOAD).order

    assert release(actor, order).released is True


def test_load_order_of_a_container_not_in_the_yard_is_held(actor):
    """Story 6.4: lệnh `LOAD` mà container chưa vào bãi (đã thông quan, đủ điều kiện
    xếp) không phát hành: `HELD` kèm `NOT_IN_YARD`, trước khi xét điều kiện xếp."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    box = create_container(
        container_number(1),
        vessel_visit=voyage,
        vgm_kg=20_000,
        seal_no="SL-01",
        customs_status="CLEARED",
    )
    [order] = plan_orders(make_plan(voyage, [], load=[box]))
    # Bỏ lý do lúc tạo: kiểm phát hành tự kiểm lại container đã vào bãi chưa.
    WorkOrder.objects.filter(pk=order.pk).update(blocked_reason={})

    outcome = services.release_order(actor, order.pk, order.version)

    assert outcome.released is False
    assert outcome.order.status is OrderStatus.PENDING_APPROVAL
    blocked = outcome.order.blocked_reason
    assert blocked.code is ReasonCode.HELD
    assert blocked.root == order.pk
    assert [item["code"] for item in blocked.params["held_reasons"]] == [
        "NOT_IN_YARD",
    ]
    assert last_action(order.pk).action == "WORK_ORDER_BLOCK"


def test_yard_out_needs_delivery_eligibility(actor):
    box = placed_with(1, "F5-31-2-1", direction="EXPORT", customs_status="CLEARED")
    order = create(actor, box, None, kind=OrderKind.YARD_OUT).order
    box.alerts.create(kind="SEAL_MISMATCH", detail="Lệch seal.", data={})

    outcome = release(actor, order)

    assert outcome.released is False
    assert [
        item["code"] for item in outcome.order.blocked_reason.params["held_reasons"]
    ] == [
        "OPEN_ALERT",
    ]


def test_io_target_just_taken_by_another_order_is_hc1(actor):
    first = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    second = create(actor, placed(2, "F5-32-2-1"), "F6-12-3-1").order
    move_to(actor, first, RELEASED)

    outcome = release(actor, second)

    assert outcome.released is False
    assert outcome.order.status is PLANNING
    blocked = outcome.order.blocked_reason
    assert blocked.code is ReasonCode.HC_1
    assert blocked.params["slot"] == "F6-12-3-1"
    assert "Vi phạm HC-1" in blocked.params["message"]
    assert reserved_at("F6-12-3-1").holder_order_id == first.id


def test_hc_is_checked_before_held_and_buried(actor):
    box = placed_with(1, "F5-31-2-1", vgm_kg=20_000, customs_status="NOT_CLEARED")
    placed(2, "F5-31-2-2")
    blocker = create(actor, placed(3, "F5-33-2-1"), "F6-12-3-1").order
    move_to(actor, blocker, RELEASED)
    order = create(actor, box, "F6-12-3-1").order

    assert release(actor, order).order.blocked_reason.code is ReasonCode.HC_1


def test_pending_approval_order_keeps_its_claim_on_release(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    pending = services.transition_order(
        actor,
        order.id,
        OrderStatus.PENDING_APPROVAL,
        order.version,
    ).order
    seq = reserved_at("F6-12-3-1").seq

    outcome = release(actor, pending)

    assert outcome.released is True
    assert reserved_at("F6-12-3-1").seq == seq


def test_release_of_a_released_order_is_invalid_transition(actor):
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
    )

    error = refused(lambda: release(actor, order))

    assert error.code == ErrorCode.INVALID_TRANSITION


def test_release_with_a_stale_version_is_refused(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    error = refused(lambda: services.release_order(actor, order.id, order.version + 1))

    assert error.code == ErrorCode.STALE_VERSION
    assert view(order.id).status is PLANNING


def test_cascade_block_stays_while_its_root_is_suspended(actor):
    root = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
    )
    order = create(actor, placed(2, "F5-32-2-1"), "F6-13-3-1").order
    OrderDependency.objects.create(
        order_id=order.id, depends_on_id=root.id, cause="STACK",
    )
    suspend([root.id], HELD_REASON)
    assert view(order.id).blocked_reason.root == root.id

    outcome = release(actor, view(order.id))

    assert outcome.released is False
    assert outcome.order.blocked_reason.code is ReasonCode.CASCADE
    assert outcome.order.blocked_reason.root == root.id


def test_io_blocked_held_then_root_suspended_stays_blocked_cascade_on_release(actor):
    """(a) Lệnh đã bị chặn HELD thì CASCADE không vào được ô `blocked_reason`; gỡ HELD
    rồi phát hành vẫn không đi được khi lệnh phía trên còn tạm dừng."""
    root = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
    )
    middle = move_to(
        actor,
        create(actor, placed(2, "F5-32-2-1"), "F6-12-3-2").order,
        RELEASED,
    )
    order = create(actor, placed(3, "F5-33-2-1"), "F6-12-3-3").order
    OrderDependency.objects.create(
        order_id=order.id, depends_on_id=middle.id, cause="STACK",
    )
    suspend([order.id], HELD_REASON)
    suspend([root.id], HELD_REASON)
    assert view(order.id).blocked_reason.code is ReasonCode.HELD
    unsuspend(order.id, ReasonCode.HELD, order.id)

    outcome = release(actor, view(order.id))

    assert outcome.released is False
    assert outcome.order.status is PLANNING
    blocked = outcome.order.blocked_reason
    assert (blocked.code, blocked.root) == (ReasonCode.CASCADE, root.id)
    assert reserved_at("F6-12-3-3") is None

    # Gỡ gốc: mục CASCADE được gỡ, phát hành đi được.
    unsuspend(root.id, ReasonCode.HELD, root.id)
    assert view(order.id).blocked_reason is None
    assert release(actor, view(order.id)).released is True


def test_io_release_onto_a_suspended_orders_claim_is_blocked_cascade(actor):
    """(b) Ô đích tựa lên claim giữ chỗ của lệnh đang tạm dừng (claim vẫn giữ): chưa có
    cạnh phụ thuộc, `rests_on` dự kiến cho biết lệnh phía trên."""
    below = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
    )
    suspend([below.id], HELD_REASON)
    order = create(actor, placed(2, "F5-32-2-1"), "F6-12-3-2").order

    outcome = release(actor, order)

    assert outcome.released is False
    blocked = outcome.order.blocked_reason
    assert (blocked.code, blocked.root) == (ReasonCode.CASCADE, below.id)
    assert blocked.params["root_code"] == below.code
    assert reserved_at("F6-12-3-2") is None
    assert not OrderDependency.objects.filter(order_id=order.id).exists()

    unsuspend(below.id, ReasonCode.HELD, below.id)
    assert view(order.id).blocked_reason is None
    assert release(actor, view(order.id)).released is True
    assert OrderDependency.objects.filter(
        order_id=order.id,
        depends_on_id=below.id,
    ).exists()


@pytest.mark.parametrize(
    "kind",
    [OrderKind.TRANSFER, OrderKind.YARD_IN, OrderKind.DISCHARGE],
    ids=str,
)
def test_release_without_a_target_is_refused_for_kinds_that_need_one(actor, kind):
    box = (
        placed(1, "F5-31-2-1")
        if kind is OrderKind.TRANSFER
        else create_container(container_number(1), vgm_kg=20_000)
    )
    order = create(actor, box, None, kind=kind).order
    count = AuditEntry.objects.count()

    error = refused(lambda: release(actor, order))

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert error.fields == {"target": ["Lệnh chưa có ô đích."]}
    assert view(order.id) == order
    assert AuditEntry.objects.count() == count


# ---------------------------------------------------------------------------
# Khóa: Equipment `FOR SHARE` sau khóa Container.
# ---------------------------------------------------------------------------


def test_release_reads_the_rtg_for_share_after_locking_the_container(actor):
    create_equipment("RTG-07", blocks=("F5",))
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    with CaptureQueriesContext(connection) as queries:
        release(actor, order)

    sql = [query["sql"] for query in queries.captured_queries]

    def first(predicate: Callable[[str], bool]) -> int:
        return next(index for index, text in enumerate(sql) if predicate(text))

    container = first(
        lambda text: 'FROM "containers_container"' in text and "FOR UPDATE" in text,
    )
    equipment = first(
        lambda text: Equipment._meta.db_table in text and "FOR SHARE" in text,  # noqa: SLF001
    )
    assert container < equipment
