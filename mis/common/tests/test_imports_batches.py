"""Ghi theo lô của pipeline import (AD-20, story 2.11 phần B; `CommitBatches`).

Handler giả `TEST_BATCHES` chỉ đăng ký trong test: mỗi dòng (tên, số lượng) là một User
`lot-{tên}`; dòng ghi theo số lượng tăng dần (khóa `order`), lô 2 dòng
(`MIS_IMPORT_COMMIT_BATCH`). Hành vi chọn theo tên:
- tên trong `crashing` (mặc định `crash`): hàm ghi ném `RuntimeError` (lỗi bất ngờ);
- `hc`: hàm ghi ném `DomainError` `HC_VIOLATION` kèm hai vi phạm (dòng bị bỏ).
Gọi API qua `django.test.Client`; worker chạy bằng `claim_next` + `run_task`.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from mis.common import worker
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CellType
from mis.common.imports import Column
from mis.common.imports import CommitBatches
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import ImportRow
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.imports import pipeline
from mis.common.imports import register
from mis.common.imports import registry
from mis.common.imports.pipeline import COMMIT_TASK
from mis.common.models import BackgroundTask
from mis.common.models import ImportCommitBatch
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus
from mis.common.tests.import_helpers import WORKER_ID
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.common.actors import Actor

pytestmark = pytest.mark.django_db

User = get_user_model()

KIND = "TEST_BATCHES"
PREFIX = "lot-"
HEADER = ["Tên hàng", "Số lượng"]
NOT_POSITIVE = "Số lượng phải lớn hơn 0."
HC_MESSAGE = "Không đặt được hàng này."
HC_VIOLATIONS = [
    {"code": "HC-1", "message": "Vi phạm HC-1: ô đã có container."},
    {"code": "HC-4", "message": "Vi phạm HC-4: sai hướng hàng."},
]

# Tên hàng theo thứ tự `commit_row` được gọi; số dòng mỗi lần `lock` nhận.
committed_names: list[str] = []
lock_calls: list[list[int]] = []
# Tên hàng mà `commit_row` ném lỗi bất ngờ.
crashing: set[str] = set()


def _snapshot() -> set[str]:
    return set(
        User.objects.filter(username__startswith=PREFIX).values_list(
            "username",
            flat=True,
        ),
    )


def _validate(rows, existing: set[str]) -> list[RowCheck]:
    checks = []
    for row in rows:
        qty = row.values.get("qty")
        if qty is None or qty <= 0:
            checks.append(
                RowCheck(
                    row=row.row,
                    action=None,
                    errors=(FieldError("qty", NOT_POSITIVE),),
                ),
            )
            continue
        name = row.values["name"]
        action = (
            RowAction.UNCHANGED if f"{PREFIX}{name}" in existing else RowAction.CREATE
        )
        checks.append(RowCheck(row=row.row, action=action))
    return checks


def _commit_row(actor: Actor, row: ImportRow, existing: set[str]) -> RowAction:
    del actor, existing
    name = row.values["name"]
    committed_names.append(name)
    if name in crashing:
        msg = "lỗi bất ngờ của handler"
        raise RuntimeError(msg)
    if name == "hc":
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            HC_MESSAGE,
            fields={"name": [HC_MESSAGE]},
            hc_violations=HC_VIOLATIONS,
        )
    _, created = User.objects.get_or_create(
        username=f"{PREFIX}{name}",
        defaults={"role": Role.GATE},
    )
    return RowAction.CREATE if created else RowAction.UNCHANGED


def _lock(rows) -> None:
    lock_calls.append([row.row for row in rows])


HANDLER = ImportHandler(
    kind=KIND,
    label="Hàng theo lô",
    columns=(
        Column("name", "Tên hàng"),
        Column("qty", "Số lượng", CellType.INTEGER),
    ),
    snapshot=_snapshot,
    validate=_validate,
    commit_row=_commit_row,
    batches=CommitBatches(order=lambda row: row.values["qty"], lock=_lock),
)


@pytest.fixture(autouse=True)
def test_handler(settings):
    settings.MIS_IMPORT_COMMIT_BATCH = 2
    register(HANDLER)
    committed_names.clear()
    lock_calls.clear()
    crashing.clear()
    crashing.add("crash")
    yield HANDLER
    registry.unregister(KIND)


@pytest.fixture
def admin(db) -> Client:
    client = Client()
    client.force_login(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )
    return client


def validated(client: Client, rows: list[list[Any]]) -> int:
    response = upload(client, KIND, "lo.xlsx", xlsx_bytes([HEADER, *rows]))
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return response.json()["id"]


def committed(client: Client, import_id: int) -> dict[str, Any]:
    response = commit(client, import_id)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, import_id)


@pytest.fixture
def progress(monkeypatch) -> list[tuple[int, int | None]]:
    """(progress_done, progress_total) của task ghi mới nhất ngay trước mỗi lời gọi
    `_commit_batch` (tức tiến độ đã báo trước mỗi lô)."""
    seen: list[tuple[int, int | None]] = []
    real = pipeline._commit_batch  # noqa: SLF001

    def recording(*args, **kwargs):
        task = BackgroundTask.objects.filter(kind=COMMIT_TASK).latest("id")
        seen.append((task.progress_done, task.progress_total))
        return real(*args, **kwargs)

    monkeypatch.setattr(pipeline, "_commit_batch", recording)
    return seen


def imported() -> list[str]:
    return sorted(name.removeprefix(PREFIX) for name in _snapshot())


def batches(import_id: int) -> list[tuple[int, list[int]]]:
    return [
        (batch.batch_no, [item["row"] for item in batch.rows])
        for batch in ImportCommitBatch.objects.filter(
            import_task_id=import_id,
        ).order_by(
            "batch_no",
        )
    ]


# File: dòng 2..6 (số lượng là thứ tự ghi). Ghi theo số lượng: e(1) d(2) | c(3) b(4)
# | a(5), tức dòng 6 5 | 4 3 | 2.
FILE = [["a", 5], ["b", 4], ["c", 3], ["d", 2], ["e", 1]]


def test_commit_in_batches_follows_the_order_and_marks_each_batch(admin, progress):
    import_id = validated(admin, FILE)

    body = committed(admin, import_id)

    assert body["phase"] == "COMMITTED", body["error"]
    # Tiến độ báo trước lô đầu và sau mỗi lô.
    assert progress == [(0, 5), (2, 5), (4, 5)]
    assert committed_names == ["e", "d", "c", "b", "a"]
    assert batches(import_id) == [(1, [6, 5]), (2, [4, 3]), (3, [2])]
    assert all(
        batch.committed_at is not None
        for batch in ImportCommitBatch.objects.filter(import_task_id=import_id)
    )
    # Mỗi lô khóa với mọi dòng hợp lệ của file (theo thứ tự ghi), trước khi ghi.
    assert lock_calls == [[6, 5, 4, 3, 2]] * 3
    # Kết quả cuối gộp mọi lô, theo số dòng.
    assert body["commit"] == {
        "total": 5,
        "create": 5,
        "update": 0,
        "unchanged": 0,
        "skipped": 0,
    }
    assert [item["row"] for item in body["commit_rows"]] == [2, 3, 4, 5, 6]
    task = BackgroundTask.objects.get(kind=COMMIT_TASK)
    assert (task.progress_done, task.progress_total) == (5, 5)


def test_unexpected_error_in_batch_two_keeps_batch_one_then_retry_continues(
    admin,
    progress,
):
    import_id = validated(admin, [["a", 5], ["crash", 3], ["b", 4], ["d", 2], ["e", 1]])

    first = committed(admin, import_id)

    # Lô 1 (e, d) đã ghi; lô 2 (crash ở dòng 3, b) rollback.
    assert first["phase"] == "FAILED"
    assert first["error"] == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 3. Đã ghi 2 dòng, bấm Thử lại để ghi tiếp.",
    }
    assert first["can_commit"] is True
    assert first["commit"] is None
    assert imported() == ["d", "e"]
    assert batches(import_id) == [(1, [6, 5])]

    crashing.clear()
    committed_names.clear()
    progress.clear()
    second = committed(admin, import_id)

    assert second["phase"] == "COMMITTED", second["error"]
    # Lần thử lại bắt đầu từ tiến độ của các lô đã ghi.
    assert progress == [(2, 5), (4, 5)]
    # Lần thử lại bỏ lô 1: không dòng nào ghi hai lần.
    assert committed_names == ["crash", "b", "a"]
    assert imported() == ["a", "b", "crash", "d", "e"]
    assert batches(import_id) == [(1, [6, 5]), (2, [3, 4]), (3, [2])]
    assert second["commit"]["total"] == 5  # noqa: PLR2004
    assert second["commit"]["create"] == 5  # noqa: PLR2004
    assert [item["row"] for item in second["commit_rows"]] == [2, 3, 4, 5, 6]


def test_rows_written_exclude_rows_skipped_in_a_committed_batch(admin):
    # Lô 1: hc (bỏ) + a (ghi); lô 2: crash.
    import_id = validated(admin, [["hc", 1], ["a", 2], ["crash", 3], ["b", 4]])

    body = committed(admin, import_id)

    assert body["error"] == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 4. Đã ghi 1 dòng, bấm Thử lại để ghi tiếp.",
    }
    assert batches(import_id) == [(1, [2, 3])]


def test_retry_that_fails_again_counts_rows_written_by_every_run(admin):
    # Ghi theo số lượng: e d | crash b | late a.
    import_id = validated(
        admin,
        [["late", 5], ["crash", 3], ["b", 4], ["d", 2], ["e", 1], ["a", 6]],
    )
    first = committed(admin, import_id)
    assert first["error"]["message"] == (
        "Import dừng ở dòng 3. Đã ghi 2 dòng, bấm Thử lại để ghi tiếp."
    )

    crashing.clear()
    crashing.add("late")
    second = committed(admin, import_id)

    # Lô 1 của lần trước (e, d) và lô 2 của lần này (crash, b): 4 dòng.
    assert second["phase"] == "FAILED"
    assert second["error"] == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 2. Đã ghi 4 dòng, bấm Thử lại để ghi tiếp.",
    }
    assert batches(import_id) == [(1, [6, 5]), (2, [3, 4])]
    assert imported() == ["b", "crash", "d", "e"]


def test_unexpected_error_in_the_first_batch_keeps_the_old_message(admin):
    import_id = validated(admin, [["crash", 1], ["a", 2]])

    body = committed(admin, import_id)

    assert body["error"] == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 2. Chưa dòng nào được ghi.",
    }
    assert imported() == []
    assert batches(import_id) == []


def test_hc_refusal_skips_the_row_with_every_hc_code_and_message(admin):
    import_id = validated(admin, [["hc", 1], ["a", 2]])

    body = committed(admin, import_id)

    assert body["phase"] == "COMMITTED"
    assert body["commit"]["skipped"] == 1
    assert body["commit_rows"][0]["errors"] == [
        {"field": "name", "code": "HC-1", "message": HC_VIOLATIONS[0]["message"]},
        {"field": "name", "code": "HC-4", "message": HC_VIOLATIONS[1]["message"]},
    ]
    assert imported() == ["a"]


class _WorkerDiedError(BaseException):
    """Giả worker chết giữa hai lô (không phải Exception: đi qua run_task)."""


def test_requeue_after_expired_lease_skips_the_committed_batches(admin, monkeypatch):
    import_id = validated(admin, FILE)
    commit(admin, import_id)
    real = pipeline._commit_batch  # noqa: SLF001

    def die_after_first(*args, **kwargs):
        real(*args, **kwargs)
        raise _WorkerDiedError

    monkeypatch.setattr(pipeline, "_commit_batch", die_after_first)
    claimed = worker.claim_next(WORKER_ID)
    assert claimed is not None
    with pytest.raises(_WorkerDiedError):
        worker.run_task(claimed, WORKER_ID)
    monkeypatch.setattr(pipeline, "_commit_batch", real)
    assert batches(import_id) == [(1, [6, 5])]
    BackgroundTask.objects.filter(pk=claimed.id).update(
        lease_until=timezone.now() - timedelta(seconds=1),
    )
    assert worker.reap_expired() == [(claimed.id, TaskStatus.QUEUED)]
    committed_names.clear()

    assert run_worker() == 1

    body = get_import(admin, import_id)
    assert body["phase"] == "COMMITTED", body["error"]
    assert committed_names == ["c", "b", "a"]
    assert imported() == ["a", "b", "c", "d", "e"]
    assert body["commit"]["create"] == 5  # noqa: PLR2004
    assert BackgroundTask.objects.get(pk=claimed.id).requeue_count == 1


def test_a_batch_whose_rows_are_already_committed_writes_nothing(
    admin,
    dispatcher_actor,
):
    import_id = validated(admin, FILE)
    rows = (
        ImportRow(row=6, values={"name": "e", "qty": 1}),
        ImportRow(row=5, values={"name": "d", "qty": 2}),
    )
    call = {
        "import_id": import_id,
        "kind": KIND,
        "rows": rows,
        "file_rows": rows,
        "file_name": "hang.xlsx",
    }

    assert pipeline._commit_batch(dispatcher_actor, **call) == 2  # noqa: SLF001, PLR2004
    # Lần chạy thứ hai (vd. worker cũ còn sống khi lease hết): đọc lại lô trong khóa,
    # không ghi gì, không thêm lô.
    assert pipeline._commit_batch(dispatcher_actor, **call) == 0  # noqa: SLF001
    assert committed_names == ["e", "d"]
    assert batches(import_id) == [(1, [6, 5])]


@pytest.fixture
def dispatcher_actor() -> Actor:
    from mis.common.tasks import system_actor_for  # noqa: PLC0415

    return system_actor_for(None)


def test_handlers_without_batches_still_commit_in_one_transaction():
    for kind in ("VESSEL_VISITS", "CONTAINERS"):
        handler = registry.handler_for(kind)
        assert handler is not None
        assert handler.batches is None
    handler = registry.handler_for("YARD_INVENTORY")
    assert handler is not None
    assert handler.batches is not None


# ---------------------------------------------------------------------------
# Hook `begin` (đầu mỗi lô) và `finish` (sau lô cuối) của `CommitBatches` (story 6.1
# phần A).
# ---------------------------------------------------------------------------


@pytest.fixture
def hooked(monkeypatch) -> list[tuple[str, Any]]:
    """Thay handler giả bằng bản có `begin`/`finish` ghi lại lời gọi (theo thứ tự với
    `lock`); `finish` ném lỗi bất ngờ khi tên `crash-finish` có trong `crashing`."""
    calls: list[tuple[str, Any]] = []

    def begin(actor, rows, context) -> None:
        del actor
        calls.append(("begin", (context.import_id, [row.row for row in rows])))

    def lock(rows) -> None:
        calls.append(("lock", [row.row for row in rows]))

    def finish(actor, context) -> None:
        del actor
        calls.append(("finish", (context.import_id, context.file_name)))
        if "crash-finish" in crashing:
            msg = "lỗi bất ngờ của hook kết thúc"
            raise RuntimeError(msg)

    monkeypatch.setitem(
        registry._HANDLERS,  # noqa: SLF001
        KIND,
        ImportHandler(
            kind=HANDLER.kind,
            label=HANDLER.label,
            columns=HANDLER.columns,
            snapshot=HANDLER.snapshot,
            validate=HANDLER.validate,
            commit_row=HANDLER.commit_row,
            batches=CommitBatches(
                order=HANDLER.batches.order,
                lock=lock,
                begin=begin,
                finish=finish,
            ),
        ),
    )
    return calls


def test_begin_runs_before_lock_each_batch_and_finish_once_after_the_last(
    admin,
    hooked,
):
    import_id = validated(admin, FILE)

    body = committed(admin, import_id)

    assert body["phase"] == "COMMITTED", body["error"]
    rows = [6, 5, 4, 3, 2]
    assert hooked == [
        ("begin", (import_id, rows)),
        ("lock", rows),
    ] * 3 + [("finish", (import_id, "lo.xlsx"))]


def test_failed_finish_fails_the_commit_and_retry_runs_only_the_hook(admin, hooked):
    import_id = validated(admin, FILE)
    crashing.add("crash-finish")

    first = committed(admin, import_id)

    assert first["phase"] == "FAILED"
    # Mọi lô đã ghi; hook lỗi không làm mất lô nào.
    assert imported() == ["a", "b", "c", "d", "e"]
    assert batches(import_id) == [(1, [6, 5]), (2, [4, 3]), (3, [2])]

    crashing.clear()
    hooked.clear()
    committed_names.clear()
    second = committed(admin, import_id)

    assert second["phase"] == "COMMITTED", second["error"]
    # Không còn lô nào phải ghi: chỉ hook kết thúc chạy lại.
    assert committed_names == []
    assert hooked == [("finish", (import_id, "lo.xlsx"))]
    assert second["commit"]["create"] == 5  # noqa: PLR2004
