"""Chuỗi đảo chuyển không phá ô giữ chỗ của lệnh khác: phía trên container cần lấy có ô
đã giữ cho bước đảo của chuỗi khác, hay cho xe hạ bãi (`YARD_IN`), thì lệnh sau giữ
`BURIED` (`ABOVE_HAS_ORDER` nêu mã lệnh giữ ô) và chờ; hết chờ thì bước quét định kỳ tự
xin chuỗi mới (lệnh dời: Điều độ phát hành lại). Ô giữ bởi lệnh dỡ tàu hay lệnh dời thì
không chờ. Nhiều ô giữ chỗ chồng nhau thì chỉ xét ô thấp nhất.

Chồng dùng chung: lệnh B lấy container ở F5-31-2-1, bị đè bởi một container ở
F5-31-2-2; ô F5-31-2-3 phía trên giữ cho lệnh khác. RTG-07 phụ trách F5. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import history
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.orders import IN_PROGRESS
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import _operator_on
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.test_reshuffle_chain import APPLY_ACTION
from mis.operations.tests.test_reshuffle_chain import apply
from mis.operations.tests.test_reshuffle_chain import assert_applied
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import expire
from mis.operations.tests.test_reshuffle_chain import job_of
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.operations.tests.test_reshuffle_chain import start_buried
from mis.operations.tests.test_reshuffle_chain import stored
from mis.operations.tests.test_reshuffle_chain import succeed
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

PLANNING = OrderStatus.PLANNING
SUSPENDED = OrderStatus.SUSPENDED
DONE = OrderStatus.DONE
CHAIN_CREATED = services.ApplyOutcome.CHAIN_CREATED
ABOVE_HAS_ORDER = services.ApplyOutcome.ABOVE_HAS_ORDER
BOTTOM = "F5-31-2-1"
ABOVE = "F5-31-2-2"
HELD_SLOT = "F5-31-2-3"
TOP_SLOT = "F5-31-2-4"
REASON = "Thử"


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    create_equipment("RTG-07", blocks=("F5",))
    yield
    assert_claims_match_orders()


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def pickup(
    actor: Actor,
    box: Container,
    kind: OrderKind = OrderKind.YARD_OUT,
) -> WorkOrderView:
    """Lệnh lấy `box` đi, đã yêu cầu phát hành mà còn bị đè (có job `RESHUFFLE`)."""
    target = "F6-12-3-1" if kind is OrderKind.TRANSFER else None
    order = create(actor, box, target, kind=kind).order
    outcome = services.release_order(actor, order.id, order.version)
    assert outcome.released is False
    assert outcome.order.blocked_reason.code is ReasonCode.BURIED
    return view(order.id)


def held_by_chain(actor: Actor, target: str = HELD_SLOT) -> WorkOrderView:
    """Lệnh A ở chồng F5-31-4: bước đảo duy nhất của nó giữ `target`. Trả bước đó."""
    box = placed(41, "F5-31-4-1", customs_status="CLEARED")
    moved = placed(42, "F5-31-4-2")
    order = pickup(actor, box)
    job = job_of(order)
    succeed(job, {moved.pk: target})
    assert apply(order, job).outcome is CHAIN_CREATED
    (step,) = chain(order)
    assert step.status is RELEASED
    assert reserved_at(target).holder_order_id == step.id
    return step


def held_by_expected(
    actor: Actor,
    kind: OrderKind,
    target: str = HELD_SLOT,
) -> WorkOrderView:
    """Lệnh `kind` (hạ bãi, dỡ tàu) của container chưa vào bãi giữ `target`."""
    box = create_container(container_number(51), vgm_kg=20_000)
    return move_to(actor, create(actor, box, target, kind=kind).order, RELEASED)


def held_by_yard_in(actor: Actor) -> WorkOrderView:
    return held_by_expected(actor, OrderKind.YARD_IN)


def held_by_discharge(actor: Actor) -> WorkOrderView:
    return held_by_expected(actor, OrderKind.DISCHARGE)


def held_by_transfer(actor: Actor) -> WorkOrderView:
    box = placed(61, "F5-40-1-1")
    return move_to(actor, create(actor, box, HELD_SLOT).order, RELEASED)


def stack() -> tuple[Container, Container]:
    """Container cần lấy của B (lấy ra, xếp tàu hay dời đều được) và container đè nó."""
    bottom = placed(
        1,
        BOTTOM,
        customs_status="CLEARED",
        vessel_visit=create_vessel_visit("SONGHAU", "2611W"),
    )
    return bottom, placed(2, ABOVE)


def waiting(
    actor: Actor,
    hold=held_by_chain,
    *,
    kind: OrderKind = OrderKind.YARD_OUT,
    status: OrderStatus = RELEASED,
) -> tuple[WorkOrderView, WorkOrderView, Container]:
    """B (loại `kind`) đã áp dụng job và đang chờ lệnh giữ `HELD_SLOT` ở trạng thái
    `status`. Trả (B, lệnh giữ ô, container đè B)."""
    bottom, above = stack()
    holder = hold(actor)
    if status is not RELEASED:
        holder = move_to(actor, holder, status)
    order = pickup(actor, bottom, kind)
    job = job_of(order)
    expire(job)
    result = apply(order, job)
    assert result.outcome is ABOVE_HAS_ORDER
    assert result.above_order_code == holder.code
    assert chain(order) == []
    return view(order.id), holder, above


def own_pickup_above(actor: Actor, above: Container) -> WorkOrderView:
    """Container đè B có lệnh lấy ra riêng, đã phát hành."""
    order = create(actor, above, None, kind=OrderKind.YARD_OUT).order
    return move_to(actor, order, RELEASED)


def assert_untouched(holder: WorkOrderView) -> None:
    """Lệnh giữ ô không đổi, vẫn giữ ô; không lệnh nào bị tạm dừng thêm."""
    now = view(holder.id)
    assert (now.status, now.version) == (holder.status, holder.version)
    assert now.suspend_reasons == holder.suspend_reasons
    assert reserved_at(HELD_SLOT).holder_order_id == holder.id
    if holder.status is not SUSPENDED:
        assert not WorkOrder.objects.filter(status=SUSPENDED.value).exists()


def new_chain(order: WorkOrderView, old_job: OptimizationJob) -> list[WorkOrderView]:
    """Một lần quét xin đúng một job mới, job đó tạo chuỗi. Trả các bước."""
    jobs = OptimizationJob.objects.count()
    assert services.sweep_held_loads() == 0
    assert OptimizationJob.objects.count() == jobs + 1
    job = job_of(order)
    assert job.pk != old_job.pk
    assert services.held_load_container_ids() == []
    expire(job)
    assert apply(order, job).outcome is CHAIN_CREATED
    return chain(order)


# ---------------------------------------------------------------------------
# Áp dụng job: phải chờ.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("result", ["expired", "failed", "mip"])
@pytest.mark.parametrize("hold", [held_by_chain, held_by_yard_in])
def test_io_the_later_order_waits_for_the_slot_above(actor, hold, result):
    bottom, above = stack()
    holder = hold(actor)
    order = pickup(actor, bottom)
    job = job_of(order)
    if result == "expired":
        expire(job)
    elif result == "failed":
        token = optimization_services.claim_job(job.pk).claim_token
        optimization_services.fail_job_by_id(job.pk, token)
    else:
        succeed(job, {above.pk: "F5-31-1-1"})

    applied = apply(order, job)

    assert applied.outcome is ABOVE_HAS_ORDER
    assert applied.above_order_code == holder.code
    assert chain(order) == []
    main = view(order.id)
    assert main.status is PLANNING
    assert main.blocked_reason.code is ReasonCode.BURIED
    assert_untouched(holder)
    saved = assert_applied(job, "ABOVE_HAS_ORDER", APPLY_ACTION)
    assert saved["above_order_code"] == holder.code


def test_io_a_suspended_order_waits_then_gets_a_new_chain(actor):
    """B đã phát hành, lúc "Bắt đầu" mới thấy bị đè: `SUSPENDED` vì `BURIED`."""
    bottom = placed(1, BOTTOM, customs_status="CLEARED")
    order = create(actor, bottom, None, kind=OrderKind.YARD_OUT).order
    order = move_to(actor, order, RELEASED)
    # Container vừa đặt lên trên (ghi thẳng: lần đặt qua `yard` bị HC-2 chặn).
    above = create_container(container_number(2), vgm_kg=20_000, stage="IN_YARD")
    create_claim(above, ABOVE)
    step = held_by_chain(actor)
    start_buried(order)
    job = job_of(order)
    expire(job)

    assert apply(order, job).outcome is ABOVE_HAS_ORDER

    assert view(order.id).status is SUSPENDED
    assert view(step.id).status is RELEASED
    assert services.held_load_container_ids() == []

    complete(start(step))
    steps = new_chain(order, job)

    assert [item.container_id for item in steps] == [step.container_id, above.pk]
    for item in steps:
        complete(start(view(item.id)))
    main = view(order.id)
    assert (main.status, main.suspend_reasons) == (RELEASED, ())
    assert complete(start(main)).status is DONE


# ---------------------------------------------------------------------------
# Còn chờ, hết chờ.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [RELEASED, IN_PROGRESS, SUSPENDED])
@pytest.mark.parametrize("hold", [held_by_chain, held_by_yard_in])
def test_io_sweeping_while_still_waiting_writes_nothing(actor, hold, status):
    """Lệnh giữ ô chưa làm, đang làm hay tạm dừng mà còn giữ ô: lúc áp dụng job
    (`waiting`) và lúc quét đều chờ."""
    order, holder, _ = waiting(actor, hold, status=status)
    assert holder.status is status
    audit, jobs = AuditEntry.objects.count(), OptimizationJob.objects.count()

    assert services.held_load_container_ids() == []
    for _ in range(3):
        assert services.sweep_held_loads() == 0
        assert services.release_held_loads_of(order.container_id) == ()

    assert (AuditEntry.objects.count(), OptimizationJob.objects.count()) == (
        audit,
        jobs,
    )
    assert view(order.id).version == order.version
    assert_untouched(holder)


@pytest.mark.parametrize("hold", [held_by_chain, held_by_yard_in])
def test_io_the_finished_container_is_part_of_the_new_chain(actor, hold):
    order, holder, above = waiting(actor, hold)
    old_job = job_of(order)

    assert complete(start(holder)).status is DONE
    assert source_of(holder.container_id) == HELD_SLOT

    steps = new_chain(order, old_job)
    assert [step.container_id for step in steps] == [holder.container_id, above.pk]
    assert view(order.id).status is RELEASED


@pytest.mark.parametrize("how", ["cancelled", "retargeted"])
def test_io_the_released_slot_is_not_part_of_the_new_chain(actor, how):
    order, holder, above = waiting(actor)
    old_job = job_of(order)

    if how == "cancelled":
        services.cancel_order(actor, holder.id, holder.version, REASON)
    else:
        services.retarget_order(
            actor,
            holder.id,
            "F5-50-1-1",
            holder.version,
            REASON,
        )
    assert reserved_at(HELD_SLOT) is None

    steps = new_chain(order, old_job)
    assert [step.container_id for step in steps] == [above.pk]
    assert view(order.id).status is RELEASED


def test_io_a_waiting_load_gets_a_new_chain_from_the_sweep(actor):
    order, holder, above = waiting(actor, kind=OrderKind.LOAD)
    assert_untouched(holder)
    old_job = job_of(order)

    complete(start(holder))

    steps = new_chain(order, old_job)
    assert [step.container_id for step in steps] == [holder.container_id, above.pk]
    assert view(order.id).status is RELEASED


def test_io_a_waiting_transfer_is_released_again_by_the_dispatcher(actor):
    """Bước quét không lo lệnh dời: lệnh giữ ô xong thì Điều độ phát hành lại, MIS xin
    chuỗi mới."""
    order, holder, above = waiting(actor, kind=OrderKind.TRANSFER)
    assert_untouched(holder)
    old_job = job_of(order)
    complete(start(holder))
    jobs = OptimizationJob.objects.count()

    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert OptimizationJob.objects.count() == jobs
    assert view(order.id).version == order.version

    assert not services.release_order(actor, order.id, order.version).released
    job = job_of(order)
    assert job.pk != old_job.pk
    expire(job)
    assert apply(order, job).outcome is CHAIN_CREATED
    assert [step.container_id for step in chain(order)] == [
        holder.container_id,
        above.pk,
    ]


# ---------------------------------------------------------------------------
# Nhiều ô giữ chỗ chồng nhau: chỉ xét ô thấp nhất.
# ---------------------------------------------------------------------------


def test_the_lowest_reservation_is_a_chain_step(actor):
    """Bước đảo ở dưới, lệnh dỡ tàu tựa lên nó: chờ bước đảo."""

    def hold(actor: Actor) -> WorkOrderView:
        step = held_by_chain(actor)
        held_by_expected(actor, OrderKind.DISCHARGE, TOP_SLOT)
        return step

    _, step, _ = waiting(actor, hold)

    assert_untouched(step)


def test_the_lowest_reservation_is_a_discharge(actor):
    """Lệnh dỡ tàu ở dưới, bước đảo tựa lên nó (Điều độ sửa ô; bộ tối ưu không xếp được
    như vậy): chờ bước đảo là chờ tàu, nên không chờ."""
    bottom, above = stack()
    held_by_discharge(actor)
    step = held_by_chain(actor, "F5-50-1-1")
    services.retarget_order(actor, step.id, TOP_SLOT, step.version, REASON)
    assert reserved_at(TOP_SLOT).holder_order_id == step.id
    order = pickup(actor, bottom)
    job = job_of(order)
    expire(job)

    assert apply(order, job).outcome is CHAIN_CREATED

    assert [step.container_id for step in chain(order)] == [above.pk]


# ---------------------------------------------------------------------------
# Không chờ: giữ hành vi cũ.
# ---------------------------------------------------------------------------


def test_a_reservation_in_the_next_row_is_not_waited_for(actor):
    """Cùng bay, row bên cạnh, tier cao hơn container cần lấy: không cùng chồng."""
    bottom, above = stack()
    placed(71, "F5-31-3-1")
    placed(72, "F5-31-3-2")
    holder = held_by_expected(actor, OrderKind.YARD_IN, "F5-31-3-3")
    order = pickup(actor, bottom)
    job = job_of(order)
    expire(job)

    assert apply(order, job).outcome is CHAIN_CREATED

    assert [step.container_id for step in chain(order)] == [above.pk]
    assert view(holder.id).status is RELEASED


@pytest.mark.parametrize("hold", [held_by_discharge, held_by_transfer])
def test_io_discharge_and_transfer_slots_are_not_waited_for(actor, hold):
    bottom, above = stack()
    holder = hold(actor)
    order = pickup(actor, bottom)
    job = job_of(order)
    expire(job)

    assert apply(order, job).outcome is CHAIN_CREATED

    (step,) = chain(order)
    assert step.container_id == above.pk
    suspended = view(holder.id)
    assert suspended.status is SUSPENDED
    assert [reason.code for reason in suspended.suspend_reasons] == [ReasonCode.HC_2]


# ---------------------------------------------------------------------------
# Luồng lịch sử và kịch bản SM-4.
# ---------------------------------------------------------------------------


@pytest.fixture
def work_orders(monkeypatch):
    """`history.work_orders` không có bộ tối ưu: mọi job hết hạn rồi áp dụng."""

    def drain(ctx) -> None:
        for job in optimization_services.unsettled_jobs():
            expire(OptimizationJob.objects.get(pk=job.id))
            services.apply_job(job.id, job.subject_id)

    monkeypatch.setattr(history, "drain_jobs", drain)
    monkeypatch.setattr(
        history,
        "_operator",
        lambda ctx, rtg_id: _operator_on(rtg_id)[0],
    )
    ctx = SimpleNamespace(pause=lambda *_: None, count=lambda *_: None)

    return lambda: history.work_orders(ctx)


def test_history_work_orders_also_finishes_the_waiting_order(actor, work_orders):
    """Không có `worker-realtime` quét định kỳ: hết lệnh `RELEASED` thì tự quét, nên
    lệnh đang chờ cũng làm xong (bước quét xin job mới)."""
    order, step, _ = waiting(actor)

    work_orders()

    assert stored(step.id).status == "DONE"
    assert stored(order.id).status == "DONE"
    assert not WorkOrder.objects.exclude(status="DONE").exists()


def test_history_work_orders_finishes_an_order_the_sweep_releases(actor, work_orders):
    """Container đè có lệnh riêng: lệnh đó xong thì bước quét phát hành thẳng B."""
    bottom = placed(1, BOTTOM, customs_status="CLEARED")
    above = placed(2, ABOVE, customs_status="CLEARED")
    own_pickup_above(actor, above)
    order = pickup(actor, bottom)
    job = job_of(order)
    expire(job)
    assert apply(order, job).outcome is ABOVE_HAS_ORDER
    jobs = OptimizationJob.objects.count()

    work_orders()

    assert stored(order.id).status == "DONE"
    assert OptimizationJob.objects.count() == jobs


def test_history_work_orders_finishes_an_order_the_sweep_resumes(actor, work_orders):
    """Như trên mà B đã `SUSPENDED` vì `BURIED`: bước quét cho B chạy tiếp (không tính
    vào số lệnh vừa phát hành)."""
    bottom = placed(1, BOTTOM, customs_status="CLEARED")
    order = create(actor, bottom, None, kind=OrderKind.YARD_OUT).order
    order = move_to(actor, order, RELEASED)
    above = create_container(
        container_number(2),
        vgm_kg=20_000,
        stage="IN_YARD",
        customs_status="CLEARED",
    )
    create_claim(above, ABOVE)
    own_pickup_above(actor, above)
    start_buried(order)
    job = job_of(order)
    expire(job)
    assert apply(order, job).outcome is ABOVE_HAS_ORDER
    assert view(order.id).status is SUSPENDED
    jobs = OptimizationJob.objects.count()

    work_orders()

    assert stored(order.id).status == "DONE"
    assert OptimizationJob.objects.count() == jobs
