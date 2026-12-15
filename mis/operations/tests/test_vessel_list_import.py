"""I/O Matrix story 6.1 phần A: import danh sách dỡ `DISCHARGE_LIST` và danh sách xếp
`LOAD_LIST`, kế hoạch tàu `KH-`, job `VESSEL_BATCH`, số lệnh ở D4.

Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task` (`import_helpers.run_worker`). Phần đọc dòng dùng chung với
import container (nhãn, cặp chuyến) đã có test ở
`mis/containers/tests/test_container_import.py`; ghi theo lô dùng chung ở
`mis/common/tests/test_imports_batches.py`.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from http import HTTPStatus
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.imports import registry
from mis.common.models import ImportCommitBatch
from mis.common.roles import Role
from mis.common.tests.import_helpers import URL as IMPORT_URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers import imports as container_imports
from mis.containers.models import Container
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import client_for
from mis.operations.tests.orders import placed
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import expire_job
from mis.operations.tests.test_vessel_plan_replacement import change_schedule
from mis.operations.tests.test_vessel_plan_replacement import later_cutoff
from mis.optimization.models import OptimizationJob
from mis.yard.models import SlotClaim

pytestmark = pytest.mark.django_db

DISCHARGE = "DISCHARGE_LIST"
LOAD = "LOAD_LIST"
HEADER = [
    "Số container",
    "Hướng hàng",
    "Loại hàng",
    "Lớp IMDG",
    "VGM (kg)",
    "Nhiệt độ cài đặt (°C)",
    "Số seal",
    "Tên tàu",
    "Số chuyến",
    "Cảng đích (POD)",
    "Hãng tàu",
]
FIELDS = [
    "number",
    "direction",
    "kind",
    "imdg_class",
    "vgm_kg",
    "set_temperature_c",
    "seal_no",
    "vessel_name",
    "voyage_no",
    "pod",
    "line",
]
VESSEL = "SONGHAU"
VOYAGE = "2611W"
A = container_number(1, "MSC")
B = container_number(2, "MSC")
C = container_number(3, "MSC")
D = container_number(4, "MSC")


@pytest.fixture(autouse=True)
def _yard(db):
    create_default_blocks()


@pytest.fixture
def voyage():
    return create_vessel_visit(VESSEL, VOYAGE)


@pytest.fixture
def dispatcher(db):
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def row(number: str, direction: str = "Nhập", **overrides: Any) -> list[Any]:
    """Một dòng của file: mặc định GP của chuyến SONGHAU / 2611W, cột khác trống."""
    values: dict[str, Any] = {
        "number": number,
        "direction": direction,
        "kind": "GP",
        "vessel_name": VESSEL,
        "voyage_no": VOYAGE,
        **overrides,
    }
    return [values.get(field) for field in FIELDS]


def load_row(number: str, **overrides: Any) -> list[Any]:
    return row(number, "Xuất", **overrides)


def validated(
    client: Client,
    kind: str,
    rows: list[list[Any]],
    name: str = "ds.xlsx",
) -> dict[str, Any]:
    response = upload(client, kind, name, xlsx_bytes([HEADER, *rows]))
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, response.json()["id"])


def committed(client: Client, import_id: int) -> dict[str, Any]:
    response = commit(client, import_id)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, import_id)


def errors(item: dict[str, Any]) -> list[tuple[str | None, str, str]]:
    return [
        (error["field"], error["code"], error["message"]) for error in item["errors"]
    ]


def by_row(body: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {item["row"]: item for item in body["rows"]}


@entrypoint
def _plan_with_order(container: Container, visit_id: int, status: str) -> WorkOrder:
    """Kế hoạch, lệnh và dòng danh sách ghi thẳng bằng ORM (dữ liệu test)."""
    plan = VesselPlan.objects.create(
        code=f"KH-9{container.pk:05d}",
        vessel_visit_id=visit_id,
        status="PENDING_APPROVAL",
    )
    order = WorkOrder.objects.create(
        code=f"L-9{container.pk:05d}",
        kind="DISCHARGE",
        container=container,
        status=status,
        origin="PLAN",
        vessel_plan=plan,
    )
    VesselListItem.objects.create(
        vessel_visit_id=visit_id,
        container=container,
        kind="DISCHARGE",
        plan=plan,
        work_order=order,
    )
    return order


# ---------------------------------------------------------------------------
# Loại import.
# ---------------------------------------------------------------------------


def test_kinds_list_both_vessel_lists_for_the_dispatcher_only(admin):
    response = admin.get(f"{IMPORT_URL}/kinds")

    assert response.status_code == HTTPStatus.OK
    items = {item["kind"]: item for item in response.json()["items"]}
    assert items[DISCHARGE]["label"] == "Danh sách dỡ"
    assert items[LOAD]["label"] == "Danh sách xếp"
    for kind in (DISCHARGE, LOAD):
        columns = items[kind]["columns"]
        assert [column["header"] for column in columns] == HEADER
        required = {column["field"] for column in columns if column["required"]}
        assert required == {"number", "direction", "kind", "vessel_name", "voyage_no"}
    gate = client_for(Role.GATE).get(f"{IMPORT_URL}/kinds").json()["items"]
    assert {DISCHARGE, LOAD}.isdisjoint(item["kind"] for item in gate)


def test_handlers_write_in_batches_with_begin_and_finish_hooks():
    for kind in (DISCHARGE, LOAD):
        handler = registry.handler_for(kind)
        assert handler is not None
        assert handler.wants_context is True
        assert handler.extra_roles == frozenset()
        assert handler.batches is not None
        assert handler.batches.begin is not None
        assert handler.batches.finish is not None


# ---------------------------------------------------------------------------
# Kiểm file: lỗi đúng dòng.
# ---------------------------------------------------------------------------


def test_row_errors_are_reported_at_the_right_row(admin, voyage):
    other = create_vessel_visit("MSC ANNA", "245N")
    in_yard = placed(5, "F7-1-1-1", direction="IMPORT")
    busy = create_container(container_number(6, "MSC"), direction="IMPORT")
    WorkOrder.objects.create(
        code="L-900001",
        kind="YARD_IN",
        container=busy,
        status="PLANNING",
        origin="GATE",
    )
    listed = create_container(container_number(7, "MSC"), direction="IMPORT")
    _plan_with_order(listed, voyage.pk, "PLANNING")

    body = validated(
        admin,
        DISCHARGE,
        [
            row(A),
            row("MSCU1234560"),
            row(B, kind="DG"),
            row(C, vessel_name="KHONG CO", voyage_no="1"),
            row(D, vessel_name=other.vessel_name, voyage_no=other.voyage_no),
            row(A),
            row(in_yard.number),
            row(busy.number),
            row(listed.number),
            row(container_number(8, "MSC"), vessel_name=None, voyage_no=None),
        ],
    )

    rows = by_row(body)
    assert rows[2]["status"] == "VALID"
    assert rows[2]["action"] == "CREATE"
    [(field, _, _)] = errors(rows[3])
    assert field == "number"
    assert errors(rows[4]) == [
        ("imdg_class", "VALIDATION_ERROR", "Hàng DG phải có lớp IMDG."),
    ]
    assert errors(rows[5]) == [
        (
            "vessel_name",
            "VALIDATION_ERROR",
            "Không có chuyến KHONG CO / 1 ở Tàu/chuyến.",
        ),
    ]
    assert errors(rows[6]) == [
        (
            "vessel_name",
            "VALIDATION_ERROR",
            "Mọi dòng của file phải cùng một chuyến (SONGHAU / 2611W).",
        ),
    ]
    assert errors(rows[7]) == [
        ("number", "VALIDATION_ERROR", "Trùng số container với dòng 2."),
    ]
    [(field, code, message)] = errors(rows[8])
    assert (field, code) == ("number", "VISIT_CONFLICT")
    assert "đang có một lượt chưa xong" in message
    assert errors(rows[9]) == [
        (
            "number",
            "CONTAINER_HAS_ORDER",
            (
                f"Container {format_number_display(busy.number)} đã có lệnh L-900001 "
                "đang hoạt động."
            ),
        ),
    ]
    assert errors(rows[10]) == [
        (
            "number",
            "VALIDATION_ERROR",
            (
                f"Container {format_number_display(listed.number)} đã có trong danh "
                "sách của chuyến SONGHAU / 2611W."
            ),
        ),
    ]
    assert errors(rows[11]) == [
        ("vessel_name", "VALIDATION_ERROR", "Nhập Tên tàu và Số chuyến của chuyến."),
    ]
    assert body["validation"]["valid"] == 1
    # Pha kiểm không ghi gì.
    assert not VesselPlan.objects.filter(import_task_id=body["id"]).exists()


def test_voyage_of_the_file_is_the_first_valid_row(admin, voyage):
    other = create_vessel_visit("MSC ANNA", "245N")

    body = validated(
        admin,
        DISCHARGE,
        [
            # Dòng lỗi (DG thiếu IMDG) không chốt chuyến.
            row(A, kind="DG", vessel_name=other.vessel_name, voyage_no=other.voyage_no),
            row(B),
            row(C, vessel_name=other.vessel_name, voyage_no=other.voyage_no),
        ],
    )

    rows = by_row(body)
    assert rows[3]["status"] == "VALID"
    assert errors(rows[4]) == [
        (
            "vessel_name",
            "VALIDATION_ERROR",
            "Mọi dòng của file phải cùng một chuyến (SONGHAU / 2611W).",
        ),
    ]


def test_cancelled_order_does_not_keep_the_container_in_the_list(admin, voyage):
    listed = create_container(A, direction="IMPORT")
    _plan_with_order(listed, voyage.pk, "CANCELLED")

    body = validated(admin, DISCHARGE, [row(A)])

    assert by_row(body)[2]["status"] == "VALID"


def test_a_cancelled_order_can_be_imported_again_during_a_replacement(
    admin,
    dispatcher,
    voyage,
):
    """Retro Epic 6 B2: tàu đổi lịch (kế hoạch thay thế còn mở), lệnh cũ bị hủy, import
    lại đúng container đó từ file cho cùng chuyến thì qua cả hai pha."""
    actor = user_actor(dispatcher)
    committed(admin, validated(admin, DISCHARGE, [row(A), row(B)])["id"])
    plan = VesselPlan.objects.get()
    apply_plan(plan, expire_job(plan))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    assert VesselPlan.objects.filter(supersedes=plan).exists()
    old = WorkOrder.objects.get(vessel_plan=plan, container__number=A)
    services.cancel_order(actor, old.pk, old.version, "Hãng hủy container")

    checked = validated(admin, DISCHARGE, [row(A), row(B)], "ds-lai.xlsx")

    assert errors(by_row(checked)[2]) == []
    assert errors(by_row(checked)[3]) != []
    body = committed(admin, checked["id"])
    assert body["commit"]["create"] == 1
    again = VesselPlan.objects.exclude(pk=plan.pk).get(supersedes__isnull=True)
    assert again.orders.get().container.number == A


def test_listed_ignores_items_of_closed_container_visits(voyage):
    """Chỉ lượt còn mở được tính là đã có trong danh sách: dòng của lượt đã rời cảng
    không bị nạp lại ở mỗi lần kiểm."""
    gone = create_container(A, direction="IMPORT", stage="DEPARTED", exit_via="GATE")
    _plan_with_order(gone, voyage.pk, "DONE")
    open_box = create_container(B, direction="IMPORT")
    _plan_with_order(open_box, voyage.pk, "PLANNING")

    assert services.vessel_list_facts().listed == {(voyage.pk, open_box.pk)}


def test_load_list_reports_a_container_with_an_open_yard_out(admin, voyage):
    box = placed(5, "F1-1-1-1", customs_status="CLEARED")
    WorkOrder.objects.create(
        code="L-900002",
        kind="YARD_OUT",
        container=box,
        status="RELEASED",
        origin="GATE",
    )

    body = validated(admin, LOAD, [load_row(box.number)])

    assert errors(by_row(body)[2]) == [
        (
            "number",
            "CONTAINER_HAS_ORDER",
            (
                f"Container {format_number_display(box.number)} đã có lệnh L-900002 "
                "đang hoạt động."
            ),
        ),
    ]


def test_load_list_refuses_a_container_of_another_direction(admin, voyage):
    box = placed(5, "F7-1-1-1", direction="IMPORT")

    body = validated(admin, LOAD, [load_row(box.number)])

    [(field, code, _)] = errors(by_row(body)[2])
    assert (field, code) == ("number", "VISIT_CONFLICT")


# ---------------------------------------------------------------------------
# Ghi danh sách dỡ.
# ---------------------------------------------------------------------------


def test_discharge_list_creates_visits_orders_one_plan_and_one_job(
    admin,
    dispatcher,
    voyage,
):
    checked = validated(admin, DISCHARGE, [row(A), row(B), row(C)], "ds-do.xlsx")

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"]["create"] == 3  # noqa: PLR2004
    boxes = {box.number: box for box in Container.objects.filter(number__in=[A, B, C])}
    assert {box.stage for box in boxes.values()} == {"EXPECTED"}
    assert {box.vessel_visit_id for box in boxes.values()} == {voyage.pk}
    [plan] = VesselPlan.objects.all()
    assert plan.code.startswith("KH-")
    assert plan.status == "COMPUTING"
    assert plan.vessel_visit_id == voyage.pk
    assert plan.import_task_id == checked["id"]
    assert plan.created_by_id == dispatcher.pk
    orders = list(WorkOrder.objects.order_by("pk"))
    assert [order.container.number for order in orders] == [A, B, C]
    assert {
        (o.kind, o.status, o.origin, o.target_block_id, o.vessel_plan_id)
        for o in orders
    } == {("DISCHARGE", "PLANNING", "PLAN", None, plan.pk)}
    items = list(VesselListItem.objects.order_by("pk"))
    assert [(item.kind, item.work_order_id) for item in items] == [
        ("DISCHARGE", order.pk) for order in orders
    ]
    assert {item.vessel_visit_id for item in items} == {voyage.pk}
    assert not SlotClaim.objects.exists()
    [job] = OptimizationJob.objects.all()
    assert (job.kind, job.subject_kind, job.subject_id, job.status) == (
        "VESSEL_BATCH",
        "VESSEL_PLAN",
        plan.pk,
        "NEW",
    )
    assert [entry["container_number"] for entry in job.payload["request"]["place"]] == [
        A,
        B,
        C,
    ]
    assert job.deadline_at - job.created_at == timedelta(seconds=120)
    assert plan.current_job_id == job.pk
    assert {order.current_job_id for order in orders} == {job.pk}


def test_discharge_audit_has_the_plan_entry_and_order_entries_without_pii(
    admin,
    voyage,
):
    checked = validated(admin, DISCHARGE, [row(A), row(B)], "ds-do.xlsx")
    committed(admin, checked["id"])
    plan = VesselPlan.objects.get()
    job = OptimizationJob.objects.get()
    reason = f"Import danh sách dỡ từ file ds-do.xlsx (lần import #{checked['id']})"

    [entry] = AuditEntry.objects.filter(action="VESSEL_PLAN_CREATE")
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "VesselPlan",
        plan.pk,
        plan.code,
    )
    assert entry.after == {
        "import_id": checked["id"],
        "vessel_visit_id": voyage.pk,
        "status": "COMPUTING",
        "discharge_count": 2,
        "load_count": 0,
        "job_code": job.code,
    }
    assert entry.reason == reason
    assert entry.actor_kind == "SYSTEM"
    orders = AuditEntry.objects.filter(action="WORK_ORDER_CREATE").order_by("pk")
    assert orders.count() == 2  # noqa: PLR2004
    for order_entry in orders:
        assert order_entry.after["import_id"] == checked["id"]
        assert order_entry.after["plan_code"] == plan.code
        assert order_entry.after["kind"] == "DISCHARGE"
        assert order_entry.reason == reason
    assert AuditEntry.objects.filter(action="CONTAINER_VISIT_CREATE").count() == 2  # noqa: PLR2004
    # Không dữ liệu cá nhân: không tên đăng nhập trong trước/sau của nhật ký mới.
    for item in AuditEntry.objects.filter(
        action__in=["VESSEL_PLAN_CREATE", "WORK_ORDER_CREATE"],
    ):
        assert "dieu.do" not in str(item.after)
        assert "created_by" not in item.after


def test_order_count_equals_valid_rows(admin, voyage):
    checked = validated(admin, DISCHARGE, [row(A), row("MSCU1234560"), row(B)])

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert checked["validation"]["valid"] == 2  # noqa: PLR2004
    assert WorkOrder.objects.count() == 2  # noqa: PLR2004
    assert VesselListItem.objects.count() == 2  # noqa: PLR2004


def test_row_refused_at_commit_is_skipped_and_a_plan_without_orders_is_cancelled(
    admin,
    voyage,
):
    checked = validated(admin, DISCHARGE, [row(A)])
    # Giữa hai pha, container có lệnh khác: lô bỏ dòng đó.
    box = create_container(A, direction="IMPORT")
    WorkOrder.objects.create(
        code="L-900003",
        kind="YARD_IN",
        container=box,
        status="PLANNING",
        origin="GATE",
    )

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"]["skipped"] == 1
    assert body["commit_rows"][0]["errors"][0]["code"] == "CONTAINER_HAS_ORDER"
    plan = VesselPlan.objects.get()
    assert plan.status == "CANCELLED"
    assert not OptimizationJob.objects.exists()
    [entry] = AuditEntry.objects.filter(action="VESSEL_PLAN_CREATE")
    assert entry.after["status"] == "CANCELLED"
    assert (entry.after["discharge_count"], entry.after["load_count"]) == (0, 0)


# ---------------------------------------------------------------------------
# Ghi danh sách xếp.
# ---------------------------------------------------------------------------


def test_load_list_in_yard_marks_leaving_and_waits_for_approval(admin, voyage):
    box = placed(5, "F1-1-1-1", customs_status="CLEARED")

    body = committed(admin, validated(admin, LOAD, [load_row(box.number)])["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    order = WorkOrder.objects.get()
    assert (order.kind, order.status, order.origin) == (
        "LOAD",
        "PENDING_APPROVAL",
        "PLAN",
    )
    assert order.blocked_reason == {}
    claim = SlotClaim.objects.get(container=box)
    assert claim.leaving_order_id == order.pk
    box.refresh_from_db()
    # Container kế thừa cut-off của chuyến qua `vessel_visit`.
    assert box.vessel_visit_id == voyage.pk
    plan = VesselPlan.objects.get()
    assert plan.status == "PENDING_APPROVAL"
    assert plan.current_job_id is None
    assert not OptimizationJob.objects.exists()
    assert VesselListItem.objects.get().kind == "LOAD"
    [entry] = AuditEntry.objects.filter(action="VESSEL_PLAN_CREATE")
    assert entry.after["status"] == "PENDING_APPROVAL"
    assert (entry.after["discharge_count"], entry.after["load_count"]) == (0, 1)
    assert "job_code" not in entry.after


def test_load_list_not_in_yard_is_held_without_leaving(admin, voyage):
    body = committed(admin, validated(admin, LOAD, [load_row(A)])["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    box = Container.objects.get(number=A)
    assert box.stage == "EXPECTED"
    order = WorkOrder.objects.get()
    assert order.status == "PENDING_APPROVAL"
    assert order.blocked_reason == {
        "code": "HELD",
        "params": {
            "held_reasons": [
                {"code": "NOT_IN_YARD", "message": "Container chưa vào bãi."},
            ],
        },
        "root": order.pk,
    }
    assert not SlotClaim.objects.exists()


def test_load_list_held_container_in_yard_is_held_with_its_reasons(admin, voyage):
    box = placed(5, "F1-1-1-1")
    create_alert(box, "SEAL_MISMATCH")

    body = committed(admin, validated(admin, LOAD, [load_row(box.number)])["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    order = WorkOrder.objects.get()
    assert order.status == "PENDING_APPROVAL"
    assert order.blocked_reason["code"] == "HELD"
    codes = [item["code"] for item in order.blocked_reason["params"]["held_reasons"]]
    assert codes == ["NOT_CLEARED", "OPEN_ALERT"]
    assert SlotClaim.objects.get(container=box).leaving_order_id == order.pk


def test_discharge_list_job_asks_only_for_rows_that_passed(
    admin,
    voyage,
):
    exported = placed(5, "F1-1-1-1", customs_status="CLEARED")

    body = committed(
        admin,
        validated(admin, DISCHARGE, [row(A), load_row(exported.number)])["id"],
    )

    assert body["phase"] == "COMMITTED", body["error"]
    # Danh sách dỡ: mọi dòng là lệnh dỡ (ARRIVAL), dòng hàng xuất đang trong bãi là
    # VISIT_CONFLICT.
    assert body["commit"]["create"] == 1
    plan = VesselPlan.objects.get()
    assert plan.status == "COMPUTING"
    job = OptimizationJob.objects.get()
    assert [entry["container_number"] for entry in job.payload["request"]["place"]] == [
        A,
    ]


# ---------------------------------------------------------------------------
# Lỗi giữa chừng, chạy lại, hook kết thúc idempotent.
# ---------------------------------------------------------------------------


def test_unexpected_error_in_batch_two_then_retry_finishes_once(
    admin,
    voyage,
    settings,
    monkeypatch,
):
    settings.MIS_IMPORT_COMMIT_BATCH = 2
    checked = validated(admin, DISCHARGE, [row(A), row(B), row(C)])
    handler = registry.handler_for(DISCHARGE)
    assert handler is not None
    calls = {"n": 0}
    real = handler.commit_row

    def crash_on_third(actor, item, snap):
        calls["n"] += 1
        if calls["n"] == 3:  # noqa: PLR2004 (dòng đầu của lô 2)
            msg = "lỗi bất ngờ"
            raise RuntimeError(msg)
        return real(actor, item, snap)

    monkeypatch.setitem(
        registry._HANDLERS,  # noqa: SLF001
        DISCHARGE,
        dataclasses.replace(handler, commit_row=crash_on_third),
    )

    first = committed(admin, checked["id"])

    assert first["phase"] == "FAILED"
    assert first["error"]["code"] == "IMPORT_ABORTED"
    assert first["error"]["message"] == (
        "Import dừng ở dòng 4. Đã ghi 2 dòng, bấm Thử lại để ghi tiếp."
    )
    [plan] = VesselPlan.objects.all()
    assert plan.status == "COMPUTING"
    assert plan.current_job_id is None
    assert WorkOrder.objects.count() == 2  # noqa: PLR2004
    assert not OptimizationJob.objects.exists()
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 1

    second = committed(admin, checked["id"])

    assert second["phase"] == "COMMITTED", second["error"]
    assert second["commit"]["create"] == 3  # noqa: PLR2004
    assert VesselPlan.objects.count() == 1
    assert WorkOrder.objects.count() == 3  # noqa: PLR2004
    assert VesselListItem.objects.count() == 3  # noqa: PLR2004
    [job] = OptimizationJob.objects.all()
    assert len(job.payload["request"]["place"]) == 3  # noqa: PLR2004
    assert AuditEntry.objects.filter(action="VESSEL_PLAN_CREATE").count() == 1

    # Hook kết thúc chạy lại (vd. lần ghi lặp): không job mới, không nhật ký mới.
    _finish(checked["id"])

    assert OptimizationJob.objects.count() == 1
    assert AuditEntry.objects.filter(action="VESSEL_PLAN_CREATE").count() == 1
    plan.refresh_from_db()
    assert plan.current_job_id == job.pk


@entrypoint
def _finish(import_id: int) -> None:
    services.finish_import_plan_core(SYSTEM, import_id=import_id, reason="Chạy lại")


def test_plan_no_longer_computing_refuses_the_next_batch(admin, voyage):
    checked = validated(admin, DISCHARGE, [row(A), row(B)])
    # Kế hoạch của lần import đã bị hủy (vd. giữa hai lô, hay trước khi chạy lại).
    VesselPlan.objects.create(
        code="KH-900001",
        vessel_visit=voyage,
        status="CANCELLED",
        import_task_id=checked["id"],
    )

    body = committed(admin, checked["id"])

    assert body["phase"] == "FAILED"
    assert body["error"] == {
        "code": "INVALID_TRANSITION",
        "message": (
            "Kế hoạch KH-900001 đang ở trạng thái Đã hủy, không nhận thêm dòng của lần "
            "import."
        ),
    }
    assert not WorkOrder.objects.exists()
    assert not Container.objects.filter(number__in=[A, B]).exists()


# ---------------------------------------------------------------------------
# D4: số lệnh của chuyến.
# ---------------------------------------------------------------------------


def _orders_for(visit_id: int, statuses: list[str]) -> None:
    plan = VesselPlan.objects.create(
        code=f"KH-8{visit_id:05d}",
        vessel_visit_id=visit_id,
        status="PENDING_APPROVAL",
    )
    for index, status in enumerate(statuses):
        box = create_container(container_number((500 + visit_id * 10 + index) % 1_000_000, "EZZ"))
        WorkOrder.objects.create(
            code=f"L-8{visit_id:03d}{index:02d}",
            kind="LOAD",
            container=box,
            status=status,
            origin="PLAN",
            vessel_plan=plan,
        )


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (Role.DISPATCHER_ADMIN, 4),
        (Role.MANAGER, 4),
        (Role.CUSTOMER, None),
        (Role.GATE, None),
    ],
    ids=str,
)
def test_order_count_by_role(voyage, role, expected):
    _orders_for(
        voyage.pk,
        ["PENDING_APPROVAL", "PLANNING", "RELEASED", "DONE", "CANCELLED"],
    )
    create_vessel_visit("MSC ANNA", "245N")

    response = client_for(role).get("/api/vessel-visits")

    assert response.status_code == HTTPStatus.OK
    counts = {
        item["vessel_name"]: item["order_count"] for item in response.json()["items"]
    }
    assert counts == {
        VESSEL: expected,
        "MSC ANNA": None if expected is None else 0,
    }


def test_order_count_uses_the_same_number_of_queries_for_any_page_size(db):
    client = client_for(Role.DISPATCHER_ADMIN)
    first = create_vessel_visit("TAU A", "1")
    _orders_for(first.pk, ["PLANNING"])
    with CaptureQueriesContext(connection) as one:
        assert client.get("/api/vessel-visits").status_code == HTTPStatus.OK
    for index in range(2, 6):
        visit = create_vessel_visit(f"TAU {index}", str(index))
        _orders_for(visit.pk, ["PLANNING", "RELEASED"])

    with CaptureQueriesContext(connection) as many:
        response = client.get("/api/vessel-visits")

    assert response.status_code == HTTPStatus.OK
    counts = {
        item["vessel_name"]: item["order_count"] for item in response.json()["items"]
    }
    assert counts == {"TAU A": 1, "TAU 2": 2, "TAU 3": 2, "TAU 4": 2, "TAU 5": 2}
    assert len(many) == len(one)


# ---------------------------------------------------------------------------
# Chuyến đã hủy (story 6.6 phần B).
# ---------------------------------------------------------------------------

CANCELLED = f"Chuyến {VESSEL} / {VOYAGE} đã hủy."


def cancel_voyage(voyage) -> None:
    type(voyage).objects.filter(pk=voyage.pk).update(cancelled_at=voyage.eta)


def test_unusable_vessel_visits_lists_cancelled_visits(voyage):
    create_vessel_visit("MSC ANNA", "245N")
    assert services.unusable_vessel_visits() == {}

    cancel_voyage(voyage)

    assert services.unusable_vessel_visits() == {voyage.pk: CANCELLED}


def test_list_of_a_cancelled_voyage_is_refused_on_every_row(admin, voyage):
    cancel_voyage(voyage)

    body = validated(admin, DISCHARGE, [row(A), load_row(B)])

    assert body["validation"]["valid"] == 0
    for item in body["rows"]:
        assert [(field, message) for field, _, message in errors(item)] == [
            ("vessel_name", CANCELLED),
        ]
    assert not VesselPlan.objects.exists()


def test_voyage_cancelled_between_phases_creates_no_plan_and_no_order(admin, voyage):
    """Chuyến bị hủy sau pha kiểm: `begin` không tạo kế hoạch, mọi dòng bị bỏ kèm lỗi
    "đã hủy", không lượt, không lệnh."""
    checked = validated(admin, DISCHARGE, [row(A), row(B)])
    assert checked["validation"]["valid"] == 2  # noqa: PLR2004
    cancel_voyage(voyage)

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"]["skipped"] == 2  # noqa: PLR2004
    for item in body["commit_rows"]:
        assert item["status"] == "ERROR"
        assert [(field, message) for field, _, message in errors(item)] == [
            ("vessel_name", CANCELLED),
        ]
    assert not VesselPlan.objects.exists()
    assert not WorkOrder.objects.exists()
    assert not Container.objects.exists()


def test_commit_row_reads_the_cancel_flag_afresh(admin, voyage, monkeypatch):
    """Snapshot của lô không thấy chuyến đã hủy (đổi đúng lúc kiểm lại và ghi): dòng
    vẫn bị bỏ vì `_commit_row` đọc mới `cancelled_at`."""
    checked = validated(admin, DISCHARGE, [row(A)])
    cancel_voyage(voyage)
    real_snapshot = container_imports.snapshot

    def stale_snapshot():
        return dataclasses.replace(real_snapshot(), cancelled_visits=frozenset())

    monkeypatch.setattr(container_imports, "snapshot", stale_snapshot)
    monkeypatch.setattr(services, "unusable_vessel_visits", dict)

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    [item] = body["commit_rows"]
    assert [(field, message) for field, _, message in errors(item)] == [
        ("vessel_name", CANCELLED),
    ]
    assert not VesselPlan.objects.exists()
    assert not WorkOrder.objects.exists()
