"""Hai pha của một lần import: kiểm (`IMPORT_VALIDATE`) và ghi (`IMPORT_COMMIT`)
(AD-20, story 2.10 phần B).

Một lần import là một BackgroundTask `IMPORT_VALIDATE`: id của lần import là id task
này.

1. `start_import` (POST /api/imports): đọc file ngay trong request (`reader`), rồi xếp
   task kiểm với payload `{kind, file_name, rows}`; mỗi dòng mang giá trị đã đổi kiểu
   (JSON, giờ là ISO có múi giờ), giá trị thô (cho file lỗi) và lỗi đổi kiểu.
2. `run_validate` (worker): `snapshot()` rồi `validate()` của handler trong một
   transaction chỉ đọc; lưu kết quả từng dòng và tổng vào `result`. Không ghi gì vào dữ
   liệu nghiệp vụ hay nhật ký.
3. `commit_import` (POST /api/imports/{id}/commit): xếp task ghi `{import_id}`. Kiểm
   chưa xong, hay đã có lần ghi đang chờ, đang chạy hoặc đã xong: 409
   `IMPORT_NOT_READY`. 0 dòng hợp lệ: 409 `IMPORT_NO_VALID_ROWS`. Lần ghi trước
   `FAILED` thì được xếp lại.
4. `run_commit` (worker): một vỏ `@entrypoint`, tác nhân SYSTEM thay mặt người bấm ghi.
   Kiểm lại các dòng hợp lệ trên snapshot mới (dòng nay lỗi thì bỏ, báo lý do); mỗi dòng
   một savepoint (`DomainError` thì bỏ dòng đó, báo câu của lỗi); lỗi bất ngờ ở dòng r
   thì rollback cả transaction, task `FAILED` `IMPORT_ABORTED` "Import dừng ở dòng r.
   Chưa dòng nào được ghi.", traceback chỉ vào log. Dòng đọc lại từ task kiểm, không đọc
   lại file.
   Handler có `batches` (ghi theo lô, AD-20; story 2.11 phần B): dòng sắp theo
   `batches.order`, mỗi lô `MIS_IMPORT_COMMIT_BATCH` dòng là một vỏ `@entrypoint` riêng
   (khóa của handler, kiểm lại, ghi, bản ghi `ImportCommitBatch` có `committed_at`);
   tiến độ báo sau mỗi lô. Lỗi bất ngờ chỉ rollback lô đang ghi: "Import dừng ở dòng r.
   Đã ghi n dòng, bấm Thử lại để ghi tiếp."; lần chạy lại bỏ các dòng đã nằm trong lô
   đã ghi, kết quả cuối gộp mọi lô. Hook `batches.begin` chạy đầu mỗi lô (trước
   `lock`), `batches.finish` chạy một lần sau lô cuối trong vỏ `@entrypoint` riêng (kể
   cả lần chạy lại khi mọi lô đã ghi; story 6.1 phần A).

`get_import` (GET /api/imports/{id}) gộp task kiểm và task ghi mới nhất của nó thành một
`phase`. Hai file tải về (`error_workbook`, `template_workbook`) sinh lúc tải.

Loại theo vai trò (story 3.5 phần A): các hàm của API nhận `role` (vai trò của người
gọi, lớp api đọc từ user) và lọc ở đây, không ở frontend (`ImportHandler.usable_by`:
Điều độ/Quản trị dùng mọi loại, vai trò khác chỉ loại có trong `extra_roles`).
`list_kinds` chỉ trả loại dùng được; file mẫu hay tải file lên của loại khác: 403
`PERMISSION_DENIED`; xem, ghi, tải file lỗi của lần import loại khác: 404 như lần import
không có.

Handler có `wants_context` nhận `ImportContext` (id, tên file của lần import) ở
`snapshot(context)`, ở cả hai pha.

Lớp api của `common` gọi các hàm ở đây như gọi services.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol

from django.conf import settings
from django.db import DatabaseError
from django.db import connection
from django.db import transaction
from django.db.models.fields.json import KT

from mis.common import tasks
from mis.common.entrypoint import RETRYABLE_SQLSTATES
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import reader
from mis.common.imports import registry
from mis.common.imports import workbook
from mis.common.imports.registry import FieldError
from mis.common.imports.registry import ImportContext
from mis.common.imports.registry import ImportRow
from mis.common.imports.registry import RowAction
from mis.common.imports.registry import RowCheck
from mis.common.models import BackgroundTask
from mis.common.models import ImportCommitBatch
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from mis.common.actors import Actor
    from mis.common.imports.registry import ImportHandler

logger = logging.getLogger(__name__)

VALIDATE_TASK = "IMPORT_VALIDATE"
COMMIT_TASK = "IMPORT_COMMIT"
KIND_UNKNOWN = "Loại import không có."


class ImportPhase(StrEnum):
    VALIDATING = "VALIDATING"
    VALIDATED = "VALIDATED"
    COMMITTING = "COMMITTING"
    COMMITTED = "COMMITTED"
    FAILED = "FAILED"


class RowStatus(StrEnum):
    VALID = "VALID"
    ERROR = "ERROR"


class Upload(Protocol):
    """File tải lên (`UploadedFile` của Django)."""

    name: str | None
    size: int | None

    def read(self) -> bytes: ...


# ------------------------------------------------------------------------------------
# Kết quả cho API.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImportKindColumn:
    field: str
    header: str
    required: bool


@dataclass(frozen=True, slots=True)
class ImportKind:
    kind: str
    label: str
    columns: tuple[ImportKindColumn, ...]


@dataclass(frozen=True, slots=True)
class TaskErrorView:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class RowErrorView:
    field: str | None
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class RowView:
    row: int
    status: str
    action: str | None
    values: dict[str, Any]
    errors: list[RowErrorView]


@dataclass(frozen=True, slots=True)
class ValidationTotals:
    total: int
    valid: int
    errors: int
    create: int
    update: int
    unchanged: int


@dataclass(frozen=True, slots=True)
class CommitTotals:
    total: int
    create: int
    update: int
    unchanged: int
    skipped: int


@dataclass(frozen=True, slots=True)
class ImportView:
    id: int
    kind: str
    kind_label: str
    file_name: str
    phase: ImportPhase
    created_at: datetime
    progress_done: int
    progress_total: int | None
    validation: ValidationTotals | None
    commit: CommitTotals | None
    can_commit: bool
    error: TaskErrorView | None
    rows: list[RowView]
    commit_rows: list[RowView]


# ------------------------------------------------------------------------------------
# Tiện ích.
# ------------------------------------------------------------------------------------


def _handler(kind: str) -> ImportHandler:
    handler = registry.handler_for(kind)
    if handler is None:
        raise DomainError(ErrorCode.TASK_KIND_UNKNOWN)
    return handler


def _usable(handler: ImportHandler | None, role: object) -> bool:
    """Vai trò `role` dùng được loại này (`ImportHandler.usable_by`). Loại không còn
    đăng ký (lần import cũ): chỉ Điều độ/Quản trị."""
    if handler is None:
        return role == Role.DISPATCHER_ADMIN
    return handler.usable_by(role)


def _handler_for_role(kind: str, role: object) -> ImportHandler | None:
    """Handler của loại `kind`; None khi chưa đăng ký. Đã đăng ký mà vai trò không dùng
    được: 403 `PERMISSION_DENIED`."""
    handler = registry.handler_for(kind)
    if handler is not None and not handler.usable_by(role):
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    return handler


def list_kinds(role: object) -> list[ImportKind]:
    """Các loại import đã đăng ký mà vai trò `role` dùng được, theo `kind`, kèm các cột
    của file mẫu (theo thứ tự mẫu). Chỉ đọc."""
    return [
        ImportKind(
            kind=h.kind,
            label=h.label,
            columns=tuple(
                ImportKindColumn(field=c.field, header=c.header, required=c.required)
                for c in h.columns
            ),
        )
        for h in registry.registered()
        if h.usable_by(role)
    ]


def _error_dicts(errors: Sequence[FieldError]) -> list[dict[str, Any]]:
    return [
        {"field": error.field, "code": error.code, "message": error.message}
        for error in errors
    ]


def _row_result(
    row: ImportRow,
    action: RowAction | None,
    errors: Sequence[FieldError],
) -> dict[str, Any]:
    return {
        "row": row.row,
        "status": RowStatus.ERROR if errors else RowStatus.VALID,
        "action": None if errors else action,
        "values": dict(row.values),
        "errors": _error_dicts(errors),
    }


def _checked(
    handler: ImportHandler,
    rows: Sequence[ImportRow],
    snapshot: Any,
) -> list[RowCheck]:
    checks = list(handler.validate(rows, snapshot))
    if [check.row for check in checks] != [row.row for row in rows]:
        msg = (
            f"validate() của import {handler.kind} phải trả đúng một RowCheck cho mỗi "
            "dòng, theo thứ tự."
        )
        raise AssertionError(msg)
    for check in checks:
        if check.valid and check.action is None:
            msg = f"Import {handler.kind}: dòng {check.row} hợp lệ mà không có action."
            raise AssertionError(msg)
    return checks


def _merged_errors(
    handler: ImportHandler,
    cell_errors: dict[str, str],
    check: RowCheck,
) -> list[FieldError]:
    """Lỗi đổi kiểu ô thắng lỗi của handler ở cùng trường (handler thấy ô đó là None
    nên sẽ báo "Bắt buộc nhập."); xếp theo thứ tự cột, lỗi không thuộc trường ở cuối."""
    errors = [FieldError(field, message) for field, message in cell_errors.items()]
    errors += [error for error in check.errors if error.field not in cell_errors]
    order = {column.field: index for index, column in enumerate(handler.columns)}
    return sorted(errors, key=lambda error: order.get(error.field or "", len(order)))


# ------------------------------------------------------------------------------------
# Pha kiểm.
# ------------------------------------------------------------------------------------


@entrypoint
def _enqueue_validate(actor: Actor, payload: dict[str, Any]) -> int:
    return tasks.enqueue(VALIDATE_TASK, payload, actor)


def start_import(
    actor: Actor,
    kind: str,
    upload: Upload,
    *,
    role: object,
) -> ImportView:
    """Đọc file ngay trong request rồi xếp task kiểm; trả lần import (`VALIDATING`).

    Loại chưa đăng ký: 422 `VALIDATION_ERROR` ở `kind`. Vai trò `role` không dùng được
    loại này: 403 `PERMISSION_DENIED` (trước khi đọc file). File sai mẫu: 422
    `IMPORT_TEMPLATE_MISMATCH`. Quá giới hạn: 422 `IMPORT_TOO_LARGE`.
    """
    handler = _handler_for_role(kind, role)
    if handler is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields={"kind": [KIND_UNKNOWN]})
    max_bytes = settings.MIS_IMPORT_MAX_BYTES
    # Kiểm dung lượng trước khi đọc file vào bộ nhớ.
    if upload.size is not None and upload.size > max_bytes:
        raise reader.too_many_bytes(max_bytes)
    rows = reader.read_rows(
        handler,
        upload.name,
        upload.read(),
        max_rows=settings.MIS_IMPORT_MAX_ROWS,
        max_bytes=max_bytes,
    )
    payload = {
        "kind": handler.kind,
        "file_name": upload.name or "",
        "rows": [
            {
                "row": row.row,
                "values": row.values,
                "raw": row.raw,
                "cell_errors": row.cell_errors,
            }
            for row in rows
        ],
    }
    import_id = _enqueue_validate(actor, payload)
    return get_import(import_id, role=role)


@entrypoint
def _validate_rows(
    kind: str,
    rows: tuple[ImportRow, ...],
    context: ImportContext,
) -> list[RowCheck]:
    """Snapshot và kiểm trong một transaction (đọc nhất quán), ép chỉ đọc: handler lỡ
    ghi thì PostgreSQL từ chối (25006) và task kiểm `FAILED`.

    `SET TRANSACTION READ ONLY` chạy trong một savepoint rồi rollback savepoint đó:
    rollback trả chế độ đọc-ghi, nên cùng một cách chạy được cả khi `@entrypoint` mở
    transaction (worker) lẫn khi nó chỉ mở savepoint (test trong `TestCase`).
    """
    handler = _handler(kind)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        checks = _checked(handler, rows, handler.take_snapshot(context))
        transaction.set_rollback(True)
    return checks


def _validation_result(
    handler: ImportHandler,
    payload_rows: Sequence[dict[str, Any]],
    rows: Sequence[ImportRow],
    checks: Sequence[RowCheck],
) -> dict[str, Any]:
    results = []
    actions = dict.fromkeys(RowAction, 0)
    for payload_row, row, check in zip(payload_rows, rows, checks, strict=True):
        errors = _merged_errors(handler, payload_row.get("cell_errors") or {}, check)
        results.append(_row_result(row, check.action, errors))
        if not errors and check.action is not None:
            actions[check.action] += 1
    valid = sum(1 for result in results if result["status"] == RowStatus.VALID)
    return {
        "totals": {
            "total": len(results),
            "valid": valid,
            "errors": len(results) - valid,
            "create": actions[RowAction.CREATE],
            "update": actions[RowAction.UPDATE],
            "unchanged": actions[RowAction.UNCHANGED],
        },
        "rows": results,
    }


def run_validate(ctx: tasks.TaskContext) -> dict[str, Any]:
    """Handler của task `IMPORT_VALIDATE` (đăng ký ở `CommonConfig.ready()`)."""
    handler = _handler(ctx.payload["kind"])
    payload_rows = ctx.payload["rows"]
    rows = tuple(
        ImportRow(row=item["row"], values=item["values"]) for item in payload_rows
    )
    ctx.report_progress(0, len(rows))
    context = ImportContext(
        import_id=ctx.task_id,
        file_name=ctx.payload.get("file_name") or "",
    )
    checks = _validate_rows(handler.kind, rows, context)
    result = _validation_result(handler, payload_rows, rows, checks)
    ctx.report_progress(len(rows), len(rows))
    return result


# ------------------------------------------------------------------------------------
# Pha ghi.
# ------------------------------------------------------------------------------------


def _import_tasks(import_id: int):
    return BackgroundTask.objects.filter(pk=import_id, kind=VALIDATE_TASK)


def _latest_commit(import_id: int) -> BackgroundTask | None:
    return (
        BackgroundTask.objects.filter(kind=COMMIT_TASK, payload__import_id=import_id)
        .order_by("-id")
        .first()
    )


def _commit_refusal(
    validate_status: str,
    valid_rows: int,
    commit_status: str | None,
) -> ErrorCode | None:
    """Lý do không xếp được lần ghi; None là xếp được."""
    if validate_status != TaskStatus.SUCCEEDED:
        return ErrorCode.IMPORT_NOT_READY
    if commit_status is not None and commit_status != TaskStatus.FAILED:
        return ErrorCode.IMPORT_NOT_READY
    if valid_rows == 0:
        return ErrorCode.IMPORT_NO_VALID_ROWS
    return None


@entrypoint
def commit_import(actor: Actor, import_id: int, *, role: object) -> ImportView:
    """Xếp task ghi cho lần import `import_id` (docstring module, bước 3). Không có lần
    import, hay vai trò `role` không dùng được loại của nó: 404. Khóa dòng task kiểm,
    nên hai lần bấm đồng thời đi lần lượt: lần sau thấy lần ghi đang chờ và nhận 409
    `IMPORT_NOT_READY`. Handler có `refuse_commit` (vd. 409 `BLOCKS_BUSY` của tồn bãi)
    được hỏi sau các kiểm đó, với các dòng hợp lệ; từ chối thì không xếp gì."""
    task = (
        _import_tasks(import_id)
        .select_for_update()
        .annotate(import_kind=KT("payload__kind"))
        .defer("payload")
        .first()
    )
    handler = None if task is None else registry.handler_for(task.import_kind)
    if task is None or not _usable(handler, role):
        raise DomainError(ErrorCode.NOT_FOUND)
    latest = _latest_commit(import_id)
    valid = ((task.result or {}).get("totals") or {}).get("valid", 0)
    refusal = _commit_refusal(
        task.status,
        valid,
        None if latest is None else latest.status,
    )
    if refusal is not None:
        raise DomainError(refusal)
    if handler is not None and handler.refuse_commit is not None:
        handler.refuse_commit(
            tuple(
                ImportRow(row=item["row"], values=item["values"])
                for item in (task.result or {}).get("rows", [])
                if item["status"] == RowStatus.VALID
            ),
        )
    tasks.enqueue(COMMIT_TASK, {"import_id": import_id}, actor)
    return get_import(import_id, role=role)


def _skip_reasons(error: DomainError) -> list[FieldError]:
    """Lỗi của một dòng bị hàm lõi từ chối.

    - Có `hc_violations` (409 `HC_VIOLATION`): mỗi HC một lỗi, `code` là mã HC, câu của
      nhân HC; gắn vào trường của lỗi khi `fields` có đúng một trường, không thì None.
    - Có `fields`: theo trường, cùng mã của lỗi.
    - Còn lại: câu của lỗi, không thuộc trường nào.
    """
    if error.hc_violations:
        field = next(iter(error.fields)) if len(error.fields) == 1 else None
        return [
            FieldError(field, violation["message"], violation["code"])
            for violation in error.hc_violations
        ]
    if error.fields:
        return [
            FieldError(field, message, error.code)
            for field, messages in error.fields.items()
            for message in messages
        ]
    return [FieldError(None, error.message, error.code)]


def _format_count(value: int) -> str:
    """Số có dấu chấm ngăn hàng nghìn (1.000)."""
    return f"{value:,}".replace(",", ".")


def _aborted(row: int, written: int = 0) -> DomainError:
    """`IMPORT_ABORTED` của lần ghi dừng ở dòng `row`; `written`: số dòng đã ghi trong
    các lô đã ghi (luôn 0 với lần ghi một transaction)."""
    if written == 0:
        tail = "Chưa dòng nào được ghi."
    else:
        tail = f"Đã ghi {_format_count(written)} dòng, bấm Thử lại để ghi tiếp."
    return DomainError(
        ErrorCode.IMPORT_ABORTED,
        message=f"Import dừng ở dòng {row}. {tail}",
    )


class _RowAbortedError(Exception):
    """Lỗi bất ngờ ở dòng `row` (đã ghi log kèm traceback): dừng lần ghi; transaction
    đang mở rollback khi lỗi đi qua `@entrypoint`."""

    def __init__(self, row: int) -> None:
        super().__init__(row)
        self.row = row


def _write_rows(
    handler: ImportHandler,
    actor: Actor,
    rows: Sequence[ImportRow],
    snapshot: Any,
) -> list[dict[str, Any]]:
    """Kiểm lại `rows` trên `snapshot` rồi ghi từng dòng hợp lệ trong savepoint riêng
    (docstring module, bước 4); trả kết quả từng dòng theo thứ tự `rows`. Lỗi bất ngờ:
    `_RowAbortedError`. Deadlock, khóa bận: ném lại để `@entrypoint` chạy lại cả lời
    gọi."""
    checks = _checked(handler, rows, snapshot)
    results = []
    for row, check in zip(rows, checks, strict=True):
        if not check.valid:
            results.append(_row_result(row, None, check.errors))
            continue
        try:
            with transaction.atomic():
                # Giá trị lạ (không phải RowAction) là lỗi bất ngờ của dòng này.
                action = RowAction(handler.commit_row(actor, row, snapshot))
        except DomainError as error:
            results.append(_row_result(row, None, _skip_reasons(error)))
            continue
        except DatabaseError as error:
            if sqlstate(error) in RETRYABLE_SQLSTATES:
                raise
            logger.exception("Import %s: dòng %s gặp lỗi CSDL.", handler.kind, row.row)
            raise _RowAbortedError(row.row) from error
        except Exception as error:
            logger.exception(
                "Import %s: dòng %s gặp lỗi bất ngờ.",
                handler.kind,
                row.row,
            )
            raise _RowAbortedError(row.row) from error
        results.append(_row_result(row, action, ()))
    return results


def _commit_result(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Kết quả của lần ghi (lưu vào `result` của task ghi): tổng theo hành động và kết
    quả từng dòng."""
    actions = dict.fromkeys(RowAction, 0)
    skipped = 0
    for item in results:
        if item["status"] == RowStatus.ERROR:
            skipped += 1
        else:
            actions[RowAction(item["action"])] += 1
    return {
        "totals": {
            "total": len(results),
            "create": actions[RowAction.CREATE],
            "update": actions[RowAction.UPDATE],
            "unchanged": actions[RowAction.UNCHANGED],
            "skipped": skipped,
        },
        "rows": list(results),
    }


@entrypoint
def _commit_rows(
    actor: Actor,
    kind: str,
    rows: tuple[ImportRow, ...],
    context: ImportContext,
) -> dict[str, Any]:
    """Lần ghi một transaction (handler không ghi theo lô): kiểm lại trên snapshot mới
    rồi ghi từng dòng (docstring module, bước 4). Trả kết quả từng dòng và tổng."""
    handler = _handler(kind)
    try:
        results = _write_rows(handler, actor, rows, handler.take_snapshot(context))
    except _RowAbortedError as error:
        raise _aborted(error.row) from error
    return _commit_result(results)


def _committed_batches(import_id: int) -> list[ImportCommitBatch]:
    """Các lô đã ghi của lần import, theo số lô."""
    return list(
        ImportCommitBatch.objects.filter(import_task_id=import_id).order_by("batch_no"),
    )


def _committed_rows(batches: Sequence[ImportCommitBatch]) -> set[int]:
    """Số dòng (trong file) đã nằm trong một lô đã ghi."""
    return {item["row"] for batch in batches for item in batch.rows}


def _written_count(batches: Sequence[ImportCommitBatch]) -> int:
    """Số dòng đã ghi trong các lô đã ghi (mọi lần chạy): không tính dòng bị bỏ
    (`ERROR`)."""
    return sum(
        1
        for batch in batches
        for item in batch.rows
        if item["status"] != RowStatus.ERROR
    )


@entrypoint
def _commit_batch(  # noqa: PLR0913 (một lô của lần import, gọi bằng tên)
    actor: Actor,
    *,
    import_id: int,
    kind: str,
    rows: tuple[ImportRow, ...],
    file_rows: tuple[ImportRow, ...],
    file_name: str,
) -> int:
    """Ghi một lô trong transaction riêng và đánh dấu `committed_at` (AD-20); trả số
    dòng vừa ghi (0 khi mọi dòng của lô đã nằm trong lô đã ghi).

    1. Khóa dòng task kiểm của lần import: hai lần chạy cùng lần import (lease hết hạn
       khi worker cũ còn chạy) ghi lần lượt; lần sau đọc lại các lô đã ghi trong khóa và
       bỏ các dòng đã có.
    2. `batches.begin(actor, file_rows, context)` nếu handler có (vd. tạo hoặc khóa
       VesselPlan của lần import, story 6.1), rồi `batches.lock(file_rows)` (vd. khóa
       mọi block của file), rồi mới snapshot (`ImportContext` gồm `import_id`,
       `file_name`), kiểm lại và ghi từng dòng (`_write_rows`).
    3. Bản ghi `ImportCommitBatch` (số lô kế tiếp, kết quả từng dòng) trong cùng
       transaction. Lỗi bất ngờ: `_RowAbortedError`, cả lô rollback, không có bản ghi.
    """
    handler = _handler(kind)
    if handler.batches is None:
        msg = f"Import {kind} không ghi theo lô."
        raise AssertionError(msg)
    list(_import_tasks(import_id).select_for_update().values_list("pk", flat=True))
    batches = _committed_batches(import_id)
    done = _committed_rows(batches)
    rows = tuple(row for row in rows if row.row not in done)
    if not rows:
        return 0
    context = ImportContext(import_id=import_id, file_name=file_name)
    if handler.batches.begin is not None:
        handler.batches.begin(actor, file_rows, context)
    handler.batches.lock(file_rows)
    results = _write_rows(handler, actor, rows, handler.take_snapshot(context))
    ImportCommitBatch.objects.create(
        import_task_id=import_id,
        batch_no=(batches[-1].batch_no if batches else 0) + 1,
        rows=results,
    )
    return len(rows)


@entrypoint
def _finish_batches(
    actor: Actor,
    *,
    import_id: int,
    kind: str,
    file_name: str,
) -> None:
    """Hook `batches.finish` của handler sau khi mọi lô đã ghi (story 6.1 phần A), trong
    transaction riêng: khóa dòng task kiểm của lần import trước (cùng bậc khóa với
    `_commit_batch`), rồi gọi hook. Handler không có hook thì không làm gì."""
    handler = _handler(kind)
    if handler.batches is None or handler.batches.finish is None:
        return
    list(_import_tasks(import_id).select_for_update().values_list("pk", flat=True))
    handler.batches.finish(
        actor,
        ImportContext(import_id=import_id, file_name=file_name),
    )


def _run_batches(
    ctx: tasks.TaskContext,
    handler: ImportHandler,
    import_id: int,
    rows: tuple[ImportRow, ...],
    file_name: str,
) -> dict[str, Any]:
    """Lần ghi theo lô (`CommitBatches`, AD-20).

    Sắp các dòng hợp lệ theo `order` của handler, bỏ các dòng đã nằm trong lô đã ghi
    (lần chạy trước: "Thử lại", hay lease hết hạn), chia lô `MIS_IMPORT_COMMIT_BATCH`
    dòng, mỗi lô một lời gọi `_commit_batch` (một transaction); báo tiến độ sau mỗi lô.
    Lỗi bất ngờ ở dòng r: `IMPORT_ABORTED` "Import dừng ở dòng r. Đã ghi n dòng, bấm Thử
    lại để ghi tiếp." (n: số dòng đã ghi trong mọi lô đã ghi, kể cả của lần chạy trước,
    không tính dòng bị bỏ; n = 0 thì câu cũ). Xong mọi lô (kể cả khi lần chạy này không
    còn lô nào phải ghi) thì gọi hook `finish` của handler (`_finish_batches`); kết quả
    gộp mọi lô, theo số dòng.
    """
    if handler.batches is None:
        msg = f"Import {handler.kind} không ghi theo lô."
        raise AssertionError(msg)
    ordered = tuple(sorted(rows, key=handler.batches.order))
    size = settings.MIS_IMPORT_COMMIT_BATCH
    done = _committed_rows(_committed_batches(import_id))
    pending = [row for row in ordered if row.row not in done]
    ctx.report_progress(len(rows) - len(pending), len(rows))
    for start in range(0, len(pending), size):
        try:
            _commit_batch(
                ctx.actor,
                import_id=import_id,
                kind=handler.kind,
                rows=tuple(pending[start : start + size]),
                file_rows=ordered,
                file_name=file_name,
            )
        except _RowAbortedError as error:
            written = _written_count(_committed_batches(import_id))
            raise _aborted(error.row, written) from error
        done = _committed_rows(_committed_batches(import_id))
        ctx.report_progress(sum(1 for row in rows if row.row in done), len(rows))
    if handler.batches.finish is not None:
        _finish_batches(
            ctx.actor,
            import_id=import_id,
            kind=handler.kind,
            file_name=file_name,
        )
    results = [item for batch in _committed_batches(import_id) for item in batch.rows]
    return _commit_result(sorted(results, key=lambda item: item["row"]))


def run_commit(ctx: tasks.TaskContext) -> dict[str, Any]:
    """Handler của task `IMPORT_COMMIT` (đăng ký ở `CommonConfig.ready()`)."""
    import_id = ctx.payload["import_id"]
    validate = _import_tasks(import_id).only("payload", "result", "status").first()
    if validate is None or validate.status != TaskStatus.SUCCEEDED:
        raise DomainError(ErrorCode.IMPORT_NOT_READY)
    rows = tuple(
        ImportRow(row=item["row"], values=item["values"])
        for item in validate.result["rows"]
        if item["status"] == RowStatus.VALID
    )
    handler = _handler(validate.payload["kind"])
    file_name = validate.payload.get("file_name") or ""
    if handler.batches is not None:
        return _run_batches(ctx, handler, import_id, rows, file_name)
    ctx.report_progress(0, len(rows))
    context = ImportContext(import_id=import_id, file_name=file_name)
    result = _commit_rows(ctx.actor, handler.kind, rows, context)
    ctx.report_progress(len(rows), len(rows))
    return result


def register_tasks() -> None:
    """Đăng ký hai loại việc nền của pipeline (`CommonConfig.ready()`)."""
    tasks.register(VALIDATE_TASK)(run_validate)
    tasks.register(COMMIT_TASK)(run_commit)


# ------------------------------------------------------------------------------------
# Đọc.
# ------------------------------------------------------------------------------------


def _phase(validate_status: str, commit_status: str | None) -> ImportPhase:
    if validate_status in {TaskStatus.QUEUED, TaskStatus.RUNNING}:
        return ImportPhase.VALIDATING
    if validate_status == TaskStatus.FAILED:
        return ImportPhase.FAILED
    if commit_status is None:
        return ImportPhase.VALIDATED
    if commit_status in {TaskStatus.QUEUED, TaskStatus.RUNNING}:
        return ImportPhase.COMMITTING
    if commit_status == TaskStatus.SUCCEEDED:
        return ImportPhase.COMMITTED
    return ImportPhase.FAILED


def _rows(result: dict[str, Any] | None) -> list[RowView]:
    return [
        RowView(
            row=item["row"],
            status=item["status"],
            action=item["action"],
            values=item["values"],
            errors=[RowErrorView(**error) for error in item["errors"]],
        )
        for item in (result or {}).get("rows", [])
    ]


def _task_error(task: BackgroundTask | None) -> TaskErrorView | None:
    if task is None or task.status != TaskStatus.FAILED or not task.error:
        return None
    return TaskErrorView(code=task.error["code"], message=task.error["message"])


def get_import(import_id: int, *, role: object) -> ImportView:
    """Một lần import: task kiểm gộp task ghi mới nhất. Không phải lần import, hay vai
    trò `role` không dùng được loại của nó: 404. Chỉ đọc."""
    task = (
        _import_tasks(import_id)
        .annotate(import_kind=KT("payload__kind"), file_name=KT("payload__file_name"))
        .defer("payload")
        .first()
    )
    if task is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    handler = registry.handler_for(task.import_kind)
    if not _usable(handler, role):
        raise DomainError(ErrorCode.NOT_FOUND)
    latest = _latest_commit(import_id)
    commit_status = None if latest is None else latest.status
    phase = _phase(task.status, commit_status)
    current = task if latest is None else latest
    validation = None
    if task.status == TaskStatus.SUCCEEDED and task.result:
        validation = ValidationTotals(**task.result["totals"])
    commit = None
    if latest is not None and latest.status == TaskStatus.SUCCEEDED and latest.result:
        commit = CommitTotals(**latest.result["totals"])
    return ImportView(
        id=task.pk,
        kind=task.import_kind,
        kind_label=handler.label if handler is not None else task.import_kind,
        file_name=task.file_name or "",
        phase=phase,
        created_at=task.created_at,
        progress_done=current.progress_done,
        progress_total=current.progress_total,
        validation=validation,
        commit=commit,
        can_commit=_commit_refusal(
            task.status,
            0 if validation is None else validation.valid,
            commit_status,
        )
        is None,
        error=_task_error(current),
        rows=_rows(task.result if validation is not None else None),
        commit_rows=_rows(latest.result if commit is not None else None),
    )


# ------------------------------------------------------------------------------------
# File tải về.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Download:
    file_name: str
    content: bytes
    content_type: str = workbook.XLSX_CONTENT_TYPE


def _error_text(handler: ImportHandler, errors: Sequence[dict[str, Any]]) -> str:
    parts = []
    for error in errors:
        column = handler.column(error["field"]) if error["field"] else None
        prefix = f"{column.header}: " if column is not None else ""
        parts.append(f"{prefix}{error['message']}")
    return "; ".join(parts)


def error_workbook(import_id: int, *, role: object) -> Download:
    """File xlsx các dòng lỗi của cả hai pha (lỗi kiểm, và dòng bị bỏ ở lần ghi xong gần
    nhất), theo số dòng. Không phải lần import, hay vai trò `role` không dùng được loại
    của nó: 404. Chưa kiểm xong: 409 `IMPORT_NOT_READY`. Chỉ đọc."""
    task = _import_tasks(import_id).first()
    if task is None or not _usable(registry.handler_for(task.payload["kind"]), role):
        raise DomainError(ErrorCode.NOT_FOUND)
    if task.status != TaskStatus.SUCCEEDED or not task.result:
        raise DomainError(ErrorCode.IMPORT_NOT_READY)
    handler = _handler(task.payload["kind"])
    raw = {item["row"]: item["raw"] for item in task.payload["rows"]}
    failed = [item for item in task.result["rows"] if item["status"] == RowStatus.ERROR]
    latest = _latest_commit(import_id)
    if latest is not None and latest.status == TaskStatus.SUCCEEDED and latest.result:
        failed += [
            item for item in latest.result["rows"] if item["status"] == RowStatus.ERROR
        ]
    lines = [
        (item["row"], raw.get(item["row"], {}), _error_text(handler, item["errors"]))
        for item in sorted(failed, key=lambda item: item["row"])
    ]
    return Download(
        file_name=f"loi-import-{import_id}.xlsx",
        content=workbook.errors(handler, lines),
    )


def template_workbook(kind: str, *, role: object) -> Download:
    """File mẫu xlsx của một loại import; loại chưa đăng ký: 404; vai trò `role` không
    dùng được loại này: 403 `PERMISSION_DENIED`. Chỉ đọc."""
    handler = _handler_for_role(kind, role)
    if handler is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    slug = handler.kind.lower().replace("_", "-")
    return Download(
        file_name=f"mau-import-{slug}.xlsx",
        content=workbook.template(handler),
    )
