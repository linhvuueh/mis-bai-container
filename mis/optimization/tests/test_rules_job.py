"""Luật vòng đời job (`optimization/rules/job.py`, story 5.2 phần A): Python thuần.

Phủ ma trận I/O của spec phần job: nhận đúng hạn, nộp đúng hạn, nộp muộn, hết hạn,
trạng thái cuối không đổi, sai token; cùng đầu vào cho cùng kết quả.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.optimization.rules import job
from mis.optimization.rules.job import Decision
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import Refusal
from mis.optimization.rules.job import SubjectKind

DEADLINE = datetime(2026, 12, 4, 3, 41, 5, tzinfo=UTC)
BEFORE = DEADLINE - timedelta(seconds=1)
AFTER = DEADLINE + timedelta(microseconds=1)
TERMINAL = [JobStatus.SUCCEEDED, JobStatus.EXPIRED, JobStatus.FAILED]


def test_late_only_strictly_after_the_deadline():
    assert job.is_late(AFTER, DEADLINE)
    assert not job.is_late(DEADLINE, DEADLINE)
    assert not job.is_late(BEFORE, DEADLINE)


@pytest.mark.parametrize(
    ("kind", "subject", "ok"),
    [
        (JobKind.SINGLE, SubjectKind.GATE_ORDER, True),
        (JobKind.SINGLE, SubjectKind.ORDER, True),
        (JobKind.RESHUFFLE, SubjectKind.ORDER, True),
        (JobKind.VESSEL_BATCH, SubjectKind.VESSEL_PLAN, True),
        (JobKind.RESHUFFLE, SubjectKind.GATE_ORDER, False),
        (JobKind.RESHUFFLE, SubjectKind.VESSEL_PLAN, False),
        (JobKind.VESSEL_BATCH, SubjectKind.GATE_ORDER, False),
    ],
)
def test_subject_rules(kind, subject, ok):
    assert (job.subject_problem(kind, subject) is None) is ok


def test_deadline_by_kind():
    seconds = {"single": 5, "reshuffle": 6, "vessel_batch": 120}
    assert job.deadline_seconds(JobKind.SINGLE, **seconds) == 5  # noqa: PLR2004
    assert job.deadline_seconds(JobKind.RESHUFFLE, **seconds) == 6  # noqa: PLR2004
    assert job.deadline_seconds(JobKind.VESSEL_BATCH, **seconds) == 120  # noqa: PLR2004
    with pytest.raises(ValueError, match="dương"):
        job.deadline_seconds(JobKind.SINGLE, single=0, reshuffle=5, vessel_batch=120)


def test_claim_new_in_time_and_late():
    assert job.claim_decision(
        JobStatus.NEW,
        now=BEFORE,
        deadline_at=DEADLINE,
    ) == Decision(status=JobStatus.CLAIMED)
    assert job.claim_decision(
        JobStatus.NEW,
        now=AFTER,
        deadline_at=DEADLINE,
    ) == Decision(status=JobStatus.EXPIRED, late=True)


def test_claim_refused_when_claimed_or_finished():
    claimed = job.claim_decision(JobStatus.CLAIMED, now=BEFORE, deadline_at=DEADLINE)
    assert claimed.refusal is Refusal.ALREADY_CLAIMED
    assert claimed.status is None
    for status in TERMINAL:
        decision = job.claim_decision(status, now=BEFORE, deadline_at=DEADLINE)
        assert decision.refusal is Refusal.FINISHED


@pytest.mark.parametrize(
    ("decide", "success"),
    [
        (job.submit_decision, JobStatus.SUCCEEDED),
        (job.fail_decision, JobStatus.FAILED),
    ],
)
def test_finish_in_time_late_and_wrong_token(decide, success):
    assert decide(
        JobStatus.CLAIMED,
        token_matches=True,
        now=BEFORE,
        deadline_at=DEADLINE,
    ) == Decision(status=success)
    # Muộn: EXPIRED, báo muộn, không bao giờ thành công.
    assert decide(
        JobStatus.CLAIMED,
        token_matches=True,
        now=AFTER,
        deadline_at=DEADLINE,
    ) == Decision(status=JobStatus.EXPIRED, late=True)
    # Sai token: từ chối, kể cả khi đã muộn.
    for now in (BEFORE, AFTER):
        wrong = decide(
            JobStatus.CLAIMED,
            token_matches=False,
            now=now,
            deadline_at=DEADLINE,
        )
        assert wrong.refusal is Refusal.TOKEN_INVALID
        assert wrong.status is None


@pytest.mark.parametrize("decide", [job.submit_decision, job.fail_decision])
def test_finish_refused_when_not_claimed_or_finished(decide):
    new = decide(JobStatus.NEW, token_matches=True, now=BEFORE, deadline_at=DEADLINE)
    assert new.refusal is Refusal.NOT_CLAIMED
    for status in TERMINAL:
        decision = decide(status, token_matches=True, now=BEFORE, deadline_at=DEADLINE)
        assert decision.refusal is Refusal.FINISHED


@pytest.mark.parametrize("status", [JobStatus.NEW, JobStatus.CLAIMED])
def test_expire_open_jobs_only_after_the_deadline(status):
    assert job.expire_decision(status, now=AFTER, deadline_at=DEADLINE) == Decision(
        status=JobStatus.EXPIRED,
        late=True,
    )
    not_due = job.expire_decision(status, now=DEADLINE, deadline_at=DEADLINE)
    assert not_due.refusal is Refusal.NOT_DUE


@pytest.mark.parametrize("status", TERMINAL)
def test_terminal_statuses_never_change(status):
    decisions = [
        job.claim_decision(status, now=AFTER, deadline_at=DEADLINE),
        job.submit_decision(
            status,
            token_matches=True,
            now=AFTER,
            deadline_at=DEADLINE,
        ),
        job.fail_decision(status, token_matches=True, now=AFTER, deadline_at=DEADLINE),
        job.expire_decision(status, now=AFTER, deadline_at=DEADLINE),
    ]
    assert all(decision.refusal is Refusal.FINISHED for decision in decisions)
    assert all(decision.status is None for decision in decisions)


def test_same_input_same_decision():
    first = job.submit_decision(
        JobStatus.CLAIMED,
        token_matches=True,
        now=AFTER,
        deadline_at=DEADLINE,
    )
    second = job.submit_decision(
        JobStatus.CLAIMED,
        token_matches=True,
        now=AFTER,
        deadline_at=DEADLINE,
    )
    assert first == second
