"""Hàng việc nền: API cho module chủ (AD-12, story 2.10 phần A).

Module chủ (vd. `operations` cho import tàu/chuyến) làm hai việc:

1. Đăng ký handler cho một loại việc từ `AppConfig.ready()` của mình (`common` không
   import module nào, nên không tự tìm handler):

   ```python
   @tasks.register("IMPORT")
   def run_import(ctx: TaskContext) -> dict:
       ctx.report_progress(0, total)             # ngoài transaction
       result = some_entrypoint(ctx.actor, ...)  # vỏ @entrypoint tự mở transaction
       return {"rows": result.count}
   ```

2. Xếp việc bằng `enqueue(kind, payload, actor)` từ hàm lõi của services, trong
   transaction của `@entrypoint`: task commit cùng thay đổi nghiệp vụ (rollback thì
   không có task).

Handler:
- chạy ngoài transaction, trong tiến trình `worker-tasks` (`mis/common/worker.py`); ghi
  CSDL bằng cách gọi vỏ `@entrypoint`, mỗi lời gọi một transaction;
- trả một dict JSON được (lưu vào `result`), hoặc ném `DomainError` (lưu `code` và câu
  của nó); lỗi khác lưu `TASK_HANDLER_FAILED`, traceback chỉ vào log;
- không được thử lại khi lỗi, nhưng có thể chạy lần hai khi worker chết giữa chừng
  (`ctx.attempt == 2`): phải chịu được việc lần trước đã ghi một phần.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any

from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import in_transaction
from mis.common.entrypoint import require_transaction
from mis.common.models import KIND_MAX_LENGTH
from mis.common.models import BackgroundTask
from mis.common.rules.tasks import TaskStatus

if TYPE_CHECKING:
    from collections.abc import Callable

type Handler = Callable[[TaskContext], dict[str, Any]]

# kind -> handler. Điền lúc nạp app (`AppConfig.ready()` của module chủ), sau đó chỉ
# đọc.
_HANDLERS: dict[str, Handler] = {}


def register(kind: str) -> Callable[[Handler], Handler]:
    """Decorator đăng ký handler cho loại việc `kind` (vd. "IMPORT").

    Một loại chỉ có một handler: đăng ký hàm khác cho loại đã có là lỗi cấu hình.
    Đăng ký lại đúng hàm đó (module bị nạp hai lần) thì không sao.
    """
    if not kind or any(char.isspace() for char in kind) or len(kind) > KIND_MAX_LENGTH:
        msg = (
            "Loại việc nền phải là chuỗi không rỗng, không có khoảng trắng, tối đa "
            f"{KIND_MAX_LENGTH} ký tự: {kind!r}."
        )
        raise ValueError(msg)

    def decorator(handler: Handler) -> Handler:
        existing = _HANDLERS.get(kind)
        if existing is not None and existing is not handler:
            msg = (
                f"Loại việc nền {kind!r} đã có handler "
                f"{existing.__module__}.{existing.__qualname__}."
            )
            raise ValueError(msg)
        _HANDLERS[kind] = handler
        return handler

    return decorator


def handler_for(kind: str) -> Handler | None:
    """Handler đã đăng ký cho `kind`; None khi chưa có."""
    return _HANDLERS.get(kind)


def owner_id(actor: Actor) -> int | None:
    """Id User mà task chạy thay mặt: người gọi (USER), hoặc người mà tác nhân đang
    làm thay (`on_behalf_of`). Cũng dùng khi MIS ghi thay mặt người kích hoạt trong
    cùng lời gọi (`system_actor_for(owner_id(actor))`, vd.
    `gate.services.complete_pickup` của story 5.7)."""
    if actor.kind is ActorKind.USER:
        return actor.id
    return actor.on_behalf_of


def enqueue(kind: str, payload: dict[str, Any], actor: Actor) -> int:
    """Xếp một việc `QUEUED`; trả id task.

    Phải gọi trong transaction (hàm lõi của services, dưới `@entrypoint`), để task chỉ
    có khi thay đổi nghiệp vụ đi kèm được commit. `kind` phải đã có handler.
    """
    require_transaction()
    if kind not in _HANDLERS:
        msg = (
            f"Loại việc nền {kind!r} chưa có handler: đăng ký bằng "
            "tasks.register() trong AppConfig.ready() của module chủ."
        )
        raise ValueError(msg)
    task = BackgroundTask.objects.create(
        kind=kind,
        payload=payload,
        actor_id=owner_id(actor),
    )
    return task.pk


@entrypoint
def _write_progress(
    task_id: int,
    worker_id: str,
    requeue_count: int,
    done: int,
    total: int | None,
) -> bool:
    """Ghi tiến độ trong transaction ngắn riêng, chỉ khi task vẫn là của lần chạy
    này."""
    updated = BackgroundTask.objects.filter(
        pk=task_id,
        status=TaskStatus.RUNNING,
        worker_id=worker_id,
        requeue_count=requeue_count,
    ).update(progress_done=done, progress_total=total)
    return updated == 1


@dataclass(frozen=True, slots=True)
class TaskContext:
    """Những gì handler nhận cho một lần chạy."""

    task_id: int
    payload: dict[str, Any]
    # Tác nhân SYSTEM thay mặt người đã xếp việc (`on_behalf_of`); truyền cho vỏ
    # `@entrypoint` mà handler gọi.
    actor: Actor
    # Lần chạy thứ mấy, từ 1 (`rules.tasks.attempt`): 2 khi lần trước bị gián đoạn.
    attempt: int
    _worker_id: str = field(repr=False)
    _requeue_count: int = field(repr=False)

    def report_progress(self, done: int, total: int | None = None) -> None:
        """Báo tiến độ (`done` trên `total`) cho màn hình; gọi ngoài transaction.

        Ghi trong transaction ngắn riêng nên màn hình thấy ngay, kể cả khi bước sau
        của handler bị rollback. Task đã bị xếp lại cho worker khác thì bỏ qua.
        """
        if in_transaction():
            msg = (
                "report_progress() phải gọi ngoài transaction (giữa các lời gọi vỏ "
                "@entrypoint của handler), để tiến độ không chờ transaction dài."
            )
            raise AssertionError(msg)
        if done < 0 or (total is not None and (total < 0 or done > total)):
            msg = f"Tiến độ không hợp lệ: {done}/{total}."
            raise ValueError(msg)
        _write_progress(self.task_id, self._worker_id, self._requeue_count, done, total)


def system_actor_for(actor_id: int | None) -> Actor:
    """Tác nhân SYSTEM thay mặt User `actor_id` (AD-28): của handler (người đã xếp
    việc), hoặc của bước MIS tự làm trong lời gọi của người dùng (story 5.7)."""
    return Actor(kind=ActorKind.SYSTEM, on_behalf_of=actor_id)


@dataclass(frozen=True, slots=True)
class TaskView:
    """Một việc nền cho module chủ đọc lại (vd. trạng thái việc xuất báo cáo của
    `reporting`, story 8.3 phần B). `result`/`error` như các cột của
    `BackgroundTask`."""

    id: int
    kind: str
    status: TaskStatus
    # Id User đã xếp việc (`owner_id` lúc `enqueue`); None khi tác nhân SYSTEM xếp.
    actor_id: int | None
    payload: dict[str, Any]
    progress_done: int
    progress_total: int | None
    result: dict[str, Any] | None
    error: dict[str, Any] | None


def get_task(task_id: int) -> TaskView | None:
    """Việc nền `task_id`; None khi không có. Chỉ đọc, một câu SQL. Module chủ tự kiểm
    `kind` và người xếp việc trước khi trả cho người dùng."""
    task = BackgroundTask.objects.filter(pk=task_id).first()
    if task is None:
        return None
    return TaskView(
        id=task.pk,
        kind=task.kind,
        status=TaskStatus(task.status),
        actor_id=task.actor_id,
        payload=task.payload if isinstance(task.payload, dict) else {},
        progress_done=task.progress_done,
        progress_total=task.progress_total,
        result=task.result if isinstance(task.result, dict) else None,
        error=task.error if isinstance(task.error, dict) else None,
    )
