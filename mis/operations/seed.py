"""Phần dữ liệu bãi mẫu của lệnh `manage.py seed_demo` (FR-23; story 2.6).

Ghi kế hoạch `rules.seed_plan.build_plan(RNG_SEED, now, MIS_SEED_YARD_SCALE)` qua các
hàm lõi, trong transaction của `seed_demo` (tác nhân SYSTEM):
- `yard.services.load_default_blocks_core`: 24 block mặc định;
- `services.create_equipment_core`, `assign_rtg_blocks_core`,
  `set_equipment_status_core`: 7 STS, 20 RTG, gán block, một RTG bảo trì;
- `services.create_vessel_visit_core`: 6 chuyến giả lập;
- các bước của kế hoạch: `containers.services.ensure_visit` (ARRIVAL),
  `set_customs_status`, `set_stage` (ra cổng), `yard.services.place/move/remove`
  (`cause = SEED`).
Không ghi thẳng ORM của module khác, không bỏ qua `place` hay nhân HC. Lỗi ở bước nào
thì `seed_demo` rollback toàn bộ; kế hoạch sai (ValueError) thành `SeedError` để lệnh in
câu lỗi kèm "Không ghi gì.". Mọi bản ghi mang thời điểm lúc chạy lệnh.

`existing_data()` báo bãi đã có block, thiết bị, chuyến hay container: có thì lệnh
không ghi gì, như phần tài khoản.

`MIS_SEED_PARTS` trong `config/settings/base.py` trỏ tới `DEMO_YARD` (sau tài khoản).
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings
from django.utils import timezone

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.catalog import services as catalog_services
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import vessel_visit as vessel_rules
from mis.common.services import SeedError
from mis.common.services import SeedPart
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.operations import services
from mis.operations.rules import seed_plan
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.common.services import SeedOptions

# Seed cố định của kế hoạch: cùng seed, cùng quy mô thì cùng bãi.
RNG_SEED = 42
LABEL = "Bãi mẫu"


def _count(value: int) -> str:
    """Số có dấu chấm ngăn hàng nghìn (1.000)."""
    return f"{value:,}".replace(",", ".")


def existing_yard_data() -> list[str]:
    """Dữ liệu bãi đã có, mỗi mục một câu; rỗng là chưa có. Chỉ đọc."""
    found = []
    if blocks := catalog_services.list_blocks().count:
        found.append(f"{_count(blocks)} block")
    if equipment := catalog_services.list_equipment().count:
        found.append(f"{_count(equipment)} thiết bị")
    if voyages := services.list_vessel_visits(limit=1).count:
        found.append(f"{_count(voyages)} chuyến tàu")
    if visits := containers_services.count_visits():
        found.append(f"{_count(visits)} lượt container")
    return found


def _visit_data(spec: seed_plan.VisitSpec, voyage_ids: list[int]) -> dict[str, Any]:
    """Dữ liệu vào `ensure_visit` của một lượt trong kế hoạch."""
    return {
        visit_rules.NUMBER: spec.number,
        visit_rules.DIRECTION: spec.direction.value,
        visit_rules.KIND: spec.kind.value,
        visit_rules.IMDG_CLASS: spec.imdg_class,
        visit_rules.VGM_KG: spec.vgm_kg,
        visit_rules.SET_TEMPERATURE_C: spec.set_temperature_c,
        visit_rules.SEAL_NO: spec.seal_no,
        visit_rules.VESSEL_VISIT_ID: (
            voyage_ids[spec.voyage] if spec.voyage is not None else None
        ),
        visit_rules.POD: spec.pod,
        visit_rules.LINE: spec.line,
    }


def _write_equipment(actor: Actor, plan: seed_plan.SeedPlan) -> None:
    versions = {}
    for spec in plan.equipment:
        created = services.create_equipment_core(
            actor,
            equipment_rules.NewEquipment(code=spec.code, type=spec.type),
        )
        versions[created.code] = created.version
    for spec in plan.equipment:
        if spec.blocks:
            services.assign_rtg_blocks_core(
                actor,
                spec.code,
                equipment_rules.BlockAssignment(
                    version=versions[spec.code],
                    blocks=spec.blocks,
                ),
            )
    for spec in plan.equipment:
        if spec.maintenance:
            services.set_equipment_status_core(
                actor,
                spec.code,
                equipment_rules.EquipmentStatus.MAINTENANCE,
            )


def _write_voyages(actor: Actor, plan: seed_plan.SeedPlan) -> list[int]:
    return [
        services.create_vessel_visit_core(
            actor,
            vessel_rules.NewVesselVisit(
                vessel_name=voyage.vessel_name,
                voyage_no=voyage.voyage_no,
                line=voyage.line,
                berth=voyage.berth,
                eta=voyage.eta.isoformat(),
                etb=voyage.etb.isoformat(),
                etd=voyage.etd.isoformat(),
                cutoff=voyage.cutoff.isoformat(),
            ),
        ).id
        for voyage in plan.voyages
    ]


class _Run:
    """Chạy các bước của kế hoạch qua hàm lõi; đếm sự kiện vị trí và lượt đã rời."""

    def __init__(
        self,
        actor: Actor,
        plan: seed_plan.SeedPlan,
        voyage_ids: list[int],
    ) -> None:
        self.actor = actor
        self.plan = plan
        self.voyage_ids = voyage_ids
        self.container_ids: dict[int, int] = {}
        self.in_yard = 0
        self.departed = 0
        self.events = 0

    def step(self, step: seed_plan.Step) -> None:
        match step:
            case seed_plan.OpenVisit(visit=visit):
                result = containers_services.ensure_visit(
                    purpose=visit_rules.VisitPurpose.ARRIVAL,
                    data=_visit_data(self.plan.visits[visit], self.voyage_ids),
                )
                if not result.created:
                    msg = (
                        f"Kế hoạch dữ liệu mẫu: lượt {visit} "
                        f"({result.container.number}) trùng một lượt đang mở."
                    )
                    raise ValueError(msg)
                self.container_ids[visit] = result.container.pk
            case seed_plan.SetCustoms(visit=visit, status=status):
                containers_services.set_customs_status(
                    self.container_ids[visit],
                    status,
                )
            case seed_plan.PlaceVisit(visit=visit, slot=slot):
                yard_services.place(
                    self.actor,
                    container_id=self.container_ids[visit],
                    slot=slot,
                    cause=EventCause.SEED,
                )
                self.in_yard += 1
                self.events += 1
            case seed_plan.MoveVisit(visit=visit, target=target):
                yard_services.move(
                    self.actor,
                    container_id=self.container_ids[visit],
                    target=target,
                    cause=EventCause.SEED,
                )
                self.events += 1
            case seed_plan.RemoveVisit(visit=visit, exit_via=exit_via):
                yard_services.remove(
                    self.actor,
                    container_id=self.container_ids[visit],
                    exit_via=exit_via,
                    cause=EventCause.SEED,
                )
                self.in_yard -= 1
                self.events += 1
                if exit_via == YardExit.VESSEL:
                    self.departed += 1
            case seed_plan.DepartGate(visit=visit):
                containers_services.set_stage(
                    self.container_ids[visit],
                    visit_rules.Stage.DEPARTED,
                    exit_via=visit_rules.ExitVia.GATE,
                )
                self.departed += 1
            case _:
                msg = f"Loại bước lạ trong kế hoạch dữ liệu mẫu: {type(step).__name__}."
                raise TypeError(msg)


def _write_yard(actor: Actor, options: SeedOptions) -> list[str]:
    """Ghi bãi mẫu; trả các câu tóm tắt số lượng để lệnh in ra."""
    del options  # Phần này không cần mật khẩu demo.
    now = timezone.now().replace(second=0, microsecond=0)
    try:
        plan = seed_plan.build_plan(
            RNG_SEED,
            now,
            settings.MIS_SEED_YARD_SCALE,
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        blocks = yard_services.load_default_blocks_core(actor)
        _write_equipment(actor, plan)
        voyage_ids = _write_voyages(actor, plan)
        run = _Run(actor, plan, voyage_ids)
        for step in plan.steps:
            run.step(step)
    except ValueError as error:
        # Kế hoạch sai (vi phạm HC, lượt trùng): lệnh in câu lỗi, không traceback.
        raise SeedError(str(error)) from error

    sts = [
        spec
        for spec in plan.equipment
        if spec.type == equipment_rules.EquipmentType.STS
    ]
    rtgs = [
        spec
        for spec in plan.equipment
        if spec.type == equipment_rules.EquipmentType.RTG
    ]
    assigned = [spec for spec in rtgs if spec.blocks]
    maintenance = [spec.code for spec in rtgs if spec.maintenance]
    reused = sum(
        1
        for visits in Counter(visit.number for visit in plan.visits).values()
        if visits > 1
    )
    return [
        f"{_count(blocks.count)} block",
        f"{_count(len(sts))} STS ({sts[0].code} đến {sts[-1].code})",
        (
            f"{_count(len(rtgs))} RTG ({_count(len(assigned))} chiếc phụ trách block, "
            f"{', '.join(maintenance)} đang bảo trì)"
        ),
        f"{_count(len(voyage_ids))} chuyến tàu giả lập",
        f"{_count(run.in_yard)} container trong bãi",
        f"{_count(run.departed)} lượt đã rời cảng",
        f"{_count(run.events)} sự kiện vị trí",
        f"{_count(reused)} số container có từ hai lượt trở lên",
    ]


DEMO_YARD = SeedPart(
    label=LABEL,
    existing_data=existing_yard_data,
    write=_write_yard,
)
