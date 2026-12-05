"""Luật của hàng việc nền BackgroundTask và worker (AD-12, story 2.10 phần A).

Python thuần: không django, không CSDL, không đọc giờ hệ thống. `mis/common/worker.py`
nạp task và setting rồi hỏi các hàm ở đây.

Vòng đời một task: `QUEUED → RUNNING → SUCCEEDED | FAILED`.
- Lease hết hạn (worker chết hoặc treo, không còn gia hạn) lần đầu thì task về
  `QUEUED` để worker khác nhận lại; lần sau thì `FAILED` mã `TASK_LEASE_EXPIRED`.
- Handler ném lỗi thì `FAILED` ngay, không thử lại.
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum


class TaskStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


# Task đã xong, không đổi trạng thái nữa.
FINISHED_STATUSES = frozenset({TaskStatus.SUCCEEDED, TaskStatus.FAILED})

# Số lần một task bị xếp lại vì hết lease trước khi bị đánh `FAILED` (AD-12: xếp lại
# một lần).
MAX_REQUEUES = 1

# Heartbeat của tiến trình worker cũ hơn chừng này thì bị dọn (tiến trình đã dừng hẳn;
# tên worker vẫn được `/api/health` báo nhờ `MIS_EXPECTED_WORKERS`).
HEARTBEAT_RETENTION = timedelta(days=1)

# File kết quả của task (story 5.10 phần A): tên trong `STORAGES["private"]` luôn bắt
# đầu bằng tiền tố này (quy ước `result["file"]` ở `mis/common/models.py`).
TASK_FILE_PREFIX = "task-files/"
# Khóa của `result` mang tên file, và cờ "file đã bị dọn" (`worker.purge_task_files`).
TASK_FILE_KEY = "file"
TASK_FILE_PURGED_KEY = "file_purged"


def is_task_file(name: object) -> bool:
    """`name` là tên file kết quả task được phép xóa: chuỗi dưới `TASK_FILE_PREFIX`,
    không có đoạn `..`, `.` hay rỗng (không trỏ ra ngoài thư mục `task-files/` của kho
    riêng, vd. sang ảnh gate)."""
    if not isinstance(name, str) or not name.startswith(TASK_FILE_PREFIX):
        return False
    rest = name.removeprefix(TASK_FILE_PREFIX)
    parts = rest.replace("\\", "/").split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def purged_task_result(result: dict[str, object]) -> dict[str, object]:
    """`result` sau khi file kết quả đã bị dọn: `file` None, `file_purged` True, các
    khóa khác giữ nguyên."""
    return {**result, TASK_FILE_KEY: None, TASK_FILE_PURGED_KEY: True}


def expired_lease_outcome(requeue_count: int) -> TaskStatus:
    """Trạng thái mới của một task `RUNNING` đã hết lease, theo số lần đã bị xếp lại.

    Chưa bị xếp lại lần nào: `QUEUED` (worker khác nhận lại, `requeue_count` tăng 1).
    Đã bị xếp lại `MAX_REQUEUES` lần: `FAILED` mã `TASK_LEASE_EXPIRED`.
    """
    if requeue_count < 0:
        msg = f"requeue_count phải ≥ 0, nhận {requeue_count}."
        raise ValueError(msg)
    if requeue_count < MAX_REQUEUES:
        return TaskStatus.QUEUED
    return TaskStatus.FAILED


def attempt(requeue_count: int) -> int:
    """Lần chạy thứ mấy của handler (từ 1): lần đầu là 1, sau một lần xếp lại là 2.
    Handler thấy `attempt > 1` thì biết lần trước có thể đã ghi một phần."""
    return requeue_count + 1


def is_stale(age_seconds: float | None, stale_seconds: int) -> bool:
    """Worker coi như chết khi chưa từng ghi heartbeat (`None`) hoặc heartbeat cuối cũ
    hơn `stale_seconds` (`MIS_WORKER_STALE_SECONDS`)."""
    return age_seconds is None or age_seconds > stale_seconds


def timing_problems(
    *,
    lease_seconds: int,
    heartbeat_seconds: int,
    stale_seconds: int,
    poll_seconds: float,
    purge_interval_seconds: int,
) -> list[str]:
    """Kiểm tương quan các setting của worker; trả mỗi lỗi một câu tiếng Việt, rỗng là
    hợp lệ.

    - Mọi giá trị phải dương.
    - Lease phải dài ít nhất hai nhịp heartbeat: lỡ một lần gia hạn (CSDL chậm) thì task
      đang chạy vẫn không bị xếp lại oan.
    - Ngưỡng stale của `/api/health` cũng phải dài ít nhất hai nhịp: worker còn sống thì
      không bao giờ bị báo chết.
    """
    values = {
        "MIS_TASK_LEASE_SECONDS": lease_seconds,
        "MIS_WORKER_HEARTBEAT_SECONDS": heartbeat_seconds,
        "MIS_WORKER_STALE_SECONDS": stale_seconds,
        "MIS_TASK_POLL_SECONDS": poll_seconds,
        "MIS_PURGE_INTERVAL_SECONDS": purge_interval_seconds,
    }
    problems = [
        f"{name} phải lớn hơn 0, đang là {value}."
        for name, value in values.items()
        if value <= 0
    ]
    if problems:
        return problems
    if lease_seconds < 2 * heartbeat_seconds:
        problems.append(
            f"MIS_TASK_LEASE_SECONDS ({lease_seconds}) phải ít nhất gấp đôi "
            f"MIS_WORKER_HEARTBEAT_SECONDS ({heartbeat_seconds}), để lỡ một lần gia "
            "hạn thì task đang chạy vẫn không bị xếp lại.",
        )
    if stale_seconds < 2 * heartbeat_seconds:
        problems.append(
            f"MIS_WORKER_STALE_SECONDS ({stale_seconds}) phải ít nhất gấp đôi "
            f"MIS_WORKER_HEARTBEAT_SECONDS ({heartbeat_seconds}), để worker còn sống "
            "không bị /api/health báo chết.",
        )
    return problems
