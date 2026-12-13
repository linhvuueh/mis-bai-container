"""Lệnh dev `reset_e2e_containers`: nhấc khỏi bãi container tồn bãi e2e (`EZYU…`),
xóa container import e2e (số `EZIU…`) còn EXPECTED
và chưa có OperationEvent, chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.rules.slot import Slot
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.operations.models import WorkOrder
from mis.optimization.models import PlacementSuggestion
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

EZI_1 = container_number(1, "EZI")
EZI_2 = container_number(2, "EZI")
EZI_3 = container_number(3, "EZI")
EZI_4 = container_number(4, "EZI")
EZE_1 = container_number(1, "EZE")
TCX_1 = container_number(1, "TCX")


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_containers", stdout=out)
    return out.getvalue()


def _numbers() -> set[tuple[str, str]]:
    return set(Container.objects.values_list("number", "stage"))


def _event_for(container: Container) -> None:
    """Một OperationEvent PLACE của lượt, ghi thẳng bằng ORM (không qua service)."""
    OperationEvent.objects.create(
        kind="PLACE",
        cause="SEED",
        container_id=container.pk,
        container_number=container.number,
        actor_kind="SYSTEM",
        correlation_id=uuid4(),
        dst_block_id=1,
        dst_block_code="F1",
        dst_bay=31,
        dst_row=2,
        dst_tier=1,
    )


def test_deletes_expected_ezi_visits_without_events(settings):
    settings.DEBUG = True
    visit = create_vessel_visit("E2E ANNA", "245N")
    first = create_container(EZI_1, vessel_visit=visit)
    create_alert(first, "VGM_EXCEEDED")
    create_container(EZI_2, direction="IMPORT")
    create_container(EZI_3, stage="IN_YARD")
    create_container(EZE_1)
    create_container(TCX_1)
    audit_before = AuditEntry.objects.count()

    output = _run()

    assert _numbers() == {(EZI_3, "IN_YARD"), (EZE_1, "EXPECTED"), (TCX_1, "EXPECTED")}
    assert not Alert.objects.exists()
    # Lệnh dev không ghi nhật ký.
    assert AuditEntry.objects.count() == audit_before
    assert f"Đã xóa 2 container e2e ({EZI_1}, {EZI_2})." in output
    # Chuyến e2e không còn bị Container giữ (PROTECT): lệnh dọn chuyến chạy được.
    call_command("reset_e2e_vessel_visits", stdout=StringIO())


def test_deletes_suggestions_of_deleted_visits(settings):
    """Gợi ý vị trí (story 5.2) trỏ tới Container bằng PROTECT: lượt không lệnh bị xóa cùng
    gợi ý của nó; gợi ý của lượt khác còn nguyên."""
    settings.DEBUG = True
    create_default_blocks()
    block = Block.objects.get(code="F1")
    doomed = create_container(EZI_1)
    other = create_container(TCX_1)
    for container in (doomed, other):
        PlacementSuggestion.objects.create(
            container=container,
            block=block,
            bay=1,
            row=1,
            tier=1,
            source="FALLBACK",
            fallback_version=1,
        )

    output = _run()

    assert f"Đã xóa 1 container e2e ({EZI_1})." in output
    assert list(PlacementSuggestion.objects.values_list("container_id", flat=True)) == [other.pk]


def test_keeps_visits_with_operation_events(settings):
    settings.DEBUG = True
    with_event = create_container(EZI_4)
    _event_for(with_event)

    output = _run()

    assert _numbers() == {(EZI_4, "EXPECTED")}
    assert (
        f"Giữ lại 1 container e2e: {EZI_4} (đã có OperationEvent). Chuyến mà các lượt "
        "này trỏ tới sẽ không xóa được (PROTECT)." in output
    )
    assert "Không có container EZIU … nào để xóa." in output


def test_keeps_expected_visits_with_a_reserved_claim(settings):
    """Nhánh claim `RESERVED` của tập `kept` (việc hoãn của 2.11A, story 4.2 phần B):
    lượt EXPECTED được lệnh giữ ô (chưa vào bãi, chưa có OperationEvent)."""
    settings.DEBUG = True
    create_default_blocks()
    reserved = create_container(EZI_1)
    create_claim(reserved, "F1-10-1-1", "RESERVED", seq=1, holder_order_id=77)
    create_container(EZI_2)

    output = _run()

    assert _numbers() == {(EZI_1, "EXPECTED")}
    assert SlotClaim.objects.filter(container=reserved, kind="RESERVED").exists()
    assert f"Giữ lại 1 container e2e: {EZI_1} (đang có SlotClaim)." in output
    assert f"Đã xóa 1 container e2e ({EZI_2})." in output


def test_keeps_expected_visits_with_a_work_order(settings):
    """WorkOrder trỏ tới Container bằng PROTECT: lượt có lệnh (kể cả lệnh đã hủy, không
    còn claim) được giữ lại thay vì làm lệnh dọn lỗi."""
    settings.DEBUG = True
    with_order = create_container(EZI_1)
    WorkOrder.objects.create(
        code="L-900001",
        kind="YARD_IN",
        container=with_order,
        status="CANCELLED",
        origin="DISPATCHER",
    )

    output = _run()

    assert _numbers() == {(EZI_1, "EXPECTED")}
    assert f"Giữ lại 1 container e2e: {EZI_1} (đã có lệnh tác nghiệp)." in output


def test_refuses_when_debug_is_off(settings):
    settings.DEBUG = False
    create_container(EZI_1)

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert _numbers() == {(EZI_1, "EXPECTED")}


# ---------------------------------------------------------------------------
# Container import tồn bãi e2e (`EZYU…`, story 2.11 phần B).
# ---------------------------------------------------------------------------

EZY_1 = container_number(1, "EZY")
EZY_2 = container_number(2, "EZY")


@entrypoint
def _in_yard(number: str, slot: str, direction: str = "IMPORT") -> int:
    """Một lượt đặt vào bãi qua `yard.services.place` (có OperationEvent PLACE)."""
    container = create_container(number, direction=direction)
    yard_services.place(
        SYSTEM,
        container_id=container.pk,
        slot=Slot.parse(slot),
        cause=EventCause.IMPORT,
    )
    return container.pk


def test_lifts_ezy_containers_out_of_the_yard_top_tier_first(settings):
    settings.DEBUG = True
    create_default_blocks()
    bottom = _in_yard(EZY_1, "H9-75-1-1")
    top = _in_yard(EZY_2, "H9-75-1-2")
    other = _in_yard(EZE_1, "F1-75-1-1", "EXPORT")

    output = _run()

    assert _numbers() == {
        (EZY_1, "DEPARTED"),
        (EZY_2, "DEPARTED"),
        (EZE_1, "IN_YARD"),
    }
    assert set(
        Container.objects.filter(number__startswith="EZYU").values_list(
            "exit_via",
            flat=True,
        ),
    ) == {"GATE"}
    assert list(SlotClaim.objects.values_list("container_id", flat=True)) == [other]
    removes = list(
        OperationEvent.objects.filter(kind="REMOVE")
        .order_by("id")
        .values_list(
            "container_id",
            "cause",
            "exit_via",
        ),
    )
    assert removes == [(top, "CORRECTION", "TRUCK"), (bottom, "CORRECTION", "TRUCK")]
    assert f"Đã nhấc 2 container e2e khỏi bãi ({EZY_1}, {EZY_2})." in output
    # Lần chạy sau không còn gì để nhấc.
    assert "Không có container EZYU … nào trong bãi." in _run()


def test_refuses_to_lift_when_debug_is_off(settings):
    settings.DEBUG = False
    create_default_blocks()
    _in_yard(EZY_1, "H9-75-1-1")

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert _numbers() == {(EZY_1, "IN_YARD")}


def test_a_lift_that_fails_is_reported_and_the_ezi_delete_still_runs(settings):
    settings.DEBUG = True
    create_default_blocks()
    # EZY_1 nằm dưới một container khác (không phải e2e import): nhấc là HC-2.
    _in_yard(EZY_1, "H9-74-1-1")
    _in_yard(EZE_1, "H9-74-1-2")
    _in_yard(EZY_2, "H9-74-2-1")
    create_container(EZI_1)

    output = _run()

    assert _numbers() == {
        (EZY_1, "IN_YARD"),
        (EZE_1, "IN_YARD"),
        (EZY_2, "DEPARTED"),
    }
    assert f"Không nhấc được 1 container e2e khỏi bãi: {EZY_1} (" in output
    assert f"Đã nhấc 1 container e2e khỏi bãi ({EZY_2})." in output
    assert f"Đã xóa 1 container e2e ({EZI_1})." in output
