"""Giữ ô và đánh dấu container sắp rời (`yard.services`, story 4.2 phần A): `reserve`,
`release_reservation`, `mark_leaving`, `clear_leaving`, `lock_container_claim_blocks`.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F5, F6 là khu xuất); container đặt vào ô
qua `place`. Id lệnh là số trơn (`yard` không biết bảng lệnh).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.db import connection

from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

ACTOR = SYSTEM
S = Slot.parse


@pytest.fixture(autouse=True)
def _blocks(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def box(serial: int) -> Container:
    return create_container(container_number(serial), vgm_kg=20_000)


def placed(serial: int, code: str) -> Container:
    container = box(serial)
    run(
        lambda: services.place(
            ACTOR,
            container_id=container.pk,
            slot=S(code),
            cause=EventCause.SEED,
        ),
    )
    return container


def reserve(order_id: int, container: Container, code: str) -> services.Reservation:
    def call() -> services.Reservation:
        services.lock_container_claim_blocks(container.pk, [S(code)])
        return services.reserve(order_id, container.pk, S(code))

    return run(call)


def reserved_claims() -> list[tuple[int | None, str, int | None]]:
    """(lệnh giữ, ô, seq) của mọi claim RESERVED, theo id."""
    return [
        (
            claim.holder_order_id,
            f"{claim.block.code}-{claim.bay}-{claim.row}-{claim.tier}",
            claim.seq,
        )
        for claim in SlotClaim.objects.filter(kind="RESERVED").order_by("pk")
    ]


def refused(call: Callable[[], object]) -> DomainError:
    with pytest.raises(DomainError) as caught:
        run(call)
    return caught.value


# ---------------------------------------------------------------------------
# reserve
# ---------------------------------------------------------------------------


def test_reserve_writes_one_reserved_claim_with_a_seq_from_the_sequence():
    first, second = box(1), box(2)

    one = reserve(101, first, "F6-12-3-1")
    two = reserve(102, second, "F6-13-3-1")

    assert one == services.Reservation(rests_on=(), orphaned=())
    assert two == services.Reservation(rests_on=(), orphaned=())
    (_, _, seq_1), (_, _, seq_2) = reserved_claims()
    assert [claim[:2] for claim in reserved_claims()] == [
        (101, "F6-12-3-1"),
        (102, "F6-13-3-1"),
    ]
    assert seq_1 is not None
    assert seq_2 is not None
    assert seq_2 > seq_1
    assert SlotClaim.objects.get(holder_order_id=101).container_id == first.pk
    # Giữ ô không ghi OperationEvent.
    assert not OperationEvent.objects.exists()


def test_reserve_on_top_of_an_earlier_reservation_rests_on_its_order():
    reserve(101, box(1), "F6-12-3-1")

    result = reserve(102, box(2), "F6-12-3-2")

    assert result.rests_on == (101,)
    assert result.orphaned == ()


def test_reserve_above_an_occupied_container_rests_on_no_order():
    placed(1, "F5-31-2-1")

    assert reserve(102, box(2), "F5-31-2-2").rests_on == ()


def test_reserving_the_same_slot_again_keeps_the_claim_and_its_seq():
    container = box(1)
    reserve(101, container, "F6-12-3-1")
    before = reserved_claims()

    again = reserve(101, container, "F6-12-3-1")

    assert again == services.Reservation()
    assert reserved_claims() == before


def test_moving_a_reservation_orphans_the_order_resting_on_the_old_slot():
    first = box(1)
    reserve(101, first, "F6-12-3-1")
    reserve(102, box(2), "F6-12-3-2")
    (_, _, old_seq), _ = reserved_claims()

    moved = reserve(101, first, "F6-20-1-1")

    assert moved == services.Reservation(rests_on=(), orphaned=(102,))
    claims = {holder: (slot, seq) for holder, slot, seq in reserved_claims()}
    assert claims[101][0] == "F6-20-1-1"
    assert claims[101][1] > old_seq
    # Claim bị orphaned vẫn nằm lại: bên gọi quyết định (phần B tạm dừng lệnh 102).
    assert claims[102][0] == "F6-12-3-2"


def test_slot_held_by_another_order_is_slot_taken_and_writes_nothing():
    reserve(101, box(1), "F6-12-3-1")
    before = reserved_claims()
    other = box(2)

    error = refused(lambda: services.reserve(102, other.pk, S("F6-12-3-1")))

    assert error.code == ErrorCode.SLOT_TAKEN
    assert error.message == "Ô F6-12-3-1 vừa được gán cho lệnh khác. Chọn ô khác."
    assert reserved_claims() == before


def test_slot_with_a_container_is_slot_taken():
    placed(1, "F6-12-3-1")

    error = refused(lambda: services.reserve(102, box(2).pk, S("F6-12-3-1")))

    assert error.code == ErrorCode.SLOT_TAKEN


def test_floating_reservation_is_an_hc_violation():
    error = refused(lambda: services.reserve(101, box(1).pk, S("F6-12-3-2")))

    assert error.code == ErrorCode.HC_VIOLATION
    assert [item["code"] for item in error.hc_violations] == ["HC-2"]
    assert not SlotClaim.objects.exists()


def test_reservation_cannot_rest_on_a_leaving_container():
    below = placed(1, "F5-31-2-1")
    run(lambda: services.mark_leaving(900, below.pk))
    container = box(2)

    error = refused(lambda: services.reserve(101, container.pk, S("F5-31-2-2")))

    assert error.code == ErrorCode.HC_VIOLATION
    assert error.hc_violations == [
        {
            "code": "HC-2",
            "message": (
                "Vi phạm HC-2: container ở ô dưới F5-31-2-1 sắp rời đi, không đỡ được "
                "ô F5-31-2-2."
            ),
        },
    ]
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()


def test_wrong_direction_is_an_hc_violation_with_its_message():
    importer = create_container(container_number(3), direction="IMPORT")

    error = refused(lambda: services.reserve(101, importer.pk, S("F6-12-3-1")))

    assert error.code == ErrorCode.HC_VIOLATION
    assert error.message == (
        f"Không giữ được ô F6-12-3-1 cho container {importer.number}."
    )
    assert [item["code"] for item in error.hc_violations] == ["HC-4"]


def test_unknown_block_is_a_field_error():
    error = refused(lambda: services.reserve(101, box(1).pk, S("Z9-1-1-1")))

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert list(error.fields) == ["target"]


# ---------------------------------------------------------------------------
# release_reservation
# ---------------------------------------------------------------------------


def test_release_deletes_the_claim_and_returns_orphaned_orders():
    reserve(101, box(1), "F6-12-3-1")
    reserve(102, box(2), "F6-12-3-2")

    orphaned = run(lambda: services.release_reservation(101))

    assert orphaned == (102,)
    assert [claim[0] for claim in reserved_claims()] == [102]


def test_release_without_a_claim_does_nothing():
    assert run(lambda: services.release_reservation(101)) == ()


def test_reserved_holder_at_names_the_order_holding_the_slot():
    """Story 4.9: chỉ claim `RESERVED` có lệnh giữ; ô có container, ô trống, block không
    có thì None."""
    reserve(101, box(1), "F6-12-3-1")
    placed(2, "F5-31-2-1")

    assert services.reserved_holder_at(S("F6-12-3-1")) == 101
    assert services.reserved_holder_at(S("F5-31-2-1")) is None
    assert services.reserved_holder_at(S("F6-12-3-2")) is None
    assert services.reserved_holder_at(S("Z9-1-1-1")) is None


# ---------------------------------------------------------------------------
# mark_leaving / clear_leaving
# ---------------------------------------------------------------------------


def leaving_of(container: Container) -> int | None:
    return SlotClaim.objects.get(container=container, kind="OCCUPIED").leaving_order_id


def test_mark_leaving_sets_the_order_and_returns_the_reservation_above():
    container = placed(1, "F5-31-2-1")
    reserve(102, box(2), "F5-31-2-2")

    orphaned = run(lambda: services.mark_leaving(101, container.pk))

    assert orphaned == (102,)
    assert leaving_of(container) == 101
    assert not OperationEvent.objects.filter(kind="MOVE").exists()


def test_mark_leaving_twice_by_the_same_order_changes_nothing():
    container = placed(1, "F5-31-2-1")
    run(lambda: services.mark_leaving(101, container.pk))

    assert run(lambda: services.mark_leaving(101, container.pk)) == ()
    assert leaving_of(container) == 101


def test_mark_leaving_when_another_order_marked_it_is_container_has_order():
    container = placed(1, "F5-31-2-1")
    run(lambda: services.mark_leaving(101, container.pk))

    error = refused(lambda: services.mark_leaving(102, container.pk))

    assert isinstance(error, services.ContainerHasOrderError)
    assert error.code == ErrorCode.CONTAINER_HAS_ORDER
    assert error.order_id == 101
    assert leaving_of(container) == 101


def test_mark_leaving_a_container_not_in_the_yard_is_invalid_transition():
    error = refused(lambda: services.mark_leaving(101, box(1).pk))

    assert error.code == ErrorCode.INVALID_TRANSITION


def test_clear_leaving_only_clears_the_marking_order():
    container = placed(1, "F5-31-2-1")
    run(lambda: services.mark_leaving(101, container.pk))

    run(lambda: services.clear_leaving(102, container.pk))
    assert leaving_of(container) == 101

    run(lambda: services.clear_leaving(101, container.pk))
    assert leaving_of(container) is None


# ---------------------------------------------------------------------------
# lock_container_claim_blocks
# ---------------------------------------------------------------------------


def _held_block_locks() -> set[int]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT objid FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
            "AND pid = pg_backend_pid()",
            [int(LockNamespace.BLOCK)],
        )
        return {row[0] for row in cursor.fetchall()}


def block_id(code: str) -> int:
    return Block.objects.get(code=code).pk


def test_lock_takes_blocks_of_every_claim_and_of_the_slots_then_the_container(
    monkeypatch,
):
    container = placed(1, "F5-31-2-1")
    reserve(101, container, "F6-12-3-1")
    order: list[tuple[str, list[int]]] = []
    real_blocks = services.lock_blocks
    real_row = containers_services.lock_container

    def record_blocks(ids):
        ids = sorted(ids)
        order.append(("blocks", ids))
        real_blocks(ids)

    def record_row(container_id):
        order.append(("container", [container_id]))
        return real_row(container_id)

    monkeypatch.setattr(services, "lock_blocks", record_blocks)
    monkeypatch.setattr(containers_services, "lock_container", record_row)

    def call() -> set[int]:
        services.lock_container_claim_blocks(container.pk, [S("F2-1-1-1")])
        return _held_block_locks()

    held = run(call)

    expected = sorted([block_id("F5"), block_id("F6"), block_id("F2")])
    assert held == set(expected)
    assert order == [("blocks", expected), ("container", [container.pk])]


def test_lock_retries_on_a_stale_read_then_conflict_retry(monkeypatch):
    """Lần đọc không khóa thấy tập block cũ (claim vừa đổi block): khóa thêm block mới
    rồi đọc lại; luôn thấy tập cũ thì sau `LOCK_ATTEMPTS` lần là 409
    `CONFLICT_RETRY`."""
    container = placed(1, "F5-31-2-1")
    stale = {block_id("F2")}
    reads = iter([stale])
    original = services._container_claim_block_ids  # noqa: SLF001

    def first_read_is_stale(container_id):
        return next(reads, None) or original(container_id)

    monkeypatch.setattr(services, "_container_claim_block_ids", first_read_is_stale)

    def call() -> set[int]:
        services.lock_container_claim_blocks(container.pk)
        return _held_block_locks()

    assert run(call) == {block_id("F2"), block_id("F5")}

    calls = iter(range(100))

    def always_moving(container_id):
        # Mỗi lần đọc thấy một block khác: khóa không bao giờ đuổi kịp.
        return {block_id(f"F{next(calls) % 12 + 1}")}

    monkeypatch.setattr(services, "_container_claim_block_ids", always_moving)
    error = refused(lambda: services.lock_container_claim_blocks(container.pk))
    assert error.code == ErrorCode.CONFLICT_RETRY


def test_lock_of_a_missing_container_is_not_found():
    error = refused(lambda: services.lock_container_claim_blocks(999_999_999))

    assert error.code == ErrorCode.NOT_FOUND
