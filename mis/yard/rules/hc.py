"""Nhân kiểm 8 ràng buộc cứng HC-1 … HC-8 (PRD §5.3, AD-5; story 2.4).

Một nhân dùng chung cho mọi thao tác gán ô: `place`/`move`/`remove` của
`yard.services` (story 2.5), seed, import, và sau này bộ tối ưu, luật dự phòng.

- `project()` dựng bãi dự kiến (`Projection`) từ bố cục các block và các claim
  `OCCUPIED` + `RESERVED`. Không nơi nào khác dựng bãi dự kiến.
- `check()` trả vi phạm HC của **trạng thái sau** một thay đổi (`Place`, `Move`,
  `Remove`) cùng các claim `orphaned`; `apply()` trả bãi dự kiến sau thay đổi đó (để
  đánh giá cộng dồn một lô ở các epic sau). Cả hai không sửa bãi dự kiến đầu vào.
- `check_sequence()` (story 5.6) đánh giá một chuỗi thay đổi có thứ tự (chuỗi đảo
  chuyển): `check()` rồi `apply()` từng bước, trả bước vi phạm đầu tiên.
- `rests_on()` (story 4.2) trả lệnh giữ claim `RESERVED` ngay dưới một ô (claim giữ
  chỗ ở ô đó tựa lên claim kia); `buried_under()` (phần B) trả các ô `OCCUPIED` đang đè
  lên một ô.
- `slot_error()` là câu tiếng Việt cho ô nằm ngoài block (block không có, bay hay row
  vượt kích thước). Tier vượt không phải lỗi này mà là HC-3.
- `layout_violations()` (story 2.5) xét claim đang có của một block theo bố cục mới
  (D9): ngoài kích thước, HC-3, HC-4, HC-5, HC-6.
- `claim_violations()` (story 3.4) kiểm lại một claim đang có
  (`yard.services.revalidate` khi dữ kiện container đổi).
- `existing_violations()` (story 2.6) kiểm toàn bãi: mọi claim đang có, đủ 8 HC (test,
  dữ liệu mẫu).

Cách đọc bãi:
- `check()` chỉ xét phần thay đổi chạm tới: ô đích, và ô ngay trên ô bị bỏ trống (ô
  nhấc, nguồn của dời). Vi phạm có sẵn ở chỗ khác không làm hỏng thay đổi không liên
  quan. Mọi HC áp dụng được đều được xét; kết quả sắp theo số HC, mỗi mã tối đa một
  mục, riêng HC-2 có thể có hai (đích lơ lửng, và nguồn bỏ lại container lơ lửng).
- Claim `OCCUPIED` có `leaving_order_id` (container sắp rời) vẫn chiếm ô (HC-1) nhưng
  không đỡ claim mới phía trên (HC-2). Claim `RESERVED` chỉ đỡ claim `RESERVED` ngay
  trên có `seq` lớn hơn (giữ chỗ sau); không đỡ claim `OCCUPIED`.
- Bỏ trống một ô mà ô ngay trên có `OCCUPIED` (kể cả đang rời) là HC-2; có `RESERVED`
  thì claim đó vào `orphaned` (bên gọi tạm dừng lệnh giữ chỗ ấy), không phải vi phạm.
- Ô đích đang là `RESERVED` của chính `holder_order_id` của thay đổi thì claim mới thay
  claim giữ chỗ đó tại chỗ, không phải HC-1.

Luật theo từng HC nằm ở docstring của hàm `_hc*` tương ứng. Lỗi của người gọi (block
không có trong bãi dự kiến, bay hay row ngoài block, ô nguồn không có claim, dời tới
chính nguồn, `RESERVED` thiếu `seq`) là ValueError.

Python thuần (AD-2): không django, không CSDL, không đọc giờ hay setting. VGM tối đa
(`MIS_MAX_VGM_KG`) do `yard.services` truyền vào `check()`.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING

from mis.catalog.rules.layout import BLOCK_CODES
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone
from mis.catalog.rules.layout import block_position
from mis.catalog.rules.layout import is_block_code
from mis.common.rules.slot import MAX_NUMBER
from mis.common.rules.slot import MIN_NUMBER
from mis.common.rules.slot import Slot

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping

    from mis.catalog.rules.layout import BlockLayout
    from mis.containers.rules.facts import ContainerFacts


class ClaimKind(StrEnum):
    """Loại claim: container đang nằm ở ô, hoặc ô được giữ cho một lệnh."""

    OCCUPIED = "OCCUPIED"
    RESERVED = "RESERVED"


class HcCode(StrEnum):
    """Mã ràng buộc cứng (PRD §5.3), dùng trong `hc_violations` của 409."""

    HC_1 = "HC-1"
    HC_2 = "HC-2"
    HC_3 = "HC-3"
    HC_4 = "HC-4"
    HC_5 = "HC-5"
    HC_6 = "HC-6"
    HC_7 = "HC-7"
    HC_8 = "HC-8"


_HC_ORDER = {code: index for index, code in enumerate(HcCode)}

# Nhãn tiếng Việt của hướng hàng: của block (HC-4 "khu …") và của container ("hàng …").
_DIRECTION_LABELS = {
    BlockDirection.EXPORT: "xuất",
    BlockDirection.IMPORT: "nhập",
    BlockDirection.EMPTY: "rỗng",
}
_UNKNOWN_IMDG_CLASS = "chưa rõ"


def _require_seq(kind: ClaimKind, seq: int | None) -> None:
    if kind == ClaimKind.RESERVED and seq is None:
        msg = "Claim RESERVED phải có seq (yard.services cấp)."
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Claim:
    """Một claim trên một ô.

    - `seq`: thứ tự tạo do `yard.services` cấp; bắt buộc với `RESERVED` (HC-2).
    - `holder_order_id`: lệnh giữ ô (HC-1 cho phép chính lệnh đó đổi claim tại chỗ).
    - `leaving_order_id`: lệnh dời hoặc lấy container đi đang chờ (chỉ có nghĩa với
      `OCCUPIED`): vẫn chiếm ô, không đỡ claim mới phía trên.
    """

    slot: Slot
    container: ContainerFacts
    kind: ClaimKind
    seq: int | None = None
    holder_order_id: int | None = None
    leaving_order_id: int | None = None

    def __post_init__(self) -> None:
        _require_seq(self.kind, self.seq)


@dataclass(frozen=True, slots=True)
class Projection:
    """Bãi dự kiến: bố cục theo mã block và claim theo ô (mỗi ô tối đa một claim).

    Chỉ dựng qua `project()` hoặc `apply()`; hai mapping chỉ đọc."""

    blocks: Mapping[str, BlockLayout]
    claims: Mapping[Slot, Claim]


@dataclass(frozen=True, slots=True)
class Place:
    """Đặt một claim mới vào ô `target`. Chỉ `RESERVED` cần `seq`."""

    target: Slot
    container: ContainerFacts
    kind: ClaimKind
    holder_order_id: int | None = None
    seq: int | None = None

    def __post_init__(self) -> None:
        _require_seq(self.kind, self.seq)


@dataclass(frozen=True, slots=True)
class Move:
    """Dời claim ở `source` sang `target`.

    Claim tới đích giữ nguyên container, loại, `seq`, `holder_order_id`; bỏ
    `leaving_order_id` (container đã rời chỗ cũ). `holder_order_id` của `Move` là lệnh
    thực hiện việc dời: đích là `RESERVED` của lệnh đó thì được đổi tại chỗ (HC-1).
    """

    source: Slot
    target: Slot
    holder_order_id: int | None = None

    def __post_init__(self) -> None:
        if self.source == self.target:
            msg = f"Ô đích trùng ô nguồn {self.source}."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Remove:
    """Nhấc claim ở `source` khỏi bãi (lấy container ra, hoặc bỏ một ô giữ chỗ)."""

    source: Slot


type Change = Place | Move | Remove


@dataclass(frozen=True, slots=True)
class HcViolation:
    """Một vi phạm: mã HC và câu tiếng Việt "Vi phạm HC-n: …"."""

    code: HcCode
    message: str


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Kết quả `check()`: vi phạm sắp theo số HC, và claim `RESERVED` mất chỗ tựa."""

    violations: tuple[HcViolation, ...]
    orphaned: tuple[Claim, ...]

    @property
    def ok(self) -> bool:
        """Không có vi phạm nào (`orphaned` không tính là vi phạm)."""
        return not self.violations


@dataclass(frozen=True, slots=True)
class _Resolved:
    """Thay đổi đã đối chiếu với bãi dự kiến.

    - `new_claim`: claim ở ô đích sau thay đổi (None với `Remove`).
    - `source`: ô bị bỏ trống (None với `Place`).
    - `occupant`: claim đang ở ô đích trước thay đổi.
    - `replaces_occupant`: `occupant` là `RESERVED` của chính lệnh, được đổi tại chỗ.
    """

    new_claim: Claim | None
    source: Slot | None
    occupant: Claim | None
    replaces_occupant: bool


# ---------------------------------------------------------------------------
# Dựng bãi dự kiến.
# ---------------------------------------------------------------------------


def project(blocks: Mapping[str, BlockLayout], claims: Iterable[Claim]) -> Projection:
    """Bãi dự kiến từ bố cục các block (theo mã) và các claim `OCCUPIED` + `RESERVED`.

    Hai claim cùng ô, hoặc claim thuộc block không có trong `blocks`, là ValueError.
    Không kiểm HC của các claim đã có. Đầu vào được chép, sửa sau không ảnh hưởng.
    """
    layouts = dict(blocks)
    by_slot: dict[Slot, Claim] = {}
    for claim in claims:
        code = claim.slot.block_code
        if code not in layouts:
            msg = (
                f"Claim ở ô {claim.slot} thuộc block {code}, "
                "không có trong bãi dự kiến."
            )
            raise ValueError(msg)
        if claim.slot in by_slot:
            msg = f"Hai claim cùng ô {claim.slot}."
            raise ValueError(msg)
        by_slot[claim.slot] = claim
    return Projection(
        blocks=MappingProxyType(layouts),
        claims=MappingProxyType(by_slot),
    )


def slot_error(projection: Projection, slot: Slot) -> str | None:
    """Câu tiếng Việt khi ô nằm ngoài block: block không có trong bãi dự kiến, hoặc bay
    hay row vượt kích thước block. None khi ô nằm trong block (tier không xét ở đây:
    tier vượt là HC-3)."""
    layout = projection.blocks.get(slot.block_code)
    if layout is None:
        return f"Block {slot.block_code} không có trong bãi."
    if slot.bay > layout.bays or slot.row > layout.rows:
        return (
            f"Ô {slot} nằm ngoài block {slot.block_code} "
            f"(block có {layout.bays} bay, {layout.rows} row)."
        )
    return None


# ---------------------------------------------------------------------------
# Áp dụng và kiểm một thay đổi.
# ---------------------------------------------------------------------------


def apply(projection: Projection, change: Change) -> Projection:
    """Bãi dự kiến sau `change`; không kiểm HC (gọi `check()` trước).

    Claim `orphaned` vẫn nằm lại trong bãi (bên gọi quyết định). Ô đích đang có claim
    khác (HC-1) là ValueError, vì bãi dự kiến không chứa được hai claim một ô.
    """
    resolved = _resolve(projection, change)
    claims = dict(projection.claims)
    if resolved.source is not None:
        del claims[resolved.source]
    new_claim = resolved.new_claim
    if new_claim is not None:
        if resolved.occupant is not None and not resolved.replaces_occupant:
            msg = f"Ô {new_claim.slot} đã có claim (HC-1): gọi check() trước apply()."
            raise ValueError(msg)
        claims[new_claim.slot] = new_claim
    # Bố cục không đổi: dùng chung mapping chỉ đọc của bãi đầu vào.
    return Projection(blocks=projection.blocks, claims=MappingProxyType(claims))


@dataclass(frozen=True, slots=True)
class SequenceViolation:
    """Bước vi phạm đầu tiên của một chuỗi thay đổi có thứ tự (`check_sequence`):
    vị trí (từ 0), thay đổi đó và các vi phạm HC của nó."""

    index: int
    change: Change
    violations: tuple[HcViolation, ...]


def check_sequence(
    projection: Projection,
    changes: Iterable[Change],
    *,
    max_vgm_kg: int,
) -> SequenceViolation | None:
    """Đánh giá một chuỗi thay đổi có thứ tự (chuỗi đảo chuyển, story 5.6; AD-13):
    `check()` rồi `apply()` lần lượt từng bước trên bãi dự kiến đã cộng dồn các bước
    trước. Trả bước vi phạm đầu tiên (một bước vi phạm là loại cả chuỗi); None khi mọi
    bước đạt. Lỗi của người gọi ở một bước (ô ngoài block, ô nguồn không có claim) là
    ValueError, như `check()`. Không sửa `projection`."""
    current = projection
    for index, change in enumerate(changes):
        result = check(current, change, max_vgm_kg=max_vgm_kg)
        if result.violations:
            return SequenceViolation(
                index=index,
                change=change,
                violations=result.violations,
            )
        current = apply(current, change)
    return None


def check(projection: Projection, change: Change, *, max_vgm_kg: int) -> CheckResult:
    """Vi phạm HC của trạng thái sau `change`, và claim `RESERVED` mất chỗ tựa.

    `max_vgm_kg` là VGM tối đa của HC-8 (setting `MIS_MAX_VGM_KG`, do `yard.services`
    truyền vào). Cùng đầu vào luôn cho cùng kết quả; không sửa `projection`.
    """
    resolved = _resolve(projection, change)

    def after(slot: Slot) -> Claim | None:
        """Claim ở `slot` trong trạng thái sau (không dựng lại cả bãi)."""
        if resolved.new_claim is not None and slot == resolved.new_claim.slot:
            return resolved.new_claim
        if slot == resolved.source:
            return None
        return projection.claims.get(slot)

    violations: list[HcViolation] = []
    orphaned: list[Claim] = []
    new_claim = resolved.new_claim
    if new_claim is not None:
        layout = projection.blocks[new_claim.slot.block_code]
        container = new_claim.container
        # Bộ sinh lười: chỉ duyệt block khi HC-5 cần đếm ổ.
        block_claims = _block_claims_after(projection, resolved, new_claim)
        found = [
            _hc1(resolved, new_claim.slot),
            _hc2_target(after, new_claim),
            _hc3(layout, new_claim.slot),
            _hc4(layout, new_claim.slot, container),
            _hc5(layout, new_claim, block_claims),
            _hc6(layout, new_claim.slot, container),
            _hc7(after, new_claim),
            _hc8(container, max_vgm_kg),
        ]
        violations.extend(violation for violation in found if violation is not None)
    if resolved.source is not None:
        violation, orphan = _hc2_vacated(after, resolved.source, new_claim)
        if violation is not None:
            violations.append(violation)
        if orphan is not None:
            orphaned.append(orphan)
    # Sắp ổn định: hai mục HC-2 giữ thứ tự ô đích rồi ô nguồn.
    violations.sort(key=lambda violation: _HC_ORDER[violation.code])
    return CheckResult(violations=tuple(violations), orphaned=tuple(orphaned))


def _resolve(projection: Projection, change: Change) -> _Resolved:
    """Đối chiếu `change` với bãi dự kiến; lỗi của người gọi là ValueError."""
    if isinstance(change, Remove):
        _source_claim(projection, change.source, verb="nhấc")
        return _Resolved(
            new_claim=None,
            source=change.source,
            occupant=None,
            replaces_occupant=False,
        )
    if isinstance(change, Move):
        moved = _source_claim(projection, change.source, verb="dời")
        new_claim = replace(moved, slot=change.target, leaving_order_id=None)
        source: Slot | None = change.source
    else:
        new_claim = Claim(
            slot=change.target,
            container=change.container,
            kind=change.kind,
            seq=change.seq,
            holder_order_id=change.holder_order_id,
        )
        source = None
    if (error := slot_error(projection, new_claim.slot)) is not None:
        raise ValueError(error)
    occupant = projection.claims.get(new_claim.slot)
    holder = change.holder_order_id
    replaces_occupant = (
        occupant is not None
        and occupant.kind == ClaimKind.RESERVED
        and holder is not None
        and occupant.holder_order_id == holder
    )
    return _Resolved(
        new_claim=new_claim,
        source=source,
        occupant=occupant,
        replaces_occupant=replaces_occupant,
    )


def _source_claim(projection: Projection, source: Slot, *, verb: str) -> Claim:
    """Claim ở ô nguồn của dời hoặc nhấc. Block lạ, ô không có claim: ValueError."""
    if source.block_code not in projection.blocks:
        raise ValueError(slot_error(projection, source))
    claim = projection.claims.get(source)
    if claim is None:
        msg = f"Ô {source} không có claim nào để {verb}."
        raise ValueError(msg)
    return claim


def _block_claims_after(
    projection: Projection,
    resolved: _Resolved,
    new_claim: Claim,
) -> Iterator[Claim]:
    """Các claim của block đích trong trạng thái sau. Ô đích vi phạm HC-1 thì giữ cả
    claim đang ở đó lẫn claim mới (đếm theo hướng an toàn cho HC-5)."""
    target = new_claim.slot
    for slot, claim in projection.claims.items():
        if slot.block_code != target.block_code or slot == resolved.source:
            continue
        if slot == target and resolved.replaces_occupant:
            continue
        yield claim
    yield new_claim


def rests_on(projection: Projection, slot: Slot) -> tuple[int, ...]:
    """Lệnh giữ claim `RESERVED` ngay dưới `slot` (story 4.2 phần A): claim giữ chỗ ở
    `slot` tựa lên claim đó, nên lệnh ở `slot` phụ thuộc lệnh kia (AD-5). Rỗng khi
    `slot` ở tier 1 hoặc ô dưới trống hay là `OCCUPIED`."""
    if slot.tier == MIN_NUMBER:
        return ()
    below = projection.claims.get(slot.with_tier(slot.tier - 1))
    if (
        below is None
        or below.kind != ClaimKind.RESERVED
        or below.holder_order_id is None
    ):
        return ()
    return (below.holder_order_id,)


def buried_under(projection: Projection, slot: Slot) -> tuple[Slot, ...]:
    """Ô có claim `OCCUPIED` nằm trên `slot` trong cùng chồng (cùng block, bay, row,
    tier cao hơn), sắp theo tier (story 4.2 phần B): container ở `slot` còn bị đè, chưa
    lấy đi được. Claim `RESERVED` (chưa có container) không tính. Rỗng khi không bị
    đè."""
    return tuple(
        sorted(
            (
                other
                for other, claim in projection.claims.items()
                if claim.kind == ClaimKind.OCCUPIED
                and other.block_code == slot.block_code
                and other.bay == slot.bay
                and other.row == slot.row
                and other.tier > slot.tier
            ),
            key=lambda other: other.tier,
        ),
    )


# ---------------------------------------------------------------------------
# Từng ràng buộc.
# ---------------------------------------------------------------------------


def _violation(code: HcCode, text: str) -> HcViolation:
    return HcViolation(code=code, message=f"Vi phạm {code}: {text}")


def _format_number(value: int) -> str:
    """Số có dấu chấm ngăn hàng nghìn (30.480), cùng mẫu với `catalog.rules.layout`."""
    return f"{value:,}".replace(",", ".")


def _hc1(resolved: _Resolved, target: Slot) -> HcViolation | None:
    """HC-1: ô đích đang có claim, trừ `RESERVED` của chính `holder_order_id` của thay
    đổi (claim đó được đổi tại chỗ)."""
    occupant = resolved.occupant
    if occupant is None or resolved.replaces_occupant:
        return None
    if occupant.kind == ClaimKind.RESERVED:
        return _violation(HcCode.HC_1, f"ô {target} đang giữ chỗ cho lệnh khác.")
    return _violation(HcCode.HC_1, f"ô {target} đã có container.")


def _hc2_target(
    after: Callable[[Slot], Claim | None],
    new_claim: Claim,
) -> HcViolation | None:
    """HC-2 ở ô đích: tier 1 luôn được đỡ. Claim `OCCUPIED` chỉ được đỡ bởi `OCCUPIED`
    không có `leaving_order_id`; claim `RESERVED` được đỡ thêm bởi `RESERVED` có `seq`
    nhỏ hơn."""
    target = new_claim.slot
    if target.tier == MIN_NUMBER:
        return None
    below_slot = target.with_tier(target.tier - 1)
    below = after(below_slot)
    if below is None:
        text = f"ô dưới {below_slot} đang trống, ô {target} sẽ lơ lửng."
    elif below.kind == ClaimKind.OCCUPIED:
        if below.leaving_order_id is None:
            return None
        text = f"container ở ô dưới {below_slot} sắp rời đi, không đỡ được ô {target}."
    elif new_claim.kind == ClaimKind.OCCUPIED:
        text = f"ô dưới {below_slot} mới được giữ chỗ, chưa có container đỡ ô {target}."
    elif (
        below.seq is not None
        and new_claim.seq is not None
        and below.seq < new_claim.seq
    ):
        return None
    else:
        text = f"ô dưới {below_slot} được giữ chỗ sau, không đỡ được ô {target}."
    return _violation(HcCode.HC_2, text)


def _hc2_vacated(
    after: Callable[[Slot], Claim | None],
    source: Slot,
    new_claim: Claim | None,
) -> tuple[HcViolation | None, Claim | None]:
    """HC-2 ở ô bị bỏ trống: ô ngay trên có `OCCUPIED` (kể cả đang rời) là vi phạm; có
    `RESERVED` thì claim đó vào `orphaned`. Trả (vi phạm, claim orphaned).

    Dời lên đúng ô ngay trên nguồn thì ô đó là ô đích, đã xét ở `_hc2_target`.
    """
    if source.tier == MAX_NUMBER:
        return None, None
    above_slot = source.with_tier(source.tier + 1)
    if new_claim is not None and above_slot == new_claim.slot:
        return None, None
    above = after(above_slot)
    if above is None:
        return None, None
    if above.kind == ClaimKind.RESERVED:
        return None, above
    text = f"bỏ trống ô {source} sẽ để container ở ô {above_slot} lơ lửng."
    return _violation(HcCode.HC_2, text), None


def _hc3(layout: BlockLayout, target: Slot) -> HcViolation | None:
    """HC-3: tier vượt giới hạn tier của block (gồm cả tier vượt số tier)."""
    if target.tier <= layout.tier_limit:
        return None
    return _violation(
        HcCode.HC_3,
        f"tier {target.tier} vượt giới hạn tier {layout.tier_limit} "
        f"của block {target.block_code}.",
    )


def _hc4(
    layout: BlockLayout,
    target: Slot,
    container: ContainerFacts,
) -> HcViolation | None:
    """HC-4: hướng hàng của container khác hướng hàng của block."""
    if container.direction == layout.direction:
        return None
    return _violation(
        HcCode.HC_4,
        f"block {target.block_code} là khu {_DIRECTION_LABELS[layout.direction]}, "
        f"không nhận hàng {_DIRECTION_LABELS[container.direction]}.",
    )


def _hc5(
    layout: BlockLayout,
    new_claim: Claim,
    block_claims: Iterable[Claim],
) -> HcViolation | None:
    """HC-5: chỉ áp cho container cần ổ cắm (RF có hướng hàng khác EMPTY). Block không
    phải khu REEFER là vi phạm; đúng khu thì số container cần ổ trong block sau thay
    đổi (mỗi container một lần, dù có cả `OCCUPIED` lẫn `RESERVED`) không quá số ổ."""
    if not new_claim.container.needs_reefer_plug:
        return None
    code = new_claim.slot.block_code
    if layout.special_zone != SpecialZone.REEFER:
        return _violation(HcCode.HC_5, f"block {code} không phải khu reefer.")
    needing = {
        claim.container.container_id
        for claim in block_claims
        if claim.container.needs_reefer_plug
    }
    if len(needing) <= layout.reefer_plugs:
        return None
    return _violation(
        HcCode.HC_5,
        f"block {code} chỉ có {_format_number(layout.reefer_plugs)} ổ cắm reefer, "
        f"sau thay đổi cần {_format_number(len(needing))} ổ.",
    )


def _hc6(
    layout: BlockLayout,
    target: Slot,
    container: ContainerFacts,
) -> HcViolation | None:
    """HC-6: container DG đặt vào block không phải khu DG. Khu DG vẫn nhận hàng GP."""
    if not container.is_dg or layout.special_zone == SpecialZone.DG:
        return None
    return _violation(HcCode.HC_6, f"block {target.block_code} không phải khu DG.")


def _face_neighbors(slot: Slot) -> Iterator[Slot]:
    """Đúng 6 ô sát mặt trong cùng block: cùng chồng tier ±1; cùng tier, cùng bay,
    row ±1; cùng tier, cùng row, bay ±1. Không có ô chéo, ô cách một ô, block khác."""
    for bay, row, tier in (
        (slot.bay, slot.row, slot.tier - 1),
        (slot.bay, slot.row, slot.tier + 1),
        (slot.bay, slot.row - 1, slot.tier),
        (slot.bay, slot.row + 1, slot.tier),
        (slot.bay - 1, slot.row, slot.tier),
        (slot.bay + 1, slot.row, slot.tier),
    ):
        if all(MIN_NUMBER <= value <= MAX_NUMBER for value in (bay, row, tier)):
            yield Slot(slot.block_code, bay, row, tier)


def _imdg_classes_differ(first: str | None, second: str | None) -> bool:
    """Khác lớp: chuỗi lớp IMDG khác nhau (2.1 khác 2.2). Lớp chưa rõ (None) xem như
    khác mọi lớp, kể cả một lớp chưa rõ khác (không chứng minh được là cùng lớp)."""
    return first is None or second is None or first != second


def _imdg_label(imdg_class: str | None) -> str:
    return _UNKNOWN_IMDG_CLASS if imdg_class is None else imdg_class


def _hc7(
    after: Callable[[Slot], Claim | None],
    new_claim: Claim,
) -> HcViolation | None:
    """HC-7 `[GIẢ ĐỊNH: luật rút gọn, chờ GVHD]`: container DG ở ô sát mặt với một
    container DG khác lớp. Không so container với claim khác của chính nó. Một mục,
    nêu mọi ô xung đột (sắp theo bay, row, tier)."""
    container = new_claim.container
    if not container.is_dg:
        return None
    conflicts = []
    for slot in _face_neighbors(new_claim.slot):
        neighbor = after(slot)
        if (
            neighbor is not None
            and neighbor.container.container_id != container.container_id
            and neighbor.container.is_dg
            and _imdg_classes_differ(
                container.imdg_class,
                neighbor.container.imdg_class,
            )
        ):
            conflicts.append(neighbor)
    if not conflicts:
        return None
    conflicts.sort(key=lambda claim: (claim.slot.bay, claim.slot.row, claim.slot.tier))
    listed = ", ".join(
        f"{claim.slot} (lớp {_imdg_label(claim.container.imdg_class)})"
        for claim in conflicts
    )
    return _violation(
        HcCode.HC_7,
        f"container DG lớp {_imdg_label(container.imdg_class)} nằm sát container DG "
        f"khác lớp ở ô {listed}.",
    )


def _hc8(container: ContainerFacts, max_vgm_kg: int) -> HcViolation | None:
    """HC-8: VGM vượt `max_vgm_kg`. VGM chưa có (None) không vi phạm: "VGM hợp lệ" là
    việc của điều kiện xếp (story 2.5)."""
    if container.vgm_kg is None or container.vgm_kg <= max_vgm_kg:
        return None
    return _violation(
        HcCode.HC_8,
        f"VGM {_format_number(container.vgm_kg)} kg vượt mức tối đa "
        f"{_format_number(max_vgm_kg)} kg.",
    )


# ---------------------------------------------------------------------------
# Bố cục mới so với claim đang có (D9, story 2.5).
# ---------------------------------------------------------------------------

# Câu (message) của 409 HC_VIOLATION khi sửa bố cục; từng vi phạm ở `hc_violations`.
LAYOUT_MISMATCH = "Bố cục mới không khớp container đang có trong block {code}."
# Số ô tối đa nêu trong một câu; còn lại gom thành "và n ô khác".
LISTED_SLOTS = 5


@dataclass(frozen=True, slots=True)
class LayoutFit:
    """Kết quả `layout_violations`.

    - `outside`: câu 409 INVALID_TRANSITION khi có claim nằm ngoài số row hay bay mới
      (vd. "Block F5 còn container ở bay 31–38, không thu nhỏ còn 30 bay được."), None
      khi mọi claim còn nằm trong block.
    - `violations`: vi phạm HC-3, HC-4, HC-5, HC-6 của claim đang có theo bố cục mới,
      sắp theo số HC, mỗi mã tối đa một mục.
    """  # noqa: RUF002 (gạch nối khoảng số, đúng câu hàm trả)

    outside: str | None
    violations: tuple[HcViolation, ...]

    @property
    def ok(self) -> bool:
        return self.outside is None and not self.violations


def layout_violations(
    block_code: str,
    layout: BlockLayout,
    claims: Iterable[Claim],
) -> LayoutFit:
    """Claim đang có của block `block_code` có còn hợp bố cục mới `layout` không.

    Xét mọi claim (`OCCUPIED` lẫn `RESERVED`) theo bố cục mới:
    - nằm ngoài số row hay bay (`outside`);
    - tier vượt giới hạn tier (HC-3); sai hướng hàng (HC-4); cần ổ cắm reefer mà block
      không phải khu reefer, hoặc số container cần ổ vượt số ổ (HC-5); DG mà block
      không phải khu DG (HC-6).
    HC-1, HC-2, HC-7, HC-8 không phụ thuộc bố cục nên không xét. Mỗi câu nêu tối đa
    `LISTED_SLOTS` ô (sắp theo bay, row, tier), kèm "và n ô khác". Claim thuộc block
    khác là ValueError.
    """
    block_claims = sorted(claims, key=_slot_order)
    for claim in block_claims:
        if claim.slot.block_code != block_code:
            msg = f"Claim ở ô {claim.slot} không thuộc block {block_code}."
            raise ValueError(msg)
    found = [
        _layout_hc3(block_code, layout, block_claims),
        _layout_hc4(block_code, layout, block_claims),
        _layout_hc5(block_code, layout, block_claims),
        _layout_hc6(block_code, layout, block_claims),
    ]
    return LayoutFit(
        outside=_outside_message(block_code, layout, block_claims),
        violations=tuple(violation for violation in found if violation is not None),
    )


def _slot_order(claim: Claim) -> tuple[int, int, int]:
    return (claim.slot.bay, claim.slot.row, claim.slot.tier)


def _listed_slots(claims: list[Claim]) -> str:
    """Ô được nêu: `ô F1-30-1-1` hoặc `các ô F1-30-1-1, F1-31-1-1 và 3 ô khác`."""
    shown = ", ".join(str(claim.slot) for claim in claims[:LISTED_SLOTS])
    if len(claims) == 1:
        return f"ô {shown}"
    rest = len(claims) - LISTED_SLOTS
    if rest > 0:
        return f"các ô {shown} và {_format_number(rest)} ô khác"
    return f"các ô {shown}"


def _number_range(values: Iterable[int]) -> str:
    numbers = sorted(set(values))
    if len(numbers) == 1:
        return str(numbers[0])
    return f"{numbers[0]}–{numbers[-1]}"  # noqa: RUF001 (gạch nối khoảng số)


def _outside_message(
    block_code: str,
    layout: BlockLayout,
    claims: list[Claim],
) -> str | None:
    parts = []
    for name, limit, number in (
        ("row", layout.rows, lambda slot: slot.row),
        ("bay", layout.bays, lambda slot: slot.bay),
    ):
        beyond = [number(claim.slot) for claim in claims if number(claim.slot) > limit]
        if beyond:
            parts.append(
                f"Block {block_code} còn container ở {name} {_number_range(beyond)}, "
                f"không thu nhỏ còn {limit} {name} được.",
            )
    return " ".join(parts) or None


def _layout_hc3(
    block_code: str,
    layout: BlockLayout,
    claims: list[Claim],
) -> HcViolation | None:
    above = [claim for claim in claims if claim.slot.tier > layout.tier_limit]
    if not above:
        return None
    return _violation(
        HcCode.HC_3,
        f"{_listed_slots(above)} vượt giới hạn tier {layout.tier_limit} mới của block "
        f"{block_code}.",
    )


def _layout_hc4(
    block_code: str,
    layout: BlockLayout,
    claims: list[Claim],
) -> HcViolation | None:
    wrong = [claim for claim in claims if claim.container.direction != layout.direction]
    if not wrong:
        return None
    return _violation(
        HcCode.HC_4,
        f"block {block_code} sẽ là khu {_DIRECTION_LABELS[layout.direction]}, nhưng "
        f"{_listed_slots(wrong)} đang có hàng khác hướng.",
    )


def _layout_hc5(
    block_code: str,
    layout: BlockLayout,
    claims: list[Claim],
) -> HcViolation | None:
    plugged = [claim for claim in claims if claim.container.needs_reefer_plug]
    if not plugged:
        return None
    if layout.special_zone != SpecialZone.REEFER:
        return _violation(
            HcCode.HC_5,
            f"block {block_code} sẽ không còn là khu reefer, nhưng "
            f"{_listed_slots(plugged)} đang có container cần ổ cắm reefer.",
        )
    needing = {claim.container.container_id for claim in plugged}
    if len(needing) <= layout.reefer_plugs:
        return None
    return _violation(
        HcCode.HC_5,
        f"block {block_code} sẽ chỉ có {_format_number(layout.reefer_plugs)} ổ cắm "
        f"reefer, đang có {_format_number(len(needing))} container cần ổ.",
    )


def _layout_hc6(
    block_code: str,
    layout: BlockLayout,
    claims: list[Claim],
) -> HcViolation | None:
    if layout.special_zone == SpecialZone.DG:
        return None
    dangerous = [claim for claim in claims if claim.container.is_dg]
    if not dangerous:
        return None
    return _violation(
        HcCode.HC_6,
        f"block {block_code} sẽ không còn là khu DG, nhưng "
        f"{_listed_slots(dangerous)} đang có container DG.",
    )


# ---------------------------------------------------------------------------
# Kiểm toàn bãi (seed, test; story 2.6).
# ---------------------------------------------------------------------------


def _map_order(slot: Slot) -> tuple[int, str, int, int, int]:
    """Thứ tự ô theo sơ đồ: block theo vị trí F1…F12, H1…H12 (mã lạ xếp sau, theo
    chuỗi), rồi bay, row, tier."""
    code = slot.block_code
    position = block_position(code) if is_block_code(code) else len(BLOCK_CODES)
    return (position, code, slot.bay, slot.row, slot.tier)


def existing_violations(
    projection: Projection,
    *,
    max_vgm_kg: int,
) -> dict[Slot, tuple[HcViolation, ...]]:
    """Vi phạm HC của các claim đang có trong bãi dự kiến, theo ô.

    Với từng claim: bỏ claim đó ra khỏi bãi rồi kiểm lại `Place` của nó (cùng
    container, loại, `seq`, `holder_order_id`) bằng `check()`. Ô không vi phạm thì
    không có trong kết quả; bãi hợp lệ thì kết quả rỗng. Ô sắp theo sơ đồ (block
    F1…F12, H1…H12, mã lạ xếp sau theo chuỗi), rồi bay, row, tier. Claim nằm ngoài
    block (bay hay row vượt kích thước) là ValueError, như `check()`.

    `leaving_order_id` của claim không được giữ lại khi kiểm (claim đang rời vẫn được
    xét như vừa đặt). Mỗi claim một lần dựng lại bãi, nên chi phí tăng theo bình
    phương số claim: dùng cho test và kiểm dữ liệu mẫu, không cho đường gọi của API.
    """
    found: dict[Slot, tuple[HcViolation, ...]] = {}
    ordered = sorted(projection.claims.items(), key=lambda item: _map_order(item[0]))
    for slot, _claim in ordered:
        if violations := claim_violations(projection, slot, max_vgm_kg=max_vgm_kg):
            found[slot] = violations
    return found


def claim_violations(
    projection: Projection,
    slot: Slot,
    *,
    max_vgm_kg: int,
) -> tuple[HcViolation, ...]:
    """Vi phạm HC của một claim đang có ở ô `slot` (sắp theo số HC; rỗng khi hợp lệ).

    Bỏ claim ra khỏi bãi rồi kiểm lại `Place` của nó (cùng container, loại, `seq`,
    `holder_order_id`) bằng `check()`, như `existing_violations` nhưng cho một claim:
    `yard.services.revalidate` (story 3.4) kiểm lại claim `OCCUPIED` của một container
    khi dữ kiện của nó đổi. `leaving_order_id` không được giữ lại khi kiểm. Ô không có
    claim là ValueError (lỗi lập trình)."""
    claim = projection.claims.get(slot)
    if claim is None:
        msg = f"Ô {slot} không có claim trong bãi dự kiến."
        raise ValueError(msg)
    others = {
        other: value for other, value in projection.claims.items() if other != slot
    }
    without = Projection(blocks=projection.blocks, claims=MappingProxyType(others))
    result = check(
        without,
        Place(
            target=slot,
            container=claim.container,
            kind=claim.kind,
            holder_order_id=claim.holder_order_id,
            seq=claim.seq,
        ),
        max_vgm_kg=max_vgm_kg,
    )
    return result.violations
