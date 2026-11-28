"""`operations.services.on_facts_changed` và `lock_container_facts` (story 3.4 phần A):
phản ứng khi dữ kiện container đổi, gate gọi qua đây (gate không import yard);
`lock_containers_facts` (story 3.5 phần A): khóa trước của nhiều container.

Bãi có 24 block mặc định ghi thẳng bằng ORM; container đặt vào ô qua
`yard.services.place`.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import DatabaseError
from django.db import connection
from django.db import connections
from django.db import transaction

from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.visit import AlertKind
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations import services
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

ACTOR = Actor(kind=ActorKind.USER, id=1, label="dieu.do")


@pytest.fixture(autouse=True)
def _blocks(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def placed_cleared(serial: int = 1) -> Container:
    """Hàng xuất GP đủ điều kiện xếp (thông quan, VGM 20.000 kg, seal) đã nằm ở F1."""
    box = create_container(
        container_number(serial),
        vgm_kg=20_000,
        seal_no="SL-01",
        customs_status="CLEARED",
    )
    run(
        lambda: yard_services.place(
            ACTOR,
            container_id=box.pk,
            slot=Slot.parse(f"F1-{serial}-1-1"),
            cause=EventCause.SEED,
        ),
    )
    return box


def test_violation_opens_an_hc_alert_and_condition_is_read_after_it():
    box = placed_cleared()
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")

    reaction = run(lambda: services.on_facts_changed(box.pk))

    assert reaction.alerts_opened == (AlertKind.HC_VIOLATION,)
    # Điều kiện đọc sau revalidate: Alert vừa mở đã làm container bị giữ.
    assert reaction.facts.held is True
    assert [reason.code for reason in reaction.facts.held_reasons] == [
        HoldCode.OPEN_ALERT,
    ]
    assert [alert.kind for alert in reaction.facts.open_alerts] == [
        AlertKind.HC_VIOLATION,
    ]


def test_calling_again_opens_no_second_alert():
    box = placed_cleared()
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    run(lambda: services.on_facts_changed(box.pk))

    reaction = run(lambda: services.on_facts_changed(box.pk))

    assert reaction.alerts_opened == ()
    assert box.alerts.filter(kind="HC_VIOLATION").count() == 1


def test_expected_visit_without_claim_opens_nothing():
    box = create_container(container_number(5), vgm_kg=40_000)

    reaction = run(lambda: services.on_facts_changed(box.pk))

    assert reaction.alerts_opened == ()
    assert not box.alerts.exists()
    assert reaction.facts.id == box.pk


def test_lock_container_facts_of_a_missing_visit_is_404():
    with pytest.raises(DomainError) as caught:
        run(lambda: services.lock_container_facts(999_999_999))

    assert caught.value.code == ErrorCode.NOT_FOUND


def test_clean_claim_auto_resolves_the_hc_alert():
    box = placed_cleared()
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    run(lambda: services.on_facts_changed(box.pk))
    Container.objects.filter(pk=box.pk).update(direction="EXPORT")

    reaction = run(lambda: services.on_facts_changed(box.pk))

    assert reaction.alerts_resolved == (AlertKind.HC_VIOLATION,)
    assert reaction.alerts_opened == ()
    assert reaction.facts.open_alerts == ()
    assert reaction.facts.held is False


def test_hc_still_violated():
    box = placed_cleared()

    assert run(lambda: services.hc_still_violated(box.pk)) is False
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    assert run(lambda: services.hc_still_violated(box.pk)) is True


# ---------------------------------------------------------------------------
# Khóa trước của nhiều container (import cờ hải quan, story 3.5 phần A).
# ---------------------------------------------------------------------------


def _held_block_locks() -> set[int]:
    """Khóa advisory `(BLOCK, id)` mà kết nối hiện tại đang giữ."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT objid FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
            "AND pid = pg_backend_pid()",
            [int(LockNamespace.BLOCK)],
        )
        return {row[0] for row in cursor.fetchall()}


def placed_at(serial: int, slot: str) -> Container:
    box = create_container(container_number(serial), vgm_kg=20_000)
    run(
        lambda: yard_services.place(
            ACTOR,
            container_id=box.pk,
            slot=Slot.parse(slot),
            cause=EventCause.SEED,
        ),
    )
    return box


def block_of(box: Container) -> int:
    return SlotClaim.objects.get(container=box, kind="OCCUPIED").block_id


def test_lock_containers_facts_locks_every_block_then_every_container(monkeypatch):
    first = placed_at(11, "F2-5-1-1")
    second = placed_at(12, "F1-5-1-1")
    expected = create_container(container_number(13))
    order: list[tuple[str, list[int]]] = []
    real_blocks = yard_services.lock_blocks
    real_rows = containers_services.lock_containers

    def record_blocks(ids):
        ids = sorted(ids)
        order.append(("blocks", ids))
        real_blocks(ids)

    def record_rows(ids):
        ids = sorted(ids)
        order.append(("containers", ids))
        real_rows(ids)

    monkeypatch.setattr(yard_services, "lock_blocks", record_blocks)
    monkeypatch.setattr(containers_services, "lock_containers", record_rows)

    def locks() -> set[int]:
        services.lock_containers_facts(
            [expected.pk, second.pk, first.pk, 999_999_999],
        )
        return _held_block_locks()

    held = run(locks)

    assert held == {block_of(first), block_of(second)}
    # Khóa block trước, rồi dòng Container (thứ tự ở `common/locks.py`).
    assert order == [
        ("blocks", sorted([block_of(first), block_of(second)])),
        ("containers", sorted([expected.pk, second.pk, first.pk, 999_999_999])),
    ]


def _probe_from_another_connection(container_id: int, block_id: int) -> tuple:
    """Từ một kết nối khác (luồng riêng): `SELECT … FOR UPDATE NOWAIT` dòng Container
    (SQLSTATE khi bị chặn, "free" khi lấy được) và `pg_try_advisory_xact_lock` của
    block (False khi đang bị giữ)."""
    outcome: dict[str, Any] = {}

    def probe() -> None:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock(%s::int4, %s::int4)",
                    [int(LockNamespace.BLOCK), block_id],
                )
                outcome["block"] = cursor.fetchone()[0]
            with transaction.atomic():
                list(
                    Container.objects.select_for_update(nowait=True)
                    .filter(pk=container_id)
                    .values_list("pk", flat=True),
                )
            outcome["row"] = "free"
        except DatabaseError as error:
            outcome["row"] = sqlstate(error)
        finally:
            connections.close_all()

    thread = threading.Thread(target=probe)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "Luồng bị treo."
    return outcome["block"], outcome["row"]


@pytest.mark.django_db(transaction=True)
def test_locked_rows_and_blocks_are_held_against_another_connection():
    box = placed_at(18, "F1-8-1-1")
    block_id = block_of(box)

    held = run(
        lambda: (
            services.lock_containers_facts([box.pk]),
            _probe_from_another_connection(box.pk, block_id),
        )[1],
    )

    # 55P03 lock_not_available: dòng Container đang bị khóa FOR UPDATE.
    assert held == (False, "55P03")
    # Hết transaction thì khóa nhả.
    assert _probe_from_another_connection(box.pk, block_id) == (True, "free")


def test_lock_containers_facts_without_claims_locks_no_block():
    box = create_container(container_number(14))

    held = run(lambda: (services.lock_containers_facts([box.pk]), _held_block_locks()))

    assert held[1] == set()


def test_claim_moved_to_an_unlocked_block_is_locked_on_retry(monkeypatch):
    box = placed_at(15, "F1-6-1-1")
    other = placed_at(16, "F2-6-1-1")
    a, b = block_of(box), block_of(other)
    # Lần đọc trước khóa thấy {a}; đọc lại sau khóa thấy {a, b} (container vừa được
    # đặt vào block b): khóa thêm b rồi đọc lại.
    reads = iter([{a}, {a, b}, {a, b}, {a, b}])
    monkeypatch.setattr(yard_services, "_occupied_block_ids", lambda ids: next(reads))
    calls: list[set[int]] = []
    real = yard_services.lock_blocks

    def record(ids):
        ids = set(ids)
        calls.append(ids)
        real(ids)

    monkeypatch.setattr(yard_services, "lock_blocks", record)

    held = run(lambda: (services.lock_containers_facts([box.pk]), _held_block_locks()))

    assert calls == [{a}, {b}]
    assert held[1] == {a, b}


def test_claims_that_keep_moving_give_conflict_retry(monkeypatch):
    box = placed_at(17, "F1-7-1-1")
    counter = iter(range(1000))
    monkeypatch.setattr(
        yard_services,
        "_occupied_block_ids",
        lambda ids: {next(counter)},
    )

    with pytest.raises(DomainError) as caught:
        run(lambda: services.lock_containers_facts([box.pk]))

    assert caught.value.code == ErrorCode.CONFLICT_RETRY
