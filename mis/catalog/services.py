"""Lớp services của `catalog` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Block (story 2.1):
- Đọc: `list_blocks`, `get_block`, `find_block_id`, `has_blocks` (không cần
  transaction).
- Ghi nhóm trường bố cục: chỉ `yard.services` gọi (AD-4, AD-7), trong transaction của
  `@entrypoint` bên `yard`:
  - sửa bố cục: `yard` lấy khóa advisory `(BLOCK, id)` trước, rồi gọi
    `lock_block_row` và `write_block_layout_core`;
  - nạp mặc định: `create_blocks_core` tạo dòng mới trước, `yard` lấy khóa
    `(BLOCK, id)` sau (id chỉ có sau khi tạo; ngoại lệ ghi ở `common/locks.py`).
  Mỗi lần ghi có nhật ký kiểm toán (`BLOCK_CREATE`, `BLOCK_UPDATE`).
- File cấu hình mặc định: `default_blocks()`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError
from django.db import transaction

from mis.audit import services as audit_services
from mis.catalog.models import Block
from mis.catalog.rules import layout as layout_rules
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mis.common.actors import Actor

# Nhật ký kiểm toán của block (AD-10): `object_type` là Block, `object_code` là mã
# block. `BLOCK_CREATE` có `after` là mọi trường bố cục; `BLOCK_UPDATE` có trước/sau là
# các khóa đã đổi.
AUDIT_OBJECT_BLOCK = "Block"
ACTION_BLOCK_CREATE = "BLOCK_CREATE"
ACTION_BLOCK_UPDATE = "BLOCK_UPDATE"

# File cấu hình bãi mặc định (nguồn ghi ở docstring của `default_blocks`).
DEFAULT_BLOCKS_FILE = Path(__file__).resolve().parent / "default_blocks.json"

# SQLSTATE unique_violation: hai lần nạp mặc định đồng thời cùng qua bước "chưa có
# block" thì lần ghi sau gặp ràng buộc duy nhất của mã block.
UNIQUE_VIOLATION = "23505"
CODE_UNIQUE_CONSTRAINT = "catalog_block_code_unique"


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
    # Đã có claim hay sự kiện tham chiếu tới mã block. Mã không bao giờ sửa được qua
    # API; cờ chỉ cho biết mã đã được dùng. Luôn False ở story 2.1; story 2.5 bật.
    is_code_locked: bool


@dataclass(frozen=True, slots=True)
class BlockList:
    items: list[BlockView]
    count: int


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
        is_code_locked=False,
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


def default_blocks() -> list[layout_rules.DefaultBlock]:
    """24 block của file cấu hình mặc định (`catalog/default_blocks.json`), sắp theo
    vị trí.

    Nội dung file và nguồn:
    - 24 block F1-F12, H1-H12, mỗi block 6 row x 75 bay x 4 tier (43.200 ô cả bãi):
      PRD FR-02 ("cấu hình mặc định 24 block F1-F12, H1-H12, kích thước 6 x 75 x 4")
      và mục "Bãi" của bối cảnh Epic 2. Giới hạn tier 4 (bằng số tier).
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


def _is_code_conflict(error: IntegrityError) -> bool:
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == CODE_UNIQUE_CONSTRAINT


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
        if not _is_code_conflict(error):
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
