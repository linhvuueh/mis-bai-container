"""Chuỗi đảo chuyển (story 5.6 phần A): job `RESHUFFLE` khi phát hành hay "Bắt đầu"
lệnh lấy một container còn bị đè, áp dụng job thành các lệnh `RESHUFFLE` nối
`depends_on`, hoàn thành ở cabin, hàng đợi và trường cabin `reshuffle` / `reshuffled`.

Phủ mọi dòng của bảng I/O trong spec (trừ "Dời container bị đè", ở
`test_transfer_api.py`). Block F5, F6 xuất, 6 row x 75 bay x 4 tier, giới hạn tier 4;
RTG-07 phụ trách F5.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db.models.functions import Now
from django.test import Client

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.reason import REASON_MAX_LENGTH
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import CabinGuard
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import SuggestionSource
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

PLANNING = OrderStatus.PLANNING
SUSPENDED = OrderStatus.SUSPENDED
DONE = OrderStatus.DONE
FALLBACK_ACTION = "OPTIMIZATION_JOB_FALLBACK"
APPLY_ACTION = "OPTIMIZATION_JOB_APPLY"
TARGET = "F6-12-3-1"
CHAIN_OF_TWO = 2


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


# ---------------------------------------------------------------------------
# Dựng dữ liệu.
# ---------------------------------------------------------------------------


def stack(height: int, *, bay: int = 31, row: int = 2) -> list[Container]:
    """Một chồng F5-{bay}-{row} cao `height`, từ tier 1."""
    return [
        placed(bay * 10 + tier, f"F5-{bay}-{row}-{tier}")
        for tier in range(1, height + 1)
    ]


def buried_transfer(actor: Actor, height: int = 3) -> services.WorkOrderView:
    """Lệnh dời container ở đáy một chồng cao `height` sang `TARGET`, đã phát hành (ở
    lại `PLANNING`, bị chặn `BURIED`, có job `RESHUFFLE`)."""
    bottom = stack(height)[0]
    order = create(actor, bottom, TARGET).order
    outcome = services.release_order(actor, order.id, order.version)
    assert outcome.released is False
    assert outcome.order.blocked_reason.code is ReasonCode.BURIED
    return view(order.id)


def stored(order_id: int) -> WorkOrder:
    return WorkOrder.objects.get(pk=order_id)


def job_of(order: services.WorkOrderView) -> OptimizationJob:
    job_id = stored(order.id).current_job_id
    assert job_id is not None
    return OptimizationJob.objects.get(pk=job_id)


def expire(job: OptimizationJob) -> None:
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()


def succeed(job: OptimizationJob, mip: dict[int, str]) -> None:
    """Bộ tối ưu nhận job, ghi gợi ý MIP (container -> ô), rồi nộp đúng hạn."""
    token = optimization_services.claim_job(job.pk).claim_token
    assert token is not None
    for container_id, code in mip.items():
        optimization_services.record_suggestion(
            container_id,
            S(code),
            SuggestionSource.MIP,
            job_id=job.pk,
        )
    optimization_services.submit_result_by_id(job.pk, token)


def apply(order: services.WorkOrderView, job: OptimizationJob):
    result = services.apply_job(job.pk, order.id)
    assert isinstance(result, services.ReshuffleApplication)
    return result


def chain(order: services.WorkOrderView) -> list[services.WorkOrderView]:
    """Lệnh `RESHUFFLE` phục vụ `order`, theo id."""
    return [
        view(pk)
        for pk in WorkOrder.objects.filter(kind="RESHUFFLE", serves_id=order.id)
        .order_by("pk")
        .values_list("pk", flat=True)
    ]


def edges() -> set[tuple[int, int, str]]:
    """Cạnh `RESHUFFLE` (cạnh `STACK` do ô đích chồng lên nhau tính riêng)."""
    return set(
        OrderDependency.objects.filter(cause="RESHUFFLE").values_list(
            "order_id",
            "depends_on_id",
            "cause",
        ),
    )


def system_entries(job: OptimizationJob) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(
            object_type="OptimizationJob",
            object_id=job.pk,
        ).order_by("pk"),
    )


def assert_applied(job: OptimizationJob, outcome: str, action: str) -> dict:
    """Mọi nhánh: job có `applied_at`, `apply_result.outcome`, và một AuditEntry tác
    nhân SYSTEM."""
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == outcome
    (entry,) = system_entries(job)
    assert entry.action == action
    assert entry.actor_kind == "SYSTEM"
    return job.apply_result


def source_of(container: Container | int) -> str:
    container_id = container if isinstance(container, int) else container.pk
    claim = SlotClaim.objects.select_related("block").get(
        container_id=container_id,
        kind="OCCUPIED",
    )
    return f"{claim.block.code}-{claim.bay}-{claim.row}-{claim.tier}"


# ---------------------------------------------------------------------------
# Yêu cầu chuỗi: phát hành và "Bắt đầu" gặp BURIED.
# ---------------------------------------------------------------------------


def test_io_release_of_a_buried_yard_out_requests_a_reshuffle_job(actor):
    """Container ở tier 2 dưới 2 container: lệnh ở lại `PLANNING` bị chặn `BURIED`,
    có job `RESHUFFLE` chủ thể `ORDER`; `request.place` từ trên xuống,
    `request.retrieve` là container cần lấy."""
    placed(1, "F5-31-2-1")
    box = placed(2, "F5-31-2-2", customs_status="CLEARED")
    middle = placed(3, "F5-31-2-3")
    top = placed(4, "F5-31-2-4")
    order = create(actor, box, None, kind=OrderKind.YARD_OUT).order

    outcome = services.release_order(actor, order.id, order.version)

    assert outcome.released is False
    assert outcome.order.status is PLANNING
    assert outcome.order.blocked_reason.code is ReasonCode.BURIED
    assert outcome.order.blocked_reason.params["above"] == ["F5-31-2-3", "F5-31-2-4"]
    job = job_of(outcome.order)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.id,
    )
    assert job.applied_at is None
    request = job.payload["request"]
    assert [entry["container_number"] for entry in request["place"]] == [
        top.number,
        middle.number,
    ]
    assert request["retrieve"]["container_number"] == box.number
    assert [block["code"] for block in job.payload["snapshot"]["blocks"]] == ["F5"]


def test_io_release_again_does_not_create_a_second_job(actor):
    order = buried_transfer(actor)
    job = job_of(order)

    again = services.release_order(actor, order.id, order.version)

    assert again.released is False
    assert stored(order.id).current_job_id == job.pk
    assert OptimizationJob.objects.count() == 1


def test_release_after_an_applied_job_requests_a_new_one(actor):
    """Job cũ đã áp dụng mà không tạo chuỗi (hết ô): phát hành lại vẫn bị đè thì xin
    job mới."""
    order = no_room_order(actor)
    job = job_of(order)
    expire(job)
    apply(order, job)
    order = view(order.id)

    again = services.release_order(actor, order.id, order.version)

    assert again.released is False
    assert stored(order.id).current_job_id not in {None, job.pk}
    assert OptimizationJob.objects.count() == CHAIN_OF_TWO


def test_io_start_of_a_buried_order_suspends_it_and_requests_a_job(actor, rtg):
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), TARGET).order,
        RELEASED,
    )
    # Container vừa đặt lên trên (ghi thẳng: lần đặt qua `yard` bị HC-2 chặn).
    create_claim(create_container(container_number(2), vgm_kg=20_000), "F5-31-2-2")
    operator = UserFactory.create(role=Role.RTG_OPERATOR)
    key = services._current_key()  # noqa: SLF001
    ShiftAssignment.objects.create(
        rtg=rtg,
        user=operator,
        date=key.date,
        shift=key.shift.value,
    )

    result = services.start_order(
        user_actor(operator),
        order.id,
        CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
    )

    assert result.outcome.value == "SUSPENDED"
    assert result.reason is not None
    assert result.reason.code is ReasonCode.BURIED
    saved = view(order.id)
    assert saved.status is SUSPENDED
    job = job_of(saved)
    assert (job.kind, job.subject_id) == ("RESHUFFLE", order.id)


# ---------------------------------------------------------------------------
# Áp dụng job RESHUFFLE.
# ---------------------------------------------------------------------------


def test_io_fallback_chain_of_two_orders(actor, rtg):
    """Job hết hạn: 2 lệnh `RESHUFFLE` (trên cùng trước) sang chồng gần nhất theo bay
    rồi row, ngoài chồng đang lấy; nguồn FALLBACK, `fallback_version` 1; lệnh 2 phụ
    thuộc lệnh 1, lệnh chính phụ thuộc cả hai; lệnh chính PLANNING -> RELEASED."""
    order = buried_transfer(actor)
    bottom, middle, top = _stack_containers(order)
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    first, second = chain(order)
    assert [step.container_id for step in (first, second)] == [top.pk, middle.pk]
    for step, target in ((first, "F5-31-1-1"), (second, "F5-31-1-2")):
        assert step.kind is OrderKind.RESHUFFLE
        assert step.origin.value == "RESHUFFLE"
        assert stored(step.id).serves_id == order.id
        assert step.status is RELEASED
        assert step.target == S(target)
        assert step.target_source.value == "FALLBACK"
        assert stored(step.id).fallback_version == 1
        assert step.rtg_id == rtg.pk
        suggestion = PlacementSuggestion.objects.get(
            pk=stored(step.id).applied_suggestion_id,
        )
        assert (suggestion.source, suggestion.job_id) == ("FALLBACK", job.pk)
        assert reserved_at(target).holder_order_id == step.id
    assert edges() == {
        (second.id, first.id, "RESHUFFLE"),
        (order.id, first.id, "RESHUFFLE"),
        (order.id, second.id, "RESHUFFLE"),
    }
    main = view(order.id)
    assert main.status is RELEASED
    assert main.blocked_reason is None
    assert reserved_at(TARGET).holder_order_id == order.id
    assert leaving_of(bottom) == order.id
    assert leaving_of(middle) == second.id
    assert leaving_of(top) == first.id
    applied = assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)
    assert applied["source"] == "FALLBACK"
    assert applied["fallback_reason"] == "EXPIRED"
    assert applied["order_codes"] == [first.code, second.code]
    assert [(step["from"], step["to"]) for step in applied["steps"]] == [
        ("F5-31-2-3", "F5-31-1-1"),
        ("F5-31-2-2", "F5-31-1-2"),
    ]
    (entry,) = system_entries(job)
    assert entry.after["order_codes"] == [first.code, second.code]


def _stack_containers(order: services.WorkOrderView) -> tuple[Container, ...]:
    """Container của chồng F5-31-2 theo tier tăng."""
    claims = SlotClaim.objects.filter(
        kind="OCCUPIED",
        block__code="F5",
        bay=31,
        row=2,
    ).order_by("tier")
    boxes = tuple(claim.container for claim in claims.select_related("container"))
    assert boxes[0].pk == order.container_id
    return boxes


def test_io_fallback_chain_unsuspends_a_suspended_order(actor, rtg):
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), TARGET).order,
        RELEASED,
    )
    create_claim(create_container(container_number(2), vgm_kg=20_000), "F5-31-2-2")
    start_buried(order)
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    (step,) = chain(order)
    assert step.target == S("F5-31-1-1")
    main = view(order.id)
    assert main.status is RELEASED
    assert main.suspend_reasons == ()
    assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)


def start_buried(order: services.WorkOrderView) -> None:
    """ "Bắt đầu" lệnh bị đè (phải `SUSPENDED` vì `BURIED`)."""
    operator = UserFactory.create(role=Role.RTG_OPERATOR)
    key = services._current_key()  # noqa: SLF001
    assignment = ShiftAssignment.objects.create(
        rtg_id=order.rtg_id,
        user=operator,
        date=key.date,
        shift=key.shift.value,
    )
    result = services.start_order(
        user_actor(operator),
        order.id,
        CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
    )
    assert result.outcome.value == "SUSPENDED"
    assignment.delete()


def test_io_mip_chain_is_written_with_source_suggestion(actor, rtg):
    order = buried_transfer(actor)
    _bottom, middle, top = _stack_containers(order)
    job = job_of(order)
    succeed(job, {top.pk: "F5-40-1-1", middle.pk: "F5-40-1-2"})

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    first, second = chain(order)
    assert [(step.container_id, step.target) for step in (first, second)] == [
        (top.pk, S("F5-40-1-1")),
        (middle.pk, S("F5-40-1-2")),
    ]
    for step in (first, second):
        assert step.target_source.value == "SUGGESTION"
        assert stored(step.id).fallback_version is None
        suggestion = PlacementSuggestion.objects.get(
            pk=stored(step.id).applied_suggestion_id,
        )
        assert suggestion.source == "MIP"
    assert view(order.id).status is RELEASED
    applied = assert_applied(job, "CHAIN_CREATED", APPLY_ACTION)
    assert applied["source"] == "MIP"
    assert applied["fallback_reason"] is None
    assert not PlacementSuggestion.objects.filter(
        job=job.pk,
        source="FALLBACK",
    ).exists()


def test_io_mip_chain_with_one_violating_step_falls_back(actor, rtg):
    """Gợi ý MIP bước 2 lơ lửng (HC-2): bỏ cả chuỗi MIP, dùng chuỗi dự phòng."""
    order = buried_transfer(actor)
    _bottom, middle, top = _stack_containers(order)
    job = job_of(order)
    succeed(job, {top.pk: "F5-40-1-1", middle.pk: "F5-40-3-2"})

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    first, second = chain(order)
    assert [step.target for step in (first, second)] == [
        S("F5-31-1-1"),
        S("F5-31-1-2"),
    ]
    assert {step.target_source.value for step in (first, second)} == {"FALLBACK"}
    applied = assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)
    assert applied["fallback_reason"] == "MIP_REJECTED"
    assert reserved_at("F5-40-1-1") is None


def test_io_mip_chain_missing_a_suggestion_falls_back(actor, rtg):
    order = buried_transfer(actor)
    _bottom, _middle, top = _stack_containers(order)
    job = job_of(order)
    succeed(job, {top.pk: "F5-40-1-1"})

    apply(order, job)

    applied = assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)
    assert applied["fallback_reason"] == "NO_MIP_RESULT"
    assert applied["source"] == "FALLBACK"


def no_room_order(actor: Actor) -> services.WorkOrderView:
    """Block F5 thu về 1 bay x 2 row, chồng còn lại đã đủ giới hạn tier (không còn ô
    đảo): lệnh dời container ở F5-1-1-1 (dưới 1 container) đã phát hành, bị chặn
    `BURIED`."""
    Block.objects.filter(code="F5").update(rows=2, bays=1)
    bottom = placed(1, "F5-1-1-1")
    placed(2, "F5-1-1-2")
    for tier in range(1, 5):
        placed(10 + tier, f"F5-1-2-{tier}")
    order = create(actor, bottom, TARGET).order
    assert not services.release_order(actor, order.id, order.version).released
    return view(order.id)


def test_io_no_feasible_slot_keeps_buried(actor):
    order = no_room_order(actor)
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
    assert chain(order) == []
    main = view(order.id)
    assert main.status is PLANNING
    assert main.blocked_reason.code is ReasonCode.BURIED
    applied = assert_applied(job, "NO_FEASIBLE_SLOT", FALLBACK_ACTION)
    assert applied["recomputed"] is False


def test_io_nothing_above_any_more_lifts_buried(actor):
    order = buried_transfer(actor, height=2)
    _bottom, top = _stack_containers(order)
    run(
        lambda: yard_services.remove(
            SYSTEM,
            container_id=top.pk,
            exit_via=YardExit.TRUCK,
            cause=EventCause.CORRECTION,
        ),
    )
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NOT_BURIED
    assert chain(order) == []
    main = view(order.id)
    assert main.status is RELEASED
    assert main.blocked_reason is None
    assert_applied(job, "NOT_BURIED", APPLY_ACTION)


def test_io_container_above_with_another_order_keeps_buried(actor):
    order = buried_transfer(actor, height=2)
    _bottom, top = _stack_containers(order)
    other = create(actor, top, "F6-20-1-1").order
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.ABOVE_HAS_ORDER
    assert result.above_order_code == other.code
    assert chain(order) == []
    assert view(order.id).blocked_reason.code is ReasonCode.BURIED
    applied = assert_applied(job, "ABOVE_HAS_ORDER", APPLY_ACTION)
    assert applied["above_order_code"] == other.code


@pytest.mark.parametrize("change", ["cancelled", "other_job"])
def test_io_superseded_job_only_marks_the_job(actor, change):
    order = buried_transfer(actor)
    job = job_of(order)
    if change == "cancelled":
        services.cancel_order(actor, order.id, order.version, "Thử")
    else:
        WorkOrder.objects.filter(pk=order.id).update(current_job_id=None)
    expire(job)
    orders_before = list(WorkOrder.objects.order_by("pk").values())
    claims_before = list(SlotClaim.objects.order_by("pk").values())

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert system_entries(job) == []
    assert list(WorkOrder.objects.order_by("pk").values()) == orders_before
    assert list(SlotClaim.objects.order_by("pk").values()) == claims_before


def test_already_applied_reshuffle_job_writes_nothing(actor):
    order = buried_transfer(actor)
    job = job_of(order)
    expire(job)
    apply(order, job)
    orders_before = list(WorkOrder.objects.order_by("pk").values())

    assert services.apply_job(job.pk, order.id) is None
    assert list(WorkOrder.objects.order_by("pk").values()) == orders_before


def test_placement_containers_of_a_reshuffle_job_are_the_stack(actor):
    order = buried_transfer(actor)
    bottom, middle, top = _stack_containers(order)

    assert services.placement_containers(order.id) == [bottom.pk, top.pk, middle.pk]


def test_reshuffle_orders_do_not_request_a_job_of_their_own(actor):
    """Lệnh đảo bước 2 vẫn bị lệnh bước 1 đè về mặt vật lý nhưng thuộc cùng chuỗi: phát
    hành được, không sinh job mới."""
    order = buried_transfer(actor)
    job = job_of(order)
    expire(job)
    apply(order, job)

    assert {stored(step.id).current_job_id for step in chain(order)} == {None}
    assert OptimizationJob.objects.count() == 1


# ---------------------------------------------------------------------------
# Cabin, hàng đợi, hoàn thành chuỗi.
# ---------------------------------------------------------------------------


def chained(
    actor: Actor,
) -> tuple[services.WorkOrderView, list[services.WorkOrderView]]:
    order = buried_transfer(actor)
    job = job_of(order)
    expire(job)
    apply(order, job)
    return view(order.id), chain(order)


def operator_client(rtg: Equipment) -> tuple[Client, User]:
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    key = services._current_key()  # noqa: SLF001
    ShiftAssignment.objects.create(
        rtg=rtg,
        user=user,
        date=key.date,
        shift=key.shift.value,
    )
    client = Client()
    client.force_login(user)
    return client, user


def test_io_completing_the_chain_then_starting_the_served_order(actor, rtg):
    order, (first, second) = chained(actor)
    _bottom, middle, top = _stack_containers(order)
    operator, user = operator_client(rtg)

    # Lệnh chính chưa bắt đầu được khi chuỗi chưa xong: 409 ORDER_WAITING.
    error = refused(
        lambda: services.start_order(
            user_actor(user),
            order.id,
            CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
        ),
    )
    assert error.code == ErrorCode.ORDER_WAITING
    assert first.code in error.message

    for step, target in ((first, "F5-31-1-1"), (second, "F5-31-1-2")):
        done = complete(start(view(step.id)))
        assert done.status is DONE
        assert_claims_match_orders()
        event = OperationEvent.objects.filter(container_id=step.container_id).latest(
            "pk",
        )
        assert (event.kind, event.cause, event.order_kind, event.order_id) == (
            "MOVE",
            "ORDER",
            "RESHUFFLE",
            step.id,
        )
        assert event.dst_block_code == S(target).block_code
    assert source_of(top) == "F5-31-1-1"
    assert source_of(middle) == "F5-31-1-2"

    response = operator.get("/api/cabin/orders")
    assert response.status_code == HTTPStatus.OK, response.content
    current = response.json()["current"]
    assert current["id"] == order.id
    assert current["reshuffle"] is None
    assert current["reshuffled"] == {"total": CHAIN_OF_TWO}

    main = complete(start(view(order.id)))
    assert main.status is DONE
    assert source_of(order.container_id) == TARGET
    assert_claims_match_orders()


def test_io_cabin_shows_the_position_in_the_chain(actor, rtg):
    order, (first, second) = chained(actor)
    operator, _ = operator_client(rtg)

    body = operator.get("/api/cabin/orders").json()

    rows = [body["current"], *body["next"]]
    assert [entry["id"] for entry in rows] == [first.id, second.id, order.id]
    assert [entry["reshuffle"] for entry in rows] == [
        {"step": 1, "total": CHAIN_OF_TWO, "serves_code": order.code},
        {"step": 2, "total": CHAIN_OF_TWO, "serves_code": order.code},
        None,
    ]
    assert [entry["reshuffled"] for entry in rows] == [None, None, None]


def test_io_queue_puts_the_two_reshuffles_right_before_the_served_order(actor, rtg):
    other = move_to(
        actor,
        create(actor, placed(90, "F5-60-1-1"), "F6-30-1-1").order,
        RELEASED,
    )
    order, (first, second) = chained(actor)

    queue = services.list_work_order_queue(actor, limit=50)

    codes = [item.code for item in queue.items]
    position = codes.index(order.code)
    assert codes[position - 2 : position] == [first.code, second.code]
    assert other.code in codes


# ---------------------------------------------------------------------------
# Bổ sung sau review: PENDING_APPROVAL, ô đích của lệnh, rollback, YARD_OUT, chuỗi hủy
# một phần.
# ---------------------------------------------------------------------------


def test_pending_approval_served_order_gets_a_chain(actor):
    """Lệnh `PENDING_APPROVAL` bị chặn `BURIED` lúc phát hành vẫn chờ chuỗi: áp dụng
    job tạo chuỗi và phát hành lại lệnh."""
    bottom = stack(2)[0]
    order = create(actor, bottom, TARGET).order
    pending = services.transition_order(
        actor,
        order.id,
        OrderStatus.PENDING_APPROVAL,
        order.version,
    ).order
    outcome = services.release_order(actor, pending.id, pending.version)
    assert outcome.released is False
    assert outcome.order.status is OrderStatus.PENDING_APPROVAL
    assert outcome.order.blocked_reason.code is ReasonCode.BURIED
    job = job_of(pending)
    expire(job)

    result = apply(pending, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    assert len(chain(pending)) == 1
    main = view(order.id)
    assert main.blocked_reason is None
    assert main.status is RELEASED
    assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)


def test_fallback_chain_avoids_the_target_of_the_served_transfer(actor):
    """Lệnh dời bị đè chưa giữ ô đích F5-31-1-1, đúng ứng viên gần nhất: chuỗi sang
    ứng viên kế, lệnh chính phát hành được."""
    bottom = stack(2)[0]
    order = create(actor, bottom, "F5-31-1-1").order
    assert not services.release_order(actor, order.id, order.version).released
    assert reserved_at("F5-31-1-1") is None
    job = job_of(order)
    expire(job)

    apply(order, job)

    (step,) = chain(order)
    assert step.target == S("F5-31-3-1")
    main = view(order.id)
    assert main.status is RELEASED
    assert reserved_at("F5-31-1-1").holder_order_id == order.id


def test_mip_chain_onto_the_retrieve_stack_is_rejected(actor):
    bottom, top = stack(2)
    order = create(actor, bottom, "F6-12-3-1").order
    assert not services.release_order(actor, order.id, order.version).released
    job = job_of(order)
    succeed(job, {top.pk: "F5-31-2-3"})
    apply(order, job)
    (step,) = chain(order)
    assert step.target != S("F5-31-2-3")
    applied = assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)
    assert applied["fallback_reason"] == "MIP_REJECTED"
    assert view(order.id).status is RELEASED


def test_mip_chain_onto_the_target_of_the_served_transfer_is_rejected(actor):
    bottom, top = stack(2)
    order = create(actor, bottom, "F5-31-1-1").order
    assert not services.release_order(actor, order.id, order.version).released
    job = job_of(order)
    succeed(job, {top.pk: "F5-31-1-1"})

    apply(order, job)

    (step,) = chain(order)
    assert step.target == S("F5-31-3-1")
    applied = assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)
    assert applied["fallback_reason"] == "MIP_REJECTED"
    assert view(order.id).status is RELEASED


def test_chain_that_cannot_be_released_is_rolled_back_then_no_feasible_slot(
    actor,
    monkeypatch,
):
    """Lệnh đảo không phát hành được: rollback savepoint (không còn lệnh RESHUFFLE,
    cạnh phụ thuộc, claim RESERVED nào), tính lại một lần, vẫn không được:
    `NO_FEASIBLE_SLOT`, lệnh chính vẫn `BURIED`."""
    order = buried_transfer(actor)
    job = job_of(order)
    expire(job)
    original = services.release_core

    def refusing(actor, order_id, version):
        if WorkOrder.objects.get(pk=order_id).kind == "RESHUFFLE":
            return services.OrderOutcome(order=view(order_id), released=False)
        return original(actor, order_id, version)

    monkeypatch.setattr(services, "release_core", refusing)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
    assert not WorkOrder.objects.filter(kind="RESHUFFLE").exists()
    assert not OrderDependency.objects.exists()
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()
    assert set(SlotClaim.objects.values_list("leaving_order_id", flat=True)) <= {
        None,
        order.id,
    }
    main = view(order.id)
    assert main.status is PLANNING
    assert main.blocked_reason.code is ReasonCode.BURIED
    applied = assert_applied(job, "NO_FEASIBLE_SLOT", FALLBACK_ACTION)
    assert applied["recomputed"] is True


def test_io_fallback_chain_for_a_buried_yard_out(actor, rtg):
    """Ca chính của story: container ở tier 2 dưới 2 container, lệnh `YARD_OUT`."""
    placed(1, "F5-31-2-1")
    box = placed(2, "F5-31-2-2", customs_status="CLEARED")
    middle = placed(3, "F5-31-2-3")
    top = placed(4, "F5-31-2-4")
    order = create(actor, box, None, kind=OrderKind.YARD_OUT).order
    assert not services.release_order(actor, order.id, order.version).released
    job = job_of(order)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.CHAIN_CREATED
    first, second = chain(order)
    assert [step.container_id for step in (first, second)] == [top.pk, middle.pk]
    assert {step.status for step in (first, second)} == {RELEASED}
    assert edges() == {
        (second.id, first.id, "RESHUFFLE"),
        (order.id, first.id, "RESHUFFLE"),
        (order.id, second.id, "RESHUFFLE"),
    }
    main = view(order.id)
    assert main.status is RELEASED
    assert main.blocked_reason is None
    assert_applied(job, "CHAIN_CREATED", FALLBACK_ACTION)


def test_cabin_counts_only_the_steps_that_are_not_cancelled(actor, rtg):
    order, (first, second) = chained(actor)
    services.cancel_order(actor, second.id, second.version, "Thử")
    operator, _ = operator_client(rtg)

    body = operator.get("/api/cabin/orders").json()

    rows = [body["current"], *body["next"]]
    assert [entry["id"] for entry in rows] == [first.id, order.id]
    assert rows[0]["reshuffle"] == {"step": 1, "total": 1, "serves_code": order.code}
    assert rows[1]["reshuffled"] is None

    complete(start(view(first.id)))

    current = operator.get("/api/cabin/orders").json()["current"]
    assert current["id"] == order.id
    assert current["reshuffled"] == {"total": 1}


# ---------------------------------------------------------------------------
# Hủy lệnh được phục vụ thì hủy các lệnh đảo chưa làm (retro Epic 5 A5, mục hoãn).
# ---------------------------------------------------------------------------

CANCEL_REASON = "Khách báo hủy lấy hàng"


def cancel_entries(order_id: int) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action="WORK_ORDER_CANCEL", object_id=order_id),
    )


@pytest.mark.parametrize("how", ["in_progress", "suspended_in_progress"])
def test_io_cancelling_the_served_order_keeps_the_step_in_progress(actor, rtg, how):
    """STEP_IN_PROGRESS: bước 1 đang làm (hay tạm dừng khi đang làm), bước 2 chưa bắt
    đầu; Điều độ hủy lệnh chính: bước 1 giữ nguyên, bước 2 `CANCELLED`."""
    order, (first, second) = chained(actor)
    started = start(view(first.id))
    assert started.status is OrderStatus.IN_PROGRESS
    if how == "suspended_in_progress":
        suspend([first.id], HELD_REASON)
    before = view(first.id)

    services.cancel_order(actor, order.id, view(order.id).version, CANCEL_REASON)

    assert view(order.id).status is OrderStatus.CANCELLED
    kept = view(first.id)
    assert (kept.status, kept.version) == (before.status, before.version)
    assert cancel_entries(first.id) == []
    assert view(second.id).status is OrderStatus.CANCELLED
    assert len(cancel_entries(second.id)) == 1
    assert reserved_at("F5-31-1-2") is None
    assert reserved_at("F5-31-1-1").holder_order_id == first.id
    assert_claims_match_orders()
    if how == "in_progress":
        # Lái RTG vẫn làm xong bước đang làm.
        assert complete(view(first.id)).status is DONE
        assert source_of(first.container_id) == "F5-31-1-1"


def test_io_cancelling_a_dispatcher_yard_out_cancels_its_chain(actor, rtg):
    """NON_GATE_CANCEL: lệnh `YARD_OUT` Điều độ tạo có chuỗi hai bước đã phát hành;
    Điều độ hủy lệnh: cả hai lệnh đảo `CANCELLED`, nhả ô đích và đánh dấu lấy đi, nhật
    ký từng lệnh (tác nhân, lý do nêu mã lệnh gốc và lý do gốc), không tạm dừng `HC_2`
    bước nào; container vẫn ở chồng cũ."""
    placed(1, "F5-31-2-1")
    box = placed(2, "F5-31-2-2", customs_status="CLEARED")
    middle = placed(3, "F5-31-2-3")
    top = placed(4, "F5-31-2-4")
    order = create(actor, box, None, kind=OrderKind.YARD_OUT).order
    assert not services.release_order(actor, order.id, order.version).released
    job = job_of(order)
    expire(job)
    apply(order, job)
    first, second = chain(order)

    services.cancel_order(actor, order.id, view(order.id).version, CANCEL_REASON)

    assert view(order.id).status is OrderStatus.CANCELLED
    for step in (first, second):
        assert view(step.id).status is OrderStatus.CANCELLED
        (entry,) = cancel_entries(step.id)
        assert (entry.actor_kind, entry.actor_id) == ("USER", actor.id)
        assert entry.reason == (
            f"Lệnh {order.code} mà chuỗi đảo phục vụ đã hủy: {CANCEL_REASON}"
        )
        assert not AuditEntry.objects.filter(
            action="WORK_ORDER_SUSPEND",
            object_id=step.id,
        ).exists()
    assert reserved_at("F5-31-1-1") is None
    assert reserved_at("F5-31-1-2") is None
    assert {leaving_of(box), leaving_of(middle), leaving_of(top)} == {None}
    assert source_of(middle) == "F5-31-2-3"
    assert source_of(top) == "F5-31-2-4"
    assert_claims_match_orders()


def test_cancelling_a_reshuffle_step_does_not_touch_the_served_order(actor, rtg):
    """Hủy thẳng một lệnh đảo (lệnh `RESHUFFLE`) không lan sang lệnh khác của chuỗi."""
    order, (first, second) = chained(actor)
    served = view(order.id)

    services.cancel_order(actor, second.id, second.version, CANCEL_REASON)

    assert view(second.id).status is OrderStatus.CANCELLED
    assert view(first.id).status is RELEASED
    assert view(order.id).status is served.status


def test_served_cancelled_reason_is_cut_to_the_reason_limit(actor):
    order = buried_transfer(actor, height=2)

    text = services._served_cancelled_reason(  # noqa: SLF001
        stored(order.id),
        "x" * 500,
    )

    assert len(text) == 500  # noqa: PLR2004
    assert text.startswith(f"Lệnh {order.code} mà chuỗi đảo phục vụ đã hủy: x")
    assert text.endswith("…")
    assert services._served_cancelled_reason(stored(order.id), "") == (  # noqa: SLF001
        f"Lệnh {order.code} mà chuỗi đảo phục vụ đã hủy."
    )


def test_served_cancelled_reason_at_the_limit_boundary(actor):
    """Đúng `REASON_MAX_LENGTH` ký tự: giữ nguyên, không "…"; dài hơn một ký tự: cắt
    còn đúng `REASON_MAX_LENGTH`, kết thúc bằng "…"."""
    order = stored(buried_transfer(actor, height=2).id)
    prefix = f"Lệnh {order.code} mà chuỗi đảo phục vụ đã hủy: "
    fits = "y" * (REASON_MAX_LENGTH - len(prefix))

    exact = services._served_cancelled_reason(order, fits)  # noqa: SLF001
    over = services._served_cancelled_reason(order, f"{fits}z")  # noqa: SLF001

    assert exact == f"{prefix}{fits}"
    assert len(exact) == REASON_MAX_LENGTH
    assert not exact.endswith("…")
    assert len(over) == REASON_MAX_LENGTH
    assert over == f"{prefix}{fits[:-1]}…"
