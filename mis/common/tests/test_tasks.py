"""Hàng việc nền (story 2.10 phần A): luật thuần của `rules/tasks.py` và API cho module
chủ (`mis/common/tasks.py`: `register`, `enqueue`, `TaskContext.report_progress`).

Vòng worker (lấy việc, lease, chạy handler, dọn) ở `test_worker.py`.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.conf import settings
from django.db import transaction

from mis.common import tasks
from mis.common.actors import SYSTEM
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.models import TASK_QUEUED
from mis.common.models import TASK_STATUSES
from mis.common.models import BackgroundTask
from mis.common.rules import tasks as rules
from mis.common.rules.tasks import TaskStatus

# Handler chỉ đăng ký trong test (không module chủ nào có loại này).
KIND = "TEST_TASKS_ECHO"


@tasks.register(KIND)
def echo(ctx: tasks.TaskContext) -> dict[str, Any]:
    return {"payload": ctx.payload}


USER = Actor(kind=ActorKind.USER, id=42, label="miko")


@entrypoint
def enqueue_echo(actor: Actor, payload: dict[str, Any]) -> int:
    return tasks.enqueue(KIND, payload, actor)


# ---------------------------------------------------------------------------
# Luật thuần.
# ---------------------------------------------------------------------------


def test_model_statuses_match_rules():
    assert tuple(TaskStatus) == TASK_STATUSES
    assert TASK_QUEUED == TaskStatus.QUEUED


@pytest.mark.parametrize(
    ("requeue_count", "outcome"),
    [(0, TaskStatus.QUEUED), (1, TaskStatus.FAILED), (5, TaskStatus.FAILED)],
)
def test_expired_lease_requeues_once_then_fails(requeue_count, outcome):
    assert rules.expired_lease_outcome(requeue_count) is outcome


def test_expired_lease_outcome_rejects_negative_count():
    with pytest.raises(ValueError, match="requeue_count"):
        rules.expired_lease_outcome(-1)


def test_attempt_counts_from_one():
    assert rules.attempt(0) == 1
    assert rules.attempt(1) == 2  # noqa: PLR2004


@pytest.mark.parametrize(
    ("age", "stale"),
    [(None, True), (0.0, False), (5.0, False), (60.0, False), (60.1, True)],
)
def test_worker_is_stale_without_heartbeat_or_past_threshold(age, stale):
    assert rules.is_stale(age, 60) is stale


def timing(**overrides: float) -> list[str]:
    values: dict[str, Any] = {
        "lease_seconds": 60,
        "heartbeat_seconds": 10,
        "stale_seconds": 60,
        "poll_seconds": 1,
        "purge_interval_seconds": 3600,
    }
    values.update(overrides)
    return rules.timing_problems(**values)


def test_default_timing_settings_are_consistent():
    assert (
        rules.timing_problems(
            lease_seconds=settings.MIS_TASK_LEASE_SECONDS,
            heartbeat_seconds=settings.MIS_WORKER_HEARTBEAT_SECONDS,
            stale_seconds=settings.MIS_WORKER_STALE_SECONDS,
            poll_seconds=settings.MIS_TASK_POLL_SECONDS,
            purge_interval_seconds=settings.MIS_PURGE_INTERVAL_SECONDS,
        )
        == []
    )
    assert settings.MIS_EXPECTED_WORKERS == ("worker-tasks", "worker-realtime")


def test_timing_requires_positive_values():
    problems = timing(poll_seconds=0, lease_seconds=-1)

    assert len(problems) == 2  # noqa: PLR2004
    assert any("MIS_TASK_POLL_SECONDS" in problem for problem in problems)
    assert any("MIS_TASK_LEASE_SECONDS" in problem for problem in problems)


def test_timing_requires_lease_and_stale_to_cover_two_heartbeats():
    assert timing(lease_seconds=20, stale_seconds=20) == []

    problems = timing(lease_seconds=19, stale_seconds=19)

    assert len(problems) == 2  # noqa: PLR2004
    assert "MIS_TASK_LEASE_SECONDS (19)" in problems[0]
    assert "MIS_WORKER_STALE_SECONDS (19)" in problems[1]


# ---------------------------------------------------------------------------
# register
# ---------------------------------------------------------------------------


def test_register_returns_the_handler_and_makes_it_findable():
    assert tasks.handler_for(KIND) is echo
    assert tasks.handler_for("TEST_TASKS_KHONG_CO") is None


def test_registering_the_same_handler_twice_is_harmless():
    assert tasks.register(KIND)(echo) is echo


def test_registering_another_handler_for_a_kind_is_an_error():
    def other(ctx: tasks.TaskContext) -> dict[str, Any]:
        return {}

    with pytest.raises(ValueError, match=KIND):
        tasks.register(KIND)(other)
    assert tasks.handler_for(KIND) is echo


@pytest.mark.parametrize(
    "kind",
    ["", " IMPORT", "IMPORT ", "IMPORT TAU", "IMPORT	TAU", "X" * 65],
)
def test_register_rejects_blank_or_padded_kind(kind):
    with pytest.raises(ValueError, match="Loại việc nền"):
        tasks.register(kind)


# ---------------------------------------------------------------------------
# enqueue
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_enqueue_creates_a_queued_task_for_the_user():
    task_id = enqueue_echo(USER, {"file": "tau.xlsx"})

    task = BackgroundTask.objects.get(pk=task_id)
    assert task.kind == KIND
    assert task.status == TaskStatus.QUEUED
    assert task.payload == {"file": "tau.xlsx"}
    assert task.actor_id == USER.id
    assert task.requeue_count == 0
    assert task.worker_id == ""
    assert task.lease_until is None
    assert task.created_at is not None
    assert task.started_at is None
    assert task.finished_at is None


@pytest.mark.django_db
def test_enqueue_by_system_keeps_the_user_it_acts_for():
    on_behalf = Actor(kind=ActorKind.SYSTEM, on_behalf_of=7)

    assert BackgroundTask.objects.get(pk=enqueue_echo(on_behalf, {})).actor_id == 7  # noqa: PLR2004
    assert BackgroundTask.objects.get(pk=enqueue_echo(SYSTEM, {})).actor_id is None


@pytest.mark.django_db
def test_enqueue_outside_a_transaction_is_refused():
    with pytest.raises(AssertionError, match="transaction"):
        tasks.enqueue(KIND, {}, USER)
    assert not BackgroundTask.objects.exists()


@pytest.mark.django_db
def test_enqueue_of_an_unregistered_kind_is_refused():
    @entrypoint
    def enqueue_unknown() -> int:
        return tasks.enqueue("TEST_TASKS_KHONG_CO", {}, USER)

    with pytest.raises(ValueError, match="chưa có handler"):
        enqueue_unknown()
    assert not BackgroundTask.objects.exists()


@pytest.mark.django_db
def test_task_is_rolled_back_with_the_business_change():
    """Task commit cùng thay đổi nghiệp vụ: thao tác bị từ chối thì không còn task."""

    @entrypoint
    def enqueue_then_fail() -> None:
        tasks.enqueue(KIND, {}, USER)
        msg = "nghiệp vụ lỗi"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError):
        enqueue_then_fail()
    assert not BackgroundTask.objects.exists()


# ---------------------------------------------------------------------------
# report_progress
# ---------------------------------------------------------------------------


def running_context(worker_id: str = "w@may:1") -> tasks.TaskContext:
    task = BackgroundTask.objects.create(
        kind=KIND,
        status=TaskStatus.RUNNING,
        worker_id=worker_id,
    )
    return tasks.TaskContext(
        task_id=task.pk,
        payload={},
        actor=tasks.system_actor_for(USER.id),
        attempt=1,
        _worker_id=worker_id,
        _requeue_count=0,
    )


@pytest.mark.django_db
def test_report_progress_writes_done_and_total():
    ctx = running_context()

    ctx.report_progress(3, 10)

    task = BackgroundTask.objects.get(pk=ctx.task_id)
    assert (task.progress_done, task.progress_total) == (3, 10)


@pytest.mark.django_db
def test_report_progress_inside_a_transaction_is_refused():
    ctx = running_context()

    with transaction.atomic(), pytest.raises(AssertionError, match="ngoài transaction"):
        ctx.report_progress(1, 2)


@pytest.mark.django_db
@pytest.mark.parametrize(("done", "total"), [(-1, None), (3, 2), (0, -1)])
def test_report_progress_rejects_impossible_values(done, total):
    with pytest.raises(ValueError, match="Tiến độ"):
        running_context().report_progress(done, total)


@pytest.mark.django_db
def test_report_progress_of_a_task_taken_by_another_worker_is_ignored():
    ctx = running_context()
    BackgroundTask.objects.filter(pk=ctx.task_id).update(worker_id="khac@may:2")

    ctx.report_progress(5, 10)

    task = BackgroundTask.objects.get(pk=ctx.task_id)
    assert (task.progress_done, task.progress_total) == (0, None)


def test_handler_actor_is_system_acting_for_the_user():
    assert tasks.system_actor_for(42) == Actor(kind=ActorKind.SYSTEM, on_behalf_of=42)
