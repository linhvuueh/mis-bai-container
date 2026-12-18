"""Story 4.11 phần A: bù một lần dời (`yard.services.undo_move`) và dấu thời gian ghi
của claim (`SlotClaim.changed_at`, trigger CSDL).

Bãi có 24 block mặc định ghi thẳng bằng ORM. Mỗi thao tác chạy trong một lời gọi
`@entrypoint` (savepoint của transaction bọc test), nên giờ CSDL `mis_now()` (giờ bắt
đầu transaction) đứng yên cả test; test dời nó bằng setting `mis.sim_now` của phiên
(`at()`), như đồng hồ mô phỏng, để tách "lúc thao tác gốc" với "sau đó".
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection

from mis.audit import services as audit_services
from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.models import SlotClaim
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

ACTOR = Actor(kind=ActorKind.USER, id=1, label="dieu.do")
UNDOER = Actor(kind=ActorKind.USER, id=2, label="lai.rtg")
S = Slot.parse
T1 = datetime(2026, 11, 29, 3, 0, tzinfo=UTC)
T2 = datetime(2026, 11, 29, 3, 0, 10, tzinfo=UTC)
T3 = datetime(2026, 11, 29, 3, 0, 20, tzinfo=UTC)
T4 = datetime(2026, 11, 29, 3, 0, 30, tzinfo=UTC)
ORDER = EventOrder(order_id=41, order_kind="TRANSFER", equipment_id=7)


@pytest.fixture(autouse=True)
def _yard(db, settings) -> None:
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    at(T1)


def at(moment: datetime) -> None:
    """Giờ CSDL `mis_now()` của phiên (setting `mis.sim_now`; mất khi test rollback)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('mis.sim_now', %s, false)",
            [moment.isoformat()],
        )


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def box(serial: int, code: str | None = None, **values: Any) -> Container:
    container = create_container(container_number(serial), **values)
    if code is not None:
        run(
            lambda: services.place(
                ACTOR,
                container_id=container.pk,
                slot=S(code),
                cause=EventCause.SEED,
            ),
        )
    return container


def move(container: Container, code: str) -> services.Placement:
    return run(
        lambda: services.move(
            ACTOR,
            container_id=container.pk,
            target=S(code),
            cause=EventCause.CORRECTION,
        ),
    )


def undo(container: Container, event_id: int) -> services.Placement:
    return run(
        lambda: services.undo_move(
            UNDOER,
            container_id=container.pk,
            original_event_id=event_id,
            order=ORDER,
        ),
    )


def slot_of(container: Container) -> Slot | None:
    return services.occupied_slots([container.pk]).get(container.pk)


def written() -> dict[str, Any]:
    return {
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
    }


def refused(call: Callable[[], Any]) -> DomainError:
    before = written()
    with pytest.raises(DomainError) as caught:
        call()
    assert caught.value.code is ErrorCode.UNDO_NOT_ALLOWED, caught.value.message
    assert written() == before
    return caught.value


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
        for event in OperationEvent.objects.order_by("id")
    ]


# ---------------------------------------------------------------------------
# `changed_at`: trigger đặt ở mọi lần ghi.
# ---------------------------------------------------------------------------


def test_trigger_stamps_changed_at_on_insert_update_and_save():
    container = box(1)
    claim = create_claim(container, "F1-1-1-1")
    claim.refresh_from_db()
    assert claim.changed_at == T1

    at(T2)
    SlotClaim.objects.filter(pk=claim.pk).update(leaving_order_id=5)
    claim.refresh_from_db()
    assert claim.changed_at == T2

    at(T3)
    claim.changed_at = T1  # giá trị gửi lên bị trigger thay
    claim.leaving_order_id = None
    claim.save()
    claim.refresh_from_db()
    assert claim.changed_at == T3

    # Ghi lại y nguyên (không cột nào đổi): giữ giờ cũ.
    at(T4)
    SlotClaim.objects.filter(pk=claim.pk).update(leaving_order_id=None)
    claim.save()
    claim.refresh_from_db()
    assert claim.changed_at == T3


def test_services_writes_are_stamped_without_the_caller_doing_anything():
    container = box(1, "F1-1-1-1")
    at(T2)
    move(container, "F1-2-1-1")
    assert SlotClaim.objects.get(container=container).changed_at == T2


# ---------------------------------------------------------------------------
# `cause = UNDO` chỉ qua `move` có `reverses_id`.
# ---------------------------------------------------------------------------


def test_place_and_remove_still_refuse_undo_cause():
    container = box(1)
    with pytest.raises(ValueError, match="cause UNDO cần reverses_id"):
        run(
            lambda: services.place(
                ACTOR,
                container_id=container.pk,
                slot=S("F1-1-1-1"),
                cause=EventCause.UNDO,
            ),
        )


def test_move_needs_reverses_id_exactly_with_undo():
    container = box(1, "F1-1-1-1")
    with pytest.raises(ValueError, match="cause UNDO cần reverses_id"):
        run(
            lambda: services.move(
                ACTOR,
                container_id=container.pk,
                target=S("F1-2-1-1"),
                cause=EventCause.UNDO,
            ),
        )
    with pytest.raises(ValueError, match="chỉ UNDO có reverses_id"):
        run(
            lambda: services.move(
                ACTOR,
                container_id=container.pk,
                target=S("F1-2-1-1"),
                cause=EventCause.CORRECTION,
                reverses_id=1,
            ),
        )


# ---------------------------------------------------------------------------
# Hoàn tác đạt.
# ---------------------------------------------------------------------------


def test_undo_moves_the_container_back_with_one_compensating_event():
    container = box(1, "F1-1-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    events = OperationEvent.objects.count()

    placement = undo(container, original.event_id)

    assert placement.slot == S("F1-1-1-1")
    assert slot_of(container) == S("F1-1-1-1")
    claim = SlotClaim.objects.get(container=container)
    assert (claim.kind, claim.leaving_order_id, claim.changed_at) == (
        "OCCUPIED",
        None,
        T2,
    )
    assert OperationEvent.objects.count() == events + 1
    event = OperationEvent.objects.get(pk=placement.event_id)
    assert (
        event.kind,
        event.cause,
        event.reverses_id,
        event.order_id,
        event.order_kind,
        event.equipment_id,
        event.actor_id,
        SOURCE_SLOT.to_slot(event, event.src_block_code),
        TARGET_SLOT.to_slot(event, event.dst_block_code),
    ) == (
        "MOVE",
        "UNDO",
        original.event_id,
        ORDER.order_id,
        "TRANSFER",
        7,
        UNDOER.id,
        S("F1-2-1-1"),
        S("F1-1-1-1"),
    )
    gone = audit_services.get_undoable_event(original.event_id)
    assert gone is not None
    assert gone.reversed
    # Gộp sự kiện (replay) ra đúng bãi hiện tại: cặp gốc + bù không để dấu.
    assert occupancy(logged_events()) == {container.pk: S("F1-1-1-1")}


def test_writes_of_the_original_transaction_do_not_count_as_later_changes():
    """Mọi ghi cùng transaction với thao tác gốc mang cùng `mis_now()`: so sánh strict
    nên không bị coi là "đổi sau"."""
    container = box(1, "F1-1-1-1")
    other = box(2)
    original = move(container, "F1-2-1-1")
    create_claim(other, "F1-1-2-1", "RESERVED")  # chồng khác, cùng lúc
    SlotClaim.objects.filter(container=container).update(leaving_order_id=None)
    at(T2)

    assert undo(container, original.event_id).slot == S("F1-1-1-1")


def test_undo_to_an_upper_tier_across_blocks():
    """Ô nguồn ở tier 2 của block khác (đỡ bởi container dưới, không ai chạm)."""
    below = box(1, "F2-3-1-1")
    container = box(2, "F2-3-1-2")
    original = move(container, "F1-5-2-1")
    at(T2)

    undo(container, original.event_id)

    assert slot_of(container) == S("F2-3-1-2")
    assert slot_of(below) == S("F2-3-1-1")


# ---------------------------------------------------------------------------
# Từ chối: 409 UNDO_NOT_ALLOWED, không ghi gì.
# ---------------------------------------------------------------------------


def test_only_a_move_event_of_the_same_container_is_undone():
    container = box(1, "F1-1-1-1")
    placed = OperationEvent.objects.get(container_id=container.pk)
    other = box(2, "F1-3-1-1")
    original = move(other, "F1-4-1-1")
    at(T2)

    error = refused(lambda: undo(container, placed.pk))
    assert error.message == (
        "Thao tác này không phải một lần dời container; không hoàn tác được."
    )
    refused(lambda: undo(container, original.event_id))
    refused(lambda: undo(container, 999_999_999))


def test_an_event_is_undone_once():
    container = box(1, "F1-1-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    undo(container, original.event_id)

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == "Thao tác này đã được hoàn tác."


def test_container_moved_again_is_refused():
    container = box(1, "F1-1-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    move(container, "F1-3-1-1")

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        f"Container {container.number} không còn ở ô F1-2-1-1; không hoàn tác được."
    )


@pytest.mark.parametrize(
    "later",
    [
        # Container khác đặt lên chồng đích.
        lambda: box(3, "F1-2-1-2"),
        # Container khác đặt vào chồng nguồn (ô nguồn vừa trống).
        lambda: box(3, "F1-1-2-2"),
        # Container dưới ô nguồn bị dời khỏi chồng nguồn.
        lambda: move(Container.objects.get(number=container_number(2)), "F1-7-1-1"),
    ],
    ids=["placed-on-target", "placed-at-source", "moved-out-of-source-stack"],
)
def test_later_event_on_the_container_or_either_stack_is_refused(later):
    below = box(2, "F1-1-2-1")
    container = box(1, "F1-1-2-2")
    original = move(container, "F1-2-1-1")
    assert below.pk
    at(T2)
    later()

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        f"Đã có thao tác khác với container {container.number}, hoặc ở chồng F1-1-2 "
        "hay F1-2-1, sau khi hoàn thành; không hoàn tác được."
    )


def test_later_claim_change_in_either_stack_is_refused():
    container = box(1, "F1-1-1-1")
    other = box(2, "F1-9-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    # Giữ chỗ mới ở ô nguồn (không sinh sự kiện).
    create_claim(other, "F1-1-1-1", "RESERVED", holder_order_id=77)

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        "Chồng F1-1-1 hoặc F1-2-1 đã đổi (giữ chỗ, đánh dấu lấy đi) sau khi hoàn "
        "thành; không hoàn tác được."
    )


def test_container_marked_leaving_after_is_refused():
    container = box(1, "F1-1-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    run(lambda: services.mark_leaving(55, container.pk))

    refused(lambda: undo(container, original.event_id))


def test_reservation_resting_on_the_target_is_refused_even_if_older():
    """Claim giữ chỗ phía trên ô đích có từ trước (cùng lúc thao tác gốc): dời container
    đi sẽ để nó lơ lửng."""
    container = box(1, "F1-1-1-1")
    other = box(2, "F1-9-1-1")
    original = move(container, "F1-2-1-1")
    create_claim(other, "F1-2-1-2", "RESERVED", holder_order_id=77)
    at(T2)

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        "Ô phía trên F1-2-1-1 đã có container hoặc được giữ chỗ; không hoàn tác được."
    )


def test_taken_source_is_refused():
    container = box(1, "F1-1-1-1")
    other = box(2, "F1-9-1-1")
    original = move(container, "F1-2-1-1")
    create_claim(other, "F1-1-1-1", "RESERVED", holder_order_id=77)
    at(T2)

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        "Ô F1-1-1-1 đã có container hoặc được giữ chỗ; không hoàn tác được."
    )


def test_hc_refusal_becomes_undo_not_allowed_with_the_hc_reasons(monkeypatch):
    container = box(1, "F1-1-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            "Không dời được.",
            hc_violations=[{"code": "HC-5", "message": "Sai loại hàng của block."}],
        )

    monkeypatch.setattr(services, "_check", refuse)

    error = refused(lambda: undo(container, original.event_id))
    assert error.message == (
        f"Không đưa container {container.number} về ô F1-1-1-1 được: Sai loại hàng "
        "của block."
    )


def test_stack_claims_cover_only_the_two_stacks():
    """Giữ chỗ mới ở chồng khác (cùng bay, row khác) không chặn hoàn tác."""
    container = box(1, "F1-1-1-1")
    other = box(2, "F1-9-1-1")
    original = move(container, "F1-2-1-1")
    at(T2)
    create_claim(other, "F1-2-2-1", "RESERVED", holder_order_id=77)
    create_claim(box(3), "F1-1-2-1", "RESERVED", holder_order_id=78)

    undo(container, original.event_id)

    assert slot_of(container) == S("F1-1-1-1")
