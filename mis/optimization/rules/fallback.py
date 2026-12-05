"""Luật dự phòng hạ hàng (FR-10, NFR-02; story 5.2 phần A) `[GIẢ ĐỊNH: chờ GVHD]`.

Baseline cố định để so với bộ tối ưu (hợp đồng EXT/V1 mục 3.6): cùng bãi dự kiến và
cùng container luôn cho cùng ô. Không tinh chỉnh theo kết quả; đổi luật thì tăng
`FALLBACK_VERSION` (lưu trên mỗi PlacementSuggestion `FALLBACK`).

Luật (phiên bản 1), `suggest_slot`:
1. Chỉ xét block đúng hướng hàng của container và đúng khu đặc biệt của nó
   (`required_zone`): DG vào khu DG, container cần ổ cắm reefer vào khu REEFER, còn lại
   vào khu thường (NONE). Khu REEFER đã dùng hết ổ thì bỏ cả block (lọc rẻ trước khi
   gọi `check()`, vì HC-5 duyệt cả block mỗi lần kiểm).
2. Mỗi chồng `(block, bay, row)` cho đúng một ô ứng viên: tier ngay trên claim cao nhất
   (tier 1 khi chồng trống), bỏ khi vượt giới hạn tier. Ô khác của chồng chắc chắn
   lơ lửng hoặc đã có claim (HC-1, HC-2), nên không phải kiểm.
3. Sắp ứng viên: bay có container cùng chuyến tàu trước, rồi tier thấp, rồi (block theo
   sơ đồ F1…F12, H1…H12, bay, row).
   "Cùng chuyến tàu" tính theo bay `[GIẢ ĐỊNH: chờ GVHD]`: `(block, bay)` đã có ít nhất
   một claim (`OCCUPIED` hoặc `RESERVED`) của container khác cùng chuyến. Container
   không có chuyến thì bỏ qua tiêu chí này.
4. Kiểm từng ô theo thứ tự bằng `yard.rules.hc.check(Place(RESERVED))` (đủ HC-1…HC-8),
   claim giữ chỗ mang `seq` lớn hơn mọi `seq` đang có (như `yard.services.reserve`); ô
   đầu tiên đạt là kết quả. Không còn ô nào: None.

Luật đảo chuyển (cùng phiên bản 1, story 5.6), `plan_reshuffle`: dời từng container phía
trên container cần lấy, từ trên xuống, sang ô hợp lệ gần nhất trong cùng block (theo bay
rồi row), ngoài chồng đang lấy. Chi tiết ở docstring hàm.

Cộng dồn một lô (story 6.2 phần A, kế hoạch tàu), `reserve_in`: ô được nhận của
container trước cộng vào bãi dự kiến (claim `RESERVED`) trước khi gọi `suggest_slot`
cho container sau, nên hai container của lô không bao giờ nhận cùng một ô.

Python thuần (AD-2): không django, không CSDL, không đọc giờ hay setting.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING

from mis.catalog.rules.layout import SpecialZone
from mis.common.rules.slot import MIN_NUMBER
from mis.common.rules.slot import Slot
from mis.optimization.rules.snapshot import block_order
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping

    from mis.catalog.rules.layout import BlockLayout
    from mis.containers.rules.facts import ContainerFacts

# Phiên bản luật; tăng mỗi khi đổi luật (không tinh chỉnh theo kết quả).
FALLBACK_VERSION = 1


def required_zone(container: ContainerFacts) -> SpecialZone:
    """Khu đặc biệt container phải vào: DG thì DG, cần ổ cắm reefer thì REEFER, còn lại
    khu thường.

    Chặt hơn HC và hơn payload của job (`snapshot.fits_zone`) có chủ ý: HC cho GP vào
    khu REEFER, DG, và bộ tối ưu được dùng mọi ô thỏa HC; baseline giữ khu đặc biệt cho
    hàng đặc biệt `[GIẢ ĐỊNH: chờ GVHD]`."""
    if container.is_dg:
        return SpecialZone.DG
    if container.needs_reefer_plug:
        return SpecialZone.REEFER
    return SpecialZone.NONE


def fallback_block_codes(
    projection: hc.Projection,
    container: ContainerFacts,
) -> tuple[str, ...]:
    """Mã các block đúng hướng hàng và đúng khu đặc biệt của container, theo sơ đồ.
    Services dùng để chỉ nạp chuyến tàu của container trong các block này."""
    zone = required_zone(container)
    return tuple(
        sorted(
            (
                code
                for code, layout in projection.blocks.items()
                if layout.direction == container.direction
                and layout.special_zone == zone
            ),
            key=block_order,
        ),
    )


@dataclass(frozen=True, slots=True)
class _Scan:
    """Một lượt duyệt claim của bãi dự kiến: chiều cao từng chồng, bay có container
    cùng chuyến, container cần ổ theo block (chỉ các block xét), `seq` lớn nhất."""

    heights: dict[tuple[str, int, int], int]
    voyage_bays: set[tuple[str, int]]
    plugged: dict[str, set[int]]
    max_seq: int


def _scan(
    projection: hc.Projection,
    container: ContainerFacts,
    codes: set[str],
    *,
    vessel_visit_id: int | None,
    vessel_visits: Mapping[int, int],
) -> _Scan:
    scan = _Scan(heights={}, voyage_bays=set(), plugged={}, max_seq=0)
    max_seq = 0
    for slot, claim in projection.claims.items():
        max_seq = max(max_seq, claim.seq or 0)
        code = slot.block_code
        if code not in codes:
            continue
        stack = (code, slot.bay, slot.row)
        scan.heights[stack] = max(scan.heights.get(stack, 0), slot.tier)
        other = claim.container.container_id
        if (
            vessel_visit_id is not None
            and other != container.container_id
            and vessel_visits.get(other) == vessel_visit_id
        ):
            scan.voyage_bays.add((code, slot.bay))
        if claim.container.needs_reefer_plug:
            scan.plugged.setdefault(code, set()).add(other)
    return replace(scan, max_seq=max_seq)


def _plugs_left(
    layout: BlockLayout,
    plugged: set[int],
    container: ContainerFacts,
) -> bool:
    """Block còn ổ cho container (đã cắm trong block thì không tốn thêm ổ)."""
    if container.container_id in plugged:
        return True
    return len(plugged) < layout.reefer_plugs


def _candidates(
    projection: hc.Projection,
    container: ContainerFacts,
    codes: set[str],
    scan: _Scan,
) -> list[Slot]:
    """Một ô ứng viên mỗi chồng (tier ngay trên claim cao nhất, không vượt giới hạn
    tier), sắp theo thứ tự ưu tiên của luật."""
    keyed: list[tuple[int, int, tuple[int, str], int, int]] = []
    for code in codes:
        layout = projection.blocks[code]
        if container.needs_reefer_plug and not _plugs_left(
            layout,
            scan.plugged.get(code, set()),
            container,
        ):
            continue
        order = block_order(code)
        for bay in range(MIN_NUMBER, layout.bays + 1):
            same_voyage = 0 if (code, bay) in scan.voyage_bays else 1
            for row in range(MIN_NUMBER, layout.rows + 1):
                tier = scan.heights.get((code, bay, row), 0) + 1
                if tier <= layout.tier_limit:
                    keyed.append((same_voyage, tier, order, bay, row))
    keyed.sort()
    return [
        Slot(code, bay, row, tier)
        for _same_voyage, tier, (_position, code), bay, row in keyed
    ]


def suggest_slot(
    projection: hc.Projection,
    container: ContainerFacts,
    *,
    vessel_visit_id: int | None,
    vessel_visits: Mapping[int, int],
    max_vgm_kg: int,
) -> Slot | None:
    """Ô dự phòng cho `container` trên `projection` (luật ở docstring module), None khi
    không còn ô hợp lệ.

    - `vessel_visit_id`: chuyến tàu của container (None: bỏ qua tiêu chí cùng chuyến).
    - `vessel_visits`: chuyến tàu theo id lượt của các container có claim trong các
      block xét (lượt không có chuyến thì không có khóa).
    - `max_vgm_kg`: VGM tối đa của HC-8.
    """
    if container.vgm_kg is not None and container.vgm_kg > max_vgm_kg:
        # HC-8 không phụ thuộc ô: không ô nào đạt.
        return None
    codes = set(fallback_block_codes(projection, container))
    if not codes:
        return None
    scan = _scan(
        projection,
        container,
        codes,
        vessel_visit_id=vessel_visit_id,
        vessel_visits=vessel_visits,
    )
    seq = scan.max_seq + 1
    for slot in _candidates(projection, container, codes, scan):
        result = hc.check(
            projection,
            hc.Place(
                target=slot,
                container=container,
                kind=hc.ClaimKind.RESERVED,
                seq=seq,
            ),
            max_vgm_kg=max_vgm_kg,
        )
        if result.ok:
            return slot
    return None


def reserve_in(
    projection: hc.Projection,
    container: ContainerFacts,
    slot: Slot,
) -> hc.Projection:
    """Bãi dự kiến sau khi giữ `slot` cho `container` (claim `RESERVED`, `seq` lớn hơn
    mọi `seq` đang có, như `yard.services.reserve`): đánh giá cộng dồn một lô theo thứ
    tự (story 6.2 phần A, kế hoạch tàu). Gọi `suggest_slot` cho container sau trên bãi
    trả về thì container đó thấy ô vừa giữ.

    Không kiểm HC: ô đã được chọn bằng `suggest_slot` hoặc đã giữ được trong khóa. Ô đã
    có claim là ValueError (`hc.apply`). Không sửa `projection`."""
    seq = max((claim.seq or 0 for claim in projection.claims.values()), default=0) + 1
    return hc.apply(
        projection,
        hc.Place(
            target=slot,
            container=container,
            kind=hc.ClaimKind.RESERVED,
            seq=seq,
        ),
    )


# ---------------------------------------------------------------------------
# Chuỗi đảo chuyển (FR-16, story 5.6 phần A) `[GIẢ ĐỊNH: chờ GVHD]`.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChainMove:
    """Một bước của chuỗi đảo chuyển: dời container `container_id` từ `source` sang
    `target`."""

    container_id: int
    source: Slot
    target: Slot


def _reshuffle_candidates(
    projection: hc.Projection,
    retrieve_slot: Slot,
    avoid: frozenset[Slot],
) -> list[Slot]:
    """Một ô ứng viên mỗi chồng của block chứa container cần lấy, trừ chồng của nó: tier
    ngay trên claim cao nhất (tier 1 khi chồng trống), bỏ khi vượt giới hạn tier hay khi
    nằm trong `avoid`. Sắp gần nhất theo bay rồi row: `(|bay - bay0|, |row - row0|,
    bay, row)`."""
    code = retrieve_slot.block_code
    layout = projection.blocks[code]
    heights: dict[tuple[int, int], int] = {}
    for slot in projection.claims:
        if slot.block_code == code:
            stack = (slot.bay, slot.row)
            heights[stack] = max(heights.get(stack, 0), slot.tier)
    keyed: list[tuple[int, int, int, int, int]] = []
    for bay in range(MIN_NUMBER, layout.bays + 1):
        for row in range(MIN_NUMBER, layout.rows + 1):
            if (bay, row) == (retrieve_slot.bay, retrieve_slot.row):
                continue
            tier = heights.get((bay, row), 0) + 1
            if tier <= layout.tier_limit and Slot(code, bay, row, tier) not in avoid:
                keyed.append(
                    (
                        abs(bay - retrieve_slot.bay),
                        abs(row - retrieve_slot.row),
                        bay,
                        row,
                        tier,
                    ),
                )
    keyed.sort()
    return [Slot(code, bay, row, tier) for _bay_gap, _row_gap, bay, row, tier in keyed]


def plan_reshuffle(
    projection: hc.Projection,
    retrieve_slot: Slot,
    above: Iterable[Slot],
    *,
    max_vgm_kg: int,
    avoid: Iterable[Slot] = (),
) -> tuple[ChainMove, ...] | None:
    """Chuỗi đảo chuyển dự phòng cho container ở `retrieve_slot` (luật phiên bản 1, như
    luật hạ hàng: cùng `FALLBACK_VERSION`).

    - Duyệt các container phía trên (`above`: ô của chúng, cùng chồng với
      `retrieve_slot`, tier cao hơn; thứ tự đầu vào không quan trọng) từ trên xuống.
    - Ứng viên của mỗi container: mỗi chồng khác của cùng block cho đúng một ô (tier
      ngay trên đỉnh chồng, trong giới hạn tier), sắp gần nhất theo bay rồi row
      (`(|bay - bay0|, |row - row0|, bay, row)`).
    - Chọn ứng viên đầu tiên đạt `hc.check(Move)` trên bãi dự kiến đã cộng dồn các bước
      trước, rồi `hc.apply`.
    - Bỏ các ô `avoid` (vd. ô đích của lệnh được phục vụ chưa giữ claim: chuỗi không
      được lấp ô mà lệnh đó sắp cần).
    - Có container không tìm được ô: None. Không có gì phía trên: chuỗi rỗng.
    Ô `above` không thuộc chồng của `retrieve_slot`, hoặc không có claim, là ValueError
    (lỗi của bên gọi). Tất định, không sửa `projection`."""
    sources = sorted(set(above), key=lambda slot: slot.tier, reverse=True)
    for source in sources:
        same_stack = (
            source.block_code == retrieve_slot.block_code
            and (source.bay, source.row) == (retrieve_slot.bay, retrieve_slot.row)
            and source.tier > retrieve_slot.tier
        )
        if not same_stack:
            msg = f"Ô {source} không nằm trên ô {retrieve_slot} trong cùng chồng."
            raise ValueError(msg)
    avoided = frozenset(avoid)
    current = projection
    moves: list[ChainMove] = []
    for source in sources:
        claim = current.claims.get(source)
        if claim is None:
            msg = f"Ô {source} không có claim nào để dời."
            raise ValueError(msg)
        found: Slot | None = None
        for target in _reshuffle_candidates(current, retrieve_slot, avoided):
            change = hc.Move(source=source, target=target)
            if hc.check(current, change, max_vgm_kg=max_vgm_kg).ok:
                found = target
                current = hc.apply(current, change)
                break
        if found is None:
            return None
        moves.append(
            ChainMove(
                container_id=claim.container.container_id,
                source=source,
                target=found,
            ),
        )
    return tuple(moves)
