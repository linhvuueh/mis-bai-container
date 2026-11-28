"""Lệnh tác nghiệp (story 4.2 phần A): `create_order`, `transition_order`,
`cancel_order` và `_set_target` của `operations.services`.

Mọi dòng của bảng I/O trong spec, cộng bất biến claim (kiểm sau mọi test), đồng thời
(hai lệnh giữ cùng ô) và thứ tự khóa (WorkOrder, rồi block, rồi Container).

Bãi có 24 block mặc định ghi thẳng bằng ORM (F5, F6 là khu xuất); container đặt vào ô
qua `yard.services.place`.
"""

from __future__ import annotations

import re
import threading
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.db import connections
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import ORDER_TARGET
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import HOLDS_TARGET
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import TargetSource
from mis.yard import services as yard_services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.common.actors import Actor
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

S = Slot.parse
TRANSFER = OrderKind.TRANSFER
MANUAL = TargetSource.MANUAL
RELEASED = OrderStatus.RELEASED
IN_PROGRESS = OrderStatus.IN_PROGRESS
SUSPENDED = OrderStatus.SUSPENDED
DONE = OrderStatus.DONE
CANCELLED = OrderStatus.CANCELLED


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


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN))


def placed(serial: int, code: str) -> Container:
    box = create_container(container_number(serial), vgm_kg=20_000)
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
    for status in statuses:
        order = services.transition_order(actor, order.id, status, order.version).order
    return order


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


# ---------------------------------------------------------------------------
# Bảng I/O của spec.
# ---------------------------------------------------------------------------


def test_io_create_transfer_then_release(actor):
    box = placed(1, "F5-31-2-1")

    created = create(actor, box, "F6-12-3-1")
    order = created.order

    assert re.fullmatch(r"L-\d{6}", order.code)
    assert order.status is OrderStatus.PLANNING
    assert order.kind is TRANSFER
    assert order.origin is OrderOrigin.DISPATCHER
    assert order.target == S("F6-12-3-1")
    assert order.target_source is MANUAL
    assert order.target_version == 1
    assert order.version == 1
    assert created.orphaned == ()
    assert row(order)["created_by_id"] == actor.id
    assert leaving_of(box) == order.id
    # Ở PLANNING: có ô đích nhưng chưa có claim RESERVED.
    assert reserved_at("F6-12-3-1") is None
    assert_claims_match_orders()

    released = move_to(actor, order, RELEASED)

    assert released.status is RELEASED
    assert released.version == 2
    assert released.target_version == 1
    claim = reserved_at("F6-12-3-1")
    assert claim is not None
    assert claim.holder_order_id == order.id
    assert claim.container_id == box.pk
    assert leaving_of(box) == order.id
    entries = AuditEntry.objects.filter(object_id=order.id, object_type="WorkOrder")
    assert list(entries.order_by("pk").values_list("action", "object_code")) == [
        ("WORK_ORDER_CREATE", order.code),
        ("WORK_ORDER_STATUS", order.code),
    ]
    status_entry = entries.get(action="WORK_ORDER_STATUS")
    assert status_entry.before["status"] == "PLANNING"
    assert status_entry.after["status"] == "RELEASED"
    assert status_entry.after["target"] == "F6-12-3-1"


def test_io_planning_order_with_a_target_holds_no_claim(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    assert row(order)["target_bay"] == 12  # noqa: PLR2004
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()


def test_io_slot_just_taken_is_slot_taken_and_the_loser_writes_nothing(actor):
    first = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    second = create(actor, placed(2, "F5-32-2-1"), "F6-12-3-1").order
    move_to(actor, first, RELEASED)
    before = row(second)
    audit_count = AuditEntry.objects.count()

    error = refused(lambda: move_to(actor, second, RELEASED))

    assert error.code == ErrorCode.SLOT_TAKEN
    assert error.message == "Ô F6-12-3-1 vừa được gán cho lệnh khác. Chọn ô khác."
    assert row(second) == before
    assert AuditEntry.objects.count() == audit_count
    assert reserved_at("F6-12-3-1").holder_order_id == first.id


def test_io_stacked_reservation_rests_on_the_order_below(actor):
    a = move_to(actor, create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order, RELEASED)
    b = move_to(actor, create(actor, placed(2, "F5-32-2-1"), "F6-12-3-2").order, RELEASED)

    def edges() -> list[tuple[int, int, str]]:
        return list(
            OrderDependency.objects.values_list("order_id", "depends_on_id", "cause"),
        )

    assert edges() == [(b.id, a.id, "STACK")]
    assert reserved_at("F6-12-3-2").seq > reserved_at("F6-12-3-1").seq

    # Chuyển trạng thái giữ nguyên ô: cạnh vẫn còn.
    b = move_to(actor, b, IN_PROGRESS)
    assert edges() == [(b.id, a.id, "STACK")]

    # Hủy B: claim nhả, không còn cạnh nào của B.
    services.cancel_order(actor, b.id, b.version, "Đổi kế hoạch")
    assert not OrderDependency.objects.filter(order_id=b.id).exists()


def test_cancelling_the_order_below_orphans_the_order_on_top_and_drops_its_edge(
    actor,
):
    a = move_to(actor, create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order, RELEASED)
    b = move_to(actor, create(actor, placed(2, "F5-32-2-1"), "F6-12-3-2").order, RELEASED)

    outcome = services.cancel_order(actor, a.id, a.version, "Đổi kế hoạch")

    assert outcome.orphaned == (b.id,)
    assert not OrderDependency.objects.filter(order_id=b.id, depends_on_id=a.id).exists()


def test_create_returns_the_orders_orphaned_by_marking_the_container_leaving(actor):
    box = placed(1, "F5-31-2-1")
    incoming = create_container(container_number(2), vgm_kg=20_000)
    yard_in = move_to(
        actor,
        create(actor, incoming, "F5-31-2-2", kind=OrderKind.YARD_IN).order,
        RELEASED,
    )

    created = create(actor, box, "F6-12-3-1")

    assert created.orphaned == (yard_in.id,)
    assert leaving_of(box) == created.order.id


def test_non_leaving_order_for_a_container_with_an_active_order_is_refused(actor):
    incoming = create_container(container_number(2), vgm_kg=20_000)
    first = create(actor, incoming, "F6-12-3-1", kind=OrderKind.YARD_IN).order
    count = WorkOrder.objects.count()

    error = refused(
        lambda: create(actor, incoming, "F6-13-3-1", kind=OrderKind.YARD_IN),
    )

    assert error.code == ErrorCode.CONTAINER_HAS_ORDER
    assert error.message == (
        f"Container {incoming.number} đã có lệnh {first.code} đang hoạt động."
    )
    assert WorkOrder.objects.count() == count

    # Lệnh cũ đã hủy thì tạo được lệnh mới.
    services.cancel_order(actor, first.id, first.version, "Nhầm ô")
    create(actor, incoming, "F6-13-3-1", kind=OrderKind.YARD_IN)


def test_optional_reason_of_a_transition_is_recorded(actor):
    first = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    second = create(actor, placed(2, "F5-32-2-1"), "F6-13-3-1").order

    services.transition_order(actor, first.id, RELEASED, first.version, "  x  ")
    services.transition_order(actor, second.id, RELEASED, second.version, "   ")

    reasons = dict(
        AuditEntry.objects.filter(action="WORK_ORDER_STATUS").values_list(
            "object_id",
            "reason",
        ),
    )
    assert reasons == {first.id: "x", second.id: ""}


def test_system_actor_creates_an_order_without_created_by():
    order = create(SYSTEM, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    assert row(order)["created_by_id"] is None


def test_io_moving_a_target_with_an_order_resting_on_it_orphans_that_order(actor):
    a = move_to(actor, create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order, RELEASED)
    b = move_to(actor, create(actor, placed(2, "F5-32-2-1"), "F6-12-3-2").order, RELEASED)
    new = S("F6-20-1-1")

    def retarget() -> tuple[int, ...]:
        order = services._lock_order(a.id, [new])  # noqa: SLF001
        return services._set_target(order, new, MANUAL)  # noqa: SLF001

    orphaned = run(retarget)

    assert orphaned == (b.id,)
    moved = row(a)
    assert (moved["target_bay"], moved["target_row"], moved["target_tier"]) == (20, 1, 1)
    assert moved["target_version"] == a.target_version + 1
    assert reserved_at("F6-12-3-1") is None
    assert reserved_at("F6-20-1-1").holder_order_id == a.id
    # Claim của B vẫn ở ô cũ (phần B tạm dừng B).
    assert reserved_at("F6-12-3-2").holder_order_id == b.id


def test_io_reserving_on_a_leaving_container_is_hc2_and_writes_nothing(actor):
    below = placed(1, "F5-31-2-1")
    create(actor, below, "F6-12-3-1")
    incoming = create_container(container_number(2), vgm_kg=20_000)
    order = create(actor, incoming, "F5-31-2-2", kind=OrderKind.YARD_IN).order
    before = row(order)

    error = refused(lambda: move_to(actor, order, RELEASED))

    assert error.code == ErrorCode.HC_VIOLATION
    assert [item["code"] for item in error.hc_violations] == ["HC-2"]
    assert row(order) == before
    assert reserved_at("F5-31-2-2") is None


def test_io_container_with_an_order_is_container_has_order(actor):
    box = placed(1, "F5-31-2-1")
    first = create(actor, box, "F6-12-3-1").order
    count = WorkOrder.objects.count()

    error = refused(lambda: create(actor, box, "F6-13-3-1"))

    assert error.code == ErrorCode.CONTAINER_HAS_ORDER
    assert first.code in error.message
    assert WorkOrder.objects.count() == count
    assert leaving_of(box) == first.id


def test_io_cancel_a_released_order(actor):
    box = placed(1, "F5-31-2-1")
    order = move_to(actor, create(actor, box, "F6-12-3-1").order, RELEASED)

    cancelled = services.cancel_order(
        actor,
        order.id,
        order.version,
        "  Đổi kế hoạch  ",
    ).order

    assert cancelled.status is CANCELLED
    assert cancelled.version == order.version + 1
    assert reserved_at("F6-12-3-1") is None
    assert leaving_of(box) is None
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_CANCEL")
    assert entry.reason == "Đổi kế hoạch"
    assert entry.before["status"] == "RELEASED"
    assert entry.after["status"] == "CANCELLED"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_io_cancel_without_a_reason_is_reason_required(actor, reason):
    order = move_to(actor, create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order, RELEASED)
    before = row(order)

    error = refused(
        lambda: services.cancel_order(actor, order.id, order.version, reason),
    )

    assert error.code == ErrorCode.REASON_REQUIRED
    assert row(order) == before
    assert reserved_at("F6-12-3-1") is not None


def test_io_cancel_through_transition_also_needs_a_reason(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    error = refused(
        lambda: services.transition_order(actor, order.id, CANCELLED, order.version),
    )

    assert error.code == ErrorCode.REASON_REQUIRED


def test_io_done_cannot_be_cancelled(actor):
    box = placed(1, "F5-31-2-1")
    order = move_to(
        actor,
        create(actor, box, "F6-12-3-1").order,
        RELEASED,
        IN_PROGRESS,
        DONE,
    )
    # Vào DONE: không còn claim, đánh dấu lấy đi được gỡ.
    assert reserved_at("F6-12-3-1") is None
    assert leaving_of(box) is None
    before = row(order)

    error = refused(
        lambda: services.cancel_order(actor, order.id, order.version, "Nhầm"),
    )

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert error.message == (
        "Lệnh đang ở trạng thái Hoàn thành, không chuyển sang Đã hủy được."
    )
    assert row(order) == before


def test_io_in_progress_back_to_released_is_undo_only(actor):
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
        IN_PROGRESS,
    )
    before = row(order)

    error = refused(lambda: move_to(actor, order, RELEASED))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "hoàn tác" in error.message
    assert row(order) == before


def test_io_suspended_resumes_only_to_where_it_came_from(actor):
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order,
        RELEASED,
        SUSPENDED,
    )
    assert order.suspended_from is RELEASED
    # Tạm dừng vẫn giữ ô.
    assert reserved_at("F6-12-3-1").holder_order_id == order.id
    before = row(order)

    error = refused(lambda: move_to(actor, order, IN_PROGRESS))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert row(order) == before

    resumed = move_to(actor, order, RELEASED)
    assert resumed.status is RELEASED
    assert resumed.suspended_from is None


def test_io_stale_version_is_refused(actor):
    order = move_to(actor, create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order, RELEASED)
    before = row(order)

    error = refused(
        lambda: services.transition_order(
            actor,
            order.id,
            IN_PROGRESS,
            order.version - 1,
        ),
    )

    assert error.code == ErrorCode.STALE_VERSION
    assert row(order) == before


def test_missing_order_is_not_found(actor):
    error = refused(
        lambda: services.transition_order(actor, 999_999_999, RELEASED, 1),
    )

    assert error.code == ErrorCode.NOT_FOUND


def test_order_without_a_target_releases_without_a_claim(actor):
    order = create(actor, placed(1, "F5-31-2-1"), None, kind=OrderKind.YARD_OUT).order

    released = move_to(actor, order, RELEASED)

    assert released.target is None
    assert released.target_source is None
    assert released.target_version == 0
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()


# ---------------------------------------------------------------------------
# Đồng thời và thứ tự khóa.
# ---------------------------------------------------------------------------


def _race(calls: list[Callable[[], object]]) -> list[object]:
    """Chạy các lời gọi cùng lúc, mỗi lời gọi một luồng (một kết nối CSDL)."""
    barrier = threading.Barrier(len(calls))
    results: list[object] = [None] * len(calls)

    def worker(index: int, call: Callable[[], object]) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except DomainError as error:
            results[index] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(index, call))
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "Luồng bị treo."
    return results


@pytest.mark.django_db(transaction=True)
def test_two_orders_reserving_one_slot_at_once_exactly_one_wins(actor):
    first = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order
    second = create(actor, placed(2, "F5-32-2-1"), "F6-12-3-1").order

    results = _race(
        [
            lambda: services.transition_order(actor, first.id, RELEASED, 1),
            lambda: services.transition_order(actor, second.id, RELEASED, 1),
        ],
    )

    won = [result for result in results if isinstance(result, services.OrderOutcome)]
    lost = [result for result in results if isinstance(result, DomainError)]
    assert len(won) == 1
    assert len(lost) == 1
    assert lost[0].code == ErrorCode.SLOT_TAKEN
    winner = won[0].order.id
    claim = reserved_at("F6-12-3-1")
    assert claim.holder_order_id == winner
    loser = second.id if winner == first.id else first.id
    assert WorkOrder.objects.get(pk=loser).status == "PLANNING"


def test_transition_locks_the_order_then_blocks_then_the_container(actor):
    order = create(actor, placed(1, "F5-31-2-1"), "F6-12-3-1").order

    with CaptureQueriesContext(connection) as queries:
        services.transition_order(actor, order.id, RELEASED, order.version)

    sql = [query["sql"] for query in queries.captured_queries]

    def first(predicate: Callable[[str], bool]) -> int:
        return next(index for index, text in enumerate(sql) if predicate(text))

    work_order = first(
        lambda text: 'FROM "operations_workorder"' in text and "FOR UPDATE" in text,
    )
    block = first(lambda text: "pg_advisory_xact_lock(2::int4" in text)
    container = first(
        lambda text: 'FROM "containers_container"' in text and "FOR UPDATE" in text,
    )
    assert work_order < block < container
