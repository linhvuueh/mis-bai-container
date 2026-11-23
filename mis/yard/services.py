"""Lớp services của `yard` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Mỗi thao tác ghi có một hàm lõi (`..._core`: kiểm đang ở trong transaction, không tự
mở) và một vỏ `@entrypoint` mỏng cùng tên thao tác; lớp api gọi vỏ, service điều phối
gọi hàm lõi.

Cấu hình bãi (story 2.1): `yard` là điểm vào ghi nhóm trường bố cục của Block (AD-4,
AD-7). Block thuộc `catalog`: `yard` chỉ gọi hàm của `catalog.services`, không đọc ORM
của `catalog`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mis.catalog import services as catalog_services
from mis.catalog.rules import layout as layout_rules
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mis.common.actors import Actor


def lock_blocks(block_ids: Iterable[int]) -> None:
    """Lấy khóa advisory `(BLOCK, id)` của các block theo id tăng dần (thứ tự khóa ở
    `common/locks.py`), giữ tới hết transaction. Id trùng chỉ khóa một lần."""
    require_transaction()
    for block_id in sorted(set(block_ids)):
        advisory_xact_lock(LockNamespace.BLOCK, block_id)


def load_default_blocks_core(actor: Actor) -> catalog_services.BlockList:
    """Nạp 24 block của file cấu hình mặc định (FR-02) rồi trả danh sách block như
    `GET /api/blocks`.

    Bãi đã có block thì 409 `INVALID_TRANSITION` "Bãi đã có block. Sửa từng block thay
    vì nạp lại." và không đổi gì (cả khi một lần nạp khác chạy đồng thời vừa commit).
    Tạo cả 24 block trong transaction này, mỗi block một nhật ký `BLOCK_CREATE` (tác
    nhân là người gọi), rồi lấy khóa `(BLOCK, id)` theo id tăng dần.
    """
    require_transaction()
    if catalog_services.has_blocks():
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=layout_rules.LOAD_DEFAULTS_HAS_BLOCKS,
        )
    block_ids = catalog_services.create_blocks_core(
        actor,
        catalog_services.default_blocks(),
    )
    lock_blocks(block_ids)
    return catalog_services.list_blocks()


@entrypoint
def load_default_blocks(actor: Actor) -> catalog_services.BlockList:
    """Vỏ `@entrypoint` của `load_default_blocks_core`
    (POST /api/blocks/load-defaults)."""
    return load_default_blocks_core(actor)


def check_claims_fit_layout(block_id: int, layout: layout_rules.BlockLayout) -> None:
    """Chỗ gắn kiểm "claim hiện có vi phạm bố cục mới" của story 2.5 (AD-4, AD-7).

    `update_block_layout_core` gọi hàm này khi bố cục thật sự đổi, sau khi đã khóa block
    (advisory rồi khóa dòng), đã kiểm version và luật bố cục, trước khi ghi `catalog`.
    Story 2.5 (SlotClaim) kiểm ở đây: một claim `OCCUPIED`/`RESERVED` của block nằm
    ngoài kích thước mới, trên giới hạn tier mới, sai hướng hàng, khu đặc biệt hay số ổ
    reefer mới thì ném DomainError 409 và không ghi gì.

    Story 2.1 chưa có SlotClaim nên không kiểm gì.
    """


def update_block_layout_core(
    actor: Actor,
    code: str,
    changes: layout_rules.LayoutChanges,
) -> catalog_services.BlockView:
    """Sửa bố cục một block (FR-02): row, bay, tier, giới hạn tier, hướng hàng, khu đặc
    biệt, số ổ cắm reefer. Không sửa được mã block. Không cần lý do.

    Thứ tự:
    1. không có block mang mã `code` thì 404 `NOT_FOUND`;
    2. khóa advisory `(BLOCK, block_id)` (qua `lock_blocks`), rồi khóa dòng Block;
    3. `layout_version` khác bản hiện tại thì 409 `STALE_VERSION`;
    4. bố cục sau khi sửa sai luật thì 422 `VALIDATION_ERROR` theo trường;
    5. không có gì thay đổi thì trả block như cũ: version giữ nguyên, không nhật ký;
    6. `check_claims_fit_layout` (story 2.5 gắn kiểm claim);
    7. ghi qua `catalog.services`: `layout_version` + 1, nhật ký `BLOCK_UPDATE` chỉ với
       các khóa đã đổi (tác nhân là người gọi).

    Hai lần sửa đồng thời cùng block đi lần lượt nhờ khóa ở bước 2: lần sau thấy
    version mới nên nhận 409 `STALE_VERSION`. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    block_id = catalog_services.find_block_id(code)
    if block_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    lock_blocks([block_id])
    block = catalog_services.lock_block_row(block_id)
    if block is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if block.layout_version != changes.layout_version:
        raise DomainError(ErrorCode.STALE_VERSION)
    layout = layout_rules.apply_changes(block.layout, changes)
    if errors := layout_rules.check_layout(layout):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if layout != block.layout:
        check_claims_fit_layout(block.id, layout)
        catalog_services.write_block_layout_core(actor, block, layout)
    return catalog_services.get_block(block.id)


@entrypoint
def update_block_layout(
    actor: Actor,
    code: str,
    changes: layout_rules.LayoutChanges,
) -> catalog_services.BlockView:
    """Vỏ `@entrypoint` của `update_block_layout_core` (PATCH /api/blocks/{code})."""
    return update_block_layout_core(actor, code, changes)
