"""Vòng worker (story 2.10 phần A, `mis/common/worker.py`) và lệnh `worker_tasks`.

Phủ ma trận I/O của spec: lấy việc đồng thời (`FOR UPDATE SKIP LOCKED`), lease hết hạn
lần 1/lần 2, handler thành công/từ chối/lỗi bất ngờ, `kind` chưa đăng ký, kết quả về sau
khi task bị xếp lại, dọn dữ liệu hết hạn, thread nhịp gia hạn lease, SIGTERM.

Handler `TEST_WORKER` chỉ đăng ký trong test; hành vi chọn theo `payload["mode"]`. Ca
nhiều luồng chạy thật trên PostgreSQL: `django_db(transaction=True)`, mỗi luồng một kết
nối, `connections.close_all()` trong `finally`.
"""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from datetime import timedelta
from io import StringIO
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError
from django.core.management import call_command
from django.db import OperationalError
from django.db import connection
from django.db import connections
from django.db import transaction
from django.utils import timezone

from mis.common import tasks
from mis.common import worker
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import in_transaction
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.models import IdempotencyRecord
from mis.common.models import WorkerHeartbeat
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus

User = get_user_model()

KIND = "TEST_WORKER"
WORKER = "w1@may:1"
OTHER = "w2@may:2"
USER = Actor(kind=ActorKind.USER, id=42, label="miko")

# Những gì handler thấy ở mỗi lần chạy (mode "record").
seen: list[dict[str, Any]] = []


@entrypoint
def create_user(username: str) -> None:
    User.objects.create(username=username, role=Role.GATE)


@entrypoint
def create_user_then_refuse(username: str) -> None:
    User.objects.create(username=username, role=Role.GATE)
    raise DomainError(ErrorCode.INVALID_TRANSITION, message="Không nhập được dòng 3.")


@entrypoint
def create_user_then_crash(username: str) -> None:
    User.objects.create(username=username, role=Role.GATE)
    msg = "bí mật trong traceback"
    raise RuntimeError(msg)


TASK_TABLE = BackgroundTask._meta.db_table  # noqa: SLF001
LEASE_LEFT_SQL = (
    "SELECT EXTRACT(EPOCH FROM lease_until - statement_timestamp()) "  # noqa: S608
    f"FROM {TASK_TABLE} WHERE id = %s"
)


def _lease_left_seconds(task_id: int) -> float:
    """Số giây lease còn lại của task, theo giờ CSDL."""
    with connection.cursor() as cursor:
        cursor.execute(LEASE_LEFT_SQL, [task_id])
        return float(cursor.fetchone()[0])


@tasks.register(KIND)
def handle(ctx: tasks.TaskContext) -> Any:  # noqa: C901, PLR0911 (một nhánh mỗi mode)
    mode = ctx.payload.get("mode", "ok")
    if mode == "ok":
        return {"echo": ctx.payload.get("value")}
    if mode == "record":
        seen.append(
            {
                "task_id": ctx.task_id,
                "actor": ctx.actor,
                "attempt": ctx.attempt,
                "in_transaction": in_transaction(),
            },
        )
        ctx.report_progress(1, 2)
        create_user(f"task-{ctx.task_id}")
        return {"ok": True}
    if mode == "refuse":
        create_user_then_refuse(f"task-{ctx.task_id}")
    if mode == "crash":
        create_user_then_crash(f"task-{ctx.task_id}")
    if mode == "not-a-dict":
        return ["khong", "phai", "dict"]
    if mode == "nan":
        return {"x": float("nan")}
    if mode == "requeued-meanwhile":
        # Trong lúc chạy, worker này mất task: worker khác đã nhận lại.
        BackgroundTask.objects.filter(pk=ctx.task_id).update(
            worker_id=OTHER,
            requeue_count=1,
        )
        return {"muon": True}
    if mode == "sleep":
        time.sleep(ctx.payload["seconds"])
        seen.append({"lease_left": _lease_left_seconds(ctx.task_id)})
        return {"slept": True}
    if mode == "kill-session":
        # Story 8.6 phần A: transaction vượt `transaction_timeout`, PostgreSQL ngắt cả
        # phiên của worker.
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('transaction_timeout', '100ms', false)")
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT pg_sleep(0.5)")
        return {"khong": "toi day"}
    if mode == "sigterm":
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.2)
        return {"xong": True}
    msg = f"mode lạ {mode}"
    raise AssertionError(msg)


@pytest.fixture(autouse=True)
def _clear_seen():
    seen.clear()


@entrypoint
def enqueue(payload: dict[str, Any], actor: Actor = USER) -> int:
    return tasks.enqueue(KIND, payload, actor)


def get(task_id: int) -> BackgroundTask:
    return BackgroundTask.objects.get(pk=task_id)


def claim_and_run(worker_id: str = WORKER) -> BackgroundTask:
    claimed = worker.claim_next(worker_id)
    assert claimed is not None
    worker.run_task(claimed, worker_id)
    return get(claimed.id)


def expire_lease(task_id: int) -> None:
    BackgroundTask.objects.filter(pk=task_id).update(
        lease_until=timezone.now() - timedelta(seconds=1),
    )


# ---------------------------------------------------------------------------
# Lấy việc.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_claim_takes_the_oldest_queued_task_and_marks_it_running():
    first = enqueue({"value": 1})
    enqueue({"value": 2})
    BackgroundTask.objects.filter(pk=first).update(
        created_at=timezone.now() - timedelta(minutes=1),
    )

    claimed = worker.claim_next(WORKER)

    assert claimed is not None
    assert claimed.id == first
    assert claimed.payload == {"value": 1}
    assert claimed.actor_id == USER.id
    assert claimed.requeue_count == 0
    task = get(first)
    assert task.status == TaskStatus.RUNNING
    assert task.worker_id == WORKER
    assert task.started_at is not None
    left = _lease_left_seconds(first)
    assert 55 < left <= 60  # noqa: PLR2004 (MIS_TASK_LEASE_SECONDS = 60)


@pytest.mark.django_db
def test_claim_returns_none_when_nothing_is_queued():
    task_id = enqueue({})
    BackgroundTask.objects.filter(pk=task_id).update(status=TaskStatus.SUCCEEDED)

    assert worker.claim_next(WORKER) is None


def _claim_in_threads(count: int) -> list[Any]:
    start = threading.Barrier(count)
    results: list[Any] = [None] * count

    def call(index: int) -> None:
        try:
            start.wait(timeout=10)
            results[index] = worker.claim_next(f"w{index}@may:{index}")
        except Exception as error:  # noqa: BLE001 (trả về để test kiểm)
            results[index] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=call, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "Luồng bị treo."
    return results


@pytest.mark.django_db(transaction=True)
def test_two_workers_one_task_exactly_one_claims_it():
    task_id = enqueue({})

    results = _claim_in_threads(2)

    claimed = [result for result in results if result is not None]
    assert len(claimed) == 1, results
    assert claimed[0].id == task_id
    assert get(task_id).status == TaskStatus.RUNNING


@pytest.mark.django_db(transaction=True)
def test_two_workers_two_tasks_each_claims_a_different_one():
    ids = {enqueue({"value": 1}), enqueue({"value": 2})}

    results = _claim_in_threads(2)

    assert all(isinstance(result, worker.ClaimedTask) for result in results), results
    assert {result.id for result in results} == ids
    assert {get(task_id).worker_id for task_id in ids} == {"w0@may:0", "w1@may:1"}


@pytest.mark.django_db(transaction=True)
def test_claim_skips_a_task_locked_by_another_worker_without_waiting():
    """Một worker đang giữa bước lấy việc (khóa dòng task cũ nhất, chưa commit): worker
    kia không chờ mà nhận task kế tiếp, hoặc không nhận gì khi chỉ có một task."""
    first = enqueue({"value": 1})
    locked = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        try:
            with transaction.atomic():
                BackgroundTask.objects.select_for_update().get(pk=first)
                locked.set()
                release.wait(timeout=10)
        finally:
            connections.close_all()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert locked.wait(timeout=10)
        started = time.monotonic()
        assert worker.claim_next(WORKER) is None
        second = enqueue({"value": 2})
        claimed = worker.claim_next(WORKER)
        assert time.monotonic() - started < 5  # noqa: PLR2004 (không chờ khóa)
        assert claimed is not None
        assert claimed.id == second
    finally:
        release.set()
        holder.join(timeout=10)
    assert get(first).status == TaskStatus.QUEUED


# ---------------------------------------------------------------------------
# Lease hết hạn.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_first_expired_lease_requeues_the_task():
    task_id = enqueue({})
    worker.claim_next(WORKER)
    BackgroundTask.objects.filter(pk=task_id).update(progress_done=3, progress_total=10)
    expire_lease(task_id)

    assert worker.reap_expired() == [(task_id, TaskStatus.QUEUED)]

    task = get(task_id)
    assert task.status == TaskStatus.QUEUED
    assert task.requeue_count == 1
    assert task.worker_id == ""
    assert task.lease_until is None
    assert task.error is None
    assert (task.progress_done, task.progress_total) == (0, None)


@pytest.mark.django_db
def test_second_expired_lease_fails_the_task():
    task_id = enqueue({})
    worker.claim_next(WORKER)
    expire_lease(task_id)
    worker.reap_expired()
    claimed = worker.claim_next(OTHER)
    assert claimed is not None
    assert claimed.requeue_count == 1
    expire_lease(task_id)

    assert worker.reap_expired() == [(task_id, TaskStatus.FAILED)]

    task = get(task_id)
    assert task.status == TaskStatus.FAILED
    assert task.requeue_count == 1
    assert task.error == {
        "code": "TASK_LEASE_EXPIRED",
        "message": ERROR_MESSAGES[ErrorCode.TASK_LEASE_EXPIRED],
    }
    assert task.finished_at is not None
    assert worker.claim_next(WORKER) is None


@pytest.mark.django_db
def test_live_lease_is_not_touched():
    task_id = enqueue({})
    worker.claim_next(WORKER)

    assert worker.reap_expired() == []
    assert get(task_id).status == TaskStatus.RUNNING


@pytest.mark.django_db
def test_requeued_task_runs_again_with_attempt_two():
    task_id = enqueue({"mode": "record"})
    worker.claim_next(WORKER)
    expire_lease(task_id)
    worker.reap_expired()

    task = claim_and_run(OTHER)

    assert task.status == TaskStatus.SUCCEEDED
    assert [entry["attempt"] for entry in seen] == [2]


# ---------------------------------------------------------------------------
# Chạy handler.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_successful_handler_stores_result():
    task_id = enqueue({"value": "tau"})

    task = claim_and_run()

    assert task.pk == task_id
    assert task.status == TaskStatus.SUCCEEDED
    assert task.result == {"echo": "tau"}
    assert task.error is None
    assert task.finished_at is not None
    assert task.lease_until is None


@pytest.mark.django_db
def test_handler_runs_outside_a_transaction_as_system_for_the_user():
    task_id = enqueue({"mode": "record"})

    task = claim_and_run()

    assert seen == [
        {
            "task_id": task_id,
            "actor": Actor(kind=ActorKind.SYSTEM, on_behalf_of=USER.id),
            "attempt": 1,
            "in_transaction": False,
        },
    ]
    assert (task.progress_done, task.progress_total) == (1, 2)
    assert User.objects.filter(username=f"task-{task_id}").exists()


@pytest.mark.django_db
def test_domain_error_fails_with_its_code_and_rolls_back_the_handler_writes():
    task_id = enqueue({"mode": "refuse"})

    task = claim_and_run()

    assert task.status == TaskStatus.FAILED
    assert task.error == {
        "code": "INVALID_TRANSITION",
        "message": "Không nhập được dòng 3.",
    }
    assert task.result is None
    assert task.finished_at is not None
    assert not User.objects.filter(username=f"task-{task_id}").exists()


@pytest.mark.django_db
def test_unexpected_error_fails_with_a_generic_message_and_logs_the_traceback(caplog):
    task_id = enqueue({"mode": "crash"})

    with caplog.at_level(logging.ERROR, logger="mis.common.worker"):
        task = claim_and_run()

    assert task.status == TaskStatus.FAILED
    assert task.error == {
        "code": "TASK_HANDLER_FAILED",
        "message": ERROR_MESSAGES[ErrorCode.TASK_HANDLER_FAILED],
    }
    assert "bí mật" not in str(task.error)
    assert not User.objects.filter(username=f"task-{task_id}").exists()
    records = [record for record in caplog.records if record.exc_info]
    assert records
    assert "bí mật trong traceback" in str(records[0].exc_info[1])


@pytest.mark.django_db
def test_failed_handler_is_not_retried():
    enqueue({"mode": "crash"})

    claim_and_run()

    assert worker.claim_next(WORKER) is None
    assert worker.reap_expired() == []


@pytest.mark.django_db
def test_result_that_is_not_a_dict_fails_the_task():
    enqueue({"mode": "not-a-dict"})

    task = claim_and_run()

    assert task.status == TaskStatus.FAILED
    assert task.error["code"] == "TASK_HANDLER_FAILED"


@pytest.mark.django_db
def test_nan_in_the_result_fails_the_task_instead_of_crashing_the_worker():
    enqueue({"mode": "nan"})

    task = claim_and_run()

    assert task.status == TaskStatus.FAILED
    assert task.error["code"] == "TASK_HANDLER_FAILED"
    assert task.result is None


@pytest.mark.django_db
def test_unknown_kind_fails_without_running_anything():
    task = BackgroundTask.objects.create(kind="TEST_WORKER_DA_GO", payload={})

    result = claim_and_run()

    assert result.pk == task.pk
    assert result.status == TaskStatus.FAILED
    assert result.error == {
        "code": "TASK_KIND_UNKNOWN",
        "message": ERROR_MESSAGES[ErrorCode.TASK_KIND_UNKNOWN],
    }


@pytest.mark.django_db
def test_late_result_after_requeue_does_not_overwrite(caplog):
    task_id = enqueue({"mode": "requeued-meanwhile"})
    claimed = worker.claim_next(WORKER)
    assert claimed is not None

    with caplog.at_level(logging.WARNING, logger="mis.common.worker"):
        written = worker.run_task(claimed, WORKER)

    assert written is False
    task = get(task_id)
    assert task.status == TaskStatus.RUNNING
    assert task.worker_id == OTHER
    assert task.result is None
    assert any("không còn là của" in record.getMessage() for record in caplog.records)


@pytest.mark.django_db
def test_late_result_of_the_same_worker_after_requeue_does_not_overwrite():
    """Worker treo, task bị xếp lại rồi chính worker này nhận lại: kết quả của lần nhận
    cũ vẫn không được ghi (lần nhận định danh bằng worker_id và requeue_count)."""
    task_id = enqueue({})
    old = worker.claim_next(WORKER)
    assert old is not None
    expire_lease(task_id)
    worker.reap_expired()
    assert worker.claim_next(WORKER) is not None

    assert worker.run_task(old, WORKER) is False
    assert get(task_id).status == TaskStatus.RUNNING


@pytest.mark.django_db
def test_run_task_inside_a_transaction_is_refused():
    enqueue({})
    claimed = worker.claim_next(WORKER)
    assert claimed is not None

    with transaction.atomic(), pytest.raises(AssertionError, match="ngoài transaction"):
        worker.run_task(claimed, WORKER)


# ---------------------------------------------------------------------------
# Heartbeat, gia hạn lease, dọn dữ liệu.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_beat_writes_one_row_per_instance_and_renews_the_running_lease():
    task_id = enqueue({})
    worker.claim_next(WORKER)
    BackgroundTask.objects.filter(pk=task_id).update(
        lease_until=timezone.now() + timedelta(seconds=5),
    )

    worker.beat("worker-tasks", WORKER)
    worker.beat("worker-tasks", WORKER)

    heartbeat = WorkerHeartbeat.objects.get()
    assert heartbeat.instance == WORKER
    assert heartbeat.name == "worker-tasks"
    assert timezone.now() - heartbeat.beat_at < timedelta(seconds=5)
    assert _lease_left_seconds(task_id) > 55  # noqa: PLR2004


@pytest.mark.django_db
def test_beat_does_not_renew_tasks_of_other_workers():
    task_id = enqueue({})
    worker.claim_next(OTHER)
    BackgroundTask.objects.filter(pk=task_id).update(
        lease_until=timezone.now() + timedelta(seconds=5),
    )

    worker.beat("worker-tasks", WORKER)

    assert _lease_left_seconds(task_id) < 6  # noqa: PLR2004


def make_record(key: int, age: timedelta) -> None:
    IdempotencyRecord.objects.create(
        user_id=1,
        route=f"lock_account/{key}",
        key=f"00000000-0000-0000-0000-{key:012d}",
        request_hash="h",
        response_status=200,
        response_body={"ho_ten": "Nguyễn Thanh Trúc"},
    )
    IdempotencyRecord.objects.filter(route=f"lock_account/{key}").update(
        created_at=timezone.now() - age,
    )


@pytest.mark.django_db
def test_purge_deletes_idempotency_records_older_than_24_hours():
    make_record(1, timedelta(hours=25))
    make_record(2, timedelta(hours=23))
    WorkerHeartbeat.objects.create(
        instance="cu@may:1",
        name="worker-tasks",
        beat_at=timezone.now() - timedelta(days=2),
    )
    WorkerHeartbeat.objects.create(
        instance="moi@may:2",
        name="worker-tasks",
        beat_at=timezone.now() - timedelta(hours=1),
    )

    purged = worker.purge_expired()

    assert (purged.idempotency_records, purged.heartbeats) == (1, 1)
    assert list(IdempotencyRecord.objects.values_list("route", flat=True)) == [
        "lock_account/2",
    ]
    assert list(WorkerHeartbeat.objects.values_list("instance", flat=True)) == [
        "moi@may:2",
    ]


@pytest.mark.django_db(transaction=True)
def test_pulse_renews_the_lease_while_a_long_handler_runs(settings):
    """Handler chạy lâu hơn lease: thread nhịp gia hạn nên task không hết lease."""
    settings.MIS_TASK_LEASE_SECONDS = 1
    settings.MIS_WORKER_HEARTBEAT_SECONDS = 0.2
    settings.MIS_WORKER_STALE_SECONDS = 1
    task_id = enqueue({"mode": "sleep", "seconds": 2})

    processed = worker.run("worker-test", once=True)

    assert processed == 1
    assert seen[0]["lease_left"] > 0
    assert get(task_id).status == TaskStatus.SUCCEEDED
    assert WorkerHeartbeat.objects.filter(name="worker-test").exists()


@pytest.mark.django_db
def test_run_refuses_inconsistent_settings(settings):
    settings.MIS_TASK_LEASE_SECONDS = 5
    settings.MIS_WORKER_HEARTBEAT_SECONDS = 10

    with pytest.raises(ImproperlyConfigured, match="MIS_TASK_LEASE_SECONDS"):
        worker.run(once=True)


def test_instance_name_differs_per_run_even_with_the_same_host_and_pid():
    first = worker.instance_name("worker-tasks")
    second = worker.instance_name("worker-tasks")

    assert first != second
    assert first.rsplit(":", 1)[0] == second.rsplit(":", 1)[0]
    assert first.startswith("worker-tasks@")


@pytest.mark.django_db
def test_restarted_process_does_not_renew_the_dead_process_lease():
    """Container khởi động lại: cùng tên, máy, PID 1, khác token. Nhịp của tiến trình
    mới không gia hạn task mồ côi của tiến trình cũ; task được xếp lại khi lease qua."""
    dead = worker.instance_name("worker-tasks", token="cu000000")  # noqa: S106
    alive = worker.instance_name("worker-tasks", token="moi00000")  # noqa: S106
    task_id = enqueue({})
    worker.claim_next(dead)
    expire_lease(task_id)

    worker.beat("worker-tasks", alive)

    assert _lease_left_seconds(task_id) < 0
    assert worker.reap_expired() == [(task_id, TaskStatus.QUEUED)]
    assert get(task_id).requeue_count == 1


def test_pulse_survives_a_failing_beat():
    calls: list[int] = []
    again = threading.Event()

    def flaky() -> None:
        calls.append(1)
        if len(calls) == 1:
            msg = "CSDL tạm mất kết nối"
            raise RuntimeError(msg)
        again.set()

    pulse = worker.Pulse(0.05, flaky)
    pulse.start()
    try:
        assert again.wait(timeout=5)
        assert len(calls) >= 2  # noqa: PLR2004
        assert pulse.is_alive()
    finally:
        pulse.stop()
        pulse.join(timeout=5)
    assert not pulse.is_alive()


@pytest.mark.django_db(transaction=True)
def test_run_purges_again_every_purge_interval(settings):
    settings.MIS_PURGE_INTERVAL_SECONDS = 0.3
    settings.MIS_TASK_POLL_SECONDS = 0.05
    flag = worker.StopFlag()
    make_record(1, timedelta(hours=1))
    started = threading.Event()
    original = worker.purge_expired

    def watched_purge() -> worker.Purged:
        purged = original()
        started.set()
        return purged

    def age_after_first_purge() -> None:
        try:
            assert started.wait(timeout=5)
            IdempotencyRecord.objects.update(
                created_at=timezone.now() - timedelta(hours=25),
            )
            threading.Timer(1.5, flag.set).start()
        finally:
            connections.close_all()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(worker, "purge_expired", watched_purge)
        helper = threading.Thread(target=age_after_first_purge)
        helper.start()
        # Chốt an toàn: vòng không dừng được thì test fail thay vì treo.
        safety = threading.Timer(10, flag.set)
        safety.start()
        worker.run("worker-purge", stop=flag)
        safety.cancel()
        helper.join(timeout=5)

    assert flag.is_set()
    assert not IdempotencyRecord.objects.exists()


def test_stop_flag_wait_returns_early_once_set():
    flag = worker.StopFlag()
    threading.Timer(0.1, flag.set).start()

    started = time.monotonic()
    assert flag.wait(5) is True
    assert time.monotonic() - started < 2  # noqa: PLR2004
    assert worker.StopFlag().wait(0.05) is False


# ---------------------------------------------------------------------------
# Kết nối hỏng (story 8.6 phần A: `transaction_timeout` ngắt cả phiên).
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_worker_survives_a_session_killed_by_the_transaction_timeout():
    killed = enqueue({"mode": "kill-session"})
    after = enqueue({"value": 7})
    try:
        processed = worker.run("worker-kill", once=True)
    finally:
        connections.close_all()

    assert processed == 2  # noqa: PLR2004
    assert get(killed).status == TaskStatus.FAILED
    assert (get(killed).error or {})["code"] == ErrorCode.TASK_HANDLER_FAILED
    assert get(after).status == TaskStatus.SUCCEEDED
    assert get(after).result == {"echo": 7}


@pytest.mark.django_db(transaction=True)
def test_worker_drops_a_connection_broken_after_a_task_and_goes_on(
    settings,
    monkeypatch,
):
    """Phiên chết giữa hai task (Django chưa biết): bước đầu vòng sau lỗi CSDL, vòng bỏ
    kết nối rồi thử lại thay vì dừng tiến trình."""
    settings.MIS_TASK_POLL_SECONDS = 0.01
    first = enqueue({"value": 1})
    second = enqueue({"value": 2})
    real_run_task = worker.run_task
    calls: list[int] = []

    def run_task_then_break(claimed, worker_id):
        result = real_run_task(claimed, worker_id)
        if not calls:
            connection.connection.close()  # psycopg: đóng thẳng, Django không hay
        calls.append(claimed.id)
        return result

    monkeypatch.setattr(worker, "run_task", run_task_then_break)
    try:
        processed = worker.run("worker-broken", once=True)
    finally:
        connections.close_all()

    assert processed == 2  # noqa: PLR2004
    assert calls == [first, second]
    assert get(second).status == TaskStatus.SUCCEEDED


@pytest.mark.django_db
def test_worker_retries_after_a_database_error_while_claiming(settings, monkeypatch):
    settings.MIS_TASK_POLL_SECONDS = 0.01
    task_id = enqueue({"value": 3})
    real_claim = worker.claim_next
    failures: list[str] = []

    def claim_failing_once(worker_id):
        if not failures:
            failures.append(worker_id)
            msg = "mất kết nối"
            raise OperationalError(msg)
        return real_claim(worker_id)

    monkeypatch.setattr(worker, "claim_next", claim_failing_once)
    processed = worker.run("worker-claim", once=True)

    assert processed == 1
    assert len(failures) == 1
    assert get(task_id).status == TaskStatus.SUCCEEDED


@pytest.mark.django_db
def test_finish_is_retried_once_after_a_database_error(monkeypatch):
    task_id = enqueue({"value": 4})
    real_finish = worker._finish  # noqa: SLF001
    failures: list[tuple[Any, ...]] = []

    def finish_failing_once(*args):
        if not failures:
            failures.append(args)
            msg = "mất kết nối"
            raise OperationalError(msg)
        return real_finish(*args)

    monkeypatch.setattr(worker, "_finish", finish_failing_once)

    assert claim_and_run().status == TaskStatus.SUCCEEDED
    assert len(failures) == 1
    assert get(task_id).result == {"echo": 4}


@pytest.mark.django_db
def test_finish_failing_twice_drops_the_result(monkeypatch):
    task_id = enqueue({"value": 5})

    def finish_failing(*_args):
        msg = "mất kết nối"
        raise OperationalError(msg)

    monkeypatch.setattr(worker, "_finish", finish_failing)
    claimed = worker.claim_next(WORKER)
    assert claimed is not None

    assert worker.run_task(claimed, WORKER) is False
    assert get(task_id).status == TaskStatus.RUNNING


# ---------------------------------------------------------------------------
# Lệnh `manage.py worker_tasks`.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_command_once_runs_queued_tasks_then_exits():
    ids = [enqueue({"value": 1}), enqueue({"value": 2})]
    make_record(1, timedelta(hours=25))
    out = StringIO()

    call_command("worker_tasks", "--once", "--name", "worker-thu", stdout=out)

    assert [get(task_id).status for task_id in ids] == [TaskStatus.SUCCEEDED] * 2
    assert "hết việc" in out.getvalue()
    assert "đã chạy 2 task" in out.getvalue()
    heartbeat = WorkerHeartbeat.objects.get()
    assert heartbeat.name == "worker-thu"
    assert heartbeat.instance.startswith("worker-thu@")
    assert not IdempotencyRecord.objects.exists()


@pytest.mark.django_db
def test_command_once_reaps_expired_leases_before_claiming():
    task_id = enqueue({"value": "lai"})
    worker.claim_next(OTHER)
    expire_lease(task_id)

    call_command("worker_tasks", "--once", stdout=StringIO())

    task = get(task_id)
    assert task.status == TaskStatus.SUCCEEDED
    assert task.requeue_count == 1


@pytest.mark.django_db
def test_sigterm_finishes_the_running_task_then_stops():
    """SIGTERM giữa task: task chạy xong (SUCCEEDED), task kế tiếp không được nhận, lệnh
    trả về bình thường (mã thoát 0)."""
    running = enqueue({"mode": "sigterm"})
    BackgroundTask.objects.filter(pk=running).update(
        created_at=timezone.now() - timedelta(minutes=1),
    )
    waiting = enqueue({"value": "sau"})
    out = StringIO()
    before = signal.getsignal(signal.SIGTERM)

    call_command("worker_tasks", "--once", stdout=out)

    assert get(running).status == TaskStatus.SUCCEEDED
    assert get(running).result == {"xong": True}
    assert get(waiting).status == TaskStatus.QUEUED
    assert "nhận tín hiệu dừng" in out.getvalue()
    assert signal.getsignal(signal.SIGTERM) == before


@pytest.mark.django_db
def test_command_rejects_blank_name():
    with pytest.raises(CommandError, match="--name"):
        call_command("worker_tasks", "--once", "--name", " ")


@pytest.mark.django_db
def test_command_reports_inconsistent_settings(settings):
    settings.MIS_WORKER_STALE_SECONDS = 5

    with pytest.raises(CommandError, match="MIS_WORKER_STALE_SECONDS"):
        call_command("worker_tasks", "--once")
