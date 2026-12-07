"""I/O Matrix story 8.5 phần B: "Xuất CSV cho AI" — `POST /api/reports/ai-exports`
(`start_ai_history_export`), nhánh `AI_CSV` của handler `REPORT_EXPORT`
(`reporting.export.run_ai_csv_export`), đọc trạng thái và tải file qua đường của 8.3B.

AD-15: CSV của việc nền và JSON của mọi trang `GET /api/ext/v1/ai/container-visits`
là cùng tập dữ liệu, cùng thứ tự, cho cùng bộ lọc: so chữ với chữ, item JSON được trải
phẳng bằng một hàm tham chiếu độc lập (`expected_rows`). Bộ dữ liệu `ai_data` (khoảng
`[06:00, 23:00)` ngày 20/11/2026 UTC, 4 lượt), lượt `out` có `pod` "-ABC" (bị thoát);
fixture `empty` làm lượt `still` trả về với 0 đoạn vị trí. Worker chạy bằng
`claim_next` + `run_task`; kho riêng là thư mục tạm của mỗi test.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client

from mis.audit.models import AuditEntry
from mis.common import clock
from mis.common import history
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus
from mis.common.scopes import ExtScope
from mis.common.tests.import_helpers import run_worker
from mis.containers.models import Container
from mis.identity import services as identity_services
from mis.identity.models import User
from mis.identity.tests.factories import UserFactory
from mis.reporting import export
from mis.reporting import services
from mis.reporting.rules import export as rules
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.tests import ai_data
from mis.reporting.tests.ai_data import END
from mis.reporting.tests.ai_data import START
from mis.reporting.tests.ai_data import at

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.django_db

URL = "/api/reports/ai-exports"
EXPORTS_URL = "/api/reports/exports"
EXT_URL = "/api/ext/v1/ai/container-visits"
BODY = {"start": START.isoformat(), "end": END.isoformat()}
FILE_NAME = "du-lieu-ai_2026-11-20_2026-11-21.csv"
OUT_POD = "-ABC"
VISIT_COLUMNS = [
    "visit_id",
    "container_number",
    "category",
    "direction",
    "vgm_kg",
    "vessel_visit",
    "vessel_visit_id",
    "pod",
    "yard_in_at",
    "yard_out_at",
    "exit",
    "dwell_hours",
    "simulated",
]
# Cột vị trí của CSV -> khóa của đoạn vị trí trong JSON.
POSITION_KEYS = {
    "slot": "slot",
    "position_from": "from",
    "position_to": "to",
    "cause": "cause",
    "suggestion_source": "suggestion_source",
    "fallback_version": "fallback_version",
}
HEADER = [*VISIT_COLUMNS, "position_index", *POSITION_KEYS]
# Ký tự đầu ô được thêm một `'` (chống chèn công thức, không mất thông tin).
ESCAPED_STARTS = ("=", "+", "-", "@", "\t", "\r", "'")


@pytest.fixture(autouse=True)
def _rate_limits(settings):
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture
def data() -> ai_data.AiYard:
    built = ai_data.build()
    Container.objects.filter(pk=built.out).update(pod=OUT_POD)
    return built


@pytest.fixture
def empty(data, monkeypatch) -> int:
    """Lượt `still` trả về với `positions` rỗng.

    CSDL không cho PLACE thiếu ô đích (ràng buộc `audit_event_shape_by_kind`), nên nhánh
    "0 đoạn" của phần A không dựng được bằng dữ liệu thật. Thay vào đó, đầu ra của hàm
    truy vấn duy nhất `services.ai_container_visits` bị sửa cho lượt này; handler CSV
    và API ngoài cùng gọi hàm đó qua module `services`, nên hai phía cùng thấy lượt 0
    đoạn."""
    real = services.ai_container_visits

    def without_positions(kpi_filter, **kwargs):
        page = real(kpi_filter, **kwargs)
        items = [
            replace(item, positions=[]) if item.visit_id == data.still else item
            for item in page.items
        ]
        return replace(page, items=items)

    monkeypatch.setattr(services, "ai_container_visits", without_positions)
    return data.still


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


def client_for(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def post(client: Client, body: dict[str, Any], url: str = URL):
    return client.post(
        url,
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": str(uuid4())},
    )


def enqueue(user: User, kpi_filter: services.KpiFilter | None = None) -> int:
    return services.start_ai_history_export(
        user_actor(user),
        kpi_filter or services.KpiFilter(START, END),
    )


def run(user: User, kpi_filter: services.KpiFilter | None = None) -> BackgroundTask:
    """Xếp một việc xuất CSV cho AI rồi chạy worker; trả task sau khi chạy."""
    task_id = enqueue(user, kpi_filter)
    assert run_worker() == 1
    return BackgroundTask.objects.get(pk=task_id)


def csv_rows(private_files_root: Path, task: BackgroundTask) -> list[list[str]]:
    assert task.status == TaskStatus.SUCCEEDED, task.error
    assert isinstance(task.result, dict)
    content = (private_files_root / task.result["file"]).read_bytes()
    assert content.startswith(b"\xef\xbb\xbf")
    text = content.decode("utf-8-sig")
    assert "\r\n" in text
    return list(csv.reader(io.StringIO(text, newline="")))


def reference_text(value: Any) -> str:
    """Chữ mong đợi của một giá trị JSON trong ô CSV (tham chiếu độc lập với
    `csv_writer`): null trống, bool true/false, số như JSON in ra, chuỗi bắt đầu bằng
    ký tự thoát thì thêm một `'`."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    assert isinstance(value, str), value
    return "'" + value if value.startswith(ESCAPED_STARTS) else value


def expected_rows(items: list[dict[str, Any]]) -> list[list[str]]:
    """Trải phẳng item JSON của API ngoài thành các dòng CSV mong đợi (gồm tiêu đề)."""
    rows = [HEADER]
    for item in items:
        assert list(item) == [*VISIT_COLUMNS, "positions"]
        visit = [reference_text(item[name]) for name in VISIT_COLUMNS]
        if not item["positions"]:
            rows.append([*visit, "", *([""] * len(POSITION_KEYS))])
            continue
        for index, position in enumerate(item["positions"]):
            assert list(position) == list(POSITION_KEYS.values())
            rows.append(
                [
                    *visit,
                    str(index),
                    *(reference_text(position[key]) for key in POSITION_KEYS.values()),
                ],
            )
    return rows


def ext_items(user: User, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Mọi item của mọi trang API ngoài (trang 1 lượt, để chắc chắn đi qua cursor)."""
    key = identity_services.issue_api_key(user_actor(user), ExtScope.AI).key
    items: list[dict[str, Any]] = []
    cursor = None
    while True:
        query = {**params, "limit": 1, **({"cursor": cursor} if cursor else {})}
        response = Client().get(
            EXT_URL,
            query,
            headers={"Authorization": f"Bearer {key}"},
        )
        assert response.status_code == HTTPStatus.OK, response.content
        body = response.json()
        items.extend(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return items


# ---------------------------------------------------------------------------
# AD-15: CSV và JSON cùng tập dữ liệu.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filters", "params", "has_empty"),
    [
        ({}, {}, True),
        (
            {"zone": "H", "block_codes": frozenset({"H2", "H3"})},
            {"zone": "H", "block": ["H2", "H3"]},
            True,
        ),
        ({"block_codes": frozenset({"F1", "F2"})}, {"block": ["F1", "F2"]}, False),
    ],
)
def test_csv_and_ext_json_are_the_same_rows(  # noqa: PLR0913, PLR0917 (fixture và tham số của parametrize)
    data,
    empty,
    dispatcher,
    private_files_root,
    monkeypatch,
    filters,
    params,
    has_empty,
):
    # Trang của handler 2 lượt: đi qua vòng cursor như khi có nhiều lượt.
    monkeypatch.setattr(export, "MAX_LIMIT", 2)

    task = run(dispatcher, services.KpiFilter(START, END, **filters))

    from_json = ext_items(
        dispatcher,
        {"from": START.isoformat(), "to": END.isoformat(), **params},
    )
    assert from_json
    assert csv_rows(private_files_root, task) == expected_rows(from_json)
    visit_ids = [item["visit_id"] for item in from_json]
    assert (empty in visit_ids) is has_empty
    if has_empty:
        # Dữ liệu chạm các nhánh của phép tuần tự hóa: 0 đoạn, chuỗi bị thoát, số
        # thực, null.
        [empty_item] = [item for item in from_json if item["visit_id"] == empty]
        assert empty_item["positions"] == []
    if data.out in visit_ids:
        [out_item] = [item for item in from_json if item["visit_id"] == data.out]
        assert (out_item["pod"], out_item["dwell_hours"]) == (OUT_POD, 4.5)
        assert out_item["vessel_visit"] is None


def test_success_layout_header_and_result(data, empty, dispatcher, private_files_root):
    task = run(dispatcher)

    rows = csv_rows(private_files_root, task)

    assert task.result == {
        "file": f"task-files/reports/{task.pk}.csv",
        "file_name": FILE_NAME,
        "format": "AI_CSV",
        "rows": 4,
        "truncated": False,
        "simulated": False,
    }
    assert rows[0] == HEADER
    by_visit: dict[str, list[list[str]]] = {}
    for row in rows[1:]:
        by_visit.setdefault(row[0], []).append(row)
    # out 2 đoạn, still 0 đoạn (1 dòng trống), undone 2 (cặp hoàn tác không hiện),
    # moved 2.
    assert {visit: len(lines) for visit, lines in by_visit.items()} == {
        str(data.out): 2,
        str(data.still): 1,
        str(data.undone): 2,
        str(data.moved): 2,
    }
    [empty_row] = by_visit[str(empty)]
    assert empty_row[len(VISIT_COLUMNS) :] == [""] * (1 + len(POSITION_KEYS))
    assert empty_row[VISIT_COLUMNS.index("yard_in_at")] == "2026-11-19T10:00:00Z"
    out = by_visit[str(data.out)]
    # Cột của lượt lặp lại trên mọi dòng; null là ô trống; bool là true/false.
    assert out[0][: len(VISIT_COLUMNS)] == out[1][: len(VISIT_COLUMNS)]
    assert out[1] == [
        str(data.out),
        data.numbers[data.out],
        "GP",
        "EXPORT",
        "24100",
        "",
        "",
        "'-ABC",
        "2026-11-20T08:00:00Z",
        "2026-11-20T12:30:00Z",
        "TRUCK",
        "4.5",
        "false",
        "1",
        "F1-2-1-1",
        "2026-11-20T10:00:00Z",
        "2026-11-20T12:30:00Z",
        "ORDER",
        "FALLBACK",
        "FB-1",
    ]


def test_visit_without_positions_has_one_row_with_blank_position_columns():
    fields = [*VISIT_COLUMNS, "positions"]
    position_fields = list(POSITION_KEYS.values())
    items: list[dict[str, Any]] = [
        {name: index for index, name in enumerate(VISIT_COLUMNS)} | {"positions": []},
    ]

    rows = rules.ai_csv_rows(fields, position_fields, items)

    assert rules.ai_csv_header(fields, position_fields) == HEADER
    assert rows == [[*range(len(VISIT_COLUMNS)), *([None] * (1 + len(POSITION_KEYS)))]]


def test_header_follows_both_ext_schemas():
    visit_fields = export.ai_visit_fields()
    position_fields = export.ai_position_fields()

    assert visit_fields == [*VISIT_COLUMNS, "positions"]
    assert position_fields == list(POSITION_KEYS.values())
    assert rules.ai_csv_header(visit_fields, position_fields) == HEADER


def test_progress_is_reported_per_page(data, dispatcher, monkeypatch):
    monkeypatch.setattr(export, "MAX_LIMIT", 2)

    task = run(dispatcher)

    # Trang 0 lúc bắt đầu, rồi 2 trang lượt (4 lượt, trang 2 lượt).
    assert task.progress_done == 2  # noqa: PLR2004


def test_simulated_window_is_noted(data, dispatcher, private_files_root):
    history.record_simulation_run(
        SYSTEM,
        started_at=at(20, 7),
        ended_at=at(20, 8),
        days=1,
        scale=1.0,
        summary={},
    )

    task = run(dispatcher)

    csv_rows(private_files_root, task)
    assert task.result is not None
    assert task.result["simulated"] is True


# ---------------------------------------------------------------------------
# Trần, không dữ liệu, ô nguy hiểm.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("page_size", [2, 3, 200])
def test_cap_truncates_visits(  # noqa: PLR0913, PLR0917 (fixture và tham số của parametrize)
    data,
    dispatcher,
    private_files_root,
    settings,
    monkeypatch,
    page_size,
):
    settings.MIS_AI_EXPORT_MAX_VISITS = 2
    monkeypatch.setattr(export, "MAX_LIMIT", page_size)

    task = run(dispatcher)

    rows = csv_rows(private_files_root, task)
    assert task.result is not None
    assert (task.result["rows"], task.result["truncated"]) == (2, True)
    first_two = sorted([data.out, data.still, data.undone, data.moved])[:2]
    assert sorted({int(row[0]) for row in rows[1:]}) == first_two


def test_cap_equal_to_visit_count_is_not_truncated(
    data,
    dispatcher,
    private_files_root,
    settings,
    monkeypatch,
):
    settings.MIS_AI_EXPORT_MAX_VISITS = 4
    monkeypatch.setattr(export, "MAX_LIMIT", 2)

    task = run(dispatcher)

    csv_rows(private_files_root, task)
    assert task.result is not None
    assert (task.result["rows"], task.result["truncated"]) == (4, False)


def test_bad_cap_is_clamped_to_one(data, dispatcher, private_files_root, settings):
    settings.MIS_AI_EXPORT_MAX_VISITS = 0

    task = run(dispatcher)

    csv_rows(private_files_root, task)
    assert task.result is not None
    assert (task.result["rows"], task.result["truncated"]) == (1, True)


def test_no_visits_is_report_no_data(data, dispatcher, private_files_root):
    task = run(dispatcher, services.KpiFilter(at(18, 0), at(18, 23)))

    assert task.status == TaskStatus.FAILED
    assert task.error is not None
    assert task.error["code"] == "REPORT_NO_DATA"
    assert not list(private_files_root.rglob("*.csv"))


def test_formula_cells_are_escaped(data, dispatcher, private_files_root):
    Container.objects.filter(pk=data.still).update(pod="=1+2")

    task = run(dispatcher)

    rows = csv_rows(private_files_root, task)
    pod = HEADER.index("pod")
    [still] = [row for row in rows[1:] if row[0] == str(data.still)]
    assert still[pod] == "'=1+2"


def test_skipped_ids_after_the_cap_are_not_truncation(
    data,
    dispatcher,
    private_files_root,
    settings,
    monkeypatch,
):
    # Trang đầu đủ trần (out, still, undone) và còn cursor; lượt còn lại (moved) không
    # còn thuộc tính nên `ai_container_visits` bỏ qua: không có lượt thứ 4 thật.
    settings.MIS_AI_EXPORT_MAX_VISITS = 3
    monkeypatch.setattr(export, "MAX_LIMIT", 3)
    Container.objects.filter(pk=data.moved).delete()

    task = run(dispatcher)

    csv_rows(private_files_root, task)
    assert task.result is not None
    assert (task.result["rows"], task.result["truncated"]) == (3, False)


def test_future_end_is_cut_at_now(data, dispatcher, private_files_root, monkeypatch):
    seen: list[services.KpiFilter] = []
    real = services.ai_container_visits

    def spy(kpi_filter, **kwargs):
        seen.append(kpi_filter)
        return real(kpi_filter, **kwargs)

    monkeypatch.setattr(services, "ai_container_visits", spy)
    now = clock.now()
    data.event(
        "MOVE",
        data.still,
        now + timedelta(minutes=30),
        source="H2-1-1-1",
        target="H2-2-1-1",
    )

    task = run(
        dispatcher,
        services.KpiFilter(now - timedelta(days=1), now + timedelta(days=1)),
    )

    rows = csv_rows(private_files_root, task)
    assert str(data.still) in {row[0] for row in rows[1:]}
    assert "H2-2-1-1" not in str(rows)
    assert task.result is not None
    today = now.astimezone(services.shift_clock().tz).date().isoformat()
    assert task.result["file_name"].endswith(f"_{today}.csv")
    # Handler cắt `end` về giờ lúc chạy trước khi đọc trang đầu.
    assert seen
    assert all(now <= item.end <= clock.now() for item in seen)


# ---------------------------------------------------------------------------
# API: quyền, lọc sai, Idempotency-Key, trạng thái, tải file.
# ---------------------------------------------------------------------------


def test_dispatcher_starts_an_ai_export(dispatcher):
    response = post(client_for(dispatcher), BODY | {"zone": "H"})

    assert response.status_code == HTTPStatus.ACCEPTED, response.content
    task = BackgroundTask.objects.get(pk=response.json()["task_id"])
    assert task.kind == rules.REPORT_EXPORT_TASK
    assert task.payload == rules.export_payload(
        rules.ExportFormat.AI_CSV,
        services.KpiFilter(START, END, zone="H"),
    )


def test_manager_cannot_export_ai_csv_by_either_route():
    client = client_for(UserFactory.create(role=Role.MANAGER))

    forbidden = post(client, BODY)
    old_route = post(client, BODY | {"format": "AI_CSV"}, url=EXPORTS_URL)

    assert forbidden.status_code == HTTPStatus.FORBIDDEN
    assert old_route.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(old_route.json()["fields"]) == {"format"}
    assert not BackgroundTask.objects.exists()


def test_service_rejects_ai_csv_on_the_report_route():
    # Phòng thủ sâu: schema của API đã chặn AI_CSV, services chặn thêm.
    manager = UserFactory.create(role=Role.MANAGER)

    with pytest.raises(DomainError) as caught:
        services.start_report_export(
            user_actor(manager),
            rules.ExportFormat.AI_CSV,
            services.KpiFilter(START, END),
        )

    assert caught.value.fields == {"format": [rules.FORMAT_ERROR]}
    assert not BackgroundTask.objects.exists()


def test_dispatcher_cannot_use_the_old_route_for_ai_csv_either(dispatcher):
    response = post(
        client_for(dispatcher),
        BODY | {"format": "AI_CSV"},
        url=EXPORTS_URL,
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"format"}
    assert not BackgroundTask.objects.exists()


@pytest.mark.parametrize("role", [Role.GATE, Role.CUSTOMER, Role.RTG_OPERATOR])
def test_other_roles_are_403(role):
    response = post(client_for(UserFactory.create(role=role)), BODY)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not BackgroundTask.objects.exists()


def test_anonymous_is_401():
    assert post(Client(), BODY).status_code == HTTPStatus.UNAUTHORIZED


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"end": START.isoformat()}, "end"),
        ({"end": (START + timedelta(days=367)).isoformat()}, "end"),
        ({"block_codes": ["Z9"]}, "block_codes"),
        ({"zone": "X"}, "zone"),
        ({"vessel_visit_id": 999_999}, "vessel_visit_id"),
    ],
)
def test_bad_filter_is_422_and_nothing_is_queued(data, dispatcher, change, field):
    response = post(client_for(dispatcher), BODY | change)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert field in body["fields"]
    assert not BackgroundTask.objects.exists()


def test_future_start_is_422(dispatcher):
    future = clock.now() + timedelta(days=2)

    response = post(
        client_for(dispatcher),
        {"start": future.isoformat(), "end": (future + timedelta(days=1)).isoformat()},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"]["start"] == [kpi_rules.FUTURE_START_ERROR]
    assert not BackgroundTask.objects.exists()


def test_missing_idempotency_key_is_422(dispatcher):
    response = client_for(dispatcher).post(
        URL,
        data=BODY,
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"Idempotency-Key"}
    assert not BackgroundTask.objects.exists()


def test_status_download_and_audit(data, dispatcher):
    client = client_for(dispatcher)
    task_id = post(client, BODY).json()["task_id"]
    run_worker()

    status = client.get(f"{EXPORTS_URL}/{task_id}").json()
    response = client.get(f"{EXPORTS_URL}/{task_id}/file")

    assert (status["format"], status["status"], status["file_name"]) == (
        "AI_CSV",
        "DONE",
        FILE_NAME,
    )
    assert (status["rows"], status["truncated"], status["ready"]) == (4, False, True)
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == f'attachment; filename="{FILE_NAME}"'
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response.content.startswith(b"\xef\xbb\xbfvisit_id,")
    [entry] = AuditEntry.objects.filter(action="REPORT_EXPORT_DOWNLOAD")
    assert entry.object_id == task_id
    assert entry.object_code == FILE_NAME
    after = entry.after
    assert isinstance(after, dict)
    assert after["format"] == "AI_CSV"
    assert after["rows"] == 4  # noqa: PLR2004
    assert after["filter"]["start"] == START.isoformat()


def test_other_user_cannot_read_the_ai_export(data, dispatcher):
    task_id = post(client_for(dispatcher), BODY).json()["task_id"]
    run_worker()
    other = client_for(UserFactory.create(role=Role.DISPATCHER_ADMIN))

    assert other.get(f"{EXPORTS_URL}/{task_id}").status_code == HTTPStatus.NOT_FOUND
    assert (
        other.get(f"{EXPORTS_URL}/{task_id}/file").status_code == HTTPStatus.NOT_FOUND
    )


def test_no_data_status_message(data, dispatcher):
    client = client_for(dispatcher)
    task_id = post(
        client,
        {"start": at(18, 0).isoformat(), "end": at(18, 23).isoformat()},
    ).json()["task_id"]
    run_worker()

    status = client.get(f"{EXPORTS_URL}/{task_id}").json()

    assert status["status"] == "FAILED"
    assert status["error"] == {
        "code": "REPORT_NO_DATA",
        "message": ERROR_MESSAGES[ErrorCode.REPORT_NO_DATA],
    }


# ---------------------------------------------------------------------------
# Mất quyền sau khi xếp việc; tên file dự phòng.
# ---------------------------------------------------------------------------


def demote(user: User) -> None:
    User.objects.filter(pk=user.pk).update(role=Role.MANAGER)


def test_owner_demoted_after_done_cannot_read_or_download(data, dispatcher):
    client = client_for(dispatcher)
    task_id = post(client, BODY).json()["task_id"]
    run_worker()
    assert client.get(f"{EXPORTS_URL}/{task_id}").status_code == HTTPStatus.OK

    demote(dispatcher)

    assert client.get(f"{EXPORTS_URL}/{task_id}").status_code == HTTPStatus.NOT_FOUND
    file = client.get(f"{EXPORTS_URL}/{task_id}/file")
    assert file.status_code == HTTPStatus.NOT_FOUND
    assert not AuditEntry.objects.filter(action="REPORT_EXPORT_DOWNLOAD").exists()


def test_owner_demoted_before_run_fails_without_file(
    data,
    dispatcher,
    private_files_root,
):
    task_id = enqueue(dispatcher)
    demote(dispatcher)

    run_worker()

    task = BackgroundTask.objects.get(pk=task_id)
    assert task.status == TaskStatus.FAILED
    assert task.error is not None
    assert task.error["code"] == "PERMISSION_DENIED"
    assert not list(private_files_root.rglob("*.csv"))


def test_demotion_does_not_hide_xlsx_or_pdf_exports(dispatcher):
    client = client_for(dispatcher)
    response = post(client, BODY | {"format": "XLSX"}, url=EXPORTS_URL)
    task_id = response.json()["task_id"]

    demote(dispatcher)

    assert client.get(f"{EXPORTS_URL}/{task_id}").status_code == HTTPStatus.OK


def test_download_fallback_name_without_file_name(data, dispatcher):
    client = client_for(dispatcher)
    task_id = post(client, BODY).json()["task_id"]
    run_worker()
    task = BackgroundTask.objects.get(pk=task_id)
    assert isinstance(task.result, dict)
    result = {key: value for key, value in task.result.items() if key != "file_name"}
    BackgroundTask.objects.filter(pk=task_id).update(result=result)

    response = client.get(f"{EXPORTS_URL}/{task_id}/file")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Disposition"] == (
        f'attachment; filename="du-lieu-ai_{task_id}.csv"'
    )
