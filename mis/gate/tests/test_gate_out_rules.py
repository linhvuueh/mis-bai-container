"""Luật thuần của gate-out (story 5.8 phần A, `gate/rules/gate_out.py`)."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime

import pytest

from mis.gate.rules import gate_out as rules
from mis.gate.rules.gate_in import ComparedEntry
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.rules.gate_out import GateOutBlockerCode
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus

APPROVED = TruckVisitStatus.APPROVED
PENDING = TruckVisitStatus.GATE_IN_PENDING
GATED_IN = TruckVisitStatus.GATED_IN
GATED_OUT = TruckVisitStatus.GATED_OUT
# 07:05 UTC là 14:05 giờ Việt Nam.
OUT_AT = datetime(2026, 12, 5, 7, 5, tzinfo=UTC)
CODE = "LX-000001"
BOX = "TCXU0759543"


# ---------------------------------------------------------------------------
# Lượt nào đọc / gate-out / cho chờ được.
# ---------------------------------------------------------------------------


def test_gated_out_time_is_vietnam_time():
    assert rules.gated_out_time(OUT_AT) == "14:05"


@pytest.mark.parametrize(
    ("status", "allowed"),
    [(APPROVED, False), (PENDING, False), (GATED_IN, True), (GATED_OUT, True)],
)
def test_read_problem_allows_gated_in_and_gated_out(status, allowed):
    problem = rules.read_problem(CODE, status)

    assert (problem is None) is allowed
    if not allowed:
        assert problem == f"{CODE} chưa gate-in. Xe cần vào làn IN trước."


@pytest.mark.parametrize("status", [APPROVED, PENDING])
def test_confirm_problem_refuses_a_visit_not_gated_in(status):
    assert rules.confirm_problem(CODE, status, None) == (
        f"{CODE} chưa gate-in. Xe cần vào làn IN trước."
    )


def test_confirm_problem_names_the_vietnam_time_of_an_earlier_gate_out():
    assert rules.confirm_problem(CODE, GATED_OUT, OUT_AT) == (
        f"{CODE} đã gate-out lúc 14:05."
    )


def test_confirm_problem_allows_a_gated_in_visit():
    assert rules.confirm_problem(CODE, GATED_IN, None) is None


@pytest.mark.parametrize("kind", [TransactionKind.IMPORT_PICKUP, "EMPTY_PICKUP"])
def test_hold_problem_allows_a_gated_in_pickup(kind):
    assert rules.hold_problem(CODE, kind, GATED_IN, None) is None


@pytest.mark.parametrize("kind", [TransactionKind.EXPORT_DROP, "EMPTY_DROP"])
def test_hold_problem_refuses_a_drop(kind):
    problem = rules.hold_problem(CODE, kind, GATED_IN, None)

    assert problem == rules.HOLD_NOT_PICKUP.format(code=CODE)


def test_hold_problem_checks_the_status_first():
    problem = rules.hold_problem(CODE, TransactionKind.EXPORT_DROP, GATED_OUT, OUT_AT)

    assert problem == f"{CODE} đã gate-out lúc 14:05."


# ---------------------------------------------------------------------------
# Đối chiếu ở làn OUT.
# ---------------------------------------------------------------------------


def test_clean_plate_normalizes_like_gate_in():
    assert rules.clean_plate("  51c-123.45 ") == ("51C-123.45", {})


@pytest.mark.parametrize("raw", [None, "", "   ", "X" * 16])
def test_clean_plate_reports_a_bad_plate(raw):
    plate, errors = rules.clean_plate(raw)

    assert plate is None
    assert list(errors) == ["plate_no"]


@pytest.mark.parametrize(
    ("plate", "plate_in", "mismatch"),
    [
        ("51C-123.45", "51C-123.45", False),
        ("51C-123.45", " 51c-123.45", False),
        ("51C-999.99", "51C-123.45", True),
        # Cùng một biển, hai người gõ khác nhau: không tính `-`, `.` và dấu cách.
        ("51C12345", "51C-123.45", False),
        ("51C-12345", "51C-123.45", False),
        ("51C 123 45", "51c-123.45", False),
        ("51C-123.45", "51C12345", False),
        # Biển khác thật vẫn lệch.
        ("51C12346", "51C-123.45", True),
        ("51D-123.45", "51C-123.45", True),
    ],
)
def test_plate_mismatch_compares_with_the_cleaned_gate_in_plate(
    plate,
    plate_in,
    mismatch,
):
    assert rules.plate_mismatch(plate, plate_no_in=plate_in) is mismatch


def test_clean_cargo_normalizes_number_and_seal():
    entry, errors = rules.clean_cargo(
        container_number=" tcxu 0759543 ",
        seal_no=" ab 12 ",
    )

    assert errors == {}
    assert entry == ComparedEntry(container_number=BOX, seal_observed="AB12")


@pytest.mark.parametrize("number", [None, "", "   "])
def test_clean_cargo_requires_the_container_number(number):
    entry, errors = rules.clean_cargo(container_number=number, seal_no=None)

    assert entry is None
    assert "container_number" in errors


@pytest.mark.parametrize(
    ("number", "seal", "expected_seal", "fields"),
    [
        (BOX, "AB12", "ab 12", []),
        ("MSCU1234565", "AB12", "AB12", ["container_number"]),
        (BOX, "ZZ99", "AB12", ["seal_no"]),
        ("MSCU1234565", "", "AB12", ["container_number", "seal_no"]),
        # Container không có seal: nhận seal nhập (kể cả trống).
        (BOX, "ZZ99", "", []),
        (BOX, "", "", []),
    ],
    ids=["match", "number", "seal", "both", "no-seal", "no-seal-empty"],
)
def test_cargo_mismatches(number, seal, expected_seal, fields):
    entry = ComparedEntry(container_number=number, seal_observed=seal)

    assert (
        rules.cargo_mismatches(entry, container_number=BOX, expected_seal=expected_seal)
        == fields
    )


def test_mismatch_message_and_fields_name_every_field():
    fields = ["container_number", "seal_no"]

    assert rules.mismatch_message(fields) == (
        "Số container và Seal không khớp lượt xe. Kiểm tra lại."
    )
    assert rules.mismatch_fields(fields) == {
        "container_number": ["Không khớp hồ sơ giao dịch."],
        "seal_no": ["Không khớp seal của container."],
    }
    assert rules.mismatch_message(["plate_no"]) == (
        "Biển số không khớp lượt xe. Kiểm tra lại."
    )


# ---------------------------------------------------------------------------
# Điều chặn gate-out xe lấy hàng.
# ---------------------------------------------------------------------------


def test_blocker_pickup_not_done_comes_first():
    found = rules.blocker(
        order_code="L-000007",
        order_done=False,
        deliver_ok=False,
        deliver_reasons=["Container còn cảnh báo mở: Sai seal."],
    )

    assert found == rules.GateOutBlocker(
        code=GateOutBlockerCode.PICKUP_NOT_DONE,
        message="Lệnh lấy ra L-000007 chưa xong. Container chưa được đặt lên xe.",
    )


def test_blocker_pickup_not_done_without_an_order():
    found = rules.blocker(
        order_code=None,
        order_done=False,
        deliver_ok=True,
        deliver_reasons=[],
    )

    assert found is not None
    assert found.message == "Lệnh lấy ra chưa xong. Container chưa được đặt lên xe."


def test_blocker_held_joins_the_reasons():
    found = rules.blocker(
        order_code="L-000007",
        order_done=True,
        deliver_ok=False,
        deliver_reasons=["Container còn cảnh báo mở: Sai seal.", "Chưa thông quan."],
    )

    assert found == rules.GateOutBlocker(
        code=GateOutBlockerCode.CONTAINER_HELD,
        message=(
            "Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa thông quan. "
            "Chưa gate-out được."
        ),
    )


def test_blocker_none_when_done_and_deliverable():
    assert (
        rules.blocker(
            order_code="L-000007",
            order_done=True,
            deliver_ok=True,
            deliver_reasons=[],
        )
        is None
    )


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        (GateOutBlockerCode.PICKUP_NOT_DONE, LaneAttemptKind.PICKUP_NOT_DONE),
        ("CONTAINER_HELD", LaneAttemptKind.HELD),
    ],
)
def test_hold_kind(code, kind):
    assert rules.hold_kind(code) is kind


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


def test_confirm_audit_has_ids_and_codes_only():
    after = rules.confirm_audit(
        transaction_id=3,
        container_id=4,
        kind="IMPORT_PICKUP",
        lane="OUT-1",
        photo_ids=[9, 2],
        order_id=7,
        photo_check="NOT_FOUND",
    )

    assert after == {
        "status": "GATED_OUT",
        "transaction_id": 3,
        "container_id": 4,
        "kind": "IMPORT_PICKUP",
        "lane": "OUT-1",
        "photo_ids": [2, 9],
        "photo_check": "NOT_FOUND",
        "order_id": 7,
    }
