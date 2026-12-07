"""Nội dung file xuất báo cáo (`reporting.rules.export`, story 8.3 phần B): payload của
việc nền, tên file theo giờ Việt Nam, phần đầu, các dòng KPI / phân rã / tồn bãi /
nhật ký, luật "không có dữ liệu". Python thuần, không CSDL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from mis.reporting.rules import export as rules
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.rules.kpi import BreakdownRow
from mis.reporting.rules.kpi import Dimension
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.kpi import KpiFilter
from mis.reporting.rules.kpi import KpiResult
from mis.reporting.rules.periods import day_range

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
DAY = day_range(datetime(2026, 11, 10, tzinfo=VIETNAM).date())


def kpi(code: KpiCode, sample_size: int = 0, **values: Any) -> KpiResult:
    meta = kpi_rules.KPI_META[code]
    return KpiResult(
        code=code,
        title=meta.title,
        definition=meta.definition,
        value=values.pop("value", None),
        unit=meta.unit,
        sample_size=sample_size,
        **values,
    )


def empty_kpis() -> list[KpiResult]:
    return [kpi(code) for code in KpiCode]


# ---------------------------------------------------------------------------
# Payload.
# ---------------------------------------------------------------------------


def test_payload_round_trip():
    kpi_filter = KpiFilter(
        DAY.start,
        DAY.end,
        block_codes={"H3", "F1"},
        zone="F",
        vessel_visit_id=7,
    )

    payload = rules.export_payload(rules.ExportFormat.PDF, kpi_filter)
    request, problems = rules.parse_payload(payload)

    assert payload == {
        "format": "PDF",
        "start": "2026-11-10T00:00:00+07:00",
        "end": "2026-11-11T00:00:00+07:00",
        "block_codes": ["F1", "H3"],
        "zone": "F",
        "vessel_visit_id": 7,
    }
    assert problems == {}
    assert request == rules.ExportRequest(rules.ExportFormat.PDF, kpi_filter)


def test_payload_without_optional_filters():
    payload = rules.export_payload(
        rules.ExportFormat.XLSX,
        KpiFilter(DAY.start, DAY.end),
    )

    request, _ = rules.parse_payload(payload)

    assert payload["block_codes"] == []
    assert request is not None
    assert request.kpi_filter == KpiFilter(DAY.start, DAY.end)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"format": "CSV"}, "format"),
        ({"start": "hôm qua"}, "start"),
        ({"end": "2026-11-11T00:00:00"}, "end"),
        ({"block_codes": "F1"}, "block_codes"),
        ({"zone": 1}, "zone"),
        ({"vessel_visit_id": "7"}, "vessel_visit_id"),
        ({"vessel_visit_id": True}, "vessel_visit_id"),
        ({"vessel_visit_id": 0}, "vessel_visit_id"),
    ],
)
def test_bad_payload_reports_the_field(change, field):
    payload = rules.export_payload(
        rules.ExportFormat.XLSX,
        KpiFilter(DAY.start, DAY.end),
    )

    request, problems = rules.parse_payload(payload | change)

    assert request is None
    assert list(problems) == [field]


# ---------------------------------------------------------------------------
# Tên file.
# ---------------------------------------------------------------------------


def test_file_name_uses_vietnam_days_and_last_included_day():
    week_end = datetime(2026, 11, 16, tzinfo=VIETNAM)

    assert (
        rules.file_name(DAY.start, DAY.end, rules.ExportFormat.XLSX, VIETNAM)
        == "bao-cao-kpi_2026-11-10_2026-11-10.xlsx"
    )
    assert (
        rules.file_name(DAY.start, week_end, rules.ExportFormat.PDF, VIETNAM)
        == "bao-cao-kpi_2026-11-10_2026-11-15.pdf"
    )
    # Mốc UTC vẫn đổi về ngày Việt Nam (17:00 UTC là 00:00 hôm sau).
    utc_start = datetime(2026, 11, 9, 17, tzinfo=UTC)
    assert (
        rules.file_name(utc_start, DAY.end, rules.ExportFormat.PDF, VIETNAM)
        == "bao-cao-kpi_2026-11-10_2026-11-10.pdf"
    )


def test_storage_name_is_fixed_per_task():
    assert (
        rules.storage_name("task-files/", 42, rules.ExportFormat.XLSX)
        == "task-files/reports/42.xlsx"
    )
    assert (
        rules.storage_name("task-files/", 42, rules.ExportFormat.PDF)
        == "task-files/reports/42.pdf"
    )


# ---------------------------------------------------------------------------
# Không có dữ liệu.
# ---------------------------------------------------------------------------


def test_empty_when_only_yard_fill_has_samples_and_no_events():
    kpis = empty_kpis()
    kpis[3] = kpi(KpiCode.YARD_FILL, sample_size=900, value=50.0)

    assert rules.is_empty(kpis, 0)
    assert not rules.is_empty(kpis, 1)
    kpis[5] = kpi(KpiCode.ORDERS_BY_STATUS, sample_size=2, value=2)
    assert not rules.is_empty(kpis, 0)


# ---------------------------------------------------------------------------
# Phần đầu.
# ---------------------------------------------------------------------------


def header(**values: Any) -> rules.ExportHeader:
    defaults: dict[str, Any] = {
        "start": DAY.start,
        "end": DAY.end,
        "kpi_filter": KpiFilter(DAY.start, DAY.end),
        "generated_at": datetime(2026, 11, 11, 1, 2, 3, tzinfo=UTC),
        "exported_by": "Mina Quản Lý",
        "simulated": False,
    }
    return rules.ExportHeader(**(defaults | values))


def test_header_rows_in_vietnam_time():
    rows = rules.header_rows(header(), VIETNAM)

    assert rows == [
        ("Báo cáo", "Báo cáo KPI bãi container"),
        ("Khoảng", "10/11/2026 00:00 đến trước 11/11/2026 00:00 (giờ Việt Nam)"),
        ("Bộ lọc", "Không lọc"),
        ("Giờ xuất", "11/11/2026 08:02:03"),
        ("Người xuất", "Mina Quản Lý"),
    ]


def test_header_notes_simulated_and_truncated():
    kpi_filter = KpiFilter(
        DAY.start,
        DAY.end,
        block_codes={"F10", "F2", "H1"},
        zone="F",
        vessel_visit_id=3,
    )

    rows = rules.header_rows(
        header(
            kpi_filter=kpi_filter,
            simulated=True,
            truncated_at=20000,
            vessel_code="MSC ANNA / 245N",
        ),
        VIETNAM,
    )

    assert rows[2] == ("Bộ lọc", "Khu F; Block F2, F10, H1; Chuyến MSC ANNA / 245N")
    assert rows[-2] == ("Ghi chú", "Có dữ liệu giả lập")
    assert rows[-1][0] == "Ghi chú"
    assert "đã cắt ở 20000 dòng" in rows[-1][1]


def test_unknown_vessel_code_falls_back_to_id():
    assert (
        rules.filter_text(KpiFilter(DAY.start, DAY.end, vessel_visit_id=9), None)
        == "Chuyến #9"
    )


# ---------------------------------------------------------------------------
# KPI, phân rã, tồn bãi.
# ---------------------------------------------------------------------------


def test_kpi_rows_carry_definition_p95_and_ignored_filters():
    turnaround = kpi(
        KpiCode.TRUCK_TURNAROUND,
        sample_size=2,
        value=45.0,
        extra={"p95": 60.0},
        ignored_filters=("block_codes", "zone"),
    )
    orders = kpi(
        KpiCode.ORDERS_BY_STATUS,
        sample_size=3,
        value=3,
        ignored_filters=("start", "end", "block_codes"),
    )

    rows = rules.kpi_rows([turnaround, orders])

    assert rows[0] == (
        "Thời gian xe trong cảng",
        45.0,
        "phút",
        2,
        60.0,
        kpi_rules.TRUCK_TURNAROUND_DEFINITION,
        "block, khu",
    )
    assert rows[1][4] is None
    # start và end cùng là "khoảng thời gian": không lặp.
    assert rows[1][6] == "khoảng thời gian, block"


def test_breakdown_and_stock_rows():
    fill = kpi(
        KpiCode.YARD_FILL,
        sample_size=30,
        value=10.0,
        breakdown=(
            BreakdownRow(Dimension.BLOCK, "F1", "F1", 12.5, 20, 160),
            BreakdownRow(Dimension.BLOCK, "H2", "H2", 6.2, 10, 160),
            BreakdownRow(Dimension.ZONE, "F", "Khu F", 12.5, 20, 160),
            BreakdownRow(Dimension.ZONE, "H", "Khu H", 6.2, 10, 160),
        ),
    )
    rate = kpi(
        KpiCode.RESHUFFLE_RATE,
        sample_size=10,
        value=20.0,
        breakdown=(BreakdownRow(Dimension.ZONE, "F", "Khu F", 25.0, 1, 4),),
    )

    breakdown = rules.breakdown_rows([rate, fill])
    stock = rules.stock_rows([rate, fill])

    assert breakdown[0] == ("Tỷ lệ đảo chuyển", "Khu", "Khu F", 25.0, "%", 1, 4)
    # YARD_FILL nằm ở phần tồn bãi, không lặp ở phân rã.
    assert len(breakdown) == 1
    assert stock == [
        ("F", "", 20, 160, 12.5),
        ("H", "", 10, 160, 6.2),
        ("F", "F1", 20, 160, 12.5),
        ("H", "H2", 10, 160, 6.2),
    ]
    assert rules.stock_rows([rate]) == []


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    occurred_at: datetime
    kind: str = "PLACE"
    cause: str = "ORDER"
    order_code: str | None = "L-000123"
    order_kind: str | None = "YARD_IN"
    container_number: str = "TCXU0759543"
    src: str | None = None
    dst: str | None = "F1-1-1-1"
    rtg_code: str | None = "RTG01"
    suggestion_source: str | None = "SUGGESTION"
    reversed: bool = False
    simulated: bool = False


def test_event_rows_follow_s2_columns():
    at = datetime(2026, 11, 10, 1, 5, tzinfo=UTC)
    rows = rules.event_rows(
        [
            Event(at),
            Event(
                at,
                kind="REMOVE",
                cause="CORRECTION",
                order_code=None,
                order_kind=None,
                src="H2-1-1-1",
                dst=None,
                rtg_code=None,
                suggestion_source=None,
                reversed=True,
                simulated=True,
            ),
            Event(at, suggestion_source="FALLBACK", order_kind="WEIRD"),
        ],
        VIETNAM,
    )

    assert rows[0] == (
        datetime(2026, 11, 10, 8, 5, tzinfo=VIETNAM).replace(tzinfo=None),
        "L-000123",
        "Hạ bãi",
        "TCXU0759543",
        "",
        "F1-1-1-1",
        "RTG01",
        "MIP",
        "",
        "",
    )
    assert rows[1][1:3] == ("Sửa tồn bãi", "Nhấc")
    assert rows[1][7:] == ("", "Có", "Có")
    assert rows[2][2] == "Đặt"
    assert rows[2][7] == "Dự phòng"
    assert len(rules.EVENT_HEADERS) == len(rows[0])


def test_cell_text_vietnamese_number_format():
    assert rules.cell_text(None) == ""
    assert rules.cell_text(1234567) == "1.234.567"
    assert rules.cell_text(1234.56) == "1.234,6"
    local = datetime(2026, 11, 10, 8, 5, tzinfo=VIETNAM).replace(tzinfo=None)
    assert rules.cell_text(local) == "10/11/2026 08:05:00"
    assert rules.cell_text("Đảo chuyển") == "Đảo chuyển"
