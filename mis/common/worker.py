"""Vòng của tiến trình `worker-tasks` (AD-12, story 2.10 phần A).

Lệnh `manage.py worker_tasks` gọi `run()`. Mỗi vòng:
1. dọn dữ liệu hết hạn nếu đã tới hạn (`purge_expired`: lúc khởi động và mỗi
   `MIS_PURGE_INTERVAL_SECONDS`), gồm việc dọn module khác đăng ký qua
   `common.purges` (vd. ảnh gate chưa xác nhận quá hạn, story 5.3 phần A);
2. xử lý task `RUNNING` hết lease (`reap_expired`): lần đầu xếp lại, lần sau `FAILED`;
3. lấy task `QUEUED` cũ nhất (`claim_next`): transaction ngắn, `FOR UPDATE SKIP LOCKED`,
   đặt `RUNNING`, `lease_until`, `worker_id`, rồi commit (không giữ khóa dòng khi chạy);
4. chạy handler ngoài transaction (`run_task`), rồi ghi kết quả hoặc lỗi trong
   transaction mới, chỉ khi task vẫn `RUNNING` của đúng lần nhận này.

Song song, thread nhịp (`Pulse`) mỗi `MIS_WORKER_HEARTBEAT_SECONDS` ghi heartbeat và gia
hạn lease của task đang chạy (`beat`), nên lease chỉ hết khi tiến trình chết hoặc treo.

Mọi mốc thời gian so với lease dùng giờ câu lệnh của CSDL (`mis_statement_now()`, đồng
hồ hệ thống AD-10, `mis/common/clock.py`), không dùng đồng hồ của máy chạy worker.
Mỗi bước ghi là một vỏ `@entrypoint` (worker là một lớp gọi như `api`).

Kết nối hỏng (story 8.6 phần A: `transaction_timeout` ngắt cả phiên; CSDL khởi động
lại): trước và sau mỗi task vòng bỏ kết nối không dùng được (`_refresh_connection`).
Lỗi CSDL ở bước dọn, `reap_expired`, `claim_next` thì vòng bỏ kết nối, chờ
`MIS_TASK_POLL_SECONDS` rồi thử lại; ghi kết quả (`_finish`) lỗi thì bỏ kết nối và thử
lại một lần, vẫn lỗi thì bỏ kết quả (task được xếp lại khi lease hết).
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import storages
from django.db import DatabaseError
from django.db import connection
from django.db import models
from django.db import transaction

from mis.common import purges
from mis.common import tasks
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import in_transaction
from mis.common.entrypoint import require_transaction
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.models import IdempotencyRecord
from mis.common.models import WorkerHeartbeat
from mis.common.rules import tasks as rules
from mis.common.rules.idempotency import RECORD_TTL
from mis.common.rules.tasks import TaskStatus

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

DEFAULT_NAME = "worker-tasks"
# Tên việc dọn file kết quả của việc nền trong `common.purges` (story 5.10 phần A).
TASK_FILE_PURGE = "background_task_files"
PRIVATE_STORAGE = "private"
# Mỗi lần dọn file kết quả xét tối đa chừng này task; phần còn lại để lần sau.
TASK_FILE_PURGE_BATCH = 500


def _db_now() -> models.Func:
    """Giờ câu lệnh của CSDL theo đồng hồ hệ thống (`mis_statement_now()`)."""
    return models.Func(
        function="mis_statement_now",
        output_field=models.DateTimeField(),
    )


def _db_now_plus(delta: timedelta) -> models.Expression:
    """Giờ câu lệnh của CSDL (`_db_now()`) cộng `delta` (âm thì trừ)."""
    return models.ExpressionWrapper(
        _db_now() + models.Value(delta),
        output_field=models.DateTimeField(),
    )


def _lease() -> timedelta:
    return timedelta(seconds=settings.MIS_TASK_LEASE_SECONDS)


def instance_name(name: str, token: str | None = None) -> str:
    """Tên một tiến trình worker: `{tên}@{máy}:{pid}:{token}`.

    `token` ngẫu nhiên, sinh một lần mỗi lần `run()`: trong container worker luôn là PID
    1 và tên máy giữ nguyên qua `restart: unless-stopped`, nên thiếu token thì tiến
    trình mới trùng tên với tiến trình vừa chết và `beat()` của nó gia hạn mãi lease
    của task mồ côi (task không bao giờ được xếp lại).
    """
    token = token or uuid4().hex[:8]
    return f"{name}@{socket.gethostname()}:{os.getpid()}:{token}"


def check_settings() -> None:
    """Dừng worker khi các setting thời gian mâu thuẫn nhau
    (`rules.timing_problems`)."""
    problems = rules.timing_problems(
        lease_seconds=settings.MIS_TASK_LEASE_SECONDS,
        heartbeat_seconds=settings.MIS_WORKER_HEARTBEAT_SECONDS,
        stale_seconds=settings.MIS_WORKER_STALE_SECONDS,
        poll_seconds=settings.MIS_TASK_POLL_SECONDS,
        purge_interval_seconds=settings.MIS_PURGE_INTERVAL_SECONDS,
    )
    if problems:
        raise ImproperlyConfigured(" ".join(problems))


# ------------------------------------------------------------------------------------
# Các bước ghi, mỗi bước một transaction ngắn.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ClaimedTask:
    """Task một worker vừa nhận. `requeue_count` cùng `worker_id` định danh lần nhận
    này: task bị xếp lại rồi nhận lại (kể cả bởi chính worker này) là lần nhận khác."""

    id: int
    kind: str
    payload: dict[str, Any]
    actor_id: int | None
    requeue_count: int


@entrypoint
def claim_next(worker_id: str) -> ClaimedTask | None:
    """Nhận task `QUEUED` cũ nhất mà không worker nào đang khóa; None khi hết việc.

    `FOR UPDATE SKIP LOCKED`: hai worker cùng lấy thì mỗi worker nhận một task khác
    nhau, không ai chờ ai. Commit ngay khi đặt `RUNNING`.
    """
    task = (
        BackgroundTask.objects.select_for_update(skip_locked=True)
        .filter(status=TaskStatus.QUEUED)
        .order_by("created_at", "id")
        .first()
    )
    if task is None:
        return None
    BackgroundTask.objects.filter(pk=task.pk).update(
        status=TaskStatus.RUNNING,
        worker_id=worker_id,
        lease_until=_db_now_plus(_lease()),
        started_at=_db_now(),
    )
    return ClaimedTask(
        id=task.pk,
        kind=task.kind,
        payload=task.payload,
        actor_id=task.actor_id,
        requeue_count=task.requeue_count,
    )


@entrypoint
def reap_expired() -> list[tuple[int, TaskStatus]]:
    """Xử lý mọi task `RUNNING` có `lease_until` đã qua theo giờ CSDL; trả (id, trạng
    thái mới) của từng task. Lần đầu: `QUEUED`, `requeue_count` + 1. Lần sau: `FAILED`
    `TASK_LEASE_EXPIRED`. Task đang bị worker khác khóa thì để vòng sau."""
    expired = list(
        BackgroundTask.objects.select_for_update(skip_locked=True)
        .filter(status=TaskStatus.RUNNING, lease_until__lt=_db_now())
        .order_by("id"),
    )
    outcomes = []
    for task in expired:
        outcome = rules.expired_lease_outcome(task.requeue_count)
        if outcome is TaskStatus.QUEUED:
            BackgroundTask.objects.filter(pk=task.pk).update(
                status=TaskStatus.QUEUED,
                requeue_count=models.F("requeue_count") + 1,
                worker_id="",
                lease_until=None,
                started_at=None,
                # Lần chạy sau báo tiến độ lại từ đầu.
                progress_done=0,
                progress_total=None,
            )
            logger.warning(
                "Task %s (%s) của %s hết lease: xếp lại lần %s.",
                task.pk,
                task.kind,
                task.worker_id,
                task.requeue_count + 1,
            )
        else:
            BackgroundTask.objects.filter(pk=task.pk).update(
                status=TaskStatus.FAILED,
                error=_error(ErrorCode.TASK_LEASE_EXPIRED),
                worker_id="",
                lease_until=None,
                finished_at=_db_now(),
            )
            logger.error(
                "Task %s (%s) của %s hết lease lần thứ %s: FAILED.",
                task.pk,
                task.kind,
                task.worker_id,
                task.requeue_count + 1,
            )
        outcomes.append((task.pk, outcome))
    return outcomes


@entrypoint
def _finish(claimed: ClaimedTask, worker_id: str, fields: dict[str, Any]) -> bool:
    """Ghi kết quả của lần nhận `claimed`; chỉ khi task vẫn `RUNNING` của đúng lần nhận
    đó. Task đã bị xếp lại (worker khác giữ, hoặc đã FAILED) thì không ghi đè."""
    updated = BackgroundTask.objects.filter(
        pk=claimed.id,
        status=TaskStatus.RUNNING,
        worker_id=worker_id,
        requeue_count=claimed.requeue_count,
    ).update(lease_until=None, finished_at=_db_now(), **fields)
    if not updated:
        logger.warning(
            "Task %s (%s) không còn là của %s (lần nhận %s): bỏ kết quả %s.",
            claimed.id,
            claimed.kind,
            worker_id,
            rules.attempt(claimed.requeue_count),
            fields.get("status"),
        )
    return updated == 1


@entrypoint
def beat(name: str, instance: str) -> None:
    """Ghi heartbeat của tiến trình `instance` và gia hạn lease của task nó đang
    chạy."""
    table = connection.ops.quote_name(WorkerHeartbeat._meta.db_table)  # noqa: SLF001
    sql = (
        f"INSERT INTO {table} (instance, name, beat_at) "  # noqa: S608
        "VALUES (%s, %s, mis_statement_now()) "
        "ON CONFLICT (instance) DO UPDATE "
        "SET name = EXCLUDED.name, beat_at = EXCLUDED.beat_at"
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [instance, name])
    BackgroundTask.objects.filter(
        status=TaskStatus.RUNNING,
        worker_id=instance,
    ).update(lease_until=_db_now_plus(_lease()))


@dataclass(frozen=True, slots=True)
class Purged:
    idempotency_records: int
    heartbeats: int
    # Việc dọn module khác đăng ký qua `common.purges` (story 5.3 phần A, vd.
    # "gate_photos": ảnh gate chưa xác nhận quá hạn): tên -> số dòng đã dọn. Dọn là
    # xóa dòng, hoặc xóa dữ liệu trong dòng (lượt xe, task có file).
    registered: dict[str, int] = field(default_factory=dict)


@entrypoint
def purge_expired() -> Purged:
    """Xóa IdempotencyRecord có `created_at` cũ hơn `RECORD_TTL` (24 giờ, NFR-17: bản
    sao phản hồi có dữ liệu cá nhân), heartbeat cũ hơn `HEARTBEAT_RETENTION`, rồi chạy
    các việc dọn đã đăng ký (`common.purges`) trong cùng transaction."""
    records, _ = IdempotencyRecord.objects.filter(
        created_at__lt=_db_now_plus(-RECORD_TTL),
    ).delete()
    heartbeats, _ = WorkerHeartbeat.objects.filter(
        beat_at__lt=_db_now_plus(-rules.HEARTBEAT_RETENTION),
    ).delete()
    return Purged(
        idempotency_records=records,
        heartbeats=heartbeats,
        registered=purges.run_registered(),
    )


def _remove_task_file(name: str) -> None:
    """Xóa một file kết quả task trong kho riêng; file không còn thì thôi. Lỗi chỉ ghi
    log (không kèm tên file), không ném: commit đã xong."""
    try:
        storages[PRIVATE_STORAGE].delete(name)
    except OSError:
        logger.exception("Không xóa được một file kết quả việc nền trong kho riêng.")


def task_file_retention_days() -> int:
    """`MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` đã kiểm. Không phải số nguyên ≥ 1 (0
    hay số âm sẽ xóa mọi file kết quả ở lần dọn sau): `ImproperlyConfigured`, không dọn
    gì."""
    days = settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        msg = (
            "MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS phải là số nguyên ≥ 1 (ngày), "
            f"đang là {days!r}."
        )
        raise ImproperlyConfigured(msg)
    return days


def purge_task_files() -> int:
    """Dọn file kết quả của việc nền đã kết thúc (`finished_at`) quá
    `MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` ngày (theo giờ CSDL) mà `result["file"]`
    còn tên file dưới `task-files/` (quy ước ở `BackgroundTask`): file xóa sau commit,
    `result["file"]` None, `result["file_purged"]` True. Trả số task đã dọn.

    Tên không bắt đầu bằng `task-files/` thì không đụng tới. Tên bắt đầu bằng
    `task-files/` mà không hợp lệ (vd. có đoạn `..`, trỏ ra ngoài thư mục) thì vẫn đặt
    `file` None, `file_purged` True nhưng không xóa file nào, và ghi cảnh báo chỉ kèm id
    task (không kèm tên file). Mỗi lần tối đa `TASK_FILE_PURGE_BATCH` task, cũ nhất
    trước. Bỏ qua dòng đang bị khóa (`SKIP LOCKED`): lần dọn sau xét lại. Setting không
    phải số nguyên ≥ 1: `ImproperlyConfigured` (`task_file_retention_days`). Hàm lõi:
    chạy trong `purge_expired` (đăng ký ở `CommonConfig.ready()` qua `common.purges`).
    """
    require_transaction()
    retention = timedelta(days=task_file_retention_days())
    expired = list(
        BackgroundTask.objects.select_for_update(skip_locked=True)
        .filter(
            finished_at__lt=_db_now_plus(-retention),
            **{f"result__{rules.TASK_FILE_KEY}__startswith": rules.TASK_FILE_PREFIX},
        )
        .order_by("finished_at", "pk")
        .values_list("pk", "result")[:TASK_FILE_PURGE_BATCH],
    )
    purged = 0
    for pk, result in expired:
        if not isinstance(result, dict):
            continue
        name = result.get(rules.TASK_FILE_KEY)
        BackgroundTask.objects.filter(pk=pk).update(
            result=rules.purged_task_result(result),
        )
        if isinstance(name, str) and rules.is_task_file(name):
            transaction.on_commit(partial(_remove_task_file, name), robust=True)
        else:
            logger.warning(
                "Task %s có tên file kết quả không hợp lệ: chỉ đánh dấu đã dọn, không "
                "xóa file nào.",
                pk,
            )
        purged += 1
    return purged


# ------------------------------------------------------------------------------------
# Chạy một task.
# ------------------------------------------------------------------------------------


def _error(code: ErrorCode, message: str | None = None) -> dict[str, str]:
    return {"code": code.value, "message": message or ERROR_MESSAGES[code]}


def _failed(code: ErrorCode, message: str | None = None) -> dict[str, Any]:
    return {"status": TaskStatus.FAILED, "error": _error(code, message)}


def _outcome(claimed: ClaimedTask, worker_id: str) -> dict[str, Any]:
    """Chạy handler của task (ngoài transaction); trả các trường cần ghi."""
    handler = tasks.handler_for(claimed.kind)
    if handler is None:
        logger.error("Task %s: loại %r chưa có handler.", claimed.id, claimed.kind)
        return _failed(ErrorCode.TASK_KIND_UNKNOWN)
    context = tasks.TaskContext(
        task_id=claimed.id,
        payload=claimed.payload,
        actor=tasks.system_actor_for(claimed.actor_id),
        attempt=rules.attempt(claimed.requeue_count),
        _worker_id=worker_id,
        _requeue_count=claimed.requeue_count,
    )
    try:
        result = handler(context)
    except DomainError as error:
        logger.info(
            "Task %s (%s) bị từ chối: %s.",
            claimed.id,
            claimed.kind,
            error.code,
        )
        return _failed(error.code, error.message)
    except Exception:
        logger.exception("Task %s (%s): handler gặp lỗi.", claimed.id, claimed.kind)
        return _failed(ErrorCode.TASK_HANDLER_FAILED)
    try:
        if not isinstance(result, dict):
            msg = f"handler phải trả dict, nhận {type(result).__name__}"
            raise TypeError(msg)  # noqa: TRY301 (gom chung cách báo với lỗi JSON)
        # jsonb của PostgreSQL không nhận NaN/Infinity.
        json.dumps(result, allow_nan=False)
    except TypeError, ValueError:
        logger.exception(
            "Task %s (%s): kết quả của handler không lưu được dạng JSON.",
            claimed.id,
            claimed.kind,
        )
        return _failed(ErrorCode.TASK_HANDLER_FAILED)
    return {"status": TaskStatus.SUCCEEDED, "result": result}


def _drop_connection() -> None:
    """Bỏ kết nối CSDL có thể đã hỏng; câu lệnh sau mở kết nối mới. Đang trong một
    atomic (chỉ khi test bọc cả vòng trong transaction của pytest-django) thì giữ:
    đóng giữa transaction làm mất cả transaction đó."""
    if not connection.in_atomic_block:
        connection.close()


def _refresh_connection() -> None:
    """Bỏ kết nối đã hỏng hoặc quá `CONN_MAX_AGE` (như Django làm quanh mỗi request).
    Không làm gì trong atomic (lý do như `_drop_connection`)."""
    if not connection.in_atomic_block:
        connection.close_if_unusable_or_obsolete()


def _finish_with_retry(
    claimed: ClaimedTask,
    worker_id: str,
    fields: dict[str, Any],
) -> bool:
    """`_finish`; lỗi CSDL (vd. phiên đã bị ngắt) thì bỏ kết nối, thử lại một lần. Vẫn
    lỗi thì bỏ kết quả (False): task được xếp lại khi lease hết."""
    for attempt in (1, 2):
        try:
            return _finish(claimed, worker_id, fields)
        except DatabaseError:
            logger.exception(
                "Task %s (%s): không ghi được kết quả (lần %s).",
                claimed.id,
                claimed.kind,
                attempt,
            )
            _drop_connection()
    return False


def run_task(claimed: ClaimedTask, worker_id: str) -> bool:
    """Chạy handler của task vừa nhận rồi ghi kết quả; True khi kết quả được ghi."""
    if in_transaction():
        msg = "run_task() phải chạy ngoài transaction: handler tự mở transaction."
        raise AssertionError(msg)
    fields = _outcome(claimed, worker_id)
    if in_transaction():
        # Handler để lại transaction mở (gọi transaction.atomic() không đóng): không
        # ghi gì nữa, để tiến trình dừng. Tiến trình mới mang token khác nên không gia
        # hạn lease này; task được xếp lại khi lease hết.
        msg = f"Handler của {claimed.kind!r} để lại transaction đang mở."
        raise AssertionError(msg)
    _refresh_connection()
    return _finish_with_retry(claimed, worker_id, fields)


# ------------------------------------------------------------------------------------
# Thread nhịp và vòng worker.
# ------------------------------------------------------------------------------------


class StopFlag:
    """Cờ dừng mà signal handler đặt được an toàn (chỉ gán một bool, không lấy khóa)."""

    def __init__(self) -> None:
        self._set = False

    def set(self) -> None:
        self._set = True

    def is_set(self) -> bool:
        return self._set

    def wait(self, timeout: float) -> bool:
        """Chờ tối đa `timeout` giây hoặc tới khi cờ được đặt; trả cờ."""
        deadline = time.monotonic() + timeout
        while not self._set:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.1))
        return self._set


class Pulse(threading.Thread):
    """Thread nhịp: mỗi `interval` giây gọi `beat`. Lỗi (vd. CSDL tạm mất kết nối) chỉ
    ghi log rồi thử lại ở nhịp sau, thread không chết."""

    def __init__(self, interval: float, on_beat: Callable[[], None]) -> None:
        super().__init__(name="worker-pulse", daemon=True)
        self._interval = interval
        self._on_beat = on_beat
        self._stopped = threading.Event()

    def run(self) -> None:
        try:
            while not self._stopped.wait(self._interval):
                try:
                    self._on_beat()
                except Exception:
                    logger.exception("Không ghi được heartbeat, thử lại ở nhịp sau.")
                    # Bỏ kết nối có thể đã hỏng; nhịp sau mở kết nối mới.
                    connection.close()
        finally:
            connection.close()

    def stop(self) -> None:
        self._stopped.set()


def _purge() -> None:
    purged = purge_expired()
    logger.info(
        "Đã dọn %s IdempotencyRecord quá hạn, %s heartbeat cũ.",
        purged.idempotency_records,
        purged.heartbeats,
    )
    for purge_name, count in purged.registered.items():
        logger.info("Việc dọn %s: đã dọn %s dòng.", purge_name, count)


def run(
    name: str = DEFAULT_NAME,
    *,
    once: bool = False,
    stop: StopFlag | None = None,
) -> int:
    """Vòng worker (docstring module); trả số task đã chạy.

    `once`: chạy tới khi hết việc rồi dừng. `stop`: đặt cờ thì dừng sau task đang chạy
    (lệnh đặt cờ khi nhận SIGTERM/SIGINT).
    """
    check_settings()
    stop = stop or StopFlag()
    instance = instance_name(name)
    beat(name, instance)
    pulse = Pulse(settings.MIS_WORKER_HEARTBEAT_SECONDS, lambda: beat(name, instance))
    pulse.start()
    logger.info("%s bắt đầu.", instance)
    processed = 0
    next_purge = time.monotonic()
    try:
        while not stop.is_set():
            _refresh_connection()
            try:
                if time.monotonic() >= next_purge:
                    _purge()
                    next_purge = time.monotonic() + settings.MIS_PURGE_INTERVAL_SECONDS
                reap_expired()
                claimed = claim_next(instance)
            except DatabaseError:
                logger.exception("Lỗi CSDL ở vòng worker: bỏ kết nối, thử lại sau.")
                _drop_connection()
                stop.wait(settings.MIS_TASK_POLL_SECONDS)
                continue
            if claimed is None:
                if once:
                    break
                stop.wait(settings.MIS_TASK_POLL_SECONDS)
                continue
            logger.info(
                "Nhận task %s (%s), lần %s.",
                claimed.id,
                claimed.kind,
                rules.attempt(claimed.requeue_count),
            )
            run_task(claimed, instance)
            processed += 1
            _refresh_connection()
    finally:
        pulse.stop()
        pulse.join(timeout=settings.MIS_WORKER_HEARTBEAT_SECONDS + 5)
        logger.info("%s dừng sau %s task.", instance, processed)
    return processed
