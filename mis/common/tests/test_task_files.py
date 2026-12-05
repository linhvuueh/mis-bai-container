"""File kết quả của việc nền (story 5.10 phần A): quy ước `result["file"]` dưới
`task-files/` của kho riêng, và việc dọn `background_task_files` của `worker-tasks`
(`worker.purge_task_files`, đăng ký qua `common.purges`).

Kho riêng trỏ về thư mục tạm của mỗi test (fixture `private_files_root`). Thời gian
giả lập bằng `finished_at`. `on_commit` (xóa file) chỉ chạy khi gọi qua
`django_capture_on_commit_callbacks(execute=True)`.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction
from django.utils import timezone

from mis.common import purges
from mis.common import worker
from mis.common.models import BackgroundTask
from mis.common.rules import tasks as rules

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _retention(settings):
    settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = 7


def stored(name: str) -> str:
    return storages["private"].save(name, ContentFile(b"PK\x03\x04 xlsx"))


def finished_task(
    result: dict | None,
    age: timedelta,
    status: str = "SUCCEEDED",
) -> int:
    task = BackgroundTask.objects.create(
        kind="EXPORT",
        status=status,
        result=result,
        finished_at=timezone.now() - age,
    )
    return task.pk


def purge(django_capture_on_commit_callbacks) -> worker.Purged:
    with django_capture_on_commit_callbacks(execute=True):
        return worker.purge_expired()


def result_of(task_id: int) -> Any:
    return BackgroundTask.objects.get(pk=task_id).result


def test_purge_is_registered_by_common():
    assert purges._PURGES[worker.TASK_FILE_PURGE] is worker.purge_task_files  # noqa: SLF001


@pytest.mark.django_db
def test_io_old_task_file_is_deleted_and_marked_purged(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    old_name = stored("task-files/x.xlsx")
    recent_name = stored("task-files/y.xlsx")
    old = finished_task({"file": old_name, "rows": 12}, timedelta(days=8))
    recent = finished_task({"file": recent_name}, timedelta(days=6))
    failed = finished_task(
        {"file": stored("task-files/z.xlsx")},
        timedelta(days=8),
        status="FAILED",
    )

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[worker.TASK_FILE_PURGE] == 2  # noqa: PLR2004
    assert result_of(old) == {"file": None, "file_purged": True, "rows": 12}
    assert result_of(failed) == {"file": None, "file_purged": True}
    assert result_of(recent) == {"file": recent_name}
    assert not (private_files_root / old_name).exists()
    assert (private_files_root / recent_name).exists()


@pytest.mark.django_db
def test_io_missing_file_is_not_an_error(django_capture_on_commit_callbacks):
    task = finished_task({"file": "task-files/khong-con.xlsx"}, timedelta(days=8))

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[worker.TASK_FILE_PURGE] == 1
    assert result_of(task) == {"file": None, "file_purged": True}


@pytest.mark.django_db
def test_names_outside_task_files_are_skipped(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    photo = stored("gate-photos/2026/12/anh.jpg")
    outside = finished_task({"file": photo}, timedelta(days=30))
    nothing = [
        finished_task(None, timedelta(days=30)),
        finished_task({"rows": 3}, timedelta(days=30)),
        finished_task({"file": None, "file_purged": True}, timedelta(days=30)),
    ]
    running = BackgroundTask.objects.create(
        kind="EXPORT",
        status="RUNNING",
        result={"file": stored("task-files/dang-chay.xlsx")},
    ).pk

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[worker.TASK_FILE_PURGE] == 0
    assert (private_files_root / photo).exists()
    assert result_of(outside) == {"file": photo}
    assert [result_of(pk) for pk in nothing] == [
        None,
        {"rows": 3},
        {"file": None, "file_purged": True},
    ]
    assert result_of(running)["file"].startswith("task-files/")


@pytest.mark.django_db
def test_invalid_task_file_name_is_cleared_without_deleting_anything(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
    caplog,
):
    """Tên dưới `task-files/` mà trỏ ra ngoài (`..`): đánh dấu đã dọn để không bị xét
    lại mãi, không xóa file nào; cảnh báo chỉ kèm id task."""
    caplog.set_level(logging.WARNING, logger="mis.common.worker")
    photo = stored("gate-photos/2026/12/anh.jpg")
    escape_name = f"task-files/../{photo}"
    escape = finished_task({"file": escape_name}, timedelta(days=30))

    first = purge(django_capture_on_commit_callbacks)
    second = purge(django_capture_on_commit_callbacks)

    assert first.registered[worker.TASK_FILE_PURGE] == 1
    assert second.registered[worker.TASK_FILE_PURGE] == 0
    assert result_of(escape) == {"file": None, "file_purged": True}
    assert (private_files_root / photo).exists()
    assert str(escape) in caplog.text
    assert "task-files" not in caplog.text
    assert "anh.jpg" not in caplog.text


@pytest.mark.django_db
def test_purge_takes_one_batch_per_run(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(worker, "TASK_FILE_PURGE_BATCH", 2)
    tasks = [
        finished_task({"file": stored(f"task-files/{n}.xlsx")}, timedelta(days=8))
        for n in range(3)
    ]

    first = purge(django_capture_on_commit_callbacks)
    second = purge(django_capture_on_commit_callbacks)

    assert first.registered[worker.TASK_FILE_PURGE] == 2  # noqa: PLR2004
    assert second.registered[worker.TASK_FILE_PURGE] == 1
    assert all(result_of(pk)["file_purged"] for pk in tasks)


@pytest.mark.django_db
def test_locked_tasks_are_skipped_not_waited_for(django_capture_on_commit_callbacks):
    name = stored("task-files/x.xlsx")
    task = finished_task({"file": name}, timedelta(days=8))
    calls: list[int] = []
    real = BackgroundTask.objects.select_for_update

    def skip_everything(**kwargs):
        calls.append(1)
        assert kwargs == {"skip_locked": True}
        return real(**kwargs).none()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BackgroundTask.objects, "select_for_update", skip_everything)
        purged = purge(django_capture_on_commit_callbacks)

    assert calls == [1]
    assert purged.registered[worker.TASK_FILE_PURGE] == 0
    assert result_of(task) == {"file": name}


@pytest.mark.django_db
@pytest.mark.parametrize("days", [0, -1, "7", 1.5, True, None])
def test_a_bad_retention_setting_purges_nothing(settings, days):
    settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = days
    name = stored("task-files/x.xlsx")
    task = finished_task({"file": name}, timedelta(days=8))

    with (
        pytest.raises(ImproperlyConfigured, match="RETENTION_DAYS"),
        transaction.atomic(),
    ):
        worker.purge_task_files()

    assert result_of(task) == {"file": name}


@pytest.mark.django_db
def test_purge_follows_the_retention_setting(
    settings,
    django_capture_on_commit_callbacks,
):
    settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = 10
    task = finished_task({"file": stored("task-files/x.xlsx")}, timedelta(days=8))

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[worker.TASK_FILE_PURGE] == 0
    assert result_of(task)["file"].startswith("task-files/")


def test_purge_outside_a_transaction_is_an_error():
    with pytest.raises(AssertionError, match="transaction"):
        worker.purge_task_files()


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("task-files/x.xlsx", True),
        ("task-files/2026/12/abc.csv", True),
        ("task-files/", False),
        ("task-files//x.xlsx", False),
        ("task-files/../gate-photos/a.jpg", False),
        ("task-files/./x.xlsx", False),
        ("task-files\\..\\x.xlsx", False),
        ("gate-photos/a.jpg", False),
        ("/task-files/x.xlsx", False),
        ("", False),
        (None, False),
        (12, False),
    ],
)
def test_is_task_file(name: object, *, allowed: bool):
    assert rules.is_task_file(name) is allowed


def test_purged_task_result_keeps_other_keys():
    assert rules.purged_task_result({"file": "task-files/x", "rows": 2}) == {
        "file": None,
        "file_purged": True,
        "rows": 2,
    }
