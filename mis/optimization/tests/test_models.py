"""Bảng OptimizationJob và PlacementSuggestion (story 5.2 phần A): ràng buộc CSDL giữ
dữ liệu đúng cả khi ghi không qua service. Giá trị chép trong `optimization/models.py`
(models không import rules, AD-2) phải khớp luật."""

from __future__ import annotations

import itertools
import re
import uuid
from datetime import UTC
from datetime import datetime

import pytest
from django.db import IntegrityError
from django.db import transaction

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.optimization import models
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules import job as job_rules

pytestmark = pytest.mark.django_db

DEADLINE = datetime(2026, 12, 4, 3, 41, 5, tzinfo=UTC)
_CODES = itertools.count(1)
_SERIALS = itertools.count(700)


def violates(name: str) -> str:
    return re.escape(f'constraint "{name}"')


def _job(**values) -> OptimizationJob:
    fields = {
        "code": f"J-{next(_CODES):06d}",
        "kind": "SINGLE",
        "subject_kind": "GATE_ORDER",
        "subject_id": 1,
        "status": "NEW",
        "deadline_at": DEADLINE,
        **values,
    }
    return OptimizationJob.objects.create(**fields)


def _suggestion(**values) -> PlacementSuggestion:
    fields = {
        "container": create_container(container_number(next(_SERIALS))),
        "block": Block.objects.get(code="F1"),
        "bay": 1,
        "row": 1,
        "tier": 1,
        "source": "FALLBACK",
        "fallback_version": 1,
        **values,
    }
    return PlacementSuggestion.objects.create(**fields)


def test_copied_values_match_the_rules():
    assert tuple(kind.value for kind in job_rules.JobKind) == models.JOB_KINDS
    assert tuple(kind.value for kind in job_rules.SubjectKind) == models.SUBJECT_KINDS
    assert tuple(status.value for status in job_rules.JobStatus) == models.JOB_STATUSES
    assert (
        tuple(source.value for source in job_rules.SuggestionSource)
        == models.SUGGESTION_SOURCES
    )


def test_job_defaults_and_unique_code():
    job = _job(code="J-000001")
    job.refresh_from_db()
    assert job.created_at is not None
    assert job.payload == {}
    assert job.claim_token is None

    with (
        pytest.raises(IntegrityError, match=violates(models.JOB_CODE_UNIQUE)),
        transaction.atomic(),
    ):
        _job(code="J-000001")


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        (
            {"kind": "BATCH", "subject_kind": "ORDER"},
            "optimization_job_kind_valid",
        ),
        ({"subject_kind": "TRUCK"}, "optimization_job_subject_kind_valid"),
        ({"status": "DONE"}, "optimization_job_status_valid"),
        (
            {"kind": "RESHUFFLE", "subject_kind": "VESSEL_PLAN"},
            "optimization_job_reshuffle_for_order",
        ),
        (
            {"kind": "VESSEL_BATCH", "subject_kind": "GATE_ORDER"},
            "optimization_job_gate_order_single",
        ),
        ({"status": "CLAIMED"}, "optimization_job_claimed_has_token"),
    ],
)
def test_job_constraints(values, constraint):
    with pytest.raises(IntegrityError, match=violates(constraint)):
        _job(**values)


def test_valid_job_combinations():
    _job(kind="RESHUFFLE", subject_kind="ORDER")
    _job(kind="VESSEL_BATCH", subject_kind="VESSEL_PLAN")
    _job(status="CLAIMED", claim_token=uuid.uuid4())


def test_suggestion_constraints():
    create_default_blocks()
    job = _job()
    _suggestion()
    _suggestion(job=job)
    _suggestion(source="MIP", fallback_version=None, job=job)
    _suggestion(source="MANUAL", fallback_version=None)

    for values, constraint in [
        ({"fallback_version": None}, "optimization_suggestion_fallback_version"),
        (
            {"source": "MIP", "fallback_version": 1, "job": job},
            "optimization_suggestion_fallback_version",
        ),
        (
            {"source": "MIP", "fallback_version": None},
            "optimization_suggestion_job_by_source",
        ),
        (
            {"source": "MANUAL", "fallback_version": None, "job": job},
            "optimization_suggestion_job_by_source",
        ),
        (
            {"source": "AI", "fallback_version": None},
            "optimization_suggestion_source_valid",
        ),
        ({"tier": 0}, "optimization_suggestion_slot_range"),
    ]:
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            _suggestion(**values)


def test_suggestion_created_at_is_set_by_the_database():
    create_default_blocks()
    row = _suggestion()
    row.refresh_from_db()

    assert row.created_at is not None
    assert row.job_id is None
