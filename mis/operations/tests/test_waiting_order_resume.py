"""Lệnh bị giữ luôn chạy tiếp được khi hết vướng (retro Epic 6, B4).

R5: lệnh `LOAD`/`YARD_OUT` đã phát hành rồi tạm dừng vì container bị giữ (`HELD`) hay bị
đè (`BURIED`) tự chạy tiếp khi hết vướng, cả qua lần đổi dữ kiện lẫn qua bước quét. R6:
lý do lan từ lệnh khác (`CASCADE`) không ghi đè lý do giữ, và lệnh xếp của kế hoạch đã
duyệt mà hết lý do thì được phát hành. U4: màn Kế hoạch tàu nêu vấn đề của lệnh đang tạm
dừng. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.containers.rules.visit import CustomsStatus
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.gate.rules.facts import SetCustoms
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import CabinGuard
from mis.operations.rules.work_order import CabinOutcome
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import cascade
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.incidents import NOW
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.operations.tests.test_held_load_release import clear_customs
from mis.operations.tests.test_held_load_release import load_of
from mis.operations.tests.test_load_stack_release import no_feasible_slot
from mis.operations.tests.test_reshuffle_chain import apply as apply_reshuffle
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import expire
from mis.operations.tests.test_reshuffle_chain import job_of
from mis.optimization.models import OptimizationJob
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.identity.models import User
    from mis.operations.models import VesselPlan

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg() -> Equipment:
    return create_equipment("RTG-05", blocks=("F5",))


@pytest.fixture
def voyage() -> VesselVisit:
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def driver(rtg) -> User:
    """Lái RTG của RTG-05 trong ca hiện tại."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date(), "DAY")
    return user


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def set_customs(actor: Actor, box: Container, status: CustomsStatus) -> None:
    gate_services.update_container_facts(
        actor,
        box.pk,
        SetCustoms(status=status),
        reason="Hải quan đổi trạng thái",
    )


def approved_load(
    voyage: VesselVisit,
    actor: Actor,
    slot: str = "F5-31-1-1",
) -> tuple[VesselPlan, Container]:
    """Kế hoạch xếp đã duyệt có một lệnh `RELEASED` cho container ở `slot`."""
    box = placed(1, slot, vessel_visit=voyage, customs_status="CLEARED")
    plan = make_plan(voyage, [], load=[box])
    services.approve_vessel_plan(actor, plan.code)
    plan.refresh_from_db()
    assert (plan.status, load_of(box).status) == ("APPROVED", "RELEASED")
    return plan, box


def start_is_suspended(driver: User, order: WorkOrder, code: str) -> None:
    """Lái RTG bấm Bắt đầu mà lệnh bị tạm dừng vì `code`."""
    result = services.start_order(
        user_actor(driver),
        order.pk,
        CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
    )
    assert result.outcome is CabinOutcome.SUSPENDED
    assert result.reason is not None
    assert result.reason.code.value == code


def suspended_codes(order: WorkOrder) -> list[str]:
    order.refresh_from_db()
    return [item["code"] for item in order.suspend_reasons]


def held_load(voyage: VesselVisit, actor: Actor, driver: User) -> Container:
    """Lệnh xếp đã phát hành, hải quan thu hồi thông quan, bấm Bắt đầu thì tạm dừng."""
    _, box = approved_load(voyage, actor)
    set_customs(actor, box, CustomsStatus.NOT_CLEARED)
    start_is_suspended(driver, load_of(box), "HELD")
    return box


# ---------------------------------------------------------------------------
# R5: đã tạm dừng vì bị giữ.
# ---------------------------------------------------------------------------


def test_clearing_customs_again_resumes_a_held_load(voyage, actor, driver):
    box = held_load(voyage, actor, driver)
    order = load_of(box)
    assert order.status == "SUSPENDED"

    clear_customs(actor, box)

    assert suspended_codes(order) == []
    assert (order.status, order.suspended_from) == ("RELEASED", None)
    entry = AuditEntry.objects.filter(
        object_id=order.pk,
        action="WORK_ORDER_UNSUSPEND",
    ).get()
    assert entry.actor_kind == "SYSTEM"
    assert complete(start(view(order.pk))).status.value == "DONE"


def test_the_sweep_resumes_a_held_load_and_then_writes_nothing(voyage, actor, driver):
    """Còn bị giữ thì quét không ghi gì; đủ điều kiện mà lần đổi dữ kiện bỏ qua thì quét
    cho chạy tiếp."""
    box = held_load(voyage, actor, driver)
    order = load_of(box)
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == [box.pk]
    services.sweep_held_loads()
    assert AuditEntry.objects.count() == audit
    assert suspended_codes(order) == ["HELD"]

    type(box).objects.filter(pk=box.pk).update(customs_status="CLEARED")
    services.sweep_held_loads()

    assert suspended_codes(order) == []
    assert order.status == "RELEASED"
    assert services.held_load_container_ids() == []


def test_a_held_yard_out_resumes_too(actor, driver):
    box = placed(1, "F5-31-1-1", customs_status="CLEARED")
    created = create(actor, box, None, OrderKind.YARD_OUT).order
    assert services.release_order(actor, created.id, created.version).released
    set_customs(actor, box, CustomsStatus.NOT_CLEARED)
    order = WorkOrder.objects.get(pk=created.id)
    start_is_suspended(driver, order, "HELD")

    clear_customs(actor, box)

    assert suspended_codes(order) == []
    assert order.status == "RELEASED"


def test_a_held_reason_that_changed_is_rewritten_once(voyage, actor, driver):
    """Thông quan mà còn cảnh báo mở: vẫn tạm dừng, lý do nêu đúng điều còn vướng."""
    box = held_load(voyage, actor, driver)
    order = load_of(box)
    box.alerts.create(kind="SEAL_MISMATCH", detail="Lệch seal.", data={})

    clear_customs(actor, box)

    assert suspended_codes(order) == ["HELD"]
    held = order.suspend_reasons[0]["params"]["held_reasons"]
    assert [item["code"] for item in held] == ["OPEN_ALERT"]
    audit = AuditEntry.objects.count()
    services.sweep_held_loads()
    assert AuditEntry.objects.count() == audit


def test_only_the_reason_that_ended_is_lifted(voyage, actor, driver):
    """Lệnh còn sự cố do Lái RTG báo: gỡ `HELD`, vẫn tạm dừng."""
    box = held_load(voyage, actor, driver)
    order = load_of(box)
    incident = Reason(code=ReasonCode.INCIDENT_OTHER, params={"note": "Kẹt khóa"})
    suspend([order.pk], incident)

    clear_customs(actor, box)

    assert suspended_codes(order) == ["INCIDENT_OTHER"]
    assert order.status == "SUSPENDED"


def test_resuming_also_lifts_the_cascade_of_dependents(voyage, actor, driver):
    """Lệnh dừng theo lệnh bị giữ cũng chạy tiếp."""
    box = held_load(voyage, actor, driver)
    root = load_of(box)
    other = placed(2, "F5-33-1-1", vessel_visit=voyage, customs_status="CLEARED")
    created = create(actor, other, None, OrderKind.LOAD).order
    assert services.release_order(actor, created.id, created.version).released
    suspend([created.id], cascade(root.pk, root.code))

    clear_customs(actor, box)

    assert view(created.id).status.value == "RELEASED"


# ---------------------------------------------------------------------------
# R5: đã tạm dừng vì bị đè.
# ---------------------------------------------------------------------------


def buried_load(voyage: VesselVisit, actor: Actor, driver: User, height: int = 1):
    """Lệnh xếp đã phát hành, rồi `height` container đặt lên trên, Bắt đầu thì `BURIED`.
    Trả container của lệnh và các container phía trên. Claim phía trên ghi thẳng: lần
    đặt qua `yard` bị HC-2 chặn."""
    _, box = approved_load(voyage, actor)
    above = []
    for tier in range(2, 2 + height):
        top = create_container(
            container_number(10 + tier),
            vessel_visit=voyage,
            vgm_kg=20_000,
            stage="IN_YARD",
        )
        create_claim(top, f"F5-31-1-{tier}")
        above.append(top)
    start_is_suspended(driver, load_of(box), "BURIED")
    return box, above


def test_the_sweep_resumes_a_buried_load_once_nothing_is_above(voyage, actor, driver):
    box, [top] = buried_load(voyage, actor, driver)
    order = load_of(box)
    no_feasible_slot(box)
    assert services.held_load_container_ids() == []
    moved = create(actor, top, "F5-40-1-1").order
    released = services.release_order(actor, moved.id, moved.version)
    assert complete(start(released.order)).status.value == "DONE"

    assert services.held_load_container_ids() == [box.pk]
    services.sweep_held_loads()

    assert suspended_codes(order) == []
    assert order.status == "RELEASED"
    assert services.held_load_container_ids() == []


def test_a_suspended_buried_load_asks_for_one_new_chain_when_its_stack_changes(
    voyage,
    actor,
    driver,
):
    box, [middle, top] = buried_load(voyage, actor, driver, height=2)
    order = load_of(box)
    no_feasible_slot(box)
    old_job = order.current_job_id
    moved = create(actor, top, "F5-40-1-1").order
    released = services.release_order(actor, moved.id, moved.version)
    complete(start(released.order))

    services.sweep_held_loads()

    assert suspended_codes(order) == ["BURIED"]
    assert order.suspend_reasons[0]["params"]["above"] == ["F5-31-1-2"]
    assert order.suspend_reasons[0]["root"] == order.pk
    assert order.current_job_id not in {None, old_job}

    # Lần này cũng không có ô: chồng không đổi nữa thì không xin job thêm.
    no_feasible_slot(box)
    jobs = OptimizationJob.objects.count()
    assert services.held_load_container_ids() == []
    services.sweep_held_loads()
    assert OptimizationJob.objects.count() == jobs
    assert middle.pk != box.pk


def test_the_new_chain_of_a_suspended_load_lets_it_run(voyage, actor, driver):
    box, [middle, top] = buried_load(voyage, actor, driver, height=2)
    no_feasible_slot(box)
    moved = create(actor, top, "F5-40-1-1").order
    released = services.release_order(actor, moved.id, moved.version)
    complete(start(released.order))
    services.sweep_held_loads()

    current = view(load_of(box).pk)
    job = job_of(current)
    expire(job)
    assert apply_reshuffle(current, job).outcome.value == "CHAIN_CREATED"

    [step] = chain(view(current.id))
    assert step.container_id == middle.pk
    assert load_of(box).status == "RELEASED"


# ---------------------------------------------------------------------------
# R6: lý do lan và lý do rỗng.
# ---------------------------------------------------------------------------


def held_in_approved_plan(voyage: VesselVisit, actor: Actor) -> Container:
    """Dòng `HELD` (chưa thông quan) của một kế hoạch đã duyệt."""
    box = placed(1, "F5-31-1-1", vessel_visit=voyage, customs_status="NOT_CLEARED")
    plan = make_plan(voyage, [], load=[box])
    services.approve_vessel_plan(actor, plan.code)
    plan.refresh_from_db()
    assert plan.status == "APPROVED"
    assert load_of(box).blocked_reason["code"] == "HELD"
    return box


def serving_step(actor: Actor, served: WorkOrder) -> int:
    """Một lệnh đã phát hành đang phục vụ `served` rồi bị tạm dừng (gắn `serves` thẳng:
    dựng cả chuỗi đảo chuyển thì container của lệnh phải bị đè)."""
    step = create(actor, placed(30, "F5-35-1-1"), "F5-41-1-1").order
    step = services.release_order(actor, step.id, step.version).order
    WorkOrder.objects.filter(pk=step.id).update(serves_id=served.pk)
    WorkOrder.objects.filter(pk=step.id).update(
        status="SUSPENDED",
        suspended_from="RELEASED",
        suspend_reasons=[Reason(code=ReasonCode.HELD, root=step.id).to_json()],
    )
    return step.id


def test_a_cascade_does_not_replace_the_held_reason_of_a_load(voyage, rtg, actor):
    """Thông quan lúc bước đảo phục vụ lệnh đang tạm dừng: giữ `HELD`, gỡ bước đảo rồi
    quét thì phát hành."""
    box = held_in_approved_plan(voyage, actor)
    order = load_of(box)
    step = serving_step(actor, order)
    version = order.version

    clear_customs(actor, box)

    order.refresh_from_db()
    assert (order.blocked_reason["code"], order.version) == ("HELD", version)

    unsuspend(step, ReasonCode.HELD, step)
    assert services.sweep_held_loads() == 1
    assert load_of(box).status == "RELEASED"


def test_a_load_of_an_approved_plan_is_released_once_its_cascade_is_lifted(
    voyage,
    rtg,
    actor,
):
    """Lệnh bị chặn do lan mà gốc được gỡ: `blocked_reason` rỗng, quét phát hành."""
    box = held_in_approved_plan(voyage, actor)
    type(box).objects.filter(pk=box.pk).update(customs_status="CLEARED")
    order = load_of(box)
    step = serving_step(actor, order)
    code = WorkOrder.objects.get(pk=step).code
    WorkOrder.objects.filter(pk=order.pk).update(
        blocked_reason=cascade(step, code).to_json(),
    )
    unsuspend(step, ReasonCode.HELD, step)
    assert load_of(box).blocked_reason == {}

    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 1
    assert load_of(box).status == "RELEASED"


def test_a_load_of_a_pending_plan_without_a_reason_still_waits_for_approval(
    voyage,
    rtg,
):
    box = placed(1, "F5-31-1-1", vessel_visit=voyage, customs_status="CLEARED")
    make_plan(voyage, [], load=[box])
    # Gắn vào claim nguồn là việc của quét, phát hành thì không.
    services.sweep_held_loads()

    assert load_of(box).status == "PENDING_APPROVAL"
    assert services.held_load_container_ids() == []


# ---------------------------------------------------------------------------
# U4: Kế hoạch tàu nêu vấn đề của lệnh đang tạm dừng.
# ---------------------------------------------------------------------------


def test_the_plan_shows_and_counts_a_suspended_order(voyage, actor, driver):
    plan, box = approved_load(voyage, actor)
    detail = services.get_vessel_plan(plan.code)
    assert (detail.summary.warning_count, detail.items[0].issue) == (0, None)
    set_customs(actor, box, CustomsStatus.NOT_CLEARED)
    order = load_of(box)
    start_is_suspended(driver, order, "HELD")

    detail = services.get_vessel_plan(plan.code)

    assert detail.summary.warning_count == 1
    issue = detail.items[0].issue
    assert issue is not None
    assert issue.reason_code is ReasonCode.HELD
    assert "khu vực giám sát" in issue.message


def test_the_plan_prefers_the_own_reason_over_a_cascade(voyage, actor, rtg):
    plan, box = approved_load(voyage, actor)
    order = load_of(box)
    services.suspend_orders([order.pk], cascade(999, "L-0999"), actor=SYSTEM)
    [item] = services.get_vessel_plan(plan.code).items
    assert item.issue is not None
    assert item.issue.reason_code is ReasonCode.CASCADE

    incident = Reason(code=ReasonCode.INCIDENT_OTHER, params={"note": "Kẹt khóa"})
    suspend([order.pk], incident)

    [item] = services.get_vessel_plan(plan.code).items
    assert item.issue is not None
    assert item.issue.reason_code is ReasonCode.INCIDENT_OTHER
