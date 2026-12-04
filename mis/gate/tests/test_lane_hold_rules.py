"""Luật thuần của lỗi ở làn cổng (story 5.5 phần A, `gate/rules/gate_in.py`)."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import time
from zoneinfo import ZoneInfo

import pytest

from mis.common.rules.shifts import ShiftClock
from mis.containers.rules.visit import AlertKind
from mis.gate.rules import gate_in as rules
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus

CLOCK = ShiftClock(
    tz=ZoneInfo("Asia/Ho_Chi_Minh"),
    day_start=time(6, 0),
    night_start=time(18, 0),
)


@pytest.mark.parametrize(
    ("fields", "kind"),
    [
        (["container_number"], LaneAttemptKind.CONTAINER_MISMATCH),
        (["container_number", "seal_no"], LaneAttemptKind.CONTAINER_MISMATCH),
        (["seal_no"], LaneAttemptKind.SEAL_MISMATCH),
        ([], None),
    ],
    ids=["container", "both", "seal", "none"],
)
def test_mismatch_kind_prefers_the_container_number(fields, kind):
    assert rules.mismatch_kind(fields) is kind


def test_lane_alert_kind_has_the_same_name():
    assert (
        rules.lane_alert_kind(LaneAttemptKind.SEAL_MISMATCH) is AlertKind.SEAL_MISMATCH
    )
    assert (
        rules.lane_alert_kind(LaneAttemptKind.CONTAINER_MISMATCH)
        is AlertKind.CONTAINER_MISMATCH
    )


def test_lane_alert_detail_names_the_lane_and_the_visit_only():
    assert (
        rules.lane_alert_detail(AlertKind.CONTAINER_MISMATCH, "IN-3", "LX-000457")
        == "Sai số container ở làn IN 3 (LX-000457)"
    )
    assert (
        rules.lane_alert_detail(AlertKind.SEAL_MISMATCH, "IN-3", "LX-000457")
        == "Sai seal ở làn IN 3 (LX-000457)"
    )


def test_lane_alert_data_and_match():
    assert rules.lane_alert_data("LX-000457", "IN-3") == {
        "truck_visit": "LX-000457",
        "lane": "IN-3",
        "source": "LANE",
    }
    assert rules.lane_alert_match("LX-000457") == {
        "truck_visit": "LX-000457",
        "source": "LANE",
    }


def test_clean_compared_normalizes_like_the_confirmation():
    entry, errors = rules.clean_compared(
        container_number=" tcxu 075954 3 ",
        seal_no=" sl-01 ",
    )

    assert errors == {}
    assert entry == rules.ComparedEntry(
        container_number="TCXU0759543",
        seal_observed="SL-01",
    )
    assert (
        rules.mismatched_fields(
            entry,
            container_number="TCXU0759543",
            seal_no="SL-01",
        )
        == []
    )


def test_clean_compared_reports_field_errors():
    entry, errors = rules.clean_compared(container_number=" ", seal_no="x" * 21)

    assert entry is None
    assert errors == {
        "container_number": [rules.REQUIRED],
        "seal_no": [rules.TOO_LONG.format(limit=20)],
    }


def test_hold_problem_only_for_approved_drop_visits():
    assert (
        rules.hold_problem(
            "LX-1",
            TransactionKind.EXPORT_DROP,
            TruckVisitStatus.APPROVED,
        )
        is None
    )
    for kind, status in (
        (TransactionKind.IMPORT_PICKUP, TruckVisitStatus.APPROVED),
        (TransactionKind.EXPORT_DROP, TruckVisitStatus.GATED_IN),
    ):
        problem = rules.hold_problem("LX-1", kind, status)
        assert problem is not None
        assert "LX-1" in problem


@pytest.mark.parametrize(
    ("now", "start"),
    [
        # 10:00 giờ VN: ca ngày bắt đầu 06:00 cùng ngày.
        (
            datetime(2026, 12, 5, 3, 0, tzinfo=UTC),
            datetime(2026, 12, 4, 23, 0, tzinfo=UTC),
        ),
        # 20:00 giờ VN: ca đêm bắt đầu 18:00.
        (
            datetime(2026, 12, 5, 13, 0, tzinfo=UTC),
            datetime(2026, 12, 5, 11, 0, tzinfo=UTC),
        ),
        # 03:00 giờ VN: vẫn ca đêm của hôm trước, bắt đầu 18:00 hôm trước.
        (
            datetime(2026, 12, 4, 20, 0, tzinfo=UTC),
            datetime(2026, 12, 4, 11, 0, tzinfo=UTC),
        ),
    ],
    ids=["day", "night", "after-midnight"],
)
def test_waiting_since_is_the_start_of_the_current_shift(now, start):
    assert rules.waiting_since(now, CLOCK) == start


def test_lane_attempt_audit_has_only_ids_kind_and_lane():
    assert rules.lane_attempt_audit(
        lane_attempt_id=5,
        kind=LaneAttemptKind.SEAL_MISMATCH,
        lane="IN-1",
        alert_id=9,
    ) == {"lane_attempt_id": 5, "kind": "SEAL_MISMATCH", "lane": "IN-1", "alert_id": 9}
    assert rules.lane_attempt_audit(
        lane_attempt_id=5,
        kind=LaneAttemptKind.SEAL_MISMATCH,
        lane="IN-1",
    ) == {"lane_attempt_id": 5, "kind": "SEAL_MISMATCH", "lane": "IN-1"}
