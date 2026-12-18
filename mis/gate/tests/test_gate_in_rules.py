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


CLOSED = TruckVisitStatus.CLOSED


@pytest.mark.parametrize("status", list(TruckVisitStatus), ids=str)
def test_only_unfinished_visits_close_and_closed_is_final(status):
    """Retro Epic 5 A5: `APPROVED`, `GATE_IN_PENDING`, `GATED_IN` → `CLOSED`;
    `GATED_OUT`, `CLOSED` là trạng thái cuối."""
    closable = status in {APPROVED, PENDING, GATED_IN}
    assert rules.truck_visit_transition_allowed(status, CLOSED) is closable
    assert not rules.truck_visit_transition_allowed(CLOSED, status)
    problem = rules.close_error("LX-000001", status)
    if closable:
        assert problem is None
    else:
        assert problem is not None
        assert "LX-000001" in problem


def test_close_is_refused_while_the_gate_order_is_working():
    problem = rules.close_error("LX-000001", GATED_IN, working_order="L-000042")

    assert problem is not None
    assert "L-000042" in problem
    assert "LX-000001" in problem


def test_closed_visit_has_its_own_message_at_g2():
    for kind in TransactionKind:
        assert rules.confirm_problem("LX-000001", kind, CLOSED) == (
            rules.VISIT_CLOSED.format(code="LX-000001")
        )
        assert rules.hold_problem("LX-000001", kind, CLOSED) == (
            rules.VISIT_CLOSED.format(code="LX-000001")
        )
    assert rules.closed_problem("LX-000001", APPROVED) is None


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
        driver_name="  Lê   Tấn  Dũng ",
    )

    assert errors == {}
    assert entry == rules.GateInEntry(
        container_number="TCXU0759543",
        seal_observed="SL-01",
        plate_no="51C-123.45",
        driver_name="Lê Tấn Dũng",
    )


@pytest.mark.parametrize(
    ("values", "field", "message"),
    [
        ({"container_number": "  "}, "container_number", rules.REQUIRED),
        ({"plate_no": ""}, "plate_no", rules.REQUIRED),
        ({"plate_no": "A" * 16}, "plate_no", "Tối đa 15 ký tự."),
        ({"driver_name": " "}, "driver_name", rules.REQUIRED),
        ({"driver_name": "A" * 101}, "driver_name", "Tối đa 100 ký tự."),
        ({"driver_name": "Tấn\u200bDũng"}, "driver_name", rules.INVALID_CHARACTER),
        ({"seal_no": "S" * 21}, "seal_no", "Tối đa 20 ký tự."),
    ],
)
def test_clean_entry_reports_each_bad_field(values, field, message):
    raw = {
        "container_number": "TCXU0759543",
        "seal_no": None,
        "plate_no": "51C-12345",
        "driver_name": "Dũng",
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
        driver_name="Dũng",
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
    ("status", "gave_up", "open_attempt", "stage"),
    [
        (PENDING, False, False, GateInStage.WAITING_OPTIMIZER),
        (PENDING, True, False, GateInStage.FALLBACK),
        (GATED_IN, False, False, GateInStage.PLACED),
        (GATED_OUT, False, False, GateInStage.PLACED),
        (APPROVED, False, True, GateInStage.NO_FEASIBLE_SLOT),
        (APPROVED, False, False, None),
    ],
)
def test_gate_in_stage(status, gave_up, open_attempt, stage):
    """Story 7.3 phần A: chỉ thôi chờ bộ tối ưu (`job_gave_up`) mới là `FALLBACK`; gợi
    ý dự phòng tính sẵn không còn là tham số."""
    assert (
        rules.gate_in_stage(
            status,
            job_gave_up=gave_up,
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
            open_no_feasible_slot=False,
            open_held=open_held,
        )
        is stage
    )


def test_clean_pickup_entry_normalizes_plate_and_driver():
    entry, errors = rules.clean_pickup_entry(
        plate_no=" 51c-123.45 ",
        driver_name="  Lê   Tấn Dũng ",
    )

    assert errors == {}
    assert entry == rules.PickupEntry(plate_no="51C-123.45", driver_name="Lê Tấn Dũng")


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
        photo_check="MISMATCH",
    )

    assert after == {
        "status": status,
        "transaction_id": 1,
        "container_id": 2,
        "lane": "IN-1",
        "photo_ids": [3, 5],
        "photo_check": "MISMATCH",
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
        photo_check="MATCH",
    )

    assert after == {
        "status": "GATE_IN_PENDING",
        "transaction_id": 1,
        "container_id": 2,
        "lane": "IN-1",
        "photo_ids": [3, 5],
        "photo_check": "MATCH",
        "order_id": 7,
        "job_id": 8,
    }


# ---------------------------------------------------------------------------
# Hoàn tác "Xác nhận gate-in" (story 5.11 phần A).
# ---------------------------------------------------------------------------

UNDO_NOW = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
GATER = 7
ORIGINAL = rules.GateInOriginal(event_id=41, reversed=False)


@pytest.mark.parametrize(
    ("current", "target"),
    [(current, target) for current in TruckVisitStatus for target in TruckVisitStatus],
)
def test_only_gated_in_to_approved_goes_through_undo(current, target):
    """`GATED_IN → APPROVED` chỉ qua hoàn tác; đường hoàn tác không nhận cặp nào khác,
    đường thường không nhận cặp đó."""
    undo_pair = (current, target) == (GATED_IN, APPROVED)
    assert rules.truck_visit_transition_allowed(current, target, undo=True) is undo_pair
    if undo_pair:
        assert not rules.truck_visit_transition_allowed(current, target)


def undo_problem(status=GATED_IN, **overrides):
    values = {
        "original": ORIGINAL,
        "confirmer_id": GATER,
        "actor_id": GATER,
        "gated_in_at": UNDO_NOW - timedelta(seconds=10),
        "now": UNDO_NOW,
        "window_seconds": 300,
        **overrides,
    }
    return rules.gate_undo_error("LX-000001", status, **values)


def test_gate_undo_passes_for_the_confirmer_inside_the_window():
    assert undo_problem() is None
    assert undo_problem(gated_in_at=UNDO_NOW - timedelta(seconds=300)) is None


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (APPROVED, "chưa vào cổng"),
        (PENDING, "đang chờ ô, chưa vào cổng"),
        (GATED_OUT, "đã ra cổng"),
        (CLOSED, "đã đóng"),
    ],
)
def test_gate_undo_refuses_a_visit_not_gated_in(status, state):
    assert undo_problem(status) == rules.UNDO_NOT_GATED_IN.format(
        code="LX-000001",
        state=state,
    )


def test_gate_undo_conditions_are_checked_in_order():
    assert undo_problem(original=None, actor_id=None) == rules.UNDO_NO_GATE_IN.format(
        code="LX-000001",
    )
    reversed_original = rules.GateInOriginal(event_id=41, reversed=True)
    assert undo_problem(
        original=reversed_original,
        actor_id=99,
    ) == rules.UNDO_GATE_IN_REVERSED.format(code="LX-000001")
    assert undo_problem(actor_id=99) == rules.UNDO_NOT_CONFIRMER
    assert undo_problem(actor_id=None) == rules.UNDO_NOT_CONFIRMER
    assert undo_problem(confirmer_id=None) == rules.UNDO_NOT_CONFIRMER
    assert (
        undo_problem(
            confirmer_id=None,
            gated_in_at=UNDO_NOW - timedelta(seconds=301),
        )
        == rules.UNDO_NOT_CONFIRMER
    )
    assert (
        undo_problem(gated_in_at=UNDO_NOW - timedelta(seconds=301))
        == rules.UNDO_WINDOW_PASSED
    )
    assert undo_problem(gated_in_at=None) == rules.UNDO_WINDOW_PASSED


def test_confirmer_is_the_user_of_the_confirmation_that_led_to_the_gate_order():
    assert (
        rules.confirmer_of(user_id=GATER, confirmed_order_id=5, gate_order_id=5)
        == GATER
    )
    # Lượt lấy hàng chờ ở làn (`order_id` null) rồi MIS cho vào cổng.
    assert (
        rules.confirmer_of(user_id=GATER, confirmed_order_id=None, gate_order_id=5)
        is None
    )
    assert (
        rules.confirmer_of(user_id=GATER, confirmed_order_id=4, gate_order_id=5) is None
    )
    assert (
        rules.confirmer_of(user_id=None, confirmed_order_id=5, gate_order_id=5) is None
    )
    assert (
        rules.confirmer_of(user_id=GATER, confirmed_order_id=5, gate_order_id=None)
        is None
    )


def test_undo_audit_has_ids_and_states_only():
    before, after = rules.undo_audit(
        transaction_id=1,
        container_id=2,
        order_id=3,
        order_code="LT-000003",
        order_status_before="RELEASED",
        order_status_after="CANCELLED",
        reverses_id=41,
        undo_event_id=42,
        gated_in_at="2026-12-18T08:00:00+00:00",
        lane_in="IN-1",
    )
    assert before == {
        "status": "GATED_IN",
        "gated_in_at": "2026-12-18T08:00:00+00:00",
        "lane_in": "IN-1",
        "transaction_id": 1,
        "container_id": 2,
        "order_id": 3,
        "order_code": "LT-000003",
        "order_status": "RELEASED",
    }
    assert after == {
        "status": "APPROVED",
        "transaction_id": 1,
        "container_id": 2,
        "order_id": 3,
        "order_code": "LT-000003",
        "order_status": "CANCELLED",
        "reverses_id": 41,
        "undo_event_id": 42,
    }
