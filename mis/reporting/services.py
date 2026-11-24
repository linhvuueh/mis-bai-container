"""Lớp services của `reporting` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

`reporting` chỉ đọc và gộp dữ liệu của nhiều module, qua hàm truy vấn công khai của
module chủ (AD-4), không đọc ORM của module khác:
- `get_me`: người dùng đang đăng nhập (`identity`, ma trận quyền của `common`);
- `get_yard_overview` (story 2.7): tổng quan bãi cho màn D1 (`catalog`, `yard`,
  `containers`);
- `get_yard_block`, `get_yard_bay` (story 2.8): dải bay và mặt cắt một bay cho màn D2
  (`catalog`, `yard`, `containers`, `audit`).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import connection
from django.db import transaction
from django.utils import timezone

from mis.audit import services as audit_services
from mis.audit.rules.events import EventSlot
from mis.catalog import services as catalog_services
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.permissions import permissions_for
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.identity import services as identity_services
from mis.reporting.rules import overview as overview_rules
from mis.yard import services as yard_services
from mis.yard.rules.hc import ClaimKind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from datetime import datetime

    from mis.catalog.rules.layout import BlockDirection
    from mis.catalog.rules.layout import SpecialZone
    from mis.common.roles import Role
    from mis.containers.rules.facts import CargoKind
    from mis.identity.models import User


@dataclass(frozen=True, slots=True)
class Me:
    """Người dùng đang đăng nhập, cho GET /api/me (AD-15, AD-18).

    `reporting` gộp dữ liệu của nhiều module; hiện có phần của `identity` và
    `permissions` sinh từ ma trận quyền của `common`. Story 1.7 thêm doanh nghiệp;
    Epic 4, 5 thêm phân công ca và làn đang chọn.
    """

    username: str
    display_name: str
    role: Role
    role_label: str
    must_change_password: bool
    # operation_id (sắp xếp) vai trò được gọi, không gồm API công khai.
    permissions: list[str]


def get_me(user: User) -> Me:
    """Chỉ đọc, qua hàm truy vấn công khai của `identity` (AD-4)."""
    account = identity_services.account_summary(user)
    return Me(
        username=account.username,
        display_name=account.display_name,
        role=account.role,
        role_label=account.role.label,
        must_change_password=account.must_change_password,
        permissions=permissions_for(account.role),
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
        generated_at=timezone.now(),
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
    - `position`: sự kiện PLACE/MOVE gần nhất tới đúng ô này, chỉ có ở OCCUPIED.
    """

    slot: Slot
    kind: ClaimKind
    holder_order_id: int | None
    container: containers_services.PanelFacts | None
    position: audit_services.PositionEvent | None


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
        generated_at=timezone.now(),
    )


def get_yard_bay(code: str, bay: int) -> YardBay:
    """Mặt cắt một bay cho GET /api/yard/blocks/{code}/bays/{bay}: mọi claim của bay,
    sắp theo row rồi tier, kèm dữ kiện và điều kiện xếp/giao của lượt container
    (`containers.services.panel_facts`) và nguồn vị trí của container đang nằm
    (`audit.services.last_position_events`). Block cũng có lấp đầy như dải bay.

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
    cells = []
    for claim in claims:
        slot = slots[claim.row, claim.tier]
        is_occupied = claim.kind == ClaimKind.OCCUPIED
        cells.append(
            BayCell(
                slot=slot,
                kind=claim.kind,
                holder_order_id=None if is_occupied else claim.holder_order_id,
                container=facts.get(claim.container_id),
                position=positions.get(
                    (claim.container_id, EventSlot(found.id, slot)),
                )
                if is_occupied
                else None,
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
        generated_at=timezone.now(),
    )
