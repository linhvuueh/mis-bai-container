"""Kế hoạch dữ liệu bãi mẫu của lệnh `seed_demo` (FR-23; story 2.6).

`build_plan(rng_seed, now, scale)` trả một `SeedPlan` đầy đủ: thiết bị, chuyến, các lượt
container và danh sách bước theo đúng thứ tự `operations.seed` sẽ ghi qua hàm lõi (tạo
lượt, đổi cờ hải quan, đặt, dời, nhấc, ra cổng). Cùng `rng_seed` và `scale` thì ra cùng
kế hoạch; thời điểm của chuyến chỉ là độ lệch cố định so với `now` truyền vào.

Bố cục bãi đọc từ file cấu hình mặc định `catalog/default_blocks.json` qua
`catalog.rules.layout.check_default_blocks` (cùng file `yard.services` nạp), không gọi
django.

Nội dung ở quy mô 1.0:
- 7 STS QC15-QC21; 20 RTG RTG-01..RTG-20 `[GIẢ ĐỊNH, PRD "khoảng 20"]`: RTG-01..RTG-12
  mỗi chiếc phụ trách 2 block theo thứ tự F1..H12 (đủ 24 block), RTG-13..RTG-20 chưa
  phụ trách block nào, RTG-20 đang bảo trì.
- 6 chuyến giả lập (tên tàu "MIS ...", hãng "... (giả lập)"): một chuyến đã đi, một
  chuyến còn 4 giờ tới cut-off, một chuyến đã qua cut-off chưa tới ETB, ba chuyến sau.
- Lịch sử: `HISTORY_VISITS` lượt đã rời cảng, lần lượt từng lượt (bãi gần như rỗng):
  tạo lượt, CLEARED, đặt ở tier 1, dời sang ô tier 1 khác cùng khu, nhấc (hàng xuất lên
  tàu; hàng nhập và rỗng lên xe rồi ra cổng). Khoảng 30% lượt dùng lại số container
  của một lượt đã rời (container khô dùng lại số khô, reefer dùng lại số reefer).
- Trong bãi: đúng `IN_YARD_TOTAL` lượt, dồn vào 8 block (`DENSE_BLOCKS`) và vài
  container lẻ ở các block khác cùng khu (`SCATTERED_BLOCKS`). Trong mỗi block dồn, một
  dải bay liền nhau lấp 80-95% (ô chiếm / ô của bay), các bay còn lại thưa (tối đa 8
  container, bay cuối có thể ít hơn 3), là bay lẻ cách dải và cách nhau ít nhất một
  bay. DG mỗi bay một lớp IMDG (dải dùng
  "3"), nên hai DG khác lớp không bao giờ sát mặt (HC-7). Khoảng 12% lượt giữ
  NOT_CLEARED, còn lại CLEARED. Đặt theo tier tăng dần trên cả bãi.
- Số container: chủ sở hữu TCX, MIN, VNL + "U" + 6 số, chữ số kiểm tra theo
  `containers.rules.iso6346`; hãng của container là "<chủ sở hữu> (giả lập)".

`scale` nhân số container trong bãi và số lượt lịch sử (mỗi nhóm ít nhất 1), không đổi
cách bố trí: block dồn luôn có ít nhất số container của một bay lấp 80% (nên luôn có
dải dồn), và có container rỗng thì có ít nhất một reefer rỗng. Ở quy mô 1.0 hai mức
sàn này không đổi gì.

`build_plan` kiểm mọi bước bằng nhân HC (`replay`) trước khi trả; có vi phạm là
ValueError (lỗi của kế hoạch). `yard.services.place/move/remove` kiểm lại lúc
ghi thật.

Python thuần (AD-2): không django, không CSDL, không đọc giờ hệ thống.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from mis.audit.rules.events import YardExit
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.layout import BLOCK_CODES
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import DefaultBlock
from mis.catalog.rules.layout import SpecialZone
from mis.catalog.rules.layout import block_position
from mis.catalog.rules.layout import check_default_blocks
from mis.common.rules.slot import Slot
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.containers.rules.iso6346 import check_digit
from mis.containers.rules.visit import CustomsStatus
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mis.catalog.rules.layout import BlockLayout

# File cấu hình bãi mặc định (cùng file `catalog.services.default_blocks` đọc).
DEFAULT_BLOCKS_FILE = (
    Path(__file__).resolve().parents[2] / "catalog" / "default_blocks.json"
)
# VGM tối đa mặc định (setting `MIS_MAX_VGM_KG`); `operations.seed` truyền setting vào.
DEFAULT_MAX_VGM_KG = 30_480

SIMULATED = "(giả lập)"
OWNERS = ("TCX", "MIN", "VNL")
EQUIPMENT_CATEGORY = "U"
SERIALS = 1_000_000

STS_CODES = tuple(f"QC{number}" for number in range(15, 22))
RTG_CODES = tuple(f"RTG-{number:02d}" for number in range(1, 21))
BLOCKS_PER_RTG = 2
MAINTENANCE_RTG = "RTG-20"

IN_YARD_TOTAL = 1_000
HISTORY_VISITS = 2_700
# Phần lượt lịch sử dùng lại số của một lượt đã rời; phần lượt trong bãi dùng lại số
# của lịch sử.
HISTORY_REUSE_SHARE = 0.3
YARD_REUSE_SHARE = 0.1
# Phần lượt trong bãi giữ NOT_CLEARED (10-15%).
NOT_CLEARED_SHARE = 0.12
# Phần container rỗng là reefer rỗng.
EMPTY_REEFER_SHARE = 0.15

# Block dồn: (mã, loại hàng, số container ở quy mô 1.0). Hướng hàng lấy từ bố cục.
DENSE_BLOCKS: tuple[tuple[str, CargoKind, int], ...] = (
    ("F1", CargoKind.GP, 140),
    ("F2", CargoKind.GP, 130),
    ("F5", CargoKind.GP, 120),
    ("F7", CargoKind.GP, 150),
    ("F11", CargoKind.GP, 130),
    ("F10", CargoKind.DG, 90),
    ("H11", CargoKind.RF, 80),
    ("H12", CargoKind.RF, 70),
)
# Container lẻ: (các block cùng khu, loại hàng, số container ở quy mô 1.0).
SCATTERED_BLOCKS: tuple[tuple[tuple[str, ...], CargoKind, int], ...] = (
    (("F3", "F4", "F6", "H1", "H2", "H3", "H4", "H5", "H6"), CargoKind.GP, 45),
    (("F8", "F9", "H7", "H8", "H9"), CargoKind.GP, 25),
    (("F12",), CargoKind.GP, 15),
    (("H10",), CargoKind.DG, 5),
)

# Lấp đầy một bay: dải dồn 80-95% số ô của bay (tính theo giới hạn tier), bay thưa
# 3-8 container (bay thưa cuối của block có thể ít hơn). Dải chiếm khoảng 60% container
# của block dồn.
DENSE_MIN_PERCENT = 80
DENSE_MAX_PERCENT = 95
SPARSE_MIN = 3
SPARSE_MAX = 8
BAND_SHARE_PERCENT = 60
BAND_FIRST_BAY = 6
BAND_MARGIN_BAYS = 6

# Lớp IMDG: dải dồn của khu DG dùng `BAND_IMDG_CLASS`; bay thưa lấy một lớp trong
# `IMDG_CLASSES`.
BAND_IMDG_CLASS = "3"
IMDG_CLASSES = ("3", "8", "9", "2.1", "6.1")
TEMPERATURES = (
    Decimal("-25.0"),
    Decimal("-18.0"),
    Decimal("-1.5"),
    Decimal("2.0"),
    Decimal("4.0"),
    Decimal("13.0"),
)
PODS = ("SGSIN", "HKHKG", "CNSHA", "JPTYO", "KRPUS", "THLCH", "MYPKG")
LADEN_VGM_MIN = 8_000
LADEN_VGM_MAX = 30_000
EMPTY_VGM_MIN = 2_200
EMPTY_VGM_MAX = 4_800

# Lịch sử: (hướng hàng, loại hàng, khu đặc biệt của block, trọng số).
HISTORY_MIX: tuple[tuple[BlockDirection, CargoKind, SpecialZone, int], ...] = (
    (BlockDirection.EXPORT, CargoKind.GP, SpecialZone.NONE, 40),
    (BlockDirection.IMPORT, CargoKind.GP, SpecialZone.NONE, 30),
    (BlockDirection.EMPTY, CargoKind.GP, SpecialZone.NONE, 13),
    (BlockDirection.EMPTY, CargoKind.RF, SpecialZone.NONE, 2),
    (BlockDirection.EXPORT, CargoKind.RF, SpecialZone.REEFER, 4),
    (BlockDirection.IMPORT, CargoKind.RF, SpecialZone.REEFER, 4),
    (BlockDirection.EXPORT, CargoKind.DG, SpecialZone.DG, 4),
    (BlockDirection.IMPORT, CargoKind.DG, SpecialZone.DG, 3),
)


@dataclass(frozen=True, slots=True)
class _VoyageTemplate:
    vessel_name: str
    voyage_no: str
    owner: str
    berth: int
    # Độ lệch so với `now`, tính bằng giờ.
    eta: float
    etb: float
    etd: float
    cutoff: float


# Chuyến 0 đã đi (hàng xuất của lịch sử lên chuyến này); chuyến 1 còn 4 giờ tới cut-off
# (≤ 6 giờ); chuyến 2 đã qua cut-off, chưa tới ETB; chuyến 3-5 ở tương lai.
VOYAGES: tuple[_VoyageTemplate, ...] = (
    _VoyageTemplate("MIS SAO MAI", "GL2601N", "TCX", 1, -78, -74, -50, -80),
    _VoyageTemplate("MIS HOA SEN", "GL2602S", "MIN", 2, 8, 10, 30, 4),
    _VoyageTemplate("MIS BIEN XANH", "GL2603N", "VNL", 1, -1, 5, 26, -3),
    _VoyageTemplate("MIS MAI VANG", "GL2604S", "TCX", 2, 50, 52, 72, 46),
    _VoyageTemplate("MIS NGOC TRAI", "GL2605N", "MIN", 1, 98, 100, 120, 94),
    _VoyageTemplate("MIS SONG LAM", "GL2606S", "VNL", 2, 146, 148, 168, 142),
)
DEPARTED_VOYAGE = 0
OPEN_VOYAGES = tuple(range(1, len(VOYAGES)))


# ---------------------------------------------------------------------------
# Kế hoạch.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EquipmentSpec:
    """Một thiết bị: mã, loại, các block phụ trách (RTG), có chuyển bảo trì không."""

    code: str
    type: EquipmentType
    blocks: tuple[str, ...] = ()
    maintenance: bool = False


@dataclass(frozen=True, slots=True)
class VoyageSpec:
    """Một chuyến giả lập; thời điểm có múi giờ (UTC như `now`)."""

    vessel_name: str
    voyage_no: str
    line: str
    berth: int
    eta: datetime
    etb: datetime
    etd: datetime
    cutoff: datetime


@dataclass(frozen=True, slots=True)
class VisitSpec:
    """Dữ kiện một lượt container (đầu vào của `ensure_visit`). `voyage` là chỉ số
    trong `SeedPlan.voyages` (None: không gắn chuyến)."""

    number: str
    direction: BlockDirection
    kind: CargoKind
    vgm_kg: int
    line: str
    imdg_class: str | None = None
    set_temperature_c: Decimal | None = None
    seal_no: str | None = None
    voyage: int | None = None
    pod: str | None = None

    def facts(self, container_id: int) -> ContainerFacts:
        """Dữ kiện nhân HC của lượt (`container_id` là chỉ số lượt trong kế hoạch)."""
        return ContainerFacts(
            container_id=container_id,
            kind=self.kind,
            direction=self.direction,
            vgm_kg=self.vgm_kg,
            imdg_class=self.imdg_class,
        )


@dataclass(frozen=True, slots=True)
class OpenVisit:
    """Tạo lượt `visit` (`ensure_visit`, ARRIVAL)."""

    visit: int


@dataclass(frozen=True, slots=True)
class SetCustoms:
    """Đặt cờ hải quan của lượt (`set_customs_status`)."""

    visit: int
    status: CustomsStatus


@dataclass(frozen=True, slots=True)
class PlaceVisit:
    """Đặt lượt vào ô (`yard.services.place`)."""

    visit: int
    slot: Slot


@dataclass(frozen=True, slots=True)
class MoveVisit:
    """Dời lượt sang ô khác (`yard.services.move`)."""

    visit: int
    target: Slot


@dataclass(frozen=True, slots=True)
class RemoveVisit:
    """Nhấc lượt khỏi bãi (`yard.services.remove`)."""

    visit: int
    exit_via: YardExit


@dataclass(frozen=True, slots=True)
class DepartGate:
    """Lượt đang trên xe ra cổng (`set_stage(DEPARTED, exit_via=GATE)`)."""

    visit: int


type Step = OpenVisit | SetCustoms | PlaceVisit | MoveVisit | RemoveVisit | DepartGate


@dataclass(frozen=True, slots=True)
class SeedPlan:
    """Kế hoạch đầy đủ; `steps` theo đúng thứ tự ghi, tham chiếu lượt theo chỉ số trong
    `visits`."""

    now: datetime
    blocks: tuple[DefaultBlock, ...]
    equipment: tuple[EquipmentSpec, ...]
    voyages: tuple[VoyageSpec, ...]
    visits: tuple[VisitSpec, ...]
    steps: tuple[Step, ...]

    @property
    def layouts(self) -> dict[str, BlockLayout]:
        return {block.code: block.layout for block in self.blocks}


@dataclass(frozen=True, slots=True)
class Replay:
    """Kết quả chạy thử kế hoạch trên nhân HC: bãi dự kiến sau các bước đã qua, và bước
    đầu tiên vi phạm (chỉ số bước, các vi phạm) nếu có; gặp vi phạm thì dừng."""

    projection: hc.Projection
    failure: tuple[int, tuple[hc.HcViolation, ...]] | None


def default_blocks() -> tuple[DefaultBlock, ...]:
    """24 block của file cấu hình mặc định, qua `check_default_blocks`. File hỏng là
    ValueError."""
    data = json.loads(DEFAULT_BLOCKS_FILE.read_text(encoding="utf-8"))
    blocks, problems = check_default_blocks(data)
    if problems:
        msg = f"File {DEFAULT_BLOCKS_FILE} sai luật bố cục: {' '.join(problems)}"
        raise ValueError(msg)
    return tuple(blocks)


def scaled(count: int, scale: float) -> int:
    """Số lượng ở quy mô `scale`: làm tròn, ít nhất 1."""
    return max(1, round(count * scale))


def build_plan(
    rng_seed: int,
    now: datetime,
    scale: float = 1.0,
    *,
    max_vgm_kg: int = DEFAULT_MAX_VGM_KG,
) -> SeedPlan:
    """Kế hoạch dữ liệu bãi mẫu (docstring module). `now` phải có múi giờ; `scale`
    dương. Kế hoạch vi phạm HC ở một bước là ValueError."""
    if now.utcoffset() is None:
        msg = "now phải có múi giờ."
        raise ValueError(msg)
    if not scale > 0:
        msg = f"scale phải dương, nhận {scale}."
        raise ValueError(msg)
    blocks = default_blocks()
    builder = _Builder(
        random.Random(rng_seed),  # noqa: S311 (dữ liệu mẫu, không phải mật mã)
        {block.code: block.layout for block in blocks},
        max_vgm_kg,
    )
    builder.history(scaled(HISTORY_VISITS, scale))
    builder.yard(scale)
    plan = SeedPlan(
        now=now,
        blocks=blocks,
        equipment=_equipment(),
        voyages=_voyages(now),
        visits=tuple(builder.visits),
        steps=tuple(builder.steps),
    )
    if (failure := replay(plan, max_vgm_kg=max_vgm_kg).failure) is not None:
        index, violations = failure
        messages = " ".join(violation.message for violation in violations)
        msg = f"Kế hoạch dữ liệu mẫu vi phạm HC ở bước {index}: {messages}"
        raise ValueError(msg)
    return plan


def replay(plan: SeedPlan, *, max_vgm_kg: int = DEFAULT_MAX_VGM_KG) -> Replay:
    """Chạy các bước đặt, dời, nhấc của kế hoạch trên nhân HC từ bãi rỗng: mỗi bước qua
    `hc.check` rồi `hc.apply`. Dừng ở bước vi phạm đầu tiên. Bước sai logic (đặt lượt
    đang ở bãi, dời hay nhấc lượt không ở bãi) là ValueError; loại bước lạ là
    TypeError. Tạo lượt, đổi cờ hải quan, ra cổng không đổi vị trí nên bỏ qua."""
    projection = hc.project(plan.layouts, [])
    where: dict[int, Slot] = {}
    for index, step in enumerate(plan.steps):
        change = _change(plan, index, step, where)
        if change is None:
            continue
        result = hc.check(projection, change, max_vgm_kg=max_vgm_kg)
        if result.violations:
            return Replay(projection=projection, failure=(index, result.violations))
        projection = hc.apply(projection, change)
        if isinstance(change, hc.Remove):
            del where[step.visit]
        else:
            where[step.visit] = change.target
    return Replay(projection=projection, failure=None)


def _change(
    plan: SeedPlan,
    index: int,
    step: Step,
    where: Mapping[int, Slot],
) -> hc.Change | None:
    """Thay đổi vị trí của một bước (`where`: ô hiện tại của các lượt trong bãi); None
    với bước không đổi vị trí (tạo lượt, đổi cờ hải quan, ra cổng)."""
    if isinstance(step, OpenVisit | SetCustoms | DepartGate):
        return None
    if isinstance(step, PlaceVisit):
        if step.visit in where:
            msg = f"Bước {index}: lượt {step.visit} đã ở bãi."
            raise ValueError(msg)
        return hc.Place(
            target=step.slot,
            container=plan.visits[step.visit].facts(step.visit),
            kind=hc.ClaimKind.OCCUPIED,
        )
    if not isinstance(step, MoveVisit | RemoveVisit):
        msg = f"Bước {index}: loại bước lạ {type(step).__name__}."
        raise TypeError(msg)
    source = where.get(step.visit)
    if source is None:
        msg = f"Bước {index}: lượt {step.visit} không ở bãi."
        raise ValueError(msg)
    if isinstance(step, MoveVisit):
        return hc.Move(source=source, target=step.target)
    return hc.Remove(source=source)


# ---------------------------------------------------------------------------
# Thiết bị và chuyến.
# ---------------------------------------------------------------------------


def _equipment() -> tuple[EquipmentSpec, ...]:
    sts = [EquipmentSpec(code=code, type=EquipmentType.STS) for code in STS_CODES]
    rtgs = []
    for index, code in enumerate(RTG_CODES):
        blocks = BLOCK_CODES[index * BLOCKS_PER_RTG : (index + 1) * BLOCKS_PER_RTG]
        rtgs.append(
            EquipmentSpec(
                code=code,
                type=EquipmentType.RTG,
                blocks=tuple(blocks),
                maintenance=code == MAINTENANCE_RTG,
            ),
        )
    return (*sts, *rtgs)


def _voyages(now: datetime) -> tuple[VoyageSpec, ...]:
    def at(hours: float) -> datetime:
        return now + timedelta(hours=hours)

    return tuple(
        VoyageSpec(
            vessel_name=template.vessel_name,
            voyage_no=template.voyage_no,
            line=f"{template.owner} {SIMULATED}",
            berth=template.berth,
            eta=at(template.eta),
            etb=at(template.etb),
            etd=at(template.etd),
            cutoff=at(template.cutoff),
        )
        for template in VOYAGES
    )


# ---------------------------------------------------------------------------
# Lượt container và các bước.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Planned:
    """Một container trong bãi trước khi có số: ô, loại hàng, lớp IMDG."""

    slot: Slot
    kind: CargoKind
    imdg_class: str | None


class _Builder:
    """Dựng lượt và bước; mọi lựa chọn ngẫu nhiên đi qua `rng` theo thứ tự cố định
    (không duyệt set, để kết quả không phụ thuộc hash của chuỗi)."""

    def __init__(
        self,
        rng: random.Random,
        layouts: Mapping[str, BlockLayout],
        max_vgm_kg: int,
    ) -> None:
        self.rng = rng
        self.layouts = layouts
        self.max_vgm_kg = max_vgm_kg
        self.visits: list[VisitSpec] = []
        self.steps: list[Step] = []
        self._numbers: set[str] = set()
        # Số của các lượt lịch sử, theo loại vỏ (reefer hay không), để dùng lại.
        self._history_numbers: dict[bool, list[str]] = {False: [], True: []}

    # -- số container --------------------------------------------------------

    def _new_number(self) -> str:
        while True:
            owner = self.rng.choice(OWNERS)
            serial = self.rng.randrange(SERIALS)
            prefix = f"{owner}{EQUIPMENT_CATEGORY}{serial:06d}"
            number = f"{prefix}{check_digit(prefix)}"
            if number not in self._numbers:
                self._numbers.add(number)
                return number

    def _history_number(self, *, reefer: bool) -> str:
        pool = self._history_numbers[reefer]
        if pool and self.rng.random() < HISTORY_REUSE_SHARE:
            return self.rng.choice(pool)
        number = self._new_number()
        pool.append(number)
        return number

    def _yard_number(self, *, reefer: bool, taken: set[str]) -> str:
        pool = self._history_numbers[reefer]
        if pool and self.rng.random() < YARD_REUSE_SHARE:
            number = self.rng.choice(pool)
            if number not in taken:
                return number
        return self._new_number()

    # -- dữ kiện lượt --------------------------------------------------------

    def _visit(
        self,
        number: str,
        direction: BlockDirection,
        kind: CargoKind,
        *,
        imdg_class: str | None,
        voyage: int | None,
    ) -> int:
        rng = self.rng
        if direction == BlockDirection.EMPTY:
            high = min(EMPTY_VGM_MAX, self.max_vgm_kg)
            vgm_kg = rng.randint(min(EMPTY_VGM_MIN, high), high)
        else:
            high = min(LADEN_VGM_MAX, self.max_vgm_kg)
            vgm_kg = rng.randint(min(LADEN_VGM_MIN, high), high)
        laden = direction != BlockDirection.EMPTY
        spec = VisitSpec(
            number=number,
            direction=direction,
            kind=kind,
            vgm_kg=vgm_kg,
            line=f"{number[:3]} {SIMULATED}",
            imdg_class=imdg_class,
            set_temperature_c=(
                rng.choice(TEMPERATURES) if kind == CargoKind.RF and laden else None
            ),
            seal_no=f"GL{rng.randrange(SERIALS):06d}" if laden else None,
            voyage=voyage if direction == BlockDirection.EXPORT else None,
            pod=rng.choice(PODS) if direction == BlockDirection.EXPORT else None,
        )
        self.visits.append(spec)
        return len(self.visits) - 1

    def _blocks_of(self, direction: BlockDirection, zone: SpecialZone) -> list[str]:
        codes = [
            code
            for code in BLOCK_CODES
            if self.layouts[code].direction == direction
            and self.layouts[code].special_zone == zone
        ]
        if not codes:
            msg = f"Bố cục không có block {direction} / {zone} cho dữ liệu mẫu."
            raise ValueError(msg)
        return codes

    def _ground_slot(self, code: str) -> Slot:
        layout = self.layouts[code]
        return Slot(
            code,
            self.rng.randint(1, layout.bays),
            self.rng.randint(1, layout.rows),
            1,
        )

    # -- lịch sử -------------------------------------------------------------

    def history(self, count: int) -> None:
        """`count` lượt đã rời cảng, lần lượt từng lượt."""
        weights = [weight for *_, weight in HISTORY_MIX]
        for _ in range(count):
            direction, kind, zone, _weight = self.rng.choices(HISTORY_MIX, weights)[0]
            blocks = self._blocks_of(direction, zone)
            number = self._history_number(reefer=kind == CargoKind.RF)
            imdg_class = self.rng.choice(IMDG_CLASSES) if kind == CargoKind.DG else None
            visit = self._visit(
                number,
                direction,
                kind,
                imdg_class=imdg_class,
                voyage=DEPARTED_VOYAGE,
            )
            source = self._ground_slot(self.rng.choice(blocks))
            target = source
            while target == source:
                target = self._ground_slot(self.rng.choice(blocks))
            self.steps.extend(
                [
                    OpenVisit(visit),
                    SetCustoms(visit, CustomsStatus.CLEARED),
                    PlaceVisit(visit, source),
                    MoveVisit(visit, target),
                ],
            )
            if direction == BlockDirection.EXPORT:
                self.steps.append(RemoveVisit(visit, YardExit.VESSEL))
            else:
                self.steps.extend(
                    [RemoveVisit(visit, YardExit.TRUCK), DepartGate(visit)],
                )

    # -- container trong bãi -------------------------------------------------

    def yard(self, scale: float) -> None:
        """Các lượt trong bãi: dồn và lẻ, đặt theo tier tăng dần."""
        planned: list[_Planned] = []
        for code, kind, count in DENSE_BLOCKS:
            # Sàn: đủ cho một bay của dải dồn (quy mô nhỏ vẫn có bay 80-95%).
            floor = self._band_range(code)[0]
            planned.extend(
                self._block(
                    code,
                    kind,
                    max(floor, scaled(count, scale)),
                    dense=True,
                ),
            )
        for codes, kind, count in SCATTERED_BLOCKS:
            tally: dict[str, int] = {}
            for _ in range(scaled(count, scale)):
                code = self.rng.choice(codes)
                tally[code] = tally.get(code, 0) + 1
            for code in sorted(tally, key=block_position):
                planned.extend(self._block(code, kind, tally[code], dense=False))
        planned.sort(
            key=lambda item: (
                item.slot.tier,
                block_position(item.slot.block_code),
                item.slot.bay,
                item.slot.row,
            ),
        )
        self._mark_empty_reefers(planned)
        held = set(
            self.rng.sample(
                range(len(planned)),
                max(1, round(len(planned) * NOT_CLEARED_SHARE)),
            ),
        )
        taken: set[str] = set()
        for index, item in enumerate(planned):
            direction = self.layouts[item.slot.block_code].direction
            number = self._yard_number(reefer=item.kind == CargoKind.RF, taken=taken)
            taken.add(number)
            visit = self._visit(
                number,
                direction,
                item.kind,
                imdg_class=item.imdg_class,
                voyage=self.rng.choice(OPEN_VOYAGES),
            )
            self.steps.append(OpenVisit(visit))
            if index not in held:
                self.steps.append(SetCustoms(visit, CustomsStatus.CLEARED))
            self.steps.append(PlaceVisit(visit, item.slot))

    def _mark_empty_reefers(self, planned: list[_Planned]) -> None:
        """Một phần container rỗng thành reefer rỗng (không cần ổ cắm); có container
        rỗng thì ít nhất một."""
        empties = [
            index
            for index, item in enumerate(planned)
            if self.layouts[item.slot.block_code].direction == BlockDirection.EMPTY
        ]
        share = round(len(empties) * EMPTY_REEFER_SHARE)
        for index in self.rng.sample(empties, max(1, share) if empties else 0):
            planned[index] = _Planned(
                slot=planned[index].slot,
                kind=CargoKind.RF,
                imdg_class=None,
            )

    def _block(
        self,
        code: str,
        kind: CargoKind,
        count: int,
        *,
        dense: bool,
    ) -> list[_Planned]:
        """`count` container của block `code`: số container mỗi bay, rồi chồng trong
        từng bay. DG mỗi bay một lớp."""
        planned: list[_Planned] = []
        for bay, bay_count, imdg_class in self._bays(code, kind, count, dense=dense):
            planned.extend(
                _Planned(slot=slot, kind=kind, imdg_class=imdg_class)
                for slot in self._stacks(code, bay, bay_count)
            )
        return planned

    def _band_range(self, code: str) -> tuple[int, int]:
        """Số container của một bay trong dải dồn: 80-95% số ô của bay."""
        layout = self.layouts[code]
        capacity = layout.rows * layout.tier_limit
        low = -(-capacity * DENSE_MIN_PERCENT // 100)
        high = capacity * DENSE_MAX_PERCENT // 100
        if not SPARSE_MAX < low <= high:
            msg = f"Block {code} quá nhỏ cho dữ liệu mẫu (bay có {capacity} ô)."
            raise ValueError(msg)
        return low, high

    def _bays(
        self,
        code: str,
        kind: CargoKind,
        count: int,
        *,
        dense: bool,
    ) -> list[tuple[int, int, str | None]]:
        """(bay, số container, lớp IMDG) của block: dải dồn liền nhau (chỉ block dồn),
        rồi các bay thưa lẻ, cách dải và cách nhau ít nhất một bay."""
        rng = self.rng
        layout = self.layouts[code]
        low, high = self._band_range(code)
        band_bays = 0
        if dense and count >= low:
            share = count * BAND_SHARE_PERCENT // 100 // ((low + high) // 2)
            band_bays = max(1, share)
        remaining = count
        band_counts = []
        for _ in range(band_bays):
            bay_count = min(remaining, rng.randint(low, high))
            band_counts.append(bay_count)
            remaining -= bay_count
        bays: list[tuple[int, int, str | None]] = []
        band: list[int] = []
        if band_counts:
            last_start = layout.bays - len(band_counts) - BAND_MARGIN_BAYS
            start = rng.randint(BAND_FIRST_BAY, max(BAND_FIRST_BAY, last_start))
            band = [start + offset for offset in range(len(band_counts))]
            dg_class = BAND_IMDG_CLASS if kind == CargoKind.DG else None
            bays.extend(
                (bay, bay_count, dg_class)
                for bay, bay_count in zip(band, band_counts, strict=True)
            )
        sparse = [
            bay
            for bay in range(1, layout.bays + 1, 2)
            if all(abs(bay - taken) >= 2 for taken in band)  # noqa: PLR2004
        ]
        rng.shuffle(sparse)
        while remaining > 0:
            if not sparse:
                msg = f"Block {code} không đủ bay cho {count} container mẫu."
                raise ValueError(msg)
            bay_count = min(remaining, rng.randint(SPARSE_MIN, SPARSE_MAX))
            dg_class = rng.choice(IMDG_CLASSES) if kind == CargoKind.DG else None
            bays.append((sparse.pop(), bay_count, dg_class))
            remaining -= bay_count
        return bays

    def _stacks(self, code: str, bay: int, count: int) -> list[Slot]:
        """`count` ô của một bay: mỗi container vào một row còn chỗ (dưới giới hạn
        tier), chọn ngẫu nhiên; chồng từ tier 1 lên."""
        layout = self.layouts[code]
        heights = [0] * layout.rows
        for _ in range(count):
            open_rows = [
                row for row in range(layout.rows) if heights[row] < layout.tier_limit
            ]
            heights[self.rng.choice(open_rows)] += 1
        return [
            Slot(code, bay, row + 1, tier)
            for row, height in enumerate(heights)
            for tier in range(1, height + 1)
        ]
