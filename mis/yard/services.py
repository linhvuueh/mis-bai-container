"""Lớp services của `yard` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Mỗi thao tác ghi có một hàm lõi (`..._core`: kiểm đang ở trong transaction, không tự
mở) và một vỏ `@entrypoint` mỏng cùng tên thao tác; lớp api gọi vỏ, service điều phối
gọi hàm lõi.

Cấu hình bãi (story 2.1): `yard` là điểm vào ghi nhóm trường bố cục của Block (AD-4,
AD-7). Block thuộc `catalog`: `yard` chỉ gọi hàm của `catalog.services`, không đọc ORM
của `catalog`.

Sổ chiếm ô (story 2.5): `place`, `move`, `remove` là ba hàm lõi duy nhất đổi vị trí
container (seed, import, Epic 4 gọi trong `@entrypoint` của chúng). Mỗi hàm khóa block,
kiểm bằng nhân HC (`rules.hc`), ghi `SlotClaim`, ghi đúng một OperationEvent
(`audit.services.record_event`) và đổi giai đoạn container (`containers.services`),
trong cùng transaction. Không ghi AuditEntry: điểm vào tự quyết. `yard` không đọc ORM
của `containers`, `catalog`, `audit`: chỉ gọi services của chúng.

Dữ kiện container đổi (story 3.4 phần A, qua `operations`): `lock_container_block` khóa
block của claim `OCCUPIED` rồi dòng Container; `hc_violations_of` kiểm lại claim đó;
`revalidate` giữ Alert HC_VIOLATION khớp kết quả (mở, thay, hoặc tự gỡ). Import cờ hải
quan (story 3.5): `lock_containers_blocks` là bản nhiều container của
`lock_container_block`.

Lệnh tác nghiệp (story 4.2 phần A, qua `operations`): `reserve`/`release_reservation`
giữ, dời, nhả claim `RESERVED` của một lệnh (`seq` từ sequence `yard_slotclaim_seq`);
`mark_leaving`/`clear_leaving` đặt, gỡ `leaving_order_id` trên claim `OCCUPIED`;
`lock_container_claim_blocks` khóa block của mọi claim của một lượt rồi dòng Container.
Phần B: `reservation_violations` (kiểm HC chỉ đọc lúc phát hành), `buried_by` (container
bị đè), `busy_blocks` (block có lệnh chưa xong, cho `BLOCKS_BUSY` của import tồn bãi);
`revalidate` kiểm thêm claim `RESERVED` (`reserved_violations`). Story 4.3:
`evaluate_slots`/`evaluate_slot` (bộ chọn ô của lệnh dời container, chỉ đọc, không khóa)
giả lập đúng cái lúc ghi sẽ kiểm. Story 4.7: `evaluate_order_slots` và
`evaluate_order_slot` cùng cách cho ô đích mới của lệnh có sẵn (bỏ claim `RESERVED` của
chính lệnh). Story 6.3: `evaluate_unplaced_order_slots`/`evaluate_unplaced_order_slot`
cho lệnh có container chưa vào bãi (dòng dỡ của kế hoạch tàu: không có ô nguồn). Story
4.9: `reserved_holder_at` (lệnh giữ claim `RESERVED` ở một ô, cho sửa
tồn bãi). Story 5.6: `buried_state`/`buried_state_now` (ô của container, các claim đè
lên nó kèm lệnh đang lấy đi, bãi dự kiến của block) cho chuỗi đảo chuyển. Story 4.11:
`undo_move` bù một lần dời (về ô nguồn, sự kiện `cause = UNDO` có `reverses_id`) sau
khi kiểm "chưa ai chạm" trong khóa block.

Đọc (không cần transaction), cho `reporting`:
- `occupancy_by_block` (story 2.7) đếm claim `OCCUPIED` theo block và theo bay cho
  tổng quan bãi;
- `bay_counts`, `bay_claims` (story 2.8): số claim `OCCUPIED`/`RESERVED` theo bay của
  một block (dải bay D2) và mọi claim của một bay (mặt cắt D2);
- `occupied_slots` (story 2.9): ô `OCCUPIED` hiện tại của nhiều lượt (tra cứu D7);
- `projected_yard` (story 2.11 phần B): bãi dự kiến của cả bãi cho xem trước import tồn
  bãi; story 6.6 thêm `exclude_holder_order_ids` (bỏ claim `RESERVED` của các lệnh sẽ
  bị thay) cho job của kế hoạch thay thế.

`ProposalYard` (story 6.6 phần A): bãi dự kiến trong bộ nhớ (bỏ claim của lệnh cũ) để
kiểm HC cộng dồn các ô đề xuất của kế hoạch thay thế, không ghi gì.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from enum import StrEnum
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import IntegrityError
from django.db import connection
from django.db import transaction
from django.db.models import Count
from django.db.models import Q

from mis.audit import services as audit_services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.audit.rules.events import EventSlot
from mis.audit.rules.events import YardExit
from mis.catalog import services as catalog_services
from mis.catalog.rules import layout as layout_rules
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock
from mis.common.rules.slot import MIN_NUMBER
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.visit import STAGE_LABELS
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SLOT_UNIQUE
from mis.yard.models import SlotClaim
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping

    from django.db.models import QuerySet

    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.containers.rules.facts import ContainerFacts

# Số lần thử khi container vừa bị dời sang block khác giữa lúc đọc không khóa và lúc
# khóa (bước 4 của trình tự `place`/`move`/`remove`); hết lượt thì 409 CONFLICT_RETRY.
LOCK_ATTEMPTS = 3
# SQLSTATE unique_violation của PostgreSQL.
UNIQUE_VIOLATION = "23505"
# Câu 409 SLOT_TAKEN khi unique `(block, bay, row, tier)` bật lên dù đã khóa block (một
# lần ghi không qua `yard.services`).
SLOT_TAKEN_MESSAGE = "Ô {slot} vừa được gán cho lệnh khác. Chọn ô khác."
SAME_SLOT_MESSAGE = "Container đang ở ô {slot}. Chọn ô khác."
# Trường của 422 khi ô sai: `slot` (place), `target` (move).
SLOT_FIELD = "slot"
TARGET_FIELD = "target"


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
    """Kiểm "claim hiện có vi phạm bố cục mới" (AD-4, AD-7; story 2.5). Không ghi gì.

    `update_block_layout_core` gọi hàm này khi bố cục thật sự đổi, sau khi đã khóa block
    (advisory rồi khóa dòng), đã kiểm version và luật bố cục, trước khi ghi `catalog`.
    Xét mọi claim `OCCUPIED`/`RESERVED` của block bằng `rules.hc.layout_violations`:
    - claim nằm ngoài số row hay bay mới: 409 `INVALID_TRANSITION`, vd. "Block F5 còn
      container ở bay 61–75, không thu nhỏ còn 60 bay được.";
    - claim vi phạm HC-3, HC-4, HC-5, HC-6 theo bố cục mới: 409 `HC_VIOLATION`,
      `message` là "Bố cục mới không khớp container đang có trong block F5." nối tiếp
      câu của từng vi phạm (mỗi câu nêu tối đa 5 ô, kèm "và n ô khác"; màn D9 chỉ hiện
      `message`), kèm `hc_violations`.
    Block không có claim thì nhận mọi bố cục.
    """  # noqa: RUF002 (gạch nối khoảng số, đúng câu API trả)
    block = catalog_services.get_block(block_id)
    rows = list(SlotClaim.objects.filter(block_id=block_id))
    claims = _claims(rows, {block_id: block.code})
    fit = hc.layout_violations(block.code, layout, claims)
    if fit.outside is not None:
        raise DomainError(ErrorCode.INVALID_TRANSITION, fit.outside)
    if fit.violations:
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            " ".join(
                [
                    hc.LAYOUT_MISMATCH.format(code=block.code),
                    *(violation.message for violation in fit.violations),
                ],
            ),
            hc_violations=_violation_list(fit.violations),
        )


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


# ---------------------------------------------------------------------------
# Sổ chiếm ô: place / move / remove (FR-05, NFR-05, AD-7, AD-28; story 2.5).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Placement:
    """Kết quả `place`/`move`: container nằm ở `slot`, sự kiện vừa ghi `event_id`, và
    các claim `RESERVED` mất chỗ tựa khi `move` bỏ trống ô nguồn (`orphaned`, bên gọi
    tạm dừng lệnh giữ chỗ ấy; `place` luôn rỗng)."""

    container_id: int
    slot: Slot
    event_id: int
    orphaned: tuple[hc.Claim, ...] = ()


@dataclass(frozen=True, slots=True)
class Removal:
    """Kết quả `remove`: ô vừa bỏ trống, sự kiện vừa ghi, và các claim `RESERVED` mất
    chỗ tựa (`orphaned`, bên gọi tạm dừng lệnh giữ chỗ ấy)."""

    container_id: int
    source: Slot
    event_id: int
    orphaned: tuple[hc.Claim, ...]


@dataclass(frozen=True, slots=True)
class _Locked:
    """Trạng thái đã khóa: container (dòng đã khóa), claim `OCCUPIED` của nó (nếu
    có), và các block đã khóa mà thao tác chạm tới."""

    container: Container
    claim: SlotClaim | None
    block_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class _Yard:
    """Bãi dự kiến của các block đã khóa, kèm bản chụp block để ghi và đánh dấu."""

    projection: hc.Projection
    blocks: dict[int, catalog_services.BlockSnapshot]


def _check_cause(
    cause: EventCause,
    order: EventOrder | None,
    reverses_id: int | None = None,
) -> None:
    """Lỗi lập trình (ValueError, trước mọi lần ghi): `cause = ORDER` thiếu `order`;
    `cause = UNDO` thiếu `reverses_id` (sự kiện bị hoàn tác), hoặc có `reverses_id` mà
    `cause` khác UNDO. Chỉ `move` nhận `reverses_id` (story 4.11: hoàn tác qua
    `undo_move`); `place`/`remove` không truyền nên vẫn từ chối `cause = UNDO`."""
    if cause == EventCause.ORDER and order is None:
        msg = "cause ORDER phải truyền order (order_id, order_kind, equipment_id)."
        raise ValueError(msg)
    if (cause == EventCause.UNDO) != (reverses_id is not None):
        msg = (
            "cause UNDO cần reverses_id (sự kiện bị hoàn tác), và chỉ UNDO có "
            "reverses_id; place/remove chưa nhận hoàn tác."
        )
        raise ValueError(msg)


def _violates_unique(error: IntegrityError, constraint: str) -> bool:
    """Lỗi CSDL là vi phạm ràng buộc duy nhất mang tên `constraint`."""
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == constraint


def _violation_list(violations: Iterable[hc.HcViolation]) -> list[dict[str, str]]:
    """`hc_violations` của 409: `{code, message}` theo đúng thứ tự nhân trả."""
    return [
        {"code": violation.code.value, "message": violation.message}
        for violation in violations
    ]


def _field_error(field: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_ERROR, fields={field: [message]})


def _target_block_id(slot: Slot, field: str) -> int:
    """Id block của ô đích; block không có trong bãi thì 422 ở `field`."""
    block_id = catalog_services.find_block_id(slot.block_code)
    if block_id is None:
        message = hc.slot_error(hc.project({}, []), slot)
        raise _field_error(field, message or "")
    return block_id


def _occupied_block_id(container_id: int) -> int | None:
    """Block của claim `OCCUPIED` của container (đọc không khóa)."""
    return (
        SlotClaim.objects.filter(
            container_id=container_id,
            kind=hc.ClaimKind.OCCUPIED.value,
        )
        .values_list("block_id", flat=True)
        .first()
    )


def _lock(container_id: int, target_block_id: int | None) -> _Locked:
    """Bước 1-4: đọc không khóa block sẽ chạm (block đích, block của claim hiện tại),
    `lock_blocks` theo id tăng, khóa dòng Container, đọc lại claim trong khóa.

    Tập block cần sau khi khóa không nằm trong tập đã khóa (container vừa bị dời sang
    block khác) thì thử lại, tối đa `LOCK_ATTEMPTS` lần, rồi 409 `CONFLICT_RETRY`. Khóa
    đã lấy giữ tới hết transaction; lần thử sau khóa thêm block mới (sau khóa dòng
    Container, có thể ngược thứ tự: PostgreSQL phát hiện deadlock và `@entrypoint` chạy
    lại cả lời gọi).
    """
    held: set[int] = set()
    for _attempt in range(LOCK_ATTEMPTS):
        wanted = {target_block_id, _occupied_block_id(container_id)} - {None}
        lock_blocks(wanted)
        held |= wanted
        container = containers_services.lock_container(container_id)
        claim = SlotClaim.objects.filter(
            container_id=container_id,
            kind=hc.ClaimKind.OCCUPIED.value,
        ).first()
        needed = {target_block_id} - {None}
        if claim is not None:
            needed.add(claim.block_id)
        if needed <= held:
            return _Locked(
                container=container,
                claim=claim,
                block_ids=frozenset(needed),
            )
    raise DomainError(ErrorCode.CONFLICT_RETRY)


def _claims(rows: Iterable[SlotClaim], codes: dict[int, str]) -> list[hc.Claim]:
    """Claim của nhân HC từ các dòng SlotClaim (mã block theo id trong `codes`)."""
    rows = list(rows)
    facts = containers_services.hc_facts_for({row.container_id for row in rows})
    claims = []
    for row in rows:
        slot = CLAIM_SLOT.to_slot(row, codes[row.block_id])
        assert slot is not None  # cột ô của SlotClaim không NULL
        claims.append(
            hc.Claim(
                slot=slot,
                container=facts[row.container_id],
                kind=hc.ClaimKind(row.kind),
                seq=row.seq,
                holder_order_id=row.holder_order_id,
                leaving_order_id=row.leaving_order_id,
            ),
        )
    return claims


def _yard(block_ids: frozenset[int]) -> _Yard:
    """Bước 6: bãi dự kiến (`hc.project`) từ bố cục và claim của các block đã khóa."""
    return _yard_of(catalog_services.block_snapshots(block_ids))


def projected_yard(*, exclude_holder_order_ids: Iterable[int] = ()) -> hc.Projection:
    """Bãi dự kiến của cả bãi (`hc.project`): bố cục mọi block và mọi claim `OCCUPIED`
    + `RESERVED`, cùng cách dựng với `place`/`move`/`remove`. Chỉ đọc, không khóa: bên
    gọi cần bãi không đổi tới hết transaction thì khóa block trước (`lock_blocks`).

    Xem trước và kiểm lại của import tồn bãi (story 2.11 phần B) duyệt các dòng trên bãi
    này bằng `hc.check` rồi `hc.apply`. Ba câu SQL (block, claim, dữ kiện container).

    `exclude_holder_order_ids` (story 6.6 phần A, kế hoạch thay thế): bỏ các claim
    `RESERVED` mà các lệnh này giữ (ô giữ chỗ của lệnh chưa bắt đầu thuộc kế hoạch bị
    thay coi như trống).
    """
    yard = _yard_of(
        catalog_services.block_snapshots(None),
        exclude_holder_order_ids=exclude_holder_order_ids,
    )
    return yard.projection


def _yard_of(
    blocks: dict[int, catalog_services.BlockSnapshot],
    *,
    exclude_holder_order_ids: Iterable[int] = (),
) -> _Yard:
    codes = {block_id: block.code for block_id, block in blocks.items()}
    rows = SlotClaim.objects.filter(block_id__in=list(blocks))
    excluded = sorted(set(exclude_holder_order_ids))
    if excluded:
        rows = rows.exclude(
            kind=hc.ClaimKind.RESERVED.value,
            holder_order_id__in=excluded,
        )
    projection = hc.project(
        {block.code: block.layout for block in blocks.values()},
        _claims(rows, codes),
    )
    return _Yard(projection=projection, blocks=blocks)


class ProposalYard:
    """Đánh giá cộng dồn các ô đề xuất của một lô container trên một bãi dự kiến trong
    bộ nhớ (story 6.6 phần A: áp dụng job của kế hoạch thay thế; `operations` điều
    phối). Không khóa, không ghi gì.

    Lúc tạo đọc bãi dự kiến cả bãi (`projected_yard`, bỏ claim `RESERVED` của
    `exclude_holder_order_ids`) và dữ kiện HC của các container. `accept(order_id,
    container_id, slot)`: ô nằm trong bãi và `Place(RESERVED)` của container qua nhân HC
    (`hc.check`) trên bãi đã cộng các đề xuất nhận trước thì cộng ô vào bãi trong bộ nhớ
    (`hc.apply`) và trả True; không thì False, bãi không đổi. Container không thuộc lô:
    False."""

    def __init__(
        self,
        container_ids: Iterable[int],
        *,
        exclude_holder_order_ids: Iterable[int] = (),
    ) -> None:
        self._facts = containers_services.hc_facts_for(container_ids)
        self._projection = projected_yard(
            exclude_holder_order_ids=exclude_holder_order_ids,
        )
        claims = self._projection.claims.values()
        self._seq = max((claim.seq or 0 for claim in claims), default=0) + 1

    def accept(self, order_id: int, container_id: int, slot: Slot) -> bool:
        facts = self._facts.get(container_id)
        if facts is None or hc.slot_error(self._projection, slot) is not None:
            return False
        change = hc.Place(
            target=slot,
            container=facts,
            kind=hc.ClaimKind.RESERVED,
            holder_order_id=order_id,
            seq=self._seq,
        )
        result = hc.check(self._projection, change, max_vgm_kg=settings.MIS_MAX_VGM_KG)
        if result.violations:
            return False
        self._projection = hc.apply(self._projection, change)
        self._seq += 1
        return True


def _check_slot(yard: _Yard, slot: Slot, field: str) -> None:
    """Ô đích nằm ngoài block (bay hay row vượt kích thước): 422 ở `field`."""
    if (message := hc.slot_error(yard.projection, slot)) is not None:
        raise _field_error(field, message)


def _check(yard: _Yard, change: hc.Change, message: str) -> hc.CheckResult:
    """Bước 6-7: kiểm bằng nhân HC; có vi phạm thì 409 `HC_VIOLATION` kèm
    `hc_violations`."""
    result = hc.check(yard.projection, change, max_vgm_kg=settings.MIS_MAX_VGM_KG)
    if result.violations:
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            message,
            hc_violations=_violation_list(result.violations),
        )
    return result


def _slot_of(claim: SlotClaim, yard: _Yard) -> Slot:
    slot = CLAIM_SLOT.to_slot(claim, yard.blocks[claim.block_id].code)
    assert slot is not None  # cột ô của SlotClaim không NULL
    return slot


def _free_own_reservation(
    block_id: int,
    slot: Slot,
    holder_order_id: int | None,
) -> None:
    """Ô đích đang là `RESERVED` của chính lệnh `holder_order_id`: claim mới thay claim
    giữ chỗ đó tại chỗ (nhân HC đã cho phép, không phải HC-1)."""
    if holder_order_id is None:
        return
    SlotClaim.objects.filter(
        block_id=block_id,
        kind=hc.ClaimKind.RESERVED.value,
        holder_order_id=holder_order_id,
        **CLAIM_SLOT.lookup(slot),
    ).delete()


def _mark_used(yard: _Yard, block_id: int) -> None:
    if not yard.blocks[block_id].code_used:
        catalog_services.mark_block_code_used(block_id)


@contextmanager
def _writes(slot: Slot) -> Iterator[None]:
    """Bước 8-10 chạy trong một savepoint: unique `(block, bay, row, tier)` bật lên (dù
    đã khóa block, do một lần ghi không qua `yard.services`) thì 409 `SLOT_TAKEN`. Lỗi
    nào cũng rollback mọi thứ đã ghi trong savepoint; transaction của bên gọi vẫn dùng
    được."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as error:
        if not _violates_unique(error, SLOT_UNIQUE):
            raise
        raise DomainError(
            ErrorCode.SLOT_TAKEN,
            SLOT_TAKEN_MESSAGE.format(slot=slot),
        ) from error


def _not_in_yard(container: Container, verb: str) -> DomainError:
    return _not_in_yard_error(container.number, Stage(container.stage), verb)


def _not_in_yard_error(number: str, stage: Stage, verb: str) -> DomainError:
    """409 `INVALID_TRANSITION`: lượt không có claim `OCCUPIED`, không `verb` được."""
    if stage == Stage.IN_YARD:
        message = f"Container {number} chưa có ô trong bãi, không {verb} được."
    else:
        message = (
            f"Container {number} đang ở giai đoạn {STAGE_LABELS[stage]}, "
            f"không nằm trong bãi nên không {verb} được."
        )
    return DomainError(ErrorCode.INVALID_TRANSITION, message)


def place(  # noqa: PLR0913 (chữ ký của spec 2.5, gọi bằng tên)
    actor: Actor,
    *,
    container_id: int,
    slot: Slot,
    cause: EventCause,
    holder_order_id: int | None = None,
    order: EventOrder | None = None,
) -> Placement:
    """Đặt một lượt container EXPECTED vào ô `slot` (hàm lõi; seed, import, Epic 4).

    Trình tự (AD-7, AD-28):
    1-4. khóa block đích (`lock_blocks`), khóa dòng Container, đọc lại claim trong khóa;
    5. lượt không phải EXPECTED (hoặc đã có ô): 409 `INVALID_TRANSITION`;
    6-7. block không có hoặc ô ngoài block: 422 ở `slot`; vi phạm HC: 409
         `HC_VIOLATION` kèm `hc_violations`;
    8. ghi claim `OCCUPIED` (unique vẫn bật lên: 409 `SLOT_TAKEN`);
    9. ghi đúng một OperationEvent PLACE (`cause` như truyền vào);
    10. giai đoạn IN_YARD; đánh dấu mã block đã dùng.
    `order` bắt buộc khi `cause = ORDER`; `cause = UNDO` chưa nhận (ValueError, trước
    mọi lần ghi). Bị từ chối thì không ghi gì (phần ghi chạy trong savepoint). Lượt
    không tồn tại: 404.
    """
    require_transaction()
    _check_cause(cause, order)
    target_block_id = _target_block_id(slot, SLOT_FIELD)
    locked = _lock(container_id, target_block_id)
    container = locked.container
    stage = Stage(container.stage)
    if stage != Stage.EXPECTED or locked.claim is not None:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            f"Container {container.number} đang ở giai đoạn {STAGE_LABELS[stage]}; "
            "chỉ đặt được container Dự kiến vào bãi.",
        )
    yard = _yard(locked.block_ids)
    _check_slot(yard, slot, SLOT_FIELD)
    _check(
        yard,
        hc.Place(
            target=slot,
            container=containers_services.hc_facts(container),
            kind=hc.ClaimKind.OCCUPIED,
            holder_order_id=holder_order_id,
        ),
        f"Không đặt được container {container.number} vào ô {slot}.",
    )
    with _writes(slot):
        _free_own_reservation(target_block_id, slot, holder_order_id)
        SlotClaim.objects.create(
            block_id=target_block_id,
            kind=hc.ClaimKind.OCCUPIED.value,
            container_id=container.pk,
            holder_order_id=holder_order_id,
            **CLAIM_SLOT.values(slot),
        )
        event_id = audit_services.record_event(
            actor,
            kind=EventKind.PLACE,
            cause=cause,
            container_id=container.pk,
            container_number=container.number,
            target=EventSlot(block_id=target_block_id, slot=slot),
            order=order,
        )
        containers_services.set_stage(container.pk, Stage.IN_YARD)
        _mark_used(yard, target_block_id)
    return Placement(container_id=container.pk, slot=slot, event_id=event_id)


def move(  # noqa: PLR0913 (chữ ký của spec 2.5, gọi bằng tên)
    actor: Actor,
    *,
    container_id: int,
    target: Slot,
    cause: EventCause,
    holder_order_id: int | None = None,
    order: EventOrder | None = None,
    reverses_id: int | None = None,
) -> Placement:
    """Dời container IN_YARD từ ô hiện tại sang ô `target` (hàm lõi; Epic 4).

    Cùng trình tự với `place`: khóa block nguồn và đích (id tăng dần), khóa dòng
    Container; container không IN_YARD hoặc không có claim `OCCUPIED`: 409
    `INVALID_TRANSITION`; block không có, ô ngoài block hoặc trùng ô hiện tại: 422 ở
    `target`; vi phạm HC (gồm HC-2 khi tier trên ô nguồn còn container): 409
    `HC_VIOLATION`. Ghi: claim chuyển sang ô mới (bỏ `leaving_order_id`), đúng một
    OperationEvent MOVE có ô nguồn và ô đích; giai đoạn giữ IN_YARD; đánh dấu mã block
    đích đã dùng; trả các claim `RESERVED` mất chỗ tựa ở ô nguồn (`orphaned`). Bị từ
    chối thì không ghi gì.

    `reverses_id` (story 4.11): sự kiện bị hoàn tác, có khi và chỉ khi `cause = UNDO`
    (chỉ `undo_move` truyền, sau khi đã kiểm "chưa ai chạm").
    """
    require_transaction()
    _check_cause(cause, order, reverses_id)
    target_block_id = _target_block_id(target, TARGET_FIELD)
    locked = _lock(container_id, target_block_id)
    container, claim = locked.container, locked.claim
    if Stage(container.stage) != Stage.IN_YARD or claim is None:
        raise _not_in_yard(container, "dời")
    yard = _yard(locked.block_ids)
    source = _slot_of(claim, yard)
    if source == target:
        raise _field_error(TARGET_FIELD, SAME_SLOT_MESSAGE.format(slot=source))
    _check_slot(yard, target, TARGET_FIELD)
    result = _check(
        yard,
        hc.Move(source=source, target=target, holder_order_id=holder_order_id),
        f"Không dời được container {container.number} sang ô {target}.",
    )
    source_block_id = claim.block_id
    with _writes(target):
        _free_own_reservation(target_block_id, target, holder_order_id)
        SlotClaim.objects.filter(pk=claim.pk).update(
            block_id=target_block_id,
            leaving_order_id=None,
            **CLAIM_SLOT.values(target),
        )
        event_id = audit_services.record_event(
            actor,
            kind=EventKind.MOVE,
            cause=cause,
            container_id=container.pk,
            container_number=container.number,
            source=EventSlot(block_id=source_block_id, slot=source),
            target=EventSlot(block_id=target_block_id, slot=target),
            order=order,
            reverses_id=reverses_id,
        )
        _mark_used(yard, target_block_id)
    return Placement(
        container_id=container.pk,
        slot=target,
        event_id=event_id,
        orphaned=result.orphaned,
    )


# ---------------------------------------------------------------------------
# Hoàn tác một lần dời (AD-5, AD-10, AD-11; story 4.11 phần A). `operations` gọi (lệnh
# vừa "Hoàn thành" ở cabin); 5.11 dùng chung đường bù này.
# ---------------------------------------------------------------------------

UNDO_NOT_A_MOVE = "Thao tác này không phải một lần dời container; không hoàn tác được."
UNDO_ALREADY = "Thao tác này đã được hoàn tác."
UNDO_MOVED_AWAY = "Container {number} không còn ở ô {slot}; không hoàn tác được."
UNDO_TOUCHED = (
    "Đã có thao tác khác với container {number}, hoặc ở chồng {source} hay {target}, "
    "sau khi hoàn thành; không hoàn tác được."
)
UNDO_CLAIMS_CHANGED = (
    "Chồng {source} hoặc {target} đã đổi (giữ chỗ, đánh dấu lấy đi) sau khi hoàn "
    "thành; không hoàn tác được."
)
UNDO_ABOVE_TARGET = (
    "Ô phía trên {slot} đã có container hoặc được giữ chỗ; không hoàn tác được."
)
UNDO_SOURCE_TAKEN = "Ô {slot} đã có container hoặc được giữ chỗ; không hoàn tác được."
UNDO_HC = "Không đưa container {number} về ô {slot} được: {reasons}"


def _undo_refused(message: str) -> DomainError:
    return DomainError(ErrorCode.UNDO_NOT_ALLOWED, message)


def _stack_of(slot: Slot) -> str:
    """Tên chồng của ô (block, bay, row) cho câu tiếng Việt, vd. `F5-12-3`."""
    return f"{slot.block_code}-{slot.bay}-{slot.row}"


def _stack_claims(stacks: Iterable[tuple[int, Slot]]) -> QuerySet[SlotClaim]:
    """Mọi claim thuộc các chồng (id block, ô bất kỳ của chồng)."""
    query = Q()
    for block_id, slot in stacks:
        query |= Q(
            block_id=block_id,
            **{CLAIM_SLOT.bay: slot.bay, CLAIM_SLOT.row: slot.row},
        )
    return SlotClaim.objects.filter(query)


def undo_move(
    actor: Actor,
    *,
    container_id: int,
    original_event_id: int,
    order: EventOrder | None,
) -> Placement:
    """Bù một lần dời (sự kiện `MOVE` id `original_event_id`): đưa container từ ô đích
    của sự kiện về ô nguồn (hàm lõi). Ghi đúng một OperationEvent `MOVE` đích→nguồn,
    `cause = UNDO`, `reverses_id` = sự kiện gốc, `order` như truyền vào (bên gọi chép
    từ sự kiện gốc), tác nhân là `actor`. Claim `OCCUPIED` dời về ô nguồn, không còn
    `leaving_order_id` (bên gọi đánh dấu lại nếu cần).

    Thứ tự: khóa block nguồn và đích (id tăng dần, đã giữ thì không chờ), khóa dòng
    Container, rồi kiểm trong khóa, sai điều nào cũng 409 `UNDO_NOT_ALLOWED` kèm câu
    riêng và không ghi gì:
    1. sự kiện gốc có, là `MOVE` của chính lượt này, chưa bị bù;
    2. claim `OCCUPIED` của container vẫn ở ô đích của sự kiện gốc;
    3. không có sự kiện nào sau sự kiện gốc (`id` lớn hơn) chạm container, hay có ô
       nguồn/đích thuộc chồng nguồn hoặc chồng đích (block, bay, row);
    4. không có claim nào ở hai chồng ghi sau sự kiện gốc (`changed_at > occurred_at`;
       cùng transaction với sự kiện gốc thì bằng nhau, không tính);
    5. không có claim nào (`RESERVED` hay `OCCUPIED`) ở chồng đích, tier cao hơn ô đích;
    6. ô nguồn trống;
    7. nhân HC chấp nhận lần dời về ô nguồn (`move`); HC từ chối thì câu kèm lý do HC.
    """
    require_transaction()
    original = audit_services.get_undoable_event(original_event_id)
    if (
        original is None
        or original.kind != EventKind.MOVE
        or original.container_id != container_id
        or original.source is None
        or original.target is None
    ):
        raise _undo_refused(UNDO_NOT_A_MOVE)
    if original.reversed:
        raise _undo_refused(UNDO_ALREADY)
    source, target = original.source, original.target
    lock_blocks([source.block_id, target.block_id])
    locked = _lock(container_id, source.block_id)
    container, claim = locked.container, locked.claim
    if (
        claim is None
        or claim.block_id != target.block_id
        or CLAIM_SLOT.lookup(target.slot)
        != {column: getattr(claim, column) for column in CLAIM_SLOT.columns}
    ):
        raise _undo_refused(
            UNDO_MOVED_AWAY.format(number=container.number, slot=target.slot),
        )
    stacks = [(source.block_id, source.slot), (target.block_id, target.slot)]
    labels = {"source": _stack_of(source.slot), "target": _stack_of(target.slot)}
    if audit_services.touched_after(
        original.id,
        container_id=container.pk,
        stacks=[(block_id, slot.bay, slot.row) for block_id, slot in stacks],
    ):
        raise _undo_refused(UNDO_TOUCHED.format(number=container.number, **labels))
    claims = _stack_claims(stacks)
    if claims.filter(changed_at__gt=original.occurred_at).exists():
        raise _undo_refused(UNDO_CLAIMS_CHANGED.format(**labels))
    target_stack = _stack_claims([(target.block_id, target.slot)])
    if target_stack.filter(**{f"{CLAIM_SLOT.tier}__gt": target.slot.tier}).exists():
        raise _undo_refused(UNDO_ABOVE_TARGET.format(slot=target.slot))
    if SlotClaim.objects.filter(
        block_id=source.block_id,
        **CLAIM_SLOT.lookup(source.slot),
    ).exists():
        raise _undo_refused(UNDO_SOURCE_TAKEN.format(slot=source.slot))
    try:
        return move(
            actor,
            container_id=container.pk,
            target=source.slot,
            cause=EventCause.UNDO,
            order=order,
            reverses_id=original.id,
        )
    except DomainError as error:
        if error.code is not ErrorCode.HC_VIOLATION:
            raise
        reasons = " ".join(item["message"] for item in error.hc_violations)
        raise _undo_refused(
            UNDO_HC.format(
                number=container.number,
                slot=source.slot,
                reasons=reasons or error.message,
            ),
        ) from error


def remove(
    actor: Actor,
    *,
    container_id: int,
    exit_via: YardExit,
    cause: EventCause,
    order: EventOrder | None = None,
) -> Removal:
    """Nhấc container IN_YARD khỏi bãi (hàm lõi; Epic 4-6).

    Khóa block của ô hiện tại, khóa dòng Container; container không IN_YARD hoặc không
    có claim `OCCUPIED`: 409 `INVALID_TRANSITION`; tier trên còn container: 409
    `HC_VIOLATION` (HC-2). Ghi: xóa claim, đúng một OperationEvent REMOVE kèm
    `exit_via`; giai đoạn DEPARTED + VESSEL (`exit_via = VESSEL`) hoặc ON_TRUCK
    (`exit_via = TRUCK`). Trả các claim `RESERVED` mất chỗ tựa (`orphaned`). Bị từ chối
    thì không ghi gì.
    """
    require_transaction()
    _check_cause(cause, order)
    locked = _lock(container_id, None)
    container, claim = locked.container, locked.claim
    if Stage(container.stage) != Stage.IN_YARD or claim is None:
        raise _not_in_yard(container, "nhấc")
    yard = _yard(locked.block_ids)
    source = _slot_of(claim, yard)
    result = _check(
        yard,
        hc.Remove(source=source),
        f"Không nhấc được container {container.number} khỏi ô {source}.",
    )
    source_block_id = claim.block_id
    with _writes(source):
        SlotClaim.objects.filter(pk=claim.pk).delete()
        event_id = audit_services.record_event(
            actor,
            kind=EventKind.REMOVE,
            cause=cause,
            container_id=container.pk,
            container_number=container.number,
            source=EventSlot(block_id=source_block_id, slot=source),
            exit_via=exit_via,
            order=order,
        )
        if exit_via == YardExit.VESSEL:
            containers_services.set_stage(
                container.pk,
                Stage.DEPARTED,
                exit_via=ExitVia.VESSEL,
            )
        else:
            containers_services.set_stage(container.pk, Stage.ON_TRUCK)
    return Removal(
        container_id=container.pk,
        source=source,
        event_id=event_id,
        orphaned=result.orphaned,
    )


# ---------------------------------------------------------------------------
# Kiểm lại claim khi dữ kiện container đổi (AD-4; story 3.4 phần A). Đi qua
# `operations` (gate không import yard).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Revalidation:
    """Kết quả `revalidate`: vi phạm HC của claim `OCCUPIED` với dữ kiện mới (rỗng khi
    hợp lệ hoặc không có claim), loại các Alert vừa mở và loại các Alert hệ thống vừa
    tự gỡ (rỗng khi không có), và claim `RESERVED` của container nay vi phạm HC
    (`reserved_violations`: id lệnh giữ claim → vi phạm đầu tiên, theo số HC; story 4.2
    phần B, bên gọi tạm dừng các lệnh đó)."""

    violations: tuple[hc.HcViolation, ...] = ()
    alerts_opened: tuple[AlertKind, ...] = ()
    alerts_resolved: tuple[AlertKind, ...] = ()
    reserved_violations: Mapping[int, hc.HcViolation] = field(default_factory=dict)


def lock_container_block(container_id: int) -> None:
    """Khóa trước của điểm vào đổi dữ kiện container (hàm lõi): khóa block của claim
    `OCCUPIED` của container (nếu có, `lock_blocks`), rồi khóa dòng Container (thứ tự
    ở `common/locks.py`). Container vừa bị dời sang block khác giữa lúc đọc và lúc khóa
    thì thử lại như `place`/`move`/`remove` (hết lượt: 409 `CONFLICT_RETRY`). Lượt
    không tồn tại: 404 `NOT_FOUND`."""
    require_transaction()
    _lock(container_id, None)


def _occupied_block_ids(container_ids: list[int]) -> set[int]:
    """Block của các claim `OCCUPIED` của các lượt (đọc không khóa)."""
    if not container_ids:
        return set()
    return set(
        SlotClaim.objects.filter(
            container_id__in=container_ids,
            kind=hc.ClaimKind.OCCUPIED.value,
        )
        .order_by()
        .values_list("block_id", flat=True)
        .distinct(),
    )


def _reserved_block_ids(container_ids: list[int]) -> set[int]:
    """Block của các claim `RESERVED` của các lượt (đọc không khóa)."""
    if not container_ids:
        return set()
    return set(
        SlotClaim.objects.filter(
            container_id__in=container_ids,
            kind=hc.ClaimKind.RESERVED.value,
        )
        .order_by()
        .values_list("block_id", flat=True)
        .distinct(),
    )


def _claim_block_ids(container_ids: list[int]) -> set[int]:
    return _occupied_block_ids(container_ids) | _reserved_block_ids(container_ids)


def lock_containers_blocks(
    container_ids: Iterable[int],
    *,
    extra_block_ids: Iterable[int] = (),
) -> None:
    """Bản nhiều container của `lock_container_block` (hàm lõi; import cờ hải quan,
    story 3.5, qua `operations`): khóa block của claim `OCCUPIED` và mọi claim
    `RESERVED` (story 4.2 phần B: `revalidate` kiểm cả claim giữ chỗ) của mọi lượt
    (`lock_blocks`, id tăng), rồi dòng Container của mọi lượt (id tăng,
    `containers.services.lock_containers`), rồi đọc lại claim trong khóa.

    Có claim nằm ở block chưa khóa (lượt vừa được đặt hay dời giữa lúc đọc và lúc khóa)
    thì thử lại như `_lock`, khóa thêm block đó, tối đa `LOCK_ATTEMPTS` lần, rồi 409
    `CONFLICT_RETRY`. Khóa đã lấy giữ tới hết transaction (lần thử sau khóa block mới
    sau khóa dòng Container, có thể ngược thứ tự: PostgreSQL phát hiện deadlock và
    `@entrypoint` chạy lại cả lời gọi). Id không có thì bỏ qua.

    `extra_block_ids` (story 6.6 phần A: block của các ô đề xuất khi duyệt kế hoạch thay
    thế): khóa thêm các block này cùng lượt khóa block, trước dòng Container."""
    require_transaction()
    ids = sorted(set(container_ids))
    extra = set(extra_block_ids)
    held: set[int] = set()
    for _attempt in range(LOCK_ATTEMPTS):
        wanted = _claim_block_ids(ids) | extra
        lock_blocks(wanted - held)
        held |= wanted
        containers_services.lock_containers(ids)
        if _claim_block_ids(ids) <= held:
            return
    raise DomainError(ErrorCode.CONFLICT_RETRY)


def hc_violations_of(container_id: int) -> tuple[hc.HcViolation, ...]:
    """Vi phạm HC hiện tại của claim `OCCUPIED` của container (hàm lõi; rỗng khi không
    có claim hoặc claim hợp lệ): bỏ claim khỏi bãi dự kiến của block rồi kiểm lại
    `Place` cùng ô (`rules.hc.claim_violations`). Chỉ kiểm claim của chính container.
    Khóa block rồi dòng Container như `lock_container_block` (đã giữ thì không chờ
    thêm). Không ghi gì."""
    require_transaction()
    locked = _lock(container_id, None)
    claim = locked.claim
    if claim is None:
        return ()
    yard = _yard(locked.block_ids)
    return hc.claim_violations(
        yard.projection,
        _slot_of(claim, yard),
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )


def revalidate(container_id: int) -> Revalidation:
    """Kiểm lại claim `OCCUPIED` của container với dữ kiện hiện tại và giữ Alert
    HC_VIOLATION khớp thực tế bãi (hàm lõi; gọi sau khi dữ kiện đổi, qua
    `operations.services.on_facts_changed`).

    1. Vi phạm hiện tại: `hc_violations_of` (không có claim thì rỗng).
    2. Alert HC_VIOLATION đang mở mà không còn vi phạm (kể cả khi không còn claim),
       hoặc mã HC khác (`data` khác): hệ thống tự gỡ (`containers.services
       .resolve_alert`, tác nhân SYSTEM nên không có người gỡ, lý do tự động).
    3. Có vi phạm mà chưa có Alert OPEN cùng `data` thì mở Alert HC_VIOLATION
       (`containers.services.open_alert`, `data` = `{"codes": [mã HC]}`, `detail` ghép
       câu của từng HC). Nhờ bước 2, tối đa một Alert HC_VIOLATION mở.
    4. Claim `RESERVED` của container (story 4.2 phần B): khóa lại block của chúng
       (đã giữ thì không chờ; `lock_container_claim_blocks`/`lock_containers_blocks`
       khóa trước), kiểm lại từng claim bằng `rules.hc.claim_violations`; claim vi
       phạm cho `reserved_violations` (id lệnh giữ claim → vi phạm đầu tiên). Không
       ghi gì cho phần này: bên gọi tạm dừng lệnh.
    Không từ chối dữ kiện, không dời container.

    Giới hạn: chỉ kiểm claim của chính container. Dữ kiện đổi có thể làm claim của
    container lân cận vi phạm (vd. HC-2, HC-7); kiểm các claim đó là việc của story
    sau. Không ghi AuditEntry: điểm vào tự ghi (`alerts_opened`, `alerts_resolved`).
    """
    require_transaction()
    violations = hc_violations_of(container_id)
    wanted: dict[str, object] | None = None
    detail = ""
    if violations:
        detail, wanted = visit_rules.hc_violation_alert(
            (violation.code.value, violation.message) for violation in violations
        )
    resolved: list[AlertKind] = []
    current = containers_services.open_alert_data(container_id, AlertKind.HC_VIOLATION)
    for alert_id, data in current.items():
        if data == wanted:
            continue
        containers_services.resolve_alert(
            alert_id,
            container_id,
            by=None,
            reason=(
                visit_rules.HC_AUTO_RESOLVED
                if wanted is None
                else visit_rules.HC_AUTO_REPLACED
            ),
        )
        resolved.append(AlertKind.HC_VIOLATION)
    opened: tuple[AlertKind, ...] = ()
    if wanted is not None:
        alert = containers_services.open_alert(
            container_id,
            AlertKind.HC_VIOLATION,
            detail=detail,
            data=wanted,
        )
        if alert is not None:
            opened = (AlertKind.HC_VIOLATION,)
    return Revalidation(
        violations=violations,
        alerts_opened=opened,
        alerts_resolved=tuple(resolved),
        reserved_violations=reserved_violations_of(container_id),
    )


def reserved_violations_of(container_id: int) -> dict[int, hc.HcViolation]:
    """Claim `RESERVED` của container nay vi phạm HC (hàm lõi; phần 4 của
    `revalidate`): id lệnh giữ claim → vi phạm đầu tiên (theo số HC). Khóa lại block
    của các claim (đã giữ thì không chờ). Không ghi gì."""
    require_transaction()
    rows = list(
        SlotClaim.objects.filter(
            container_id=container_id,
            kind=hc.ClaimKind.RESERVED.value,
        ).order_by("pk"),
    )
    if not rows:
        return {}
    block_ids = frozenset(row.block_id for row in rows)
    lock_blocks(block_ids)
    yard = _yard(block_ids)
    found: dict[int, hc.HcViolation] = {}
    for row in rows:
        violations = hc.claim_violations(
            yard.projection,
            _slot_of(row, yard),
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        if violations and row.holder_order_id is not None:
            found.setdefault(row.holder_order_id, violations[0])
    return found


# ---------------------------------------------------------------------------
# Giữ ô đích và đánh dấu container sắp rời cho lệnh tác nghiệp (AD-5, AD-6; story 4.2
# phần A). `operations` gọi; `yard` chỉ biết id lệnh (số trơn), không import
# `operations`. Không ghi OperationEvent, không ghi AuditEntry (điểm vào tự ghi).
# ---------------------------------------------------------------------------

# Sequence PostgreSQL cấp `SlotClaim.seq` (migration `yard` 0002).
SEQ_SEQUENCE = "yard_slotclaim_seq"


@dataclass(frozen=True, slots=True)
class Reservation:
    """Kết quả `reserve`: lệnh giữ claim `RESERVED` ngay dưới ô vừa giữ (`rests_on`,
    bên gọi ghi cạnh phụ thuộc), và lệnh giữ claim `RESERVED` đang tựa lên ô cũ vừa nhả
    (`orphaned`, bên gọi tạm dừng các lệnh đó). Cả hai là id lệnh."""

    rests_on: tuple[int, ...] = ()
    orphaned: tuple[int, ...] = ()


class ContainerHasOrderError(DomainError):
    """409 `CONTAINER_HAS_ORDER` của `mark_leaving`: container đã có lệnh khác đang
    đánh dấu lấy đi; `order_id` là id lệnh đó (bên gọi đổi sang mã lệnh)."""

    def __init__(self, order_id: int, container_number: str) -> None:
        super().__init__(
            ErrorCode.CONTAINER_HAS_ORDER,
            f"Container {container_number} đã có lệnh khác đang lấy đi.",
        )
        self.order_id = order_id
        self.container_number = container_number


def _container_claim_block_ids(container_id: int) -> set[int]:
    """Block của mọi claim của lượt (`OCCUPIED` và `RESERVED`), đọc không khóa."""
    return set(
        SlotClaim.objects.filter(container_id=container_id)
        .order_by()
        .values_list("block_id", flat=True)
        .distinct(),
    )


def lock_container_claim_blocks(
    container_id: int,
    slots: Iterable[Slot] = (),
) -> None:
    """Khóa trước của một thao tác trên lệnh của container (hàm lõi; `operations`, sau
    khóa dòng WorkOrder): khóa block của claim `OCCUPIED` và mọi claim `RESERVED` của
    lượt, cùng block của các ô `slots` (ô đích sắp giữ), theo id tăng (`lock_blocks`),
    rồi dòng Container, rồi đọc lại claim trong khóa.

    Có claim nằm ở block chưa khóa (vừa đổi giữa lúc đọc và lúc khóa) thì khóa thêm và
    thử lại như `_lock`, tối đa `LOCK_ATTEMPTS` lần, rồi 409 `CONFLICT_RETRY`. Ô thuộc
    block không có thì bỏ qua (bên giữ ô tự báo 422). Lượt không tồn tại: 404."""
    require_transaction()
    extra = {
        block_id
        for slot in slots
        if (block_id := catalog_services.find_block_id(slot.block_code)) is not None
    }
    held: set[int] = set()
    for _attempt in range(LOCK_ATTEMPTS):
        wanted = _container_claim_block_ids(container_id) | extra
        lock_blocks(wanted - held)
        held |= wanted
        containers_services.lock_container(container_id)
        if _container_claim_block_ids(container_id) <= held:
            return
    raise DomainError(ErrorCode.CONFLICT_RETRY)


def _next_seq() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT nextval(%s::regclass)", [SEQ_SEQUENCE])
        (number,) = cursor.fetchone()
    return number


def _own_reservations(holder_order_id: int) -> list[SlotClaim]:
    return list(
        SlotClaim.objects.filter(
            kind=hc.ClaimKind.RESERVED.value,
            holder_order_id=holder_order_id,
        ).order_by("pk"),
    )


def hand_over_reservation(from_order_id: int, to_order_id: int) -> None:
    """Claim `RESERVED` của lệnh `from_order_id` đổi sang lệnh `to_order_id` (hàm lõi;
    kế hoạch thay thế giữ đúng ô của lệnh cũ, retro Epic 6 B6). Cùng ô, cùng container,
    cùng `seq`, nên claim nằm trên không mất chỗ tựa. Bên gọi đã khóa block và dòng
    Container, và bảo đảm hai lệnh cùng container."""
    require_transaction()
    own = _own_reservations(from_order_id)
    lock_blocks({claim.block_id for claim in own})
    SlotClaim.objects.filter(pk__in=[claim.pk for claim in own]).update(
        holder_order_id=to_order_id,
    )


def _orphaned_by_vacating(
    yard: _Yard,
    slots: Iterable[Slot],
    holder_order_id: int,
) -> tuple[int, ...]:
    """Lệnh giữ claim `RESERVED` ngay trên các ô sắp bỏ trống (như `Remove` của nhân
    HC, HC-2 ở ô bị bỏ trống), trừ chính `holder_order_id`."""
    orphaned: list[int] = []
    for slot in slots:
        result = hc.check(
            yard.projection,
            hc.Remove(source=slot),
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        for claim in result.orphaned:
            holder = claim.holder_order_id
            if holder is not None and holder != holder_order_id:
                orphaned.append(holder)
    return tuple(dict.fromkeys(orphaned))


def reserve(holder_order_id: int, container_id: int, slot: Slot) -> Reservation:
    """Giữ ô `slot` cho lệnh `holder_order_id` của lượt `container_id` (hàm lõi).

    Bên gọi đã khóa block (`lock_container_claim_blocks` với ô `slot`) và dòng
    Container; hàm khóa lại block đích và block của claim cũ (đã giữ thì không chờ).

    - Lệnh đã giữ đúng ô `slot`: giữ nguyên claim và `seq`, không kiểm lại (kiểm lại
      claim `RESERVED` là việc của phần B), trả `rests_on`.
    - Còn lại: cấp `seq` mới (sequence `SEQ_SEQUENCE`), kiểm HC của `Place(RESERVED)`
      trên bãi dự kiến đã loại claim `RESERVED` cũ của chính lệnh. Ô đã có claim khác
      (HC-1, kể cả do một yêu cầu đồng thời) thì 409 `SLOT_TAKEN`; vi phạm HC khác thì
      409 `HC_VIOLATION` kèm `hc_violations`; block không có hay ô ngoài block thì 422 ở
      `target`. Rồi ghi claim mới (xóa claim cũ nếu có) trong một savepoint.
    Trả `Reservation`: `rests_on` (lệnh giữ claim `RESERVED` ngay dưới ô), `orphaned`
    (lệnh giữ claim `RESERVED` tựa lên ô cũ vừa nhả). Bị từ chối thì không ghi gì.
    """
    require_transaction()
    target_block_id = _target_block_id(slot, TARGET_FIELD)
    own = _own_reservations(holder_order_id)
    block_ids = frozenset({target_block_id, *(claim.block_id for claim in own)})
    lock_blocks(block_ids)
    container = containers_services.lock_container(container_id)
    yard = _yard(block_ids)
    own_slots = [_slot_of(claim, yard) for claim in own]
    if own_slots == [slot]:
        return Reservation(rests_on=hc.rests_on(yard.projection, slot))
    _check_slot(yard, slot, TARGET_FIELD)
    without = hc.project(
        yard.projection.blocks,
        [
            claim
            for claim_slot, claim in yard.projection.claims.items()
            if claim_slot not in own_slots
        ],
    )
    seq = _next_seq()
    result = hc.check(
        without,
        hc.Place(
            target=slot,
            container=containers_services.hc_facts(container),
            kind=hc.ClaimKind.RESERVED,
            holder_order_id=holder_order_id,
            seq=seq,
        ),
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    if any(violation.code == hc.HcCode.HC_1 for violation in result.violations):
        raise DomainError(ErrorCode.SLOT_TAKEN, SLOT_TAKEN_MESSAGE.format(slot=slot))
    if result.violations:
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            f"Không giữ được ô {slot} cho container {container.number}.",
            hc_violations=_violation_list(result.violations),
        )
    orphaned = _orphaned_by_vacating(yard, own_slots, holder_order_id)
    with _writes(slot):
        SlotClaim.objects.filter(pk__in=[claim.pk for claim in own]).delete()
        SlotClaim.objects.create(
            block_id=target_block_id,
            kind=hc.ClaimKind.RESERVED.value,
            container_id=container.pk,
            holder_order_id=holder_order_id,
            seq=seq,
            **CLAIM_SLOT.values(slot),
        )
    return Reservation(rests_on=hc.rests_on(without, slot), orphaned=orphaned)


def release_reservation(holder_order_id: int) -> tuple[int, ...]:
    """Xóa claim `RESERVED` của lệnh `holder_order_id` (hàm lõi; không có thì không làm
    gì). Bên gọi đã khóa block của claim (`lock_container_claim_blocks`); hàm khóa lại
    (đã giữ thì không chờ). Trả lệnh giữ claim `RESERVED` đang tựa lên ô vừa nhả
    (`orphaned`, bên gọi tạm dừng các lệnh đó)."""
    require_transaction()
    own = _own_reservations(holder_order_id)
    if not own:
        return ()
    block_ids = frozenset(claim.block_id for claim in own)
    lock_blocks(block_ids)
    yard = _yard(block_ids)
    orphaned = _orphaned_by_vacating(
        yard,
        [_slot_of(claim, yard) for claim in own],
        holder_order_id,
    )
    SlotClaim.objects.filter(pk__in=[claim.pk for claim in own]).delete()
    return orphaned


def _occupied_claim(container_id: int) -> SlotClaim | None:
    return SlotClaim.objects.filter(
        container_id=container_id,
        kind=hc.ClaimKind.OCCUPIED.value,
    ).first()


def mark_leaving(order_id: int, container_id: int) -> tuple[int, ...]:
    """Đánh dấu container sắp rời ô cho lệnh `order_id` (hàm lõi): đặt
    `leaving_order_id` trên claim `OCCUPIED` của lượt. Claim đang rời vẫn chiếm ô
    (HC-1) nhưng không đỡ claim mới phía trên (HC-2).

    Bên gọi đã khóa block của claim và dòng Container (`lock_container_claim_blocks`);
    hàm khóa lại (đã giữ thì không chờ). Lượt không có claim `OCCUPIED` thì 409
    `INVALID_TRANSITION`; claim đã được lệnh khác đánh dấu thì 409
    `CONTAINER_HAS_ORDER` (`ContainerHasOrderError`, kèm id lệnh kia). Cùng lệnh đánh dấu
    lại thì không đổi gì. Trả lệnh giữ claim `RESERVED` ngay trên ô đó (`orphaned`, như
    bỏ trống ô ở HC-2): bên gọi tạm dừng các lệnh đó. Không ghi OperationEvent."""
    require_transaction()
    claim = _occupied_claim(container_id)
    if claim is not None:
        lock_blocks([claim.block_id])
    container = containers_services.lock_container(container_id)
    claim = _occupied_claim(container_id)
    if claim is None:
        raise _not_in_yard(container, "lấy đi")
    if claim.leaving_order_id not in {None, order_id}:
        raise ContainerHasOrderError(claim.leaving_order_id, container.number)
    yard = _yard(frozenset({claim.block_id}))
    if claim.leaving_order_id is None:
        SlotClaim.objects.filter(pk=claim.pk).update(leaving_order_id=order_id)
    return _orphaned_by_vacating(yard, [_slot_of(claim, yard)], order_id)


def clear_leaving(order_id: int, container_id: int) -> None:
    """Gỡ `leaving_order_id` trên claim `OCCUPIED` của lượt, chỉ khi đúng lệnh
    `order_id` đánh dấu (hàm lõi; hủy hay kết thúc lệnh). Lệnh khác đánh dấu hoặc
    không có claim thì không làm gì. Bên gọi đã khóa block và dòng Container. Không ghi
    OperationEvent."""
    require_transaction()
    SlotClaim.objects.filter(
        container_id=container_id,
        kind=hc.ClaimKind.OCCUPIED.value,
        leaving_order_id=order_id,
    ).update(leaving_order_id=None)


def leaving_order_of(container_id: int) -> int | None:
    """Lệnh đang đánh dấu lấy đi trên claim `OCCUPIED` của lượt (`leaving_order_id`);
    None khi chưa có ai đánh dấu hoặc lượt không nằm trong bãi. Chỉ đọc; bên gọi cần
    kết luận đứng vững thì đã khóa block của claim và dòng Container (story 6.5 phần A:
    lệnh xếp tàu bị giữ gắn vào claim nguồn khi container vừa vào bãi)."""
    claim = _occupied_claim(container_id)
    return None if claim is None else claim.leaving_order_id


def leaving_orders(container_ids: Iterable[int]) -> dict[int, int | None]:
    """Như `leaving_order_of` cho nhiều lượt trong một truy vấn: `{container_id:
    leaving_order_id hoặc None}` cho các lượt có claim `OCCUPIED`; lượt không nằm trong
    bãi thì vắng mặt. Danh sách rỗng thì không truy vấn. Chỉ đọc."""
    ids = list(container_ids)
    if not ids:
        return {}
    return dict(
        SlotClaim.objects.filter(
            container_id__in=ids,
            kind=hc.ClaimKind.OCCUPIED.value,
        ).values_list("container_id", "leaving_order_id"),
    )


# ---------------------------------------------------------------------------
# Kiểm lúc phát hành lệnh và block bận (story 4.2 phần B, qua `operations`). Chỉ đọc.
# ---------------------------------------------------------------------------


def reservation_violations(
    holder_order_id: int,
    container_id: int,
    slot: Slot,
) -> tuple[hc.HcViolation, ...]:
    """Vi phạm HC nếu lệnh `holder_order_id` giữ ô `slot` cho lượt `container_id` lúc
    này (hàm lõi; `operations` gọi lúc phát hành, trước `reserve`). Chỉ kiểm, không
    ghi, không cấp `seq`.

    Bên gọi đã khóa block (gồm block của `slot`) và dòng Container; hàm khóa lại (đã
    giữ thì không chờ). Như `reserve`, claim `RESERVED` của chính lệnh được loại khỏi
    bãi dự kiến (kể cả khi đang giữ đúng ô `slot`: kiểm lại claim đó, khác `reserve`).
    Claim kiểm mang `seq` của claim cũ ở đúng ô `slot`, không có thì lớn hơn mọi `seq`
    của các block (claim giữ chỗ mới nhất). Ô đã có claim khác là HC-1. Block không có
    hay ô ngoài block: 422 ở `target`. Trả vi phạm sắp theo số HC (rỗng khi đạt)."""
    require_transaction()
    target_block_id = _target_block_id(slot, TARGET_FIELD)
    own = _own_reservations(holder_order_id)
    block_ids = frozenset({target_block_id, *(claim.block_id for claim in own)})
    lock_blocks(block_ids)
    container = containers_services.lock_container(container_id)
    yard = _yard(block_ids)
    _check_slot(yard, slot, TARGET_FIELD)
    own_slots = {_slot_of(claim, yard): claim for claim in own}
    without = hc.project(
        yard.projection.blocks,
        [
            claim
            for claim_slot, claim in yard.projection.claims.items()
            if claim_slot not in own_slots
        ],
    )
    same = own_slots.get(slot)
    seq = (
        same.seq
        if same is not None and same.seq is not None
        else max(
            (claim.seq or 0 for claim in yard.projection.claims.values()),
            default=0,
        )
        + 1
    )
    result = hc.check(
        without,
        hc.Place(
            target=slot,
            container=containers_services.hc_facts(container),
            kind=hc.ClaimKind.RESERVED,
            holder_order_id=holder_order_id,
            seq=seq,
        ),
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    return result.violations


def reservation_rests_on(holder_order_id: int, slot: Slot) -> tuple[int, ...]:
    """Lệnh mà claim giữ chỗ ở `slot` của lệnh `holder_order_id` sẽ tựa lên (`rests_on`
    của `reserve`, `rules.hc.rests_on`; trừ chính lệnh), hàm lõi: `operations` gọi lúc
    phát hành, trước khi ghi. Khóa lại block của `slot` (bên gọi đã khóa thì không chờ);
    block không có: 422 ở `target`. Không ghi gì."""
    require_transaction()
    block_id = _target_block_id(slot, TARGET_FIELD)
    lock_blocks([block_id])
    yard = _yard(frozenset({block_id}))
    return tuple(
        order_id
        for order_id in hc.rests_on(yard.projection, slot)
        if order_id != holder_order_id
    )


@dataclass(frozen=True, slots=True)
class BuriedState:
    """Chồng của một container trong bãi (story 5.6, chuỗi đảo chuyển): ô của nó
    (`slot`), các claim `OCCUPIED` đè lên nó (`above`, sắp theo tier tăng, kèm dữ kiện
    container và `leaving_order_id`), và bãi dự kiến của block chứa nó
    (`projection`)."""

    slot: Slot
    above: tuple[hc.Claim, ...]
    projection: hc.Projection


def _buried_state(yard: _Yard, claim: SlotClaim) -> BuriedState:
    slot = _slot_of(claim, yard)
    above = hc.buried_under(yard.projection, slot)
    return BuriedState(
        slot=slot,
        above=tuple(yard.projection.claims[other] for other in above),
        projection=yard.projection,
    )


def buried_state(container_id: int) -> BuriedState | None:
    """Chồng của container `container_id` (`BuriedState`) đọc trong khóa block (hàm lõi;
    `operations` gọi lúc phát hành lệnh lấy container đi và lúc áp dụng job chuỗi đảo
    chuyển). None khi container không nằm trong bãi. Bên gọi đã khóa block của claim;
    hàm khóa lại (đã giữ thì không chờ). Không ghi gì."""
    require_transaction()
    claim = _occupied_claim(container_id)
    if claim is None:
        return None
    lock_blocks([claim.block_id])
    yard = _yard(frozenset({claim.block_id}))
    return _buried_state(yard, claim)


def buried_by(container_id: int) -> tuple[Slot, ...]:
    """Ô có container (`OCCUPIED`) đè lên container `container_id` (cùng chồng, tier cao
    hơn; `rules.hc.buried_under`), sắp theo tier (hàm lõi; `buried_state` rút gọn).
    Rỗng khi không bị đè hoặc container không nằm trong bãi. Bên gọi đã khóa block của
    claim; hàm khóa lại (đã giữ thì không chờ). Không ghi gì."""
    state = buried_state(container_id)
    return () if state is None else tuple(claim.slot for claim in state.above)


def busy_blocks(block_ids: Iterable[int]) -> set[int]:
    """Block bận trong `block_ids` (story 4.2 phần B, `BLOCKS_BUSY` của import tồn bãi):
    block có claim `RESERVED` (ô giữ chỗ của lệnh) hoặc claim `OCCUPIED` có
    `leaving_order_id` (container sắp được lệnh lấy đi). Một câu SQL; không có id nào
    thì không truy vấn. Không khóa: bên gọi cần kết luận đứng vững thì khóa block
    trước (`lock_blocks`)."""
    ids = sorted(set(block_ids))
    if not ids:
        return set()
    return set(
        SlotClaim.objects.filter(block_id__in=ids)
        .filter(
            Q(kind=hc.ClaimKind.RESERVED.value) | Q(leaving_order_id__isnull=False),
        )
        .order_by()
        .values_list("block_id", flat=True)
        .distinct(),
    )


# ---------------------------------------------------------------------------
# Bộ chọn ô của lệnh dời container (FR-10, FR-11; story 4.3 phần A, qua `operations`).
# Chỉ đọc, không khóa: kết luận cuối là lúc ghi (`operations.create_transfer`).
# ---------------------------------------------------------------------------

# Trường của 422 khi block, bay hay ô sai.
BLOCK_FIELD = "block"
BAY_FIELD = "bay"
# Mã và câu của ô nguồn trong `violations` (không phải mã HC).
SOURCE_CODE = "SOURCE"
SOURCE_MESSAGE = "Container đang ở ô này."
BLOCK_MISSING = "Block {code} không có trong bãi."
BAY_OUTSIDE = "Bay {bay} nằm ngoài block {code} (block có {bays} bay)."
TIER_OUTSIDE = "Ô {slot} nằm ngoài block {code} (block có {tiers} tier)."
# `leaving_order_id` giả lập trên claim nguồn: lúc ghi, lệnh mới đánh dấu container sắp
# rời (`mark_leaving`) trước khi kiểm ô đích; nhân HC chỉ xét có hay không có giá trị.
_SIMULATED_ORDER_ID = 0


class SlotState(StrEnum):
    """Ô trong bộ chọn ô: trống, có container, đang giữ chỗ, hay là ô nguồn (container
    đang dời nằm ở đây)."""

    EMPTY = "EMPTY"
    OCCUPIED = "OCCUPIED"
    RESERVED = "RESERVED"
    SOURCE = "SOURCE"


@dataclass(frozen=True, slots=True)
class SlotIssue:
    """Một lý do ô không đạt: mã HC (`HC-1`…) và câu của nhân HC, hoặc `SOURCE` (ô
    nguồn); `operations` thêm mã của mình (lệnh phía dưới đang tạm dừng)."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class SlotEvaluation:
    """Đánh giá một ô đích cho lệnh dời container: trạng thái ô, các lý do không đạt
    (rỗng là đạt), và lệnh giữ claim `RESERVED` ngay dưới (`rests_on`: lệnh mới sẽ phụ
    thuộc lệnh đó). `warning`: câu cảnh báo do `operations` thêm (vẫn chọn được ô)."""

    slot: Slot
    state: SlotState
    violations: tuple[SlotIssue, ...]
    rests_on: int | None
    warning: str | None = None

    @property
    def eligible(self) -> bool:
        return not self.violations


@dataclass(frozen=True, slots=True)
class BayEvaluation:
    """Đánh giá mọi ô của một bay (mọi row, mọi tier tới số tier của block; sắp theo
    row rồi tier) cho container `container` đang ở ô `source`."""

    container: containers_services.VisitLabel
    source: Slot
    block_code: str
    bay: int
    rows: int
    tiers: int
    tier_limit: int
    slots: tuple[SlotEvaluation, ...]


@dataclass(frozen=True, slots=True)
class UnplacedBayEvaluation:
    """Như `BayEvaluation`, cho lệnh có container chưa vào bãi (story 6.3: dòng dỡ của
    kế hoạch tàu): không có ô nguồn."""

    container: containers_services.VisitLabel
    block_code: str
    bay: int
    rows: int
    tiers: int
    tier_limit: int
    slots: tuple[SlotEvaluation, ...]


@dataclass(frozen=True, slots=True)
class _Simulation:
    """Bãi dự kiến như lúc ghi: claim nguồn của container có `leaving_order_id`; claim
    `RESERVED` mới mang `seq` lớn hơn mọi `seq` đang có. `facts`: dữ kiện HC của
    container cho `Place(RESERVED)`. `source` None khi container chưa vào bãi."""

    container: containers_services.VisitLabel
    source: Slot | None
    facts: ContainerFacts
    projection: hc.Projection
    seq: int


def _visit_label(container_id: int) -> containers_services.VisitLabel:
    label = containers_services.visit_labels([container_id]).get(container_id)
    if label is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return label


def _simulate(
    label: containers_services.VisitLabel,
    target_block_id: int,
    *,
    holder_order_id: int | None = None,
    leaving: bool = True,
) -> _Simulation:
    """Bãi dự kiến của block đích và block nguồn, đọc không khóa. Lượt không nằm trong
    bãi: 409 `INVALID_TRANSITION`. Claim nguồn vừa đổi giữa hai câu đọc: 409
    `CONFLICT_RETRY`.

    Mặc định (lệnh mới của bộ chọn ô dời container): claim nguồn đánh dấu đang rời.
    Cho lệnh có sẵn (story 4.7): `holder_order_id` bỏ claim `RESERVED` của chính lệnh
    khỏi bãi dự kiến (như `reserve`); `leaving` False thì không đánh dấu claim nguồn."""
    claim = _occupied_claim(label.id)
    if claim is None:
        raise _not_in_yard_error(label.number, label.stage, "dời")
    yard = _yard_of(catalog_services.block_snapshots({target_block_id, claim.block_id}))
    if claim.block_id not in yard.blocks:
        raise DomainError(ErrorCode.CONFLICT_RETRY)
    source = _slot_of(claim, yard)
    current = yard.projection.claims.get(source)
    if current is None or current.container.container_id != label.id:
        raise DomainError(ErrorCode.CONFLICT_RETRY)
    claims = [
        replace(other, leaving_order_id=_SIMULATED_ORDER_ID)
        if leaving and other.slot == source
        else other
        for other in yard.projection.claims.values()
        if not (
            holder_order_id is not None
            and other.kind is hc.ClaimKind.RESERVED
            and other.holder_order_id == holder_order_id
        )
    ]
    return _Simulation(
        container=label,
        source=source,
        facts=current.container,
        projection=hc.project(yard.projection.blocks, claims),
        seq=max((other.seq or 0 for other in claims), default=0) + 1,
    )


def _simulate_unplaced(
    label: containers_services.VisitLabel,
    target_block_id: int,
    holder_order_id: int,
) -> _Simulation:
    """Bãi dự kiến của block đích cho lệnh `holder_order_id` có container chưa vào bãi
    (story 6.3), đọc không khóa: bỏ claim `RESERVED` của chính lệnh (như `reserve`),
    không có ô nguồn; dữ kiện HC của container đọc từ `containers` (như `reserve`)."""
    yard = _yard_of(catalog_services.block_snapshots({target_block_id}))
    facts = containers_services.hc_facts_for([label.id]).get(label.id)
    if facts is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    claims = [
        other
        for other in yard.projection.claims.values()
        if not (
            other.kind is hc.ClaimKind.RESERVED
            and other.holder_order_id == holder_order_id
        )
    ]
    return _Simulation(
        container=label,
        source=None,
        facts=facts,
        projection=hc.project(yard.projection.blocks, claims),
        seq=max((other.seq or 0 for other in claims), default=0) + 1,
    )


def _evaluate(simulation: _Simulation, slot: Slot) -> SlotEvaluation:
    """Đánh giá một ô nằm trong block (bên gọi đã kiểm `hc.slot_error`): ô nguồn không
    đạt; ô khác kiểm `Place(RESERVED)` của container trên bãi dự kiến như lúc ghi."""
    if simulation.source is not None and slot == simulation.source:
        return SlotEvaluation(
            slot=slot,
            state=SlotState.SOURCE,
            violations=(SlotIssue(code=SOURCE_CODE, message=SOURCE_MESSAGE),),
            rests_on=None,
        )
    projection = simulation.projection
    occupant = projection.claims.get(slot)
    result = hc.check(
        projection,
        hc.Place(
            target=slot,
            container=simulation.facts,
            kind=hc.ClaimKind.RESERVED,
            seq=simulation.seq,
        ),
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    below = hc.rests_on(projection, slot)
    return SlotEvaluation(
        slot=slot,
        state=SlotState.EMPTY if occupant is None else SlotState(occupant.kind.value),
        violations=tuple(
            SlotIssue(code=violation.code.value, message=violation.message)
            for violation in result.violations
        ),
        rests_on=below[0] if below else None,
    )


def evaluate_slots(container_id: int, block_code: str, bay: int) -> BayEvaluation:
    """Đánh giá mọi ô của bay `bay` ở block `block_code` làm ô đích dời container
    `container_id` (bộ chọn ô, FR-10). Chỉ đọc, không khóa, không ghi.

    Giả lập đúng cái lúc ghi sẽ kiểm (`reservation_violations` sau `mark_leaving`):
    claim nguồn có `leaving_order_id` (không đỡ ô phía trên, HC-2), claim `RESERVED` mới
    mang `seq` lớn hơn mọi `seq` đang có. Ô nguồn: `SOURCE`, không đạt ("Container đang
    ở ô này."). Mỗi ô có `rests_on` (lệnh giữ claim `RESERVED` ngay dưới, nếu có).

    Lượt không có: 404. Mã block không có (không phân biệt hoa thường): 422 ở `block`.
    Bay ngoài block: 422 ở `bay`. Lượt không nằm trong bãi: 409 `INVALID_TRANSITION`.
    """
    return _evaluate_bay(_visit_label(container_id), block_code, bay)


def evaluate_order_slots(
    order_id: int,
    container_id: int,
    block_code: str,
    bay: int,
    *,
    leaving: bool,
) -> BayEvaluation:
    """Như `evaluate_slots`, cho ô đích mới của lệnh có sẵn `order_id` (story 4.7, bộ
    chọn ô của "Chọn ô mới"). Chỉ đọc, không khóa, không ghi.

    Claim `RESERVED` của chính lệnh bị bỏ khỏi bãi dự kiến, như `reserve` lúc ghi: ô
    đích cũ hiện trống, không vướng HC-1. Claim nguồn chỉ đánh dấu đang rời khi
    `leaving` (loại lệnh lấy container khỏi ô, bên gọi quyết). Cùng lỗi với
    `evaluate_slots`."""
    return _evaluate_bay(
        _visit_label(container_id),
        block_code,
        bay,
        holder_order_id=order_id,
        leaving=leaving,
    )


def _block_id_of(block_code: str) -> tuple[str, int]:
    """Mã block chuẩn hóa (không phân biệt hoa thường) và id; không có: 422 ở
    `block`."""
    code = block_code.strip().upper() if block_code.isascii() else block_code
    block_id = catalog_services.find_block_id(code)
    if block_id is None:
        raise _field_error(BLOCK_FIELD, BLOCK_MISSING.format(code=code))
    return code, block_id


def _bay_slots(
    simulation: _Simulation,
    code: str,
    bay: int,
) -> tuple[layout_rules.BlockLayout, tuple[SlotEvaluation, ...]]:
    """Bố cục của block và đánh giá mọi ô của bay (row rồi tier); bay ngoài block: 422
    ở `bay`."""
    layout = simulation.projection.blocks[code]
    if not MIN_NUMBER <= bay <= layout.bays:
        raise _field_error(
            BAY_FIELD,
            BAY_OUTSIDE.format(bay=bay, code=code, bays=layout.bays),
        )
    return layout, tuple(
        _evaluate(simulation, Slot(code, bay, row, tier))
        for row in range(MIN_NUMBER, layout.rows + 1)
        for tier in range(MIN_NUMBER, layout.tiers + 1)
    )


def _evaluate_bay(
    label: containers_services.VisitLabel,
    block_code: str,
    bay: int,
    *,
    holder_order_id: int | None = None,
    leaving: bool = True,
) -> BayEvaluation:
    code, block_id = _block_id_of(block_code)
    simulation = _simulate(
        label,
        block_id,
        holder_order_id=holder_order_id,
        leaving=leaving,
    )
    layout, slots = _bay_slots(simulation, code, bay)
    assert simulation.source is not None  # `_simulate` luôn có ô nguồn
    return BayEvaluation(
        container=label,
        source=simulation.source,
        block_code=code,
        bay=bay,
        rows=layout.rows,
        tiers=layout.tiers,
        tier_limit=layout.tier_limit,
        slots=slots,
    )


def evaluate_unplaced_order_slots(
    order_id: int,
    container_id: int,
    block_code: str,
    bay: int,
) -> UnplacedBayEvaluation:
    """Như `evaluate_order_slots`, cho lệnh `order_id` có container chưa vào bãi (story
    6.3: bộ chọn ô của dòng dỡ trong kế hoạch tàu; container còn trên tàu nên không có
    claim nguồn). Chỉ đọc, không khóa, không ghi.

    Bãi dự kiến của block đích bỏ claim `RESERVED` của chính lệnh (ô đích cũ hiện
    trống); `Place(RESERVED)` dùng dữ kiện HC của container (như `reserve`); không có
    ô `SOURCE`. Lượt không có: 404. Block không có: 422 ở `block`; bay ngoài block: 422
    ở `bay`."""
    label = _visit_label(container_id)
    code, block_id = _block_id_of(block_code)
    simulation = _simulate_unplaced(label, block_id, order_id)
    layout, slots = _bay_slots(simulation, code, bay)
    return UnplacedBayEvaluation(
        container=label,
        block_code=code,
        bay=bay,
        rows=layout.rows,
        tiers=layout.tiers,
        tier_limit=layout.tier_limit,
        slots=slots,
    )


def evaluate_unplaced_order_slot(
    order_id: int,
    container_id: int,
    slot: Slot,
    *,
    field: str = SLOT_FIELD,
) -> SlotEvaluation:
    """Bản một ô của `evaluate_unplaced_order_slots` (mã ô gõ tay). Lượt không có: 404.
    Block không có, hoặc bay, row, tier ngoài block: 422 ở `field`."""
    label = _visit_label(container_id)
    block_id = check_slot_in_yard(slot, field)
    return _evaluate(_simulate_unplaced(label, block_id, order_id), slot)


def check_slot_in_yard(slot: Slot, field: str) -> int:
    """Ô nằm trong bãi (bộ chọn ô và lúc tạo lệnh dời container dùng chung): block có
    trong bãi, bay, row, tier không vượt bố cục; sai thì 422 ở `field` kèm câu. Trả id
    block. Chỉ đọc, không khóa."""
    block_id = catalog_services.find_block_id(slot.block_code)
    block = (
        None
        if block_id is None
        else catalog_services.block_snapshots([block_id]).get(block_id)
    )
    if block_id is None or block is None:
        raise _field_error(field, BLOCK_MISSING.format(code=slot.block_code))
    projection = hc.project({block.code: block.layout}, [])
    if (message := hc.slot_error(projection, slot)) is not None:
        raise _field_error(field, message)
    if slot.tier > block.layout.tiers:
        raise _field_error(
            field,
            TIER_OUTSIDE.format(
                slot=slot,
                code=slot.block_code,
                tiers=block.layout.tiers,
            ),
        )
    return block_id


def evaluate_slot(
    container_id: int,
    slot: Slot,
    *,
    field: str = SLOT_FIELD,
) -> SlotEvaluation:
    """Bản một ô của `evaluate_slots` (mã ô gõ tay ở bộ chọn ô), cùng logic. Lượt không
    có: 404. Block không có, hoặc bay, row, tier ngoài block: 422 ở `field`
    (`check_slot_in_yard`). Lượt không nằm trong bãi: 409 `INVALID_TRANSITION`."""
    label = _visit_label(container_id)
    block_id = check_slot_in_yard(slot, field)
    return _evaluate(_simulate(label, block_id), slot)


def evaluate_order_slot(
    order_id: int,
    container_id: int,
    slot: Slot,
    *,
    leaving: bool,
    field: str = SLOT_FIELD,
) -> SlotEvaluation:
    """Bản một ô của `evaluate_order_slots` (mã ô gõ tay), cùng logic và lỗi với
    `evaluate_slot`."""
    label = _visit_label(container_id)
    block_id = check_slot_in_yard(slot, field)
    simulation = _simulate(
        label,
        block_id,
        holder_order_id=order_id,
        leaving=leaving,
    )
    return _evaluate(simulation, slot)


def buried_state_now(container_id: int) -> BuriedState | None:
    """Bản chỉ đọc, không khóa của `buried_state`; None khi không nằm trong bãi."""
    return buried_states_now([container_id]).get(container_id)


def buried_states_now(container_ids: Iterable[int]) -> dict[int, BuriedState]:
    """`buried_state_now` cho nhiều lượt: đọc claim rồi bãi dự kiến của mọi block liên
    quan một lần; lượt không nằm trong bãi thì không có khóa. Chỉ đọc, không khóa."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    claims = list(
        SlotClaim.objects.filter(
            container_id__in=ids,
            kind=hc.ClaimKind.OCCUPIED.value,
        ),
    )
    if not claims:
        return {}
    yard = _yard_of(
        catalog_services.block_snapshots({claim.block_id for claim in claims}),
    )
    return {
        claim.container_id: _buried_state(yard, claim)
        for claim in claims
        if claim.block_id in yard.blocks
    }


def buried_now(container_id: int) -> tuple[Slot, ...]:
    """Bản chỉ đọc, không khóa của `buried_by`: ô có container đè lên container
    `container_id`; rỗng khi không bị đè hoặc không nằm trong bãi."""
    state = buried_state_now(container_id)
    return () if state is None else tuple(claim.slot for claim in state.above)


def claim_kind_at(slot: Slot) -> hc.ClaimKind | None:
    """Loại claim đang ở ô `slot` (None khi trống hoặc block không có). Chỉ đọc; bên
    gọi đã khóa block thì kết quả đứng vững tới hết transaction."""
    block_id = catalog_services.find_block_id(slot.block_code)
    if block_id is None:
        return None
    kind = (
        SlotClaim.objects.filter(block_id=block_id, **CLAIM_SLOT.lookup(slot))
        .values_list("kind", flat=True)
        .first()
    )
    return None if kind is None else hc.ClaimKind(kind)


def reserved_holder_at(slot: Slot) -> int | None:
    """Id lệnh giữ claim `RESERVED` ở ô `slot` (None khi ô trống, có claim `OCCUPIED`
    hoặc block không có; story 4.9: lệnh bị tạm dừng khi sửa tồn bãi đặt container vào
    ô này). Một câu SQL sau khi tra id block. Chỉ đọc: đọc trước khi khóa để khóa dòng
    lệnh theo thứ tự AD-28, rồi đọc lại sau khi khóa block (kết quả đứng vững tới hết
    transaction)."""
    block_id = catalog_services.find_block_id(slot.block_code)
    if block_id is None:
        return None
    return (
        SlotClaim.objects.filter(
            block_id=block_id,
            kind=hc.ClaimKind.RESERVED.value,
            **CLAIM_SLOT.lookup(slot),
        )
        .values_list("holder_order_id", flat=True)
        .first()
    )


# ---------------------------------------------------------------------------
# Đếm chiếm ô cho tổng quan bãi (FR-09, màn D1; story 2.7). Chỉ đọc.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Occupancy:
    """Số claim `OCCUPIED` theo mã block (`blocks`) và theo bay của từng block
    (`bays[mã block][bay]`). Block hay bay không có container thì không có khóa."""

    blocks: dict[str, int]
    bays: dict[str, dict[int, int]]


def occupancy_by_block(container_ids: QuerySet | None = None) -> Occupancy:
    """Đếm claim `OCCUPIED` (không tính `RESERVED`) theo block và theo `(block, bay)`.

    `container_ids` (subquery id lượt, vd. `containers.services.matching_container_ids`)
    thì chỉ đếm claim của các lượt đó. Hai câu GROUP BY và một câu đọc mã block (qua
    `catalog.services`), không nạp từng claim: số câu SQL không phụ thuộc số container.
    Không khóa: số đếm là ảnh chụp lúc đọc (bên gọi cần các câu khớp nhau thì chạy
    trong một transaction REPEATABLE READ). Block không đọc được mã (khi các câu không
    cùng một snapshot) thì bỏ qua, không lỗi.
    """
    claims = SlotClaim.objects.filter(kind=hc.ClaimKind.OCCUPIED.value)
    if container_ids is not None:
        claims = claims.filter(container_id__in=container_ids)
    per_block = {
        row["block_id"]: row["count"]
        for row in claims.order_by().values("block_id").annotate(count=Count("pk"))
    }
    if not per_block:
        return Occupancy(blocks={}, bays={})
    per_bay = claims.order_by().values("block_id", "bay").annotate(count=Count("pk"))
    codes = {
        block_id: block.code
        for block_id, block in catalog_services.block_snapshots(per_block).items()
    }
    bays: dict[str, dict[int, int]] = {}
    for row in per_bay:
        if (code := codes.get(row["block_id"])) is not None:
            bays.setdefault(code, {})[row["bay"]] = row["count"]
    return Occupancy(
        blocks={
            codes[block_id]: count
            for block_id, count in per_block.items()
            if block_id in codes
        },
        bays=bays,
    )


# ---------------------------------------------------------------------------
# Dải bay và mặt cắt của một block (FR-09, màn D2; story 2.8). Chỉ đọc.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BayCount:
    """Số claim của một bay: container đang nằm (`OCCUPIED`), ô giữ chỗ (`RESERVED`)."""

    occupied: int = 0
    reserved: int = 0


@dataclass(frozen=True, slots=True)
class BayClaim:
    """Một claim của một bay, ở ô (`row`, `tier`) của bay đó.

    `holder_order_id` chỉ có ở `RESERVED`. `container_id` là lượt đang nằm ở ô
    (`OCCUPIED`) hoặc lượt được giữ chỗ (`RESERVED`). `leaving_order_id` (story 4.3)
    chỉ có ở `OCCUPIED`: lệnh đang đánh dấu lấy container đi.
    """

    row: int
    tier: int
    kind: hc.ClaimKind
    container_id: int
    holder_order_id: int | None
    leaving_order_id: int | None = None


def bay_counts(block_id: int) -> dict[int, BayCount]:
    """Số claim `OCCUPIED` và `RESERVED` theo bay của block `block_id`, một câu GROUP BY
    (không nạp từng claim). Bay không có claim nào thì không có khóa. Không khóa: bên
    gọi cần khớp với các câu khác thì chạy trong một transaction REPEATABLE READ."""
    rows = (
        SlotClaim.objects.filter(block_id=block_id)
        .order_by()
        .values_list("bay", "kind")
        .annotate(count=Count("pk"))
    )
    counts: dict[int, dict[str, int]] = {}
    for bay, kind, count in rows:
        counts.setdefault(bay, {})[kind] = count
    return {
        bay: BayCount(
            occupied=kinds.get(hc.ClaimKind.OCCUPIED.value, 0),
            reserved=kinds.get(hc.ClaimKind.RESERVED.value, 0),
        )
        for bay, kinds in sorted(counts.items())
    }


def bay_claims(block_id: int, bay: int) -> list[BayClaim]:
    """Mọi claim của bay `bay` trong block `block_id`, sắp theo row rồi tier; một câu
    SQL. Trả đúng như CSDL (unique ô bảo đảm một claim mỗi ô). Không khóa."""
    rows = (
        SlotClaim.objects.filter(block_id=block_id, bay=bay)
        .order_by("row", "tier")
        .values_list(
            "row",
            "tier",
            "kind",
            "container_id",
            "holder_order_id",
            "leaving_order_id",
        )
    )
    return [
        BayClaim(
            row=row,
            tier=tier,
            kind=hc.ClaimKind(kind),
            container_id=container_id,
            holder_order_id=holder_order_id,
            leaving_order_id=leaving_order_id,
        )
        for row, tier, kind, container_id, holder_order_id, leaving_order_id in rows
    ]


# ---------------------------------------------------------------------------
# Vị trí hiện tại của container cho tra cứu container (FR-18, màn D7; story 2.9).
# Chỉ đọc.
# ---------------------------------------------------------------------------


def occupied_slots(container_ids: Iterable[int]) -> dict[int, Slot]:
    """Ô của claim `OCCUPIED` hiện tại theo id lượt (lượt không nằm ở ô nào thì không có
    khóa; claim `RESERVED` không tính). Hai câu SQL dù bao nhiêu lượt: claim, rồi mã
    block (qua `catalog.services`); không có id nào thì không truy vấn, không có claim
    nào thì một câu. Không khóa: bên gọi cần khớp với các câu khác thì chạy trong một
    transaction REPEATABLE READ. Block không đọc được mã thì bỏ qua."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = list(
        SlotClaim.objects.filter(
            kind=hc.ClaimKind.OCCUPIED.value,
            container_id__in=ids,
        ).values_list("container_id", "block_id", *CLAIM_SLOT.columns),
    )
    if not rows:
        return {}
    codes = {
        block_id: block.code
        for block_id, block in catalog_services.block_snapshots(
            {row[1] for row in rows},
        ).items()
    }
    return {
        container_id: Slot(codes[block_id], bay, row, tier)
        for container_id, block_id, bay, row, tier in rows
        if block_id in codes
    }
