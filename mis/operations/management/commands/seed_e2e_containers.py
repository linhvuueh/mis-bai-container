"""Đặt vài container cố định cho test e2e vào CSDL local (story 2.9 phần B).

Chỉ dùng ở local. CI và CSDL e2e không chạy `seed_demo`, nên test "API thật" của D2
(`block-bay.spec.ts`) và D7 (`container.spec.ts`) không có container nào để đối
chiếu. `scripts/check.sh e2e` gọi lệnh này trước Playwright, cạnh
`reset_e2e_equipment`.

Dữ liệu (mã chủ sở hữu `EZE`, không trùng seed demo TCX/MIN/VNL; đúng chữ số kiểm tra):
- Số A `EZEU 000001 6`: một lượt cũ đã rời (đặt, dời, nhấc lên tàu, nên DEPARTED qua
  VESSEL) và một lượt IN_YARD đã thông quan, có VGM (đủ điều kiện xếp).
- Số B `EZEU 000002 1`: hàng xuất IN_YARD chưa thông quan (NOT_CLEARED), nên bị giữ.

Mọi bước đi qua `containers.services.ensure_visit` + `yard.services.place/move/remove`
(`cause = SEED`, tác nhân SYSTEM), nên qua đủ 8 HC và ghi OperationEvent như seed demo.
Không ghi thẳng ORM của module nào.

Chạy lại được: OperationEvent không xóa được, nên lệnh không xóa gì; phần nào đã có thì
bỏ qua (số A đã có lượt đã rời thì không tạo lượt cũ nữa, đã có lượt mở thì không tạo
lượt mới; lượt mở còn EXPECTED thì đặt vào bãi).

Ô đặt chọn trên dữ liệu đang có: thử lần lượt ô tier 1 của một bay trống ở các block
hàng xuất thường (không phải block mà test D9 sửa bố cục); lần đặt nào bị HC hay ô đã có
chủ thì thử ô kế. Lượt đầu tiên đặt ở bay nào thì các lượt sau trong cùng lần chạy dùng
các row khác của bay đó, để D2 thấy cả hai container trên một mặt cắt. Không tìm được ô
thì báo lỗi, không ghi gì. Bãi chưa có block nào (CSDL mới của CI) thì nạp 24 block mặc
định trước, như test e2e nạp qua API.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không ghi gì.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.catalog import services as catalog_services
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import Stage
from mis.operations.management.e2e import SEED_PREFIX
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mis.catalog.services import BlockView

# Số A: lượt cũ đã rời và lượt đang ở bãi. Số B: hàng xuất bị giữ (chưa thông quan).
NUMBER_A = f"{SEED_PREFIX}0000016"
NUMBER_B = f"{SEED_PREFIX}0000021"
VGM_KG = 20_400
POD = "SGSIN"
LINE = "E2E LINE"

# Block được thử, theo thứ tự (hàng xuất thường theo cấu hình mặc định). Không có F3,
# H5: test D9 (`cau-hinh-bai.spec.ts`) sửa bố cục hai block đó trên API thật, container
# nằm ở đó làm lần sửa bị 409.
PREFERRED_BLOCKS = ("F6", "H6", "F2", "H2", "F1", "H1", "F4", "H4")
FIRST_TIER = 1

# Lỗi của một lần đặt hay dời mà thử ô khác thì có thể qua.
_RETRY_CODES = frozenset({ErrorCode.HC_VIOLATION, ErrorCode.SLOT_TAKEN})

NO_SLOT = (
    "Không tìm được ô trống qua đủ HC cho container e2e: cần một bay trống ở block "
    "hàng xuất thường ({blocks}). Không ghi gì."
)


def _visit_data(number: str) -> dict[str, object]:
    return {
        visit_rules.NUMBER: number,
        visit_rules.DIRECTION: BlockDirection.EXPORT.value,
        visit_rules.KIND: "GP",
        visit_rules.VGM_KG: VGM_KG,
        visit_rules.POD: POD,
        visit_rules.LINE: LINE,
    }


def _open_visit(number: str) -> int:
    result = containers_services.ensure_visit(
        purpose=visit_rules.VisitPurpose.ARRIVAL,
        data=_visit_data(number),
    )
    return result.container.pk


@dataclass
class _Slots:
    """Chọn ô cho các lần đặt và dời của một lần chạy (xem docstring module)."""

    # Bay của lần đặt đầu tiên trong lần chạy này (block, bay, số row).
    home: tuple[str, int, int] | None = None

    def _blocks(self) -> list[BlockView]:
        blocks = {block.code: block for block in catalog_services.list_blocks().items}
        return [
            blocks[code]
            for code in PREFERRED_BLOCKS
            if code in blocks
            and blocks[code].direction == BlockDirection.EXPORT
            and blocks[code].special_zone == SpecialZone.NONE
        ]

    def candidates(self) -> Iterator[Slot]:
        if self.home is not None:
            code, bay, rows = self.home
            for row in range(1, rows + 1):
                yield Slot(code, bay, row, FIRST_TIER)
        for block in self._blocks():
            block_id = catalog_services.find_block_id(block.code)
            if block_id is None:
                continue
            used = yard_services.bay_counts(block_id)
            # Bay trống, từ bay cuối về đầu (seed demo dồn container vào các bay đầu).
            for bay in range(block.bays, 0, -1):
                if bay not in used:
                    yield Slot(block.code, bay, 1, FIRST_TIER)

    def _remember(self, slot: Slot) -> None:
        if self.home is None:
            rows = next(
                block.rows for block in self._blocks() if block.code == slot.block_code
            )
            self.home = (slot.block_code, slot.bay, rows)

    def place(self, container_id: int) -> Slot:
        for slot in self.candidates():
            try:
                with transaction.atomic():
                    yard_services.place(
                        SYSTEM,
                        container_id=container_id,
                        slot=slot,
                        cause=EventCause.SEED,
                    )
            except DomainError as error:
                if error.code in _RETRY_CODES:
                    continue
                raise
            self._remember(slot)
            return slot
        raise CommandError(NO_SLOT.format(blocks=", ".join(PREFERRED_BLOCKS)))

    def move(self, container_id: int, source: Slot) -> Slot:
        for slot in self.candidates():
            if slot == source:
                continue
            try:
                with transaction.atomic():
                    yard_services.move(
                        SYSTEM,
                        container_id=container_id,
                        target=slot,
                        cause=EventCause.SEED,
                    )
            except DomainError as error:
                if error.code in _RETRY_CODES:
                    continue
                raise
            return slot
        raise CommandError(NO_SLOT.format(blocks=", ".join(PREFERRED_BLOCKS)))


def _open_stage(number: str) -> tuple[bool, int | None, Stage | None]:
    """(đã có lượt đã rời, id lượt đang mở, giai đoạn lượt đang mở) của một số."""
    visits = containers_services.visits_of_number(number)
    departed = any(visit.stage == Stage.DEPARTED for visit in visits)
    current = next(
        (visit for visit in visits if visit.stage in visit_rules.OPEN_STAGES),
        None,
    )
    if current is None:
        return departed, None, None
    return departed, current.id, current.stage


def _ensure_in_yard(
    slots: _Slots,
    number: str,
    customs: CustomsStatus,
    open_id: int | None,
    open_stage: Stage | None,
) -> str | None:
    """Lượt mở của `number` nằm trong bãi; trả câu tóm tắt nếu vừa ghi gì."""
    if open_stage == Stage.IN_YARD:
        return None
    if open_id is None or open_stage is None:
        open_id = _open_visit(number)
    elif open_stage != Stage.EXPECTED:
        msg = (
            f"Container e2e {number} đang có lượt mở ở giai đoạn "
            f"{visit_rules.STAGE_LABELS[open_stage]}; không đặt vào bãi được. "
            "Không ghi gì."
        )
        raise CommandError(msg)
    containers_services.set_customs_status(open_id, customs)
    slot = slots.place(open_id)
    return f"{number} vào bãi tại {slot}"


@entrypoint
def seed_e2e_containers() -> list[str]:
    """Ghi phần còn thiếu của dữ liệu e2e; trả các câu tóm tắt việc đã ghi."""
    done: list[str] = []
    if not catalog_services.has_blocks():
        yard_services.load_default_blocks_core(SYSTEM)
        done.append("nạp 24 block mặc định")
    slots = _Slots()

    departed, open_id, open_stage = _open_stage(NUMBER_A)
    if not departed and open_id is None:
        old_id = _open_visit(NUMBER_A)
        containers_services.set_customs_status(old_id, CustomsStatus.CLEARED)
        placed = slots.place(old_id)
        moved = slots.move(old_id, placed)
        yard_services.remove(
            SYSTEM,
            container_id=old_id,
            exit_via=YardExit.VESSEL,
            cause=EventCause.SEED,
        )
        done.append(f"lượt cũ của {NUMBER_A}: đặt {placed}, dời {moved}, lên tàu")
    if line := _ensure_in_yard(
        slots,
        NUMBER_A,
        CustomsStatus.CLEARED,
        open_id,
        open_stage,
    ):
        done.append(line)

    _, open_id, open_stage = _open_stage(NUMBER_B)
    if line := _ensure_in_yard(
        slots,
        NUMBER_B,
        CustomsStatus.NOT_CLEARED,
        open_id,
        open_stage,
    ):
        done.append(line)
    return done


class Command(BaseCommand):
    help = (
        f"Đặt container e2e {NUMBER_A} (lượt cũ đã rời và lượt đang ở bãi) và "
        f"{NUMBER_B} (bị giữ) nếu chưa có. Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh seed_e2e_containers chỉ chạy khi DEBUG=True (môi trường local). "
                "Không ghi gì."
            )
            raise CommandError(msg)

        try:
            done = seed_e2e_containers()
        except DomainError as error:
            msg = f"Không ghi được container e2e: {error.message} Không ghi gì."
            raise CommandError(msg) from error

        if not done:
            self.stdout.write("Container e2e đã có đủ, không ghi gì.")
            return
        self.stdout.write(
            self.style.SUCCESS(f"Đã ghi container e2e: {'; '.join(done)}."),
        )
