"""Lớp services của `operations` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Mỗi thao tác ghi có một hàm lõi (`..._core`: kiểm đang ở trong transaction, không tự
mở) và một vỏ `@entrypoint` mỏng cùng tên thao tác; lớp api gọi vỏ, service điều phối
gọi hàm lõi.

Thiết bị (story 2.2): `operations` là điểm vào ghi Equipment và nhóm trường "RTG phụ
trách" của Block (AD-4). Hai bảng thuộc `catalog`: `operations` chỉ gọi hàm của
`catalog.services`, không đọc ORM của `catalog`. Mỗi lần ghi có nhật ký kiểm toán (tác
nhân là người gọi).

Tàu/chuyến (story 2.3): `operations` là điểm vào thêm và sửa VesselVisit (bảng của
`catalog`, AD-4), cùng cách như thiết bị.

Dữ kiện container đổi (story 3.4 phần A): `lock_container_facts` (khóa trước) và
`on_facts_changed` (phản ứng: `yard.services.revalidate`, rồi đọc điều kiện) cho điểm
vào `gate.services.update_container_facts`. `lock_containers_facts` (story 3.5): khóa
trước của nhiều container cho mỗi lô của import cờ hải quan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.utils import timezone

from mis.catalog import services as catalog_services
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import vessel_visit as visit_rules
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock
from mis.common.pagination import MAX_LIMIT
from mis.containers import services as containers_services
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping

    from mis.common.actors import Actor
    from mis.containers.rules.visit import AlertKind

# Key duy nhất của khóa `(RTG_ASSIGNMENT, key)`: mọi lần gán block chạy lần lượt.
RTG_ASSIGNMENT_KEY = 0


def list_equipment() -> catalog_services.EquipmentList:
    """Danh sách thiết bị của `catalog` (`GET /api/equipment`). Chỉ đọc."""
    return catalog_services.list_equipment()


def find_equipment_id(code: str) -> int | None:
    """Id của thiết bị mang mã `code` (không phân biệt hoa thường); None nếu không có.
    Chỉ đọc. Lớp api dùng làm id đối tượng của `Idempotency-Key`."""
    return catalog_services.find_equipment_id(code)


def _lock_equipment(code: str) -> catalog_services.LockedEquipment:
    """Tìm thiết bị theo mã rồi khóa dòng; không có thì 404 `NOT_FOUND`."""
    equipment_id = catalog_services.find_equipment_id(code)
    if equipment_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    equipment = catalog_services.lock_equipment_rows([equipment_id]).get(equipment_id)
    if equipment is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return equipment


def _clean_code(raw: str) -> str:
    """Mã sau `clean_code`; sai định dạng thì 422 `VALIDATION_ERROR` ở `code`."""
    code = equipment_rules.clean_code(raw)
    if problems := equipment_rules.check_code(code):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={equipment_rules.CODE: problems},
        )
    return code


def _refuse_taken_code(code: str, *, except_id: int | None = None) -> None:
    if catalog_services.equipment_code_taken(code, except_id=except_id):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={equipment_rules.CODE: [equipment_rules.CODE_TAKEN]},
        )


# ---------------------------------------------------------------------------
# Thêm, sửa mã.
# ---------------------------------------------------------------------------


def create_equipment_core(
    actor: Actor,
    new: equipment_rules.NewEquipment,
) -> catalog_services.EquipmentView:
    """Thêm một STS hoặc RTG (FR-03): trạng thái ACTIVE, `version` 1, chưa phụ trách
    block nào. Không cần lý do.

    Mã được bỏ khoảng trắng đầu/cuối và viết hoa trước khi kiểm. Mã sai định dạng, hoặc
    đã có (kể cả khác hoa thường, kể cả do một lần thêm khác chạy đồng thời) thì 422
    `VALIDATION_ERROR` ở `code` và không tạo gì. Ghi qua `catalog.services`, kèm nhật
    ký `EQUIPMENT_CREATE`.
    """
    require_transaction()
    code = _clean_code(new.code)
    _refuse_taken_code(code)
    equipment_id = catalog_services.create_equipment_core(
        actor,
        equipment_rules.NewEquipment(code=code, type=new.type),
    )
    return catalog_services.get_equipment(equipment_id)


@entrypoint
def create_equipment(
    actor: Actor,
    new: equipment_rules.NewEquipment,
) -> catalog_services.EquipmentView:
    """Vỏ `@entrypoint` của `create_equipment_core` (POST /api/equipment)."""
    return create_equipment_core(actor, new)


def update_equipment_core(
    actor: Actor,
    code: str,
    changes: equipment_rules.EquipmentChanges,
) -> catalog_services.EquipmentView:
    """Sửa mã một thiết bị (kèm `version`). Không đổi được loại. Không cần lý do.

    Thứ tự:
    1. không có thiết bị mang mã `code` thì 404 `NOT_FOUND`;
    2. khóa dòng Equipment;
    3. `version` khác bản hiện tại thì 409 `STALE_VERSION`;
    4. mã mới sai định dạng thì 422 `VALIDATION_ERROR` ở `code`;
    5. mã không đổi (kể cả chỉ khác hoa thường hay khoảng trắng) thì trả thiết bị như
       cũ: `version` giữ nguyên, không nhật ký;
    6. mã mới đã có ở thiết bị khác thì 422 ở `code`;
    7. ghi qua `catalog.services`: `version` + 1, nhật ký `EQUIPMENT_UPDATE` với mã
       trước/sau.

    Hai lần sửa đồng thời cùng thiết bị đi lần lượt nhờ khóa dòng: lần sau thấy version
    mới nên nhận 409 `STALE_VERSION`. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    equipment = _lock_equipment(code)
    if equipment.version != changes.version:
        raise DomainError(ErrorCode.STALE_VERSION)
    if changes.code is not None:
        new_code = _clean_code(changes.code)
        if new_code != equipment.code:
            _refuse_taken_code(new_code, except_id=equipment.id)
            catalog_services.write_equipment_code_core(actor, equipment, new_code)
    return catalog_services.get_equipment(equipment.id)


@entrypoint
def update_equipment(
    actor: Actor,
    code: str,
    changes: equipment_rules.EquipmentChanges,
) -> catalog_services.EquipmentView:
    """Vỏ `@entrypoint` của `update_equipment_core` (PATCH /api/equipment/{code})."""
    return update_equipment_core(actor, code, changes)


# ---------------------------------------------------------------------------
# Đổi trạng thái.
# ---------------------------------------------------------------------------


def after_rtg_status_change(
    rtg_id: int,
    status: equipment_rules.EquipmentStatus,
) -> None:
    """Chỗ gắn phản ứng của Epic 4 (story 4.10) khi một RTG đổi trạng thái.

    `set_equipment_status_core` gọi hàm này sau khi đã ghi trạng thái mới của RTG
    `rtg_id`, cùng transaction, chỉ với RTG, không với STS. Phản ứng của 4.10: RTG
    chuyển MAINTENANCE thì trả các lệnh chưa làm của nó về hàng đợi và tính lại RTG cho
    các lệnh đó; RTG về ACTIVE thì tính lại RTG cho lệnh đang chờ ở các block nó phụ
    trách. Ném DomainError thì cả lần đổi trạng thái rollback.

    Khóa: lúc gọi hook, transaction đang giữ khóa dòng Equipment của RTG này (bước 4 của
    thứ tự khóa ở `common/locks.py`). Hook KHÔNG được lấy khóa nào đứng trước khóa đó
    trong thứ tự (đảo thứ tự là deadlock):
    - `(RTG_ASSIGNMENT, 0)` (bước 1), để tập block của RTG không đổi giữa chừng;
    - `(BLOCK, block_id)` (bước 2) của các block RTG phụ trách;
    - khóa dòng lệnh / Container (bước 3).
    4.10 cần các khóa đó thì lấy trong `set_equipment_status_core`, trước
    `lock_equipment_rows` (tức trước `_lock_equipment`), rồi hook chỉ dùng chúng.

    Story 2.2 chưa có lệnh nên không làm gì. Block phụ trách giữ nguyên khi RTG bảo trì.
    """


def set_equipment_status_core(
    actor: Actor,
    code: str,
    status: equipment_rules.EquipmentStatus,
) -> catalog_services.EquipmentView:
    """Chuyển thiết bị sang ACTIVE hoặc MAINTENANCE. Không cần lý do. RTG bảo trì vẫn
    giữ block phụ trách.

    Thứ tự: không có thiết bị thì 404; khóa dòng Equipment; đang ở đúng trạng thái
    `status` thì 409 `INVALID_TRANSITION` ("… đang bảo trì." / "… đang hoạt động."); ghi
    qua `catalog.services` (`version` + 1, nhật ký `EQUIPMENT_STATUS` trước/sau); với
    RTG thì gọi `after_rtg_status_change`. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    equipment = _lock_equipment(code)
    if equipment.status == status:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=equipment_rules.ALREADY_IN_STATUS[status].format(
                code=equipment.code,
            ),
        )
    catalog_services.write_equipment_status_core(actor, equipment, status)
    if equipment.type is equipment_rules.EquipmentType.RTG:
        after_rtg_status_change(equipment.id, status)
    return catalog_services.get_equipment(equipment.id)


@entrypoint
def set_equipment_status(
    actor: Actor,
    code: str,
    status: equipment_rules.EquipmentStatus,
) -> catalog_services.EquipmentView:
    """Vỏ `@entrypoint` của `set_equipment_status_core`
    (POST /api/equipment/{code}/status)."""
    return set_equipment_status_core(actor, code, status)


# ---------------------------------------------------------------------------
# Gán block cho RTG.
# ---------------------------------------------------------------------------


def after_rtg_blocks_change(
    block_rtgs: Mapping[int, tuple[int | None, int | None]],
) -> None:
    """Chỗ gắn phản ứng của Epic 4 (story 4.10) khi tập block của RTG đổi.

    `assign_rtg_blocks_core` gọi hàm này sau khi đã ghi, cùng transaction.
    `block_rtgs`: id block -> (id RTG cũ, id RTG mới), None là không có RTG; chỉ các
    block đổi RTG. Phản ứng của 4.10: trả các lệnh chưa làm của RTG cũ trong những block
    đó về hàng đợi và tính lại RTG cho chúng. Ném DomainError thì cả lần gán rollback.

    Khóa: lúc gọi hook, transaction đang giữ `(RTG_ASSIGNMENT, 0)` (bước 1 của thứ tự
    khóa ở `common/locks.py`), khóa dòng Equipment của các RTG đổi tập block và khóa
    dòng các Block đổi RTG (bước 4). Hook KHÔNG được lấy khóa nào đứng trước khóa dòng
    Equipment trong thứ tự (đảo thứ tự là deadlock):
    - `(BLOCK, block_id)` (bước 2) của các block đổi RTG;
    - khóa dòng lệnh / Container (bước 3).
    4.10 cần các khóa đó thì lấy trong `assign_rtg_blocks_core`, sau
    `(RTG_ASSIGNMENT, 0)` và trước `lock_equipment_rows` (lúc đó kế hoạch đã cho biết
    block nào đổi RTG), rồi hook chỉ dùng chúng.

    Story 2.2 chưa có lệnh nên không làm gì.
    """


def assign_rtg_blocks_core(
    actor: Actor,
    code: str,
    assignment: equipment_rules.BlockAssignment,
) -> catalog_services.EquipmentList:
    """Đặt tập block RTG `code` phụ trách (thay hẳn tập cũ), kèm `version` của RTG; trả
    danh sách thiết bị như `GET /api/equipment`.

    Block đang thuộc RTG khác thì chuyển sang RTG này; block của RTG này không có trong
    tập mới thì không còn RTG (tập rỗng là bỏ gán hết). Mỗi block đổi RTG:
    `rtg_version` + 1. Mỗi RTG đổi tập block (cả RTG mất block): `version` + 1 và một
    nhật ký `EQUIPMENT_BLOCKS` với danh sách block trước/sau. Tập không đổi thì không
    ghi gì (`version` giữ nguyên).

    Thứ tự:
    1. khóa advisory `(RTG_ASSIGNMENT, 0)`: mọi lần gán chạy lần lượt;
    2. không có thiết bị mang mã `code` thì 404 `NOT_FOUND`;
    3. đọc RTG phụ trách của mọi block (không lần gán nào khác đổi được khi đang giữ
       khóa ở bước 1) và lập kế hoạch;
    4. khóa dòng Equipment của RTG này và các RTG mất block, theo id tăng, rồi:
       STS thì 409 `INVALID_TRANSITION`; `version` cũ thì 409 `STALE_VERSION`; mã block
       không có trong bãi thì 422 `VALIDATION_ERROR` ở `blocks`;
    5. khóa dòng các block đổi RTG, theo id tăng (Equipment trước Block, AD-28);
    6. ghi qua `catalog.services`, rồi gọi `after_rtg_blocks_change`.

    Hai lần gán đồng thời đi lần lượt nhờ khóa ở bước 1: lần sau thấy version mới nên
    nhận 409 `STALE_VERSION` nếu gửi version cũ. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    advisory_xact_lock(LockNamespace.RTG_ASSIGNMENT, RTG_ASSIGNMENT_KEY)
    rtg_id = catalog_services.find_equipment_id(code)
    if rtg_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)

    chosen = equipment_rules.chosen_blocks(assignment.blocks)
    blocks = {block.code: block for block in catalog_services.list_block_rtgs()}
    unknown = equipment_rules.unknown_blocks(chosen, blocks)
    plan = equipment_rules.plan_assignment(
        rtg_id,
        chosen,
        {block_code: block.rtg_id for block_code, block in blocks.items()},
    )

    equipment = catalog_services.lock_equipment_rows({rtg_id, *plan.rtg_blocks})
    rtg = equipment.get(rtg_id)
    if rtg is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if rtg.type is not equipment_rules.EquipmentType.RTG:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=equipment_rules.NOT_AN_RTG.format(code=rtg.code),
        )
    if rtg.version != assignment.version:
        raise DomainError(ErrorCode.STALE_VERSION)
    if unknown:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=unknown)
    if plan.is_empty:
        return catalog_services.list_equipment()

    locked_blocks = catalog_services.lock_block_rtg_rows(
        blocks[block_code].id for block_code in plan.moves
    )
    moves = [
        catalog_services.BlockRtgMove(
            block=locked_blocks[blocks[block_code].id],
            rtg_id=new_rtg_id,
        )
        for block_code, new_rtg_id in plan.moves.items()
    ]
    changes = [
        catalog_services.RtgBlocksChange(
            rtg=equipment[changed_id],
            before=before,
            after=after,
        )
        for changed_id, (before, after) in sorted(plan.rtg_blocks.items())
    ]
    catalog_services.write_rtg_assignment_core(actor, moves, changes)
    after_rtg_blocks_change(
        {move.block.id: (move.block.rtg_id, move.rtg_id) for move in moves},
    )
    return catalog_services.list_equipment()


@entrypoint
def assign_rtg_blocks(
    actor: Actor,
    code: str,
    assignment: equipment_rules.BlockAssignment,
) -> catalog_services.EquipmentList:
    """Vỏ `@entrypoint` của `assign_rtg_blocks_core`
    (PUT /api/equipment/{code}/blocks)."""
    return assign_rtg_blocks_core(actor, code, assignment)


# ---------------------------------------------------------------------------
# Tàu/chuyến (FR-01; story 2.3).
# ---------------------------------------------------------------------------


def list_vessel_visits(
    *,
    limit: int = MAX_LIMIT,
    offset: int = 0,
    open_only: bool = False,
) -> catalog_services.VesselVisitPage:
    """Danh sách chuyến của `catalog` (`GET /api/vessel-visits`). Chỉ đọc.

    `open_only` (story 3.1): chỉ chuyến có cut-off sau giờ máy chủ lúc đọc, sắp theo
    cut-off tăng (ô chọn chuyến khi đăng ký hạ hàng xuất)."""
    return catalog_services.list_vessel_visits(
        limit=limit,
        offset=offset,
        cutoff_after=timezone.now() if open_only else None,
    )


def _refuse_taken_visit(
    data: visit_rules.VesselVisitData,
    *,
    except_id: int | None = None,
) -> None:
    if catalog_services.vessel_visit_taken(
        data.vessel_name,
        data.voyage_no,
        except_id=except_id,
    ):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={visit_rules.VOYAGE_NO: [visit_rules.VISIT_TAKEN]},
        )


def create_vessel_visit_core(
    actor: Actor,
    new: visit_rules.NewVesselVisit,
) -> catalog_services.VesselVisitView:
    """Thêm một chuyến (FR-01): `version` 1. Không cần lý do.

    Tên tàu, số chuyến được bỏ khoảng trắng đầu/cuối, gộp khoảng trắng giữa, viết hoa;
    thời điểm (ISO-8601 có múi giờ) đổi về UTC. Thiếu trường, sai định dạng hay sai thứ
    tự thời gian thì 422 `VALIDATION_ERROR` theo trường. Cặp (tên tàu, số chuyến) đã có
    (kể cả khác hoa thường, kể cả do một lần thêm khác chạy đồng thời) thì 422 ở
    `voyage_no`. Bị từ chối thì không tạo gì. Ghi qua `catalog.services`, kèm nhật ký
    `VESSEL_VISIT_CREATE`.
    """
    require_transaction()
    data, errors = visit_rules.new_visit(new)
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    _refuse_taken_visit(data)
    visit_id = catalog_services.create_vessel_visit_core(actor, data)
    return catalog_services.get_vessel_visit(visit_id)


@entrypoint
def create_vessel_visit(
    actor: Actor,
    new: visit_rules.NewVesselVisit,
) -> catalog_services.VesselVisitView:
    """Vỏ `@entrypoint` của `create_vessel_visit_core` (POST /api/vessel-visits)."""
    return create_vessel_visit_core(actor, new)


def after_vessel_schedule_change(
    visit_id: int,
    before: visit_rules.VesselSchedule,
    after: visit_rules.VesselSchedule,
) -> None:
    """Chỗ gắn phản ứng của Epic 6 (story 6.6, FR-17) khi lịch một chuyến đổi.

    `update_vessel_visit_core` gọi hàm này sau khi đã ghi chuyến `visit_id`, cùng
    transaction, chỉ khi ETA, ETB, ETD hay cut-off đổi; `before`, `after` là lịch trước
    và sau (UTC). Phản ứng của 6.6: sinh kế hoạch thay thế cho kế hoạch tàu của chuyến.
    Ném DomainError thì cả lần sửa rollback.

    Khóa: lúc gọi hook, transaction đang giữ khóa dòng VesselVisit (bước khóa dòng
    `catalog` trong thứ tự khóa ở `common/locks.py`). Khóa dòng VesselPlan, WorkOrder
    đứng trước khóa dòng `catalog` (AD-28), nên story 6.6 phải lấy chúng trong
    `update_vessel_visit_core`, trước `lock_vessel_visit_row`, KHÔNG lấy trong hook
    (đảo thứ tự là deadlock); hook chỉ dùng các khóa đã có.

    Story 2.3 chưa có kế hoạch tàu nên không làm gì: sửa lịch chỉ lưu lịch.
    """


def update_vessel_visit_core(
    actor: Actor,
    visit_id: int,
    changes: visit_rules.VesselVisitChanges,
) -> catalog_services.VesselVisitView:
    """Sửa một chuyến (kèm `version`): gửi các trường muốn đổi. Không cần lý do.

    Thứ tự:
    1. khóa dòng VesselVisit (story 6.6 lấy khóa VesselPlan/WorkOrder trước bước này);
       không có chuyến thì 404 `NOT_FOUND`;
    2. `version` khác bản hiện tại thì 409 `STALE_VERSION`;
    3. bản sau khi sửa thiếu trường, sai định dạng hay sai thứ tự thời gian thì 422
       `VALIDATION_ERROR` theo trường (lỗi thứ tự gắn vào trường đứng sau trong cặp so
       sánh, kể cả khi trường đó không gửi);
    4. không có gì thay đổi (kể cả chỉ khác hoa thường, khoảng trắng hay cách viết múi
       giờ của cùng khoảnh khắc) thì trả chuyến như cũ: `version` giữ nguyên, không
       nhật ký;
    5. cặp (tên tàu, số chuyến) mới đã có ở chuyến khác thì 422 ở `voyage_no`;
    6. ghi qua `catalog.services`: `version` + 1, nhật ký `VESSEL_VISIT_UPDATE` với
       trước/sau các khóa đã đổi;
    7. lịch (ETA, ETB, ETD, cut-off) đổi thì gọi `after_vessel_schedule_change`.

    Hai lần sửa đồng thời cùng chuyến đi lần lượt nhờ khóa dòng: lần sau thấy version
    mới nên nhận 409 `STALE_VERSION`. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    visit = catalog_services.lock_vessel_visit_row(visit_id)
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if visit.version != changes.version:
        raise DomainError(ErrorCode.STALE_VERSION)
    data, errors = visit_rules.apply_changes(visit.data, changes)
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if data != visit.data:
        _refuse_taken_visit(data, except_id=visit.id)
        catalog_services.write_vessel_visit_core(actor, visit, data)
        if data.schedule != visit.data.schedule:
            after_vessel_schedule_change(
                visit.id,
                visit.data.schedule,
                data.schedule,
            )
    return catalog_services.get_vessel_visit(visit.id)


@entrypoint
def update_vessel_visit(
    actor: Actor,
    visit_id: int,
    changes: visit_rules.VesselVisitChanges,
) -> catalog_services.VesselVisitView:
    """Vỏ `@entrypoint` của `update_vessel_visit_core`
    (PATCH /api/vessel-visits/{vessel_visit_id})."""
    return update_vessel_visit_core(actor, visit_id, changes)


# ---------------------------------------------------------------------------
# Dữ kiện container đổi (AD-4; story 3.4 phần A). `gate.services.update_container_facts`
# là điểm vào cho thao tác của người dùng; gate không import yard nên đi qua đây.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FactsReaction:
    """Kết quả `on_facts_changed`: loại các Alert vừa mở và vừa tự gỡ như hệ quả phụ
    (HC_VIOLATION của `yard.revalidate`), và điều kiện của lượt đọc **sau** khi kiểm
    lại (`containers.services.panel_facts`: "Bị giữ" kèm lý do, đủ điều kiện
    xếp/giao, cảnh báo đang mở). Gate trả `facts` làm phản hồi."""

    alerts_opened: tuple[AlertKind, ...]
    alerts_resolved: tuple[AlertKind, ...]
    facts: containers_services.PanelFacts


def lock_container_facts(container_id: int) -> None:
    """Khóa trước của `gate.services.update_container_facts` (hàm lõi): khóa block của
    claim `OCCUPIED` (nếu có) rồi dòng Container (`yard.services.lock_container_block`,
    thứ tự ở `common/locks.py`). Lượt không tồn tại: 404 `NOT_FOUND`."""
    yard_services.lock_container_block(container_id)


def lock_containers_facts(container_ids: Iterable[int]) -> None:
    """Khóa trước của một lô import cờ hải quan (hàm lõi; `gate.imports`, story 3.5),
    trước khi đọc snapshot: khóa block của claim `OCCUPIED` của mọi lượt (id tăng), rồi
    dòng Container của mọi lượt (id tăng), đọc lại claim trong khóa và thử lại khi lệch
    (`yard.services.lock_containers_blocks`, thứ tự ở `common/locks.py`). Mỗi dòng sau
    đó gọi `gate.services.update_container_facts_core`, khóa lại cùng block và dòng
    (đã giữ thì không chờ). Id không có thì bỏ qua."""
    yard_services.lock_containers_blocks(container_ids)


def hc_still_violated(container_id: int) -> bool:
    """Claim `OCCUPIED` của container còn vi phạm HC với dữ kiện hiện tại (hàm lõi;
    `yard.services.hc_violations_of`, chỉ claim của chính container). Gate gọi trước
    khi gỡ Alert HC_VIOLATION: còn vi phạm thì không cho gỡ."""
    return bool(yard_services.hc_violations_of(container_id))


def on_facts_changed(container_id: int) -> FactsReaction:
    """Phản ứng khi dữ kiện của lượt đổi (hàm lõi;
    `gate.services.update_container_facts` gọi ngay sau khi ghi `containers`, cùng
    transaction, đã giữ khóa block và dòng Container).

    1. `yard.services.revalidate`: claim `OCCUPIED` vi phạm HC với dữ kiện mới thì mở
       (hoặc thay) Alert HC_VIOLATION kèm mã HC; hết vi phạm thì tự gỡ Alert đó; dữ
       kiện không bị từ chối.
    2. Đọc điều kiện của lượt sau bước 1 (`MIS_MAX_VGM_KG`).
    Epic sau gắn thêm phản ứng ở đây mà không đổi chữ ký: Epic 4 claim `RESERVED` vi
    phạm thì tạm dừng lệnh; Epic 6 lệnh xếp tàu `HELD` hết vướng thì phát hành.
    """
    require_transaction()
    revalidation = yard_services.revalidate(container_id)
    facts = containers_services.panel_facts([container_id])[container_id]
    return FactsReaction(
        alerts_opened=revalidation.alerts_opened,
        alerts_resolved=revalidation.alerts_resolved,
        facts=facts,
    )
