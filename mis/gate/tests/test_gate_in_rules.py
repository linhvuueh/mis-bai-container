"""Luật thuần của gate-in hạ hàng (story 5.4 phần A, `gate/rules/gate_in.py`)."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.gate.rules import gate_in as rules
from mis.gate.rules.gate_in import GateInStage
from mis.gate.rules.gate_in import LaneAttemptStatus
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus

APPROVED = TruckVisitStatus.APPROVED
PENDING = TruckVisitStatus.GATE_IN_PENDING
GATED_IN = TruckVisitStatus.GATED_IN
GATED_OUT = TruckVisitStatus.GATED_OUT


# ---------------------------------------------------------------------------
# Chuyển trạng thái.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        (APPROVED, PENDING, True),
        (APPROVED, GATED_IN, True),
        (PENDING, GATED_IN, True),
        (PENDING, APPROVED, True),
        (GATED_IN, GATED_OUT, True),
        (APPROVED, GATED_OUT, False),
        (PENDING, GATED_OUT, False),
        (GATED_IN, APPROVED, False),
        (GATED_IN, PENDING, False),
        (GATED_OUT, APPROVED, False),
        (PENDING, PENDING, False),
    ],
)
def test_truck_visit_transitions(current, target, allowed):
    assert rules.truck_visit_transition_allowed(current, target) is allowed


def test_lane_attempt_closes_once():
    open_, resolved, dismissed = LaneAttemptStatus
    assert rules.lane_attempt_transition_allowed(open_, resolved)
    assert rules.lane_attempt_transition_allowed(open_, dismissed)
    assert not rules.lane_attempt_transition_allowed(resolved, open_)
    assert not rules.lane_attempt_transition_allowed(dismissed, resolved)
    assert not rules.lane_attempt_transition_allowed(resolved, dismissed)


def test_lane_attempt_kinds_follow_ad_24():
    assert {kind.value for kind in rules.LaneAttemptKind} == {
        "HELD",
        "SEAL_MISMATCH",
        "CONTAINER_MISMATCH",
        "NO_FEASIBLE_SLOT",
        "PICKUP_NOT_DONE",
    }


# ---------------------------------------------------------------------------
# Xác nhận.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(TransactionKind), ids=str)
@pytest.mark.parametrize("status", list(TruckVisitStatus), ids=str)
def test_only_an_approved_visit_can_confirm(kind, status):
    """Hạ hàng và lấy hàng (story 5.7) đều xác nhận được khi lượt `APPROVED`."""
    problem = rules.confirm_problem("LX-000001", kind, status)

    if status is APPROVED:
        assert problem is None
    else:
        assert problem is not None
        assert "LX-000001" in problem


def test_clean_entry_normalizes_every_field():
    entry, errors = rules.clean_entry(
        container_number=" tcxu 075954 3 ",
        seal_no=" sl - 01 ",
        plate_no="  51c-123.45 ",
        driver_name="  Nguyễn   Văn  Tài ",
    )

    assert errors == {}
    assert entry == rules.GateInEntry(
        container_number="TCXU0759543",
        seal_observed="SL-01",
        plate_no="51C-123.45",
        driver_name="Nguyễn Văn Tài",
    )


@pytest.mark.parametrize(
    ("values", "field", "message"),
    [
        ({"container_number": "  "}, "container_number", rules.REQUIRED),
        ({"plate_no": ""}, "plate_no", rules.REQUIRED),
        ({"plate_no": "A" * 16}, "plate_no", "Tối đa 15 ký tự."),
        ({"driver_name": " "}, "driver_name", rules.REQUIRED),
        ({"driver_name": "A" * 101}, "driver_name", "Tối đa 100 ký tự."),
        ({"driver_name": "Tài\u200bxế"}, "driver_name", rules.INVALID_CHARACTER),
        ({"seal_no": "S" * 21}, "seal_no", "Tối đa 20 ký tự."),
    ],
)
def test_clean_entry_reports_each_bad_field(values, field, message):
    raw = {
        "container_number": "TCXU0759543",
        "seal_no": None,
        "plate_no": "51C-12345",
        "driver_name": "Tài",
        **values,
    }

    entry, errors = rules.clean_entry(**raw)

    assert entry is None
    assert errors == {field: [message]}


def _entry(number: str = "TCXU0759543", seal: str = "SL-01") -> rules.GateInEntry:
    return rules.GateInEntry(
        container_number=number,
        seal_observed=seal,
        plate_no="51C-12345",
        driver_name="Tài",
    )


@pytest.mark.parametrize(
    ("entry", "declared_seal", "fields"),
    [
        (_entry(), "SL-01", []),
        (_entry(), " sl-01", []),
        (_entry(number="TCXU0759550"), "SL-01", ["container_number"]),
        (_entry(seal="SL-02"), "SL-01", ["seal_no"]),
        (_entry(seal=""), "SL-01", ["seal_no"]),
        (_entry(seal=""), None, []),
        (_entry(seal=""), "", []),
        (_entry(seal="SL-01"), None, ["seal_no"]),
        (_entry(number="X", seal="Y"), "SL-01", ["container_number", "seal_no"]),
    ],
)
def test_mismatched_fields(entry, declared_seal, fields):
    assert (
        rules.mismatched_fields(
            entry,
            container_number="tcxu 075954 3",
            seal_no=declared_seal,
        )
        == fields
    )


def test_mismatch_message_names_the_fields():
    assert rules.mismatch_message(["container_number", "seal_no"]) == (
        "Số container và Seal không khớp hồ sơ giao dịch. Kiểm tra lại."
    )


@pytest.mark.parametrize(
    ("photo_ids", "own", "problem"),
    [
        ([], {1, 2}, True),
        ([1], {1, 2}, False),
        ([1, 2], {1, 2}, False),
        ([1, 3], {1, 2}, True),
        ([3], set(), True),
    ],
)
def test_photos_problem(photo_ids, own, problem):
    assert rules.photos_problem(photo_ids, own) is problem


# ---------------------------------------------------------------------------
# Stage.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "gave_up", "fallback", "open_attempt", "stage"),
    [
        (PENDING, False, False, False, GateInStage.WAITING_OPTIMIZER),
        (PENDING, True, False, False, GateInStage.FALLBACK),
        (PENDING, False, True, False, GateInStage.FALLBACK),
        (GATED_IN, False, False, False, GateInStage.PLACED),
        (GATED_OUT, False, False, False, GateInStage.PLACED),
        (APPROVED, False, False, True, GateInStage.NO_FEASIBLE_SLOT),
        (APPROVED, False, False, False, None),
    ],
)
def test_gate_in_stage(status, gave_up, fallback, open_attempt, stage):
    assert (
        rules.gate_in_stage(
            status,
            job_gave_up=gave_up,
            fallback_ready=fallback,
            open_no_feasible_slot=open_attempt,
        )
        is stage
    )


@pytest.mark.parametrize(
    ("status", "open_held", "stage"),
    [
        (APPROVED, True, GateInStage.HELD),
        (APPROVED, False, None),
        (GATED_IN, True, GateInStage.PLACED),
        (GATED_IN, False, GateInStage.PLACED),
        (GATED_OUT, False, GateInStage.PLACED),
    ],
)
def test_gate_in_stage_of_a_pickup_visit(status, open_held, stage):
    """Story 5.7: lượt lấy hàng `APPROVED` có `HELD` mở là `HELD`; đã vào cổng là
    `PLACED`."""
    assert (
        rules.gate_in_stage(
            status,
            job_gave_up=False,
            fallback_ready=False,
            open_no_feasible_slot=False,
            open_held=open_held,
        )
        is stage
    )


def test_clean_pickup_entry_normalizes_plate_and_driver():
    entry, errors = rules.clean_pickup_entry(
        plate_no=" 51c-123.45 ",
        driver_name="  Nguyễn   Văn Tài ",
    )

    assert errors == {}
    assert entry == rules.PickupEntry(plate_no="51C-123.45", driver_name="Nguyễn Văn Tài")


def test_clean_pickup_entry_reports_each_bad_field():
    entry, errors = rules.clean_pickup_entry(plate_no="  ", driver_name="x" * 101)

    assert entry is None
    assert errors == {
        "plate_no": [rules.REQUIRED],
        "driver_name": [rules.TOO_LONG.format(limit=100)],
    }


@pytest.mark.parametrize(
    ("outcome", "order_id", "status"),
    [
        (rules.PickupOutcome.GATED_IN, 7, "GATED_IN"),
        (rules.PickupOutcome.HELD, None, "APPROVED"),
    ],
)
def test_pickup_confirm_audit_has_ids_only(outcome, order_id, status):
    after = rules.pickup_confirm_audit(
        transaction_id=1,
        container_id=2,
        lane="IN-1",
        photo_ids=[5, 3],
        outcome=outcome,
        order_id=order_id,
    )

    assert after == {
        "status": status,
        "transaction_id": 1,
        "container_id": 2,
        "lane": "IN-1",
        "photo_ids": [3, 5],
        "outcome": outcome.value,
        "order_id": order_id,
    }


def test_resolved_rows_show_for_ten_minutes_but_not_before_the_shift():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)

    assert rules.resolved_shown_since(now, now - timedelta(hours=2)) == now - timedelta(
        minutes=10,
    )
    assert rules.resolved_shown_since(now, now - timedelta(minutes=4)) == now - (
        timedelta(minutes=4)
    )


def test_confirm_audit_has_ids_only():
    after = rules.confirm_audit(
        transaction_id=1,
        container_id=2,
        lane="IN-1",
        photo_ids=[5, 3],
        order_id=7,
        job_id=8,
    )

    assert after == {
        "status": "GATE_IN_PENDING",
        "transaction_id": 1,
        "container_id": 2,
        "lane": "IN-1",
        "photo_ids": [3, 5],
        "order_id": 7,
        "job_id": 8,
    }
