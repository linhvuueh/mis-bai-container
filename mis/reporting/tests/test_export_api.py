"""I/O Matrix story 8.3 phần B qua API: `POST /api/reports/exports`
(`start_report_export`), `GET /api/reports/exports/{id}` (`get_report_export`),
`GET /api/reports/exports/{id}/file` (`download_report_export`).

Gọi qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng `claim_next` +
`run_task`. Bộ dữ liệu của `test_kpi_services` (ngày 10/11/2026 giờ Việt Nam).
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.common import worker
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.roles import Role
from mis.common.tests.import_helpers import run_worker
from mis.identity.tests.factories import UserFactory
from mis.reporting import services
from mis.reporting.rules import export as rules
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.rules.periods import day_range
from mis.reporting.tests.test_kpi_services import DAY
from mis.reporting.tests.test_kpi_services import Yard
from mis.reporting.tests.test_kpi_services import vn
from mis.reporting.tests.test_kpi_services import yard  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

URL = "/api/reports/exports"
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER)
OTHERS = (Role.GATE, Role.CUSTOMER, Role.RTG_OPERATOR)
DAY_BODY = {"start": DAY.start.isoformat(), "end": DAY.end.isoformat()}


def client_for(role: Role = Role.MANAGER) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def post(client: Client, body: dict[str, Any], key: str | None = None):
    return client.post(
        URL,
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def start(client: Client, export_format: str = "XLSX", **filters: Any) -> int:
    response = post(client, DAY_BODY | {"format": export_format} | filters)
    assert response.status_code == HTTPStatus.ACCEPTED, response.content
    return response.json()["task_id"]


def status_of(client: Client, task_id: int) -> dict[str, Any]:
    response = client.get(f"{URL}/{task_id}")
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_readers_can_start_an_export(role):
    client = client_for(role)

    task_id = start(client)

    task = BackgroundTask.objects.get(pk=task_id)
    assert task.kind == rules.REPORT_EXPORT_TASK
    assert task.status == "QUEUED"
    assert task.payload == rules.export_payload(
        rules.ExportFormat.XLSX,
        services.KpiFilter(DAY.start, DAY.end),
    )
    assert status_of(client, task_id)["status"] == "QUEUED"


@pytest.mark.parametrize("role", OTHERS)
def test_other_roles_are_403(role):
    client = client_for(role)

    responses = [
        post(client, DAY_BODY | {"format": "XLSX"}),
        client.get(f"{URL}/1"),
        client.get(f"{URL}/1/file"),
    ]

    assert [response.status_code for response in responses] == [
        HTTPStatus.FORBIDDEN,
    ] * 3
    assert not BackgroundTask.objects.exists()


def test_anonymous_is_401():
    client = Client()

    assert post(client, DAY_BODY | {"format": "PDF"}).status_code == 401  # noqa: PLR2004
    assert client.get(f"{URL}/1").status_code == HTTPStatus.UNAUTHORIZED
    assert client.get(f"{URL}/1/file").status_code == HTTPStatus.UNAUTHORIZED


# ---------------------------------------------------------------------------
# Lọc sai: 422 theo trường, không xếp việc.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        ({"end": DAY.start.isoformat()}, {"end": [kpi_rules.ORDER_ERROR]}),
        (
            {"end": (DAY.start + timedelta(days=367)).isoformat()},
            {"end": [kpi_rules.SPAN_ERROR]},
        ),
        (
            {"block_codes": ["Z9"]},
            {"block_codes": [kpi_rules.UNKNOWN_BLOCK_ERROR.format(code="Z9")]},
        ),
        ({"zone": "X"}, {"zone": [kpi_rules.ZONE_ERROR]}),
        ({"vessel_visit_id": 999_999}, {"vessel_visit_id": [kpi_rules.VESSEL_ERROR]}),
    ],
)
def test_bad_filter_is_422_and_nothing_is_queued(change, fields):
    Yard()

    response = post(client_for(), DAY_BODY | {"format": "XLSX"} | change)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == fields
    assert not BackgroundTask.objects.exists()


def test_future_start_and_bad_format_are_422():
    future = timezone.now() + timedelta(days=2)
    client = client_for()

    future_start = post(
        client,
        {
            "format": "PDF",
            "start": future.isoformat(),
            "end": (future + timedelta(days=1)).isoformat(),
        },
    )
    bad_format = post(client, DAY_BODY | {"format": "CSV"})

    assert future_start.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert future_start.json()["fields"] == {"start": [kpi_rules.FUTURE_START_ERROR]}
    assert bad_format.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "format" in bad_format.json()["fields"]
    assert not BackgroundTask.objects.exists()


def test_valid_body_without_idempotency_key_is_422_and_nothing_is_queued():
    response = client_for().post(
        URL,
        data=DAY_BODY | {"format": "XLSX"},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert set(body["fields"]) == {"Idempotency-Key"}
    assert not BackgroundTask.objects.exists()


def test_same_idempotency_key_returns_same_task():
    client = client_for()
    key = str(uuid4())
    body = DAY_BODY | {"format": "XLSX"}

    first = post(client, body, key)
    again = post(client, body, key)

    assert first.status_code == again.status_code == HTTPStatus.ACCEPTED
    assert first.json() == again.json()
    assert BackgroundTask.objects.count() == 1


# ---------------------------------------------------------------------------
# Trạng thái, tải file, audit.
# ---------------------------------------------------------------------------


def test_done_export_downloads_with_safe_headers_and_audit(yard):  # noqa: F811
    client = client_for()
    task_id = start(client, "PDF", zone="H")
    run_worker()

    status = status_of(client, task_id)
    response = client.get(f"{URL}/{task_id}/file")

    assert status == {
        "id": task_id,
        "format": "PDF",
        "status": "DONE",
        "progress_done": 2,
        "progress_total": None,
        "error": None,
        "file_name": "bao-cao-kpi_2026-11-10_2026-11-10.pdf",
        "rows": status["rows"],
        "truncated": False,
        "simulated": False,
        "ready": True,
        "expired": False,
    }
    assert status["rows"] > 0
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        'attachment; filename="bao-cao-kpi_2026-11-10_2026-11-10.pdf"'
    )
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response.content.startswith(b"%PDF")
    [entry] = AuditEntry.objects.filter(action="REPORT_EXPORT_DOWNLOAD")
    assert entry.object_type == "ReportExport"
    assert entry.object_id == task_id
    assert entry.object_code == "bao-cao-kpi_2026-11-10_2026-11-10.pdf"
    # Kèm bộ lọc của việc xuất: dữ liệu nào đã ra khỏi hệ thống.
    assert entry.after == {
        "format": "PDF",
        "rows": status["rows"],
        "truncated": False,
        "filter": {
            "start": DAY.start.isoformat(),
            "end": DAY.end.isoformat(),
            "block_codes": [],
            "zone": "H",
            "vessel_visit_id": None,
        },
    }


def test_xlsx_download_content_type(yard):  # noqa: F811
    client = client_for(Role.DISPATCHER_ADMIN)
    task_id = start(client, "XLSX")
    run_worker()

    response = client.get(f"{URL}/{task_id}/file")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == rules.CONTENT_TYPES[rules.ExportFormat.XLSX]
    assert response.content.startswith(b"PK")


def test_not_done_yet_is_404_for_file():
    client = client_for()
    task_id = start(client)

    response = client.get(f"{URL}/{task_id}/file")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert not AuditEntry.objects.filter(action="REPORT_EXPORT_DOWNLOAD").exists()


def test_no_data_is_failed_with_message():
    Yard()
    empty_day = day_range(vn(20, 0).date())
    client = client_for()
    task_id = start(
        client,
        "PDF",
        start=empty_day.start.isoformat(),
        end=empty_day.end.isoformat(),
    )
    run_worker()

    status = status_of(client, task_id)

    assert status["status"] == "FAILED"
    assert status["error"] == {
        "code": "REPORT_NO_DATA",
        "message": ERROR_MESSAGES[ErrorCode.REPORT_NO_DATA],
    }
    assert (status["ready"], status["file_name"]) == (False, None)
    assert client.get(f"{URL}/{task_id}/file").status_code == HTTPStatus.NOT_FOUND


def test_other_user_and_other_kind_are_404(yard):  # noqa: F811
    owner = client_for()
    task_id = start(owner, "XLSX")
    run_worker()
    other = client_for(Role.MANAGER)
    import_task = BackgroundTask.objects.create(kind="IMPORT_VALIDATE", actor_id=None)

    responses = [
        other.get(f"{URL}/{task_id}"),
        other.get(f"{URL}/{task_id}/file"),
        owner.get(f"{URL}/{import_task.pk}"),
        owner.get(f"{URL}/{import_task.pk}/file"),
        owner.get(f"{URL}/999999999"),
    ]

    assert {response.status_code for response in responses} == {HTTPStatus.NOT_FOUND}
    assert responses[0].json()["code"] == "NOT_FOUND"
    assert not AuditEntry.objects.filter(action="REPORT_EXPORT_DOWNLOAD").exists()


def test_purged_file_is_not_ready_and_404(
    yard,  # noqa: F811 (fixture)
    settings,
    private_files_root,
    django_capture_on_commit_callbacks,
):
    settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = 7
    client = client_for()
    task_id = start(client, "XLSX")
    run_worker()
    BackgroundTask.objects.filter(pk=task_id).update(
        finished_at=timezone.now() - timedelta(days=8),
    )
    with django_capture_on_commit_callbacks(execute=True):
        worker.purge_expired()

    status = status_of(client, task_id)

    assert (status["status"], status["ready"], status["expired"]) == (
        "DONE",
        False,
        True,
    )
    assert client.get(f"{URL}/{task_id}/file").status_code == HTTPStatus.NOT_FOUND


def test_missing_file_is_404(yard, private_files_root):  # noqa: F811
    client = client_for()
    task_id = start(client, "XLSX")
    run_worker()
    stored = BackgroundTask.objects.get(pk=task_id).result
    assert isinstance(stored, dict)
    name = stored["file"]
    (private_files_root / name).unlink()

    assert status_of(client, task_id)["ready"] is False
    assert client.get(f"{URL}/{task_id}/file").status_code == HTTPStatus.NOT_FOUND


def test_task_id_out_of_range_is_422():
    response = client_for().get(f"{URL}/0")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
