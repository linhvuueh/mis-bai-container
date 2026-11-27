"""`yard.services.revalidate` và `lock_container_block` (story 3.4 phần A): kiểm lại
claim `OCCUPIED` của một container khi dữ kiện của nó đổi.

Bãi có 24 block mặc định ghi thẳng bằng ORM (F1, F2 xuất). Dữ kiện đổi ghi thẳng bằng
ORM (như điểm vào vừa ghi `containers`), rồi gọi hàm lõi trong một `@entrypoint`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules.visit import AlertKind
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

ACTOR = Actor(kind=ActorKind.USER, id=1, label="dieu.do")
MAX_VGM = 30_480


@pytest.fixture(autouse=True)
def _blocks(db, settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM
    create_default_blocks()


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def placed(code: str, serial: int = 1, **values: Any) -> Container:
    """Một lượt hàng xuất GP (VGM 20.000 kg) đã đặt vào ô `code` qua `place`."""
    box = create_container(container_number(serial), vgm_kg=20_000, **values)
    run(
        lambda: services.place(
            ACTOR,
            container_id=box.pk,
            slot=Slot.parse(code),
            cause=EventCause.SEED,
        ),
    )
    box.refresh_from_db()
    return box


def revalidate(box: Container) -> services.Revalidation:
    return run(lambda: services.revalidate(box.pk))


def hc_alerts(box: Container) -> list[Alert]:
    return list(box.alerts.filter(kind="HC_VIOLATION").order_by("pk"))


def test_violation_after_facts_change_opens_one_hc_alert():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)

    result = revalidate(box)

    assert [violation.code.value for violation in result.violations] == ["HC-8"]
    assert result.alerts_opened == (AlertKind.HC_VIOLATION,)
    [alert] = hc_alerts(box)
    assert alert.status == "OPEN"
    assert alert.data == {"codes": ["HC-8"]}
    assert alert.detail == "Vi phạm HC-8: VGM 40.000 kg vượt mức tối đa 30.480 kg."


def test_revalidating_again_does_not_open_a_second_alert():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)
    revalidate(box)

    again = revalidate(box)

    assert [violation.code.value for violation in again.violations] == ["HC-8"]
    assert again.alerts_opened == ()
    assert len(hc_alerts(box)) == 1


def test_several_violations_are_joined_into_one_alert():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000, direction="IMPORT")

    result = revalidate(box)

    [alert] = hc_alerts(box)
    assert alert.data == {"codes": ["HC-4", "HC-8"]}
    assert alert.detail == " ".join(
        violation.message for violation in result.violations
    )


def test_valid_claim_opens_nothing():
    box = placed("F1-10-1-1")

    result = revalidate(box)

    assert result == services.Revalidation()
    assert not box.alerts.exists()


def test_container_without_claim_is_left_alone():
    box = create_container(container_number(2), vgm_kg=40_000)

    result = revalidate(box)

    assert result == services.Revalidation()
    assert not box.alerts.exists()


def test_revalidate_never_rejects_nor_moves_the_container():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)

    revalidate(box)

    box.refresh_from_db()
    assert (box.stage, box.vgm_kg) == ("IN_YARD", 40_000)
    assert services.occupied_slots([box.pk]) == {box.pk: Slot.parse("F1-10-1-1")}


def test_lock_container_block_of_a_missing_visit_is_404():
    with pytest.raises(DomainError) as caught:
        run(lambda: services.lock_container_block(999_999_999))

    assert caught.value.code == ErrorCode.NOT_FOUND


def test_lock_container_block_outside_a_transaction_is_an_error():
    box = placed("F1-10-1-1")

    with pytest.raises(AssertionError):
        services.lock_container_block(box.pk)


# ---------------------------------------------------------------------------
# Alert HC_VIOLATION khớp thực tế bãi (quyết định sau review, 28/11/2026).
# ---------------------------------------------------------------------------


def open_hc_alerts(box: Container) -> list[Alert]:
    return [alert for alert in hc_alerts(box) if alert.status == "OPEN"]


def test_stale_hc_alert_is_resolved_by_the_system_when_the_claim_is_clean():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)
    revalidate(box)
    Container.objects.filter(pk=box.pk).update(vgm_kg=20_000)

    result = revalidate(box)

    assert result.violations == ()
    assert result.alerts_resolved == (AlertKind.HC_VIOLATION,)
    assert result.alerts_opened == ()
    [alert] = hc_alerts(box)
    assert alert.status == "RESOLVED"
    assert alert.resolved_at is not None
    assert alert.resolved_by_id is None
    assert alert.resolve_reason == "Hệ thống tự gỡ: vi phạm HC đã hết."


def test_hc_alert_of_a_container_without_claim_is_resolved():
    box = create_container(container_number(3))
    Alert.objects.create(
        container=box,
        kind="HC_VIOLATION",
        detail="Vi phạm HC-8: VGM vượt.",
        data={"codes": ["HC-8"]},
    )

    result = revalidate(box)

    assert result.alerts_resolved == (AlertKind.HC_VIOLATION,)
    assert open_hc_alerts(box) == []


def test_changed_codes_replace_the_alert_so_only_one_stays_open():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    revalidate(box)
    [old] = hc_alerts(box)
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)

    result = revalidate(box)

    assert result.alerts_opened == (AlertKind.HC_VIOLATION,)
    assert result.alerts_resolved == (AlertKind.HC_VIOLATION,)
    old.refresh_from_db()
    assert old.status == "RESOLVED"
    assert old.resolved_by_id is None
    assert old.resolve_reason == (
        "Hệ thống tự gỡ: mã HC vi phạm đã đổi, thay bằng cảnh báo mới."
    )
    [new] = open_hc_alerts(box)
    assert new.data == {"codes": ["HC-4", "HC-8"]}


def test_same_codes_keep_the_open_alert():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    revalidate(box)
    [alert] = hc_alerts(box)

    result = revalidate(box)

    assert (result.alerts_opened, result.alerts_resolved) == ((), ())
    assert open_hc_alerts(box) == [alert]


def test_hc_violations_of_reports_the_current_violations_without_writing():
    box = placed("F1-10-1-1")
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)

    violations = run(lambda: services.hc_violations_of(box.pk))

    assert [violation.code.value for violation in violations] == ["HC-8"]
    assert not box.alerts.exists()
