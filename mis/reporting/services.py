"""Lớp services của `reporting` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

`reporting` chỉ đọc và gộp dữ liệu của nhiều module, qua hàm truy vấn công khai của
module chủ (AD-4), không đọc ORM của module khác:
- `get_me`: người dùng đang đăng nhập (`identity`, ma trận quyền của `common`);
- `get_yard_overview` (story 2.7): tổng quan bãi cho màn D1 (`catalog`, `yard`,
  `containers`).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import connection
from django.db import transaction
from django.utils import timezone

from mis.catalog import services as catalog_services
from mis.common.permissions import permissions_for
from mis.containers import services as containers_services
from mis.identity import services as identity_services
from mis.reporting.rules import overview as overview_rules
from mis.yard import services as yard_services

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
