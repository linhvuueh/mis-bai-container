"""I/O Matrix story 8.3 phần B: handler `REPORT_EXPORT` (`reporting.export`) chạy qua
worker thật (`claim_next` + `run_task`) hoặc gọi thẳng với `TaskContext`.

Bộ dữ liệu có đáp số biết trước của `test_kpi_services` (ngày 10/11/2026 giờ Việt Nam,
14 sự kiện vị trí trong khoảng). Kho riêng trỏ về thư mục tạm của mỗi test (fixture
`private_files_root`).
"""

from __future__ import annotations

import io
import math
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.utils import timezone
from openpyxl import load_workbook

from mis.common import history
from mis.common import tasks
from mis.common import worker
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.roles import Role
from mis.common.rules.tasks import TaskStatus
from mis.common.services import shift_clock
from mis.common.tests.import_helpers import run_worker
from mis.identity.tests.factories import UserFactory
from mis.reporting import export
from mis.reporting import services
from mis.reporting.rules import export as rules
from mis.reporting.rules.periods import day_range
from mis.reporting.tests.test_kpi_services import DAY
from mis.reporting.tests.test_kpi_services import Yard
from mis.reporting.tests.test_kpi_services import vn
from mis.reporting.tests.test_kpi_services import yard  # noqa: F401 (fixture)

if TYPE_CHECKING:
    from pathlib import Path

    from mis.identity.models import User

pytestmark = pytest.mark.django_db

EVENTS_IN_DAY = 14


@pytest.fixture
def manager() -> User:
    return UserFactory.create(role=Role.MANAGER, name="Mina Quản Lý")


def enqueue(
    user: User,
    export_format: rules.ExportFormat,
    kpi_filter: services.KpiFilter | None = None,
) -> int:
    return services.start_report_export(
        user_actor(user),
        export_format,
        kpi_filter or services.KpiFilter(DAY.start, DAY.end),
    )


def run(
    user: User,
    export_format: rules.ExportFormat,
    **filters: Any,
) -> BackgroundTask:
    """Xếp một việc xuất rồi chạy worker; trả task sau khi chạy."""
    kpi_filter = services.KpiFilter(
        filters.pop("start", DAY.start),
        filters.pop("end", DAY.end),
        **filters,
    )
    task_id = enqueue(user, export_format, kpi_filter)
    assert run_worker() == 1
    return BackgroundTask.objects.get(pk=task_id)


def result(task: BackgroundTask) -> dict[str, Any]:
    assert isinstance(task.result, dict), task.error
    return task.result


def stored_bytes(private_files_root: Path, task: BackgroundTask) -> bytes:
    return (private_files_root / result(task)["file"]).read_bytes()


def sheets(content: bytes) -> dict[str, list[list[Any]]]:
    workbook = load_workbook(io.BytesIO(content))
    return {
        sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
        for sheet in workbook.worksheets
    }


def kpi_table(rows: list[list[Any]]) -> list[list[Any]]:
    """Các dòng của bảng KPI (sau dòng tiêu đề `KPI_HEADERS`) trong sheet KPI."""
    start = next(
        index
        for index, row in enumerate(rows)
        if tuple(row[: len(rules.KPI_HEADERS)]) == rules.KPI_HEADERS
    )
    return rows[start + 1 :]


# ---------------------------------------------------------------------------
# Excel.
# ---------------------------------------------------------------------------


def test_xlsx_export_matches_kpi_report_page(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
):
    task = run(manager, rules.ExportFormat.XLSX)

    assert task.status == TaskStatus.SUCCEEDED, task.error
    assert task.result == {
        "file": f"task-files/reports/{task.pk}.xlsx",
        "file_name": "bao-cao-kpi_2026-11-10_2026-11-10.xlsx",
        "format": "XLSX",
        "rows": EVENTS_IN_DAY,
        "truncated": False,
        "simulated": False,
    }
    book = sheets(stored_bytes(private_files_root, task))
    assert list(book) == ["KPI", "Phân rã", "Tồn bãi", "Nhật ký"]
    expected = services.kpi_report_page(services.KpiFilter(DAY.start, DAY.end)).kpis
    table = kpi_table(book["KPI"])
    assert [row[:5] for row in table] == [
        [kpi.title, kpi.value, kpi.unit, kpi.sample_size, kpi.extra.get("p95")]
        for kpi in expected
    ]
    # Mỗi KPI kèm định nghĩa.
    assert [row[5] for row in table] == [kpi.definition for kpi in expected]
    header = {row[0]: row[1] for row in book["KPI"][:5]}
    assert header["Người xuất"] == "Mina Quản Lý"
    assert header["Bộ lọc"] == "Không lọc"
    assert "Ghi chú" not in header
    log = book["Nhật ký"]
    assert tuple(log[0]) == rules.EVENT_HEADERS
    assert len(log) == 1 + EVENTS_IN_DAY
    # Cột nguồn gợi ý có mặt; thời điểm là ngày giờ thật của Excel (giờ Việt Nam).
    assert log[0][7] == "Nguồn gợi ý"
    assert log[1][0] == vn(10, 15).replace(tzinfo=None)
    stock = book["Tồn bãi"]
    assert tuple(stock[0]) == rules.STOCK_HEADERS
    assert len(stock) > 1


def test_xlsx_text_cells_never_become_formulas(yard, manager, private_files_root):  # noqa: F811
    manager.name = "=HYPERLINK(1)"
    manager.save()

    task = run(manager, rules.ExportFormat.XLSX)

    workbook = load_workbook(io.BytesIO(stored_bytes(private_files_root, task)))
    cell = next(
        row[1] for row in workbook["KPI"].iter_rows() if row[0].value == "Người xuất"
    )
    assert cell.value == "=HYPERLINK(1)"
    assert cell.data_type == "s"


# ---------------------------------------------------------------------------
# PDF.
# ---------------------------------------------------------------------------


def test_pdf_export_embeds_dejavu(yard, manager, private_files_root, settings):  # noqa: F811
    settings.MIS_REPORT_PDF_MAX_EVENTS = 3

    task = run(manager, rules.ExportFormat.PDF, zone="H")

    assert task.status == TaskStatus.SUCCEEDED, task.error
    assert result(task)["file"] == f"task-files/reports/{task.pk}.pdf"
    assert result(task)["file_name"] == "bao-cao-kpi_2026-11-10_2026-11-10.pdf"
    content = stored_bytes(private_files_root, task)
    assert content.startswith(b"%PDF")
    # Font TrueType nhúng (subset), cả bản thường lẫn bản đậm.
    assert b"/FontFile2" in content
    assert b"+DejaVuSansBook" in content
    assert b"+DejaVuSansBold" in content


# ---------------------------------------------------------------------------
# Chạy lại, không có dữ liệu, cắt trần, giả lập.
# ---------------------------------------------------------------------------


def test_attempt_two_overwrites_same_file(yard, manager, private_files_root):  # noqa: F811
    task = run(manager, rules.ExportFormat.XLSX)
    first = task.result
    ctx = tasks.TaskContext(
        task_id=task.pk,
        payload=task.payload,
        actor=tasks.system_actor_for(manager.pk),
        attempt=2,
        _worker_id="khac@may:1",
        _requeue_count=1,
    )

    again = export.run_report_export(ctx)

    assert again == first
    files = list((private_files_root / "task-files" / "reports").iterdir())
    assert [path.name for path in files] == [f"{task.pk}.xlsx"]


def test_no_data_fails_with_report_no_data(manager, private_files_root):
    Yard()  # chỉ có block, RTG, chuyến: không sự kiện, không lệnh.
    empty_day = day_range(vn(20, 0).date())

    task = run(
        manager,
        rules.ExportFormat.PDF,
        start=empty_day.start,
        end=empty_day.end,
    )

    assert task.status == TaskStatus.FAILED
    assert task.error == {
        "code": "REPORT_NO_DATA",
        "message": ERROR_MESSAGES[ErrorCode.REPORT_NO_DATA],
    }
    assert task.result is None
    assert not (private_files_root / "task-files").exists()


def test_events_over_cap_are_truncated(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
    settings,
):
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = 5

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (5, True)
    book = sheets(stored_bytes(private_files_root, task))
    notes = [row[1] for row in book["KPI"] if row[0] == "Ghi chú"]
    assert notes == [rules.TRUNCATED_NOTE.format(count=5)]
    log = [row for row in book["Nhật ký"] if any(cell is not None for cell in row)]
    assert len(log) == 1 + 5 + 1
    assert log[-1][0] == rules.TRUNCATED_NOTE.format(count=5)


def test_exact_cap_is_not_truncated(yard, manager, settings):  # noqa: F811
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = EVENTS_IN_DAY

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (EVENTS_IN_DAY, False)


def test_simulated_window_is_noted(yard, manager, private_files_root):  # noqa: F811
    history.record_simulation_run(
        SYSTEM,
        started_at=vn(10, 6),
        ended_at=vn(10, 7),
        days=1,
        scale=1.0,
        summary={},
    )

    task = run(manager, rules.ExportFormat.XLSX)

    assert result(task)["simulated"] is True
    book = sheets(stored_bytes(private_files_root, task))
    assert ["Ghi chú", "Có dữ liệu giả lập"] in [row[:2] for row in book["KPI"]]


def test_bad_payload_fails_with_validation_error(manager):
    task_id = BackgroundTask.objects.create(
        kind=rules.REPORT_EXPORT_TASK,
        payload={"format": "CSV"},
        actor_id=manager.pk,
    ).pk

    run_worker()

    task = BackgroundTask.objects.get(pk=task_id)
    assert task.status == TaskStatus.FAILED
    assert isinstance(task.error, dict)
    assert task.error["code"] == "VALIDATION_ERROR"


def test_progress_counts_pages(yard, manager):  # noqa: F811
    task = run(manager, rules.ExportFormat.XLSX)

    # Trang KPI, rồi một trang nhật ký (14 dòng < 200).
    assert task.progress_done == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Dọn file.
# ---------------------------------------------------------------------------


def test_purge_removes_export_file_and_status_reports_not_ready(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
    settings,
    django_capture_on_commit_callbacks,
):
    settings.MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = 7
    task = run(manager, rules.ExportFormat.PDF)
    path = private_files_root / result(task)["file"]
    assert path.exists()
    actor = user_actor(manager)
    assert services.get_report_export(actor, task.pk).ready is True
    BackgroundTask.objects.filter(pk=task.pk).update(
        finished_at=timezone.now() - timedelta(days=8),
    )

    with django_capture_on_commit_callbacks(execute=True):
        purged = worker.purge_expired()

    assert purged.registered[worker.TASK_FILE_PURGE] == 1
    assert not path.exists()
    view = services.get_report_export(actor, task.pk)
    assert (view.ready, view.expired, view.status) == (False, True, "DONE")


# ---------------------------------------------------------------------------
# Đọc nhật ký nhiều trang, trần PDF, nhãn bộ lọc, định dạng số (review 8.3 phần B).
# ---------------------------------------------------------------------------


def all_event_rows() -> list[list[Any]]:
    """Mọi dòng nhật ký của ngày (một trang 200 dòng), mới nhất trước, như sheet."""
    page = services.report_events(services.KpiFilter(DAY.start, DAY.end), limit=200)
    assert page.next_cursor is None
    tz = shift_clock().tz
    # Ô rỗng ("") đọc lại từ xlsx là None.
    return [
        [None if cell == "" else cell for cell in row]
        for row in rules.event_rows(page.items, tz)
    ]


def log_rows(book: dict[str, list[list[Any]]]) -> list[list[Any]]:
    """Các dòng sự kiện của sheet Nhật ký (bỏ tiêu đề, dòng trống, ghi chú cắt)."""
    rows = [row for row in book["Nhật ký"][1:] if any(c is not None for c in row)]
    return [row for row in rows if len([c for c in row if c is not None]) > 1]


def test_events_read_over_several_pages(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
    monkeypatch,
):
    monkeypatch.setattr(export, "MAX_LIMIT", 4)

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (EVENTS_IN_DAY, False)
    rows = log_rows(sheets(stored_bytes(private_files_root, task)))
    # 14 sự kiện khác nhau, đúng thứ tự mới nhất trước, không lặp ở ranh giới trang.
    assert rows == all_event_rows()
    assert len(rows) == EVENTS_IN_DAY
    # Trang KPI, rồi 4 trang nhật ký (4 + 4 + 4 + 2).
    assert task.progress_done == 1 + math.ceil(EVENTS_IN_DAY / 4)


def test_cap_mid_page_on_a_later_page_is_truncated(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
    monkeypatch,
    settings,
):
    monkeypatch.setattr(export, "MAX_LIMIT", 4)
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = 10  # giữa trang thứ ba (9..12)

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (10, True)
    rows = log_rows(sheets(stored_bytes(private_files_root, task)))
    assert rows == all_event_rows()[:10]


def test_cap_on_page_boundary_with_more_rows_is_truncated(
    yard,  # noqa: F811 (fixture)
    manager,
    monkeypatch,
    settings,
):
    monkeypatch.setattr(export, "MAX_LIMIT", 4)
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = 8  # hết trang thứ hai, còn 6 dòng sau

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (8, True)


def test_cap_on_page_boundary_without_more_rows_is_not_truncated(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
    monkeypatch,
    settings,
):
    monkeypatch.setattr(export, "MAX_LIMIT", 7)
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = EVENTS_IN_DAY  # đúng hết trang thứ hai

    task = run(manager, rules.ExportFormat.XLSX)

    assert (result(task)["rows"], result(task)["truncated"]) == (EVENTS_IN_DAY, False)
    book = sheets(stored_bytes(private_files_root, task))
    assert "Ghi chú" not in [row[0] for row in book["KPI"]]
    assert task.progress_done == 1 + 2


def test_non_positive_caps_do_not_slice_wrong(
    yard,  # noqa: F811 (fixture)
    manager,
    settings,
):
    settings.MIS_REPORT_EXPORT_MAX_EVENTS = 0
    settings.MIS_REPORT_PDF_MAX_EVENTS = -3

    task = run(manager, rules.ExportFormat.PDF)

    assert task.status == TaskStatus.SUCCEEDED, task.error
    assert (result(task)["rows"], result(task)["truncated"]) == (1, True)


class PdfSpy:
    """Ghi bảng (`_pdf_table`) và đoạn chữ (`multi_cell`) mà `pdf_bytes` vẽ."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tables: dict[tuple[str, ...], list[Any]] = {}
        self.texts: list[str] = []
        new_pdf = export._new_pdf  # noqa: SLF001
        draw_table = export._pdf_table  # noqa: SLF001

        def spied_pdf() -> Any:
            pdf = new_pdf()
            multi_cell = pdf.multi_cell

            def spied_multi_cell(w: Any, h: Any, text: str = "", **kwargs: Any) -> Any:
                self.texts.append(text)
                return multi_cell(w, h, text, **kwargs)

            monkeypatch.setattr(pdf, "multi_cell", spied_multi_cell)
            return pdf

        def spied_table(pdf: Any, headers: Any, rows: Any, widths: Any) -> None:
            self.tables[tuple(headers)] = list(rows)
            draw_table(pdf, headers, rows, widths)

        monkeypatch.setattr(export, "_new_pdf", spied_pdf)
        monkeypatch.setattr(export, "_pdf_table", spied_table)


def test_pdf_events_over_pdf_cap_print_note(
    yard,  # noqa: F811 (fixture)
    manager,
    monkeypatch,
    settings,
):
    settings.MIS_REPORT_PDF_MAX_EVENTS = 3
    spy = PdfSpy(monkeypatch)

    task = run(manager, rules.ExportFormat.PDF)

    assert task.status == TaskStatus.SUCCEEDED, task.error
    # File vẫn đếm đủ dòng; PDF chỉ in 3 dòng nhật ký kèm ghi chú.
    assert result(task)["rows"] == EVENTS_IN_DAY
    assert len(spy.tables[rules.EVENT_HEADERS]) == 3  # noqa: PLR2004
    assert rules.PDF_EVENTS_NOTE.format(shown=3) in spy.texts


def test_pdf_events_within_pdf_cap_have_no_note(
    yard,  # noqa: F811 (fixture)
    manager,
    monkeypatch,
    settings,
):
    settings.MIS_REPORT_PDF_MAX_EVENTS = EVENTS_IN_DAY
    spy = PdfSpy(monkeypatch)

    task = run(manager, rules.ExportFormat.PDF)

    assert task.status == TaskStatus.SUCCEEDED, task.error
    assert len(spy.tables[rules.EVENT_HEADERS]) == EVENTS_IN_DAY
    assert not [text for text in spy.texts if "Excel" in text]


def test_vessel_filter_shows_vessel_code(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
):
    task = run(manager, rules.ExportFormat.XLSX, vessel_visit_id=yard.visit.pk)

    assert task.status == TaskStatus.SUCCEEDED, task.error
    header = {
        row[0]: row[1]
        for row in sheets(stored_bytes(private_files_root, task))["KPI"][:6]
    }
    code = f"{yard.visit.vessel_name} / {yard.visit.voyage_no}"
    assert header["Bộ lọc"] == f"Chuyến {code}"


def test_count_kpi_value_uses_integer_format(
    yard,  # noqa: F811 (fixture)
    manager,
    private_files_root,
):
    task = run(manager, rules.ExportFormat.XLSX)

    sheet = load_workbook(io.BytesIO(stored_bytes(private_files_root, task)))["KPI"]
    formats = {
        row[0].value: row[1].number_format
        for row in sheet.iter_rows()
        if row[1].value is not None and isinstance(row[1].value, int | float)
    }
    assert formats["Số lệnh theo trạng thái"] == export.INTEGER_FORMAT
    assert formats["Tỷ lệ đảo chuyển"] == export.DECIMAL_FORMAT
