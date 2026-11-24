"""I/O Matrix story 2.5 phần B: sổ chiếm ô `yard.services.place/move/remove`.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F1, F2 xuất; F7 nhập). Lượt container ghi
thẳng bằng factory (`containers.tests.factories`), mặc định hàng xuất GP EXPECTED. Mỗi
thao tác chạy trong một lời gọi `@entrypoint` (trong test thường là một savepoint của
transaction bọc test). Ca đồng thời chạy thật trên PostgreSQL:
`django_db(transaction=True)`, hai luồng, mỗi luồng một kết nối.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.audit.rules.events import YardExit
from mis.catalog import services as catalog_services
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.yard import services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import OCCUPIED_CONTAINER_UNIQUE
from mis.yard.models import SlotClaim
from mis.yard.rules import hc
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

ACTOR = Actor(kind=ActorKind.USER, id=1, label="dieu.do")
SEED = EventCause.SEED
S = Slot.parse
MAX_VGM = 30_480


@pytest.fixture(autouse=True)
def blocks(db, settings) -> dict[str, Block]:
    settings.MIS_MAX_VGM_KG = MAX_VGM
    return {block.code: block for block in create_default_blocks()}


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def container(serial: int = 1, **values: Any) -> Container:
    return create_container(container_number(serial), **values)


def place(box: Container, code: str, cause: EventCause = SEED, **kwargs: Any):
    return run(
        lambda: services.place(
            ACTOR,
            container_id=box.pk,
            slot=S(code),
            cause=cause,
            **kwargs,
        ),
    )


def move(box: Container, code: str, cause: EventCause = SEED, **kwargs: Any):
    return run(
        lambda: services.move(
            ACTOR,
            container_id=box.pk,
            target=S(code),
            cause=cause,
            **kwargs,
        ),
    )


def remove(box: Container, exit_via: YardExit, cause: EventCause = SEED, **kwargs: Any):
    return run(
        lambda: services.remove(
            ACTOR,
            container_id=box.pk,
            exit_via=exit_via,
            cause=cause,
            **kwargs,
        ),
    )


def refused(call: Callable[[], Any]) -> DomainError:
    with pytest.raises(DomainError) as caught:
        call()
    return caught.value


def claims() -> dict[int, tuple[str, Slot]]:
    """Claim hiện có: container -> (loại, ô)."""
    codes = dict(Block.objects.values_list("pk", "code"))
    return {
        claim.container_id: (
            claim.kind,
            CLAIM_SLOT.to_slot(claim, codes[claim.block_id]),
        )
        for claim in SlotClaim.objects.all()
    }


def stage_of(box: Container) -> tuple[str, str]:
    box.refresh_from_db()
    return box.stage, box.exit_via


def code_used(code: str) -> bool:
    return Block.objects.get(code=code).code_used


def logged_events() -> list[PositionEvent]:
    return [
        PositionEvent(
            id=event.pk,
            occurred_at=event.occurred_at,
            kind=EventKind(event.kind),
            container_id=event.container_id,
            source=SOURCE_SLOT.to_slot(event, event.src_block_code),
            target=TARGET_SLOT.to_slot(event, event.dst_block_code),
        )
        for event in OperationEvent.objects.order_by("-id")
    ]


def occupied() -> dict[int, Slot]:
    return {
        container_id: slot
        for container_id, (kind, slot) in claims().items()
        if kind == "OCCUPIED"
    }


# ---------------------------------------------------------------------------
# Đặt.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cause", [SEED, EventCause.IMPORT, EventCause.CORRECTION])
def test_valid_place_claims_logs_moves_stage_and_marks_the_block(blocks, cause):
    box = container()

    result = place(box, "F1-31-2-1", cause)

    assert claims() == {box.pk: ("OCCUPIED", S("F1-31-2-1"))}
    event = OperationEvent.objects.get()
    assert result == services.Placement(box.pk, S("F1-31-2-1"), event.pk)
    assert (event.kind, event.cause) == ("PLACE", cause.value)
    assert (event.container_id, event.container_number) == (box.pk, box.number)
    assert (event.dst_block_id, event.dst_block_code) == (blocks["F1"].pk, "F1")
    assert TARGET_SLOT.to_slot(event, "F1") == S("F1-31-2-1")
    assert event.src_block_id is None
    assert (event.actor_kind, event.actor_id) == ("USER", 1)
    assert stage_of(box) == ("IN_YARD", "")
    assert code_used("F1")
    assert not code_used("F2")
    # Không ghi AuditEntry: điểm vào tự quyết.
    assert not AuditEntry.objects.exists()


def test_is_code_locked_of_the_api_follows_the_first_place(blocks):
    assert catalog_services.get_block(blocks["F1"].pk).is_code_locked is False

    place(container(), "F1-31-2-1")

    assert catalog_services.get_block(blocks["F1"].pk).is_code_locked is True


def test_place_breaking_a_rule_is_409_with_hc_violations_and_writes_nothing():
    box = container()

    error = refused(lambda: place(box, "F7-1-1-1"))

    assert error.code == ErrorCode.HC_VIOLATION
    assert error.status == 409  # noqa: PLR2004
    assert error.message == f"Không đặt được container {box.number} vào ô F7-1-1-1."
    assert error.hc_violations == [
        {
            "code": "HC-4",
            "message": "Vi phạm HC-4: block F7 là khu nhập, không nhận hàng xuất.",
        },
    ]
    assert error.body()["hc_violations"] == error.hc_violations
    assert claims() == {}
    assert not OperationEvent.objects.exists()
    assert stage_of(box) == ("EXPECTED", "")
    assert not code_used("F7")


def test_hc_violations_keep_the_kernel_order():
    error = refused(lambda: place(container(), "F7-1-1-2"))

    assert [item["code"] for item in error.hc_violations] == ["HC-2", "HC-4"]


def test_max_vgm_comes_from_the_setting(settings):
    heavy = container(vgm_kg=31_000)

    error = refused(lambda: place(heavy, "F1-1-1-1"))
    settings.MIS_MAX_VGM_KG = 40_000
    place(heavy, "F1-1-1-1")

    assert [item["code"] for item in error.hc_violations] == ["HC-8"]
    assert stage_of(heavy)[0] == "IN_YARD"


@pytest.mark.parametrize("stage", ["IN_YARD", "ON_TRUCK", "VOID"])
def test_place_of_a_container_not_expected_is_409(stage):
    box = container(stage=stage)

    error = refused(lambda: place(box, "F1-1-1-1"))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "chỉ đặt được container Dự kiến vào bãi" in error.message
    assert claims() == {}
    assert not OperationEvent.objects.exists()


def test_placing_twice_is_409():
    box = container()
    place(box, "F1-1-1-1")

    error = refused(lambda: place(box, "F1-2-1-1"))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert claims() == {box.pk: ("OCCUPIED", S("F1-1-1-1"))}
    assert OperationEvent.objects.count() == 1


def test_an_occupied_slot_is_hc1():
    place(container(1), "F1-1-1-1")

    error = refused(lambda: place(container(2), "F1-1-1-1"))

    assert [item["code"] for item in error.hc_violations] == ["HC-1"]


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("F1-99-1-1", "Ô F1-99-1-1 nằm ngoài block F1 (block có 75 bay, 6 row)."),
        ("F1-1-7-1", "Ô F1-1-7-1 nằm ngoài block F1 (block có 75 bay, 6 row)."),
        ("Z9-1-1-1", "Block Z9 không có trong bãi."),
    ],
)
def test_a_slot_outside_the_yard_is_422_on_slot(code, message):
    box = container()

    error = refused(lambda: place(box, code))

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert error.fields == {"slot": [message]}
    assert stage_of(box)[0] == "EXPECTED"


def test_missing_container_is_404():
    error = refused(
        lambda: run(
            lambda: services.place(
                ACTOR,
                container_id=999_999,
                slot=S("F1-1-1-1"),
                cause=SEED,
            ),
        ),
    )

    assert error.code == ErrorCode.NOT_FOUND


def test_place_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.place(ACTOR, container_id=1, slot=S("F1-1-1-1"), cause=SEED)


def test_cause_order_needs_an_order_and_logs_it():
    box = container()
    order = EventOrder(order_id=11, order_kind="GATE_IN", equipment_id=5)

    with pytest.raises(ValueError, match="cause ORDER"):
        place(box, "F1-1-1-1", EventCause.ORDER)
    place(box, "F1-1-1-1", EventCause.ORDER, order=order, holder_order_id=11)

    event = OperationEvent.objects.get()
    assert (event.cause, event.order_id, event.order_kind, event.equipment_id) == (
        "ORDER",
        11,
        "GATE_IN",
        5,
    )
    assert SlotClaim.objects.get().holder_order_id == 11  # noqa: PLR2004


def test_place_onto_its_own_reservation_replaces_it():
    box = container()
    create_claim(box, "F1-1-1-1", "RESERVED", holder_order_id=7, seq=1)

    place(box, "F1-1-1-1", holder_order_id=7)

    assert claims() == {box.pk: ("OCCUPIED", S("F1-1-1-1"))}


def test_a_reservation_of_another_order_is_hc1():
    other = container(2)
    create_claim(other, "F1-1-1-1", "RESERVED", holder_order_id=8, seq=1)

    error = refused(lambda: place(container(1), "F1-1-1-1", holder_order_id=7))

    assert [item["code"] for item in error.hc_violations] == ["HC-1"]


# ---------------------------------------------------------------------------
# Dời.
# ---------------------------------------------------------------------------


def test_move_changes_the_claim_logs_both_slots_and_keeps_the_stage(blocks):
    box = container()
    place(box, "F1-31-2-1")

    result = move(box, "F2-10-1-1")

    assert claims() == {box.pk: ("OCCUPIED", S("F2-10-1-1"))}
    event = OperationEvent.objects.get(kind="MOVE")
    assert result == services.Placement(box.pk, S("F2-10-1-1"), event.pk)
    assert SOURCE_SLOT.to_slot(event, event.src_block_code) == S("F1-31-2-1")
    assert TARGET_SLOT.to_slot(event, event.dst_block_code) == S("F2-10-1-1")
    assert (event.src_block_id, event.dst_block_id) == (
        blocks["F1"].pk,
        blocks["F2"].pk,
    )
    assert event.exit_via == ""
    assert stage_of(box) == ("IN_YARD", "")
    assert code_used("F2")
    assert OperationEvent.objects.count() == 2  # noqa: PLR2004


def test_move_clears_the_leaving_order():
    box = container()
    place(box, "F1-1-1-1")
    SlotClaim.objects.update(leaving_order_id=4)

    move(box, "F1-2-1-1")

    assert SlotClaim.objects.get().leaving_order_id is None


def test_move_from_under_a_stack_is_hc2():
    lower, upper = container(1), container(2)
    place(lower, "F1-1-1-1")
    place(upper, "F1-1-1-2")

    error = refused(lambda: move(lower, "F1-5-1-1"))

    assert [item["code"] for item in error.hc_violations] == ["HC-2"]
    assert error.message == f"Không dời được container {lower.number} sang ô F1-5-1-1."
    assert claims()[lower.pk] == ("OCCUPIED", S("F1-1-1-1"))


@pytest.mark.parametrize("stage", ["EXPECTED", "ON_TRUCK"])
def test_move_of_a_container_not_in_the_yard_is_409(stage):
    box = container(stage=stage)

    error = refused(lambda: move(box, "F1-1-1-1"))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "không nằm trong bãi nên không dời được" in error.message


def test_move_of_an_in_yard_container_without_a_claim_is_409():
    box = container(stage="IN_YARD")

    error = refused(lambda: move(box, "F1-1-1-1"))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert (
        error.message == f"Container {box.number} chưa có ô trong bãi, không dời được."
    )


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("F1-99-1-1", "Ô F1-99-1-1 nằm ngoài block F1 (block có 75 bay, 6 row)."),
        ("F1-1-1-1", "Container đang ở ô F1-1-1-1. Chọn ô khác."),
    ],
)
def test_a_wrong_target_is_422_on_target(code, message):
    box = container()
    place(box, "F1-1-1-1")

    error = refused(lambda: move(box, code))

    assert error.fields == {"target": [message]}
    assert OperationEvent.objects.count() == 1


# ---------------------------------------------------------------------------
# Nhấc.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_via", "stage"),
    [(YardExit.VESSEL, ("DEPARTED", "VESSEL")), (YardExit.TRUCK, ("ON_TRUCK", ""))],
)
def test_remove_deletes_the_claim_logs_and_sets_the_stage(blocks, exit_via, stage):
    box = container()
    place(box, "F1-31-2-1")

    result = remove(box, exit_via)

    assert claims() == {}
    event = OperationEvent.objects.get(kind="REMOVE")
    assert result == services.Removal(box.pk, S("F1-31-2-1"), event.pk, ())
    assert SOURCE_SLOT.to_slot(event, event.src_block_code) == S("F1-31-2-1")
    assert event.src_block_id == blocks["F1"].pk
    assert event.dst_block_id is None
    assert event.exit_via == exit_via.value
    assert stage_of(box) == stage


def test_remove_from_under_a_stack_is_hc2_and_writes_nothing():
    lower, upper = container(1), container(2)
    place(lower, "F1-1-1-1")
    place(upper, "F1-1-1-2")

    error = refused(lambda: remove(lower, YardExit.VESSEL))

    assert error.code == ErrorCode.HC_VIOLATION
    assert error.hc_violations == [
        {
            "code": "HC-2",
            "message": (
                "Vi phạm HC-2: bỏ trống ô F1-1-1-1 sẽ để container ở ô F1-1-1-2 "
                "lơ lửng."
            ),
        },
    ]
    assert len(claims()) == 2  # noqa: PLR2004
    assert OperationEvent.objects.count() == 2  # noqa: PLR2004
    assert stage_of(lower) == ("IN_YARD", "")


def test_remove_returns_orphaned_reservations():
    box, waiting = container(1), container(2)
    place(box, "F1-1-1-1")
    create_claim(waiting, "F1-1-1-2", "RESERVED", holder_order_id=9, seq=1)

    result = remove(box, YardExit.TRUCK)

    (orphan,) = result.orphaned
    assert (orphan.slot, orphan.kind, orphan.holder_order_id) == (
        S("F1-1-1-2"),
        hc.ClaimKind.RESERVED,
        9,
    )
    # Bên gọi quyết định số phận claim giữ chỗ: story này không xóa nó.
    assert claims() == {waiting.pk: ("RESERVED", S("F1-1-1-2"))}


def test_move_returns_orphaned_reservations_above_the_source():
    box, waiting = container(1), container(2)
    place(box, "F1-1-1-1")
    create_claim(waiting, "F1-1-1-2", "RESERVED", holder_order_id=9, seq=1)

    result = move(box, "F1-5-1-1")

    (orphan,) = result.orphaned
    assert (orphan.slot, orphan.kind, orphan.holder_order_id) == (
        S("F1-1-1-2"),
        hc.ClaimKind.RESERVED,
        9,
    )
    assert claims() == {
        box.pk: ("OCCUPIED", S("F1-5-1-1")),
        waiting.pk: ("RESERVED", S("F1-1-1-2")),
    }
    assert place(container(3), "F1-6-1-1").orphaned == ()


def test_move_onto_its_own_reservation_replaces_it():
    box = container()
    place(box, "F1-1-1-1")
    create_claim(box, "F2-1-1-1", "RESERVED", holder_order_id=7, seq=1)

    move(box, "F2-1-1-1", holder_order_id=7)

    assert claims() == {box.pk: ("OCCUPIED", S("F2-1-1-1"))}
    assert SlotClaim.objects.count() == 1
    assert OperationEvent.objects.filter(kind="MOVE").count() == 1


@pytest.mark.parametrize("operation", ["move", "remove"])
def test_move_and_remove_by_order_log_the_order(operation):
    box = container()
    place(box, "F1-1-1-1")
    order = EventOrder(
        order_id=21,
        order_kind="YARD_SHIFT",
        equipment_id=6,
        suggestion_source="MANUAL",
    )

    if operation == "move":
        move(box, "F1-2-1-1", EventCause.ORDER, order=order)
    else:
        remove(box, YardExit.VESSEL, EventCause.ORDER, order=order)

    event = OperationEvent.objects.get(kind=operation.upper())
    assert (
        event.cause,
        event.order_id,
        event.order_kind,
        event.equipment_id,
        event.suggestion_source,
    ) == ("ORDER", 21, "YARD_SHIFT", 6, "MANUAL")


@pytest.mark.parametrize("stage", ["EXPECTED", "ON_TRUCK", "DEPARTED"])
def test_remove_of_a_container_not_in_the_yard_is_409(stage):
    values = {"exit_via": "VESSEL"} if stage == "DEPARTED" else {}
    box = container(stage=stage, **values)

    error = refused(lambda: remove(box, YardExit.TRUCK))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert not OperationEvent.objects.exists()


# ---------------------------------------------------------------------------
# Bị từ chối trong transaction của bên gọi; SLOT_TAKEN.
# ---------------------------------------------------------------------------


def test_refusals_inside_the_callers_transaction_write_nothing():
    """Bên gọi (vd. import) bắt lỗi của từng lần gọi rồi đi tiếp trong cùng
    transaction: lần bị từ chối không để lại claim, sự kiện hay đổi giai đoạn nào."""
    lower, upper, other, wrong = container(1), container(2), container(3), container(4)
    place(lower, "F1-1-1-1")
    place(upper, "F1-1-1-2")
    before = (claims(), OperationEvent.objects.count())

    @entrypoint
    def batch() -> None:
        for call in (
            lambda: services.place(
                ACTOR,
                container_id=wrong.pk,
                slot=S("F7-1-1-1"),
                cause=SEED,
            ),
            lambda: services.remove(
                ACTOR,
                container_id=lower.pk,
                exit_via=YardExit.VESSEL,
                cause=SEED,
            ),
            lambda: services.move(
                ACTOR,
                container_id=other.pk,
                target=S("F1-3-1-1"),
                cause=SEED,
            ),
        ):
            with pytest.raises(DomainError), transaction.atomic():
                call()
        # Transaction vẫn dùng được.
        services.place(ACTOR, container_id=other.pk, slot=S("F2-1-1-1"), cause=SEED)

    batch()

    claims_before, events_before = before
    assert claims() == {**claims_before, other.pk: ("OCCUPIED", S("F2-1-1-1"))}
    assert OperationEvent.objects.count() == events_before + 1
    assert [stage_of(box)[0] for box in (lower, upper, other, wrong)] == [
        "IN_YARD",
        "IN_YARD",
        "IN_YARD",
        "EXPECTED",
    ]


def test_unique_slot_hit_despite_the_lock_is_409_slot_taken(monkeypatch):
    """Một lần ghi không qua `yard.services` (không lấy khóa block) chiếm ô ngay sau
    bước kiểm: unique của CSDL bật lên, 409 SLOT_TAKEN, không ghi gì của lần đặt."""
    box, intruder = container(1), container(2)
    original = hc.check

    def check_then_intrude(projection, change, *, max_vgm_kg):
        result = original(projection, change, max_vgm_kg=max_vgm_kg)
        create_claim(intruder, "F1-31-2-1")
        return result

    monkeypatch.setattr(hc, "check", check_then_intrude)

    @entrypoint
    def attempt() -> DomainError:
        with pytest.raises(DomainError) as caught:
            services.place(ACTOR, container_id=box.pk, slot=S("F1-31-2-1"), cause=SEED)
        # Savepoint của phần ghi đã rollback: transaction vẫn dùng được.
        assert SlotClaim.objects.filter(container=intruder).exists()
        return caught.value

    error = attempt()

    assert error.code == ErrorCode.SLOT_TAKEN
    assert error.message == "Ô F1-31-2-1 vừa được gán cho lệnh khác. Chọn ô khác."
    assert claims() == {intruder.pk: ("OCCUPIED", S("F1-31-2-1"))}
    assert not OperationEvent.objects.exists()
    assert stage_of(box)[0] == "EXPECTED"
    assert not code_used("F1")


def test_another_unique_hit_is_an_integrity_error_not_slot_taken(monkeypatch):
    """Chốt chặn "một OCCUPIED mỗi container" bật lên (ghi không qua service chen vào):
    lỗi lập trình, IntegrityError đi tiếp nguyên vẹn; savepoint rollback, không ghi gì
    của lần đặt."""
    box = container(1)
    original = hc.check

    def check_then_intrude(projection, change, *, max_vgm_kg):
        result = original(projection, change, max_vgm_kg=max_vgm_kg)
        create_claim(box, "F1-50-1-1")
        return result

    monkeypatch.setattr(hc, "check", check_then_intrude)

    @entrypoint
    def attempt() -> None:
        with pytest.raises(IntegrityError, match=OCCUPIED_CONTAINER_UNIQUE):
            services.place(ACTOR, container_id=box.pk, slot=S("F1-31-2-1"), cause=SEED)
        # Transaction vẫn dùng được.
        assert SlotClaim.objects.filter(container=box).count() == 1

    attempt()

    assert claims() == {box.pk: ("OCCUPIED", S("F1-50-1-1"))}
    assert not OperationEvent.objects.exists()
    assert stage_of(box)[0] == "EXPECTED"
    assert not code_used("F1")


@pytest.mark.parametrize(
    "call",
    [
        lambda box: services.place(
            ACTOR,
            container_id=box.pk,
            slot=S("F1-2-1-1"),
            cause=EventCause.UNDO,
        ),
        lambda box: services.move(
            ACTOR,
            container_id=box.pk,
            target=S("F1-2-1-1"),
            cause=EventCause.UNDO,
        ),
        lambda box: services.remove(
            ACTOR,
            container_id=box.pk,
            exit_via=YardExit.TRUCK,
            cause=EventCause.UNDO,
        ),
    ],
    ids=["place", "move", "remove"],
)
def test_cause_undo_is_refused_before_any_write(call):
    """Sự kiện UNDO phải có `reverses_id`; ba hàm lõi chưa nhận hoàn tác (epic sau)."""
    box = container()
    place(box, "F1-1-1-1")
    before = (claims(), OperationEvent.objects.count())

    with pytest.raises(ValueError, match="cause UNDO cần reverses_id"):
        run(lambda: call(box))

    assert (claims(), OperationEvent.objects.count()) == before
    assert stage_of(box) == ("IN_YARD", "")


# ---------------------------------------------------------------------------
# Khóa: block trước Container, nhiều block theo id tăng; thử lại khi bị dời.
# ---------------------------------------------------------------------------


def test_locks_blocks_in_ascending_order_before_the_container(blocks, monkeypatch):
    box = container()
    place(box, "F2-1-1-1")
    calls: list[tuple[Any, ...]] = []
    original_lock = services.advisory_xact_lock
    original_row = containers_services.lock_container

    def spy_lock(namespace, key):
        calls.append(("block", namespace, key))
        original_lock(namespace, key)

    def spy_row(container_id):
        calls.append(("container", container_id))
        return original_row(container_id)

    monkeypatch.setattr(services, "advisory_xact_lock", spy_lock)
    monkeypatch.setattr(containers_services, "lock_container", spy_row)

    move(box, "F1-1-1-1")

    first, second = sorted([blocks["F1"].pk, blocks["F2"].pk])
    assert calls == [
        ("block", LockNamespace.BLOCK, first),
        ("block", LockNamespace.BLOCK, second),
        ("container", box.pk),
    ]


def test_a_container_moved_meanwhile_is_retried_then_conflict(blocks, monkeypatch):
    """Lần đọc không khóa thấy block cũ (container vừa bị dời): khóa lại cả block
    mới rồi làm tiếp; luôn thấy block cũ thì sau 3 lần là 409 CONFLICT_RETRY."""
    box = container()
    place(box, "F2-1-1-1")
    stale = blocks["F5"].pk
    reads = iter([stale])
    original = services._occupied_block_id  # noqa: SLF001

    def first_read_is_stale(container_id):
        return next(reads, None) or original(container_id)

    monkeypatch.setattr(services, "_occupied_block_id", first_read_is_stale)
    move(box, "F1-1-1-1")
    assert claims() == {box.pk: ("OCCUPIED", S("F1-1-1-1"))}

    monkeypatch.setattr(services, "_occupied_block_id", lambda container_id: stale)
    error = refused(lambda: move(box, "F2-2-1-1"))
    assert error.code == ErrorCode.CONFLICT_RETRY
    assert claims() == {box.pk: ("OCCUPIED", S("F1-1-1-1"))}


@pytest.mark.django_db(transaction=True)
def test_two_places_into_one_slot_at_once_one_wins(monkeypatch):
    """Hai transaction đặt hai container vào cùng một ô, cả hai đã qua bước đọc không
    khóa: khóa block cho từng lần đi lần lượt, lần sau thấy ô đã có container: 409."""
    first, second = container(1), container(2)
    barrier = threading.Barrier(2)
    original = catalog_services.find_block_id

    def find_after_both_arrive(code: str) -> int | None:
        barrier.wait(timeout=10)
        return original(code)

    monkeypatch.setattr(catalog_services, "find_block_id", find_after_both_arrive)

    def placing(box: Container) -> Callable[[], services.Placement]:
        return lambda: run(
            lambda: services.place(
                ACTOR,
                container_id=box.pk,
                slot=S("F1-31-2-1"),
                cause=SEED,
            ),
        )

    successes, errors = split_outcomes(run_together(placing(first), placing(second)))

    assert len(successes) == 1
    assert [error.status for error in errors] == [409]
    assert [error.code for error in errors] == [ErrorCode.HC_VIOLATION]
    assert [item["code"] for item in errors[0].hc_violations] == ["HC-1"]
    assert SlotClaim.objects.count() == 1
    assert OperationEvent.objects.count() == 1
    winner = successes[0].container_id
    assert SlotClaim.objects.get().container_id == winner
    assert sorted(Container.objects.values_list("stage", flat=True)) == [
        "EXPECTED",
        "IN_YARD",
    ]


# ---------------------------------------------------------------------------
# Gộp sự kiện = tập claim OCCUPIED.
# ---------------------------------------------------------------------------


def test_replaying_a_fixed_scenario_of_20_operations_gives_the_occupied_claims():
    boxes = {serial: container(serial) for serial in range(1, 10)}
    vessel, truck = YardExit.VESSEL, YardExit.TRUCK
    scenario: list[tuple[str, int, Any]] = [
        ("place", 1, "F1-1-1-1"),
        ("place", 2, "F1-1-1-2"),
        ("place", 3, "F1-1-1-3"),
        ("place", 4, "F2-5-2-1"),
        ("place", 5, "F2-5-2-2"),
        ("move", 3, "F2-5-2-3"),
        ("place", 6, "F1-2-1-1"),
        ("remove", 3, truck),
        ("move", 2, "F1-2-1-2"),
        ("remove", 1, vessel),
        ("place", 7, "F1-1-1-1"),
        ("place", 8, "F1-1-1-2"),
        ("move", 5, "F1-1-1-3"),
        ("move", 4, "F2-6-1-1"),
        ("remove", 5, truck),
        ("remove", 8, vessel),
        ("move", 7, "F2-6-1-2"),
        ("place", 9, "F1-1-1-1"),
        ("move", 2, "F1-1-1-2"),
        ("remove", 6, truck),
    ]
    operations = {"place": place, "move": move, "remove": remove}

    for name, serial, argument in scenario:
        operations[name](boxes[serial], argument)

    assert OperationEvent.objects.count() == len(scenario)
    expected = {
        boxes[2].pk: S("F1-1-1-2"),
        boxes[4].pk: S("F2-6-1-1"),
        boxes[7].pk: S("F2-6-1-2"),
        boxes[9].pk: S("F1-1-1-1"),
    }
    assert occupied() == expected
    assert occupancy(logged_events()) == expected


@pytest.mark.django_db(transaction=True)
def test_replay_follows_ids_when_an_earlier_transaction_writes_later():
    """Transaction B bắt đầu trước (occurred_at nhỏ hơn) nhưng đặt Y vào ô S sau khi
    transaction A (bắt đầu sau) nhấc X khỏi S và commit: sắp theo id vẫn đúng bãi."""
    x, y = container(1), container(2)
    place(x, "F1-1-1-1")
    b_started, a_done = threading.Event(), threading.Event()

    @entrypoint
    def transaction_b() -> services.Placement:
        Container.objects.filter(pk=y.pk).exists()  # transaction B bắt đầu ở đây
        b_started.set()
        assert a_done.wait(timeout=10)
        return services.place(ACTOR, container_id=y.pk, slot=S("F1-1-1-1"), cause=SEED)

    def transaction_a() -> services.Removal:
        assert b_started.wait(timeout=10)
        try:
            return remove(x, YardExit.TRUCK)
        finally:
            a_done.set()

    successes, errors = split_outcomes(run_together(transaction_b, transaction_a))

    assert errors == []
    assert len(successes) == 2  # noqa: PLR2004
    removal, placement = (
        OperationEvent.objects.get(kind="REMOVE"),
        OperationEvent.objects.get(kind="PLACE", container_id=y.pk),
    )
    assert placement.occurred_at < removal.occurred_at
    assert placement.pk > removal.pk
    assert occupancy(logged_events()) == occupied() == {y.pk: S("F1-1-1-1")}
