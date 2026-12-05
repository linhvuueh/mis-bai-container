"""Kiểm của `yard` cho lệnh tác nghiệp (story 4.2 phần B): `reservation_violations`
(kiểm HC chỉ đọc lúc phát hành), `buried_by` (bị đè), `busy_blocks` (block bận),
`revalidate` kiểm thêm claim `RESERVED` (`reserved_violations`) và
`lock_containers_blocks` khóa thêm block của claim đó.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F1, F2 xuất). Claim `RESERVED` ghi thẳng
bằng ORM (`create_claim`; `yard` không biết lệnh, chỉ id số).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.db import connection

from mis.audit.rules.events import EventCause
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.rules.slot import Slot
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.models import SlotClaim
from mis.yard.rules.hc import HcCode
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

S = Slot.parse


@pytest.fixture(autouse=True)
def _blocks(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def placed(code: str, serial: int) -> Container:
    box = create_container(container_number(serial), vgm_kg=20_000)
    run(
        lambda: services.place(
            SYSTEM,
            container_id=box.pk,
            slot=S(code),
            cause=EventCause.SEED,
        ),
    )
    return box


def block_id(code: str) -> int:
    return Block.objects.get(code=code).pk


def violations(order_id: int, container: Container, slot: str) -> list[HcCode]:
    found = run(
        lambda: services.reservation_violations(order_id, container.pk, S(slot)),
    )
    return [violation.code for violation in found]


# ---------------------------------------------------------------------------
# reservation_violations
# ---------------------------------------------------------------------------


def test_free_supported_slot_has_no_violation_and_nothing_is_written():
    placed("F1-5-1-1", 1)
    box = create_container(container_number(2), vgm_kg=20_000)
    claims = SlotClaim.objects.count()

    assert violations(7, box, "F1-5-1-2") == []
    assert SlotClaim.objects.count() == claims


def test_slot_with_another_claim_is_hc1():
    placed("F1-5-1-1", 1)
    box = create_container(container_number(2), vgm_kg=20_000)
    other = create_container(container_number(3), vgm_kg=20_000)
    create_claim(other, "F1-6-1-1", "RESERVED", seq=1, holder_order_id=8)

    assert violations(7, box, "F1-5-1-1") == [HcCode.HC_1]
    assert violations(7, box, "F1-6-1-1") == [HcCode.HC_1]


def test_own_reservation_is_left_out_and_checked_again():
    box = create_container(container_number(2), vgm_kg=20_000)
    create_claim(box, "F1-6-1-1", "RESERVED", seq=1, holder_order_id=7)

    assert violations(7, box, "F1-6-1-1") == []

    # Dữ kiện đổi: chính claim đó nay vi phạm (F1 không phải khu reefer).
    Container.objects.filter(pk=box.pk).update(kind="RF")
    assert violations(7, box, "F1-6-1-1") == [HcCode.HC_5]


def test_floating_slot_is_hc2_and_outside_the_block_is_422():
    box = create_container(container_number(2), vgm_kg=20_000)

    assert violations(7, box, "F1-5-1-2") == [HcCode.HC_2]
    with pytest.raises(DomainError) as caught:
        violations(7, box, "F1-99-1-1")
    assert caught.value.code == ErrorCode.VALIDATION_ERROR


def test_new_reservation_rests_on_an_earlier_reservation():
    other = create_container(container_number(3), vgm_kg=20_000)
    create_claim(other, "F1-6-1-1", "RESERVED", seq=5, holder_order_id=8)
    box = create_container(container_number(2), vgm_kg=20_000)

    # Claim kiểm mang seq lớn hơn mọi seq: được claim giữ chỗ trước đỡ.
    assert violations(7, box, "F1-6-1-2") == []


# ---------------------------------------------------------------------------
# buried_by
# ---------------------------------------------------------------------------


def test_buried_by_lists_the_containers_on_top():
    bottom = placed("F1-5-1-1", 1)
    placed("F1-5-1-2", 2)
    top = placed("F1-5-1-3", 3)
    reserved_for = create_container(container_number(4), vgm_kg=20_000)
    create_claim(reserved_for, "F1-5-1-4", "RESERVED", seq=1, holder_order_id=8)

    assert run(lambda: services.buried_by(bottom.pk)) == (S("F1-5-1-2"), S("F1-5-1-3"))
    assert run(lambda: services.buried_by(top.pk)) == ()


def test_container_outside_the_yard_is_not_buried():
    box = create_container(container_number(1))

    assert run(lambda: services.buried_by(box.pk)) == ()


def test_buried_state_reads_the_stack_with_the_block_projection():
    """Story 5.6: ô của container, claim đè lên nó (tier tăng, kèm container và
    `leaving_order_id`) và bãi dự kiến chỉ của block chứa nó."""
    bottom = placed("F1-5-1-1", 1)
    middle = placed("F1-5-1-2", 2)
    top = placed("F1-5-1-3", 3)
    placed("F2-5-1-1", 4)
    SlotClaim.objects.filter(container=top).update(leaving_order_id=9)

    state = run(lambda: services.buried_state(bottom.pk))
    now = services.buried_state_now(bottom.pk)

    assert state is not None
    assert state == now
    assert state.slot == S("F1-5-1-1")
    assert [claim.slot for claim in state.above] == [S("F1-5-1-2"), S("F1-5-1-3")]
    assert [claim.container.container_id for claim in state.above] == [
        middle.pk,
        top.pk,
    ]
    assert [claim.leaving_order_id for claim in state.above] == [None, 9]
    assert set(state.projection.blocks) == {"F1"}
    assert {slot.block_code for slot in state.projection.claims} == {"F1"}
    assert run(lambda: services.buried_state(top.pk)).above == ()


def test_buried_state_of_a_container_outside_the_yard_is_none():
    box = create_container(container_number(1))

    assert run(lambda: services.buried_state(box.pk)) is None
    assert services.buried_state_now(box.pk) is None
    assert services.buried_now(box.pk) == ()


# ---------------------------------------------------------------------------
# busy_blocks
# ---------------------------------------------------------------------------


def test_busy_blocks_have_a_reservation_or_a_leaving_container():
    leaving = placed("F1-5-1-1", 1)
    SlotClaim.objects.filter(container=leaving).update(leaving_order_id=9)
    placed("F3-5-1-1", 2)
    reserved_for = create_container(container_number(3), vgm_kg=20_000)
    create_claim(reserved_for, "F2-6-1-1", "RESERVED", seq=1, holder_order_id=8)
    ids = [block_id(code) for code in ("F1", "F2", "F3", "F4")]

    assert services.busy_blocks(ids) == {block_id("F1"), block_id("F2")}
    assert services.busy_blocks([]) == set()


# ---------------------------------------------------------------------------
# revalidate: claim RESERVED
# ---------------------------------------------------------------------------


def test_io_revalidate_reports_reserved_claims_that_now_violate():
    box = create_container(container_number(1), vgm_kg=20_000)
    create_claim(box, "F1-6-1-1", "RESERVED", seq=1, holder_order_id=7)

    assert run(lambda: services.revalidate(box.pk)).reserved_violations == {}

    Container.objects.filter(pk=box.pk).update(kind="RF")
    revalidation = run(lambda: services.revalidate(box.pk))

    (violation,) = revalidation.reserved_violations.values()
    assert list(revalidation.reserved_violations) == [7]
    assert violation.code == HcCode.HC_5
    assert violation.message == "Vi phạm HC-5: block F1 không phải khu reefer."
    # Phần OCCUPIED không đổi: lượt không nằm trong bãi nên không có Alert.
    assert revalidation.violations == ()
    assert not box.alerts.exists()
    # Không ghi gì: claim còn nguyên.
    assert SlotClaim.objects.filter(container=box, kind="RESERVED").count() == 1


def _held_block_locks() -> set[int]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT objid FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
            "AND pid = pg_backend_pid()",
            [int(LockNamespace.BLOCK)],
        )
        return {row[0] for row in cursor.fetchall()}


def test_lock_containers_blocks_also_locks_reserved_claim_blocks():
    box = placed("F1-5-1-1", 1)
    create_claim(box, "F2-6-1-1", "RESERVED", seq=1, holder_order_id=7)

    held = run(lambda: (services.lock_containers_blocks([box.pk]), _held_block_locks()))

    assert held[1] == {block_id("F1"), block_id("F2")}
