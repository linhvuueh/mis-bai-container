"""Xếp tàu cả chồng container và kế hoạch chỉ có container bị đè (retro Epic 6, B3).

R3: duyệt kế hoạch mà mọi dòng đều bị đè thì kế hoạch sang `APPROVED`, vì lệnh tự phát
hành khi chuỗi đảo chuyển chạy xong. R4: danh sách xếp có nhiều container cùng một chồng
thì các lệnh tự phát hành lần lượt từ trên xuống nhờ bước quét định kỳ, không ai phải
duyệt lại. Giữ nguyên: container phía trên còn lệnh thì lệnh dưới vẫn chờ, quét lặp lại
không ghi gì. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.db.models.functions import Now

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.operations import services
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import ok
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.operations.tests.test_held_load_release import load_of
from mis.operations.tests.test_reshuffle_chain import apply as apply_reshuffle
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import expire
from mis.operations.tests.test_reshuffle_chain import job_of
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.optimization.models import OptimizationJob

if TYPE_CHECKING:
    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    create_equipment("RTG-05", blocks=("F5",))
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage() -> VesselVisit:
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def stack(voyage: VesselVisit, height: int) -> list[Container]:
    """Một chồng F5-31-2 hàng xuất đã thông quan của chuyến, từ tier 1 lên."""
    return [
        placed(
            tier,
            f"F5-31-2-{tier}",
            vessel_visit=voyage,
            customs_status="CLEARED",
        )
        for tier in range(1, height + 1)
    ]


def apply_pending_job(box: Container) -> str:
    """Áp dụng job `RESHUFFLE` hiện hành (quá hạn) của lệnh xếp `box`; trả kết quả."""
    order = view(load_of(box).pk)
    job = job_of(order)
    expire(job)
    return apply_reshuffle(order, job).outcome.value


def no_feasible_slot(box: Container) -> None:
    """Job hiện hành của lệnh xếp `box` vừa áp dụng (giờ CSDL, như `mark_applied`) mà
    không tìm được ô (ghi thẳng kết quả: lấp đầy mọi ô của khu xuất thì tốn)."""
    job = OptimizationJob.objects.get(pk=load_of(box).current_job_id)
    expire(job)
    OptimizationJob.objects.filter(pk=job.pk).update(
        applied_at=Now(),
        apply_result={"outcome": "NO_FEASIBLE_SLOT"},
    )


def load_done(box: Container) -> None:
    order = view(load_of(box).pk)
    assert complete(start(order)).status.value == "DONE"


def statuses(*boxes: Container) -> list[str]:
    return [load_of(box).status for box in boxes]


def reason_code(box: Container) -> str | None:
    return (load_of(box).blocked_reason or {}).get("code")


# ---------------------------------------------------------------------------
# R3: kế hoạch chỉ có container bị đè.
# ---------------------------------------------------------------------------


def test_plan_with_only_buried_rows_is_approved_and_its_order_reaches_the_cabin(
    voyage,
    admin,
):
    bottom, top = stack(voyage, 2)
    plan = make_plan(voyage, [], load=[bottom])

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (0, 1)
    assert body["plan"]["status"] == "APPROVED"
    assert reason_code(bottom) == "BURIED"

    assert apply_pending_job(bottom) == "CHAIN_CREATED"
    [step] = chain(view(load_of(bottom).pk))
    assert step.container_id == top.pk
    assert statuses(bottom) == ["RELEASED"]


# ---------------------------------------------------------------------------
# R4: xếp cả chồng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bottom_first", [True, False], ids=["bottom-up", "top-down"])
def test_a_whole_stack_is_released_one_by_one_from_the_top(
    voyage,
    admin,
    bottom_first,
):
    """Ba container một chồng, mọi thứ tự trong file: chỉ một lần duyệt."""
    low, middle, top = stack(voyage, 3)
    boxes = [low, middle, top]
    plan = make_plan(voyage, [], load=boxes if bottom_first else boxes[::-1])
    body = ok(approve(admin, plan))
    assert (body["released_count"], body["kept_count"]) == (1, 2)
    waiting = "PENDING_APPROVAL"
    assert statuses(top, middle, low) == ["RELEASED", waiting, waiting]
    for box in (low, middle):
        assert apply_pending_job(box) == "ABOVE_HAS_ORDER"

    # Phía trên còn lệnh: quét không ghi gì, không xin job mới.
    audit, jobs = AuditEntry.objects.count(), OptimizationJob.objects.count()
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert (AuditEntry.objects.count(), OptimizationJob.objects.count()) == (
        audit,
        jobs,
    )

    load_done(top)
    assert services.sweep_held_loads() == 1
    assert statuses(middle, low) == ["RELEASED", waiting]

    load_done(middle)
    assert services.sweep_held_loads() == 1
    assert statuses(low) == ["RELEASED"]

    load_done(low)
    assert services.sweep_held_loads() == 0
    assert OptimizationJob.objects.count() == jobs


def test_a_mixed_stack_gets_a_new_chain_once_the_order_above_is_done(voyage, admin):
    """Chồng xen kẽ: container giữa không có lệnh. Xếp xong container trên cùng thì lệnh
    dưới xin chuỗi đảo mới cho container giữa."""
    low, middle, top = stack(voyage, 3)
    plan = make_plan(voyage, [], load=[low, top])
    ok(approve(admin, plan))
    assert apply_pending_job(low) == "ABOVE_HAS_ORDER"

    load_done(top)
    assert services.sweep_held_loads() == 0

    assert apply_pending_job(low) == "CHAIN_CREATED"
    [step] = chain(view(load_of(low).pk))
    assert step.container_id == middle.pk
    assert statuses(low) == ["RELEASED"]


def test_a_changed_stack_is_retried_after_no_feasible_slot(voyage, actor, admin):
    """`NO_FEASIBLE_SLOT` với hai container đè; một container được dời đi thì xin chuỗi
    mới đúng một lần."""
    low, middle, top = stack(voyage, 3)
    ok(approve(admin, make_plan(voyage, [], load=[low])))
    no_feasible_slot(low)
    old_job = load_of(low).current_job_id
    moved = create(actor, top, "F5-40-1-1").order
    released = services.release_order(actor, moved.id, moved.version)
    assert services.held_load_container_ids() == []

    complete(start(released.order))
    assert services.sweep_held_loads() == 0

    assert load_of(low).current_job_id != old_job
    assert load_of(low).blocked_reason["params"]["above"] == ["F5-31-2-2"]
    assert services.held_load_container_ids() == []
    assert apply_pending_job(low) == "CHAIN_CREATED"
    [step] = chain(view(load_of(low).pk))
    assert step.container_id == middle.pk


def test_approving_again_asks_for_a_new_chain_after_no_feasible_slot(voyage, admin):
    """Đường của Điều độ khi bãi đã có ô trống mà chồng không đổi."""
    low, _ = stack(voyage, 2)
    plan = make_plan(voyage, [], load=[low])
    ok(approve(admin, plan))
    no_feasible_slot(low)
    old_job = load_of(low).current_job_id

    assert ok(approve(admin, plan))["plan"]["status"] == "APPROVED"

    assert load_of(low).current_job_id != old_job


def test_buried_orders_are_swept_before_held_ones(voyage, admin, settings):
    """Lô quét có hạn: lệnh bị giữ lâu ở id nhỏ không làm lệnh bị đè phải chờ."""
    settings.MIS_HELD_RELEASE_SWEEP_BATCH = 1
    held = placed(9, "F5-33-1-1", vessel_visit=voyage, customs_status="NOT_CLEARED")
    low, top = stack(voyage, 2)
    ok(approve(admin, make_plan(voyage, [], load=[held, low, top])))
    assert apply_pending_job(low) == "ABOVE_HAS_ORDER"
    load_done(top)

    assert services.held_load_container_ids() == [low.pk, held.pk]
    assert services.sweep_held_loads() == 1
    assert statuses(low) == ["RELEASED"]


def test_cancelling_the_order_above_asks_for_a_new_chain(voyage, actor, admin):
    """Lệnh của container phía trên bị hủy: nó thành container đè bình thường, quét xin
    chuỗi đảo mới đúng một lần."""
    low, top = stack(voyage, 2)
    plan = make_plan(voyage, [], load=[low, top])
    ok(approve(admin, plan))
    assert apply_pending_job(low) == "ABOVE_HAS_ORDER"
    old_job = load_of(low).current_job_id
    above = view(load_of(top).pk)
    services.cancel_order(actor, above.id, above.version, "Hãng tàu rút container")

    assert services.sweep_held_loads() == 0

    assert load_of(low).current_job_id != old_job
    assert services.held_load_container_ids() == []
    assert apply_pending_job(low) == "CHAIN_CREATED"
    [step] = chain(view(load_of(low).pk))
    assert step.container_id == top.pk
    assert statuses(low) == ["RELEASED"]


def test_a_job_without_a_feasible_slot_is_not_retried_while_still_buried(
    voyage,
    actor,
    admin,
):
    """`NO_FEASIBLE_SLOT` mà chồng không đổi, chưa tới lúc thử lại: quét không lặp lại
    job vô ích; container phía trên được dời đi thì lệnh phát hành."""
    low, top = stack(voyage, 2)
    plan = make_plan(voyage, [], load=[low])
    ok(approve(admin, plan))
    no_feasible_slot(low)

    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0

    moved = create(actor, top, "F5-40-1-1").order
    released = services.release_order(actor, moved.id, moved.version)
    assert complete(start(released.order)).status.value == "DONE"

    assert services.sweep_held_loads() == 1
    assert statuses(low) == ["RELEASED"]
