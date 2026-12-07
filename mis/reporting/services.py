"""Lớp services của `reporting` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

`reporting` chỉ đọc và gộp dữ liệu của nhiều module, qua hàm truy vấn công khai của
module chủ (AD-4), không đọc ORM của module khác:
- `get_me`: người dùng đang đăng nhập (`identity`, ma trận quyền của `common`, phân
  công ca của `operations`, làn cổng đang chọn của `gate`);
- `get_yard_overview` (story 2.7): tổng quan bãi cho màn D1 (`catalog`, `yard`,
  `containers`);
- `get_yard_block`, `get_yard_bay` (story 2.8): dải bay và mặt cắt một bay cho màn D2
  (`catalog`, `yard`, `containers`, `audit`);
- `list_containers`, `get_container` (story 2.9): danh sách container có lọc và tra
  cứu một số container kèm vòng đời cho màn D7 (`containers`, `yard`, `audit`);
- `list_lane_and_alert_attention` (story 5.5 phần A): lần thử ở làn còn mở và cảnh báo
  mở cho "Cần xử lý" của D1 (`gate`, `containers`);
- KPI dùng chung (story 8.1): `KpiFilter`, sáu hàm `*_kpi` và `all_kpis`, điểm vào
  duy nhất cho dashboard S1 (8.2), báo cáo S2 và file xuất (8.3) (`audit`, `gate`,
  `operations`, `containers`, `catalog`, `yard`).
- `simulated_overlap`, `kpi_report` (story 8.7 phần B): khoảng xem có chạm dữ liệu
  giả lập không (`common.services.simulation_windows`), và `all_kpis` kèm cờ đó.
- `hourly_moves`, `dashboard` (story 8.2): nâng hạ theo giờ (dùng chung với S2) và
  dữ liệu màn S1 (KPI hôm nay/hôm qua, tồn bãi, cờ giả lập) gọi đúng các hàm trên.
- `kpi_report_page`, `report_events` (story 8.3 phần A): KPI theo bộ lọc của báo cáo
  S2 (một lời gọi `kpi_report`) và nhật ký tác nghiệp phân trang keyset (`audit`,
  `operations`, `catalog`, `containers`).
- `start_report_export`, `get_report_export`, `open_report_export_file` (story 8.3
  phần B): xếp việc nền xuất báo cáo Excel/PDF (handler ở `reporting/export.py`), đọc
  trạng thái và mở file đã xuất của chính người xếp (`common.tasks`, kho riêng).
- `ai_container_visits` (story 8.5 phần A): hàm truy vấn duy nhất của dữ liệu lịch sử
  cho AI (FR-21): mỗi dòng một lượt container dựng từ sổ OperationEvent, phân trang
  keyset theo id lượt; API ngoài `/api/ext/v1/ai` (và CSV của phần B) chỉ tuần tự hóa
  hàm này (`audit`, `containers`, `catalog`).
- `unity_replay` (story 8.6 phần B): hàm truy vấn duy nhất của replay cho Unity
  (FR-27): ảnh chụp tồn bãi tại `from` và nhật ký sự kiện `[from, to)` cắt và sắp theo
  `id`, chỉ trên khoảng đã ổn định; API ngoài `/api/ext/v1/unity` chỉ tuần tự hóa hàm
  này (`audit`, `catalog`, `containers`, `operations`).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.core import signing
from django.core.files.storage import storages
from django.db import connection
from django.db import transaction

from mis.audit import services as audit_services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventSlot
from mis.catalog import services as catalog_services
from mis.common import clock
from mis.common import settle
from mis.common import tasks
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import INVALID_CURSOR
from mis.common.pagination import MAX_LIMIT
from mis.common.pagination import Page
from mis.common.pagination import decode_cursor
from mis.common.pagination import encode_cursor
from mis.common.permissions import allowed
from mis.common.permissions import permissions_for
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.common.rules.tasks import TASK_FILE_KEY
from mis.common.rules.tasks import TASK_FILE_PURGED_KEY
from mis.common.rules.tasks import TaskStatus
from mis.common.rules.tasks import is_task_file
from mis.common.services import shift_clock
from mis.common.services import simulation_windows
from mis.containers import services as containers_services
from mis.containers.rules import iso6346
from mis.containers.rules.visit import ALERT_KIND_LABELS
from mis.containers.rules.visit import USER_RESOLVABLE_ALERT_KINDS
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import VisitOrdering
from mis.gate import services as gate_services
from mis.identity import services as identity_services
from mis.operations import services as operations_services
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import TargetSource
from mis.reporting.rules import ai as ai_rules
from mis.reporting.rules import export as export_rules
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.rules import overview as overview_rules
from mis.reporting.rules import periods as periods_rules
from mis.reporting.rules import replay as unity_rules
from mis.yard import services as yard_services
from mis.yard.rules import replay as replay_rules
from mis.yard.rules.hc import ClaimKind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from datetime import datetime
    from datetime import tzinfo
    from decimal import Decimal

    from django.contrib.sessions.backends.base import SessionBase

    from mis.audit.rules.events import YardExit
    from mis.catalog.rules.layout import BlockDirection
    from mis.catalog.rules.layout import SpecialZone
    from mis.common.actors import Actor
    from mis.containers.rules.eligibility import HoldReason
    from mis.containers.rules.facts import CargoKind
    from mis.containers.rules.visit import CustomsStatus
    from mis.containers.rules.visit import ExitVia
    from mis.containers.rules.visit import Stage
    from mis.identity.models import User


@dataclass(frozen=True, slots=True)
class Me:
    """Người dùng đang đăng nhập, cho GET /api/me (AD-15, AD-18).

    `reporting` gộp dữ liệu của nhiều module; hiện có phần của `identity` và
    `permissions` sinh từ ma trận quyền của `common`; phân công ca của Lái RTG
    (`operations`, story 4.1); làn cổng đang chọn của GATE (`gate`, story 5.1).
    """

    username: str
    display_name: str
    role: Role
    role_label: str
    must_change_password: bool
    # operation_id (sắp xếp) vai trò được gọi, không gồm API công khai.
    permissions: list[str]
    # Phân công RTG của ca hiện tại (Lái RTG, story 4.1); None khi không có.
    shift: operations_services.CurrentShift | None
    # Làn cổng GATE đang chọn trong phiên (story 5.1); None khi chưa chọn.
    lane: catalog_services.LaneView | None


def get_me(user: User, session: SessionBase) -> Me:
    """Chỉ đọc, qua hàm truy vấn công khai của `identity`, `operations` và `gate`
    (AD-4).

    - `shift`: phân công đang hiệu lực (ca hiện tại) của Lái RTG; vai trò khác không có
      phân công nên luôn None (không truy vấn).
    - `lane`: làn GATE đang chọn trong phiên `session` (`gate.services.current_lane`);
      None khi chưa chọn hoặc làn không còn. Vai trò khác luôn None (không truy vấn).
    """
    account = identity_services.account_summary(user)
    shift = (
        operations_services.current_assignment(user.pk)
        if account.role is Role.RTG_OPERATOR
        else None
    )
    lane = gate_services.current_lane(session) if account.role is Role.GATE else None
    return Me(
        username=account.username,
        display_name=account.display_name,
        role=account.role,
        role_label=account.role.label,
        must_change_password=account.must_change_password,
        permissions=permissions_for(account.role),
        shift=shift,
        lane=lane,
    )


# ---------------------------------------------------------------------------
# Tổng quan bãi (FR-09, màn D1; story 2.7).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BlockOverview:
    """Một block trên heatmap: loại khu, lấp đầy, bay đầy nhất, số khớp lọc."""

    code: str
    side: str
    direction: BlockDirection
    special_zone: SpecialZone
    capacity: int
    occupied: int
    fill_percent: float
    max_bay: int | None
    max_bay_occupied: int
    max_bay_percent: float
    # Số container OCCUPIED khớp lọc; None khi không có lọc nào.
    matching: int | None


@dataclass(frozen=True, slots=True)
class YardOverview:
    blocks: list[BlockOverview]
    zones: dict[str, overview_rules.Fill]
    filters: overview_rules.OverviewFilters
    options: containers_services.FilterOptions
    generated_at: datetime


# Câu đầu tiên của transaction đọc tổng quan: một snapshot cho mọi câu đếm, chỉ đọc.
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"


@contextmanager
def _snapshot() -> Iterator[None]:
    """Chạy các câu đọc trong một transaction REPEATABLE READ READ ONLY: mọi câu thấy
    cùng một ảnh chụp CSDL (không có `matching` > `occupied` hay bay thiếu block khi
    có thao tác vị trí chen giữa), và không câu nào ghi được.

    Đã ở trong transaction của bên gọi (vd. test bọc trong transaction) thì dùng luôn
    transaction đó: `SET TRANSACTION` chỉ hợp lệ ở câu đầu tiên của transaction.
    """
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(SNAPSHOT_SQL)
        yield


def get_yard_overview(
    *,
    vessel_visit_ids: Iterable[int] = (),
    pods: Iterable[str] = (),
    kinds: Iterable[CargoKind] = (),
) -> YardOverview:
    """Tổng quan bãi cho GET /api/yard/overview. Chỉ đọc, không khóa, không cache:
    đếm lại mỗi lần gọi (màn D1 poll mỗi 3 giây).

    - Bố cục 24 block theo vị trí trên sơ đồ (`catalog.services.list_blocks`);
    - số claim OCCUPIED theo block và bay (`yard.services.occupancy_by_block`);
    - có lọc thì đếm lại chỉ trên các lượt khớp
      (`containers.services.matching_container_ids`, chạy như subquery);
    - lựa chọn lọc (`containers.services.in_yard_filter_options`).
    Mọi câu đọc chạy trong một snapshot (`_snapshot`), nên các số đếm khớp nhau dù
    có container được đặt hay nhấc giữa chừng. Số câu SQL cố định, không phụ thuộc
    số container.
    """
    filters = overview_rules.normalize_filters(
        vessel_visit_ids=vessel_visit_ids,
        pods=pods,
        kinds=kinds,
    )
    matching: dict[str, int] | None = None
    with _snapshot():
        layout = catalog_services.list_blocks().items
        occupancy = yard_services.occupancy_by_block()
        if filters.active:
            matching = yard_services.occupancy_by_block(
                containers_services.matching_container_ids(
                    filters.vessel_visit_ids,
                    filters.pods,
                    filters.kinds,
                ),
            ).blocks
        options = containers_services.in_yard_filter_options()
    blocks = []
    fills = []
    for block in layout:
        fill = overview_rules.block_fill(
            rows=block.rows,
            bays=block.bays,
            tier_limit=block.tier_limit,
            occupied=occupancy.blocks.get(block.code, 0),
        )
        peak = overview_rules.peak_bay(
            occupancy.bays.get(block.code, {}),
            rows=block.rows,
            tier_limit=block.tier_limit,
        )
        fills.append((block.code, fill))
        blocks.append(
            BlockOverview(
                code=block.code,
                side=overview_rules.block_side(block.code),
                direction=block.direction,
                special_zone=block.special_zone,
                capacity=fill.capacity,
                occupied=fill.occupied,
                fill_percent=fill.fill_percent,
                max_bay=peak.bay,
                max_bay_occupied=peak.occupied,
                max_bay_percent=peak.percent,
                matching=None if matching is None else matching.get(block.code, 0),
            ),
        )
    return YardOverview(
        blocks=blocks,
        zones=overview_rules.zone_fills(fills),
        filters=filters,
        options=options,
        generated_at=clock.now(),
    )


# ---------------------------------------------------------------------------
# Dải bay và mặt cắt của một block (FR-09, màn D2; story 2.8).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BlockSummary:
    """Bố cục và lấp đầy của một block (cùng luật với tổng quan bãi)."""

    code: str
    side: str
    direction: BlockDirection
    special_zone: SpecialZone
    rows: int
    bays: int
    tier_limit: int
    capacity: int
    occupied: int
    fill_percent: float


@dataclass(frozen=True, slots=True)
class BayFill:
    """Một bay trên dải bay: sức chứa (row x giới hạn tier), số container đang nằm,
    số ô giữ chỗ, phần trăm lấp đầy (chỉ tính OCCUPIED)."""

    bay: int
    capacity: int
    occupied: int
    reserved: int
    fill_percent: float


@dataclass(frozen=True, slots=True)
class YardBlock:
    block: BlockSummary
    bays: list[BayFill]
    generated_at: datetime


@dataclass(frozen=True, slots=True)
class BayCell:
    """Một ô có claim trong mặt cắt bay.

    - `holder_order_id`: lệnh giữ ô, chỉ có ở RESERVED;
    - `container`: lượt đang nằm (OCCUPIED) hoặc lượt được giữ chỗ (RESERVED);
    - `position`: sự kiện PLACE/MOVE gần nhất tới đúng ô này, chỉ có ở OCCUPIED;
    - `buried` (story 4.3): chỉ ở OCCUPIED, có claim OCCUPIED ở tier cao hơn cùng row;
    - `active_order`: lệnh đang hoạt động (chưa DONE/CANCELLED) của lượt ở ô;
    - `holder_order_code`: mã lệnh giữ ô, chỉ có ở RESERVED.
    """

    slot: Slot
    kind: ClaimKind
    holder_order_id: int | None
    container: containers_services.PanelFacts | None
    position: audit_services.PositionEvent | None
    buried: bool = False
    active_order: operations_services.OrderRef | None = None
    holder_order_code: str | None = None


@dataclass(frozen=True, slots=True)
class YardBay:
    block: BlockSummary
    bay: int
    rows: int
    tier_limit: int
    tiers: int
    cells: list[BayCell]
    generated_at: datetime


@dataclass(frozen=True, slots=True)
class _FoundBlock:
    id: int
    view: catalog_services.BlockView


def _find_block(code: str) -> _FoundBlock:
    """Block theo mã, không phân biệt hoa thường (`f5` như `F5`); mã lạ là 404
    `NOT_FOUND`. Chỉ viết hoa chuỗi ASCII: `upper()` của Unicode có thể đổi ký tự lạ
    thành chữ ASCII."""
    normalized = code.upper() if code.isascii() else code
    block_id = catalog_services.find_block_id(normalized)
    if block_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _FoundBlock(id=block_id, view=catalog_services.get_block(block_id))


def _block_summary(block: catalog_services.BlockView, occupied: int) -> BlockSummary:
    fill = overview_rules.block_fill(
        rows=block.rows,
        bays=block.bays,
        tier_limit=block.tier_limit,
        occupied=occupied,
    )
    return BlockSummary(
        code=block.code,
        side=overview_rules.block_side(block.code),
        direction=block.direction,
        special_zone=block.special_zone,
        rows=block.rows,
        bays=block.bays,
        tier_limit=block.tier_limit,
        capacity=fill.capacity,
        occupied=fill.occupied,
        fill_percent=fill.fill_percent,
    )


def get_yard_block(code: str) -> YardBlock:
    """Dải bay của một block cho GET /api/yard/blocks/{code}: lấp đầy của block và của
    từng bay `1..bays` theo thứ tự (số OCCUPIED, số RESERVED). Chỉ đọc, không khóa,
    không cache; mọi câu đọc chạy trong một snapshot (`_snapshot`). Số câu SQL cố định,
    không phụ thuộc số container. Mã block lạ là 404 `NOT_FOUND`.
    """
    with _snapshot():
        found = _find_block(code)
        counts = yard_services.bay_counts(found.id)
    block = found.view
    capacity = overview_rules.bay_capacity(block.rows, block.tier_limit)
    empty = yard_services.BayCount()
    bays = []
    for bay in range(1, block.bays + 1):
        count = counts.get(bay, empty)
        bays.append(
            BayFill(
                bay=bay,
                capacity=capacity,
                occupied=count.occupied,
                reserved=count.reserved,
                fill_percent=overview_rules.fill_percent(count.occupied, capacity),
            ),
        )
    return YardBlock(
        block=_block_summary(
            block,
            sum(count.occupied for count in counts.values()),
        ),
        bays=bays,
        generated_at=clock.now(),
    )


def get_yard_bay(code: str, bay: int) -> YardBay:
    """Mặt cắt một bay cho GET /api/yard/blocks/{code}/bays/{bay}: mọi claim của bay,
    sắp theo row rồi tier, kèm dữ kiện và điều kiện xếp/giao của lượt container
    (`containers.services.panel_facts`) và nguồn vị trí của container đang nằm
    (`audit.services.last_position_events`). Block cũng có lấp đầy như dải bay. Story
    4.3: ô OCCUPIED có cờ bị đè (tính từ claim của bay), mọi ô có lệnh đang hoạt động
    của lượt ở ô, ô RESERVED có mã lệnh giữ ô (`operations.services.orders_for_bay`,
    một câu cho cả bay).

    Chỉ đọc, trong một snapshot; số câu SQL cố định, không phụ thuộc số container.
    Mã block lạ hoặc bay ngoài `1..bays` là 404 `NOT_FOUND`.
    """
    with _snapshot():
        found = _find_block(code)
        block = found.view
        if not 1 <= bay <= block.bays:
            raise DomainError(ErrorCode.NOT_FOUND)
        counts = yard_services.bay_counts(found.id)
        claims = yard_services.bay_claims(found.id, bay)
        facts = containers_services.panel_facts(claim.container_id for claim in claims)
        slots = {
            (claim.row, claim.tier): Slot(block.code, bay, claim.row, claim.tier)
            for claim in claims
        }
        occupied = [
            (claim.container_id, EventSlot(found.id, slots[claim.row, claim.tier]))
            for claim in claims
            if claim.kind == ClaimKind.OCCUPIED
        ]
        positions = audit_services.last_position_events(occupied)
        orders = operations_services.orders_for_bay(
            (claim.container_id for claim in claims),
            (claim.holder_order_id for claim in claims),
        )
    # Tier cao nhất có container (OCCUPIED) theo row: container thấp hơn là bị đè.
    top: dict[int, int] = {}
    for claim in claims:
        if claim.kind == ClaimKind.OCCUPIED:
            top[claim.row] = max(top.get(claim.row, claim.tier), claim.tier)
    cells = []
    for claim in claims:
        slot = slots[claim.row, claim.tier]
        is_occupied = claim.kind == ClaimKind.OCCUPIED
        holder = None if is_occupied else claim.holder_order_id
        cells.append(
            BayCell(
                slot=slot,
                kind=claim.kind,
                holder_order_id=holder,
                container=facts.get(claim.container_id),
                position=positions.get(
                    (claim.container_id, EventSlot(found.id, slot)),
                )
                if is_occupied
                else None,
                buried=is_occupied and top[claim.row] > claim.tier,
                active_order=orders.active.get(claim.container_id),
                holder_order_code=None if holder is None else orders.codes.get(holder),
            ),
        )
    return YardBay(
        block=_block_summary(
            block,
            sum(count.occupied for count in counts.values()),
        ),
        bay=bay,
        rows=block.rows,
        tier_limit=block.tier_limit,
        tiers=block.tiers,
        cells=cells,
        generated_at=clock.now(),
    )


# ---------------------------------------------------------------------------
# Tra cứu container và vòng đời (FR-18, NFR-01, màn D7; story 2.9).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ContainerListItem:
    """Một dòng của danh sách container: lượt (`containers`) và ô hiện tại (`yard`)."""

    id: int
    number: str
    number_display: str
    stage: Stage
    kind: CargoKind
    direction: BlockDirection
    vessel_visit: containers_services.VesselVisitOption | None
    pod: str | None
    customs_status: CustomsStatus
    # Ô của claim OCCUPIED hiện tại; không nằm ở ô nào thì None.
    slot: Slot | None
    load_eligible: bool
    deliver_eligible: bool
    held: bool
    open_alert_count: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ContainerList:
    items: list[ContainerListItem]
    count: int


@dataclass(frozen=True, slots=True)
class ContainerVisit:
    """Một lượt của một số container: dữ kiện và điều kiện (`containers`), ô hiện tại
    (`yard`), các sự kiện vị trí theo thứ tự ghi (`audit`)."""

    id: int
    number: str
    number_display: str
    stage: Stage
    kind: CargoKind
    direction: BlockDirection
    vessel_visit: containers_services.VesselVisitOption | None
    pod: str | None
    customs_status: CustomsStatus
    slot: Slot | None
    load_eligible: bool
    deliver_eligible: bool
    held: bool
    created_at: datetime
    exit_via: ExitVia | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: Decimal | None
    held_reasons: tuple[HoldReason, ...]
    open_alerts: tuple[containers_services.OpenAlert, ...]
    events: list[audit_services.ContainerEvent]
    # Lệnh xếp tàu còn hoạt động mới nhất của lượt (story 6.5 phần A); không có: None.
    load_order: operations_services.LoadOrderSummary | None = None


@dataclass(frozen=True, slots=True)
class ContainerLookup:
    number: str
    number_display: str
    # Lượt mới nhất trước.
    visits: list[ContainerVisit]


def list_containers(  # noqa: PLR0913 (bộ lọc của danh sách, gọi bằng tên)
    *,
    stages: Iterable[Stage] = (),
    vessel_visit_ids: Iterable[int] = (),
    held: bool | None = None,
    q: str | None = None,
    ordering: VisitOrdering = VisitOrdering.CREATED_AT_DESC,
    limit: int,
    offset: int = 0,
) -> ContainerList:
    """Danh sách container cho GET /api/containers: lọc, sắp, đếm, phân trang trong
    CSDL (`containers.services.list_visits`), kèm ô hiện tại
    (`yard.services.occupied_slots`).
    Không truyền giai đoạn thì chỉ lượt đang mở. Chỉ đọc, trong một snapshot; số câu SQL
    cố định, không phụ thuộc số lượt.

    `q` là đoạn số container gõ dở: bỏ khoảng trắng, viết hoa, 1-11 chữ cái không dấu
    hoặc chữ số; sai thì 422 `VALIDATION_ERROR` ở trường `q`.
    """
    fragment = None
    if q is not None:
        if problem := iso6346.check_search(q):
            raise DomainError(ErrorCode.VALIDATION_ERROR, fields={"q": [problem]})
        fragment = iso6346.normalize_number(q)
    with _snapshot():
        page = containers_services.list_visits(
            stages=stages,
            vessel_visit_ids=vessel_visit_ids,
            held=held,
            fragment=fragment,
            ordering=ordering,
            limit=limit,
            offset=offset,
        )
        slots = yard_services.occupied_slots(row.id for row in page.items)
    return ContainerList(
        items=[
            ContainerListItem(
                id=row.id,
                number=row.number,
                number_display=row.number_display,
                stage=row.stage,
                kind=row.kind,
                direction=row.direction,
                vessel_visit=row.vessel_visit,
                pod=row.pod,
                customs_status=row.customs_status,
                slot=slots.get(row.id),
                load_eligible=row.load_eligible,
                deliver_eligible=row.deliver_eligible,
                held=row.held,
                open_alert_count=row.open_alert_count,
                created_at=row.created_at,
            )
            for row in page.items
        ],
        count=page.count,
    )


def get_container(number: str) -> ContainerLookup:
    """Mọi lượt của một số container cho GET /api/containers/{number}, lượt mới nhất
    trước, mỗi lượt kèm ô hiện tại, vòng đời (mọi OperationEvent theo `id`) và lệnh
    xếp tàu còn hoạt động mới nhất (`operations.services.load_order_summaries`, story
    6.5 phần A: bị giữ hay không, kèm câu lý do).

    `number` chuẩn hóa qua `containers.rules.iso6346` (nhận khoảng trắng, chữ thường);
    sai mẫu hoặc sai chữ số kiểm tra thì 422 `VALIDATION_ERROR` ở trường `number`, chưa
    có lượt nào thì 404 `NOT_FOUND`. Chỉ đọc, trong một snapshot; số câu SQL cố định,
    không phụ thuộc số lượt hay số sự kiện.
    """
    if problem := iso6346.check_number(number):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields={"number": [problem]})
    normalized = iso6346.normalize_number(number)
    with _snapshot():
        visits = containers_services.visits_of_number(normalized)
        if not visits:
            raise DomainError(ErrorCode.NOT_FOUND)
        ids = [visit.id for visit in visits]
        slots = yard_services.occupied_slots(ids)
        events = audit_services.events_for_containers(ids)
        load_orders = operations_services.load_order_summaries(ids)
    return ContainerLookup(
        number=normalized,
        number_display=iso6346.format_number_display(normalized),
        visits=[
            ContainerVisit(
                id=visit.id,
                number=visit.number,
                number_display=visit.number_display,
                stage=visit.stage,
                kind=visit.kind,
                direction=visit.direction,
                vessel_visit=visit.vessel_visit,
                pod=visit.pod,
                customs_status=visit.customs_status,
                slot=slots.get(visit.id),
                load_eligible=visit.load_eligible,
                deliver_eligible=visit.deliver_eligible,
                held=visit.held,
                created_at=visit.created_at,
                exit_via=visit.exit_via,
                vgm_kg=visit.vgm_kg,
                imdg_class=visit.imdg_class,
                set_temperature_c=visit.set_temperature_c,
                held_reasons=visit.held_reasons,
                open_alerts=visit.open_alerts,
                events=events.get(visit.id, []),
                load_order=load_orders.get(visit.id),
            )
            for visit in visits
        ],
    )


# ---------------------------------------------------------------------------
# "Cần xử lý" của D1: lần thử ở làn và cảnh báo mở (FR-07; story 5.5 phần A).
# `operations` không được đọc lần thử ở làn (import-linter), nên mục này gộp ở đây,
# tách khỏi `operations.services.list_attention` (mục theo lệnh).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AlertAttentionItem:
    """Một cảnh báo đang mở cho D1. `resolvable`: người dùng gỡ được (HC_VIOLATION
    thì không: hệ thống tự gỡ khi vi phạm hết)."""

    id: int
    container_id: int
    container_number: str
    container_number_display: str
    kind: AlertKind
    kind_label: str
    detail: str
    opened_at: datetime
    resolvable: bool


@dataclass(frozen=True, slots=True)
class PlanAttentionItem:
    """Một kế hoạch tàu chờ duyệt cho D1 (story 6.2 phần A): mã `KH-`, mã chuyến, số
    lệnh chưa hủy, lúc sửa gần nhất (vào `PENDING_APPROVAL`); `supersedes_code`: mã kế
    hoạch cũ khi đây là kế hoạch thay thế (story 6.6), None với kế hoạch thường."""

    code: str
    visit_code: str
    order_count: int
    updated_at: datetime
    supersedes_code: str | None


@dataclass(frozen=True, slots=True)
class ReplacementAttentionItem:
    """Một kế hoạch thay thế không có kết quả cho D1 (story 6.6 phần A): mã kế hoạch
    thay thế (đã hủy), mã kế hoạch cũ (vẫn chạy), chuyến (id, mã), mã và câu lý do, lúc
    hủy."""

    code: str
    supersedes_code: str
    vessel_visit_id: int
    visit_code: str
    failure_code: str
    message: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class LaneAndAlertAttention:
    lane_items: list[gate_services.LaneAttemptView]
    alert_items: list[AlertAttentionItem]
    plan_items: list[PlanAttentionItem]
    replacement_items: list[ReplacementAttentionItem]


# Vai trò nhận mục "Kế hoạch chờ duyệt": vai trò được mở D3 (dòng `list_vessel_plans`
# của ma trận quyền); Quản lý nhận danh sách rỗng.
PLAN_ATTENTION_OPERATION = "list_vessel_plans"


def list_lane_and_alert_attention(actor: Actor) -> LaneAndAlertAttention:
    """Mục "Cần xử lý" của D1 ngoài lệnh (GET /api/attention/lane-and-alerts): mọi lần
    thử ở làn còn mở (`gate.services.list_open_lane_attempts`, mọi làn, không lọc ca),
    mọi cảnh báo mở (`containers.services.list_open_alerts`), mỗi nhóm cũ nhất trước,
    và kế hoạch tàu chờ duyệt (`operations.services.pending_approval_plans`, chờ lâu
    nhất trước; story 6.2), kế hoạch thay thế không có kết quả
    (`operations.services.failed_replacement_plans`, cũ nhất trước; story 6.6). Chỉ vai
    trò được mở D3 (ma trận quyền, Điều độ/Quản trị) nhận hai nhóm kế hoạch (vai trò
    đọc lại từ `identity`); vai trò khác nhận danh sách rỗng. Chỉ đọc, trong một
    snapshot."""
    brief = identity_services.user_brief(actor.id)
    sees_plans = brief is not None and allowed(PLAN_ATTENTION_OPERATION, brief.role)
    with _snapshot():
        lanes = gate_services.list_open_lane_attempts()
        alerts = containers_services.list_open_alerts()
        plans = operations_services.pending_approval_plans() if sees_plans else []
        failures = operations_services.failed_replacement_plans() if sees_plans else []
    return LaneAndAlertAttention(
        replacement_items=[
            ReplacementAttentionItem(
                code=failure.code,
                supersedes_code=failure.supersedes_code,
                vessel_visit_id=failure.vessel_visit_id,
                visit_code=failure.visit_code,
                failure_code=failure.failure_code,
                message=failure.message,
                updated_at=failure.updated_at,
            )
            for failure in failures
        ],
        plan_items=[
            PlanAttentionItem(
                code=plan.code,
                visit_code=plan.visit_code,
                order_count=plan.order_count,
                updated_at=plan.updated_at,
                supersedes_code=plan.supersedes_code,
            )
            for plan in plans
        ],
        lane_items=lanes,
        alert_items=[
            AlertAttentionItem(
                id=alert.id,
                container_id=alert.container_id,
                container_number=alert.container_number,
                container_number_display=alert.container_number_display,
                kind=alert.kind,
                kind_label=ALERT_KIND_LABELS[alert.kind],
                detail=alert.detail,
                opened_at=alert.opened_at,
                resolvable=alert.kind in USER_RESOLVABLE_ALERT_KINDS,
            )
            for alert in alerts
        ],
    )


# ---------------------------------------------------------------------------
# KPI dùng chung (Epic 8; story 8.1): điểm vào duy nhất cho dashboard S1 (8.2), báo cáo
# S2 và file xuất (8.3). Định nghĩa và phép tính ở `reporting/rules/kpi.py`; ở đây chỉ
# kiểm bộ lọc, nạp dữ liệu qua hàm đọc công khai của module chủ (AD-4), trong một
# snapshot (`_snapshot`).
# ---------------------------------------------------------------------------

KpiFilter = kpi_rules.KpiFilter
KpiResult = kpi_rules.KpiResult

_TIME_FILTERS = (kpi_rules.FILTER_START, kpi_rules.FILTER_END)
_PLACE_FILTERS = (kpi_rules.FILTER_BLOCKS, kpi_rules.FILTER_ZONE)


@dataclass(frozen=True, slots=True)
class _Scope:
    """Bộ lọc đã kiểm: bố cục mọi block, tập block trong phạm vi (None là không lọc
    block/khu), id các lượt của chuyến (None là không lọc tàu)."""

    layout: list[catalog_services.BlockView]
    blocks: frozenset[str] | None
    container_ids: list[int] | None

    def has_block(self, code: str) -> bool:
        return self.blocks is None or code in self.blocks


def _scope(kpi_filter: KpiFilter) -> _Scope:
    """Kiểm bộ lọc (422 `VALIDATION_ERROR` kèm `fields`) và dựng phạm vi. Gọi trong
    `_snapshot()`."""
    layout = catalog_services.list_blocks().items
    codes = [block.code for block in layout]
    vessel = kpi_filter.vessel_visit_id
    vessel_known = (
        vessel is None
        or not kpi_rules.vessel_id_storable(vessel)
        or bool(catalog_services.vessel_visit_codes([vessel]))
    )
    if problems := kpi_rules.filter_problems(
        kpi_filter,
        codes,
        vessel_known=vessel_known,
    ):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    return _Scope(
        layout=layout,
        blocks=kpi_rules.scope_blocks(kpi_filter, codes),
        container_ids=None
        if vessel is None
        else containers_services.vessel_visit_container_ids(vessel),
    )


def _lifts(kpi_filter: KpiFilter, scope: _Scope) -> list[kpi_rules.Lift]:
    """Lần nâng hạ: sự kiện vị trí `cause = ORDER` trong khoảng, không bị bù, block
    trong phạm vi, lượt của chuyến (khi lọc tàu)."""
    return [
        kpi_rules.Lift(
            occurred_at=event.occurred_at,
            block_code=event.block_code,
            order_kind=event.order_kind or "",
            equipment_id=event.equipment_id,
        )
        for event in audit_services.position_events_between(
            kpi_filter.start,
            kpi_filter.end,
            causes=(EventCause.ORDER,),
            container_ids=scope.container_ids,
        )
        if not event.reversed and scope.has_block(event.block_code)
    ]


def reshuffle_rate_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Tỷ lệ đảo chuyển (`RESHUFFLE_RATE`), breakdown theo khu. Áp dụng mọi bộ lọc."""
    with _snapshot():
        scope = _scope(kpi_filter)
        lifts = _lifts(kpi_filter, scope)
    return kpi_rules.reshuffle_rate(lifts)


def truck_turnaround_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Thời gian xe trong cảng (`TRUCK_TURNAROUND`): lượt xe ra cổng trong khoảng
    (`gate.services.gated_out_truck_visits`), lọc tàu theo container của giao dịch.
    Bỏ qua bộ lọc block và khu."""
    with _snapshot():
        scope = _scope(kpi_filter)
        turns = gate_services.gated_out_truck_visits(
            kpi_filter.start,
            kpi_filter.end,
            container_ids=scope.container_ids,
        )
    return kpi_rules.turnaround(
        [turn.gated_out_at - turn.gated_in_at for turn in turns],
        ignored_filters=kpi_rules.ignored(kpi_filter, _PLACE_FILTERS),
    )


def rtg_productivity_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Năng suất RTG (`RTG_PRODUCTIVITY`), giờ hoạt động theo múi giờ `MIS_TIME_ZONE`,
    breakdown mỗi RTG (mã từ `catalog.services.equipment_by_ids`). Áp dụng mọi bộ
    lọc."""
    with _snapshot():
        scope = _scope(kpi_filter)
        lifts = _lifts(kpi_filter, scope)
        equipment = catalog_services.equipment_by_ids(
            lift.equipment_id for lift in lifts if lift.equipment_id is not None
        )
    return kpi_rules.rtg_productivity(
        lifts,
        tz=shift_clock().tz,
        codes={equipment_id: view.code for equipment_id, view in equipment.items()},
    )


def _occupancy_at(at: datetime) -> dict[str, int]:
    """Số container theo mã block tại `at`: gộp sự kiện vị trí tới mốc `at` (cắt theo
    `id`, `audit.services.position_events_before`) theo `id`
    (`yard.rules.replay.occupancy`); `at` không ở quá khứ thì đếm claim hiện tại
    (`yard.services.occupancy_by_block`)."""
    if at >= clock.now():
        return yard_services.occupancy_by_block().blocks
    slots = replay_rules.occupancy(
        replay_rules.PositionEvent(
            id=event.id,
            occurred_at=event.occurred_at,
            kind=event.kind,
            container_id=event.container_id,
            source=event.source,
            target=event.target,
        )
        for event in audit_services.position_events_before(at)
    )
    counts: dict[str, int] = {}
    for slot in slots.values():
        counts[slot.block_code] = counts.get(slot.block_code, 0) + 1
    return counts


def yard_fill_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Lấp đầy và tồn bãi (`YARD_FILL`) tại `end` của bộ lọc, theo block và khu trong
    phạm vi lọc. Bỏ qua bộ lọc tàu và `start`. Danh sách block/khu của dashboard S1
    lấy từ `get_yard_overview()` (claim hiện tại), không từ hàm này; `end` ở quá khứ thì
    hàm này replay sự kiện, nên hai nguồn chỉ khớp khi sự kiện vị trí và claim khớp
    nhau (có test trên tồn bãi hiện tại)."""
    with _snapshot():
        scope = _scope(kpi_filter)
        counts = _occupancy_at(kpi_filter.end)
    blocks = [
        (
            block.code,
            overview_rules.block_fill(
                rows=block.rows,
                bays=block.bays,
                tier_limit=block.tier_limit,
                occupied=counts.get(block.code, 0),
            ),
        )
        for block in scope.layout
        if scope.has_block(block.code)
    ]
    return kpi_rules.yard_fill(
        blocks,
        ignored_filters=kpi_rules.ignored(
            kpi_filter,
            (kpi_rules.FILTER_START, kpi_rules.FILTER_VESSEL),
        ),
    )


def dwell_time_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Dwell time (`DWELL_TIME`): mỗi lượt có REMOVE không bị bù (không tính REMOVE của
    hoàn tác) trong khoảng, từ PLACE đầu tiên của lượt (theo `id`, mọi nguồn) tới
    REMOVE cuối cùng như vậy; lượt không có PLACE thì bỏ qua. Block, khu theo block của
    REMOVE. Áp dụng mọi bộ lọc."""
    with _snapshot():
        scope = _scope(kpi_filter)
        removals: dict[int, datetime] = {}
        for event in audit_services.position_events_between(
            kpi_filter.start,
            kpi_filter.end,
            kinds=(EventKind.REMOVE,),
            container_ids=scope.container_ids,
        ):
            if (
                event.cause is not EventCause.UNDO
                and not event.reversed
                and scope.has_block(event.block_code)
            ):
                # Theo `id` tăng dần: REMOVE sau cùng của lượt thắng.
                removals[event.container_id] = event.occurred_at
        placed = audit_services.first_place_times(removals)
    return kpi_rules.dwell(
        [
            removed_at - placed[container_id]
            for container_id, removed_at in removals.items()
            if container_id in placed
        ],
    )


def orders_by_status_kpi(kpi_filter: KpiFilter) -> KpiResult:
    """Số lệnh theo trạng thái (`ORDERS_BY_STATUS`): ảnh chụp hiện tại, lọc tàu theo
    kế hoạch tàu của lệnh. Bỏ qua khoảng thời gian và block/khu."""
    with _snapshot():
        _scope(kpi_filter)
        counts = operations_services.count_orders_by_status(kpi_filter.vessel_visit_id)
    return kpi_rules.orders_by_status(
        counts,
        ignored_filters=kpi_rules.ignored(
            kpi_filter,
            (*_TIME_FILTERS, *_PLACE_FILTERS),
        ),
    )


def all_kpis(kpi_filter: KpiFilter) -> list[KpiResult]:
    """Sáu KPI theo thứ tự `KpiCode`, cùng một snapshot (số liệu khớp nhau và khớp khi
    gọi từng hàm trên cùng dữ liệu)."""
    with _snapshot():
        return [
            reshuffle_rate_kpi(kpi_filter),
            truck_turnaround_kpi(kpi_filter),
            rtg_productivity_kpi(kpi_filter),
            yard_fill_kpi(kpi_filter),
            dwell_time_kpi(kpi_filter),
            orders_by_status_kpi(kpi_filter),
        ]


# ---------------------------------------------------------------------------
# Dấu dữ liệu giả lập (story 8.7 phần B): khoảng xem có chạm khoảng đã nạp lịch sử giả
# lập (`common.SimulationRun`) không. 8.2, 8.3, 8.5, 8.6 hiện chip "Có dữ liệu giả lập"
# hay trường `simulated` theo cờ này.
# ---------------------------------------------------------------------------


def simulated_overlap(start: datetime, end: datetime) -> bool:
    """True khi `[start, end)` giao ít nhất một khoảng `[started_at, ended_at)` của
    `common.services.simulation_windows()`; không có lần nạp nào thì False. `start`
    không trước `end` (hay thiếu múi giờ) là ValueError. Chỉ đọc."""
    return kpi_rules.overlaps_any(start, end, simulation_windows())


@dataclass(frozen=True, slots=True)
class KpiReport:
    """Sáu KPI của `all_kpis` kèm cờ `simulated`: khoảng của bộ lọc chạm dữ liệu giả
    lập (`simulated_overlap`)."""

    kpis: list[KpiResult]
    simulated: bool


def kpi_report(kpi_filter: KpiFilter) -> KpiReport:
    """`all_kpis` cùng cờ `simulated` của khoảng `[start, end)` (bộ lọc sai báo lỗi như
    `all_kpis`, trước khi xét cờ). Không đổi chữ ký các hàm KPI."""
    kpis = all_kpis(kpi_filter)
    return KpiReport(
        kpis=kpis,
        simulated=simulated_overlap(kpi_filter.start, kpi_filter.end),
    )


# ---------------------------------------------------------------------------
# Dashboard vận hành S1 (FR-19; story 8.2): nâng hạ theo giờ (dùng chung với S2) và
# một lần đọc gộp cho màn S1, gọi đúng các hàm KPI ở trên để số liệu khớp S2.
# ---------------------------------------------------------------------------

HourBucket = kpi_rules.HourBucket

# Khoảng "hôm nay" rỗng (vừa đúng 00:00): kéo dài một giây để `KpiFilter` hợp lệ.
_MIN_TODAY = timedelta(seconds=1)


def hourly_moves(kpi_filter: KpiFilter) -> list[HourBucket]:
    """Số lần nâng hạ theo từng khung giờ đồng hồ (múi giờ `MIS_TIME_ZONE`) của
    `[start, end)`, đủ mọi khung (khung trống là 0). Cùng tập "lần nâng hạ" với mẫu số
    của `reshuffle_rate_kpi` (`_lifts`: `cause = ORDER`, không bị bù, áp dụng mọi bộ
    lọc), nên tổng các khung bằng `sample_size` của KPI đó cho cùng bộ lọc."""
    with _snapshot():
        scope = _scope(kpi_filter)
        lifts = _lifts(kpi_filter, scope)
    return kpi_rules.hourly_counts(
        (lift.occurred_at for lift in lifts),
        kpi_filter.start,
        kpi_filter.end,
        tz=shift_clock().tz,
    )


@dataclass(frozen=True, slots=True)
class Dashboard:
    """Dữ liệu màn S1: KPI hôm nay (`[00:00, now)`) và cả ngày hôm qua, nâng hạ theo
    giờ của hai khoảng, tồn bãi theo block/khu hiện tại (như `get_yard_overview` không
    lọc), cờ dữ liệu giả lập của `[hôm qua 00:00, now)`."""

    today: periods_rules.Period
    yesterday: periods_rules.Period
    kpis_today: list[KpiResult]
    kpis_yesterday: list[KpiResult]
    hourly_today: list[HourBucket]
    hourly_yesterday: list[HourBucket]
    blocks: list[BlockOverview]
    zones: dict[str, overview_rules.Fill]
    simulated: bool
    generated_at: datetime


def dashboard_periods(
    now: datetime,
    tz: tzinfo,
) -> tuple[periods_rules.Period, periods_rules.Period]:
    """(hôm nay, hôm qua) theo giờ địa phương `tz` lúc `now`: hôm nay là `[00:00, now)`
    (vừa đúng 00:00 thì `[00:00, 00:00 + 1 giây)`), hôm qua là cả ngày (`day_range`)."""
    day = now.astimezone(tz).date()
    start = periods_rules.day_range(day, tz).start
    today = periods_rules.Period(start, max(now, start + _MIN_TODAY))
    return today, periods_rules.day_range(day - periods_rules.ONE_DAY, tz)


def dashboard() -> Dashboard:
    """Một lần đọc cho GET /api/reports/dashboard, trong một snapshot: `all_kpis` của
    hai khoảng (`dashboard_periods`, mốc `clock.now()`), `hourly_moves` của hai khoảng,
    `get_yard_overview()` không lọc, `simulated_overlap`. Chỉ đọc, không cache (S1
    poll mỗi 3 giây)."""
    now = clock.now()
    today, yesterday = dashboard_periods(now, shift_clock().tz)
    today_filter = KpiFilter(start=today.start, end=today.end)
    yesterday_filter = KpiFilter(start=yesterday.start, end=yesterday.end)
    with _snapshot():
        kpis_today = all_kpis(today_filter)
        kpis_yesterday = all_kpis(yesterday_filter)
        hourly_today = hourly_moves(today_filter)
        hourly_yesterday = hourly_moves(yesterday_filter)
        overview = get_yard_overview()
        simulated = simulated_overlap(yesterday.start, today.end)
    return Dashboard(
        today=today,
        yesterday=yesterday,
        kpis_today=kpis_today,
        kpis_yesterday=kpis_yesterday,
        hourly_today=hourly_today,
        hourly_yesterday=hourly_yesterday,
        blocks=overview.blocks,
        zones=overview.zones,
        simulated=simulated,
        generated_at=now,
    )


# ---------------------------------------------------------------------------
# Báo cáo KPI S2 (FR-20; story 8.3 phần A): KPI theo bộ lọc (đúng một lời gọi
# `kpi_report`, nên khớp S1 cho cùng khoảng) và nhật ký tác nghiệp phân trang keyset.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KpiReportPage:
    """Dữ liệu phần KPI của màn S2: khoảng của bộ lọc, sáu KPI và cờ `simulated` của
    `kpi_report`, giờ máy chủ lúc đọc. Tồn bãi theo block/khu là breakdown của
    YARD_FILL (tại `end`)."""

    period: periods_rules.Period
    kpis: list[KpiResult]
    simulated: bool
    generated_at: datetime


def kpi_report_page(kpi_filter: KpiFilter) -> KpiReportPage:
    """Một lần đọc cho GET /api/reports/kpi: đúng một lời gọi `kpi_report` trong một
    snapshot. `end` sau `clock.now()` thì khoảng KPI cắt ở `now` (như "hôm nay" của S1,
    nên cùng ngày thì cùng số), `period` trả khoảng đã cắt. Lỗi 422 `VALIDATION_ERROR`
    kèm `fields`: `start` không trước `now`, khoảng quá `MAX_REPORT_SPAN`, và mọi lỗi
    của bộ lọc. Chỉ đọc."""
    now = clock.now()
    if problems := kpi_rules.report_problems(kpi_filter, now):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    if periods_rules.is_aware(kpi_filter.end) and kpi_filter.end > now:
        kpi_filter = replace(kpi_filter, end=now)
    with _snapshot():
        report = kpi_report(kpi_filter)
    return KpiReportPage(
        period=periods_rules.Period(kpi_filter.start, kpi_filter.end),
        kpis=report.kpis,
        simulated=report.simulated,
        generated_at=now,
    )


@dataclass(frozen=True, slots=True)
class ReportEvent:
    """Một dòng nhật ký tác nghiệp của S2. Không có tác nhân hay dữ liệu cá nhân.

    - `order_code`/`order_kind`: lệnh gây ra thao tác (chỉ `cause = ORDER`);
    - `src`/`dst`: mã ô `BLOCK-bay-row-tier`, không có thì None;
    - `rtg_code`: mã thiết bị của lệnh;
    - `suggestion_source`: nguồn ô đích của lệnh lúc ghi (mã lạ thì None);
    - `reversed`: đã bị bù bằng hoàn tác; `simulated`: ghi trong lần nạp giả lập.
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    order_code: str | None
    order_kind: OrderKind | None
    container_number: str
    src: str | None
    dst: str | None
    rtg_code: str | None
    suggestion_source: TargetSource | None
    reversed: bool
    simulated: bool


def _enum_or_none[E: (OrderKind, TargetSource)](
    enum: type[E],
    value: str | None,
) -> E | None:
    """Giá trị enum của mã lưu trong sổ; trống hay mã lạ thì None (sổ lưu mã thô)."""
    if not value:
        return None
    try:
        return enum(value)
    except ValueError:
        return None


def report_events(
    kpi_filter: KpiFilter,
    *,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[ReportEvent]:
    """Một trang nhật ký tác nghiệp cho GET /api/reports/events, trong một snapshot:
    sự kiện vị trí (mọi `cause`, kể cả đã bị bù) của `[start, end)`, mới nhất trước
    (`audit.services.list_position_events`).

    Bộ lọc quy đổi như các KPI (`_scope`): khu và block thành tập block (sự kiện có
    block nguồn hoặc đích trong tập), tàu thành tập lượt container của chuyến. Mã lệnh
    qua `operations.services.order_codes`, mã RTG qua
    `catalog.services.equipment_by_ids`: số câu SQL mỗi trang không đổi theo số dòng.
    Giữ đúng khoảng xin (không cắt ở `now`). Bộ lọc sai (kể cả khoảng quá
    `MAX_REPORT_SPAN`): 422 theo trường; cursor sai: 422 ở `cursor`. Chỉ đọc."""
    if problems := kpi_rules.report_problems(kpi_filter):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    with _snapshot():
        scope = _scope(kpi_filter)
        page = audit_services.list_position_events(
            start=kpi_filter.start,
            end=kpi_filter.end,
            block_codes=scope.blocks,
            container_ids=scope.container_ids,
            cursor=cursor,
            limit=limit,
        )
        codes = operations_services.order_codes(
            event.order_id for event in page.items if event.order_id is not None
        )
        equipment = catalog_services.equipment_by_ids(
            event.equipment_id for event in page.items if event.equipment_id is not None
        )
    return Page(
        items=[
            ReportEvent(
                id=event.id,
                occurred_at=event.occurred_at,
                kind=event.kind,
                cause=event.cause,
                order_code=None
                if event.order_id is None
                else codes.get(event.order_id),
                order_kind=_enum_or_none(OrderKind, event.order_kind),
                container_number=event.container_number,
                src=None if event.src is None else event.src.code,
                dst=None if event.dst is None else event.dst.code,
                rtg_code=None
                if event.equipment_id is None or event.equipment_id not in equipment
                else equipment[event.equipment_id].code,
                suggestion_source=_enum_or_none(TargetSource, event.suggestion_source),
                reversed=event.reversed,
                simulated=event.simulated,
            )
            for event in page.items
        ],
        next_cursor=page.next_cursor,
    )


# ---------------------------------------------------------------------------
# Xuất báo cáo Excel/PDF (FR-20; story 8.3 phần B): xếp việc nền `REPORT_EXPORT`
# (handler ở `reporting/export.py`, chạy trên `worker-tasks`), đọc trạng thái, mở file
# đã xuất. Chỉ người đã xếp việc đọc được việc và file của mình.
# ---------------------------------------------------------------------------

ExportFormat = export_rules.ExportFormat

# Kho file riêng (`STORAGES["private"]`); file xuất nằm dưới `task-files/reports/`.
PRIVATE_STORAGE = "private"
# Nhật ký kiểm toán khi tải file xuất.
ACTION_REPORT_EXPORT_DOWNLOAD = "REPORT_EXPORT_DOWNLOAD"
AUDIT_OBJECT_REPORT_EXPORT = "ReportExport"


def check_report_filter(kpi_filter: KpiFilter) -> None:
    """Kiểm bộ lọc của báo cáo theo đúng đường của `kpi_report_page` (422
    `VALIDATION_ERROR` kèm `fields`): `report_problems` với giờ hiện tại (`start` không
    trước `now`, khoảng quá `MAX_REPORT_SPAN`), rồi `filter_problems` (`_scope`). Chỉ
    đọc."""
    if problems := kpi_rules.report_problems(kpi_filter, clock.now()):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    with _snapshot():
        _scope(kpi_filter)


def start_report_export_core(
    actor: Actor,
    export_format: ExportFormat,
    kpi_filter: KpiFilter,
) -> int:
    """Kiểm bộ lọc như màn S2 (`check_report_filter`: lọc sai là 422 theo trường, không
    xếp việc), rồi xếp việc nền `REPORT_EXPORT` trong transaction của người gọi; trả id
    việc. Chỉ XLSX/PDF: `AI_CSV` là 422 ở `format` (xuất CSV cho AI chỉ qua
    `start_ai_history_export`, Quản lý không đi đường vòng được)."""
    require_transaction()
    if export_format not in export_rules.REPORT_FORMATS:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={export_rules.FORMAT_FIELD: [export_rules.FORMAT_ERROR]},
        )
    check_report_filter(kpi_filter)
    return tasks.enqueue(
        export_rules.REPORT_EXPORT_TASK,
        export_rules.export_payload(export_format, kpi_filter),
        actor,
    )


@entrypoint
def start_report_export(
    actor: Actor,
    export_format: ExportFormat,
    kpi_filter: KpiFilter,
) -> int:
    """Vỏ `@entrypoint` của `start_report_export_core` (POST /api/reports/exports;
    gửi lại cùng `Idempotency-Key` thì trả lại id việc đã xếp)."""
    return start_report_export_core(actor, export_format, kpi_filter)


def check_ai_filter(kpi_filter: KpiFilter) -> None:
    """Kiểm bộ lọc của dữ liệu AI theo đúng đường của `ai_container_visits` (422
    `VALIDATION_ERROR`, mọi lỗi gộp trong một lỗi: `start` không trước `now`, khoảng quá
    `MAX_REPORT_SPAN`, lỗi của bộ lọc). Chỉ đọc."""
    with _snapshot():
        _ai_scope(kpi_filter, clock.now())


def start_ai_history_export_core(actor: Actor, kpi_filter: KpiFilter) -> int:
    """Xuất CSV cho AI (FR-21; story 8.5 phần B): kiểm bộ lọc như API ngoài
    (`check_ai_filter`, lọc sai là 422 theo trường, không xếp việc), rồi xếp việc nền
    `REPORT_EXPORT` định dạng `AI_CSV` trong transaction của người gọi; trả id việc.
    Đọc trạng thái và tải file qua `get_report_export`/`open_report_export_file` như
    xuất Excel/PDF."""
    require_transaction()
    check_ai_filter(kpi_filter)
    return tasks.enqueue(
        export_rules.REPORT_EXPORT_TASK,
        export_rules.export_payload(ExportFormat.AI_CSV, kpi_filter),
        actor,
    )


@entrypoint
def start_ai_history_export(actor: Actor, kpi_filter: KpiFilter) -> int:
    """Vỏ `@entrypoint` của `start_ai_history_export_core`
    (POST /api/reports/ai-exports; gửi lại cùng `Idempotency-Key` thì trả lại id việc
    đã xếp)."""
    return start_ai_history_export_core(actor, kpi_filter)


@dataclass(frozen=True, slots=True)
class TaskErrorView:
    """Lỗi của việc xuất (`error` của BackgroundTask): mã `ErrorCode` và câu."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ReportExportView:
    """Trạng thái một việc xuất cho GET /api/reports/exports/{id}.

    - `status`: QUEUED, RUNNING, DONE (việc xong, có file), FAILED (`error`);
    - `file_name`: tên file tải về khi DONE;
    - `ready`: có file để tải (DONE, chưa bị dọn, file còn trong kho);
    - `expired`: file đã bị `worker-tasks` dọn sau
      `MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` ngày.
    """

    id: int
    format: ExportFormat | None
    status: export_rules.ExportStatus
    progress_done: int
    progress_total: int | None
    error: TaskErrorView | None
    file_name: str | None
    rows: int | None
    truncated: bool
    simulated: bool
    ready: bool
    expired: bool


_EXPORT_STATUS = {
    TaskStatus.QUEUED: export_rules.ExportStatus.QUEUED,
    TaskStatus.RUNNING: export_rules.ExportStatus.RUNNING,
    TaskStatus.SUCCEEDED: export_rules.ExportStatus.DONE,
    TaskStatus.FAILED: export_rules.ExportStatus.FAILED,
}


# Quyền (operation_id của ma trận `PERMISSIONS`) để xuất, đọc và tải file `AI_CSV`.
AI_EXPORT_OPERATION = "start_ai_history_export"


def may_export_ai(user_id: int | None) -> bool:
    """User `user_id` hiện còn quyền `start_ai_history_export` (vai trò đọc lại từ
    `identity`, cùng hàm `allowed` của ma trận quyền); không có User thì False. Chỉ
    đọc."""
    brief = identity_services.user_brief(user_id)
    return brief is not None and allowed(AI_EXPORT_OPERATION, brief.role)


def _own_export(actor: Actor, task_id: int) -> tasks.TaskView:
    """Việc xuất `task_id` của chính người gọi; không có, không phải `REPORT_EXPORT`,
    hay của người khác: 404 `NOT_FOUND` (không lộ việc của người khác). Việc `AI_CSV`
    còn đòi người gọi vẫn có quyền `start_ai_history_export` (bị hạ xuống Quản lý sau
    khi xếp việc thì cũng 404)."""
    task = tasks.get_task(task_id)
    if (
        task is None
        or task.kind != export_rules.REPORT_EXPORT_TASK
        or task.actor_id is None
        or task.actor_id != tasks.owner_id(actor)
        or (
            _format_of(task) is ExportFormat.AI_CSV and not may_export_ai(task.actor_id)
        )
    ):
        raise DomainError(ErrorCode.NOT_FOUND)
    return task


def _export_file(task: tasks.TaskView) -> str | None:
    """Tên file trong kho riêng của việc đã xong (dưới `task-files/`), None khi chưa
    xong, đã bị dọn hay tên không hợp lệ."""
    if task.status is not TaskStatus.SUCCEEDED or task.result is None:
        return None
    name = task.result.get(TASK_FILE_KEY)
    return name if is_task_file(name) else None


def _format_of(task: tasks.TaskView) -> ExportFormat | None:
    try:
        return ExportFormat(str(task.payload.get(export_rules.FORMAT_FIELD)))
    except ValueError:
        return None


def get_report_export(actor: Actor, task_id: int) -> ReportExportView:
    """Trạng thái việc xuất `task_id` của người gọi (404 nếu không phải của họ, xem
    `_own_export`). `ready` kiểm cả file còn trong kho. Chỉ đọc."""
    task = _own_export(actor, task_id)
    result = task.result or {}
    name = _export_file(task)
    error = None
    if task.status is TaskStatus.FAILED and task.error:
        error = TaskErrorView(
            code=str(task.error.get("code", "")),
            message=str(task.error.get("message", "")),
        )
    done = task.status is TaskStatus.SUCCEEDED
    file_name = result.get("file_name") if done else None
    rows = result.get("rows") if done else None
    return ReportExportView(
        id=task.id,
        format=_format_of(task),
        status=_EXPORT_STATUS[task.status],
        progress_done=task.progress_done,
        progress_total=task.progress_total,
        error=error,
        file_name=file_name if isinstance(file_name, str) else None,
        rows=rows if isinstance(rows, int) else None,
        truncated=bool(result.get("truncated")) if done else False,
        simulated=bool(result.get("simulated")) if done else False,
        ready=name is not None and storages[PRIVATE_STORAGE].exists(name),
        expired=done and bool(result.get(TASK_FILE_PURGED_KEY)),
    )


@dataclass(frozen=True, slots=True)
class ExportFile:
    """Nội dung file xuất để trả qua API: tên tải về và content-type theo định dạng."""

    content: bytes
    file_name: str
    content_type: str


def open_report_export_file_core(actor: Actor, task_id: int) -> ExportFile:
    """Đọc file của việc xuất `task_id` của người gọi và ghi nhật ký
    `REPORT_EXPORT_DOWNLOAD`. Không phải của người gọi, chưa xong, đã bị dọn, hay file
    không còn trong kho: 404 `NOT_FOUND`. Đọc file không có tác dụng phụ nên chạy được
    trong `@entrypoint` (như tải ảnh cổng)."""
    require_transaction()
    task = _own_export(actor, task_id)
    name = _export_file(task)
    export_format = _format_of(task)
    if name is None or export_format is None or task.result is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    try:
        with storages[PRIVATE_STORAGE].open(name, "rb") as handle:
            content = handle.read()
    except OSError:
        # File mất hoặc không đọc được (quyền, lỗi đĩa): coi như không còn file.
        raise DomainError(ErrorCode.NOT_FOUND) from None
    file_name = task.result.get("file_name")
    if not isinstance(file_name, str) or not file_name:
        extension = export_rules.EXTENSIONS[export_format]
        prefix = export_rules.FILE_NAME_PREFIXES[export_format]
        file_name = f"{prefix}_{task.id}.{extension}"
    audit_services.record(
        actor,
        action=ACTION_REPORT_EXPORT_DOWNLOAD,
        object_type=AUDIT_OBJECT_REPORT_EXPORT,
        object_id=task.id,
        object_code=file_name,
        after={
            "format": export_format.value,
            "rows": task.result.get("rows"),
            "truncated": bool(task.result.get("truncated")),
            "filter": export_rules.payload_filter(task.payload),
        },
    )
    return ExportFile(
        content=content,
        file_name=file_name,
        content_type=export_rules.CONTENT_TYPES[export_format],
    )


@entrypoint
def open_report_export_file(actor: Actor, task_id: int) -> ExportFile:
    """Vỏ `@entrypoint` của `open_report_export_file_core`
    (GET /api/reports/exports/{id}/file)."""
    return open_report_export_file_core(actor, task_id)


@dataclass(frozen=True, slots=True)
class ExportLabels:
    """Tên hiển thị của người xuất và mã chuyến của bộ lọc, cho phần đầu file."""

    exported_by: str
    vessel_code: str | None


def report_export_labels(
    actor_id: int | None,
    vessel_visit_id: int | None,
) -> ExportLabels:
    """Tên hiển thị của User `actor_id` (`identity.services.user_brief`; không có thì
    "Hệ thống") và mã chuyến `vessel_visit_id` (`catalog.services.vessel_visit_codes`).
    Chỉ đọc."""
    brief = identity_services.user_brief(actor_id)
    codes = (
        catalog_services.vessel_visit_codes([vessel_visit_id])
        if vessel_visit_id is not None and kpi_rules.vessel_id_storable(vessel_visit_id)
        else {}
    )
    return ExportLabels(
        exported_by=brief.display_name if brief is not None else "Hệ thống",
        vessel_code=None if vessel_visit_id is None else codes.get(vessel_visit_id),
    )


# ---------------------------------------------------------------------------
# Dữ liệu lịch sử cho AI (FR-21, AD-15; story 8.5 phần A): một hàm truy vấn duy nhất.
# API ngoài `GET /api/ext/v1/ai/container-visits` (JSON) và "Xuất CSV cho AI" (phần B)
# là hai cách tuần tự hóa của hàm này. Đổi danh sách trường thì chỉ đổi
# `AiContainerVisit`, schema `AiContainerVisitOut` và hàm này.
# ---------------------------------------------------------------------------

AiPosition = ai_rules.Position


@dataclass(frozen=True, slots=True)
class AiContainerVisit:
    """Một lượt container (một bản ghi Container) cho AI. Không có dữ liệu cá nhân (lượt
    xe, biển số, tài xế, seal, ảnh, người thao tác).

    - `category`, `direction`, `vgm_kg`, `vessel_visit`, `vessel_visit_id`, `pod`: giá
      trị hiện tại của lượt (sổ sự kiện không lưu các trường này), `vessel_visit` là mã
      chuyến;
    - `yard_in_at`, `yard_out_at`, `exit`, `dwell_hours`, `simulated`, `positions`:
      dựng từ sổ sự kiện tới mốc cắt (`reporting.rules.ai.visit_history`).
    """

    visit_id: int
    container_number: str
    category: CargoKind
    direction: BlockDirection
    vgm_kg: int | None
    vessel_visit: str | None
    vessel_visit_id: int | None
    pod: str | None
    yard_in_at: datetime | None
    yard_out_at: datetime | None
    exit: YardExit | None
    dwell_hours: float | None
    simulated: bool
    positions: list[AiPosition]


def _ai_event(event: audit_services.HistoryEvent) -> ai_rules.VisitEvent:
    return ai_rules.VisitEvent(
        id=event.id,
        occurred_at=event.occurred_at,
        kind=event.kind,
        cause=event.cause,
        slot=None if event.dst is None else event.dst.code,
        exit_via=event.exit_via,
        suggestion_source=event.suggestion_source,
        fallback_version=event.fallback_version,
        reversed=event.reversed,
        simulated=event.simulated,
    )


def _ai_scope(kpi_filter: KpiFilter, now: datetime) -> tuple[_Scope, datetime]:
    """Kiểm bộ lọc trong một lần (gọi trong `_snapshot()`): lỗi riêng của báo cáo
    (`report_problems`) gộp với lỗi của bộ lọc (`_scope`) thành một 422. Trả phạm vi và
    `min(end, now)`."""
    problems = kpi_rules.report_problems(kpi_filter, now)
    aware = periods_rules.is_aware(kpi_filter.start) and periods_rules.is_aware(
        kpi_filter.end,
    )
    checked = (
        replace(kpi_filter, end=min(kpi_filter.end, now))
        if aware and not problems
        else kpi_filter
    )
    try:
        scope = _scope(checked)
    except DomainError as error:
        merged = {name: list(messages) for name, messages in problems.items()}
        for name, messages in error.fields.items():
            merged.setdefault(name, []).extend(
                message for message in messages if message not in merged[name]
            )
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=merged) from None
    if problems:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    return scope, checked.end


def _ai_cursor(
    cursor: str | None,
    start: datetime,
    cut: datetime,
) -> tuple[datetime, int | None]:
    """(mốc cắt, id lượt cuối của trang trước), sau khi bộ lọc đã hợp lệ. Trang sau dùng
    lại mốc cắt của trang đầu (mang trong cursor), nên các trang nối nhau trên cùng một
    mốc dù `end` ở tương lai. Cursor sai, hay mốc trong cursor không sau `start`: 422 ở
    `cursor`."""
    if cursor is None:
        return cut, None
    moment, after_id = decode_cursor(cursor)
    if moment <= start:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={"cursor": [INVALID_CURSOR]},
        )
    return min(cut, moment), after_id


def ai_container_visits(
    kpi_filter: KpiFilter,
    *,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[AiContainerVisit]:
    """Một trang dữ liệu lịch sử cho AI, trong một snapshot: các lượt có thời gian nằm
    bãi giao `[start, cut)`, `cut = min(end, clock.now())`, tăng dần theo `visit_id`
    (keyset; `next_cursor` None khi hết). Không có dữ liệu sau `cut`.

    - Chọn lượt (`audit.services.visit_ids_in_yard`): có PLACE hợp lệ trước `cut`,
      không có REMOVE hợp lệ trước hoặc đúng lúc `start`; lọc block/khu theo đoạn vị
      trí giao khoảng, lọc tàu theo lượt của chuyến (`_scope`).
    - Dựng lượt (`reporting.rules.ai.visit_history`) từ sự kiện trước `cut`
      (`audit.services.history_events`), thuộc tính lượt hiện tại
      (`containers.services.history_attributes`), mã chuyến
      (`catalog.services.vessel_visit_codes`). Số câu SQL mỗi trang không đổi theo số
      lượt.

    Lỗi 422 `VALIDATION_ERROR` kèm `fields` (cùng hàm kiểm với `kpi_report_page`), gộp
    trong một lỗi: `start` không trước `now`, khoảng quá `MAX_REPORT_SPAN`, và mọi lỗi
    của bộ lọc. Chỉ khi bộ lọc hợp lệ mới đọc cursor (sai: 422 ở `cursor`). Chỉ đọc."""
    if not 1 <= limit <= MAX_LIMIT:
        msg = f"limit phải trong 1..{MAX_LIMIT}, nhận {limit}."
        raise ValueError(msg)
    now = clock.now()
    with _snapshot():
        scope, cut = _ai_scope(kpi_filter, now)
        cut, after_id = _ai_cursor(cursor, kpi_filter.start, cut)
        ids = audit_services.visit_ids_in_yard(
            start=kpi_filter.start,
            cut=cut,
            block_codes=scope.blocks,
            container_ids=scope.container_ids,
            after_id=after_id,
            limit=limit + 1,
        )
        page_ids = ids[:limit]
        events = audit_services.history_events(page_ids, before=cut)
        attributes = containers_services.history_attributes(page_ids)
        vessels = catalog_services.vessel_visit_codes(
            item.vessel_visit_id
            for item in attributes.values()
            if item.vessel_visit_id is not None
        )
    items = []
    for visit_id in page_ids:
        visit = attributes.get(visit_id)
        if visit is None:
            continue
        history = ai_rules.visit_history(
            (_ai_event(event) for event in events.get(visit_id, [])),
            cut,
        )
        items.append(
            AiContainerVisit(
                visit_id=visit_id,
                container_number=visit.number,
                category=visit.kind,
                direction=visit.direction,
                vgm_kg=visit.vgm_kg,
                vessel_visit=None
                if visit.vessel_visit_id is None
                else vessels.get(visit.vessel_visit_id),
                vessel_visit_id=visit.vessel_visit_id,
                pod=visit.pod,
                yard_in_at=history.yard_in_at,
                yard_out_at=history.yard_out_at,
                exit=history.exit,
                dwell_hours=history.dwell_hours,
                simulated=history.simulated,
                positions=history.positions,
            ),
        )
    return Page(
        items=items,
        next_cursor=encode_cursor(cut, page_ids[-1]) if len(ids) > limit else None,
    )


# ---------------------------------------------------------------------------
# Replay nhật ký tác nghiệp cho Unity (FR-27, AD-10; story 8.6 phần B). Hàm truy vấn
# duy nhất: API ngoài `/api/ext/v1/unity/replay` chỉ tuần tự hóa `unity_replay`.
# ---------------------------------------------------------------------------

UNITY_DEFAULT_LIMIT = unity_rules.DEFAULT_LIMIT
UNITY_MAX_LIMIT = unity_rules.MAX_LIMIT

HISTORY_LOADING_ERROR = (
    "Đang nạp lịch sử giả lập (hoặc lần nạp trước dừng giữa chừng): lệnh nạp ghi sự "
    "kiện lùi giờ vào khoảng đã ổn định, nên chưa replay được. Thử lại khi lệnh nạp "
    "xong."
)


@dataclass(frozen=True, slots=True)
class UnityBlock:
    """Kích thước một block (giá trị hiện tại của danh mục): hướng hàng của khu (`zone`,
    cùng nghĩa với `zone` của snapshot bộ tối ưu), số bay, row, tier."""

    code: str
    zone: BlockDirection
    bays: int
    rows: int
    tiers: int


@dataclass(frozen=True, slots=True)
class UnityOccupied:
    """Một ô có container trong ảnh chụp. `container_id`: id lượt Container, khóa gộp
    với sự kiện. `container_number`, `category`: giá trị hiện tại của lượt
    (`containers.services.history_attributes`), chỉ để hiển thị."""

    slot: Slot
    container_id: int
    container_number: str
    category: CargoKind


@dataclass(frozen=True, slots=True)
class UnitySnapshot:
    """Tồn bãi tại `at` (= `from`): gộp các sự kiện vị trí có `id` ≤ mốc cắt của `at`
    (`yard.rules.replay.occupancy`), ô sắp theo block (chữ khu, số block), bay, row,
    tier."""

    at: datetime
    blocks: list[UnityBlock]
    occupied: list[UnityOccupied]


@dataclass(frozen=True, slots=True)
class UnityEvent:
    """Một sự kiện của nhật ký replay. Không có tác nhân, lời gọi hay dữ liệu cá nhân.

    - `order_code`/`order_kind`/`equipment_code`: lệnh và thiết bị (chỉ `cause = ORDER`;
      mã lạ hay không còn thì None);
    - `suggestion_source`: nguồn ô đích lúc ghi (mã lạ thì None);
    - `reverses_id`: sự kiện bị hoàn tác (chỉ `cause = UNDO`);
    - `container_id`: id lượt Container, khóa gộp với ảnh chụp (mọi sự kiện hiện có
      đều có); `container_number`: số lúc ghi, để hiển thị.
    """

    event_id: int
    kind: EventKind
    cause: EventCause
    occurred_at: datetime
    container_id: int | None
    container_number: str
    src_slot: Slot | None
    dst_slot: Slot | None
    order_code: str | None
    order_kind: OrderKind | None
    equipment_code: str | None
    suggestion_source: TargetSource | None
    fallback_version: str | None
    reverses_id: int | None
    exit_via: YardExit | None
    simulated: bool


@dataclass(frozen=True, slots=True)
class UnityReplayPage:
    """Một trang replay: `snapshot` chỉ ở trang đầu (trang sau là None), `items` theo
    `event_id` tăng dần, `next_cursor` None ở trang cuối."""

    snapshot: UnitySnapshot | None
    items: list[UnityEvent]
    next_cursor: str | None


def _history_loading() -> bool:
    """Đang có lệnh nạp lịch sử giả lập (story 8.7): sổ đã có sự kiện `simulated` mà
    chưa có `SimulationRun`. Lệnh nạp chỉ chạy trên CSDL mới, một lần, và chỉ ghi
    `SimulationRun` ở bước cuối, nên dấu này đúng suốt lần nạp, kể cả lúc đang ghi dữ
    liệu mẫu (trước khi vòng worker của lệnh có heartbeat; heartbeat `history:1` mang
    giờ mô phỏng nên không đo được độ mới). Lần nạp dừng giữa chừng cũng để lại dấu
    này: lịch sử dở dang, từ chối là đúng. Hai câu SQL tối đa."""
    return not simulation_windows() and audit_services.has_simulated_events()


def _unity_snapshot(at: datetime, cut: int) -> UnitySnapshot:
    slots = replay_rules.occupancy(
        replay_rules.PositionEvent(
            id=event.id,
            occurred_at=event.occurred_at,
            kind=event.kind,
            container_id=event.container_id,
            source=event.source,
            target=event.target,
        )
        for event in audit_services.position_events_through(cut)
    )
    attributes = containers_services.history_attributes(slots)
    occupied = []
    for container_id, slot in slots.items():
        visit = attributes.get(container_id)
        if visit is None:
            msg = f"Sổ sự kiện có container {container_id} không còn lượt Container."
            raise ValueError(msg)
        occupied.append(
            UnityOccupied(
                slot=slot,
                container_id=container_id,
                container_number=visit.number,
                category=visit.kind,
            ),
        )
    occupied.sort(key=lambda item: unity_rules.slot_sort_key(item.slot))
    return UnitySnapshot(
        at=at,
        blocks=[
            UnityBlock(
                code=block.code,
                zone=block.direction,
                bays=block.bays,
                rows=block.rows,
                tiers=block.tiers,
            )
            for block in catalog_services.list_blocks().items
        ],
        occupied=occupied,
    )


# Muối của chữ ký cursor replay (`django.core.signing`, khóa `SECRET_KEY`).
UNITY_CURSOR_SALT = "mis.unity-replay"


def _sign_unity_cursor(payload: list[object]) -> str:
    return signing.Signer(salt=UNITY_CURSOR_SALT).sign_object(payload)


def _read_unity_cursor(cursor: str) -> unity_rules.ReplayCursor | None:
    """Cursor đã kiểm chữ ký; chữ ký sai, nội dung bị sửa hay sai dạng thì None."""
    try:
        payload = signing.Signer(salt=UNITY_CURSOR_SALT).unsign_object(cursor)
    except signing.BadSignature, ValueError, TypeError:
        return None
    return unity_rules.cursor_from_payload(payload)


def _invalid_unity_cursor() -> DomainError:
    return DomainError(
        ErrorCode.VALIDATION_ERROR,
        fields={unity_rules.FIELD_CURSOR: [INVALID_CURSOR]},
    )


def unity_replay(
    start: datetime,
    end: datetime,
    *,
    cursor: str | None = None,
    limit: int = UNITY_DEFAULT_LIMIT,
) -> UnityReplayPage:
    """Một trang replay của khoảng `[start, end)` cho Unity, trong một snapshot.

    Mốc cắt `cut(T)` = `id` lớn nhất của OperationEvent (mọi loại) có `occurred_at < T`
    (`audit.services.event_cut`; không có thì 0). Gộp theo `id` (AD-10), không theo
    `occurred_at`:
    - ảnh chụp (chỉ trang đầu): tồn bãi gộp từ sự kiện vị trí có `id ≤ cut(start)`,
      kèm kích thước mọi block;
    - sự kiện: mọi OperationEvent có `cut(start) < id ≤ cut(end)` (kể cả GATE_IN,
      GATE_OUT, UNDO và sự kiện đã bị bù), `id` tăng dần, keyset; hai mốc cắt tính ở
      trang đầu và mang trong cursor (ký bằng `django.core.signing`, nên cursor giả
      không nâng được mốc cắt).
    Gộp ảnh chụp với các sự kiện vị trí theo `id` ra đúng tồn bãi tại `end`.

    Chỉ phục vụ khoảng đã ổn định (`end ≤ common.settle.settled_until()`): mọi sự kiện
    mang `occurred_at < end` đã commit và sổ chỉ ghi thêm, nên gọi lại luôn ra cùng kết
    quả. Số câu SQL mỗi trang không đổi theo số sự kiện.

    Lỗi: khoảng sai (thiếu múi giờ, `start ≥ end`, dài quá
    `MIS_UNITY_REPLAY_MAX_SPAN_DAYS`, `end` chưa ổn định): 422 `VALIDATION_ERROR` ở
    `start`/`end`; cursor sai hoặc của khoảng khác: 422 ở `cursor`; đang nạp lịch sử
    giả lập (`_history_loading`): 409 `CONFLICT_RETRY`. Chỉ đọc."""
    if not 1 <= limit <= UNITY_MAX_LIMIT:
        msg = f"limit phải trong 1..{UNITY_MAX_LIMIT}, nhận {limit}."
        raise ValueError(msg)
    problems = unity_rules.replay_problems(
        start,
        end,
        settled_until=settle.settled_until(),
        settle_seconds=settings.MIS_SETTLE_WINDOW_SECONDS,
        max_span=timedelta(days=settings.MIS_UNITY_REPLAY_MAX_SPAN_DAYS),
    )
    if problems:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    decoded = None
    if cursor is not None:
        decoded = _read_unity_cursor(cursor)
        if decoded is None or not decoded.matches(start, end):
            raise _invalid_unity_cursor()
    with _snapshot():
        if _history_loading():
            raise DomainError(ErrorCode.CONFLICT_RETRY, message=HISTORY_LOADING_ERROR)
        snapshot = None
        if decoded is None:
            cut_from = audit_services.event_cut(start)
            cut_to = audit_services.event_cut(end)
            after_id = cut_from
            snapshot = _unity_snapshot(start, cut_from)
        else:
            cut_from, cut_to, after_id = (
                decoded.cut_from,
                decoded.cut_to,
                decoded.after_id,
            )
        rows = audit_services.replay_events(
            after_id=after_id,
            until_id=cut_to,
            limit=limit + 1,
        )
        page = rows[:limit]
        codes = operations_services.order_codes(
            event.order_id for event in page if event.order_id is not None
        )
        equipment = catalog_services.equipment_by_ids(
            event.equipment_id for event in page if event.equipment_id is not None
        )
    items = [
        UnityEvent(
            event_id=event.id,
            kind=event.kind,
            cause=event.cause,
            occurred_at=event.occurred_at,
            container_id=event.container_id,
            container_number=event.container_number,
            src_slot=event.src,
            dst_slot=event.dst,
            order_code=None if event.order_id is None else codes.get(event.order_id),
            order_kind=_enum_or_none(OrderKind, event.order_kind),
            equipment_code=None
            if event.equipment_id is None or event.equipment_id not in equipment
            else equipment[event.equipment_id].code,
            suggestion_source=_enum_or_none(TargetSource, event.suggestion_source),
            fallback_version=event.fallback_version,
            reverses_id=event.reverses_id,
            exit_via=event.exit_via,
            simulated=event.simulated,
        )
        for event in page
    ]
    next_cursor = None
    if len(rows) > limit:
        next_cursor = _sign_unity_cursor(
            unity_rules.cursor_payload(
                start,
                end,
                cut_from=cut_from,
                cut_to=cut_to,
                after_id=page[-1].id,
            ),
        )
    return UnityReplayPage(snapshot=snapshot, items=items, next_cursor=next_cursor)
