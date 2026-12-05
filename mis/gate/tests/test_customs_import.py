"""I/O Matrix story 3.5 phần A: import cờ hải quan `CUSTOMS_STATUS` (`gate/imports.py`)
và quyền import của GATE.

Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task` (`import_helpers.run_worker`). Ghi theo lô dùng chung đã có
test ở `mis/common/tests/test_imports_batches.py`; điểm vào đổi cờ ở
`test_container_facts.py`.
"""

from __future__ import annotations

import dataclasses
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.test import Client

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.imports import ImportContext
from mis.common.imports import ImportRow
from mis.common.imports import registry
from mis.common.models import BackgroundTask
from mis.common.models import ImportCommitBatch
from mis.common.roles import Role
from mis.common.rules.reason import REASON_MAX_LENGTH
from mis.common.rules.slot import Slot
from mis.common.tests.import_helpers import URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import read_xlsx
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules.iso6346 import CHECK_DIGIT_WRONG
from mis.containers.rules.iso6346 import REQUIRED
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import Stage
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.gate import imports as gate_imports
from mis.gate import services
from mis.gate.rules import facts as facts_rules
from mis.identity.tests.factories import UserFactory
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

KIND = "CUSTOMS_STATUS"
HEADER = ["Số container", "Cờ hải quan"]
FILE = "co-hai-quan.xlsx"
ACTION = "CONTAINER_CUSTOMS_UPDATE"
MISMATCH = "File không đúng mẫu cờ hải quan. Tải file mẫu."
A = container_number(1)
B = container_number(2)
C = container_number(3)
D = container_number(4)


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480


@pytest.fixture
def gate_user(db) -> User:
    return UserFactory.create(username="cong.1", role=Role.GATE)


@pytest.fixture
def gate(gate_user) -> Client:
    client = Client()
    client.force_login(gate_user)
    return client


def client_for(role: Role) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


@pytest.fixture
def admin(db) -> Client:
    return client_for(Role.DISPATCHER_ADMIN)


def in_yard(number: str, **values: Any) -> Container:
    """Hàng nhập GP đang IN_YARD (không có ô), mặc định chưa thông quan."""
    return create_container(number, stage="IN_YARD", direction="IMPORT", **values)


def started(client: Client, rows: list[list[Any]], name: str = FILE):
    return upload(client, KIND, name, xlsx_bytes([HEADER, *rows]))


def validated(
    client: Client,
    rows: list[list[Any]],
    name: str = FILE,
) -> dict[str, Any]:
    response = started(client, rows, name)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, response.json()["id"])


def committed(client: Client, import_id: int) -> dict[str, Any]:
    response = commit(client, import_id)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, import_id)


def statuses(rows: list[dict[str, Any]]) -> list[tuple[int, str, str | None]]:
    return [(item["row"], item["status"], item["action"]) for item in rows]


def errors(item: dict[str, Any]) -> list[tuple[str | None, str]]:
    return [(error["field"], error["message"]) for error in item["errors"]]


def customs_of(number: str) -> str:
    return (
        Container.objects.exclude(stage__in=["DEPARTED", "VOID"])
        .get(
            number=number,
        )
        .customs_status
    )


def entries() -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=ACTION).order_by("pk"))


def reason_of(import_id: int, name: str = FILE) -> str:
    return f"Import cờ hải quan từ file {name} (lần import #{import_id})"


# ---------------------------------------------------------------------------
# Luồng chính.
# ---------------------------------------------------------------------------


def test_valid_rows_clear_customs_with_one_audit_entry_each(gate, gate_user):
    boxes = [in_yard(number) for number in (A, B, C)]

    checked = validated(gate, [[A, "Đủ"], [B, "Đủ"], [C, "Đủ"]])

    assert checked["validation"] == {
        "total": 3,
        "valid": 3,
        "errors": 0,
        "create": 0,
        "update": 3,
        "unchanged": 0,
    }
    assert statuses(checked["rows"]) == [
        (2, "VALID", "UPDATE"),
        (3, "VALID", "UPDATE"),
        (4, "VALID", "UPDATE"),
    ]
    # Pha kiểm không ghi gì.
    assert {customs_of(number) for number in (A, B, C)} == {"NOT_CLEARED"}
    assert not entries()

    body = committed(gate, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"] == {
        "total": 3,
        "create": 0,
        "update": 3,
        "unchanged": 0,
        "skipped": 0,
    }
    for box in boxes:
        facts = services.container_facts(box.pk)
        assert facts.customs_status == "CLEARED"
        assert "NOT_CLEARED" not in {reason.code for reason in facts.held_reasons}
    logged = entries()
    assert [entry.object_id for entry in logged] == [box.pk for box in boxes]
    for entry in logged:
        assert entry.reason == reason_of(checked["id"])
        assert entry.before == {"customs_status": "NOT_CLEARED"}
        assert entry.after == {"customs_status": "CLEARED", "import_id": checked["id"]}
        assert (entry.actor_kind, entry.on_behalf_of) == (
            ActorKind.SYSTEM,
            gate_user.pk,
        )
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 1


def test_same_flag_is_unchanged_and_writes_no_audit(gate):
    in_yard(A, customs_status="CLEARED")
    in_yard(B)

    checked = validated(gate, [[A, "Đủ"], [B, "Đủ"]])
    body = committed(gate, checked["id"])

    assert statuses(checked["rows"]) == [
        (2, "VALID", "UNCHANGED"),
        (3, "VALID", "UPDATE"),
    ]
    assert statuses(body["commit_rows"]) == [
        (2, "VALID", "UNCHANGED"),
        (3, "VALID", "UPDATE"),
    ]
    assert [entry.object_code for entry in entries()] == [B]


def test_flag_is_read_ignoring_case_and_extra_spaces(gate):
    in_yard(A, customs_status="CLEARED")
    in_yard(B)
    in_yard(C, customs_status="CLEARED")
    in_yard(D)

    checked = validated(
        gate,
        [[A, " chưa ĐỦ "], [B, "cleared"], [C, "Chưa    đủ"], [D, " CLEARED"]],
    )
    committed(gate, checked["id"])

    assert checked["validation"]["update"] == 4  # noqa: PLR2004
    assert [customs_of(number) for number in (A, B, C, D)] == [
        "NOT_CLEARED",
        "CLEARED",
        "NOT_CLEARED",
        "CLEARED",
    ]


def test_expected_visit_can_be_cleared(gate):
    box = create_container(A)

    body = committed(gate, validated(gate, [[A, "CLEARED"]])["id"])

    assert statuses(body["commit_rows"]) == [(2, "VALID", "UPDATE")]
    box.refresh_from_db()
    assert box.customs_status == "CLEARED"


# ---------------------------------------------------------------------------
# Lỗi ở xem trước (không ghi gì).
# ---------------------------------------------------------------------------


def test_wrong_check_digit_is_an_error_on_the_number_cell_only(gate):
    in_yard(A)

    checked = validated(gate, [["DMOU2000018", "Đủ"], [A, "Đủ"], ["", "Đủ"]])

    assert statuses(checked["rows"]) == [
        (2, "ERROR", None),
        (3, "VALID", "UPDATE"),
        (4, "ERROR", None),
    ]
    assert errors(checked["rows"][0]) == [("number", CHECK_DIGIT_WRONG)]
    assert errors(checked["rows"][2]) == [("number", REQUIRED)]


@pytest.mark.parametrize(
    "values",
    [
        {"stage": "ON_TRUCK"},
        {"stage": "DEPARTED", "exit_via": "GATE"},
        {"stage": "VOID"},
        None,
    ],
    ids=["on-truck", "departed", "void", "no-container"],
)
def test_number_without_an_open_visit_is_an_error(gate, values):
    if values is not None:
        create_container(A, direction="IMPORT", **values)

    checked = validated(gate, [[A, "Đủ"]])

    assert errors(checked["rows"][0]) == [("number", gate_imports.NO_OPEN_VISIT)]
    assert checked["validation"]["valid"] == 0


@pytest.mark.parametrize("flag", ["OK", None, "   ", "du", "NOT CLEARED"])
def test_blank_or_unknown_flag_is_an_error_listing_the_accepted_values(gate, flag):
    in_yard(A)

    checked = validated(gate, [[A, flag]])

    assert errors(checked["rows"][0]) == [
        ("customs_status", gate_imports.STATUS_INVALID),
    ]
    assert gate_imports.STATUS_INVALID == (
        "Cờ hải quan chỉ nhận Đủ, Chưa đủ, CLEARED hoặc NOT_CLEARED."
    )


def test_number_repeated_in_the_file_is_an_error_on_the_later_row(gate):
    for number in (A, B, C):
        in_yard(number)

    checked = validated(
        gate,
        [[A, "Đủ"], [B, "Đủ"], [C, "Đủ"], [format_number_display(A).lower(), "Đủ"]],
    )

    assert statuses(checked["rows"])[3] == (5, "ERROR", None)
    assert errors(checked["rows"][3]) == [("number", "Trùng số container với dòng 2.")]
    assert checked["validation"]["valid"] == 3  # noqa: PLR2004


def test_file_without_the_flag_column_is_a_template_mismatch(gate):
    response = upload(gate, KIND, FILE, xlsx_bytes([["Số container"], [A]]))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "IMPORT_TEMPLATE_MISMATCH",
        "message": MISMATCH,
        "fields": {"file": ["Thiếu cột: Cờ hải quan."]},
    }
    assert not BackgroundTask.objects.exists()


def test_template_has_the_two_columns(gate):
    response = gate.get(f"{URL}/templates/{KIND}")

    assert response.status_code == HTTPStatus.OK
    assert read_xlsx(response.content)["Dữ liệu"] == [HEADER]


# ---------------------------------------------------------------------------
# Lúc ghi.
# ---------------------------------------------------------------------------


def test_visit_closed_between_the_two_phases_skips_only_that_row(gate):
    in_yard(A)
    in_yard(B)
    checked = validated(gate, [[A, "Đủ"], [B, "Đủ"]])
    Container.objects.filter(number=A).update(stage="DEPARTED", exit_via="GATE")

    body = committed(gate, checked["id"])

    assert body["phase"] == "COMMITTED"
    assert statuses(body["commit_rows"]) == [(2, "ERROR", None), (3, "VALID", "UPDATE")]
    assert errors(body["commit_rows"][0]) == [("number", gate_imports.NO_OPEN_VISIT)]
    assert [entry.object_code for entry in entries()] == [B]
    sheet = read_xlsx(gate.get(f"{URL}/{checked['id']}/errors").content)["Dòng lỗi"]
    assert [line[2] for line in sheet[1:]] == [2]


def test_domain_error_of_the_entry_point_skips_the_row_into_the_errors_file(
    gate,
    monkeypatch,
):
    """Kiểm lại trên snapshot cũ vẫn thấy lượt mở: chỉ điểm vào bắt được lượt đã đóng
    (409 `INVALID_TRANSITION`), dòng bị bỏ, lỗi gắn về "Số container"."""
    in_yard(A)
    in_yard(B)
    checked = validated(gate, [[A, "Đủ"], [B, "Đủ"]])
    stale = gate_imports.snapshot(ImportContext(import_id=0, file_name=""))
    Container.objects.filter(number=A).update(stage="DEPARTED", exit_via="GATE")
    handler = registry.handler_for(KIND)
    assert handler is not None
    monkeypatch.setitem(
        registry._HANDLERS,  # noqa: SLF001
        KIND,
        dataclasses.replace(
            handler,
            snapshot=lambda context: dataclasses.replace(stale, context=context),
        ),
    )

    body = committed(gate, checked["id"])

    assert statuses(body["commit_rows"]) == [(2, "ERROR", None), (3, "VALID", "UPDATE")]
    [error] = body["commit_rows"][0]["errors"]
    assert (error["field"], error["code"]) == ("number", "INVALID_TRANSITION")
    assert error["message"] == facts_rules.customs_problem(A, Stage.DEPARTED)
    assert [entry.object_code for entry in entries()] == [B]
    sheet = read_xlsx(gate.get(f"{URL}/{checked['id']}/errors").content)["Dòng lỗi"]
    assert [line[2] for line in sheet[1:]] == [2]


def numbers(count: int) -> list[str]:
    return [container_number(serial) for serial in range(1, count + 1)]


def bulk_in_yard(count: int) -> list[str]:
    values = numbers(count)
    Container.objects.bulk_create(
        Container(number=number, stage="IN_YARD", direction="IMPORT", kind="GP")
        for number in values
    )
    return values


def test_unexpected_error_in_batch_two_then_retry_writes_each_flag_once(
    gate,
    monkeypatch,
):
    values = bulk_in_yard(250)
    checked = validated(gate, [[number, "Đủ"] for number in values])
    handler = registry.handler_for(KIND)
    assert handler is not None
    calls = {"n": 0}

    def crash_on_201(actor, item, snap):
        calls["n"] += 1
        if calls["n"] == 201:  # noqa: PLR2004 (dòng đầu của lô 2)
            msg = "lỗi bất ngờ"
            raise RuntimeError(msg)
        return gate_imports.commit_row(actor, item, snap)

    monkeypatch.setitem(
        registry._HANDLERS,  # noqa: SLF001
        KIND,
        dataclasses.replace(handler, commit_row=crash_on_201),
    )

    first = committed(gate, checked["id"])

    assert first["phase"] == "FAILED"
    assert first["error"]["code"] == "IMPORT_ABORTED"
    assert first["error"]["message"].startswith("Import dừng ở dòng ")
    assert first["error"]["message"].endswith(
        "Đã ghi 200 dòng, bấm Thử lại để ghi tiếp.",
    )
    assert Container.objects.filter(customs_status="CLEARED").count() == 200  # noqa: PLR2004
    assert len(entries()) == 200  # noqa: PLR2004
    [batch] = ImportCommitBatch.objects.filter(import_task_id=checked["id"])
    assert batch.committed_at is not None

    second = committed(gate, checked["id"])

    assert second["phase"] == "COMMITTED", second["error"]
    assert second["commit"]["update"] == 250  # noqa: PLR2004
    assert Container.objects.filter(customs_status="CLEARED").count() == 250  # noqa: PLR2004
    # Nhật ký không trùng: mỗi container đúng một dòng.
    logged = entries()
    assert len(logged) == 250  # noqa: PLR2004
    assert len({entry.object_id for entry in logged}) == 250  # noqa: PLR2004
    assert {entry.after["import_id"] for entry in logged} == {checked["id"]}


def test_one_thousand_rows_in_batches_of_200_call_the_core_once_per_row(
    gate,
    settings,
    monkeypatch,
):
    settings.MIS_IMPORT_COMMIT_BATCH = 200
    values = bulk_in_yard(1000)
    checked = validated(gate, [[number, "Đủ"] for number in values])
    assert checked["validation"]["valid"] == 1000  # noqa: PLR2004
    calls: list[int] = []
    real = services.update_container_facts_core

    def counting(actor, container_id, change, *, reason):
        calls.append(container_id)
        return real(actor, container_id, change, reason=reason)

    monkeypatch.setattr(services, "update_container_facts_core", counting)

    body = committed(gate, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"]["update"] == 1000  # noqa: PLR2004
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 5  # noqa: PLR2004
    assert len(calls) == 1000  # noqa: PLR2004
    assert len(set(calls)) == 1000  # noqa: PLR2004
    assert len(entries()) == 1000  # noqa: PLR2004


def test_commit_row_blames_the_cell_that_is_wrong():
    in_yard(A)
    snap = gate_imports.snapshot(ImportContext(import_id=1, file_name=FILE))

    with pytest.raises(DomainError) as bad_flag:
        gate_imports.commit_row(
            SYSTEM,
            ImportRow(row=2, values={"number": A, "customs_status": "OK"}),
            snap,
        )
    with pytest.raises(DomainError) as no_visit:
        gate_imports.commit_row(
            SYSTEM,
            ImportRow(row=3, values={"number": B, "customs_status": "Đủ"}),
            snap,
        )

    assert bad_flag.value.fields == {"customs_status": [gate_imports.STATUS_INVALID]}
    assert no_visit.value.fields == {"number": [gate_imports.NO_OPEN_VISIT]}
    assert not entries()


def test_each_batch_locks_every_open_visit_container_of_the_file(
    gate,
    settings,
    monkeypatch,
):
    """`lock` của handler (đầu mỗi lô, trước snapshot) nhận id của mọi container có lượt
    mở trong file, kể cả dòng thuộc lô khác; dòng lỗi (không có lượt mở) thì không."""
    settings.MIS_IMPORT_COMMIT_BATCH = 2
    boxes = [in_yard(number) for number in (A, B, C)]
    expected = create_container(D)
    calls: list[list[int]] = []
    real = gate_imports.operations_services.lock_containers_facts

    def record(container_ids):
        ids = sorted(container_ids)
        calls.append(ids)
        real(ids)

    monkeypatch.setattr(
        gate_imports.operations_services,
        "lock_containers_facts",
        record,
    )
    missing = container_number(9)
    checked = validated(
        gate,
        [[A, "Đủ"], [B, "Đủ"], [missing, "Đủ"], [C, "Đủ"], [D, "Đủ"]],
    )
    assert checked["validation"]["valid"] == 4  # noqa: PLR2004

    body = committed(gate, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 2  # noqa: PLR2004
    every = sorted([*(box.pk for box in boxes), expected.pk])
    assert calls == [every, every]


@entrypoint
def _place(number: str, slot: str) -> Container:
    box = create_container(number, vgm_kg=20_000)
    yard_services.place(
        SYSTEM,
        container_id=box.pk,
        slot=Slot.parse(slot),
        cause=EventCause.SEED,
    )
    return box


def test_flag_change_revalidates_the_claim_and_the_alert_is_in_the_audit(gate):
    """Như 3.4A: claim OCCUPIED đã vi phạm HC (hướng hàng ghi lệch block) thì đổi cờ vẫn
    được, Alert HC_VIOLATION mở; một Alert HC cũ trên claim sạch thì tự gỡ."""
    create_default_blocks()
    violating = _place(A, "F1-10-1-1")
    Container.objects.filter(pk=violating.pk).update(direction="IMPORT")
    clean = _place(B, "F1-11-1-1")
    create_alert(clean, "HC_VIOLATION", data={"codes": ["HC-4"]})

    checked = validated(gate, [[A, "Đủ"], [B, "Đủ"]])
    body = committed(gate, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    [opened] = Alert.objects.filter(container=violating, kind="HC_VIOLATION")
    assert opened.data == {"codes": ["HC-4"]}
    assert not Alert.objects.filter(
        container=clean,
        kind="HC_VIOLATION",
        status="OPEN",
    ).exists()
    first, second = entries()
    assert first.after == {
        "customs_status": "CLEARED",
        "import_id": checked["id"],
        "alerts_opened": ["HC_VIOLATION"],
    }
    assert second.after == {
        "customs_status": "CLEARED",
        "import_id": checked["id"],
        "alerts_resolved": ["HC_VIOLATION"],
    }


# ---------------------------------------------------------------------------
# Lý do tự sinh.
# ---------------------------------------------------------------------------


def test_reason_of_a_long_file_name_is_cut_to_the_reason_limit():
    reason = facts_rules.import_reason("a" * 600 + ".xlsx", 12)

    assert len(reason) == REASON_MAX_LENGTH
    assert reason.startswith("Import cờ hải quan từ file aaa")
    assert reason.endswith("… (lần import #12)")


@pytest.mark.parametrize("name", ["", "   ", "\0", " \0 	"])
def test_reason_without_a_file_name_drops_the_file_part(name):
    assert facts_rules.import_reason(name, 5) == "Import cờ hải quan (lần import #5)"


def test_reason_drops_nul_and_extra_spaces():
    assert facts_rules.import_reason("  co\x00  hai.xlsx ", 3) == (
        "Import cờ hải quan từ file co hai.xlsx (lần import #3)"
    )


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


def test_gate_lists_only_the_customs_kind_and_dispatcher_sees_it_too(gate, admin):
    gate_kinds = [item["kind"] for item in gate.get(f"{URL}/kinds").json()["items"]]
    admin_items = {
        item["kind"]: item for item in admin.get(f"{URL}/kinds").json()["items"]
    }

    assert gate_kinds == [KIND]
    assert {
        "CONTAINERS",
        "VESSEL_VISITS",
        "YARD_INVENTORY",
        "DISCHARGE_LIST",
        "LOAD_LIST",
        KIND,
    } <= set(admin_items)
    assert admin_items[KIND] == {
        "kind": KIND,
        "label": "Cờ hải quan",
        "columns": [
            {"field": "number", "header": "Số container", "required": True},
            {"field": "customs_status", "header": "Cờ hải quan", "required": True},
        ],
    }


def test_dispatcher_imports_customs_flags_too(admin):
    in_yard(A)

    body = committed(admin, validated(admin, [[A, "Đủ"]])["id"])

    assert body["phase"] == "COMMITTED"
    assert customs_of(A) == "CLEARED"


def test_gate_is_refused_other_kinds_403_and_their_imports_404(gate, admin):
    yard = registry.handler_for("YARD_INVENTORY")
    assert yard is not None
    header = [column.header for column in yard.columns]
    other = upload(admin, "YARD_INVENTORY", "ton-bai.xlsx", xlsx_bytes([header]))
    assert other.status_code == HTTPStatus.ACCEPTED, other.json()
    other_id = other.json()["id"]
    run_worker()

    calls = [
        gate.get(f"{URL}/templates/CONTAINERS"),
        upload(gate, "CONTAINERS", "container.xlsx", xlsx_bytes([["Số container"]])),
        gate.get(f"{URL}/{other_id}"),
        commit(gate, other_id),
        gate.get(f"{URL}/{other_id}/errors"),
    ]

    assert [response.status_code for response in calls] == [
        HTTPStatus.FORBIDDEN,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
    ]
    assert {calls[0].json()["code"], calls[1].json()["code"]} == {"PERMISSION_DENIED"}
    assert BackgroundTask.objects.count() == 1
    assert admin.get(f"{URL}/{other_id}").status_code == HTTPStatus.OK


@pytest.mark.parametrize(
    "role",
    [Role.MANAGER, Role.CUSTOMER, Role.RTG_OPERATOR],
    ids=str,
)
def test_other_roles_are_denied_every_import_operation(role, gate):
    import_id = validated(gate, [[A, "Đủ"]])["id"]
    client = client_for(role)

    calls = [
        client.get(f"{URL}/kinds"),
        client.get(f"{URL}/templates/{KIND}"),
        started(client, [[A, "Đủ"]]),
        client.get(f"{URL}/{import_id}"),
        commit(client, import_id),
        client.get(f"{URL}/{import_id}/errors"),
    ]

    assert [response.status_code for response in calls] == [HTTPStatus.FORBIDDEN] * 6
    assert BackgroundTask.objects.count() == 1
