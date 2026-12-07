"""KPI dùng chung của Epic 8 (story 8.1): một định nghĩa cho dashboard S1 (8.2), báo cáo
S2 và file xuất (8.3), để số liệu ở mọi nơi khớp nhau.

Python thuần (AD-2): `reporting.services` nạp dữ liệu qua hàm đọc công khai của module
chủ (AD-4) rồi truyền giá trị thuần vào đây.

- `KpiFilter`, `filter_problems`, `scope_blocks`, `ignored`: bộ lọc chung (khoảng
  `[start, end)` có múi giờ, block, khu F/H, chuyến tàu), lỗi theo field, phạm vi block,
  tên bộ lọc mà một KPI bỏ qua.
- `KpiResult`: kết quả của mọi KPI, kèm câu định nghĩa tiếng Việt (hằng ở đây, màn hình
  và file xuất cùng dùng).
- `percentile_nearest_rank`, `round_ratio`: p95 theo nearest-rank, làm tròn 0,1 (nửa
  lên) bằng số nguyên, không sai số dấu phẩy động.
- `reshuffle_rate`, `turnaround`, `rtg_productivity`, `yard_fill`, `dwell`,
  `orders_by_status`: sáu KPI.

"Lần nâng hạ" (`Lift`) là sự kiện vị trí PLACE/MOVE/REMOVE có `cause = ORDER`, trong
khoảng, không bị bù bằng hoàn tác; services lọc sẵn trước khi gọi.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import tzinfo
from enum import StrEnum
from typing import TYPE_CHECKING

from mis.catalog.rules.layout import BLOCK_SIDES
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.reporting.rules.overview import Fill
from mis.reporting.rules.overview import block_side
from mis.reporting.rules.overview import fill_percent
from mis.reporting.rules.overview import zone_fills
from mis.reporting.rules.periods import is_aware

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from collections.abc import Set as AbstractSet


class KpiCode(StrEnum):
    """Mã KPI (hằng chuỗi, dùng làm khóa ở API và file xuất)."""

    RESHUFFLE_RATE = "RESHUFFLE_RATE"
    TRUCK_TURNAROUND = "TRUCK_TURNAROUND"
    RTG_PRODUCTIVITY = "RTG_PRODUCTIVITY"
    YARD_FILL = "YARD_FILL"
    DWELL_TIME = "DWELL_TIME"
    ORDERS_BY_STATUS = "ORDERS_BY_STATUS"


RESHUFFLE_RATE_DEFINITION = (
    "Tỷ lệ đảo chuyển = số lần đảo chuyển ÷ tổng số lần nâng hạ theo lệnh trong "
    "khoảng, không tính thao tác đã hoàn tác."
)
TRUCK_TURNAROUND_DEFINITION = (
    "Thời gian xe trong cảng = thời điểm ra cổng - thời điểm vào cổng của mỗi lượt xe "
    "đã ra cổng trong khoảng; giá trị là trung bình (phút), kèm p95 theo phương pháp "
    "nearest-rank, không tính lượt xe chưa ra cổng."
)
RTG_PRODUCTIVITY_DEFINITION = (
    "Năng suất RTG = tổng số lần nâng hạ theo lệnh ÷ tổng số giờ hoạt động của các RTG "
    "trong khoảng; giờ hoạt động là số khung giờ đồng hồ (giờ Việt Nam) mà RTG có ít "
    "nhất một lần nâng hạ, không phải độ dài khoảng xem; không tính thao tác đã hoàn "
    "tác."
)
YARD_FILL_DEFINITION = (
    "Lấp đầy = số container đang nằm trong bãi ÷ sức chứa (row x bay x giới hạn tier) "
    "tại thời điểm cuối khoảng, trên các block trong phạm vi lọc; làm tròn xuống 0,1%."
)
DWELL_TIME_DEFINITION = (
    "Dwell time = thời điểm container rời bãi - thời điểm container được đặt vào bãi "
    "lần đầu (không tính lần đặt đã hoàn tác), cho mỗi lượt container rời bãi trong "
    "khoảng; giá trị là trung bình (giờ), kèm p95 theo phương pháp nearest-rank, không "
    "tính lượt chưa rời bãi và thao tác đã hoàn tác."
)
ORDERS_BY_STATUS_DEFINITION = (
    "Số lệnh theo trạng thái = số lệnh tác nghiệp hiện có ở từng trạng thái tại thời "
    "điểm xem, không phụ thuộc khoảng thời gian; giá trị là tổng số lệnh."
)


@dataclass(frozen=True, slots=True)
class KpiMeta:
    """Phần cố định của một KPI: mã, tiêu đề, câu định nghĩa, đơn vị."""

    code: KpiCode
    title: str
    definition: str
    unit: str


KPI_META: dict[KpiCode, KpiMeta] = {
    meta.code: meta
    for meta in (
        KpiMeta(
            KpiCode.RESHUFFLE_RATE,
            "Tỷ lệ đảo chuyển",
            RESHUFFLE_RATE_DEFINITION,
            "%",
        ),
        KpiMeta(
            KpiCode.TRUCK_TURNAROUND,
            "Thời gian xe trong cảng",
            TRUCK_TURNAROUND_DEFINITION,
            "phút",
        ),
        KpiMeta(
            KpiCode.RTG_PRODUCTIVITY,
            "Năng suất RTG",
            RTG_PRODUCTIVITY_DEFINITION,
            "lệnh/giờ",
        ),
        KpiMeta(KpiCode.YARD_FILL, "Lấp đầy và tồn bãi", YARD_FILL_DEFINITION, "%"),
        KpiMeta(KpiCode.DWELL_TIME, "Dwell time", DWELL_TIME_DEFINITION, "giờ"),
        KpiMeta(
            KpiCode.ORDERS_BY_STATUS,
            "Số lệnh theo trạng thái",
            ORDERS_BY_STATUS_DEFINITION,
            "lệnh",
        ),
    )
}

# Khóa `extra` của hai KPI thời gian.
P95 = "p95"

# ---------------------------------------------------------------------------
# Bộ lọc chung.
# ---------------------------------------------------------------------------

FILTER_START = "start"
FILTER_END = "end"
FILTER_BLOCKS = "block_codes"
FILTER_ZONE = "zone"
FILTER_VESSEL = "vessel_visit_id"

NAIVE_ERROR = "Thời điểm phải có múi giờ."
ORDER_ERROR = "Thời điểm kết thúc phải sau thời điểm bắt đầu."
ZONE_ERROR = "Khu phải là F hoặc H."
VESSEL_ERROR = "Không có chuyến tàu này."
MAX_ID = 2**63 - 1
UNKNOWN_BLOCK_ERROR = "Không có block {code}."

# Báo cáo S2 (story 8.3 phần A): khoảng tối đa của một lần xem (replay đồng bộ trong một
# lời gọi) và mốc bắt đầu không được ở tương lai (khoảng KPI cắt ở `now`).
MAX_REPORT_SPAN = timedelta(days=366)
SPAN_ERROR = "Khoảng xem tối đa 366 ngày."
FUTURE_START_ERROR = "Thời điểm bắt đầu phải trước thời điểm hiện tại."


def report_problems(
    kpi_filter: KpiFilter,
    now: datetime | None = None,
) -> dict[str, list[str]]:
    """Lỗi theo field riêng của báo cáo S2, thêm vào `filter_problems`: khoảng dài quá
    `MAX_REPORT_SPAN` (báo ở `end`); có `now` thì `start` không trước `now` là lỗi ở
    `start`. Thời điểm thiếu múi giờ thì bỏ qua (`filter_problems` báo)."""
    start, end = kpi_filter.start, kpi_filter.end
    if not (is_aware(start) and is_aware(end)):
        return {}
    problems: dict[str, list[str]] = {}
    if now is not None and start >= now:
        problems[FILTER_START] = [FUTURE_START_ERROR]
    if end - start > MAX_REPORT_SPAN:
        problems[FILTER_END] = [SPAN_ERROR]
    return problems


@dataclass(frozen=True, slots=True)
class KpiFilter:
    """Bộ lọc chung của mọi KPI.

    - `start`, `end`: khoảng nửa mở `[start, end)`, có múi giờ;
    - `block_codes`: tập mã block (None hoặc rỗng là không lọc; lưu thành frozenset);
    - `zone`: khu `F` hoặc `H` (chữ đầu mã block); có cả hai lọc thì lấy giao;
    - `vessel_visit_id`: chuyến tàu (sự kiện của mọi lượt container của chuyến).
    """

    start: datetime
    end: datetime
    block_codes: AbstractSet[str] | None = None
    zone: str | None = None
    vessel_visit_id: int | None = None

    def __post_init__(self) -> None:
        # Nhận list/tuple/set; rỗng là không lọc.
        codes = frozenset(self.block_codes) if self.block_codes else None
        object.__setattr__(self, "block_codes", codes)

    def is_active(self, name: str) -> bool:
        """Bộ lọc `name` (tên field) có giá trị (khoảng thời gian luôn có)."""
        if name in {FILTER_START, FILTER_END}:
            return True
        return getattr(self, name) is not None


def vessel_id_storable(vessel_visit_id: int) -> bool:
    """Id chuyến nằm trong khoảng id lưu được (1..bigint), để tra mà không lỗi CSDL."""
    return 1 <= vessel_visit_id <= MAX_ID


def filter_problems(
    kpi_filter: KpiFilter,
    known_blocks: Collection[str],
    *,
    vessel_known: bool = True,
) -> dict[str, list[str]]:
    """Lỗi theo field của bộ lọc (rỗng là hợp lệ): datetime không có múi giờ,
    `start >= end`, khu không phải F/H, mã block không có trong `known_blocks`, id
    chuyến ngoài khoảng lưu được hoặc không có (`vessel_known` False)."""
    problems: dict[str, list[str]] = {}
    aware = True
    for name in (FILTER_START, FILTER_END):
        if not is_aware(getattr(kpi_filter, name)):
            problems.setdefault(name, []).append(NAIVE_ERROR)
            aware = False
    if aware and kpi_filter.start >= kpi_filter.end:
        problems.setdefault(FILTER_END, []).append(ORDER_ERROR)
    if kpi_filter.zone is not None and kpi_filter.zone not in BLOCK_SIDES:
        problems.setdefault(FILTER_ZONE, []).append(ZONE_ERROR)
    vessel = kpi_filter.vessel_visit_id
    if vessel is not None and not (vessel_id_storable(vessel) and vessel_known):
        problems.setdefault(FILTER_VESSEL, []).append(VESSEL_ERROR)
    known = set(known_blocks)
    for code in sorted(kpi_filter.block_codes or ()):
        if code not in known:
            problems.setdefault(FILTER_BLOCKS, []).append(
                UNKNOWN_BLOCK_ERROR.format(code=code),
            )
    return problems


def scope_blocks(
    kpi_filter: KpiFilter,
    all_blocks: Iterable[str],
) -> frozenset[str] | None:
    """Tập block trong phạm vi lọc (giao của `block_codes` và `zone`); None khi không
    lọc theo block hay khu."""
    if kpi_filter.block_codes is None and kpi_filter.zone is None:
        return None
    return frozenset(
        code
        for code in all_blocks
        if (kpi_filter.block_codes is None or code in kpi_filter.block_codes)
        and (kpi_filter.zone is None or code[:1] == kpi_filter.zone)
    )


def ignored(kpi_filter: KpiFilter, names: Iterable[str]) -> tuple[str, ...]:
    """Tên các bộ lọc (trong `names`) có giá trị mà KPI không áp dụng được."""
    return tuple(name for name in names if kpi_filter.is_active(name))


# ---------------------------------------------------------------------------
# Kết quả.
# ---------------------------------------------------------------------------


class Dimension(StrEnum):
    """Chiều của một dòng breakdown."""

    ZONE = "ZONE"
    BLOCK = "BLOCK"
    RTG = "RTG"
    STATUS = "STATUS"


@dataclass(frozen=True, slots=True)
class BreakdownRow:
    """Một dòng breakdown: `value` = `numerator` trên `denominator` theo cách tính của
    KPI (tỷ lệ đảo: lần đảo / lần nâng hạ; RTG: lần nâng hạ / giờ hoạt động; lấp đầy:
    container / sức chứa; trạng thái: số lệnh / tổng số lệnh, `value` là số lệnh)."""

    dimension: Dimension
    key: str
    label: str
    value: float | int | None
    numerator: int
    denominator: int


@dataclass(frozen=True, slots=True)
class KpiResult:
    """Kết quả của một KPI. `value` None khi không có mẫu; `extra` có `p95` ở hai KPI
    thời gian."""

    code: KpiCode
    title: str
    definition: str
    value: float | int | None
    unit: str
    sample_size: int
    breakdown: tuple[BreakdownRow, ...] = ()
    ignored_filters: tuple[str, ...] = ()
    extra: dict[str, float | None] = field(default_factory=dict)


def _result(  # noqa: PLR0913 (các phần của một kết quả, gọi bằng tên)
    code: KpiCode,
    *,
    value: float | None,
    sample_size: int,
    breakdown: Iterable[BreakdownRow] = (),
    ignored_filters: Iterable[str] = (),
    extra: Mapping[str, float | None] | None = None,
) -> KpiResult:
    meta = KPI_META[code]
    return KpiResult(
        code=code,
        title=meta.title,
        definition=meta.definition,
        value=value,
        unit=meta.unit,
        sample_size=sample_size,
        breakdown=tuple(breakdown),
        ignored_filters=tuple(ignored_filters),
        extra=dict(extra or {}),
    )


# ---------------------------------------------------------------------------
# Phép tính chung.
# ---------------------------------------------------------------------------

_PERCENTILE_95 = 95
_HUNDRED = 100
_TENTHS = 10
_MICROSECONDS_PER_MINUTE = 60_000_000
# Dùng chung với dwell của dữ liệu AI (`rules/ai.py`).
MICROSECONDS_PER_HOUR = 3_600_000_000


def round_ratio(numerator: int, denominator: int) -> float:
    """`numerator / denominator` làm tròn 0,1, nửa lên, bằng số nguyên (2/9 → 0.2,
    1/4 → 0.3). `denominator` phải dương."""
    if denominator <= 0:
        msg = f"Mẫu số phải dương, nhận {denominator}."
        raise ValueError(msg)
    tenths = (2 * _TENTHS * numerator + denominator) // (2 * denominator)
    return tenths / _TENTHS


def percentile_nearest_rank(
    values: Iterable[int],
    percent: int = _PERCENTILE_95,
) -> int:
    """Phân vị `percent` theo nearest-rank: phần tử thứ `ceil(percent·n/100) - 1` (đếm
    từ 0) của dãy đã sắp. Dãy rỗng là ValueError."""
    ordered = sorted(values)
    if not ordered:
        msg = "Không có giá trị để tính phân vị."
        raise ValueError(msg)
    rank = -(-percent * len(ordered) // _HUNDRED)
    return ordered[max(rank, 1) - 1]


def microseconds(duration: timedelta) -> int:
    """Số micro giây của khoảng (KPI thời gian và dwell của dữ liệu AI)."""
    return duration // timedelta(microseconds=1)


def _duration_stats(
    code: KpiCode,
    durations: Sequence[timedelta],
    unit_us: int,
    ignored_filters: Iterable[str],
) -> KpiResult:
    values = [microseconds(duration) for duration in durations]
    if not values:
        return _result(
            code,
            value=None,
            sample_size=0,
            ignored_filters=ignored_filters,
            extra={P95: None},
        )
    return _result(
        code,
        value=round_ratio(sum(values), len(values) * unit_us),
        sample_size=len(values),
        ignored_filters=ignored_filters,
        extra={P95: round_ratio(percentile_nearest_rank(values), unit_us)},
    )


# ---------------------------------------------------------------------------
# Sáu KPI.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Lift:
    """Một lần nâng hạ (đã lọc: vị trí, `cause = ORDER`, trong khoảng, không bị bù).
    `block_code`: ô đích với PLACE/MOVE, ô nguồn với REMOVE."""

    occurred_at: datetime
    block_code: str
    order_kind: str
    equipment_id: int | None


def reshuffle_rate(
    lifts: Iterable[Lift],
    *,
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Số lần nâng hạ của lệnh `RESHUFFLE` ÷ tổng số lần nâng hạ (%, 0,1); None khi
    không có lần nâng hạ nào. Breakdown theo khu F, H (luôn đủ hai khu)."""
    totals = {side: [0, 0] for side in BLOCK_SIDES}
    for lift in lifts:
        total = totals[block_side(lift.block_code)]
        total[1] += 1
        if lift.order_kind == OrderKind.RESHUFFLE:
            total[0] += 1
    reshuffles = sum(total[0] for total in totals.values())
    count = sum(total[1] for total in totals.values())
    return _result(
        KpiCode.RESHUFFLE_RATE,
        value=round_ratio(reshuffles * _HUNDRED, count) if count else None,
        sample_size=count,
        breakdown=(
            BreakdownRow(
                dimension=Dimension.ZONE,
                key=side,
                label=f"Khu {side}",
                value=round_ratio(part * _HUNDRED, whole) if whole else None,
                numerator=part,
                denominator=whole,
            )
            for side, (part, whole) in totals.items()
        ),
        ignored_filters=ignored_filters,
    )


def turnaround(
    durations: Sequence[timedelta],
    *,
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Thời gian xe trong cảng (ra cổng - vào cổng) của các lượt đã ra cổng: trung bình
    và p95 (phút, 0,1)."""
    return _duration_stats(
        KpiCode.TRUCK_TURNAROUND,
        durations,
        _MICROSECONDS_PER_MINUTE,
        ignored_filters,
    )


def active_hour(moment: datetime, tz: tzinfo) -> datetime:
    """Khung giờ đồng hồ (giờ địa phương) chứa `moment`: 08:05 và 08:50 cùng là
    08:00."""
    return moment.astimezone(tz).replace(minute=0, second=0, microsecond=0)


def rtg_productivity(
    lifts: Iterable[Lift],
    *,
    tz: tzinfo,
    codes: Mapping[int, str],
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Năng suất RTG (lệnh/giờ): tổng lần nâng hạ ÷ tổng giờ hoạt động của mọi RTG
    (0,1); None khi không có lần nâng hạ nào. Giờ hoạt động của một RTG là số khung
    giờ đồng hồ theo `tz` có ít nhất một lần nâng hạ của nó. Breakdown mỗi RTG (mã
    `codes[id]`, thiếu thì `#id`), theo mã."""
    counts: dict[int, int] = {}
    hours: dict[int, set[datetime]] = {}
    for lift in lifts:
        if lift.equipment_id is None:
            continue
        counts[lift.equipment_id] = counts.get(lift.equipment_id, 0) + 1
        hours.setdefault(lift.equipment_id, set()).add(
            active_hour(lift.occurred_at, tz),
        )
    rows = sorted(
        (
            BreakdownRow(
                dimension=Dimension.RTG,
                key=str(equipment_id),
                label=codes.get(equipment_id, f"#{equipment_id}"),
                value=round_ratio(count, len(hours[equipment_id])),
                numerator=count,
                denominator=len(hours[equipment_id]),
            )
            for equipment_id, count in counts.items()
        ),
        key=lambda row: (row.label, row.key),
    )
    total = sum(row.numerator for row in rows)
    total_hours = sum(row.denominator for row in rows)
    return _result(
        KpiCode.RTG_PRODUCTIVITY,
        value=round_ratio(total, total_hours) if total_hours else None,
        sample_size=total,
        breakdown=rows,
        ignored_filters=ignored_filters,
    )


def yard_fill(
    blocks: Sequence[tuple[str, Fill]],
    *,
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Lấp đầy toàn phạm vi (% làm tròn xuống 0,1, như tổng quan bãi) từ lấp đầy từng
    block `(mã, Fill)` trong phạm vi lọc; None khi phạm vi không có block nào.
    `sample_size` là số container. Breakdown theo block (thứ tự truyền vào) rồi theo
    khu có block trong phạm vi (`zone_fills`)."""
    capacity = sum(fill.capacity for _, fill in blocks)
    occupied = sum(fill.occupied for _, fill in blocks)
    in_scope = {block_side(code) for code, _ in blocks}
    rows = [
        BreakdownRow(
            dimension=Dimension.BLOCK,
            key=code,
            label=code,
            value=fill.fill_percent,
            numerator=fill.occupied,
            denominator=fill.capacity,
        )
        for code, fill in blocks
    ]
    rows.extend(
        BreakdownRow(
            dimension=Dimension.ZONE,
            key=side,
            label=f"Khu {side}",
            value=fill.fill_percent,
            numerator=fill.occupied,
            denominator=fill.capacity,
        )
        for side, fill in zone_fills(blocks).items()
        if side in in_scope
    )
    return _result(
        KpiCode.YARD_FILL,
        value=fill_percent(occupied, capacity) if blocks else None,
        sample_size=occupied,
        breakdown=rows,
        ignored_filters=ignored_filters,
    )


def dwell(
    durations: Sequence[timedelta],
    *,
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Dwell time (rời bãi - đặt vào bãi lần đầu) của các lượt rời bãi trong khoảng:
    trung bình và p95 (giờ, 0,1)."""
    return _duration_stats(
        KpiCode.DWELL_TIME,
        durations,
        MICROSECONDS_PER_HOUR,
        ignored_filters,
    )


def orders_by_status(
    counts: Mapping[OrderStatus, int],
    *,
    ignored_filters: Iterable[str] = (),
) -> KpiResult:
    """Số lệnh theo trạng thái: đủ 7 trạng thái theo thứ tự enum (trạng thái không có
    lệnh là 0); `value` là tổng."""
    total = sum(counts.get(status, 0) for status in OrderStatus)
    return _result(
        KpiCode.ORDERS_BY_STATUS,
        value=total,
        sample_size=total,
        breakdown=(
            BreakdownRow(
                dimension=Dimension.STATUS,
                key=status.value,
                label=status.label,
                value=counts.get(status, 0),
                numerator=counts.get(status, 0),
                denominator=total,
            )
            for status in OrderStatus
        ),
        ignored_filters=ignored_filters,
    )


def overlaps_any(
    start: datetime,
    end: datetime,
    windows: Iterable[tuple[datetime, datetime]],
) -> bool:
    """Khoảng nửa mở `[start, end)` giao ít nhất một khoảng nửa mở `[a, b)` của
    `windows` (story 8.7 phần B: khoảng xem có chạm dữ liệu giả lập không). Chạm mép
    không tính: `end == a` hay `start == b` là không giao. `start`, `end` phải có múi
    giờ và `start < end`; sai thì ValueError."""
    if not (is_aware(start) and is_aware(end)):
        msg = "start, end phải có múi giờ."
        raise ValueError(msg)
    if start >= end:
        msg = f"Khoảng rỗng: start {start.isoformat()} >= end {end.isoformat()}."
        raise ValueError(msg)
    return any(
        start < window_end and window_start < end
        for window_start, window_end in windows
    )


# ---------------------------------------------------------------------------
# Nâng hạ theo giờ (story 8.2): biểu đồ "Nâng hạ theo giờ" của dashboard S1.
# ---------------------------------------------------------------------------

_ONE_HOUR = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class HourBucket:
    """Số lần nâng hạ trong khung giờ đồng hồ (giờ địa phương) bắt đầu lúc `start`."""

    start: datetime
    count: int


def hour_starts(start: datetime, end: datetime, tz: tzinfo) -> list[datetime]:
    """Đầu các khung giờ đồng hồ theo `tz` giao `[start, end)`, tăng dần: từ khung chứa
    `start` tới khung chứa thời điểm cuối trước `end` (ngày giờ Việt Nam: 24 khung).
    Bước một giờ tính trên UTC (không lệch khi đổi giờ mùa hè). `start`, `end` phải có
    múi giờ và `start < end`; sai thì ValueError."""
    if not (is_aware(start) and is_aware(end)):
        msg = "start, end phải có múi giờ."
        raise ValueError(msg)
    if start >= end:
        msg = f"Khoảng rỗng: start {start.isoformat()} >= end {end.isoformat()}."
        raise ValueError(msg)
    starts = []
    current = active_hour(start, tz)
    while current < end:
        starts.append(current)
        current = active_hour(current.astimezone(UTC) + _ONE_HOUR, tz)
    return starts


def hourly_counts(
    moments: Iterable[datetime],
    start: datetime,
    end: datetime,
    *,
    tz: tzinfo,
) -> list[HourBucket]:
    """Đếm `moments` theo khung giờ đồng hồ `tz` của `[start, end)` (`hour_starts`),
    đủ mọi khung, khung không có thời điểm nào là 0. Thời điểm ngoài `[start, end)` bị
    bỏ qua (services chỉ truyền lần nâng hạ trong khoảng)."""
    counts = dict.fromkeys(hour_starts(start, end, tz), 0)
    for moment in moments:
        if start <= moment < end:
            counts[active_hour(moment, tz)] += 1
    return [HourBucket(start=hour, count=count) for hour, count in counts.items()]
