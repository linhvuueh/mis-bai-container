"""`operations.services.on_facts_changed` và `lock_container_facts` (story 3.4 phần A):
phản ứng khi dữ kiện container đổi, gate gọi qua đây (gate không import yard).

Bãi có 24 block mặc định ghi thẳng bằng ORM; container đặt vào ô qua
`yard.services.place`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers.models import Container
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.visit import AlertKind
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations import services
from mis.yard import services as yard_services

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
