"""Bảng GateTransaction (story 3.1 phần A) và TruckVisit (story 3.2): ràng buộc CSDL
giữ dữ liệu đúng cả khi ghi không qua service.

Giá trị chép trong `gate/models.py` (models không import rules, AD-2) phải khớp luật.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.utils import timezone

from mis.catalog.tests.factories import create_vessel_visit
from mis.common.rules import reason as reason_rules
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import models
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.rules import photos as photo_rules
from mis.gate.rules import transaction as rules
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def violates(name: str) -> str:
    return re.escape(f'constraint "{name}"')


def test_model_literals_match_the_rules():
    assert tuple(rules.TransactionKind) == models.KINDS
    assert rules.TransactionKind.EXPORT_DROP == models.KIND_EXPORT_DROP
    assert tuple(rules.TransactionStatus) == models.STATUSES
    assert sorted(rules.OPEN_STATUSES) == sorted(models.OPEN_STATUSES)
    assert tuple(CargoKind) == models.CARGO_KINDS
    assert rules.DOCUMENT_MAX_LENGTH == models.DOCUMENT_MAX_LENGTH
    assert rules.REJECT_REASON_MAX_LENGTH == models.REJECT_REASON_MAX_LENGTH
    assert visit_rules.SEAL_NO_MAX_LENGTH == models.SEAL_NO_MAX_LENGTH
    assert visit_rules.LINE_MAX_LENGTH == models.LINE_MAX_LENGTH
    assert max(map(len, visit_rules.IMDG_CLASSES)) == models.IMDG_CLASS_MAX_LENGTH
    assert visit_rules.MIN_TEMPERATURE_C == models.MIN_TEMPERATURE_C
    assert visit_rules.MAX_TEMPERATURE_C == models.MAX_TEMPERATURE_C
    assert tuple(photo_rules.PhotoSource) == models.PHOTO_SOURCES
    assert photo_rules.STORAGE_NAME_MAX_LENGTH == models.PHOTO_STORAGE_NAME_MAX_LENGTH
    # Gate-in (story 5.4 phần A).
    assert tuple(sorted(models.GATED_STATUSES)) == (
        rules.TruckVisitStatus.GATED_IN,
        rules.TruckVisitStatus.GATED_OUT,
    )
    assert gate_in_rules.LANE_CODE_MAX_LENGTH == models.LANE_CODE_MAX_LENGTH
    assert gate_in_rules.PLATE_NO_MAX_LENGTH == models.PLATE_NO_MAX_LENGTH
    assert gate_in_rules.DRIVER_NAME_MAX_LENGTH == models.DRIVER_NAME_MAX_LENGTH
    assert gate_in_rules.SEAL_OBSERVED_MAX_LENGTH == models.SEAL_NO_MAX_LENGTH
    assert tuple(gate_in_rules.LaneAttemptKind) == models.LANE_ATTEMPT_KINDS
    assert tuple(gate_in_rules.LaneAttemptStatus) == models.LANE_ATTEMPT_STATUSES


def create_row(**values: Any) -> GateTransaction:
    customer = UserFactory.create(role="CUSTOMER")
    fields: dict[str, Any] = {
        "company": customer.company,
        "created_by": customer,
        "kind": "IMPORT_PICKUP",
        "cargo_kind": "GP",
        "document_no": "DO-1",
        "expected_date": date(2026, 11, 26),
        **values,
    }
    if "container" not in fields:
        fields["container"] = create_container(stage="IN_YARD", direction="IMPORT")
    return GateTransaction.objects.create(**fields)


def approved(code: str = "GD-900001") -> dict[str, Any]:
    """Trường của một giao dịch đã duyệt (khớp ràng buộc trạng thái/quyết)."""
    return {
        "status": "APPROVED",
        "code": code,
        "decided_at": timezone.now(),
        "decided_by": UserFactory.create(role="GATE"),
    }


def rejected() -> dict[str, Any]:
    """Trường của một giao dịch đã từ chối."""
    return {
        "status": "REJECTED",
        "reject_reason": "Sai chứng từ",
        "decided_at": timezone.now(),
        "decided_by": UserFactory.create(role="GATE"),
    }


def test_defaults_to_pending_with_timestamps():
    row = create_row()
    row.refresh_from_db()

    assert row.status == "PENDING"
    assert row.visit_created is False
    assert row.created_at is not None
    assert row.updated_at is not None


def test_one_open_transaction_of_a_kind_per_visit():
    first = create_row()

    with (
        transaction.atomic(),
        pytest.raises(
            IntegrityError,
            match=violates(models.OPEN_TRANSACTION_UNIQUE),
        ),
    ):
        create_row(container=first.container, **approved())
    # Giao dịch đã từ chối không giữ chỗ; loại khác cũng không.
    create_row(container=first.container, **rejected())
    create_row(container=first.container, kind="EMPTY_PICKUP")


def test_vessel_visit_only_on_export_drop():
    visit = create_vessel_visit()

    with (
        transaction.atomic(),
        pytest.raises(
            IntegrityError,
            match=violates("gate_gatetransaction_vessel_visit_only_export_drop"),
        ),
    ):
        create_row(vessel_visit=visit)
    with (
        transaction.atomic(),
        pytest.raises(
            IntegrityError,
            match=violates("gate_gatetransaction_vessel_visit_only_export_drop"),
        ),
    ):
        create_row(kind="EXPORT_DROP")
    create_row(kind="EXPORT_DROP", vessel_visit=visit)


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"kind": "OTHER"}, "gate_gatetransaction_kind_valid"),
        ({"status": "DONE"}, "gate_gatetransaction_status_valid"),
        ({"cargo_kind": ""}, "gate_gatetransaction_cargo_kind_valid"),
        ({"vgm_kg": 0}, "gate_gatetransaction_vgm_positive"),
        ({"set_temperature_c": "-41.0"}, "gate_gatetransaction_temperature_range"),
    ],
)
def test_invalid_values_are_refused(values: dict[str, Any], constraint: str):
    with (
        transaction.atomic(),
        pytest.raises(IntegrityError, match=violates(constraint)),
    ):
        create_row(**values)


def test_truck_visit_literals_match_the_rules():
    assert tuple(rules.TruckVisitStatus) == models.TRUCK_VISIT_STATUSES
    assert reason_rules.REASON_MAX_LENGTH == models.CLOSE_REASON_MAX_LENGTH


def test_closed_visit_needs_its_time_and_reason_and_others_have_none():
    """Retro Epic 5 A5: lượt `CLOSED` có `closed_at` và `close_reason`; lượt khác
    không; giao dịch `CLOSED` giữ mã và người duyệt."""
    row = create_row(**approved())
    visit = TruckVisit.objects.create(code="LX-900003", transaction=row)
    name = "gate_truckvisit_closed_has_time"
    for values in (
        {"status": "CLOSED"},
        {"status": "CLOSED", "closed_at": timezone.now()},
        {"status": "CLOSED", "close_reason": "Lý do"},
        {"closed_at": timezone.now()},
        {"close_reason": "Lý do"},
    ):
        with transaction.atomic(), pytest.raises(IntegrityError, match=violates(name)):
            TruckVisit.objects.filter(pk=visit.pk).update(**values)
    TruckVisit.objects.filter(pk=visit.pk).update(
        status="CLOSED",
        closed_at=timezone.now(),
        close_reason="Lý do",
    )
    GateTransaction.objects.filter(pk=row.pk).update(status="CLOSED")
    with (
        transaction.atomic(),
        pytest.raises(IntegrityError, match=violates(models.DECISION_MATCHES_STATUS)),
    ):
        GateTransaction.objects.filter(pk=row.pk).update(code=None)


def test_truck_visit_defaults_and_one_per_transaction():
    row = create_row(**approved())
    visit = TruckVisit.objects.create(code="LX-900001", transaction=row)
    visit.refresh_from_db()

    assert visit.status == "APPROVED"
    assert visit.created_at is not None
    assert visit.updated_at is not None
    with transaction.atomic(), pytest.raises(IntegrityError):
        TruckVisit.objects.create(code="LX-900002", transaction=row)


def _in_yard(serial: int):
    return create_container(
        container_number(serial),
        stage="IN_YARD",
        direction="IMPORT",
    )


def test_codes_are_unique():
    create_row(**approved())
    with transaction.atomic(), pytest.raises(IntegrityError):
        create_row(container=_in_yard(1), **approved())
    # Chưa duyệt thì chưa có mã: nhiều dòng null không trùng nhau.
    create_row(container=_in_yard(2))
    create_row(container=_in_yard(3))


def test_truck_visit_status_is_checked():
    row = create_row(**approved())

    with (
        transaction.atomic(),
        pytest.raises(IntegrityError, match=violates("gate_truckvisit_status_valid")),
    ):
        TruckVisit.objects.create(code="LX-900001", transaction=row, status="DONE")


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(approved, id="du-duyet"),
        pytest.param(rejected, id="du-tu-choi"),
    ],
)
def test_decided_rows_with_matching_fields_are_accepted(values):
    row = create_row(**values())

    assert row.pk is not None


def _without(make, *names: str) -> dict[str, Any]:
    values = make()
    for name in names:
        values[name] = "" if name == "reject_reason" else None
    return values


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(lambda: {"code": "GD-900001"}, id="cho-co-ma"),
        pytest.param(lambda: {"decided_at": timezone.now()}, id="cho-co-luc-quyet"),
        pytest.param(
            lambda: {"decided_by": UserFactory.create(role="GATE")},
            id="cho-co-nguoi-quyet",
        ),
        pytest.param(lambda: _without(approved, "code"), id="duyet-thieu-ma"),
        pytest.param(lambda: _without(approved, "decided_at"), id="duyet-thieu-luc"),
        pytest.param(lambda: _without(approved, "decided_by"), id="duyet-thieu-nguoi"),
        pytest.param(
            lambda: {**rejected(), "code": "GD-900001"},
            id="tu-choi-co-ma",
        ),
        pytest.param(lambda: _without(rejected, "decided_at"), id="tu-choi-thieu-luc"),
        pytest.param(
            lambda: _without(rejected, "decided_by"),
            id="tu-choi-thieu-nguoi",
        ),
        pytest.param(
            lambda: _without(rejected, "reject_reason"),
            id="tu-choi-thieu-ly-do",
        ),
    ],
)
def test_decision_fields_must_match_the_status(values):
    with (
        transaction.atomic(),
        pytest.raises(IntegrityError, match=violates(models.DECISION_MATCHES_STATUS)),
    ):
        create_row(**values())
