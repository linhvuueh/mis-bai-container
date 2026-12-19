"""Lệnh bị đè (`BURIED`) tự thử lại định kỳ: bước quét `held-loads` xin chuỗi đảo mới
khi lần trước thất bại mà chồng không đổi (cách lần áp dụng trước ít nhất
`MIS_BURIED_RETRY_SECONDS`), khi lệnh mất job hiện hành, và xét cả lệnh dời
(`TRANSFER`). Lệnh đảo chuyển (`RESHUFFLE`) bị đè thì để Điều độ xử lý.

Chồng dùng chung: lệnh lấy container ở F5-31-2-1, bị đè bởi một container ở F5-31-2-2.
RTG-07 phụ trách F5. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.db.models.functions import Now
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.helpers import freeze
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import _operator_on
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.operations.tests.test_held_load_release import load_of
from mis.operations.tests.test_reshuffle_chain import apply
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import expire
from mis.operations.tests.test_reshuffle_chain import job_of
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.operations.tests.test_reshuffle_chain import start_buried
from mis.operations.tests.test_reshuffle_chain import stored
from mis.operations.tests.test_reshuffle_reserved_above import held_by_chain
from mis.operations.tests.test_reshuffle_reserved_above import held_by_yard_in
from mis.operations.tests.test_reshuffle_reserved_above import own_pickup_above
from mis.optimization.models import OptimizationJob
from mis.yard import services as yard_services
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

PLANNING = OrderStatus.PLANNING
SUSPENDED = OrderStatus.SUSPENDED
DONE = OrderStatus.DONE
YARD_OUT = OrderKind.YARD_OUT
LOAD = OrderKind.LOAD
TRANSFER = OrderKind.TRANSFER
BOTTOM = "F5-31-2-1"
ABOVE = "F5-31-2-2"
HELD_SLOT = "F5-31-2-3"
# Khác block với chồng của lệnh dời.
TARGET = "F6-12-3-1"
NEW_TARGET = "F6-12-4-1"
# Ngay trên `TARGET`.
ON_TARGET = "F6-12-3-2"
RETRY_SECONDS = 300
# Đủ rộng để thời gian chạy test không chạm mốc.
MARGIN = 60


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


def target_of(kind: OrderKind, target: str = TARGET) -> str | None:
    return target if kind is TRANSFER else None


def unreleased(
    actor: Actor,
    kind: OrderKind,
    target: str = TARGET,
) -> tuple[WorkOrderView, Container]:
    """Lệnh `kind` chưa phát hành được vì bị đè, và container đè nó."""
    bottom = placed(
        1,
        BOTTOM,
        customs_status="CLEARED",
        vessel_visit=create_vessel_visit("SONGHAU", "2611W"),
    )
    above = placed(2, ABOVE, customs_status="CLEARED")
    order = create(actor, bottom, target_of(kind, target), kind=kind).order
    assert not services.release_order(actor, order.id, order.version).released
    return view(order.id), above


def suspended(actor: Actor, kind: OrderKind) -> tuple[WorkOrderView, Container]:
    """Lệnh `kind` đã phát hành, lúc "Bắt đầu" mới thấy bị đè, và container đè nó (claim
    ghi thẳng: lần đặt qua `yard` bị HC-2 chặn)."""
    bottom = placed(
        1,
        BOTTOM,
        customs_status="CLEARED",
        vessel_visit=create_vessel_visit("SONGHAU", "2611W"),
    )
    order = create(actor, bottom, target_of(kind), kind=kind).order
    order = move_to(actor, order, RELEASED)
    above = create_container(
        container_number(2),
        vgm_kg=20_000,
        stage="IN_YARD",
        customs_status="CLEARED",
    )
    create_claim(above, ABOVE)
    start_buried(order)
    return view(order.id), above


BUILDERS = [unreleased, suspended]
KINDS = [YARD_OUT, LOAD, TRANSFER]


def failed(order: WorkOrderView, outcome: str) -> OptimizationJob:
    """Job hiện hành đã áp dụng mà thất bại với `outcome`; lệnh không đổi. Bỏ cuộc
    (`APPLY_FAILED`) với job của lệnh `SUSPENDED` thì `give_up_job_core` ghi
    `SUPERSEDED_JOB`."""
    job = job_of(order)
    expire(job)
    if outcome == "APPLY_FAILED":
        services.give_up_job(job.pk, order.id)
        if order.status is SUSPENDED:
            outcome = "SUPERSEDED_JOB"
    else:
        OptimizationJob.objects.filter(pk=job.pk).update(
            applied_at=Now(),
            apply_result={"outcome": outcome},
        )
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == outcome
    return job


def age(job: OptimizationJob, seconds: int = RETRY_SECONDS + MARGIN) -> None:
    """Job đã áp dụng `seconds` giây trước, theo giờ CSDL."""
    OptimizationJob.objects.filter(pk=job.pk).update(
        applied_at=Now() - timedelta(seconds=seconds),
    )


def snapshot(order: WorkOrderView) -> tuple:
    """Mọi thứ người dùng thấy của lệnh, và số bản ghi nhật ký của lệnh."""
    now = view(order.id)
    return (
        now.status,
        now.version,
        now.blocked_reason,
        now.suspend_reasons,
        AuditEntry.objects.filter(
            object_type="WorkOrder",
            object_id=order.id,
        ).count(),
    )


def assert_quiet(
    order: WorkOrderView,
    rounds: int = 3,
    *,
    listed: bool = False,
) -> None:
    """Quét nhiều lần không ghi gì. `listed`: lượt vẫn nằm trong danh sách quét (vd.
    lệnh bị giữ được xét lại mỗi lần)."""
    before = snapshot(order), AuditEntry.objects.count()
    jobs = OptimizationJob.objects.count()
    assert services.held_load_container_ids() == (
        [order.container_id] if listed else []
    )
    for _ in range(rounds):
        assert services.sweep_held_loads() == 0
        assert services.release_held_loads_of(order.container_id) == ()
    assert (snapshot(order), AuditEntry.objects.count()) == before
    assert OptimizationJob.objects.count() == jobs


def assert_one_new_job(
    order: WorkOrderView,
    old_job_id: int | None,
) -> OptimizationJob:
    """Quét xin đúng một job mới (các lần quét sau giữ job đó), lệnh không đổi."""
    before = snapshot(order)
    jobs = OptimizationJob.objects.count()
    assert services.held_load_container_ids() == [order.container_id]
    assert services.sweep_held_loads() == 0
    assert OptimizationJob.objects.count() == jobs + 1
    assert snapshot(order) == before
    job = job_of(order)
    assert job.pk != old_job_id
    assert (job.kind, job.subject_id, job.applied_at) == ("RESHUFFLE", order.id, None)
    assert_quiet(order)
    return job


def assert_runs(order: WorkOrderView, *above: Container) -> None:
    """Làm xong chuỗi dời `above` (từ trên xuống) rồi làm xong lệnh."""
    steps = chain(order)
    assert [step.container_id for step in steps] == [box.pk for box in above]
    for step in steps:
        complete(start(view(step.id)))
    main = view(order.id)
    assert (main.status, main.suspend_reasons) == (RELEASED, ())
    acknowledge_target(main)
    assert complete(start(view(order.id))).status is DONE
    if main.kind is TRANSFER:
        assert source_of(main.container_id) == str(main.target)


def acknowledge_target(order: WorkOrderView) -> None:
    """Lái RTG "Đã xem" ô đích vừa đổi (không có lần đổi thì không ghi gì)."""
    assert order.rtg_id is not None
    operator, temporary = _operator_on(order.rtg_id)
    services.ack_target(operator, order.id, order.target_version)
    if temporary is not None:
        temporary.delete()


def set_customs(order: WorkOrderView, status: str) -> None:
    """Ghi thẳng cờ hải quan: phản ứng khi đổi dữ kiện bị bỏ qua, chỉ còn bước quét."""
    Container.objects.filter(pk=order.container_id).update(customs_status=status)


def take_target(actor: Actor, target: str = TARGET) -> WorkOrderView:
    """Lệnh dời khác đã phát hành, giữ `target`."""
    other = create(actor, placed(60, "F5-25-1-1"), target).order
    return move_to(actor, other, RELEASED)


def assert_blocked_once(order: WorkOrderView, code: ReasonCode) -> None:
    """Một lần quét ghi lý do `code` (đúng một nhật ký SYSTEM), không xin job."""
    jobs = OptimizationJob.objects.count()
    entries = AuditEntry.objects.filter(object_type="WorkOrder", object_id=order.id)
    audit = entries.count()
    assert services.sweep_held_loads() == 0
    now = view(order.id)
    assert (now.status, now.version) == (order.status, order.version + 1)
    assert now.blocked_reason.code is code
    assert OptimizationJob.objects.count() == jobs
    assert entries.count() == audit + 1
    entry = entries.latest("pk")
    assert (entry.action, entry.actor_kind) == ("WORK_ORDER_BLOCK", "SYSTEM")


# ---------------------------------------------------------------------------
# Đảo thất bại, chồng không đổi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["NO_FEASIBLE_SLOT", "APPLY_FAILED"])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("build", BUILDERS)
def test_io_a_failed_reshuffle_is_retried_after_the_interval(
    actor,
    build,
    kind,
    outcome,
):
    """Chưa đủ 5 phút thì không ghi gì; đủ thì xin đúng một job, lệnh không đổi; lần thử
    lại cũng thất bại thì chờ thêm 5 phút rồi thử tiếp."""
    order, above = build(actor, kind)
    old = failed(order, outcome)
    age(old, RETRY_SECONDS - MARGIN)
    assert_quiet(order)

    age(old)
    second = assert_one_new_job(order, old.pk)

    failed(order, outcome)
    assert_quiet(order)
    age(second)
    third = assert_one_new_job(order, second.pk)

    expire(third)
    assert apply(order, third).outcome is services.ApplyOutcome.CHAIN_CREATED
    assert_runs(order, above)


def test_io_a_yard_with_no_room_is_retried_until_a_slot_is_free(actor):
    """`NO_FEASIBLE_SLOT` thật của luật dự phòng: hết ô, thử lại vẫn hết, rồi có ô."""
    Block.objects.filter(code="F5").update(rows=2, bays=1)
    bottom = placed(1, "F5-1-1-1", customs_status="CLEARED")
    above = placed(2, "F5-1-1-2")
    for tier in range(1, 5):
        placed(10 + tier, f"F5-1-2-{tier}")
    order = create(actor, bottom, None, kind=YARD_OUT).order
    assert not services.release_order(actor, order.id, order.version).released
    order = view(order.id)
    job = job_of(order)
    for _ in range(2):
        expire(job)
        assert apply(order, job).outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
        assert_quiet(order)
        age(job)
        job = assert_one_new_job(order, job.pk)

    Block.objects.filter(code="F5").update(rows=6, bays=38)
    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.CHAIN_CREATED
    assert view(order.id).status is RELEASED
    assert_runs(order, above)


@pytest.mark.parametrize("outcome", ["NO_FEASIBLE_SLOT", "ABOVE_HAS_ORDER"])
@pytest.mark.parametrize("kind", [YARD_OUT, LOAD])
def test_a_container_held_meanwhile_gets_no_chain_until_it_is_eligible(
    actor,
    kind,
    outcome,
):
    """Tới lúc thử lại mà container không còn đủ điều kiện: ghi `HELD`, không đảo vô
    ích; đủ điều kiện trở lại thì xin chuỗi."""
    order, above = unreleased(actor, kind)
    old = failed(order, outcome)
    age(old)
    set_customs(order, "NOT_CLEARED")

    assert_blocked_once(order, ReasonCode.HELD)
    assert_quiet(order, listed=True)

    set_customs(order, "CLEARED")
    assert services.sweep_held_loads() == 0
    assert view(order.id).blocked_reason.code is ReasonCode.BURIED
    job = job_of(order)
    assert job.pk != old.pk
    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.CHAIN_CREATED
    assert_runs(order, above)


def test_the_interval_is_a_setting(actor, settings):
    assert settings.MIS_BURIED_RETRY_SECONDS == RETRY_SECONDS
    settings.MIS_BURIED_RETRY_SECONDS = 2 * RETRY_SECONDS
    order, _ = unreleased(actor, YARD_OUT)
    job = failed(order, "NO_FEASIBLE_SLOT")
    age(job)
    assert_quiet(order)

    age(job, 2 * RETRY_SECONDS + MARGIN)
    assert_one_new_job(order, job.pk)


def test_the_interval_follows_the_database_clock(actor, monkeypatch):
    """`applied_at` là giờ CSDL, nên giờ của tiến trình Python lệch cũng không sao."""
    order, _ = unreleased(actor, YARD_OUT)
    failed(order, "NO_FEASIBLE_SLOT")
    freeze(monkeypatch, timezone.now() + timedelta(days=1))
    assert_quiet(order)


def test_io_an_open_job_is_kept(actor):
    """Job hiện hành chưa áp dụng (còn mở, hay đã xong mà chưa áp dụng): không xin thêm,
    dù job đã tạo lâu."""
    order, _ = unreleased(actor, TRANSFER)
    job = job_of(order)
    OptimizationJob.objects.filter(pk=job.pk).update(
        created_at=Now() - timedelta(days=1),
    )
    assert_quiet(order)
    expire(job)
    assert_quiet(order)
    assert job_of(order).pk == job.pk


# ---------------------------------------------------------------------------
# Còn lệnh hay ô giữ chỗ phía trên thì chờ, dù đã quá 5 phút.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lost", [False, True], ids=["applied", "lost"])
@pytest.mark.parametrize("hold", ["order", "chain", "yard_in"])
@pytest.mark.parametrize("build", BUILDERS)
def test_waiting_for_the_order_above_has_no_time_limit(actor, build, hold, lost):
    order, above = build(actor, TRANSFER)
    if hold == "order":
        own_pickup_above(actor, above)
    elif hold == "chain":
        held_by_chain(actor, HELD_SLOT)
    else:
        held_by_yard_in(actor)
    age(failed(order, "NO_FEASIBLE_SLOT"))
    if lost:
        WorkOrder.objects.filter(pk=order.id).update(current_job_id=None)

    assert_quiet(order)


# ---------------------------------------------------------------------------
# Lệnh dời (`TRANSFER`).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("build", BUILDERS)
def test_io_a_transfer_runs_once_its_stack_is_cleared(actor, build):
    """Container phía trên có lệnh riêng, lệnh đó xong: lệnh dời được phát hành hay chạy
    tiếp, không cần chuỗi đảo."""
    order, above = build(actor, TRANSFER)
    other = own_pickup_above(actor, above)
    job = job_of(order)
    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.ABOVE_HAS_ORDER
    assert_quiet(order)
    jobs = OptimizationJob.objects.count()

    complete(start(other))

    assert services.sweep_held_loads() == (1 if order.status is PLANNING else 0)
    main = view(order.id)
    assert (main.status, main.blocked_reason, main.suspend_reasons) == (
        RELEASED,
        None,
        (),
    )
    assert OptimizationJob.objects.count() == jobs
    assert_quiet(order)


def test_io_cancelling_the_order_above_asks_for_a_chain_without_a_new_version(actor):
    """Lệnh phía trên nhả mà container của nó còn nằm đó: chồng không đổi nên lệnh dời
    giữ nguyên `version` và lý do, xin chuỗi ngay."""
    order, above = unreleased(actor, TRANSFER)
    other = own_pickup_above(actor, above)
    job = job_of(order)
    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.ABOVE_HAS_ORDER
    other = view(other.id)
    services.cancel_order(actor, other.id, other.version, "Thử")

    new = assert_one_new_job(order, job.pk)

    expire(new)
    assert apply(order, new).outcome is services.ApplyOutcome.CHAIN_CREATED
    assert_runs(order, above)


def test_io_a_held_and_buried_transfer_stays_suspended_for_held(actor):
    """Hết bị đè thì chỉ gỡ `BURIED`; phần `HELD` của lệnh dời không tự gỡ."""
    order, above = suspended(actor, TRANSFER)
    suspend([order.id], HELD_REASON)
    order = view(order.id)
    held = [item for item in order.suspend_reasons if item.code is ReasonCode.HELD]
    age(failed(order, "NO_FEASIBLE_SLOT"))
    job = assert_one_new_job(order, job_of(order).pk)

    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.CHAIN_CREATED
    main = view(order.id)
    assert (main.status, list(main.suspend_reasons)) == (SUSPENDED, held)
    assert_quiet(order)
    assert [step.container_id for step in chain(order)] == [above.pk]


def test_io_the_sweep_lifts_only_buried_from_a_held_transfer(actor):
    """Như trên, nhưng container phía trên đi bằng lệnh riêng: bước quét gỡ `BURIED`."""
    order, above = suspended(actor, TRANSFER)
    suspend([order.id], HELD_REASON)
    other = own_pickup_above(actor, above)
    failed(order, "NO_FEASIBLE_SLOT")
    complete(start(other))

    assert services.sweep_held_loads() == 0

    main = view(order.id)
    assert main.status is SUSPENDED
    assert [item.code for item in main.suspend_reasons] == [ReasonCode.HELD]
    assert_quiet(order)


def test_a_held_transfer_is_not_released_by_the_sweep(actor):
    """Lệnh dời chưa phát hành mang `HELD` không phải việc của bước quét."""
    order = create(actor, placed(1, BOTTOM), TARGET).order
    WorkOrder.objects.filter(pk=order.id).update(
        blocked_reason=Reason(code=ReasonCode.HELD, root=order.id).to_json(),
    )
    assert_quiet(order)


@pytest.mark.parametrize("cleared", [False, True], ids=["still-buried", "cleared"])
def test_a_transfer_whose_target_was_taken_is_blocked_by_hc_1(actor, cleared):
    """Ô đích bị lệnh khác giữ mất lúc đang chờ: ghi `HC_1` để Điều độ chọn ô khác,
    không đảo vô ích; lệnh giữ ô không đổi."""
    order, above = unreleased(actor, TRANSFER)
    age(failed(order, "NO_FEASIBLE_SLOT"))
    other = take_target(actor)
    holder = snapshot(other)
    if cleared:
        yard_services.SlotClaim.objects.filter(container=above).delete()

    assert_blocked_once(order, ReasonCode.HC_1)

    assert_quiet(order)
    assert snapshot(other) == holder
    assert reserved_at(TARGET).holder_order_id == other.id


def test_a_transfer_waits_for_the_suspended_order_below_its_target(actor):
    """Ô đích tựa lên ô giữ chỗ của lệnh đang tạm dừng: không ghi `CASCADE` đè lên
    `BURIED` (gỡ xong thì mất lý do); lệnh đó chạy tiếp thì lệnh dời được phát hành."""
    lower = take_target(actor)
    order, above = unreleased(actor, TRANSFER, ON_TARGET)
    failed(order, "NO_FEASIBLE_SLOT")
    suspend([lower.id], HELD_REASON)
    yard_services.SlotClaim.objects.filter(container=above).delete()
    assert_quiet(order, listed=True)

    unsuspend(lower.id, ReasonCode.HELD, lower.id)

    assert services.sweep_held_loads() == 1
    assert view(order.id).status is RELEASED


@pytest.mark.parametrize("cleared", [False, True], ids=["still-buried", "cleared"])
def test_the_sweep_locks_the_target_block_before_the_container(
    actor,
    monkeypatch,
    cleared,
):
    """AD-28: block (gồm block của ô đích, khác block với chồng) rồi mới tới dòng
    Container; sau đó không khóa thêm block nào mới."""
    order, above = unreleased(actor, TRANSFER)
    age(failed(order, "NO_FEASIBLE_SLOT"))
    if cleared:
        yard_services.SlotClaim.objects.filter(container=above).delete()
    locks: list[tuple[str, int]] = []
    lock_blocks = yard_services.lock_blocks
    lock_container = containers_services.lock_container

    def spy_blocks(block_ids):
        ids = sorted(set(block_ids))
        locks.extend(("block", block_id) for block_id in ids)
        return lock_blocks(ids)

    def spy_container(container_id, *args, **kwargs):
        locks.append(("container", container_id))
        return lock_container(container_id, *args, **kwargs)

    monkeypatch.setattr(yard_services, "lock_blocks", spy_blocks)
    monkeypatch.setattr(containers_services, "lock_container", spy_container)

    assert services.release_held_loads_of(order.container_id) == (
        (order.id,) if cleared else ()
    )

    first = next(index for index, (kind, _) in enumerate(locks) if kind == "container")
    blocks = set(
        Block.objects.filter(code__in=["F5", "F6"]).values_list("pk", flat=True),
    )
    assert {pk for kind, pk in locks[:first] if kind == "block"} == blocks
    assert {pk for kind, pk in locks[first:] if kind == "block"} <= blocks


def test_a_fact_change_leaves_the_transfer_to_the_sweep(actor):
    """Đổi dữ kiện container chưa khóa block của ô đích, nên không xét lệnh dời."""
    order, _ = unreleased(actor, TRANSFER)
    age(failed(order, "NO_FEASIBLE_SLOT"))
    jobs = OptimizationJob.objects.count()

    def react() -> tuple[int, ...]:
        yard_services.lock_container_claim_blocks(order.container_id)
        return services.release_held_loads(order.container_id, best_effort=True)

    assert run(react) == ()
    assert OptimizationJob.objects.count() == jobs


# ---------------------------------------------------------------------------
# Mất job hiện hành.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("applied", [False, True], ids=["open-job", "applied-job"])
@pytest.mark.parametrize("build", BUILDERS)
def test_io_an_order_that_lost_its_job_gets_a_new_one_at_once(actor, build, applied):
    """Đổi ô đích lúc đang chờ xóa `current_job_id`: lần quét kế xin job mới ngay."""
    order, above = build(actor, TRANSFER)
    if applied:
        failed(order, "NO_FEASIBLE_SLOT")
    old = job_of(order)
    services.retarget_order(actor, order.id, NEW_TARGET, order.version, "Thử")
    assert stored(order.id).current_job_id is None
    order = view(order.id)

    job = assert_one_new_job(order, old.pk)

    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.CHAIN_CREATED
    assert_runs(order, above)


@pytest.mark.parametrize("build", BUILDERS)
@pytest.mark.parametrize("kind", [LOAD, TRANSFER])
def test_an_order_that_lost_its_job_runs_when_nothing_is_above(actor, build, kind):
    """Mất job lúc còn chờ lệnh phía trên, rồi container phía trên đi mất."""
    order, above = build(actor, kind)
    WorkOrder.objects.filter(pk=order.id).update(current_job_id=None)
    yard_services.SlotClaim.objects.filter(container=above).delete()
    jobs = OptimizationJob.objects.count()

    services.sweep_held_loads()

    assert view(order.id).status is RELEASED
    assert OptimizationJob.objects.count() == jobs


# ---------------------------------------------------------------------------
# Kế hoạch tàu chưa duyệt; lệnh đảo chuyển.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lost", [False, True], ids=["applied", "lost"])
def test_an_order_of_an_unapproved_plan_is_not_retried(actor, lost):
    voyage = create_vessel_visit("SONGHAU", "2611W")
    box = placed(1, BOTTOM, vessel_visit=voyage, customs_status="CLEARED")
    placed(2, ABOVE)
    plan = make_plan(voyage, [], load=[box])
    services.approve_vessel_plan(actor, plan.code)
    order = view(load_of(box).pk)
    assert order.blocked_reason.code is ReasonCode.BURIED
    job = failed(order, "NO_FEASIBLE_SLOT")
    age(job)
    if lost:
        WorkOrder.objects.filter(pk=order.id).update(current_job_id=None)
    type(plan).objects.filter(pk=plan.pk).update(status="PENDING_APPROVAL")
    assert_quiet(order)

    type(plan).objects.filter(pk=plan.pk).update(status="APPROVED")
    assert_one_new_job(order, job.pk)


@pytest.mark.parametrize("lost", [False, True], ids=["applied", "lost"])
def test_io_a_buried_reshuffle_step_is_left_to_the_dispatcher(actor, lost):
    """Bước đảo bị đè (container đặt lên trên sau khi dựng chuỗi): không tự thử lại."""
    step = held_by_chain(actor, "F5-35-1-1")
    create_claim(
        create_container(container_number(2), vgm_kg=20_000, stage="IN_YARD"),
        "F5-31-4-3",
    )
    serves_id = stored(step.id).serves_id
    assert serves_id is not None
    old = job_of(view(serves_id))
    start_buried(step)
    step = view(step.id)
    assert [item.code for item in step.suspend_reasons] == [ReasonCode.BURIED]
    if not lost:
        age(old)
        WorkOrder.objects.filter(pk=step.id).update(current_job_id=old.pk)

    assert_quiet(step)
