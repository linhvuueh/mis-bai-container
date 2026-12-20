"""Lớp services của `catalog` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Block (story 2.1):
- Đọc: `list_blocks`, `get_block`, `find_block_id`, `has_blocks`, `block_snapshots`
  (không cần transaction).
- Đánh dấu mã đã dùng (story 2.5): `mark_block_code_used`, chỉ `yard.services` gọi khi
  đặt hay dời container vào block.
- Ghi nhóm trường bố cục: chỉ `yard.services` gọi (AD-4, AD-7), trong transaction của
  `@entrypoint` bên `yard`:
  - sửa bố cục: `yard` lấy khóa advisory `(BLOCK, id)` trước, rồi gọi
    `lock_block_row` và `write_block_layout_core`;
  - nạp mặc định: `create_blocks_core` tạo dòng mới trước, `yard` lấy khóa
    `(BLOCK, id)` sau (id chỉ có sau khi tạo; ngoại lệ ghi ở `common/locks.py`).
  Mỗi lần ghi có nhật ký kiểm toán (`BLOCK_CREATE`, `BLOCK_UPDATE`).
- File cấu hình mặc định: `default_blocks()`.

Thiết bị và nhóm trường "RTG phụ trách" của Block (story 2.2):
- Đọc: `list_equipment` (`GET /api/equipment`, mount ở router `operations` vì cùng
  đường dẫn với lệnh thêm), `get_equipment`, `equipment_by_ids` (story 4.1),
  `find_equipment_id`, `equipment_code_taken`, `list_block_rtgs` (không cần
  transaction). `share_block_rtgs` (story 4.2 phần B, hàm lõi): RTG phụ trách và trạng
  thái của RTG cho các block, khóa dòng Equipment `FOR SHARE` (chọn RTG lúc phát hành).
- Ghi: chỉ `operations.services` gọi (AD-4), trong transaction của `@entrypoint` bên
  `operations`, sau khi đã khóa và kiểm:
  - thêm: `create_equipment_core`;
  - sửa mã, đổi trạng thái: `lock_equipment_rows` rồi `write_equipment_code_core`,
    `write_equipment_status_core`;
  - gán block: `operations` lấy khóa `(RTG_ASSIGNMENT, 0)` trước, rồi
    `lock_equipment_rows`, `lock_block_rtg_rows` (Equipment trước Block, mỗi loại theo
    id tăng; `common/locks.py`), rồi `write_rtg_assignment_core`.
  Mỗi lần ghi có nhật ký kiểm toán (`EQUIPMENT_CREATE`, `EQUIPMENT_UPDATE`,
  `EQUIPMENT_STATUS`, `EQUIPMENT_BLOCKS`).

Tàu/chuyến (story 2.3):
- Đọc: `list_vessel_visits` (`GET /api/vessel-visits`, mount ở router `operations` vì
  cùng đường dẫn với lệnh thêm), `get_vessel_visit`, `vessel_visit_taken` (không cần
  transaction).
- Ghi: chỉ `operations.services` gọi (AD-4), trong transaction của `@entrypoint` bên
  `operations`, sau khi đã khóa và kiểm:
  - thêm: `create_vessel_visit_core`;
  - sửa: `lock_vessel_visit_row` rồi `write_vessel_visit_core`.
  Mỗi lần ghi có nhật ký kiểm toán (`VESSEL_VISIT_CREATE`, `VESSEL_VISIT_UPDATE`).

Làn cổng (story 5.1 phần A):
- Đọc: `find_lane` (theo mã), `list_lanes` (IN trước OUT, mỗi chiều theo số), không
  cần transaction. `gate.services` đọc làn GATE chọn.
- Ghi: v1 không có API sửa làn. `create_lanes_core` (hàm lõi, `require_transaction`)
  tạo làn còn thiếu, bỏ qua làn đã có, mỗi làn mới một nhật ký `LANE_CREATE`; phần
  dữ liệu mẫu `catalog.seed.DEMO_LANES` gọi trong transaction của `seed_demo`; lệnh
  `seed_lanes` gọi vỏ `@entrypoint` `ensure_standard_lanes`, tác nhân SYSTEM.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError
from django.db import connection
from django.db import transaction

from mis.audit import services as audit_services
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.models import Lane
from mis.catalog.models import VesselVisit
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import lane as lane_rules
from mis.catalog.rules import layout as layout_rules
from mis.catalog.rules import vessel_visit as visit_rules
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import MAX_LIMIT

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Sequence
    from datetime import datetime

    from mis.common.actors import Actor

# Nhật ký kiểm toán của block (AD-10): `object_type` là Block, `object_code` là mã
# block. `BLOCK_CREATE` có `after` là mọi trường bố cục; `BLOCK_UPDATE` có trước/sau là
# các khóa đã đổi.
AUDIT_OBJECT_BLOCK = "Block"
ACTION_BLOCK_CREATE = "BLOCK_CREATE"
ACTION_BLOCK_UPDATE = "BLOCK_UPDATE"

# File cấu hình bãi mặc định (nguồn ghi ở docstring của `default_blocks`).
DEFAULT_BLOCKS_FILE = Path(__file__).resolve().parent / "default_blocks.json"

# Nhật ký kiểm toán của thiết bị (AD-10): `object_type` là Equipment, `object_code` là
# mã thiết bị lúc ghi (mã mới khi sửa mã).
AUDIT_OBJECT_EQUIPMENT = "Equipment"
ACTION_EQUIPMENT_CREATE = "EQUIPMENT_CREATE"
ACTION_EQUIPMENT_UPDATE = "EQUIPMENT_UPDATE"
ACTION_EQUIPMENT_STATUS = "EQUIPMENT_STATUS"
ACTION_EQUIPMENT_BLOCKS = "EQUIPMENT_BLOCKS"

# SQLSTATE unique_violation: hai lần nạp mặc định đồng thời cùng qua bước "chưa có
# block" thì lần ghi sau gặp ràng buộc duy nhất của mã block; hai lần thêm hay sửa mã
# thiết bị đồng thời cùng qua bước kiểm trùng thì lần ghi sau gặp ràng buộc duy nhất
# của mã thiết bị.
UNIQUE_VIOLATION = "23505"
CODE_UNIQUE_CONSTRAINT = "catalog_block_code_unique"
EQUIPMENT_CODE_UNIQUE_CONSTRAINT = "catalog_equipment_code_unique"
VESSEL_VISIT_UNIQUE_CONSTRAINT = "catalog_vesselvisit_vessel_voyage_unique"

# Nhật ký kiểm toán của chuyến (AD-10): `object_type` là VesselVisit, `object_code` là
# `TÊN TÀU / SỐ CHUYẾN` lúc ghi (cặp mới khi sửa tên tàu hay số chuyến).
AUDIT_OBJECT_VESSEL_VISIT = "VesselVisit"
ACTION_VESSEL_VISIT_CREATE = "VESSEL_VISIT_CREATE"
ACTION_VESSEL_VISIT_UPDATE = "VESSEL_VISIT_UPDATE"
# Hủy chuyến (story 6.6): `operations` ghi nhật ký (kèm lý do, số kế hoạch/lệnh/lượt);
# `mark_vessel_visit_cancelled_core` chỉ đặt cờ.
ACTION_VESSEL_VISIT_CANCEL = "VESSEL_VISIT_CANCEL"

# Nhật ký kiểm toán của làn cổng (AD-10): `object_type` là Lane, `object_code` là mã
# làn; `after` là mã và chiều.
AUDIT_OBJECT_LANE = "Lane"
ACTION_LANE_CREATE = "LANE_CREATE"
LANE_CODE_UNIQUE_CONSTRAINT = "catalog_lane_code_unique"


@dataclass(frozen=True, slots=True)
class BlockView:
    """Một block cho API (`GET /api/blocks` và phản hồi của các lệnh ghi)."""

    code: str
    rows: int
    bays: int
    tiers: int
    tier_limit: int
    direction: layout_rules.BlockDirection
    special_zone: layout_rules.SpecialZone
    reefer_plugs: int
    layout_version: int
    # Mã block đã được dùng: đã từng có container đặt hay dời vào block (cột
    # `code_used`, story 2.5). Mã không bao giờ sửa được qua API; cờ chỉ cho biết mã
    # đã được dùng.
    is_code_locked: bool


@dataclass(frozen=True, slots=True)
class BlockList:
    items: list[BlockView]
    count: int


@dataclass(frozen=True, slots=True)
class BlockSnapshot:
    """Bố cục và cờ "mã đã dùng" của một block, cho `yard.services` dựng bãi dự kiến
    (đọc sau khóa advisory `(BLOCK, id)`, nên bố cục không đổi tới hết transaction)."""

    id: int
    code: str
    layout: layout_rules.BlockLayout
    code_used: bool


@dataclass(frozen=True, slots=True)
class LockedBlock:
    """Một block đã khóa dòng (`select_for_update`) trong transaction hiện tại."""

    id: int
    code: str
    layout: layout_rules.BlockLayout
    layout_version: int


def _layout(block: Block) -> layout_rules.BlockLayout:
    return layout_rules.BlockLayout(
        rows=block.rows,
        bays=block.bays,
        tiers=block.tiers,
        tier_limit=block.tier_limit,
        direction=layout_rules.BlockDirection(block.direction),
        special_zone=layout_rules.SpecialZone(block.special_zone),
        reefer_plugs=block.reefer_plugs,
    )


def _view(block: Block) -> BlockView:
    layout = _layout(block)
    return BlockView(
        code=block.code,
        rows=layout.rows,
        bays=layout.bays,
        tiers=layout.tiers,
        tier_limit=layout.tier_limit,
        direction=layout.direction,
        special_zone=layout.special_zone,
        reefer_plugs=layout.reefer_plugs,
        layout_version=block.layout_version,
        is_code_locked=block.code_used,
    )


def list_blocks() -> BlockList:
    """Mọi block, sắp theo vị trí trên sơ đồ: F1…F12 rồi H1…H12. Chỉ đọc."""
    blocks = sorted(
        Block.objects.all(),
        key=lambda block: layout_rules.block_position(block.code),
    )
    return BlockList(items=[_view(block) for block in blocks], count=len(blocks))


def get_block(block_id: int) -> BlockView:
    """Một block theo id; không có thì DomainError 404 `NOT_FOUND`. Chỉ đọc."""
    block = Block.objects.filter(pk=block_id).first()
    if block is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _view(block)


def find_block_id(code: str) -> int | None:
    """Id của block mang mã `code` (đúng chữ hoa); None nếu không có. Chỉ đọc.

    Mã ngoài 24 mã thì None ngay, không truy vấn (chuỗi có ký tự NUL không tới CSDL).
    """
    if not layout_rules.is_block_code(code):
        return None
    return Block.objects.filter(code=code).values_list("pk", flat=True).first()


def has_blocks() -> bool:
    """Bãi đã có ít nhất một block. Chỉ đọc."""
    return Block.objects.exists()


def block_snapshots(block_ids: Iterable[int] | None) -> dict[int, BlockSnapshot]:
    """Bố cục và cờ `code_used` của các block theo id (id không có thì bỏ qua; None là
    mọi block). Chỉ đọc; `yard.services` gọi sau khi đã lấy khóa `(BLOCK, id)` của các
    block đó, hoặc để đọc bãi dự kiến không khóa (`yard.services.projected_yard`)."""
    blocks = Block.objects.all()
    if block_ids is not None:
        blocks = blocks.filter(pk__in=list(block_ids))
    return {
        block.pk: BlockSnapshot(
            id=block.pk,
            code=block.code,
            layout=_layout(block),
            code_used=block.code_used,
        )
        for block in blocks
    }


def mark_block_code_used(block_id: int) -> None:
    """Đánh dấu mã block đã được dùng (`code_used`, `is_code_locked` của API); đã đánh
    dấu thì không ghi gì. Không tắt lại được.

    Chỉ `yard.services` gọi (`place`/`move`), trong transaction của nó, sau khóa
    `(BLOCK, id)` và khóa dòng Container: câu UPDATE khóa dòng Block, đúng bước 4 của
    thứ tự khóa (`common/locks.py`). Không ghi nhật ký: cờ là hệ quả của thao tác vị
    trí, đã có OperationEvent.
    """
    require_transaction()
    Block.objects.filter(pk=block_id, code_used=False).update(code_used=True)


def default_blocks() -> list[layout_rules.DefaultBlock]:
    """24 block của file cấu hình mặc định (`catalog/default_blocks.json`), sắp theo
    vị trí.

    Nội dung file và nguồn:
    - 24 block F1-F12, H1-H12, mỗi block 6 row x 38 bay x 4 tier (21.888 ô cả bãi):
      PRD FR-02 ("cấu hình mặc định 24 block F1-F12, H1-H12, kích thước 6 x 38 x 4")
      và mục "Bãi" của bối cảnh Epic 2. Giới hạn tier 4 (bằng số tier). 38 bay khớp
      38 vị trí 20 ft mỗi block của TCTT và mô hình Unity (trước 19/12/2026 là 75 bay).
    - Hướng hàng và khu đặc biệt: bảng mặc định của Epic 2 `[GIẢ ĐỊNH, sửa được ở
      D9]`: F1-F6, H1-H6 Xuất; F7-F9, H7-H9 Nhập; F11-F12 Rỗng; F10 Xuất + DG; H10
      Nhập + DG; H11 Xuất + Reefer; H12 Nhập + Reefer (PRD FR-02: khu reefer mặc định
      H11-H12 `[GIẢ ĐỊNH]`).
    - Số ổ cắm reefer: H11 = 150, H12 = 150 `[GIẢ ĐỊNH, story 2.1]`; block khác 0.

    File được kiểm bằng cùng luật bố cục (`layout_rules.check_default_blocks`) mỗi lần
    đọc, và bằng test `catalog/tests/test_default_blocks.py`. File hỏng (JSON sai,
    thiếu block, giá trị sai luật) là lỗi cấu hình: ImproperlyConfigured nêu từng chỗ
    sai.
    """
    try:
        data = json.loads(DEFAULT_BLOCKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        msg = (
            f"Không đọc được file cấu hình bãi mặc định {DEFAULT_BLOCKS_FILE}: {error}"
        )
        raise ImproperlyConfigured(msg) from error
    blocks, problems = layout_rules.check_default_blocks(data)
    if problems:
        msg = (
            f"File cấu hình bãi mặc định {DEFAULT_BLOCKS_FILE} sai luật bố cục: "
            + " ".join(problems)
        )
        raise ImproperlyConfigured(msg)
    return blocks


def _violates_unique(error: IntegrityError, constraint: str) -> bool:
    """Lỗi CSDL là vi phạm ràng buộc duy nhất mang tên `constraint`."""
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == constraint


def create_blocks_core(
    actor: Actor,
    blocks: Sequence[layout_rules.DefaultBlock],
) -> list[int]:
    """Tạo các block (dữ liệu đã qua luật bố cục), mỗi block một nhật ký `BLOCK_CREATE`
    (`after` là mọi trường bố cục). Trả id các block vừa tạo, theo thứ tự `blocks`.

    Chỉ `yard.services` gọi, trong transaction của nó. Mã đã có (thường do một lần nạp
    khác chạy đồng thời vừa commit) thì 409 `INVALID_TRANSITION` "Bãi đã có block…" và
    không tạo gì.
    """
    require_transaction()
    rows = [
        Block(
            code=block.code,
            rows=block.layout.rows,
            bays=block.layout.bays,
            tiers=block.layout.tiers,
            tier_limit=block.layout.tier_limit,
            direction=block.layout.direction.value,
            special_zone=block.layout.special_zone.value,
            reefer_plugs=block.layout.reefer_plugs,
        )
        for block in blocks
    ]
    try:
        with transaction.atomic():
            created = Block.objects.bulk_create(rows)
    except IntegrityError as error:
        if not _violates_unique(error, CODE_UNIQUE_CONSTRAINT):
            raise
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=layout_rules.LOAD_DEFAULTS_HAS_BLOCKS,
        ) from error
    for row, block in zip(created, blocks, strict=True):
        audit_services.record(
            actor,
            action=ACTION_BLOCK_CREATE,
            object_type=AUDIT_OBJECT_BLOCK,
            object_id=row.pk,
            object_code=row.code,
            after=layout_rules.layout_audit(block.layout),
        )
    return [row.pk for row in created]


def lock_block_row(block_id: int) -> LockedBlock | None:
    """Khóa dòng block (`select_for_update`) rồi trả bố cục và version hiện tại; None
    nếu không có. Chỉ `yard.services` gọi, sau khóa advisory `(BLOCK, id)` (thứ tự khóa
    ở `common/locks.py`)."""
    require_transaction()
    block = Block.objects.select_for_update(of=("self",)).filter(pk=block_id).first()
    if block is None:
        return None
    return LockedBlock(
        id=block.pk,
        code=block.code,
        layout=_layout(block),
        layout_version=block.layout_version,
    )


def write_block_layout_core(
    actor: Actor,
    block: LockedBlock,
    layout: layout_rules.BlockLayout,
) -> None:
    """Ghi bố cục mới (đã qua luật) của một block đã khóa bằng `lock_block_row`:
    `layout_version` + 1 và nhật ký `BLOCK_UPDATE` chỉ với các khóa đã đổi.

    Chỉ `yard.services` gọi, sau khi đã kiểm version, luật và claim. Bố cục không đổi
    thì không ghi gì (version giữ nguyên, không nhật ký). Dòng đã đổi version so với
    lúc khóa (gọi sai thứ tự) thì 409 `STALE_VERSION`.
    """
    require_transaction()
    if layout == block.layout:
        return
    updated = Block.objects.filter(
        pk=block.id,
        layout_version=block.layout_version,
    ).update(
        rows=layout.rows,
        bays=layout.bays,
        tiers=layout.tiers,
        tier_limit=layout.tier_limit,
        direction=layout.direction.value,
        special_zone=layout.special_zone.value,
        reefer_plugs=layout.reefer_plugs,
        layout_version=block.layout_version + 1,
    )
    if updated != 1:
        raise DomainError(ErrorCode.STALE_VERSION)
    before, after = layout_rules.update_audit(block.layout, layout)
    audit_services.record(
        actor,
        action=ACTION_BLOCK_UPDATE,
        object_type=AUDIT_OBJECT_BLOCK,
        object_id=block.id,
        object_code=block.code,
        before=before,
        after=after,
    )


# ---------------------------------------------------------------------------
# Thiết bị và RTG phụ trách block (FR-03; story 2.2).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EquipmentView:
    """Một thiết bị cho API (`GET /api/equipment` và phản hồi của các lệnh ghi)."""

    id: int
    code: str
    type: equipment_rules.EquipmentType
    status: equipment_rules.EquipmentStatus
    version: int
    # Mã các block RTG này phụ trách, theo vị trí F1…F12, H1…H12; STS luôn rỗng.
    blocks: list[str]


@dataclass(frozen=True, slots=True)
class EquipmentList:
    items: list[EquipmentView]
    count: int


@dataclass(frozen=True, slots=True)
class LockedEquipment:
    """Một thiết bị đã khóa dòng (`select_for_update`) trong transaction hiện tại."""

    id: int
    code: str
    type: equipment_rules.EquipmentType
    status: equipment_rules.EquipmentStatus
    version: int


@dataclass(frozen=True, slots=True)
class BlockRtg:
    """Nhóm trường "RTG phụ trách" của một block (`rtg_id` None là chưa có RTG)."""

    id: int
    code: str
    rtg_id: int | None
    rtg_version: int


@dataclass(frozen=True, slots=True)
class BlockRtgMove:
    """Một block đã khóa (`lock_block_rtg_rows`) đổi sang RTG `rtg_id` (None là không
    còn RTG)."""

    block: BlockRtg
    rtg_id: int | None


@dataclass(frozen=True, slots=True)
class RtgBlocksChange:
    """Một RTG đã khóa (`lock_equipment_rows`) đổi tập block phụ trách; `before`,
    `after` theo vị trí."""

    rtg: LockedEquipment
    before: tuple[str, ...]
    after: tuple[str, ...]


def _blocks_by_rtg(rtg_ids: Iterable[int] | None = None) -> dict[int, list[str]]:
    """Mã các block mỗi RTG phụ trách, theo vị trí (chỉ RTG có block)."""
    blocks = Block.objects.filter(rtg__isnull=False)
    if rtg_ids is not None:
        blocks = blocks.filter(rtg_id__in=list(rtg_ids))
    codes: dict[int, list[str]] = {}
    for code, rtg_id in blocks.values_list("code", "rtg_id"):
        codes.setdefault(rtg_id, []).append(code)
    return {
        rtg_id: list(equipment_rules.sorted_blocks(block_codes))
        for rtg_id, block_codes in codes.items()
    }


def _equipment_view(equipment: Equipment, blocks: list[str]) -> EquipmentView:
    return EquipmentView(
        id=equipment.pk,
        code=equipment.code,
        type=equipment_rules.EquipmentType(equipment.type),
        status=equipment_rules.EquipmentStatus(equipment.status),
        version=equipment.version,
        blocks=blocks,
    )


def list_equipment() -> EquipmentList:
    """Mọi thiết bị: STS trước RTG, trong mỗi loại theo mã; mỗi mục kèm mã các block
    phụ trách theo vị trí (STS rỗng). Chỉ đọc.

    Đọc Equipment trước, chủ block sau (hai câu lệnh, READ COMMITTED). Một lần gán
    commit giữa hai câu thì client thấy `version` cũ kèm tập block mới: lần gán sau gửi
    version cũ nên nhận 409 `STALE_VERSION`. Đọc ngược thứ tự thì client có thể thấy
    `version` mới kèm tập block cũ, và lần gán sau dựa trên tập cũ đó ghi đè im lặng.
    """
    equipment = sorted(
        Equipment.objects.all(),
        key=lambda row: equipment_rules.list_order(
            equipment_rules.EquipmentType(row.type),
            row.code,
        ),
    )
    blocks = _blocks_by_rtg()
    items = [_equipment_view(row, blocks.get(row.pk, [])) for row in equipment]
    return EquipmentList(items=items, count=len(items))


def get_equipment(equipment_id: int) -> EquipmentView:
    """Một thiết bị theo id; không có thì DomainError 404 `NOT_FOUND`. Chỉ đọc."""
    equipment = Equipment.objects.filter(pk=equipment_id).first()
    if equipment is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    blocks = _blocks_by_rtg([equipment.pk]).get(equipment.pk, [])
    return _equipment_view(equipment, blocks)


def equipment_by_ids(equipment_ids: Iterable[int]) -> dict[int, EquipmentView]:
    """Các thiết bị theo id (kèm block phụ trách, như `get_equipment`); id không có thì
    không có trong kết quả. Chỉ đọc; `operations` dùng cho danh sách phân công ca
    (story 4.1)."""
    rows = list(Equipment.objects.filter(pk__in=set(equipment_ids)))
    if not rows:
        return {}
    blocks = _blocks_by_rtg(row.pk for row in rows)
    return {row.pk: _equipment_view(row, blocks.get(row.pk, [])) for row in rows}


def find_equipment_id(code: str) -> int | None:
    """Id của thiết bị mang mã `code`, không phân biệt hoa thường, bỏ khoảng trắng
    đầu/cuối (`equipment_rules.clean_code`); None nếu không có. Chỉ đọc.

    Mã sai định dạng thì None ngay, không truy vấn (chuỗi có ký tự NUL không tới CSDL).
    """
    code = equipment_rules.clean_code(code)
    if not equipment_rules.is_code(code):
        return None
    return Equipment.objects.filter(code=code).values_list("pk", flat=True).first()


def equipment_code_taken(code: str, *, except_id: int | None = None) -> bool:
    """Đã có thiết bị (khác `except_id`) mang mã `code` (đã qua `clean_code`, nên so
    đúng chữ hoa là không phân biệt hoa thường). Chỉ đọc."""
    equipment = Equipment.objects.filter(code=code)
    if except_id is not None:
        equipment = equipment.exclude(pk=except_id)
    return equipment.exists()


def list_block_rtgs() -> list[BlockRtg]:
    """RTG phụ trách của mọi block, theo id. Chỉ đọc; `operations.services` đọc sau khóa
    `(RTG_ASSIGNMENT, 0)`, khi không lần gán nào khác đổi được nhóm trường này."""
    rows = Block.objects.order_by("pk").values_list(
        "pk",
        "code",
        "rtg_id",
        "rtg_version",
    )
    return [
        BlockRtg(id=pk, code=code, rtg_id=rtg_id, rtg_version=rtg_version)
        for pk, code, rtg_id, rtg_version in rows
    ]


# Số lần đọc lại RTG phụ trách khi block vừa đổi RTG giữa lúc đọc và lúc khóa.
RTG_SHARE_ATTEMPTS = 3


def _rtg_of_blocks(block_ids: list[int]) -> dict[int, int | None]:
    return dict(Block.objects.filter(pk__in=block_ids).values_list("pk", "rtg_id"))


def _share_equipment(
    equipment_ids: set[int],
) -> dict[int, equipment_rules.EquipmentStatus]:
    """Khóa `FOR SHARE` các dòng Equipment theo id tăng (SQL thô: ORM không có
    `FOR SHARE`), trả trạng thái theo id."""
    if not equipment_ids:
        return {}
    table = connection.ops.quote_name(Equipment._meta.db_table)  # noqa: SLF001
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id, status FROM {table} WHERE id = ANY(%s) "  # noqa: S608
            "ORDER BY id FOR SHARE",
            [sorted(equipment_ids)],
        )
        rows = cursor.fetchall()
    return {pk: equipment_rules.EquipmentStatus(status) for pk, status in rows}


def share_equipment_rows(equipment_ids: Iterable[int]) -> dict[int, LockedEquipment]:
    """Khóa `FOR SHARE` các dòng Equipment theo id tăng (bước khóa dòng `catalog` ở
    `common/locks.py`, sau khóa WorkOrder; SQL thô vì ORM không có `FOR SHARE`), rồi trả
    mã, loại, trạng thái theo id. Id không có thì không có trong kết quả. Hàm lõi:
    `operations` chuyển RTG của lệnh (story 4.8). Không ghi gì."""
    require_transaction()
    ids = sorted(set(equipment_ids))
    if not ids:
        return {}
    table = connection.ops.quote_name(Equipment._meta.db_table)  # noqa: SLF001
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id, code, type, status, version FROM {table} "  # noqa: S608
            "WHERE id = ANY(%s) ORDER BY id FOR SHARE",
            [ids],
        )
        rows = cursor.fetchall()
    return {
        pk: LockedEquipment(
            id=pk,
            code=code,
            type=equipment_rules.EquipmentType(kind),
            status=equipment_rules.EquipmentStatus(status),
            version=version,
        )
        for pk, code, kind, status, version in rows
    }


def share_block_rtgs(
    block_ids: Iterable[int],
) -> dict[int, tuple[int | None, equipment_rules.EquipmentStatus | None]]:
    """RTG phụ trách và trạng thái của RTG đó cho các block (hàm lõi; `operations`
    chọn RTG lúc phát hành lệnh, `pick_rtg`): block → (id RTG hoặc None, trạng thái
    hoặc None). Block không có thì không có trong kết quả.

    Đọc RTG phụ trách của block, khóa các dòng Equipment đó `FOR SHARE` (id tăng; bước
    khóa dòng `catalog` ở `common/locks.py`, sau khóa Container), rồi đọc lại trong
    khóa: lần đổi trạng thái RTG hay gán block (khóa Equipment `FOR UPDATE`) chờ tới hết
    transaction này. Block vừa chuyển sang RTG chưa khóa thì khóa thêm và đọc lại, tối
    đa `RTG_SHARE_ATTEMPTS` lần, rồi 409 `CONFLICT_RETRY`. Không ghi gì."""
    require_transaction()
    ids = sorted(set(block_ids))
    statuses: dict[int, equipment_rules.EquipmentStatus] = {}
    held: set[int] = set()
    for _attempt in range(RTG_SHARE_ATTEMPTS):
        rtgs = _rtg_of_blocks(ids)
        wanted = {rtg_id for rtg_id in rtgs.values() if rtg_id is not None}
        statuses |= _share_equipment(wanted - held)
        held |= wanted
        rtgs = _rtg_of_blocks(ids)
        if {rtg_id for rtg_id in rtgs.values() if rtg_id is not None} <= held:
            return {
                block_id: (rtg_id, None if rtg_id is None else statuses.get(rtg_id))
                for block_id, rtg_id in rtgs.items()
            }
    raise DomainError(ErrorCode.CONFLICT_RETRY)


def _record_equipment(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    actor: Actor,
    *,
    action: str,
    equipment_id: int,
    code: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_EQUIPMENT,
        object_id=equipment_id,
        object_code=code,
        before=before,
        after=after,
    )


@contextmanager
def _code_taken_as_field_error() -> Iterator[None]:
    """Ghi trong một savepoint; trùng mã thiết bị do yêu cầu đồng thời (đã qua bước
    kiểm trùng) thành DomainError 422 ở `code`, không thành 500."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as error:
        if not _violates_unique(error, EQUIPMENT_CODE_UNIQUE_CONSTRAINT):
            raise
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={equipment_rules.CODE: [equipment_rules.CODE_TAKEN]},
        ) from error


def create_equipment_core(actor: Actor, new: equipment_rules.NewEquipment) -> int:
    """Thêm một thiết bị (mã đã qua luật và bước kiểm trùng): trạng thái ACTIVE,
    `version` 1, nhật ký `EQUIPMENT_CREATE` (`after` là mã, loại, trạng thái). Trả id.

    Chỉ `operations.services` gọi, trong transaction của nó. Mã đã có (thường do một
    lần thêm khác chạy đồng thời vừa commit) thì 422 `VALIDATION_ERROR` ở `code` và
    không tạo gì.
    """
    require_transaction()
    status = equipment_rules.EquipmentStatus.ACTIVE
    with _code_taken_as_field_error():
        equipment = Equipment.objects.create(
            code=new.code,
            type=new.type.value,
            status=status.value,
        )
    _record_equipment(
        actor,
        action=ACTION_EQUIPMENT_CREATE,
        equipment_id=equipment.pk,
        code=equipment.code,
        after=equipment_rules.creation_audit(new, status),
    )
    return equipment.pk


def lock_equipment_rows(equipment_ids: Iterable[int]) -> dict[int, LockedEquipment]:
    """Khóa dòng các thiết bị (`select_for_update`) theo id tăng dần (một câu lệnh
    `ORDER BY id … FOR UPDATE`: PostgreSQL khóa từng dòng theo thứ tự trả về), rồi trả
    trạng thái hiện tại theo id. Id không có thì không có trong kết quả.

    Chỉ `operations.services` gọi; khi gán block, sau khóa `(RTG_ASSIGNMENT, 0)` và
    trước khóa dòng Block (thứ tự khóa ở `common/locks.py`).
    """
    require_transaction()
    rows = (
        Equipment.objects.select_for_update()
        .filter(pk__in=set(equipment_ids))
        .order_by("pk")
    )
    return {
        row.pk: LockedEquipment(
            id=row.pk,
            code=row.code,
            type=equipment_rules.EquipmentType(row.type),
            status=equipment_rules.EquipmentStatus(row.status),
            version=row.version,
        )
        for row in rows
    }


def _bump_equipment(equipment: LockedEquipment, **values: Any) -> None:
    """Ghi `values` và `version` + 1 cho thiết bị đã khóa; dòng đã đổi version so với
    lúc khóa (gọi sai thứ tự) thì 409 `STALE_VERSION`."""
    updated = Equipment.objects.filter(
        pk=equipment.id,
        version=equipment.version,
    ).update(version=equipment.version + 1, **values)
    if updated != 1:
        raise DomainError(ErrorCode.STALE_VERSION)


def write_equipment_code_core(
    actor: Actor,
    equipment: LockedEquipment,
    code: str,
) -> None:
    """Ghi mã mới (đã qua luật và bước kiểm trùng) của một thiết bị đã khóa bằng
    `lock_equipment_rows`: `version` + 1, nhật ký `EQUIPMENT_UPDATE` với mã trước/sau
    (`object_code` là mã mới).

    Chỉ `operations.services` gọi. Mã không đổi thì không ghi gì. Mã đã có (lần thêm
    hay sửa khác chạy đồng thời) thì 422 `VALIDATION_ERROR` ở `code`.
    """
    require_transaction()
    if code == equipment.code:
        return
    with _code_taken_as_field_error():
        _bump_equipment(equipment, code=code)
    before, after = equipment_rules.code_audit(equipment.code, code)
    _record_equipment(
        actor,
        action=ACTION_EQUIPMENT_UPDATE,
        equipment_id=equipment.id,
        code=code,
        before=before,
        after=after,
    )


def write_equipment_status_core(
    actor: Actor,
    equipment: LockedEquipment,
    status: equipment_rules.EquipmentStatus,
) -> None:
    """Ghi trạng thái mới của một thiết bị đã khóa bằng `lock_equipment_rows`:
    `version` + 1, nhật ký `EQUIPMENT_STATUS` với trạng thái trước/sau. Block phụ trách
    giữ nguyên.

    Chỉ `operations.services` gọi, sau khi đã kiểm chuyển trạng thái. Trạng thái không
    đổi thì không ghi gì.
    """
    require_transaction()
    if status == equipment.status:
        return
    _bump_equipment(equipment, status=status.value)
    before, after = equipment_rules.status_audit(equipment.status, status)
    _record_equipment(
        actor,
        action=ACTION_EQUIPMENT_STATUS,
        equipment_id=equipment.id,
        code=equipment.code,
        before=before,
        after=after,
    )


def lock_block_rtg_rows(block_ids: Iterable[int]) -> dict[int, BlockRtg]:
    """Khóa dòng các block (`select_for_update`) theo id tăng dần (một câu lệnh
    `ORDER BY id … FOR UPDATE`), rồi trả nhóm trường "RTG phụ trách" hiện tại theo id.

    Chỉ `operations.services` gọi, sau khóa dòng Equipment (thứ tự khóa ở
    `common/locks.py`).
    """
    require_transaction()
    rows = (
        Block.objects.select_for_update()
        .filter(pk__in=set(block_ids))
        .order_by("pk")
        .only("pk", "code", "rtg_id", "rtg_version")
    )
    return {
        row.pk: BlockRtg(
            id=row.pk,
            code=row.code,
            rtg_id=row.rtg_id,
            rtg_version=row.rtg_version,
        )
        for row in rows
    }


def write_rtg_assignment_core(
    actor: Actor,
    moves: Sequence[BlockRtgMove],
    changes: Sequence[RtgBlocksChange],
) -> None:
    """Ghi một lần gán block đã kiểm:
    - mỗi block đổi RTG: `rtg` mới, `rtg_version` + 1;
    - mỗi RTG đổi tập block (cả RTG mất block): `version` + 1 và một nhật ký
      `EQUIPMENT_BLOCKS` với danh sách block trước/sau, theo thứ tự `changes`.

    Chỉ `operations.services` gọi, sau khóa `(RTG_ASSIGNMENT, 0)`, khóa dòng Equipment
    (`lock_equipment_rows`) rồi khóa dòng Block (`lock_block_rtg_rows`). RTG mới của
    mỗi block phải là một RTG trong `changes` (sai là ValueError, lỗi lập trình: STS
    không bao giờ phụ trách block). Dòng đã đổi version so với lúc khóa thì 409
    `STALE_VERSION`.
    """
    require_transaction()
    rtgs = {change.rtg.id: change.rtg for change in changes}
    not_rtg = any(
        rtg.type is not equipment_rules.EquipmentType.RTG for rtg in rtgs.values()
    )
    unlisted = any(
        move.rtg_id is not None and move.rtg_id not in rtgs for move in moves
    )
    if not_rtg or unlisted:
        msg = "Block chỉ gán được cho RTG đã khóa và có trong danh sách RTG đổi tập."
        raise ValueError(msg)
    for move in moves:
        updated = Block.objects.filter(
            pk=move.block.id,
            rtg_version=move.block.rtg_version,
        ).update(rtg_id=move.rtg_id, rtg_version=move.block.rtg_version + 1)
        if updated != 1:
            raise DomainError(ErrorCode.STALE_VERSION)
    for change in changes:
        _bump_equipment(change.rtg)
        before, after = equipment_rules.blocks_audit(change.before, change.after)
        _record_equipment(
            actor,
            action=ACTION_EQUIPMENT_BLOCKS,
            equipment_id=change.rtg.id,
            code=change.rtg.code,
            before=before,
            after=after,
        )


# ---------------------------------------------------------------------------
# Tàu/chuyến (FR-01; story 2.3).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VesselVisitView:
    """Một chuyến cho API (`GET /api/vessel-visits` và phản hồi của các lệnh ghi).
    Thời điểm UTC."""

    id: int
    vessel_name: str
    voyage_no: str
    line: str
    berth: int
    eta: datetime
    etb: datetime
    etd: datetime
    cutoff: datetime
    version: int
    # Thời điểm hủy chuyến (story 6.6); None là chuyến còn dùng được.
    cancelled_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class VesselVisitPage:
    items: list[VesselVisitView]
    # Tổng số chuyến, không chỉ trang này.
    count: int


@dataclass(frozen=True, slots=True)
class LockedVesselVisit:
    """Một chuyến đã khóa dòng (`select_for_update`) trong transaction hiện tại."""

    id: int
    data: visit_rules.VesselVisitData
    version: int
    # Thời điểm hủy chuyến (story 6.6) đọc dưới khóa; None là chuyến còn dùng được.
    cancelled_at: datetime | None = None


def _visit_data(visit: VesselVisit) -> visit_rules.VesselVisitData:
    return visit_rules.VesselVisitData(
        vessel_name=visit.vessel_name,
        voyage_no=visit.voyage_no,
        line=visit.line,
        berth=visit.berth,
        eta=visit.eta,
        etb=visit.etb,
        etd=visit.etd,
        cutoff=visit.cutoff,
    )


def _visit_view(visit: VesselVisit) -> VesselVisitView:
    return VesselVisitView(
        id=visit.pk,
        vessel_name=visit.vessel_name,
        voyage_no=visit.voyage_no,
        line=visit.line,
        berth=visit.berth,
        eta=visit.eta,
        etb=visit.etb,
        etd=visit.etd,
        cutoff=visit.cutoff,
        version=visit.version,
        cancelled_at=visit.cancelled_at,
    )


def list_vessel_visits(
    *,
    limit: int = MAX_LIMIT,
    offset: int = 0,
    cutoff_after: datetime | None = None,
) -> VesselVisitPage:
    """Mọi chuyến, theo ETA tăng, rồi tên tàu, số chuyến (cặp duy nhất, nên thứ tự
    không đổi giữa các trang); phân trang `limit`/`offset`. Chỉ đọc.

    `cutoff_after` khác None (story 3.1, ô chọn chuyến của K2): chỉ chuyến chưa hủy
    (story 6.6) có cut-off sau thời điểm đó (còn trước cut-off), sắp theo cut-off tăng
    rồi tên tàu, số chuyến; `count` cũng chỉ đếm các chuyến đó. Bên gọi truyền giờ máy
    chủ. Không có `cutoff_after` thì trả cả chuyến đã hủy (D4, import tàu/chuyến).

    `limit` (1..MAX_LIMIT) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng
    là lỗi lập trình.
    """
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        msg = f"limit phải trong 1..{MAX_LIMIT} và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    if cutoff_after is None:
        visits = VesselVisit.objects.order_by("eta", "vessel_name", "voyage_no")
    else:
        visits = VesselVisit.objects.filter(
            cutoff__gt=cutoff_after,
            cancelled_at__isnull=True,
        ).order_by(
            "cutoff",
            "vessel_name",
            "voyage_no",
        )
    return VesselVisitPage(
        items=[_visit_view(visit) for visit in visits[offset : offset + limit]],
        count=visits.count(),
    )


def get_vessel_visit(visit_id: int) -> VesselVisitView:
    """Một chuyến theo id; không có thì DomainError 404 `NOT_FOUND`. Chỉ đọc."""
    visit = VesselVisit.objects.filter(pk=visit_id).first()
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _visit_view(visit)


def vessel_cutoffs(visit_ids: Iterable[int]) -> dict[int, datetime]:
    """Cut-off (UTC) theo id chuyến (id không có thì không có khóa). Một câu SQL
    `values_list`, không có id nào thì không truy vấn. Chỉ đọc; `operations` dùng cho
    hàng đợi tác nghiệp (story 4.4)."""
    ids = sorted(set(visit_ids))
    if not ids:
        return {}
    return dict(
        VesselVisit.objects.filter(pk__in=ids).order_by().values_list("pk", "cutoff"),
    )


def vessel_visit_codes(visit_ids: Iterable[int]) -> dict[int, str]:
    """Mã chuyến cho người đọc (`MSC ANNA / 245N`, `visit_rules.visit_code`) theo id
    chuyến (id không có thì không có khóa). Một câu SQL `values_list`, không có id nào
    thì không truy vấn. Chỉ đọc; `operations` dùng cho kế hoạch tàu (story 6.2)."""
    ids = sorted(set(visit_ids))
    if not ids:
        return {}
    rows = (
        VesselVisit.objects.filter(pk__in=ids)
        .order_by()
        .values_list("pk", "vessel_name", "voyage_no")
    )
    return {pk: visit_rules.visit_code(name, voyage) for pk, name, voyage in rows}


def vessel_visit_taken(
    vessel_name: str,
    voyage_no: str,
    *,
    except_id: int | None = None,
) -> bool:
    """Đã có chuyến (khác `except_id`) mang cặp (tên tàu, số chuyến) này (đã làm sạch,
    nên so đúng chữ hoa là không phân biệt hoa thường). Chỉ đọc."""
    visits = VesselVisit.objects.filter(vessel_name=vessel_name, voyage_no=voyage_no)
    if except_id is not None:
        visits = visits.exclude(pk=except_id)
    return visits.exists()


def find_vessel_visit_id(vessel_name: str, voyage_no: str) -> int | None:
    """Id chuyến mang cặp (tên tàu, số chuyến) này (đã làm sạch: chữ hoa, khoảng trắng
    đã gộp), None nếu chưa có. Import tàu/chuyến (story 2.10) dùng để nhận ra dòng trùng
    chuyến đã có. Chỉ đọc."""
    return (
        VesselVisit.objects.filter(vessel_name=vessel_name, voyage_no=voyage_no)
        .values_list("pk", flat=True)
        .first()
    )


@contextmanager
def _visit_taken_as_field_error() -> Iterator[None]:
    """Ghi trong một savepoint; trùng cặp (tên tàu, số chuyến) do yêu cầu đồng thời
    (đã qua bước kiểm trùng) thành DomainError 422 ở `voyage_no`, không thành 500."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as error:
        if not _violates_unique(error, VESSEL_VISIT_UNIQUE_CONSTRAINT):
            raise
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={visit_rules.VOYAGE_NO: [visit_rules.VISIT_TAKEN]},
        ) from error


def create_vessel_visit_core(actor: Actor, data: visit_rules.VesselVisitData) -> int:
    """Thêm một chuyến (đã qua luật và bước kiểm trùng): `version` 1, nhật ký
    `VESSEL_VISIT_CREATE` (`after` là mọi trường, thời điểm ISO UTC). Trả id.

    Chỉ `operations.services` gọi, trong transaction của nó. Cặp (tên tàu, số chuyến)
    đã có (thường do một lần thêm khác chạy đồng thời vừa commit) thì 422
    `VALIDATION_ERROR` ở `voyage_no` và không tạo gì.
    """
    require_transaction()
    with _visit_taken_as_field_error():
        visit = VesselVisit.objects.create(
            vessel_name=data.vessel_name,
            voyage_no=data.voyage_no,
            line=data.line,
            berth=data.berth,
            eta=data.eta,
            etb=data.etb,
            etd=data.etd,
            cutoff=data.cutoff,
        )
    audit_services.record(
        actor,
        action=ACTION_VESSEL_VISIT_CREATE,
        object_type=AUDIT_OBJECT_VESSEL_VISIT,
        object_id=visit.pk,
        object_code=visit_rules.visit_code(data.vessel_name, data.voyage_no),
        after=visit_rules.creation_audit(data),
    )
    return visit.pk


def lock_vessel_visit_row(visit_id: int) -> LockedVesselVisit | None:
    """Khóa dòng chuyến (`select_for_update`) rồi trả dữ liệu và version hiện tại;
    None nếu không có.

    Chỉ `operations.services` gọi. Thứ tự khóa ở `common/locks.py`: dòng VesselVisit
    thuộc bước khóa dòng `catalog`, sau mọi khóa dòng VesselPlan/WorkOrder (Epic 6).
    """
    require_transaction()
    visit = VesselVisit.objects.select_for_update().filter(pk=visit_id).first()
    if visit is None:
        return None
    return LockedVesselVisit(
        id=visit.pk,
        data=_visit_data(visit),
        version=visit.version,
        cancelled_at=visit.cancelled_at,
    )


def write_vessel_visit_core(
    actor: Actor,
    visit: LockedVesselVisit,
    data: visit_rules.VesselVisitData,
) -> None:
    """Ghi dữ liệu mới (đã qua luật và bước kiểm trùng) của một chuyến đã khóa bằng
    `lock_vessel_visit_row`: `version` + 1, nhật ký `VESSEL_VISIT_UPDATE` với trước/sau
    các khóa đã đổi (`object_code` là cặp mới).

    Chỉ `operations.services` gọi, sau khi đã kiểm version và luật. Không có gì thay đổi
    thì không ghi gì (version giữ nguyên, không nhật ký). Cặp (tên tàu, số chuyến) đã có
    ở chuyến khác (lần thêm hay sửa khác chạy đồng thời) thì 422 `VALIDATION_ERROR` ở
    `voyage_no`. Dòng đã đổi version so với lúc khóa (gọi sai thứ tự) thì 409
    `STALE_VERSION`.
    """
    require_transaction()
    if data == visit.data:
        return
    with _visit_taken_as_field_error():
        updated = VesselVisit.objects.filter(
            pk=visit.id,
            version=visit.version,
        ).update(
            vessel_name=data.vessel_name,
            voyage_no=data.voyage_no,
            line=data.line,
            berth=data.berth,
            eta=data.eta,
            etb=data.etb,
            etd=data.etd,
            cutoff=data.cutoff,
            version=visit.version + 1,
        )
    if updated != 1:
        raise DomainError(ErrorCode.STALE_VERSION)
    before, after = visit_rules.update_audit(visit.data, data)
    audit_services.record(
        actor,
        action=ACTION_VESSEL_VISIT_UPDATE,
        object_type=AUDIT_OBJECT_VESSEL_VISIT,
        object_id=visit.id,
        object_code=visit_rules.visit_code(data.vessel_name, data.voyage_no),
        before=before,
        after=after,
    )


def mark_vessel_visit_cancelled_core(visit: LockedVesselVisit, at: datetime) -> None:
    """Đánh dấu chuyến đã khóa bằng `lock_vessel_visit_row` là đã hủy (story 6.6):
    `cancelled_at = at`, `version` + 1, bằng UPDATE có điều kiện theo `version` lúc
    khóa.

    Chỉ `operations.services` gọi, sau khi đã kiểm version, trạng thái và luật hủy;
    `operations` ghi nhật ký `VESSEL_VISIT_CANCEL` (hàm này không ghi). Dòng đã đổi
    version so với lúc khóa (gọi sai thứ tự) thì 409 `STALE_VERSION`.
    """
    require_transaction()
    updated = VesselVisit.objects.filter(
        pk=visit.id,
        version=visit.version,
        cancelled_at__isnull=True,
    ).update(cancelled_at=at, version=visit.version + 1)
    if updated != 1:
        raise DomainError(ErrorCode.STALE_VERSION)


def vessel_visit_cancelled_at(visit_id: int) -> datetime | None:
    """Thời điểm hủy của chuyến (None nếu chưa hủy hoặc không có chuyến). Một lần đọc
    mới, không khóa; import danh sách dỡ/xếp (story 6.6) kiểm lại ở mỗi lô ghi."""
    return (
        VesselVisit.objects.filter(pk=visit_id)
        .values_list("cancelled_at", flat=True)
        .first()
    )


def cancelled_vessel_visit_codes() -> dict[int, str]:
    """Mã chuyến (`TÊN TÀU / SỐ CHUYẾN`) của mọi chuyến đã hủy, theo id. Chỉ đọc."""
    rows = (
        VesselVisit.objects.filter(cancelled_at__isnull=False)
        .order_by()
        .values_list("pk", "vessel_name", "voyage_no")
    )
    return {pk: visit_rules.visit_code(name, voyage) for pk, name, voyage in rows}


# ---------------------------------------------------------------------------
# Làn cổng (AD-18, AD-24; story 5.1 phần A).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LaneView:
    """Một làn cổng: mã, chiều, tên hiển thị ("Làn IN 3", tính từ mã)."""

    code: str
    direction: lane_rules.LaneDirection
    label: str


def _lane_view(code: str, direction: str) -> LaneView:
    return LaneView(
        code=code,
        direction=lane_rules.LaneDirection(direction),
        label=lane_rules.lane_label(code),
    )


def find_lane(code: str) -> LaneView | None:
    """Làn mang đúng mã `code` (đã chuẩn hóa: chữ hoa, không khoảng trắng); None nếu
    không có. Chỉ đọc.

    Mã sai định dạng thì None ngay, không truy vấn (chuỗi có ký tự NUL không tới CSDL).
    """
    if not lane_rules.is_code(code):
        return None
    row = Lane.objects.filter(code=code).values_list("code", "direction").first()
    return None if row is None else _lane_view(*row)


def list_lanes() -> list[LaneView]:
    """Mọi làn: IN trước OUT, trong mỗi chiều theo số. Chỉ đọc."""
    rows = Lane.objects.values_list("code", "direction")
    return sorted(
        (_lane_view(code, direction) for code, direction in rows),
        key=lambda lane: lane_rules.list_order(lane.code),
    )


def _existing_lane_codes() -> set[str]:
    """Mã mọi làn đã có. Chỉ đọc."""
    return set(Lane.objects.values_list("code", flat=True))


def create_lanes_core(
    actor: Actor,
    lanes: Sequence[lane_rules.LaneSpec],
) -> list[str]:
    """Tạo các làn còn thiếu trong `lanes`, theo thứ tự; làn đã có (theo mã) thì bỏ
    qua, không sửa. Mỗi làn mới một nhật ký `LANE_CREATE`. Trả mã các làn vừa tạo.

    Hàm lõi: gọi trong transaction của nơi gọi (phần dữ liệu mẫu, lệnh `seed_lanes`).
    Hai lần chạy đồng thời cùng tạo một mã thì lần ghi sau gặp ràng buộc duy nhất trong
    savepoint và bỏ qua làn đó, không 500.
    """
    require_transaction()
    existing = _existing_lane_codes()
    created: list[str] = []
    for spec in lanes:
        if spec.code in existing:
            continue
        try:
            with transaction.atomic():
                lane = Lane.objects.create(
                    code=spec.code,
                    direction=spec.direction.value,
                )
        except IntegrityError as error:
            if not _violates_unique(error, LANE_CODE_UNIQUE_CONSTRAINT):
                raise
            continue
        audit_services.record(
            actor,
            action=ACTION_LANE_CREATE,
            object_type=AUDIT_OBJECT_LANE,
            object_id=lane.pk,
            object_code=lane.code,
            after=lane_rules.creation_audit(spec),
        )
        existing.add(spec.code)
        created.append(spec.code)
    return created


@entrypoint
def ensure_standard_lanes(actor: Actor) -> list[str]:
    """Vỏ `@entrypoint` (lệnh `seed_lanes`): tạo các làn chuẩn còn thiếu
    (`lane_rules.STANDARD_LANES`), trả mã các làn vừa tạo (rỗng là đã đủ)."""
    return create_lanes_core(actor, lane_rules.STANDARD_LANES)
