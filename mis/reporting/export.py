"""Xuất báo cáo Excel/PDF qua việc nền (FR-20; story 8.3 phần B).

Handler `run_report_export` của loại việc `REPORT_EXPORT` (đăng ký ở
`ReportingConfig.ready()`), chạy trên `worker-tasks`, ngoài transaction:

1. dựng lại bộ lọc từ payload (`rules.export.parse_payload`); bộ lọc được kiểm lại theo
   đúng đường của màn S2 khi gọi `services.kpi_report_page` (422 `VALIDATION_ERROR`);
2. đọc KPI bằng `kpi_report_page` và toàn bộ nhật ký tác nghiệp của khoảng bằng cách lặp
   `services.report_events` theo cursor (tối đa `MIS_REPORT_EXPORT_MAX_EVENTS` dòng,
   quá thì cắt và ghi chú trong file), báo tiến độ theo số trang đã đọc. Không tính lại
   KPI: file khớp màn S2 cùng kỳ;
3. khoảng không có dữ liệu (`rules.export.is_empty`): `DomainError(REPORT_NO_DATA)`,
   không ghi file;
4. ghi file vào kho riêng `STORAGES["private"]` tại
   `task-files/reports/<task_id>.<đuôi>` (ghi đè cùng tên, nên chạy lại lần hai cho
   cùng kết quả) và trả `result` theo quy
   ước `common.rules.tasks` (`file` dưới `task-files/`, `purge_task_files` dọn sau
   `MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` ngày).

Định dạng `AI_CSV` (story 8.5 phần B, `run_ai_csv_export`): lặp
`services.ai_container_visits` (hàm truy vấn duy nhất của FR-21) theo cursor, tuần tự
hóa mỗi lượt bằng đúng schema `AiContainerVisitOut` của API ngoài rồi trải phẳng mỗi
đoạn vị trí một dòng (`rules.export.ai_csv_rows`), ghi bằng
`common/exports/csv_writer.py`. Tối đa `MIS_AI_EXPORT_MAX_VISITS` lượt (quá thì cắt,
`truncated` true); không có lượt nào là `REPORT_NO_DATA`.

Excel: bốn sheet `KPI` (kèm phần đầu), `Phân rã`, `Tồn bãi`, `Nhật ký`, ghi bằng helper
của `common/imports/workbook.py` (chuỗi không thành công thức, bỏ ký tự cấm). PDF: A4
ngang, font DejaVu Sans nhúng (`reporting/fonts/`), có số trang; nhật ký in tối đa
`MIS_REPORT_PDF_MAX_EVENTS` dòng.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from openpyxl import Workbook

from mis.common import clock
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.exports.csv_writer import csv_bytes
from mis.common.imports.workbook import BOLD
from mis.common.imports.workbook import append_row
from mis.common.imports.workbook import fit_columns
from mis.common.imports.workbook import workbook_bytes
from mis.common.pagination import MAX_LIMIT
from mis.common.rules.tasks import TASK_FILE_KEY
from mis.common.rules.tasks import TASK_FILE_PREFIX
from mis.common.services import shift_clock
from mis.common.settle import long_transaction_timeout
from mis.reporting import services
from mis.reporting.rules import export as rules
from mis.reporting.schemas import AiContainerVisitOut
from mis.reporting.schemas import AiPositionOut

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import tzinfo

    from fpdf import FPDF
    from ninja import Schema
    from openpyxl.worksheet.worksheet import Worksheet

    from mis.common.tasks import TaskContext
    from mis.reporting.rules.kpi import KpiFilter
    from mis.reporting.rules.kpi import KpiResult

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_FAMILY = "DejaVu"
FONT_REGULAR = FONT_DIR / "DejaVuSans.ttf"
FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"

# Định dạng ô của Excel.
DECIMAL_FORMAT = "0.0"
INTEGER_FORMAT = "#,##0"
DATETIME_FORMAT = "dd/mm/yyyy hh:mm:ss"

NO_ROWS = "Không có dữ liệu."

# PDF A4 ngang: rộng 297 mm, lề 10 mm hai bên.
PDF_MARGIN = 10
PDF_WIDTH = 297 - 2 * PDF_MARGIN
PDF_FONT_SIZE = 8
PDF_LINE_HEIGHT = 4.5
# Tỉ lệ độ rộng cột của từng bảng (cộng lại là `PDF_WIDTH`).
KPI_WIDTHS = (35, 18, 18, 16, 16, 140, 34)
BREAKDOWN_WIDTHS = (50, 30, 60, 30, 30, 30, 47)
STOCK_WIDTHS = (40, 40, 60, 60, 77)
EVENT_WIDTHS = (36, 30, 28, 30, 30, 30, 20, 27, 24, 22)
HEADER_LABEL_WIDTH = 35


# ---------------------------------------------------------------------------
# Handler.
# ---------------------------------------------------------------------------


def _read_events(
    ctx: TaskContext,
    kpi_filter: KpiFilter,
    limit: int,
) -> tuple[list[services.ReportEvent], bool]:
    """Mọi dòng nhật ký của bộ lọc (mới nhất trước), lặp `report_events` theo cursor;
    quá `limit` dòng thì cắt ở `limit` (cờ thứ hai True). Báo tiến độ sau mỗi trang
    (trang KPI là trang 1).

    `next_cursor` khác None chỉ khi còn dòng sau trang (`keyset_page` đọc `limit + 1`),
    nên đủ đúng `limit` dòng mà còn cursor là thật sự còn dòng sau trần; trần trùng
    ranh giới trang mà hết dòng thì cursor None, không bị đánh dấu cắt."""
    events: list[services.ReportEvent] = []
    cursor: str | None = None
    pages = 1
    while True:
        page = services.report_events(kpi_filter, cursor=cursor, limit=MAX_LIMIT)
        events.extend(page.items)
        pages += 1
        ctx.report_progress(pages)
        cursor = page.next_cursor
        if len(events) > limit or (len(events) == limit and cursor is not None):
            return events[:limit], True
        if cursor is None:
            return events, False


def run_report_export(ctx: TaskContext) -> dict[str, Any]:
    """Handler của việc `REPORT_EXPORT` (docstring module). Trả `file`, `file_name`,
    `format`, `rows` (số dòng nhật ký trong file), `truncated`, `simulated`."""
    # Story 8.6 phần A: nâng `transaction_timeout` lên giới hạn dài (vẫn hữu hạn: một
    # lần xuất kẹt không chặn mãi hàng đợi tuần tự của worker-tasks) trên kết nối của
    # worker-tasks trong lúc xuất. Việc xuất chỉ đọc sổ (không ghi OperationEvent, nên
    # không ảnh hưởng cửa sổ ổn định của AD-10), khoảng tới 366 ngày, và tồn bãi quá khứ
    # phải replay sổ từ đầu: câu đọc dài dần theo lịch sử. Trả lại khi xong.
    with long_transaction_timeout():
        return _run_report_export(ctx)


def _run_report_export(ctx: TaskContext) -> dict[str, Any]:
    request, problems = rules.parse_payload(ctx.payload)
    if request is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    ctx.report_progress(0)
    if request.format is rules.ExportFormat.AI_CSV:
        return run_ai_csv_export(ctx, request.kpi_filter)
    page = services.kpi_report_page(request.kpi_filter)
    ctx.report_progress(1)
    # Trần cấu hình sai (<= 0) không làm cắt sai: tối thiểu một dòng.
    events, truncated = _read_events(
        ctx,
        request.kpi_filter,
        max(settings.MIS_REPORT_EXPORT_MAX_EVENTS, 1),
    )
    if rules.is_empty(page.kpis, len(events)):
        raise DomainError(ErrorCode.REPORT_NO_DATA)
    tz = shift_clock().tz
    labels = services.report_export_labels(
        ctx.actor.on_behalf_of,
        request.kpi_filter.vessel_visit_id,
    )
    header = rules.ExportHeader(
        start=page.period.start,
        end=page.period.end,
        kpi_filter=request.kpi_filter,
        generated_at=page.generated_at,
        exported_by=labels.exported_by,
        simulated=page.simulated,
        vessel_code=labels.vessel_code,
        truncated_at=len(events) if truncated else None,
    )
    if request.format is rules.ExportFormat.XLSX:
        content = xlsx_bytes(header, page.kpis, events, tz)
    else:
        content = pdf_bytes(
            header,
            page.kpis,
            events,
            tz,
            pdf_max_events=max(settings.MIS_REPORT_PDF_MAX_EVENTS, 0),
        )
    name = rules.storage_name(TASK_FILE_PREFIX, ctx.task_id, request.format)
    _store(name, content)
    return {
        TASK_FILE_KEY: name,
        # Cùng khoảng với phần đầu file (đã cắt ở `now` khi khoảng chưa kết thúc).
        "file_name": rules.file_name(
            page.period.start,
            page.period.end,
            request.format,
            tz,
        ),
        "format": request.format.value,
        "rows": len(events),
        "truncated": truncated,
        "simulated": page.simulated,
    }


def _aliases(schema: type[Schema]) -> list[str]:
    return [
        field.serialization_alias or field.alias or name
        for name, field in schema.model_fields.items()
    ]


def ai_visit_fields() -> list[str]:
    """Tên các trường của một lượt trong JSON của API ngoài (alias của
    `AiContainerVisitOut`), theo thứ tự của schema."""
    return _aliases(AiContainerVisitOut)


def ai_position_fields() -> list[str]:
    """Tên các trường của một đoạn vị trí trong JSON của API ngoài (alias của
    `AiPositionOut`, vd. `from`), theo thứ tự của schema."""
    return _aliases(AiPositionOut)


def _read_ai_visits(
    ctx: TaskContext,
    kpi_filter: KpiFilter,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Mọi lượt của bộ lọc (tăng dần theo `visit_id`) dạng item JSON của API ngoài
    (`AiContainerVisitOut.model_dump(mode="json", by_alias=True)`), lặp
    `ai_container_visits` theo cursor; quá `limit` lượt thì cắt ở `limit` (cờ thứ hai
    True). Báo tiến độ sau mỗi trang.

    Chỉ báo cắt khi thật sự đọc được lượt thứ `limit + 1`: trang có thể bỏ qua id
    (lượt không còn thuộc tính), nên đủ `limit` lượt mà còn cursor thì đọc tiếp trang
    sau để biết."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0
    while True:
        page = services.ai_container_visits(kpi_filter, cursor=cursor, limit=MAX_LIMIT)
        items.extend(
            AiContainerVisitOut.model_validate(visit).model_dump(
                mode="json",
                by_alias=True,
            )
            for visit in page.items
        )
        pages += 1
        ctx.report_progress(pages)
        cursor = page.next_cursor
        if len(items) > limit:
            return items[:limit], True
        if cursor is None:
            return items, False


def run_ai_csv_export(ctx: TaskContext, kpi_filter: KpiFilter) -> dict[str, Any]:
    """Nhánh `AI_CSV` của `run_report_export` (docstring module). Người xếp việc phải
    còn quyền `start_ai_history_export` lúc chạy (bị hạ vai trò thì việc thất bại với
    PERMISSION_DENIED, không ghi file). `end` ở tương lai được cắt về giờ lúc chạy trước
    khi đọc trang đầu, nên mốc cắt của dữ liệu, tên file và cờ `simulated` cùng một
    khoảng. Trả `file`, `file_name`, `format`, `rows` (số lượt đã ghi), `truncated`,
    `simulated`."""
    if not services.may_export_ai(ctx.actor.on_behalf_of):
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    kpi_filter = replace(kpi_filter, end=min(kpi_filter.end, clock.now()))
    # Trần cấu hình sai (<= 0) không làm cắt sai: tối thiểu một lượt.
    items, truncated = _read_ai_visits(
        ctx,
        kpi_filter,
        max(settings.MIS_AI_EXPORT_MAX_VISITS, 1),
    )
    if not items:
        raise DomainError(ErrorCode.REPORT_NO_DATA)
    fields = ai_visit_fields()
    position_fields = ai_position_fields()
    content = csv_bytes(
        rules.ai_csv_header(fields, position_fields),
        rules.ai_csv_rows(fields, position_fields, items),
    )
    export_format = rules.ExportFormat.AI_CSV
    name = rules.storage_name(TASK_FILE_PREFIX, ctx.task_id, export_format)
    _store(name, content)
    return {
        TASK_FILE_KEY: name,
        "file_name": rules.file_name(
            kpi_filter.start,
            kpi_filter.end,
            export_format,
            shift_clock().tz,
        ),
        "format": export_format.value,
        "rows": len(items),
        "truncated": truncated,
        "simulated": services.simulated_overlap(kpi_filter.start, kpi_filter.end),
    }


def _store(name: str, content: bytes) -> None:
    """Ghi `content` vào kho riêng đúng tên `name`, đè file cũ cùng tên (lần chạy trước
    bị gián đoạn)."""
    storage = storages[services.PRIVATE_STORAGE]
    if storage.exists(name):
        storage.delete(name)
    saved = storage.save(name, ContentFile(content))
    if saved != name:
        storage.delete(saved)
        msg = f"Kho riêng lưu file xuất với tên khác tên yêu cầu: {saved!r}."
        raise RuntimeError(msg)


# ---------------------------------------------------------------------------
# Excel.
# ---------------------------------------------------------------------------


def _format_cells(sheet: Worksheet, row: int, formats: dict[int, str]) -> None:
    """Định dạng số/ngày giờ cho các ô (cột đếm từ 1) của dòng `row` có giá trị."""
    for column, number_format in formats.items():
        cell = sheet.cell(row=row, column=column)
        if cell.value is not None and cell.value != "":
            cell.number_format = number_format


def _table(
    sheet: Worksheet,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    formats: dict[int, str],
) -> None:
    append_row(sheet, headers, bold=True)
    for values in rows:
        append_row(sheet, values)
        _format_cells(sheet, sheet.max_row, formats)
    if not rows:
        append_row(sheet, [NO_ROWS])


def xlsx_bytes(
    header: rules.ExportHeader,
    kpis: Sequence[KpiResult],
    events: Sequence[rules.EventRow],
    tz: tzinfo,
) -> bytes:
    """File xlsx bốn sheet: `KPI` (phần đầu rồi bảng KPI kèm định nghĩa), `Phân rã`,
    `Tồn bãi`, `Nhật ký` (kèm ghi chú cắt khi bị cắt)."""
    workbook = Workbook()
    kpi_sheet = workbook.active
    kpi_sheet.title = rules.SHEET_KPI
    for label, value in rules.header_rows(header, tz):
        append_row(kpi_sheet, [label, value])
        kpi_sheet.cell(row=kpi_sheet.max_row, column=1).font = BOLD
    append_row(kpi_sheet, [])
    _table(
        kpi_sheet,
        rules.KPI_HEADERS,
        rules.kpi_rows(kpis),
        {4: INTEGER_FORMAT, 5: DECIMAL_FORMAT},
    )
    # Cột giá trị theo đơn vị: KPI đếm là số nguyên, còn lại một chữ số thập phân.
    first = kpi_sheet.max_row - len(kpis) + 1
    for offset, kpi in enumerate(kpis):
        number_format = (
            INTEGER_FORMAT if rules.is_count_unit(kpi.unit) else DECIMAL_FORMAT
        )
        _format_cells(kpi_sheet, first + offset, {2: number_format})
    breakdown = workbook.create_sheet(rules.SHEET_BREAKDOWN)
    _table(
        breakdown,
        rules.BREAKDOWN_HEADERS,
        rules.breakdown_rows(kpis),
        {4: DECIMAL_FORMAT, 6: INTEGER_FORMAT, 7: INTEGER_FORMAT},
    )
    stock = workbook.create_sheet(rules.SHEET_STOCK)
    _table(
        stock,
        rules.STOCK_HEADERS,
        rules.stock_rows(kpis),
        {3: INTEGER_FORMAT, 4: INTEGER_FORMAT, 5: DECIMAL_FORMAT},
    )
    log = workbook.create_sheet(rules.SHEET_EVENTS)
    _table(log, rules.EVENT_HEADERS, rules.event_rows(events, tz), {1: DATETIME_FORMAT})
    if header.truncated_at is not None:
        append_row(log, [])
        append_row(log, [rules.TRUNCATED_NOTE.format(count=header.truncated_at)])
    for sheet in (kpi_sheet, breakdown, stock, log):
        fit_columns(sheet)
    return workbook_bytes(workbook)


# ---------------------------------------------------------------------------
# PDF.
# ---------------------------------------------------------------------------


def _new_pdf() -> FPDF:
    """PDF A4 ngang, font DejaVu Sans nhúng, chân trang có số trang `Trang n/tổng`.

    fpdf2 nạp lười ở đây (không ở đầu module): module này được nạp trong
    `ReportingConfig.ready()`, thiếu fpdf2 thì chỉ việc xuất PDF lỗi, không hỏng mọi
    tiến trình Django."""
    from fpdf import FPDF  # noqa: PLC0415

    # fontTools (fpdf2 dùng để cắt font) ghi INFO từng bước cắt font: tắt bớt cho log
    # của `worker-tasks` gọn.
    logging.getLogger("fontTools").setLevel(logging.WARNING)

    class ReportPdf(FPDF):
        def footer(self) -> None:
            self.set_y(-12)
            self.set_font(FONT_FAMILY, "", PDF_FONT_SIZE)
            self.cell(
                0,
                6,
                f"{rules.REPORT_TITLE} · Trang {self.page_no()}/{{nb}}",
                align="C",
            )

    pdf = ReportPdf(orientation="L", unit="mm", format="A4")
    pdf.add_font(FONT_FAMILY, "", str(FONT_REGULAR))
    pdf.add_font(FONT_FAMILY, "B", str(FONT_BOLD))
    pdf.set_margins(PDF_MARGIN, PDF_MARGIN, PDF_MARGIN)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_title(rules.REPORT_TITLE)
    pdf.set_creator("MIS")
    return pdf


def _heading(pdf: FPDF, text: str) -> None:
    pdf.ln(3)
    pdf.set_font(FONT_FAMILY, "B", 11)
    pdf.cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT_FAMILY, "", PDF_FONT_SIZE)


def _pdf_table(
    pdf: FPDF,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    widths: Sequence[int],
) -> None:
    from fpdf.fonts import FontFace  # noqa: PLC0415

    pdf.set_font(FONT_FAMILY, "", PDF_FONT_SIZE)
    if not rows:
        pdf.cell(0, PDF_LINE_HEIGHT * 2, NO_ROWS, new_x="LMARGIN", new_y="NEXT")
        return
    with pdf.table(
        width=PDF_WIDTH,
        col_widths=tuple(widths),
        line_height=PDF_LINE_HEIGHT,
        text_align="LEFT",
        headings_style=FontFace(emphasis="BOLD"),
        repeat_headings=1,
    ) as table:
        heading = table.row()
        for text in headers:
            heading.cell(text)
        for values in rows:
            row = table.row()
            for value in values:
                row.cell(rules.cell_text(value))


def pdf_bytes(
    header: rules.ExportHeader,
    kpis: Sequence[KpiResult],
    events: Sequence[rules.EventRow],
    tz: tzinfo,
    *,
    pdf_max_events: int,
) -> bytes:
    """File PDF: phần đầu, KPI kèm định nghĩa, phân rã, tồn bãi, rồi tối đa
    `pdf_max_events` dòng nhật ký (quá thì ghi "xem đủ trong file Excel")."""
    pdf = _new_pdf()
    pdf.set_creation_date(header.generated_at)
    pdf.add_page()
    pdf.set_font(FONT_FAMILY, "B", 14)
    pdf.cell(0, 9, rules.REPORT_TITLE, new_x="LMARGIN", new_y="NEXT")
    for label, value in rules.header_rows(header, tz)[1:]:
        pdf.set_font(FONT_FAMILY, "B", 9)
        pdf.cell(HEADER_LABEL_WIDTH, 5.5, label)
        pdf.set_font(FONT_FAMILY, "", 9)
        pdf.multi_cell(0, 5.5, value, new_x="LMARGIN", new_y="NEXT")
    _heading(pdf, rules.SHEET_KPI)
    _pdf_table(pdf, rules.KPI_HEADERS, rules.kpi_rows(kpis), KPI_WIDTHS)
    _heading(pdf, rules.SHEET_BREAKDOWN)
    _pdf_table(
        pdf,
        rules.BREAKDOWN_HEADERS,
        rules.breakdown_rows(kpis),
        BREAKDOWN_WIDTHS,
    )
    _heading(pdf, rules.SHEET_STOCK)
    _pdf_table(pdf, rules.STOCK_HEADERS, rules.stock_rows(kpis), STOCK_WIDTHS)
    _heading(pdf, rules.SHEET_EVENTS)
    shown = events[:pdf_max_events]
    _pdf_table(pdf, rules.EVENT_HEADERS, rules.event_rows(shown, tz), EVENT_WIDTHS)
    if len(events) > len(shown):
        pdf.ln(2)
        pdf.multi_cell(
            0,
            5,
            rules.PDF_EVENTS_NOTE.format(shown=len(shown)),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    return bytes(pdf.output())
