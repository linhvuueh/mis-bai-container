"""Bảng GateTransaction (story 3.1 phần A): ràng buộc CSDL giữ dữ liệu đúng cả khi ghi
không qua service.

Giá trị chép trong `gate/models.py` (models không import rules, AD-2) phải khớp luật.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction

from mis.catalog.tests.factories import create_vessel_visit
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.tests.factories import create_container
from mis.gate import models
from mis.gate.models import GateTransaction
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
        create_row(container=first.container, status="APPROVED")
    # Giao dịch đã từ chối không giữ chỗ; loại khác cũng không.
    create_row(container=first.container, status="REJECTED")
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
