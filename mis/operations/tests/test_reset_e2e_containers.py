"""Lệnh dev `reset_e2e_containers`: xóa container import e2e (số `EZIU…`) còn EXPECTED
và chưa có OperationEvent, chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container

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


def test_refuses_when_debug_is_off(settings):
    settings.DEBUG = False
    create_container(EZI_1)

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert _numbers() == {(EZI_1, "EXPECTED")}
