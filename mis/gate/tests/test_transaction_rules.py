"""Luật đăng ký giao dịch cổng (`gate/rules/transaction.py`, story 3.1 phần A): test
thuần cho mọi dòng 422 của I/O Matrix và các luật hình thức theo loại."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC
from datetime import date
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules import iso6346
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import Stage
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind

TODAY = date(2026, 11, 26)
MAX_DAYS = 30
MAX_VGM = 30_480
NUMBER = "TCXU0759543"

EXPORT = NewTransaction(
    kind=TransactionKind.EXPORT_DROP,
    container_number="tcxu 075954 3",
    cargo_kind="GP",
    vessel_visit_id=7,
    booking_no="  BK-001 ",
    declaration_no="TK-123",
    vgm_kg=24_000,
    seal_no="sl-01",
    expected_date=TODAY,
)
EMPTY_DROP = NewTransaction(
    kind=TransactionKind.EMPTY_DROP,
    container_number=NUMBER,
    cargo_kind="RF",
    document_no="CT-9",
    line="MSC",
    expected_date=TODAY,
)
IMPORT_PICKUP = NewTransaction(
    kind=TransactionKind.IMPORT_PICKUP,
    container_number=NUMBER,
    document_no="DO-1",
    expected_date=TODAY,
)


def check(new: NewTransaction, **overrides: Any):
    return rules.check_new_transaction(
        replace(new, **overrides),
        today=TODAY,
        max_days_ahead=MAX_DAYS,
        max_vgm_kg=MAX_VGM,
    )


def errors_of(new: NewTransaction, **overrides: Any) -> dict[str, list[str]]:
    data, errors = check(new, **overrides)
    assert data is None
    return errors


# ---------------------------------------------------------------------------
# Hợp lệ.
# ---------------------------------------------------------------------------


def test_valid_export_drop_is_cleaned():
    data, errors = check(EXPORT)

    assert errors == {}
    assert data == rules.TransactionData(
        kind=TransactionKind.EXPORT_DROP,
        number=NUMBER,
        expected_date=TODAY,
        cargo_kind=CargoKind.GP,
        vessel_visit_id=7,
        booking_no="BK-001",
        declaration_no="TK-123",
        vgm_kg=24_000,
        seal_no="SL-01",
    )
    assert data.direction is BlockDirection.EXPORT
    assert data.visit_data() == {
        "number": NUMBER,
        "direction": "EXPORT",
        "kind": "GP",
        "vgm_kg": 24_000,
        "seal_no": "SL-01",
        "vessel_visit_id": 7,
    }


def test_valid_dg_and_reefer_export_drops():
    dg, dg_errors = check(EXPORT, cargo_kind="DG", imdg_class="3")
    rf, rf_errors = check(EXPORT, cargo_kind="RF", set_temperature_c=-18.5)

    assert dg_errors == rf_errors == {}
    assert dg is not None
    assert dg.imdg_class == "3"
    assert rf is not None
    assert rf.set_temperature_c == Decimal("-18.5")


def test_valid_empty_drop_keeps_the_optional_line():
    data, errors = check(EMPTY_DROP)

    assert errors == {}
    assert data is not None
    assert (data.cargo_kind, data.document_no, data.line) == (
        CargoKind.RF,
        "CT-9",
        "MSC",
    )
    assert data.direction is BlockDirection.EMPTY
    assert data.visit_data() == {
        "number": NUMBER,
        "direction": "EMPTY",
        "kind": "RF",
        "line": "MSC",
    }


@pytest.mark.parametrize(
    "kind",
    [TransactionKind.IMPORT_PICKUP, TransactionKind.EMPTY_PICKUP],
    ids=str,
)
def test_valid_pickup_has_no_cargo_attributes(kind: TransactionKind):
    data, errors = check(IMPORT_PICKUP, kind=kind, container_number="tcxu0759543")

    assert errors == {}
    assert data == rules.TransactionData(
        kind=kind,
        number=NUMBER,
        expected_date=TODAY,
        document_no="DO-1",
    )


# ---------------------------------------------------------------------------
# Dòng 422 của I/O Matrix.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "new",
    [EXPORT, EMPTY_DROP, IMPORT_PICKUP],
    ids=lambda new: new.kind.value,
)
def test_wrong_check_digit_is_an_error_on_container_number(new: NewTransaction):
    assert errors_of(new, container_number="TCXU0759548") == {
        "container_number": [iso6346.CHECK_DIGIT_WRONG],
    }


def test_dg_without_imdg_class_is_an_error_on_imdg_class():
    assert errors_of(EXPORT, cargo_kind="DG", imdg_class="  ") == {
        "imdg_class": [visit_rules.IMDG_REQUIRED],
    }


def test_vgm_over_the_limit_names_the_excess():
    assert errors_of(EXPORT, vgm_kg=31_720) == {
        "vgm_kg": ["VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)"],
    }
    # Đúng bằng giới hạn thì hợp lệ.
    assert check(EXPORT, vgm_kg=MAX_VGM)[1] == {}


def test_field_not_used_by_the_kind_is_an_error_on_that_field():
    assert errors_of(IMPORT_PICKUP, booking_no="BK-1") == {
        "booking_no": [rules.NOT_FOR_KIND],
    }


# ---------------------------------------------------------------------------
# Trường theo loại.
# ---------------------------------------------------------------------------


def test_every_missing_export_field_is_listed_at_once():
    blank = NewTransaction(kind=TransactionKind.EXPORT_DROP, booking_no="  ")

    assert errors_of(blank) == {
        name: [rules.REQUIRED]
        for name in (
            "container_number",
            "cargo_kind",
            "vessel_visit_id",
            "booking_no",
            "declaration_no",
            "vgm_kg",
            "seal_no",
            "expected_date",
        )
    }


def test_reefer_export_needs_a_temperature():
    assert errors_of(EXPORT, cargo_kind="RF") == {
        "set_temperature_c": [rules.TEMPERATURE_REQUIRED],
    }


@pytest.mark.parametrize(
    ("overrides", "errors"),
    [
        ({"imdg_class": "3"}, {"imdg_class": [visit_rules.IMDG_NOT_DG]}),
        (
            {"set_temperature_c": 5},
            {"set_temperature_c": [visit_rules.TEMPERATURE_NOT_REEFER]},
        ),
        ({"vgm_kg": 0}, {"vgm_kg": [visit_rules.VGM_INVALID]}),
        ({"seal_no": "SEAL 1"}, {"seal_no": [visit_rules.SEAL_NO_INVALID]}),
        ({"line": "MSC"}, {"line": [rules.NOT_FOR_KIND]}),
        ({"document_no": "X"}, {"document_no": [rules.NOT_FOR_KIND]}),
    ],
)
def test_export_cargo_errors(overrides: dict[str, Any], errors: dict[str, list[str]]):
    assert errors_of(EXPORT, **overrides) == errors


def test_empty_drop_required_fields():
    blank = NewTransaction(kind=TransactionKind.EMPTY_DROP)

    assert errors_of(blank) == {
        name: [rules.REQUIRED]
        for name in ("container_number", "cargo_kind", "document_no", "expected_date")
    }


def test_empty_drop_cannot_be_dg():
    assert errors_of(EMPTY_DROP, cargo_kind="DG") == {
        "cargo_kind": [visit_rules.EMPTY_NOT_DG],
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("vgm_kg", 20_000),
        ("seal_no", "S1"),
        ("vessel_visit_id", 7),
        ("imdg_class", "3"),
        ("set_temperature_c", -18),
        ("booking_no", "BK"),
        ("declaration_no", "TK"),
    ],
)
def test_empty_drop_refuses_export_fields(name: str, value: object):
    assert errors_of(EMPTY_DROP, **{name: value}) == {name: [rules.NOT_FOR_KIND]}


def test_pickup_required_fields_and_foreign_fields():
    blank = NewTransaction(
        kind=TransactionKind.EMPTY_PICKUP,
        cargo_kind="GP",
        vgm_kg=1,
        line="MSC",
        seal_no="  ",
    )

    assert errors_of(blank) == {
        "container_number": [rules.REQUIRED],
        "cargo_kind": [rules.NOT_FOR_KIND],
        "document_no": [rules.REQUIRED],
        "vgm_kg": [rules.NOT_FOR_KIND],
        "line": [rules.NOT_FOR_KIND],
        "expected_date": [rules.REQUIRED],
    }


def test_pickup_number_of_the_wrong_shape():
    assert errors_of(IMPORT_PICKUP, container_number="TCX075954") == {
        "container_number": [iso6346.NUMBER_INVALID],
    }


# ---------------------------------------------------------------------------
# Chứng từ, ngày dự kiến.
# ---------------------------------------------------------------------------


def test_documents_are_nfc_stripped_and_at_most_35_characters():
    decomposed = "LÈNH-1"  # "LÈNH-1" dạng tách dấu.
    data, errors = check(IMPORT_PICKUP, document_no=f"  {decomposed}  ")

    assert errors == {}
    assert data is not None
    assert data.document_no == "LÈNH-1"
    assert check(IMPORT_PICKUP, document_no="X" * 35)[1] == {}
    assert errors_of(IMPORT_PICKUP, document_no="X" * 36) == {
        "document_no": [rules.DOCUMENT_TOO_LONG],
    }
    assert errors_of(IMPORT_PICKUP, document_no="DO\n1") == {
        "document_no": [rules.INVALID_CHARACTER],
    }


def test_expected_date_from_today_to_the_max_days_ahead():
    assert check(IMPORT_PICKUP, expected_date=date(2026, 12, 26))[1] == {}
    assert errors_of(IMPORT_PICKUP, expected_date=date(2026, 11, 25)) == {
        "expected_date": [rules.EXPECTED_DATE_PAST],
    }
    assert errors_of(IMPORT_PICKUP, expected_date=date(2026, 12, 27)) == {
        "expected_date": [
            "Ngày dự kiến tối đa 30 ngày kể từ hôm nay (đến hết 26/12/2026).",
        ],
    }


# ---------------------------------------------------------------------------
# Kiểm tự động.
# ---------------------------------------------------------------------------


def test_vietnam_date_of_a_utc_moment():
    assert rules.vietnam_date(datetime(2026, 11, 25, 17, 0, tzinfo=UTC)) == TODAY
    assert rules.vietnam_date(datetime(2026, 11, 25, 16, 59, tzinfo=UTC)) == date(
        2026,
        11,
        25,
    )


def test_cutoff_problem_names_the_visit_and_the_local_cutoff():
    cutoff = datetime(2026, 11, 27, 1, 0, tzinfo=UTC)

    assert (
        rules.cutoff_problem("MSC ANNA / 245N", cutoff, cutoff.replace(hour=0)) is None
    )
    assert rules.cutoff_problem("MSC ANNA / 245N", cutoff, cutoff) == (
        "Chuyến MSC ANNA / 245N đã quá cut-off (08:00 27/11/2026). Chọn chuyến khác."
    )


def test_expected_date_after_the_cutoff_day_is_an_error_on_expected_date():
    # 27/11 17:30 UTC là 28/11 00:30 giờ Việt Nam.
    cutoff = datetime(2026, 11, 27, 17, 30, tzinfo=UTC)

    assert rules.expected_after_cutoff(date(2026, 11, 28), cutoff) == {}
    assert rules.expected_after_cutoff(date(2026, 11, 29), cutoff) == {
        "expected_date": [
            "Ngày dự kiến không được sau ngày cut-off của chuyến (28/11/2026).",
        ],
    }


@pytest.mark.parametrize(
    ("kind", "stage", "direction", "message"),
    [
        (TransactionKind.IMPORT_PICKUP, Stage.IN_YARD, BlockDirection.IMPORT, None),
        (TransactionKind.EMPTY_PICKUP, Stage.IN_YARD, BlockDirection.EMPTY, None),
        (
            TransactionKind.IMPORT_PICKUP,
            None,
            None,
            "Container TCXU 075954 3 không có trong bãi.",
        ),
        (
            TransactionKind.IMPORT_PICKUP,
            Stage.EXPECTED,
            BlockDirection.IMPORT,
            "Container TCXU 075954 3 không có trong bãi.",
        ),
        (
            TransactionKind.IMPORT_PICKUP,
            Stage.IN_YARD,
            BlockDirection.EXPORT,
            "Container TCXU 075954 3 không phải hàng nhập.",
        ),
        (
            TransactionKind.EMPTY_PICKUP,
            Stage.IN_YARD,
            BlockDirection.IMPORT,
            "Container TCXU 075954 3 không phải container rỗng.",
        ),
    ],
)
def test_pickup_problem(
    kind: TransactionKind,
    stage: Stage | None,
    direction: BlockDirection | None,
    message: str | None,
):
    assert rules.pickup_problem(kind, NUMBER, stage, direction) == message


def test_creation_audit_has_only_ids_and_values():
    data, _ = check(EXPORT, cargo_kind="RF", set_temperature_c=-18.5)
    assert data is not None

    after = rules.creation_audit(
        data,
        company_id=3,
        container_id=9,
        cargo_kind=CargoKind.RF,
        visit_created=True,
    )

    assert after["company_id"] == 3  # noqa: PLR2004
    assert after["set_temperature_c"] == "-18.5"
    assert after["expected_date"] == "2026-11-26"
    assert after["status"] == "PENDING"
    assert not any(key.endswith("_name") for key in after)


# ---------------------------------------------------------------------------
# Duyệt, từ chối (story 3.2).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("visit_created", "stage", "other_open", "expected"),
    [
        pytest.param(True, Stage.EXPECTED, False, True, id="tao-luot-expected"),
        pytest.param(False, Stage.EXPECTED, False, False, id="dung-lai-luot"),
        pytest.param(True, Stage.EXPECTED, True, False, id="con-giao-dich-mo"),
        pytest.param(True, Stage.IN_YARD, False, False, id="da-vao-bai"),
        pytest.param(True, Stage.VOID, False, False, id="da-void"),
        pytest.param(True, Stage.DEPARTED, False, False, id="da-roi-cang"),
        pytest.param(False, Stage.IN_YARD, True, False, id="lay-hang"),
    ],
)
def test_voids_visit_only_a_created_expected_visit_without_other_transactions(
    visit_created: bool,  # noqa: FBT001
    stage: Stage,
    other_open: bool,  # noqa: FBT001
    expected: bool,  # noqa: FBT001
):
    assert (
        rules.voids_visit(
            visit_created=visit_created,
            visit_stage=stage,
            other_open_transactions=other_open,
            open_orders=False,
        )
        is expected
    )


def test_voids_visit_never_when_an_order_is_still_open():
    """Retro Epic 6 B5: lượt còn lệnh dỡ tàu chưa kết thúc."""
    assert not rules.voids_visit(
        visit_created=True,
        visit_stage=Stage.EXPECTED,
        other_open_transactions=False,
        open_orders=True,
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (rules.TransactionStatus.PENDING, True),
        (rules.TransactionStatus.APPROVED, False),
        (rules.TransactionStatus.REJECTED, False),
    ],
)
def test_only_pending_can_be_decided(status, expected):
    assert rules.can_decide(status) is expected
