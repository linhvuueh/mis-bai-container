"""Lệnh dev `reset_e2e_vessel_visits`: xóa chuyến e2e (tên tàu `E2E …`), chỉ khi
DEBUG=True."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.models import VesselVisit
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion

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
        "Đã xóa 3 chuyến e2e (E2E A1B2C / 245N, E2E A1B2C / 246S, E2E ZZ / 1)."
        in output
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


def _plan_with_order(
    visit_id: int,
    serial: int,
    status: str = "CANCELLED",
) -> VesselPlan:
    """Kế hoạch có job, lệnh `status` và dòng danh sách ghi thẳng bằng ORM; container
    của lệnh trỏ tới chuyến như lượt do import danh sách dỡ tạo."""
    box = create_container(
        container_number(serial),
        direction="IMPORT",
        vessel_visit_id=visit_id,
    )
    plan = VesselPlan.objects.create(
        code=f"KH-9{serial:05d}",
        vessel_visit_id=visit_id,
        status="CANCELLED" if status == "CANCELLED" else "COMPUTING",
    )
    OptimizationJob.objects.create(
        code=f"J-9{serial:05d}",
        kind="VESSEL_BATCH",
        subject_kind="VESSEL_PLAN",
        subject_id=plan.pk,
        status="NEW",
        deadline_at=datetime(2030, 1, 1, tzinfo=UTC),
    )
    order = WorkOrder.objects.create(
        code=f"L-9{serial:05d}",
        kind="DISCHARGE",
        container=box,
        status=status,
        origin="PLAN",
        vessel_plan=plan,
    )
    VesselListItem.objects.create(
        vessel_visit_id=visit_id,
        container=box,
        kind="DISCHARGE",
        plan=plan,
        work_order=order,
    )
    return plan


def test_deletes_plans_orders_and_list_items_of_e2e_visits(settings):
    """Kế hoạch tàu và container (story 6.1) giữ chuyến bằng PROTECT: lệnh xóa lệnh (kể
    cả lệnh còn hoạt động, của container không mang tiền tố e2e), dòng danh sách, job và
    kế hoạch của chuyến e2e, xóa lượt `EXPECTED` không còn gì trỏ tới, gỡ chuyến khỏi
    lượt không xóa được; dữ liệu của chuyến khác giữ nguyên."""
    settings.DEBUG = True
    e2e = create_vessel_visit("E2E A1B2C", "245N")
    other = create_vessel_visit("MSC ANNA", "245N")
    _plan_with_order(e2e.pk, 1, status="PLANNING")
    _plan_with_order(e2e.pk, 3)
    departed = create_container(
        container_number(4),
        direction="IMPORT",
        vessel_visit_id=e2e.pk,
        stage="DEPARTED",
        exit_via="GATE",
    )
    kept = _plan_with_order(other.pk, 2)

    output = _run()

    assert _visits() == {("MSC ANNA", "245N")}
    assert list(VesselPlan.objects.values_list("pk", flat=True)) == [kept.pk]
    assert set(WorkOrder.objects.values_list("vessel_plan_id", flat=True)) == {kept.pk}
    assert set(VesselListItem.objects.values_list("plan_id", flat=True)) == {kept.pk}
    assert list(OptimizationJob.objects.values_list("subject_id", flat=True)) == [
        kept.pk,
    ]
    assert dict(Container.objects.values_list("number", "vessel_visit_id")) == {
        container_number(2): other.pk,
        departed.number: None,
    }
    assert "Đã xóa 1 chuyến e2e (E2E A1B2C / 245N)." in output


def test_deletes_suggestions_of_the_plan_jobs(settings):
    """Job của kế hoạch có gợi ý dự phòng (PROTECT tới job): lệnh xóa gợi ý trước rồi
    xóa job, không ProtectedError; gợi ý của job khác giữ nguyên."""
    settings.DEBUG = True
    create_default_blocks()
    e2e = create_vessel_visit("E2E A1B2C", "245N")
    other = create_vessel_visit("MSC ANNA", "245N")
    plan = _plan_with_order(e2e.pk, 1)
    kept = _plan_with_order(other.pk, 2)
    block = Block.objects.get(code="F1")
    for owner, serial in ((plan, 5), (kept, 6)):
        PlacementSuggestion.objects.create(
            job=OptimizationJob.objects.get(subject_id=owner.pk),
            container=create_container(container_number(serial)),
            block=block,
            bay=1,
            row=1,
            tier=1,
            source="FALLBACK",
            fallback_version=1,
        )

    _run()

    assert _visits() == {("MSC ANNA", "245N")}
    assert list(
        PlacementSuggestion.objects.values_list("job__subject_id", flat=True),
    ) == [kept.pk]
