"""Pipeline import chung (story 2.10 phần B, `mis/common/imports/pipeline.py`): hai pha
VALIDATE/COMMIT qua worker, đọc trạng thái, file tải về, các mã 409.

Handler giả `TEST_ITEMS` chỉ đăng ký trong test: mỗi dòng (tên, số lượng) là một User
`imp-{tên}`. Hành vi chọn theo tên:
- `flip`: hợp lệ ở pha kiểm, lỗi khi kiểm lại nếu đã có User `imp-blocker`;
- `refuse`: hàm ghi ném `DomainError` (dòng bị bỏ);
- `crash`: hàm ghi ném `RuntimeError` (dừng cả lần ghi).
Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task`.
"""

from __future__ import annotations

import dataclasses
import io
import logging
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from openpyxl import load_workbook

from mis.audit.models import AuditEntry
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CellType
from mis.common.imports import Column
from mis.common.imports import FieldError
from mis.common.imports import ImportContext
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.imports import pipeline
from mis.common.imports import register
from mis.common.imports import registry
from mis.common.imports.cells import INTEGER_INVALID
from mis.common.imports.pipeline import COMMIT_TASK
from mis.common.models import BackgroundTask
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus
from mis.common.tests.import_helpers import URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import csv_bytes
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import read_xlsx
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.common.tests.test_entrypoint import raise_sqlstate
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

User = get_user_model()

KIND = "TEST_ITEMS"
PREFIX = "imp-"
REQUIRED = "Bắt buộc nhập."
NOT_POSITIVE = "Số lượng phải lớn hơn 0."
BLOCKED = "Hàng này vừa bị chặn."
REFUSED = "Không ghi được hàng này."
HEADER = ["Tên hàng", "Số lượng"]

# Tác nhân mà `commit_row` nhận ở mỗi dòng.
commit_actors: list[Actor] = []
# Tên hàng -> SQLSTATE mà `commit_row` ném ra ở lần gặp đầu tiên (deadlock, khóa bận).
SQLSTATE_ONCE = {"deadlock": "40P01", "busy": "55P03"}
sqlstate_raised: set[str] = set()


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
        name, qty = row.values.get("name"), row.values.get("qty")
        errors = []
        if name is None:
            errors.append(FieldError("name", REQUIRED))
        if qty is None:
            errors.append(FieldError("qty", REQUIRED))
        elif qty <= 0:
            errors.append(FieldError("qty", NOT_POSITIVE))
        if name == "flip" and f"{PREFIX}blocker" in existing:
            errors.append(FieldError("name", BLOCKED))
        if errors:
            checks.append(RowCheck(row=row.row, action=None, errors=tuple(errors)))
            continue
        action = (
            RowAction.UNCHANGED if f"{PREFIX}{name}" in existing else RowAction.CREATE
        )
        checks.append(RowCheck(row=row.row, action=action))
    return checks


def _commit_row(actor: Actor, row, existing: set[str]) -> RowAction:
    commit_actors.append(actor)
    name = row.values["name"]
    if name == "crash":
        msg = "lỗi bất ngờ của handler"
        raise RuntimeError(msg)
    if name == "refuse":
        raise DomainError(ErrorCode.INVALID_TRANSITION, message=REFUSED)
    if name == "weird":
        return "DONE"  # type: ignore[return-value] (không phải RowAction)
    if name in SQLSTATE_ONCE and name not in sqlstate_raised:
        sqlstate_raised.add(name)
        raise_sqlstate(SQLSTATE_ONCE[name])
    _, created = User.objects.get_or_create(
        username=f"{PREFIX}{name}",
        defaults={"role": Role.GATE},
    )
    return RowAction.CREATE if created else RowAction.UNCHANGED


HANDLER = ImportHandler(
    kind=KIND,
    label="Hàng thử",
    columns=(
        Column("name", "Tên hàng"),
        Column("qty", "Số lượng", CellType.INTEGER, hint="Lớn hơn 0."),
    ),
    snapshot=_snapshot,
    validate=_validate,
    commit_row=_commit_row,
)


@pytest.fixture(autouse=True)
def test_handler():
    register(HANDLER)
    commit_actors.clear()
    sqlstate_raised.clear()
    yield HANDLER
    registry.unregister(KIND)


@pytest.fixture
def dispatcher(db):
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def start(client: Client, rows: list[list[Any]], name: str = "hang.xlsx") -> int:
    data = (
        xlsx_bytes([HEADER, *rows])
        if name.endswith(".xlsx")
        else csv_bytes(
            [HEADER, *rows],
        )
    )
    response = upload(client, KIND, name, data)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    return response.json()["id"]


def validated(
    client: Client,
    rows: list[list[Any]],
    name: str = "hang.xlsx",
) -> int:
    import_id = start(client, rows, name)
    assert run_worker() == 1
    return import_id


def imported_users() -> list[str]:
    return sorted(_snapshot())


# ---------------------------------------------------------------------------
# Pha kiểm.
# ---------------------------------------------------------------------------


def test_upload_returns_202_with_the_import_id_and_validating_phase(admin):
    response = upload(admin, KIND, "hang.xlsx", xlsx_bytes([HEADER, ["gao", 1]]))

    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    task = BackgroundTask.objects.get()
    assert body["id"] == task.pk
    assert task.kind == "IMPORT_VALIDATE"
    assert task.status == TaskStatus.QUEUED
    assert (body["kind"], body["kind_label"], body["file_name"]) == (
        KIND,
        "Hàng thử",
        "hang.xlsx",
    )
    assert body["phase"] == "VALIDATING"
    assert body["validation"] is None
    assert body["can_commit"] is False
    assert "rows" not in body
    # Dòng trong payload đã đổi kiểu (không đọc lại file ở pha sau).
    assert task.payload["rows"] == [
        {
            "row": 2,
            "values": {"name": "gao", "qty": 1},
            "raw": {"name": "gao", "qty": 1},
            "cell_errors": {},
        },
    ]


def test_validate_phase_reports_each_row_and_writes_nothing(admin):
    UserFactory.create(username=f"{PREFIX}muoi", role=Role.GATE)
    users_before = User.objects.count()
    audit_before = AuditEntry.objects.count()
    import_id = start(
        admin,
        [["gao", 1], ["muoi", "2"], [None, "x"], ["duong", 0]],
    )

    assert run_worker() == 1

    assert User.objects.count() == users_before
    assert AuditEntry.objects.count() == audit_before
    body = get_import(admin, import_id)
    assert body["phase"] == "VALIDATED"
    assert (body["progress_done"], body["progress_total"]) == (4, 4)
    assert body["validation"] == {
        "total": 4,
        "valid": 2,
        "errors": 2,
        "create": 1,
        "update": 0,
        "unchanged": 1,
    }
    assert body["can_commit"] is True
    assert body["commit"] is None
    assert body["commit_rows"] == []
    assert body["rows"] == [
        {
            "row": 2,
            "status": "VALID",
            "action": "CREATE",
            "values": {"name": "gao", "qty": 1},
            "errors": [],
        },
        {
            "row": 3,
            "status": "VALID",
            "action": "UNCHANGED",
            "values": {"name": "muoi", "qty": 2},
            "errors": [],
        },
        {
            "row": 4,
            "status": "ERROR",
            "action": None,
            "values": {"name": None, "qty": None},
            # Lỗi đổi kiểu thắng "Bắt buộc nhập." của handler ở cùng trường.
            "errors": [
                {"field": "name", "code": "VALIDATION_ERROR", "message": REQUIRED},
                {
                    "field": "qty",
                    "code": "VALIDATION_ERROR",
                    "message": INTEGER_INVALID,
                },
            ],
        },
        {
            "row": 5,
            "status": "ERROR",
            "action": None,
            "values": {"name": "duong", "qty": 0},
            "errors": [
                {"field": "qty", "code": "VALIDATION_ERROR", "message": NOT_POSITIVE},
            ],
        },
    ]


def test_any_dispatcher_reads_an_import_started_by_another(admin):
    import_id = validated(admin, [["gao", 1]])
    other = Client()
    other.force_login(UserFactory.create(role=Role.DISPATCHER_ADMIN))

    assert get_import(other, import_id)["phase"] == "VALIDATED"


def test_id_that_is_not_an_import_is_404(admin):
    other_task = BackgroundTask.objects.create(kind=COMMIT_TASK, payload={})

    for path in (f"/{other_task.pk}", "/999999", f"/{other_task.pk}/errors"):
        response = admin.get(f"{URL}{path}")
        assert response.status_code == HTTPStatus.NOT_FOUND, path
    assert commit(admin, other_task.pk).status_code == HTTPStatus.NOT_FOUND


def test_unknown_kind_or_missing_file_is_422(admin):
    response = upload(admin, "KHONG_CO", "hang.csv", csv_bytes([HEADER]))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"kind": ["Loại import không có."]}
    missing = admin.post(URL, {"kind": KIND})
    assert missing.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert missing.json()["fields"] == {"file": ["Bắt buộc nhập."]}
    assert not BackgroundTask.objects.exists()


def test_upload_bigger_than_the_setting_is_refused_before_reading(admin, settings):
    settings.MIS_IMPORT_MAX_BYTES = 1024 * 1024

    response = upload(admin, KIND, "hang.csv", b"x" * (1024 * 1024 + 1))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "IMPORT_TOO_LARGE",
        "message": "File vượt giới hạn 1 MB.",
        "fields": {},
    }
    assert not BackgroundTask.objects.exists()


@dataclass
class UnreadableUpload:
    """File tải lên giả: `read()` bị gọi là test hỏng."""

    name: str
    size: int

    def read(self) -> bytes:
        msg = "start_import đọc file dù kích thước đã vượt giới hạn"
        raise AssertionError(msg)


def test_size_over_the_setting_is_refused_without_calling_read(dispatcher, settings):
    settings.MIS_IMPORT_MAX_BYTES = 1024

    with pytest.raises(DomainError) as caught:
        pipeline.start_import(
            Actor(kind=ActorKind.USER, id=dispatcher.pk),
            KIND,
            UnreadableUpload(name="hang.csv", size=1025),
            role=Role.DISPATCHER_ADMIN,
        )

    assert caught.value.code is ErrorCode.IMPORT_TOO_LARGE
    assert not BackgroundTask.objects.exists()


def test_upload_with_more_rows_than_the_setting_is_too_large(admin, settings):
    settings.MIS_IMPORT_MAX_ROWS = 3

    response = upload(
        admin,
        KIND,
        "hang.csv",
        csv_bytes([HEADER, *(["gao", "1"] for _ in range(4))]),
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["message"] == "File vượt giới hạn 3 dòng."


def test_validate_that_writes_is_refused_by_the_read_only_transaction(admin, caplog):
    def write_then_check(rows, snapshot):
        User.objects.create(username=f"{PREFIX}ghi-trong-pha-kiem", role=Role.GATE)
        return _validate(rows, snapshot)

    registry.unregister(KIND)
    register(
        ImportHandler(
            kind=KIND,
            label=HANDLER.label,
            columns=HANDLER.columns,
            snapshot=HANDLER.snapshot,
            validate=write_then_check,
            commit_row=HANDLER.commit_row,
        ),
    )
    import_id = start(admin, [["gao", 1]])

    with caplog.at_level(logging.ERROR):
        run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "FAILED"
    assert body["error"]["code"] == "TASK_HANDLER_FAILED"
    assert imported_users() == []
    # Transaction của test vẫn ghi được (savepoint chỉ đọc đã rollback).
    UserFactory.create(username=f"{PREFIX}sau-pha-kiem", role=Role.GATE)
    assert imported_users() == [f"{PREFIX}sau-pha-kiem"]


def test_validate_handler_crash_fails_the_import(admin, caplog):
    def explode(rows, snapshot):
        msg = "validate hỏng"
        raise RuntimeError(msg)

    registry.unregister(KIND)
    register(
        ImportHandler(
            kind=KIND,
            label=HANDLER.label,
            columns=HANDLER.columns,
            snapshot=HANDLER.snapshot,
            validate=explode,
            commit_row=HANDLER.commit_row,
        ),
    )
    import_id = start(admin, [["gao", 1]])

    with caplog.at_level(logging.ERROR):
        run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "FAILED"
    assert body["error"] == {
        "code": "TASK_HANDLER_FAILED",
        "message": ERROR_MESSAGES[ErrorCode.TASK_HANDLER_FAILED],
    }
    assert body["validation"] is None
    assert body["rows"] == []
    assert body["can_commit"] is False
    response = commit(admin, import_id)
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "IMPORT_NOT_READY"


# ---------------------------------------------------------------------------
# Pha ghi.
# ---------------------------------------------------------------------------


def test_commit_writes_valid_rows_as_system_on_behalf_of_the_committer(
    admin,
    dispatcher,
):
    import_id = validated(admin, [["gao", 1], ["muoi", 0], ["duong", 2]])

    response = commit(admin, import_id)

    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert response.json()["phase"] == "COMMITTING"
    assert response.json()["can_commit"] is False
    commit_task = BackgroundTask.objects.get(kind=COMMIT_TASK)
    assert commit_task.payload == {"import_id": import_id}
    assert commit_task.actor_id == dispatcher.pk
    assert imported_users() == []

    assert run_worker() == 1

    assert imported_users() == [f"{PREFIX}duong", f"{PREFIX}gao"]
    assert (
        commit_actors
        == [
            Actor(kind=ActorKind.SYSTEM, on_behalf_of=dispatcher.pk),
        ]
        * 2
    )
    body = get_import(admin, import_id)
    assert body["phase"] == "COMMITTED"
    assert (body["progress_done"], body["progress_total"]) == (2, 2)
    assert body["commit"] == {
        "total": 2,
        "create": 2,
        "update": 0,
        "unchanged": 0,
        "skipped": 0,
    }
    assert [
        (row["row"], row["status"], row["action"]) for row in body["commit_rows"]
    ] == [
        (2, "VALID", "CREATE"),
        (4, "VALID", "CREATE"),
    ]
    # Kết quả pha kiểm vẫn còn.
    assert [row["status"] for row in body["rows"]] == ["VALID", "ERROR", "VALID"]


def test_commit_before_validation_is_done_is_not_ready(admin):
    import_id = start(admin, [["gao", 1]])

    response = commit(admin, import_id)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "IMPORT_NOT_READY",
        "message": ERROR_MESSAGES[ErrorCode.IMPORT_NOT_READY],
        "fields": {},
    }
    assert not BackgroundTask.objects.filter(kind=COMMIT_TASK).exists()


def test_commit_with_no_valid_rows_is_refused(admin):
    import_id = validated(admin, [["gao", 0], [None, 1]])

    response = commit(admin, import_id)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "IMPORT_NO_VALID_ROWS",
        "message": ERROR_MESSAGES[ErrorCode.IMPORT_NO_VALID_ROWS],
        "fields": {},
    }
    assert get_import(admin, import_id)["can_commit"] is False


def test_second_commit_is_not_ready_while_queued_and_after_done(admin):
    import_id = validated(admin, [["gao", 1]])
    key = str(uuid4())
    first = commit(admin, import_id, key)
    assert first.status_code == HTTPStatus.ACCEPTED

    queued = commit(admin, import_id)
    # Cùng Idempotency-Key: trả lại phản hồi cũ, không xếp thêm việc.
    replay = commit(admin, import_id, key)
    run_worker()
    done = commit(admin, import_id)

    assert queued.status_code == HTTPStatus.CONFLICT
    assert queued.json()["code"] == "IMPORT_NOT_READY"
    assert replay.status_code == HTTPStatus.ACCEPTED
    assert replay.json() == first.json()
    assert done.status_code == HTTPStatus.CONFLICT
    assert done.json()["code"] == "IMPORT_NOT_READY"
    assert BackgroundTask.objects.filter(kind=COMMIT_TASK).count() == 1


def test_second_commit_is_not_ready_while_running(admin):
    import_id = validated(admin, [["gao", 1]])
    commit(admin, import_id)
    BackgroundTask.objects.filter(kind=COMMIT_TASK).update(status=TaskStatus.RUNNING)

    assert get_import(admin, import_id)["phase"] == "COMMITTING"
    assert commit(admin, import_id).json()["code"] == "IMPORT_NOT_READY"


def test_row_invalid_on_recheck_is_skipped_with_its_reason(admin):
    import_id = validated(admin, [["gao", 1], ["flip", 1], ["duong", 1]])
    assert get_import(admin, import_id)["validation"]["valid"] == 3  # noqa: PLR2004
    # Giữa hai pha, dữ liệu đổi: dòng 3 nay lỗi khi kiểm lại.
    UserFactory.create(username=f"{PREFIX}blocker", role=Role.GATE)

    commit(admin, import_id)
    run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "COMMITTED"
    assert imported_users() == [f"{PREFIX}blocker", f"{PREFIX}duong", f"{PREFIX}gao"]
    assert body["commit"]["skipped"] == 1
    assert body["commit_rows"][1] == {
        "row": 3,
        "status": "ERROR",
        "action": None,
        "values": {"name": "flip", "qty": 1},
        "errors": [{"field": "name", "code": "VALIDATION_ERROR", "message": BLOCKED}],
    }


def test_domain_error_of_one_row_skips_only_that_row(admin):
    import_id = validated(admin, [["gao", 1], ["refuse", 1], ["duong", 1]])

    commit(admin, import_id)
    run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "COMMITTED"
    assert imported_users() == [f"{PREFIX}duong", f"{PREFIX}gao"]
    assert body["commit_rows"][1] == {
        "row": 3,
        "status": "ERROR",
        "action": None,
        "values": {"name": "refuse", "qty": 1},
        "errors": [{"field": None, "code": "INVALID_TRANSITION", "message": REFUSED}],
    }


def test_unexpected_error_rolls_back_every_row_and_can_be_retried(admin, caplog):
    import_id = validated(admin, [["gao", 1], ["crash", 1], ["duong", 1]])
    audit_before = AuditEntry.objects.count()
    commit(admin, import_id)

    with caplog.at_level(logging.ERROR, logger="mis.common.imports.pipeline"):
        run_worker()

    assert imported_users() == []
    assert AuditEntry.objects.count() == audit_before
    task = BackgroundTask.objects.get(kind=COMMIT_TASK)
    assert task.status == TaskStatus.FAILED
    assert task.error == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 3. Chưa dòng nào được ghi.",
    }
    # Traceback chỉ vào log.
    assert any(
        record.exc_info and "dòng 3" in record.getMessage() for record in caplog.records
    )
    body = get_import(admin, import_id)
    assert body["phase"] == "FAILED"
    assert body["error"] == task.error
    assert body["commit"] is None
    assert body["can_commit"] is True

    retry = commit(admin, import_id)

    assert retry.status_code == HTTPStatus.ACCEPTED
    assert retry.json()["phase"] == "COMMITTING"
    assert BackgroundTask.objects.filter(kind=COMMIT_TASK).count() == 2  # noqa: PLR2004


@pytest.mark.parametrize("name", sorted(SQLSTATE_ONCE))
def test_deadlock_or_busy_lock_once_reruns_the_whole_commit(admin, name):
    import_id = validated(admin, [["gao", 1], [name, 1], ["duong", 1]])

    commit(admin, import_id)
    run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "COMMITTED", body["error"]
    assert imported_users() == sorted(
        f"{PREFIX}{item}" for item in ("gao", name, "duong")
    )
    # Lần chạy lại thấy CSDL như chưa ghi gì (lần đầu đã rollback): mọi dòng CREATE,
    # mỗi dòng một User.
    assert [(row["status"], row["action"]) for row in body["commit_rows"]] == [
        ("VALID", "CREATE"),
    ] * 3
    # Dòng 2 chạy ở cả hai lần, dòng 3 lỗi ở lần đầu, dòng 4 chỉ ở lần hai.
    assert len(commit_actors) == 5  # noqa: PLR2004


def test_commit_row_returning_a_non_action_aborts_at_that_row(admin):
    import_id = validated(admin, [["gao", 1], ["weird", 1]])

    commit(admin, import_id)
    run_worker()

    body = get_import(admin, import_id)
    assert body["phase"] == "FAILED"
    assert body["error"] == {
        "code": "IMPORT_ABORTED",
        "message": "Import dừng ở dòng 3. Chưa dòng nào được ghi.",
    }
    assert imported_users() == []


@pytest.mark.parametrize(
    "import_id",
    ["9" * 300, str(2**63), "0", "-1", "abc"],
    ids=["300-chu-so", "vuot-bigint", "khong", "am", "chu"],
)
@pytest.mark.parametrize("call", ["get", "commit", "errors"])
def test_import_id_out_of_range_is_422_not_500(admin, import_id, call):
    if call == "get":
        response = admin.get(f"{URL}/{import_id}")
    elif call == "commit":
        response = admin.post(
            f"{URL}/{import_id}/commit",
            headers={"Idempotency-Key": str(uuid4())},
        )
    else:
        response = admin.get(f"{URL}/{import_id}/errors")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert list(response.json()["fields"]) == ["import_id"]


# ---------------------------------------------------------------------------
# Loại import và file tải về.
# ---------------------------------------------------------------------------


def test_kinds_lists_every_registered_handler(admin):
    response = admin.get(f"{URL}/kinds")

    assert response.status_code == HTTPStatus.OK
    items = {item["kind"]: item for item in response.json()["items"]}
    assert items[KIND] == {
        "kind": KIND,
        "label": "Hàng thử",
        "columns": [
            {"field": "name", "header": "Tên hàng", "required": True},
            {"field": "qty", "header": "Số lượng", "required": True},
        ],
    }
    assert items["VESSEL_VISITS"]["label"] == "Tàu/chuyến"
    assert items["VESSEL_VISITS"]["columns"] == [
        {"field": "vessel_name", "header": "Tên tàu", "required": True},
        {"field": "voyage_no", "header": "Số chuyến", "required": True},
        {"field": "line", "header": "Hãng tàu", "required": True},
        {"field": "berth", "header": "Bến", "required": True},
        {"field": "eta", "header": "ETA", "required": True},
        {"field": "etb", "header": "ETB", "required": True},
        {"field": "etd", "header": "ETD", "required": True},
        {"field": "cutoff", "header": "Cut-off", "required": True},
    ]
    kinds = [item["kind"] for item in response.json()["items"]]
    assert kinds == sorted(kinds)


def test_template_has_only_headers_and_a_guide_sheet(admin):
    response = admin.get(f"{URL}/templates/{KIND}")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response["Content-Disposition"] == (
        'attachment; filename="mau-import-test-items.xlsx"'
    )
    sheets = read_xlsx(response.content)
    assert list(sheets) == ["Dữ liệu", "Hướng dẫn"]
    assert sheets["Dữ liệu"] == [HEADER]
    guide = sheets["Hướng dẫn"]
    assert guide[0] == ["Cột", "Tên trường API", "Bắt buộc", "Kiểu", "Định dạng"]
    assert guide[1] == ["Tên hàng", "name", "Có", "Chữ", "Chữ tự do."]
    assert guide[2] == [
        "Số lượng",
        "qty",
        "Có",
        "Số nguyên",
        "Số nguyên, vd. 1. Lớn hơn 0.",
    ]
    assert any("dd/mm/yyyy hh:mm" in str(line[0]) for line in guide[4:])
    # Cột chữ để định dạng Text (Excel không đổi "001" thành 1); cột số thì không.
    data = load_workbook(io.BytesIO(response.content))["Dữ liệu"]
    assert data.column_dimensions["A"].number_format == "@"
    assert data.column_dimensions["B"].number_format == "General"


def test_template_of_unknown_kind_is_404(admin):
    assert admin.get(f"{URL}/templates/KHONG_CO").status_code == HTTPStatus.NOT_FOUND


def test_errors_file_lists_error_rows_of_both_phases(admin):
    import_id = validated(
        admin,
        [["gao", 1], ["=1+1", "x"], ["refuse", 1], ["muoi", 0]],
        # CSV: ô "=1+1" là chữ (xlsx do openpyxl ghi sẽ thành công thức).
        "hang.csv",
    )
    commit(admin, import_id)
    run_worker()

    response = admin.get(f"{URL}/{import_id}/errors")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Disposition"] == (
        f'attachment; filename="loi-import-{import_id}.xlsx"'
    )
    sheets = read_xlsx(response.content)
    assert list(sheets) == ["Dòng lỗi"]
    assert sheets["Dòng lỗi"] == [
        ["Tên hàng", "Số lượng", "Dòng", "Lỗi"],
        # Giá trị như trong file đã tải lên; "=1+1" vẫn là chữ, không thành công thức.
        ["=1+1", "x", 3, f"Số lượng: {INTEGER_INVALID}"],
        ["refuse", "1", 4, REFUSED],
        ["muoi", "0", 5, f"Số lượng: {NOT_POSITIVE}"],
    ]


def test_errors_file_before_validation_is_done_is_not_ready(admin):
    import_id = start(admin, [["gao", 1]])

    response = admin.get(f"{URL}/{import_id}/errors")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "IMPORT_NOT_READY"


@pytest.mark.parametrize(
    "role",
    [Role.MANAGER, Role.CUSTOMER, Role.RTG_OPERATOR],
    ids=str,
)
def test_other_roles_are_denied_every_import_operation(role):
    client = Client()
    client.force_login(UserFactory.create(role=role))
    calls = [
        client.get(f"{URL}/kinds"),
        client.get(f"{URL}/templates/{KIND}"),
        upload(client, KIND, "hang.csv", csv_bytes([HEADER, ["gao", "1"]])),
        client.get(f"{URL}/1"),
        commit(client, 1),
        client.get(f"{URL}/1/errors"),
    ]

    assert [response.status_code for response in calls] == [HTTPStatus.FORBIDDEN] * 6
    assert not BackgroundTask.objects.exists()


# ---------------------------------------------------------------------------
# Loại theo vai trò, ngữ cảnh lần import, tên trong câu sai mẫu (story 3.5 phần A).
# ---------------------------------------------------------------------------


@pytest.fixture
def gate_client(db) -> Client:
    client = Client()
    client.force_login(UserFactory.create(username="cong", role=Role.GATE))
    return client


def test_gate_cannot_use_a_kind_without_gate_in_extra_roles(admin, gate_client):
    """GATE gọi được API import (ma trận quyền) nhưng loại không có GATE trong
    `extra_roles` thì: không có trong danh sách, file mẫu và tải lên 403, lần import
    của Điều độ/Quản trị 404."""
    import_id = validated(admin, [["gao", 1]])

    kinds = [item["kind"] for item in gate_client.get(f"{URL}/kinds").json()["items"]]
    calls = [
        gate_client.get(f"{URL}/templates/{KIND}"),
        upload(gate_client, KIND, "hang.csv", csv_bytes([HEADER, ["gao", "1"]])),
        gate_client.get(f"{URL}/{import_id}"),
        commit(gate_client, import_id),
        gate_client.get(f"{URL}/{import_id}/errors"),
    ]

    assert KIND not in kinds
    assert "VESSEL_VISITS" not in kinds
    assert [response.status_code for response in calls] == [
        HTTPStatus.FORBIDDEN,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
    ]
    assert calls[0].json()["code"] == "PERMISSION_DENIED"
    assert calls[1].json()["code"] == "PERMISSION_DENIED"
    assert BackgroundTask.objects.count() == 1
    # Điều độ/Quản trị vẫn dùng được.
    assert get_import(admin, import_id)["phase"] == "VALIDATED"


def test_kind_with_gate_in_extra_roles_is_usable_by_gate_and_dispatcher(
    admin,
    gate_client,
):
    registry.unregister(KIND)
    register(dataclasses.replace(HANDLER, extra_roles=frozenset({Role.GATE})))

    kinds = [item["kind"] for item in gate_client.get(f"{URL}/kinds").json()["items"]]
    import_id = validated(gate_client, [["gao", 1]])
    response = commit(gate_client, import_id)
    run_worker()

    assert KIND in kinds
    assert gate_client.get(f"{URL}/templates/{KIND}").status_code == HTTPStatus.OK
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert get_import(gate_client, import_id)["phase"] == "COMMITTED"
    assert get_import(admin, import_id)["phase"] == "COMMITTED"
    errors = gate_client.get(f"{URL}/{import_id}/errors")
    assert errors.status_code == HTTPStatus.OK
    assert imported_users() == [f"{PREFIX}gao"]


def test_import_of_a_kind_no_longer_registered_is_only_for_the_dispatcher(
    admin,
    gate_client,
):
    """Lần import cũ của loại đã gỡ đăng ký: Điều độ/Quản trị vẫn xem được, GATE 404
    (`_usable(None, role)`). Fixture `test_handler` không đăng ký lại sau khi gỡ, nên
    gỡ tạm rồi đăng ký lại trong `finally`."""
    import_id = validated(admin, [["gao", 1]])
    registry.unregister(KIND)
    try:
        admin_view = admin.get(f"{URL}/{import_id}")
        gate_view = gate_client.get(f"{URL}/{import_id}")
        gate_errors = gate_client.get(f"{URL}/{import_id}/errors")
    finally:
        register(HANDLER)

    assert admin_view.status_code == HTTPStatus.OK
    assert admin_view.json()["kind"] == KIND
    assert admin_view.json()["kind_label"] == KIND
    assert gate_view.status_code == HTTPStatus.NOT_FOUND
    assert gate_errors.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize(
    ("role", "usable"),
    [
        (Role.DISPATCHER_ADMIN, True),
        ("DISPATCHER_ADMIN", True),
        (Role.GATE, False),
        (Role.MANAGER, False),
        (None, False),
        ("KHONG_CO", False),
    ],
)
def test_usable_by_defaults_to_dispatcher_only(role, usable):
    assert HANDLER.usable_by(role) is usable


def test_handler_with_context_gets_the_import_id_and_file_name_in_both_phases(admin):
    """`wants_context`: pipeline gọi `snapshot(context)` ở pha kiểm và pha ghi, với id
    của lần import và tên file; handler cũ (`snapshot()`) không đổi."""
    seen: list[ImportContext] = []

    def snapshot(context: ImportContext) -> set[str]:
        seen.append(context)
        return _snapshot()

    registry.unregister(KIND)
    register(dataclasses.replace(HANDLER, snapshot=snapshot, wants_context=True))

    import_id = validated(admin, [["gao", 1]], "co hai quan.xlsx")
    commit(admin, import_id)
    run_worker()

    assert seen == [
        ImportContext(import_id=import_id, file_name="co hai quan.xlsx"),
        ImportContext(import_id=import_id, file_name="co hai quan.xlsx"),
    ]
    assert get_import(admin, import_id)["phase"] == "COMMITTED"


def test_template_name_replaces_the_label_in_the_mismatch_sentence(admin):
    registry.unregister(KIND)
    register(dataclasses.replace(HANDLER, template_name="hàng thử nghiệm"))

    response = upload(admin, KIND, "hang.csv", csv_bytes([["Khác"], ["x"]]))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IMPORT_TEMPLATE_MISMATCH"
    assert response.json()["message"] == (
        "File không đúng mẫu hàng thử nghiệm. Tải file mẫu."
    )
    # Không đặt `template_name` thì vẫn là nhãn.
    assert HANDLER.mismatch_name == "Hàng thử"
