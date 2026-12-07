"""Nội dung file xuất báo cáo Excel/PDF (FR-20; story 8.3 phần B).

Python thuần (AD-2): dựng các dòng chữ và số của file từ đúng kết quả mà màn S2 hiện
(`KpiResult` của `kpi_report_page`, dòng nhật ký của `report_events`), không tính lại
KPI. `reporting/export.py` nạp dữ liệu và ghi các dòng này ra xlsx hoặc PDF.

- `export_payload`, `parse_payload`: payload của việc nền `REPORT_EXPORT` (định dạng và
  bộ lọc dạng chuỗi) và chiều ngược lại, lỗi theo trường;
- `header_rows`: phần đầu file (tên báo cáo, khoảng giờ Việt Nam, bộ lọc, giờ xuất,
  người xuất, ghi chú giả lập và ghi chú cắt);
- `kpi_rows`, `breakdown_rows`, `stock_rows`, `event_rows`: bốn phần của file;
- `is_empty`: khoảng không có gì để xuất; `file_name`: tên file theo khoảng giờ Việt
  Nam.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol

from mis.catalog.rules.layout import BLOCK_SIDES
from mis.operations.rules.work_order import KIND_LABELS
from mis.operations.rules.work_order import OrderKind
from mis.reporting.rules.kpi import FILTER_BLOCKS
from mis.reporting.rules.kpi import FILTER_END
from mis.reporting.rules.kpi import FILTER_START
from mis.reporting.rules.kpi import FILTER_VESSEL
from mis.reporting.rules.kpi import FILTER_ZONE
from mis.reporting.rules.kpi import KPI_META
from mis.reporting.rules.kpi import NAIVE_ERROR
from mis.reporting.rules.kpi import P95
from mis.reporting.rules.kpi import Dimension
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.kpi import KpiFilter
from mis.reporting.rules.kpi import KpiResult
from mis.reporting.rules.kpi import vessel_id_storable
from mis.reporting.rules.overview import block_side

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from datetime import tzinfo

# Loại việc nền (`common.tasks.register`, `ReportingConfig.ready()`).
REPORT_EXPORT_TASK = "REPORT_EXPORT"


class ExportFormat(StrEnum):
    """Định dạng file xuất."""

    XLSX = "XLSX"
    PDF = "PDF"


class ExportStatus(StrEnum):
    """Trạng thái một việc xuất cho màn S2: chờ, đang chạy, xong (có file), lỗi."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


EXTENSIONS: dict[ExportFormat, str] = {
    ExportFormat.XLSX: "xlsx",
    ExportFormat.PDF: "pdf",
}
CONTENT_TYPES: dict[ExportFormat, str] = {
    ExportFormat.XLSX: (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
    ExportFormat.PDF: "application/pdf",
}

# Thư mục của file xuất trong kho riêng, dưới `common.rules.tasks.TASK_FILE_PREFIX`
# (`purge_task_files` dọn được).
STORAGE_DIR = "reports"
FILE_NAME_PREFIX = "bao-cao-kpi"

FORMAT_FIELD = "format"
FORMAT_ERROR = "Định dạng phải là XLSX hoặc PDF."
TIME_ERROR = "Thời điểm phải là chuỗi ISO-8601 có múi giờ."
BLOCKS_ERROR = "Danh sách block phải là danh sách mã block."
ZONE_TYPE_ERROR = "Khu phải là F hoặc H."
VESSEL_TYPE_ERROR = "Id chuyến phải là số nguyên dương."

REPORT_TITLE = "Báo cáo KPI bãi container"
SHEET_KPI = "KPI"
SHEET_BREAKDOWN = "Phân rã"
SHEET_STOCK = "Tồn bãi"
SHEET_EVENTS = "Nhật ký"

SIMULATED_NOTE = "Có dữ liệu giả lập"
TRUNCATED_NOTE = (
    "Nhật ký tác nghiệp đã cắt ở {count} dòng (mới nhất trước); thu hẹp khoảng lọc để "
    "xem đủ."
)
PDF_EVENTS_NOTE = (
    "PDF chỉ in {shown} dòng nhật ký đầu (mới nhất trước); xem đủ trong file Excel."
)
NO_FILTER = "Không lọc"
YES = "Có"

HEADER_REPORT = "Báo cáo"
HEADER_PERIOD = "Khoảng"
HEADER_FILTERS = "Bộ lọc"
HEADER_GENERATED = "Giờ xuất"
HEADER_EXPORTED_BY = "Người xuất"
HEADER_NOTE = "Ghi chú"

KPI_HEADERS = (
    "KPI",
    "Giá trị",
    "Đơn vị",
    "Số mẫu",
    "p95",
    "Định nghĩa",
    "Bộ lọc không áp dụng",
)
BREAKDOWN_HEADERS = ("KPI", "Chiều", "Mục", "Giá trị", "Đơn vị", "Tử số", "Mẫu số")
STOCK_HEADERS = ("Khu", "Block", "Đã dùng", "Sức chứa", "Lấp đầy (%)")
EVENT_HEADERS = (
    "Thời điểm",
    "Lệnh",
    "Loại",
    "Container",
    "Từ",
    "Đến",
    "RTG",
    "Nguồn gợi ý",
    "Đã hoàn tác",
    "Giả lập",
)

# Tên tiếng Việt của bộ lọc (cột "Bộ lọc không áp dụng"), như màn S2.
FILTER_LABELS: dict[str, str] = {
    FILTER_START: "khoảng thời gian",
    FILTER_END: "khoảng thời gian",
    FILTER_BLOCKS: "block",
    FILTER_ZONE: "khu",
    FILTER_VESSEL: "chuyến tàu",
}
DIMENSION_LABELS: dict[Dimension, str] = {
    Dimension.ZONE: "Khu",
    Dimension.BLOCK: "Block",
    Dimension.RTG: "RTG",
    Dimension.STATUS: "Trạng thái lệnh",
}
# Nhãn nguồn gợi ý, như chip của màn S2 và hàng đợi D5.
SOURCE_LABELS: dict[str, str] = {
    "SUGGESTION": "MIP",
    "FALLBACK": "Dự phòng",
    "MANUAL": "Thủ công",
}
EVENT_KIND_LABELS: dict[str, str] = {
    "PLACE": "Đặt",
    "MOVE": "Dời",
    "REMOVE": "Nhấc",
    "GATE_IN": "Vào cổng",
    "GATE_OUT": "Ra cổng",
}
CAUSE_LABELS: dict[str, str] = {
    "ORDER": "Theo lệnh",
    "IMPORT": "Import tồn bãi",
    "CORRECTION": "Sửa tồn bãi",
    "UNDO": "Hoàn tác",
    "SEED": "Dữ liệu mẫu",
}

DATE_FORMAT = "%d/%m/%Y"
DATETIME_FORMAT = "%d/%m/%Y %H:%M"
SECONDS_FORMAT = "%d/%m/%Y %H:%M:%S"
_ONE_MICROSECOND = timedelta(microseconds=1)


# ---------------------------------------------------------------------------
# Payload của việc nền.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExportRequest:
    """Một yêu cầu xuất: định dạng và bộ lọc (chưa kiểm với CSDL)."""

    format: ExportFormat
    kpi_filter: KpiFilter


def export_payload(
    export_format: ExportFormat,
    kpi_filter: KpiFilter,
) -> dict[str, Any]:
    """Payload JSON của việc nền: định dạng, `start`/`end` ISO-8601 có múi giờ, mã block
    (sắp xếp), khu, id chuyến."""
    return {
        FORMAT_FIELD: export_format.value,
        FILTER_START: kpi_filter.start.isoformat(),
        FILTER_END: kpi_filter.end.isoformat(),
        FILTER_BLOCKS: sorted(kpi_filter.block_codes or ()),
        FILTER_ZONE: kpi_filter.zone,
        FILTER_VESSEL: kpi_filter.vessel_visit_id,
    }


FILTER_FIELDS = (FILTER_START, FILTER_END, FILTER_BLOCKS, FILTER_ZONE, FILTER_VESSEL)


def payload_filter(payload: dict[str, Any]) -> dict[str, Any]:
    """Bộ lọc của payload (khoảng, block, khu, id chuyến; không có định dạng), để ghi
    vào nhật ký lúc tải file: dữ liệu nào đã ra khỏi hệ thống."""
    return {field: payload.get(field) for field in FILTER_FIELDS}


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_payload(
    payload: Mapping[str, Any],
) -> tuple[ExportRequest | None, dict[str, list[str]]]:
    """Dựng lại yêu cầu từ payload (`export_payload`): `(yêu cầu, {})`, hoặc
    `(None, lỗi theo trường)` khi payload sai kiểu. Chỉ kiểm kiểu; luật của bộ lọc
    (`start < end`, block có thật…) do services kiểm như màn S2."""
    problems: dict[str, list[str]] = {}
    try:
        export_format = ExportFormat(str(payload.get(FORMAT_FIELD)))
    except ValueError:
        problems[FORMAT_FIELD] = [FORMAT_ERROR]
    moments: dict[str, datetime] = {}
    for name in (FILTER_START, FILTER_END):
        moment = _moment(payload.get(name))
        if moment is None:
            problems[name] = [TIME_ERROR]
        elif moment.tzinfo is None:
            problems[name] = [NAIVE_ERROR]
        else:
            moments[name] = moment
    blocks = payload.get(FILTER_BLOCKS) or []
    if not isinstance(blocks, list) or not all(isinstance(b, str) for b in blocks):
        problems[FILTER_BLOCKS] = [BLOCKS_ERROR]
    zone = payload.get(FILTER_ZONE)
    if zone is not None and not isinstance(zone, str):
        problems[FILTER_ZONE] = [ZONE_TYPE_ERROR]
    vessel = payload.get(FILTER_VESSEL)
    if vessel is not None and (
        isinstance(vessel, bool)
        or not isinstance(vessel, int)
        or not vessel_id_storable(vessel)
    ):
        problems[FILTER_VESSEL] = [VESSEL_TYPE_ERROR]
    if problems:
        return None, problems
    return (
        ExportRequest(
            format=export_format,
            kpi_filter=KpiFilter(
                start=moments[FILTER_START],
                end=moments[FILTER_END],
                block_codes=frozenset(blocks),
                zone=zone,
                vessel_visit_id=vessel,
            ),
        ),
        {},
    )


# ---------------------------------------------------------------------------
# Tên file, dữ liệu rỗng.
# ---------------------------------------------------------------------------


def last_day(end: datetime, tz: tzinfo) -> datetime:
    """Thời điểm cuối cùng còn trong `[start, end)` theo giờ địa phương (để ghi ngày
    "đến hết")."""
    return (end - _ONE_MICROSECOND).astimezone(tz)


def file_name(
    start: datetime,
    end: datetime,
    export_format: ExportFormat,
    tz: tzinfo,
) -> str:
    """Tên file tải về: `bao-cao-kpi_<từ>_<đến>.<đuôi>`, ngày YYYY-MM-DD theo giờ địa
    phương; `<đến>` là ngày cuối còn trong khoảng nửa mở (00:00 hôm sau thì là hôm
    trước)."""
    first = start.astimezone(tz).date().isoformat()
    last = last_day(end, tz).date().isoformat()
    return f"{FILE_NAME_PREFIX}_{first}_{last}.{EXTENSIONS[export_format]}"


def storage_name(task_prefix: str, task_id: int, export_format: ExportFormat) -> str:
    """Tên file trong kho riêng: `<task_prefix>reports/<task_id>.<đuôi>`; cố định theo
    task, nên chạy lại (attempt 2) ghi đè đúng file đó."""
    return f"{task_prefix}{STORAGE_DIR}/{task_id}.{EXTENSIONS[export_format]}"


def is_empty(kpis: Sequence[KpiResult], event_count: int) -> bool:
    """Không có gì để xuất: mọi KPI (trừ YARD_FILL, là ảnh chụp tồn bãi) không có mẫu và
    không có sự kiện tác nghiệp nào trong khoảng."""
    return event_count == 0 and all(
        kpi.sample_size == 0 for kpi in kpis if kpi.code is not KpiCode.YARD_FILL
    )


# ---------------------------------------------------------------------------
# Phần đầu.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExportHeader:
    """Phần đầu file. `start`/`end` là khoảng tính KPI (`kpi_report_page`, `end` đã cắt
    ở giờ xuất nếu ở tương lai); `vessel_code` là mã chuyến khi lọc tàu;
    `truncated_at` là số dòng nhật ký khi bị cắt (None là không cắt)."""

    start: datetime
    end: datetime
    kpi_filter: KpiFilter
    generated_at: datetime
    exported_by: str
    simulated: bool
    vessel_code: str | None = None
    truncated_at: int | None = None


def period_text(start: datetime, end: datetime, tz: tzinfo) -> str:
    """Khoảng `[start, end)` theo giờ địa phương, 24 giờ: `dd/mm/yyyy hh:mm đến trước
    dd/mm/yyyy hh:mm (giờ Việt Nam)`."""
    first = start.astimezone(tz).strftime(DATETIME_FORMAT)
    last = end.astimezone(tz).strftime(DATETIME_FORMAT)
    return f"{first} đến trước {last} (giờ Việt Nam)"


def filter_text(kpi_filter: KpiFilter, vessel_code: str | None) -> str:
    """Bộ lọc ngoài khoảng thời gian: `Khu H; Block F1, F2; Chuyến MSC ANNA / 245N`,
    không có thì "Không lọc"."""
    parts = []
    if kpi_filter.zone is not None:
        parts.append(f"Khu {kpi_filter.zone}")
    if kpi_filter.block_codes:
        parts.append(f"Block {', '.join(_block_order(kpi_filter.block_codes))}")
    if kpi_filter.vessel_visit_id is not None:
        parts.append(f"Chuyến {vessel_code or f'#{kpi_filter.vessel_visit_id}'}")
    return "; ".join(parts) or NO_FILTER


def _block_order(codes: Iterable[str]) -> list[str]:
    """Mã block theo khu rồi số (F1, F2, …, F10, H1), như màn S2."""

    def key(code: str) -> tuple[int, int, str]:
        side = code[:1]
        side_index = (
            BLOCK_SIDES.index(side) if side in BLOCK_SIDES else len(BLOCK_SIDES)
        )
        number = code[1:]
        return (side_index, int(number) if number.isdigit() else 0, code)

    return sorted(codes, key=key)


def header_rows(header: ExportHeader, tz: tzinfo) -> list[tuple[str, str]]:
    """Các dòng (nhãn, giá trị) của phần đầu, theo thứ tự in."""
    rows = [
        (HEADER_REPORT, REPORT_TITLE),
        (HEADER_PERIOD, period_text(header.start, header.end, tz)),
        (HEADER_FILTERS, filter_text(header.kpi_filter, header.vessel_code)),
        (
            HEADER_GENERATED,
            header.generated_at.astimezone(tz).strftime(SECONDS_FORMAT),
        ),
        (HEADER_EXPORTED_BY, header.exported_by),
    ]
    if header.simulated:
        rows.append((HEADER_NOTE, SIMULATED_NOTE))
    if header.truncated_at is not None:
        rows.append((HEADER_NOTE, TRUNCATED_NOTE.format(count=header.truncated_at)))
    return rows


# ---------------------------------------------------------------------------
# KPI, phân rã, tồn bãi.
# ---------------------------------------------------------------------------


def ignored_text(names: Iterable[str]) -> str:
    """Tên tiếng Việt của các bộ lọc không áp dụng, không lặp, ngăn bằng dấu phẩy."""
    labels: list[str] = []
    for name in names:
        label = FILTER_LABELS.get(name, name)
        if label not in labels:
            labels.append(label)
    return ", ".join(labels)


# Đơn vị của KPI đếm (giá trị nguyên): số lệnh.
COUNT_UNITS = frozenset({KPI_META[KpiCode.ORDERS_BY_STATUS].unit})


def is_count_unit(unit: str) -> bool:
    """KPI có đơn vị này là số đếm: hiện số nguyên, không có phần thập phân."""
    return unit in COUNT_UNITS


def kpi_rows(kpis: Sequence[KpiResult]) -> list[tuple[Any, ...]]:
    """Mỗi KPI một dòng theo `KPI_HEADERS`: giá trị và p95 là số (None khi không có),
    số mẫu là số nguyên, kèm định nghĩa."""
    return [
        (
            kpi.title,
            kpi.value,
            kpi.unit,
            kpi.sample_size,
            kpi.extra.get(P95),
            kpi.definition,
            ignored_text(kpi.ignored_filters),
        )
        for kpi in kpis
    ]


def breakdown_rows(kpis: Sequence[KpiResult]) -> list[tuple[Any, ...]]:
    """Breakdown của từng KPI theo `BREAKDOWN_HEADERS` (thứ tự KPI rồi thứ tự của
    breakdown); KPI không có breakdown thì không có dòng. Breakdown của YARD_FILL (lấp
    đầy theo block/khu) nằm ở phần tồn bãi (`stock_rows`), không lặp lại ở đây."""
    return [
        (
            kpi.title,
            DIMENSION_LABELS.get(row.dimension, row.dimension),
            row.label,
            row.value,
            kpi.unit,
            row.numerator,
            row.denominator,
        )
        for kpi in kpis
        if kpi.code is not KpiCode.YARD_FILL
        for row in kpi.breakdown
    ]


def stock_rows(kpis: Sequence[KpiResult]) -> list[tuple[Any, ...]]:
    """Tồn bãi theo khu rồi theo block (`STOCK_HEADERS`), từ breakdown của YARD_FILL tại
    cuối khoảng; không có YARD_FILL thì rỗng."""
    fill = next((kpi for kpi in kpis if kpi.code is KpiCode.YARD_FILL), None)
    if fill is None:
        return []
    zones = [
        (row.key, "", row.numerator, row.denominator, row.value)
        for row in fill.breakdown
        if row.dimension is Dimension.ZONE
    ]
    blocks = [
        (block_side(row.key), row.key, row.numerator, row.denominator, row.value)
        for row in fill.breakdown
        if row.dimension is Dimension.BLOCK
    ]
    return zones + blocks


# ---------------------------------------------------------------------------
# Nhật ký tác nghiệp.
# ---------------------------------------------------------------------------


class EventRow(Protocol):
    """Các trường của một dòng nhật ký mà file xuất dùng (`services.ReportEvent`)."""

    @property
    def occurred_at(self) -> datetime: ...
    @property
    def kind(self) -> str: ...
    @property
    def cause(self) -> str: ...
    @property
    def order_code(self) -> str | None: ...
    @property
    def order_kind(self) -> str | None: ...
    @property
    def container_number(self) -> str: ...
    @property
    def src(self) -> str | None: ...
    @property
    def dst(self) -> str | None: ...
    @property
    def rtg_code(self) -> str | None: ...
    @property
    def suggestion_source(self) -> str | None: ...
    @property
    def reversed(self) -> bool: ...
    @property
    def simulated(self) -> bool: ...


def _order_kind_label(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return KIND_LABELS[OrderKind(value)]
    except ValueError:
        return None


def event_rows(events: Iterable[EventRow], tz: tzinfo) -> list[tuple[Any, ...]]:
    """Mỗi sự kiện một dòng theo `EVENT_HEADERS`, như bảng nhật ký của S2:
    - thời điểm: datetime theo giờ địa phương, bỏ múi giờ (Excel không lưu múi giờ);
    - lệnh: mã lệnh, không theo lệnh thì nguồn thao tác ("Import tồn bãi"…);
    - loại: loại lệnh, không theo lệnh thì loại thao tác ("Đặt", "Dời", "Nhấc");
    - nguồn gợi ý: "MIP", "Dự phòng", "Thủ công", trống khi không có;
    - đã hoàn tác, giả lập: "Có" hoặc trống."""
    return [
        (
            event.occurred_at.astimezone(tz).replace(tzinfo=None),
            event.order_code or CAUSE_LABELS.get(event.cause, event.cause),
            _order_kind_label(event.order_kind)
            or EVENT_KIND_LABELS.get(event.kind, event.kind),
            event.container_number,
            event.src or "",
            event.dst or "",
            event.rtg_code or "",
            SOURCE_LABELS.get(event.suggestion_source or "", ""),
            YES if event.reversed else "",
            YES if event.simulated else "",
        )
        for event in events
    ]


def cell_text(value: object) -> str:
    """Chữ của một ô khi in PDF: số thực một chữ số thập phân dấu phẩy, số nguyên có
    dấu chấm ngăn nghìn, datetime `dd/mm/yyyy hh:mm:ss`, None là trống."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return YES if value else ""
    if isinstance(value, int):
        return f"{value:,}".replace(",", ".")
    if isinstance(value, float):
        return f"{value:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    if isinstance(value, datetime):
        return value.strftime(SECONDS_FORMAT)
    return str(value)
