"""Lệnh dev `reset_e2e_vessel_visits`: xóa chuyến e2e (tên tàu `E2E …`), chỉ khi
DEBUG=True."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import AuditEntry
from mis.catalog.models import VesselVisit
from mis.catalog.tests.factories import create_vessel_visit

pytestmark = pytest.mark.django_db


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_vessel_visits", stdout=out)
    return out.getvalue()


def _visits() -> set[tuple[str, str]]:
    return set(VesselVisit.objects.values_list("vessel_name", "voyage_no"))


def test_deletes_e2e_visits_only(settings):
    settings.DEBUG = True
    create_vessel_visit("E2E A1B2C", "245N")
    create_vessel_visit("E2E A1B2C", "246S")
    create_vessel_visit("E2E ZZ", "1")
    create_vessel_visit("MSC ANNA", "245N")
    audit_before = AuditEntry.objects.count()

    output = _run()

    assert _visits() == {("MSC ANNA", "245N")}
    # Lệnh dev không ghi nhật ký.
    assert AuditEntry.objects.count() == audit_before
    assert (
        "Đã xóa 3 chuyến e2e (E2E A1B2C / 245N, E2E A1B2C / 246S, E2E ZZ / 1)." in output
    )


def test_only_the_e2e_prefix_matches(settings):
    """Tên tàu có `E2E` mà không bắt đầu bằng `E2E ` (kèm dấu cách) không bị xóa."""
    settings.DEBUG = True
    create_vessel_visit("E2E ANNA", "1")
    create_vessel_visit("E2EANNA", "1")
    create_vessel_visit("E2E-ANNA", "1")
    create_vessel_visit("XE2E ANNA", "1")
    create_vessel_visit("MSC E2E", "1")

    _run()

    assert _visits() == {
        ("E2EANNA", "1"),
        ("E2E-ANNA", "1"),
        ("XE2E ANNA", "1"),
        ("MSC E2E", "1"),
    }


def test_nothing_to_delete(settings):
    settings.DEBUG = True
    create_vessel_visit("MSC ANNA", "245N")

    output = _run()

    assert _visits() == {("MSC ANNA", "245N")}
    assert "Không có chuyến E2E … nào để xóa." in output


def test_refuses_when_debug_is_off(settings):
    settings.DEBUG = False
    create_vessel_visit("E2E ANNA", "245N")

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert _visits() == {("E2E ANNA", "245N")}
