"""Luật thuần "vì sao lệnh có (hay không có) ô theo đề xuất của bộ tối ưu" (story 7.3
phần B; `optimization/rules/outcome.py`)."""

from __future__ import annotations

import pytest

from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SuggestionSource
from mis.optimization.rules.outcome import CHAIN_REJECTED_CODE
from mis.optimization.rules.outcome import CHAIN_REJECTED_MESSAGE
from mis.optimization.rules.outcome import ReasonKind
from mis.optimization.rules.outcome import Violation
from mis.optimization.rules.outcome import chain_violations
from mis.optimization.rules.outcome import reason_kind
from mis.optimization.rules.outcome import rejections_by_number

MIP = SuggestionSource.MIP
FALLBACK = SuggestionSource.FALLBACK


def kind(  # noqa: PLR0913 (mặc định cho từng ca, gọi bằng tên)
    status: JobStatus = JobStatus.SUCCEEDED,
    *,
    late: bool = False,
    applied: bool = True,
    rejected: bool = False,
    final_source: SuggestionSource | None = FALLBACK,
    fallback_reason: str | None = None,
) -> ReasonKind:
    return reason_kind(
        status=status,
        late=late,
        applied=applied,
        rejected=rejected,
        final_source=final_source,
        fallback_reason=fallback_reason,
    )


@pytest.mark.parametrize("status", [JobStatus.NEW, JobStatus.CLAIMED])
def test_open_job_is_pending_whatever_else(status):
    shown = kind(status, late=True, rejected=True, final_source=MIP)
    assert shown is ReasonKind.PENDING


@pytest.mark.parametrize(
    ("status", "late"),
    [
        (JobStatus.SUCCEEDED, False),
        (JobStatus.EXPIRED, True),
        (JobStatus.FAILED, False),
        (JobStatus.EXPIRED, False),
    ],
)
def test_manual_target_is_a_manual_override(status, late):
    shown = kind(status, late=late, final_source=SuggestionSource.MANUAL)
    assert shown is ReasonKind.MANUAL_OVERRIDE
    assert (
        kind(rejected=True, final_source=SuggestionSource.MANUAL)
        is ReasonKind.MANUAL_OVERRIDE
    )
    assert (
        kind(JobStatus.CLAIMED, final_source=SuggestionSource.MANUAL)
        is ReasonKind.PENDING
    )


def test_late_wins_over_expired_and_failed():
    assert kind(JobStatus.EXPIRED, late=True) is ReasonKind.LATE
    assert kind(JobStatus.FAILED, late=True) is ReasonKind.LATE


def test_failed_and_expired():
    assert kind(JobStatus.FAILED) is ReasonKind.FAILED
    assert kind(JobStatus.EXPIRED) is ReasonKind.EXPIRED
    assert kind(JobStatus.EXPIRED, applied=False) is ReasonKind.EXPIRED


def test_succeeded_rejected_container_is_mip_rejected():
    assert kind(rejected=True) is ReasonKind.MIP_REJECTED
    # Bị loại thắng nguồn MIP (không xảy ra thật, nhưng thứ tự luật rõ ràng).
    assert kind(rejected=True, final_source=MIP) is ReasonKind.MIP_REJECTED


def test_succeeded_with_mip_source_is_accepted():
    assert kind(final_source=MIP) is ReasonKind.MIP_ACCEPTED


def test_rejected_at_apply_time_is_mip_rejected_without_entries():
    assert kind(fallback_reason="MIP_REJECTED") is ReasonKind.MIP_REJECTED


def test_succeeded_not_applied_is_pending_and_applied_is_no_mip_result():
    assert kind(applied=False, final_source=None) is ReasonKind.PENDING
    assert kind(fallback_reason="NO_MIP_RESULT") is ReasonKind.NO_MIP_RESULT
    assert kind(final_source=None) is ReasonKind.NO_MIP_RESULT


def test_rejections_by_number_reads_violations_and_chain_notes():
    evaluation = {
        "accepted": [{"container_number": "AAAU1234560", "slot": "F1-1-1-1"}],
        "rejected": [
            {
                "container_number": "BBBU1234565",
                "to_slot": "F5-35-1-1",
                "seq": 1,
                "hc_violations": [],
                "note": "chain_rejected",
            },
            {
                "container_number": "CCCU1234560",
                "to_slot": "F5-35-3-2",
                "seq": 2,
                "hc_violations": [
                    {"code": "HC-2", "message": "Vi phạm HC-2: lơ lửng."},
                ],
            },
        ],
    }

    assert rejections_by_number(evaluation) == {
        "BBBU1234565": (Violation(CHAIN_REJECTED_CODE, CHAIN_REJECTED_MESSAGE),),
        "CCCU1234560": (Violation("HC-2", "Vi phạm HC-2: lơ lửng."),),
    }
    assert rejections_by_number(None) == {}
    assert rejections_by_number({"accepted": []}) == {}


def test_chain_violations_drop_chain_notes_and_duplicates():
    hc2 = Violation("HC-2", "Vi phạm HC-2: lơ lửng.")
    rejections = {
        1: (Violation(CHAIN_REJECTED_CODE, CHAIN_REJECTED_MESSAGE),),
        2: (hc2,),
        3: (hc2, Violation("HC-1", "Vi phạm HC-1: ô đã có container.")),
    }

    assert chain_violations(rejections) == (
        hc2,
        Violation("HC-1", "Vi phạm HC-1: ô đã có container."),
    )
    assert chain_violations({}) == ()
