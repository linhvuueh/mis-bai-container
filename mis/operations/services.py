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

Phân công RTG theo ca (story 4.1 phần A): `operations` sở hữu ShiftAssignment. Gán
(`assign_shift`), bỏ gán kèm lý do (`remove_shift_assignment`), danh sách
(`list_shift_assignments`) và phân công đang hiệu lực của một người
(`current_assignment`, cho `GET /api/me`). Phạm vi "(r)" của Lái RTG (chỉ RTG và phân
công của mình, theo ca hiện tại) lọc ở đây: `list_equipment`, `get_equipment`,
`list_shift_assignments`.

Lệnh tác nghiệp (story 4.2 phần A): `operations` sở hữu WorkOrder và OrderDependency.
`_set_target` là nơi duy nhất ghi ô đích và giữ claim `RESERVED` khớp cặp (trạng thái,
ô đích) qua `yard.reserve`/`release_reservation`. Hàm lõi `create_order_core`,
`transition_core`, `cancel_order_core` (mỗi hàm một vỏ `@entrypoint`) cho story sau
gọi; chưa có API. Thứ tự khóa: dòng WorkOrder, rồi block, rồi dòng Container.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import IntegrityError
from django.db import transaction
from django.utils import timezone

from mis.audit import services as audit_services
from mis.catalog import services as catalog_services
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import vessel_visit as visit_rules
from mis.common import services as common_services
from mis.common.actors import ActorKind
from mis.common.codes import CodePrefix
from mis.common.codes import next_code
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.rules import shifts as shift_rules
from mis.containers import services as containers_services
from mis.identity import services as identity_services
from mis.operations.models import ORDER_TARGET
from mis.operations.models import SHIFT_RTG_UNIQUE
from mis.operations.models import SHIFT_USER_UNIQUE
from mis.operations.models import OrderDependency
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.rules import shift_assignment as assignment_rules
from mis.operations.rules import work_order as order_rules
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from datetime import date
    from datetime import datetime

    from mis.common.actors import Actor
    from mis.common.rules.slot import Slot
    from mis.containers.rules.visit import AlertKind

# Key duy nhất của khóa `(RTG_ASSIGNMENT, key)`: mọi lần gán block chạy lần lượt.
RTG_ASSIGNMENT_KEY = 0


def _is_rtg_operator(actor: Actor) -> bool:
    """Tác nhân là tài khoản Lái RTG (vai trò đọc lại từ `identity`, như phạm vi "(r)"
    của Khách hàng ở `gate.services`)."""
    brief = identity_services.user_brief(actor.id)
    return brief is not None and brief.role is Role.RTG_OPERATOR


def list_equipment(actor: Actor) -> catalog_services.EquipmentList:
    """Danh sách thiết bị của `catalog` (`GET /api/equipment`). Chỉ đọc.

    Phạm vi "(r)" của Lái RTG (story 4.1): chỉ RTG của mình, tức RTG trong phân công
    của ca hiện tại; chưa được gán thì danh sách rỗng. Vai trò khác được ma trận quyền
    cho đọc thì thấy mọi thiết bị."""
    if not _is_rtg_operator(actor):
        return catalog_services.list_equipment()
    rtg_id = _current_rtg_id(actor.id)
    items = [] if rtg_id is None else [catalog_services.get_equipment(rtg_id)]
    return catalog_services.EquipmentList(items=items, count=len(items))


def get_equipment(actor: Actor, code: str) -> catalog_services.EquipmentView:
    """Một thiết bị theo mã (không phân biệt hoa thường; `GET /api/equipment/{code}`).
    Chỉ đọc.

    Không có thiết bị: 404 `NOT_FOUND`. Lái RTG chỉ đọc được RTG của mình (phân công
    của ca hiện tại); thiết bị khác cũng là 404, như không có (story 4.1)."""
    equipment_id = catalog_services.find_equipment_id(code)
    if equipment_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if _is_rtg_operator(actor) and equipment_id != _current_rtg_id(actor.id):
        raise DomainError(ErrorCode.NOT_FOUND)
    return catalog_services.get_equipment(equipment_id)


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


# ---------------------------------------------------------------------------
# Phân công RTG theo ca (FR-23, UX-DR51; story 4.1 phần A). `operations` sở hữu
# ShiftAssignment; người và RTG đọc qua `identity.services`, `catalog.services`.
# ---------------------------------------------------------------------------

# Nhật ký kiểm toán của phân công (AD-10): `object_type` là ShiftAssignment,
# `object_code` là RTG và ca (`assignment_rules.assignment_code`).
AUDIT_OBJECT_SHIFT_ASSIGNMENT = "ShiftAssignment"
ACTION_SHIFT_ASSIGNMENT_CREATE = "SHIFT_ASSIGNMENT_CREATE"
ACTION_SHIFT_ASSIGNMENT_DELETE = "SHIFT_ASSIGNMENT_DELETE"

# SQLSTATE unique_violation: lần gán gặp phân công đã có (kể cả do lần gán đồng thời
# vừa commit) trong cùng ca, trùng RTG hoặc trùng người.
UNIQUE_VIOLATION = "23505"


@dataclass(frozen=True, slots=True)
class ShiftUser:
    """Người trong một phân công: id và tên hiển thị."""

    id: int
    name: str


@dataclass(frozen=True, slots=True)
class ShiftAssignmentView:
    """Một phân công cho API (`GET /api/shift-assignments`, phản hồi của lệnh gán)."""

    id: int
    user: ShiftUser
    rtg_code: str
    rtg_status: equipment_rules.EquipmentStatus
    date: date
    shift: shift_rules.Shift
    shift_label: str
    # Ca chưa kết thúc: còn bỏ gán được.
    removable: bool


@dataclass(frozen=True, slots=True)
class ShiftAssignmentList:
    items: list[ShiftAssignmentView]
    count: int


@dataclass(frozen=True, slots=True)
class CurrentShift:
    """Phân công của ca hiện tại của một Lái RTG (`shift` của `GET /api/me`)."""

    id: int
    rtg_code: str
    rtg_status: equipment_rules.EquipmentStatus
    # Mã các block RTG phụ trách, theo vị trí F1…H12.
    blocks: list[str]
    blocks_label: str
    date: date
    shift: shift_rules.Shift
    shift_label: str


def _current_key(now: datetime | None = None) -> shift_rules.ShiftKey:
    """Ca hiện tại theo giờ máy chủ (hoặc `now`)."""
    moment = now if now is not None else timezone.now()
    return shift_rules.current_shift(moment, common_services.shift_clock())


def _current_assignment_row(user_id: int | None) -> ShiftAssignment | None:
    """Phân công của `user_id` trong ca hiện tại; None khi không có. Chỉ đọc."""
    if user_id is None:
        return None
    key = _current_key()
    return ShiftAssignment.objects.filter(
        user_id=user_id,
        date=key.date,
        shift=key.shift.value,
    ).first()


def _current_rtg_id(user_id: int | None) -> int | None:
    """RTG của `user_id` trong ca hiện tại ("RTG của mình"); None khi chưa được gán."""
    row = _current_assignment_row(user_id)
    return None if row is None else row.rtg_id


def current_assignment(user_id: int | None) -> CurrentShift | None:
    """Phân công đang hiệu lực (ca hiện tại theo giờ máy chủ) của `user_id`, kèm trạng
    thái và block của RTG; None khi không có. Chỉ đọc; `reporting` gọi cho
    `GET /api/me`. Ca đêm qua nửa đêm thuộc ngày bắt đầu ca."""
    row = _current_assignment_row(user_id)
    if row is None:
        return None
    rtg = catalog_services.get_equipment(row.rtg_id)
    shift = shift_rules.Shift(row.shift)
    return CurrentShift(
        id=row.pk,
        rtg_code=rtg.code,
        rtg_status=rtg.status,
        blocks=list(rtg.blocks),
        blocks_label=assignment_rules.blocks_label(rtg.blocks),
        date=row.date,
        shift=shift,
        shift_label=shift.label,
    )


def _assignment_views(
    rows: Sequence[ShiftAssignment],
    now: datetime,
) -> list[ShiftAssignmentView]:
    clock = common_services.shift_clock()
    users = identity_services.user_briefs(row.user_id for row in rows)
    rtgs = catalog_services.equipment_by_ids(row.rtg_id for row in rows)
    views = []
    for row in rows:
        shift = shift_rules.Shift(row.shift)
        user = users[row.user_id]
        rtg = rtgs[row.rtg_id]
        views.append(
            ShiftAssignmentView(
                id=row.pk,
                user=ShiftUser(id=user.id, name=user.display_name),
                rtg_code=rtg.code,
                rtg_status=rtg.status,
                date=row.date,
                shift=shift,
                shift_label=shift.label,
                removable=not shift_rules.has_ended(row.date, shift, now, clock),
            ),
        )
    return views


def list_shift_assignments(
    actor: Actor,
    *,
    user_id: int | None = None,
    from_date: date | None = None,
) -> ShiftAssignmentList:
    """Các phân công từ `from_date` (mặc định: ngày của ca hiện tại, nên ca đêm hôm
    trước vẫn hiện tới hết ca), lọc theo người nếu có `user_id`; sắp theo ngày, ca
    (ngày trước đêm), rồi mã RTG. Chỉ đọc.

    Phạm vi "(r)" của Lái RTG: chỉ phân công của chính mình, bất kể `user_id` gửi lên.
    """
    now = timezone.now()
    if _is_rtg_operator(actor):
        user_id = actor.id
    if from_date is None:
        from_date = _current_key(now).date
    rows = ShiftAssignment.objects.filter(date__gte=from_date)
    if user_id is not None:
        rows = rows.filter(user_id=user_id)
    views = _assignment_views(list(rows), now)
    views.sort(key=lambda view: (view.date, view.shift.position, view.rtg_code))
    return ShiftAssignmentList(items=views, count=len(views))


def _violated_unique(error: IntegrityError) -> str | None:
    """Tên ràng buộc duy nhất bị vi phạm; None khi là lỗi khác."""
    if sqlstate(error) != UNIQUE_VIOLATION:
        return None
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


def _taken_error(
    constraint: str,
    new: assignment_rules.NewShiftAssignment,
    *,
    rtg_id: int,
    rtg_code: str,
    user: identity_services.UserBrief,
) -> DomainError:
    """409 `SHIFT_TAKEN` nêu người hay RTG đang giữ ca. Đọc lại phân công đang giữ (đã
    commit: lần ghi chỉ gặp ràng buộc khi dòng kia đã commit); dòng đó vừa bị bỏ gán
    thì dùng câu mặc định."""
    same_shift = ShiftAssignment.objects.filter(date=new.date, shift=new.shift.value)
    message = None
    if constraint == SHIFT_RTG_UNIQUE:
        holder_id = (
            same_shift.filter(rtg_id=rtg_id).values_list("user_id", flat=True).first()
        )
        holder = identity_services.user_brief(holder_id)
        if holder is not None:
            message = assignment_rules.rtg_taken_message(
                rtg_code,
                holder.display_name,
                new.date,
                new.shift,
            )
    else:
        held_id = (
            same_shift.filter(user_id=user.id).values_list("rtg_id", flat=True).first()
        )
        held = (
            None
            if held_id is None
            else catalog_services.equipment_by_ids([held_id]).get(held_id)
        )
        if held is not None:
            message = assignment_rules.user_taken_message(user.display_name, held.code)
    return DomainError(ErrorCode.SHIFT_TAKEN, message=message)


def assign_shift_core(
    actor: Actor,
    new: assignment_rules.NewShiftAssignment,
) -> ShiftAssignmentView:
    """Giao RTG `rtg_code` cho Lái RTG `user_id` trong ca (`date`, `shift`).

    Thứ tự:
    1. 422 `VALIDATION_ERROR` theo trường, gom một lần: `user_id` không có hoặc không
       phải Lái RTG; `rtg_code` không có hoặc không phải RTG; `date` khi ca đã kết thúc
       ("Không gán cho ca đã qua."). RTG đang bảo trì vẫn gán được;
    2. thêm dòng trong một savepoint. Ca đã có phân công trùng RTG hoặc trùng người
       (kể cả do lần gán đồng thời vừa commit) thì CSDL từ chối theo ràng buộc duy nhất
       mang tên, và trả 409 `SHIFT_TAKEN` nêu người hay RTG đang giữ ca. Không kiểm
       trùng trước khi ghi: hai lần gán đồng thời trùng nhau thì đúng một lần thành
       công;
    3. nhật ký `SHIFT_ASSIGNMENT_CREATE`.
    Bị từ chối thì không ghi gì.
    """
    require_transaction()
    now = timezone.now()
    user = identity_services.user_brief(new.user_id)
    rtg_id = catalog_services.find_equipment_id(new.rtg_code)
    rtg = (
        None
        if rtg_id is None
        else catalog_services.equipment_by_ids([rtg_id]).get(rtg_id)
    )
    errors = assignment_rules.check_assignment(
        user_role=None if user is None else user.role,
        rtg=None if rtg is None else (rtg.code, rtg.type),
        shift_ended=shift_rules.has_ended(
            new.date,
            new.shift,
            now,
            common_services.shift_clock(),
        ),
    )
    if errors or user is None or rtg is None or rtg_id is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    try:
        with transaction.atomic():
            row = ShiftAssignment.objects.create(
                rtg_id=rtg_id,
                user_id=user.id,
                date=new.date,
                shift=new.shift.value,
                created_by_id=actor.id if actor.kind is ActorKind.USER else None,
            )
    except IntegrityError as error:
        constraint = _violated_unique(error)
        if constraint not in {SHIFT_RTG_UNIQUE, SHIFT_USER_UNIQUE}:
            raise
        raise _taken_error(
            constraint,
            new,
            rtg_id=rtg_id,
            rtg_code=rtg.code,
            user=user,
        ) from error
    audit_services.record(
        actor,
        action=ACTION_SHIFT_ASSIGNMENT_CREATE,
        object_type=AUDIT_OBJECT_SHIFT_ASSIGNMENT,
        object_id=row.pk,
        object_code=assignment_rules.assignment_code(rtg.code, new.date, new.shift),
        after=assignment_rules.assignment_audit(
            rtg_code=rtg.code,
            user_id=user.id,
            username=user.username,
            day=new.date,
            shift=new.shift,
        ),
    )
    return ShiftAssignmentView(
        id=row.pk,
        user=ShiftUser(id=user.id, name=user.display_name),
        rtg_code=rtg.code,
        rtg_status=rtg.status,
        date=new.date,
        shift=new.shift,
        shift_label=new.shift.label,
        removable=True,
    )


@entrypoint
def assign_shift(
    actor: Actor,
    new: assignment_rules.NewShiftAssignment,
) -> ShiftAssignmentView:
    """Vỏ `@entrypoint` của `assign_shift_core` (POST /api/shift-assignments)."""
    return assign_shift_core(actor, new)


def remove_shift_assignment_core(
    actor: Actor,
    assignment_id: int,
    reason: str | None,
) -> None:
    """Bỏ một phân công, kèm lý do.

    Thứ tự: thiếu lý do thì 422 `REASON_REQUIRED` (quá dài: 422 `VALIDATION_ERROR` ở
    `reason`); khóa dòng (`FOR UPDATE`), không có thì 404 `NOT_FOUND`; ca đã kết thúc
    thì 409 `INVALID_TRANSITION` kèm câu; ghi nhật ký `SHIFT_ASSIGNMENT_DELETE`
    (`before` là RTG, người, ca; kèm lý do), rồi xóa dòng. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    reason = common_services.clean_reason(reason)
    row = ShiftAssignment.objects.select_for_update().filter(pk=assignment_id).first()
    if row is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    shift = shift_rules.Shift(row.shift)
    if shift_rules.has_ended(
        row.date,
        shift,
        timezone.now(),
        common_services.shift_clock(),
    ):
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=assignment_rules.REMOVE_SHIFT_ENDED,
        )
    user = identity_services.user_briefs([row.user_id])[row.user_id]
    rtg = catalog_services.get_equipment(row.rtg_id)
    audit_services.record(
        actor,
        action=ACTION_SHIFT_ASSIGNMENT_DELETE,
        object_type=AUDIT_OBJECT_SHIFT_ASSIGNMENT,
        object_id=row.pk,
        object_code=assignment_rules.assignment_code(rtg.code, row.date, shift),
        before=assignment_rules.assignment_audit(
            rtg_code=rtg.code,
            user_id=user.id,
            username=user.username,
            day=row.date,
            shift=shift,
        ),
        reason=reason,
    )
    row.delete()


@entrypoint
def remove_shift_assignment(
    actor: Actor,
    assignment_id: int,
    reason: str | None,
) -> None:
    """Vỏ `@entrypoint` của `remove_shift_assignment_core`
    (POST /api/shift-assignments/{id}/remove)."""
    remove_shift_assignment_core(actor, assignment_id, reason)


# ---------------------------------------------------------------------------
# Lệnh tác nghiệp: mô hình, máy trạng thái, giữ ô đích (FR-03, FR-12, AD-5, AD-6,
# AD-9; story 4.2 phần A). Chưa có API: story sau gọi các hàm lõi ở đây.
# ---------------------------------------------------------------------------

AUDIT_OBJECT_WORK_ORDER = "WorkOrder"
ACTION_WORK_ORDER_CREATE = "WORK_ORDER_CREATE"
ACTION_WORK_ORDER_STATUS = "WORK_ORDER_STATUS"
ACTION_WORK_ORDER_CANCEL = "WORK_ORDER_CANCEL"
# Trường của 422 khi ô đích thuộc block không có.
TARGET_FIELD = "target"
CONTAINER_HAS_ORDER_MESSAGE = "Container {number} đã có lệnh {code} đang hoạt động."


@dataclass(frozen=True, slots=True)
class WorkOrderView:
    """Một lệnh sau thao tác (DTO; API của story sau tuần tự hóa)."""

    id: int
    code: str
    kind: order_rules.OrderKind
    status: order_rules.OrderStatus
    origin: order_rules.OrderOrigin
    container_id: int
    target: Slot | None
    target_source: order_rules.TargetSource | None
    target_version: int
    rtg_id: int | None
    suspended_from: order_rules.OrderStatus | None
    version: int


@dataclass(frozen=True, slots=True)
class OrderOutcome:
    """Kết quả của một thao tác trên lệnh: lệnh sau thao tác, và id các lệnh có claim
    `RESERVED` vừa mất chỗ tựa (`orphaned`, HC-2). Phần A chỉ trả về; phần B tạm dừng
    các lệnh đó trong cùng transaction."""

    order: WorkOrderView
    orphaned: tuple[int, ...] = ()


def _target_slot(order: WorkOrder) -> Slot | None:
    """Ô đích đang lưu của lệnh (None khi chưa có)."""
    if order.target_block_id is None:
        return None
    block = catalog_services.block_snapshots([order.target_block_id])[
        order.target_block_id
    ]
    return ORDER_TARGET.to_slot(order, block.code)


def _view(order: WorkOrder) -> WorkOrderView:
    return WorkOrderView(
        id=order.pk,
        code=order.code,
        kind=order_rules.OrderKind(order.kind),
        status=order_rules.OrderStatus(order.status),
        origin=order_rules.OrderOrigin(order.origin),
        container_id=order.container_id,
        target=_target_slot(order),
        target_source=(
            None
            if order.target_source is None
            else order_rules.TargetSource(order.target_source)
        ),
        target_version=order.target_version,
        rtg_id=order.rtg_id,
        suspended_from=(
            None
            if order.suspended_from is None
            else order_rules.OrderStatus(order.suspended_from)
        ),
        version=order.version,
    )


def _audit_state(order: WorkOrder) -> dict[str, object]:
    """Trước/sau của nhật ký lệnh: trạng thái, ô đích, phiên bản (không dữ liệu cá
    nhân)."""
    slot = _target_slot(order)
    return {
        "kind": order.kind,
        "status": order.status,
        "origin": order.origin,
        "container_id": order.container_id,
        "target": None if slot is None else str(slot),
        "target_source": order.target_source,
        "target_version": order.target_version,
        "suspended_from": order.suspended_from,
        "version": order.version,
    }


def _save(order: WorkOrder, *fields: str) -> None:
    order.updated_at = timezone.now()
    order.save(update_fields=[*fields, "updated_at"])


def _merge(*groups: Iterable[int]) -> tuple[int, ...]:
    return tuple(dict.fromkeys(order_id for group in groups for order_id in group))


def _replace_stack_edges(order: WorkOrder, rests_on: Iterable[int]) -> None:
    """Các cạnh `STACK` của lệnh thành đúng `rests_on` (lệnh giữ claim `RESERVED` ngay
    dưới ô đích, từ `yard.reserve`); cạnh `RESHUFFLE` giữ nguyên."""
    wanted = {order_id for order_id in rests_on if order_id != order.pk}
    stack = OrderDependency.objects.filter(
        order=order,
        cause=order_rules.DependencyCause.STACK.value,
    )
    stack.exclude(depends_on_id__in=wanted).delete()
    have = set(stack.values_list("depends_on_id", flat=True))
    OrderDependency.objects.bulk_create(
        OrderDependency(
            order=order,
            depends_on_id=depends_on,
            cause=order_rules.DependencyCause.STACK.value,
        )
        for depends_on in sorted(wanted - have)
    )


def _set_target(
    order: WorkOrder,
    slot: Slot | None,
    source: order_rules.TargetSource | None,
) -> tuple[int, ...]:
    """Nơi duy nhất ghi ô đích của lệnh (`target_block` + `target`, `target_source`,
    `target_version`; AD-9). Hàm lõi: bên gọi đã khóa dòng WorkOrder, block (gồm block
    của `slot`) và dòng Container.

    - Ô đổi thì ghi ô mới, `target_version` + 1; `target_source` là `source` (None khi
      không có ô).
    - Đồng bộ claim theo cặp (trạng thái, ô đích) hiện tại của `order`: trạng thái
      thuộc `HOLDS_TARGET` và có ô thì `yard.reserve` (giữ, dời hoặc giữ nguyên claim
      `RESERVED`); ngược lại `yard.release_reservation`. Ô đã bị giữ thì 409
      `SLOT_TAKEN`, vi phạm HC thì 409 `HC_VIOLATION`; block không có thì 422 ở
      `target`.
    - Thay các cạnh `STACK` của lệnh bằng `rests_on` mới; ô đổi hoặc claim bị nhả thì
      xóa cạnh `STACK` của các lệnh đang tựa lên lệnh này.
    Trả id các lệnh có claim `RESERVED` vừa mất chỗ tựa (`orphaned`); phần B tạm dừng
    chúng, phần A chỉ trả về.
    """
    require_transaction()
    block_id = None
    if slot is not None:
        block_id = catalog_services.find_block_id(slot.block_code)
        if block_id is None:
            raise DomainError(
                ErrorCode.VALIDATION_ERROR,
                fields={TARGET_FIELD: [f"Block {slot.block_code} không có trong bãi."]},
            )
    fields = ["target_block", *ORDER_TARGET.columns, "target_source"]
    changed = slot != _target_slot(order)
    if changed:
        order.target_block_id = block_id
        for column, value in ORDER_TARGET.values(slot).items():
            setattr(order, column, value)
        order.target_version += 1
        fields.append("target_version")
    order.target_source = (
        None if slot is None or source is None else order_rules.TargetSource(source)
    )
    status = order_rules.OrderStatus(order.status)
    rests_on: tuple[int, ...] = ()
    holds = status in order_rules.HOLDS_TARGET and slot is not None
    if holds:
        reservation = yard_services.reserve(order.pk, order.container_id, slot)
        rests_on, orphaned = reservation.rests_on, reservation.orphaned
    else:
        orphaned = yard_services.release_reservation(order.pk)
    _save(order, *fields)
    _replace_stack_edges(order, rests_on)
    if changed or not holds:
        # Ô giữ chỗ của lệnh dời đi hoặc bị nhả: lệnh tựa lên nó (`orphaned`) không còn
        # phụ thuộc lệnh này.
        OrderDependency.objects.filter(
            depends_on=order,
            cause=order_rules.DependencyCause.STACK.value,
        ).delete()
    return orphaned


def _lock_order(order_id: int, slots: Iterable[Slot] = ()) -> WorkOrder:
    """Khóa dòng WorkOrder (`FOR UPDATE`), rồi block của mọi claim của container cùng
    block của ô đích đang lưu và các ô `slots`, rồi dòng Container (AD-28,
    `common/locks.py`). Không có lệnh thì 404 `NOT_FOUND`."""
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    current = _target_slot(order)
    wanted = [*([] if current is None else [current]), *slots]
    yard_services.lock_container_claim_blocks(order.container_id, wanted)
    return order


def _optional_reason(reason: str | None) -> str:
    """Lý do không bắt buộc: trống thì "", có thì kiểm như `clean_reason`."""
    if reason is None or not reason.strip():
        return ""
    return common_services.clean_reason(reason)


def create_order_core(  # noqa: PLR0913 (chữ ký của spec 4.2, gọi bằng tên)
    actor: Actor,
    kind: order_rules.OrderKind,
    container_id: int,
    origin: order_rules.OrderOrigin,
    target: Slot | None = None,
    source: order_rules.TargetSource | None = None,
) -> OrderOutcome:
    """Tạo một lệnh ở `PLANNING`, mã `L-` (hàm lõi; story sau gọi). Không cần lý do.

    Thứ tự:
    1. khóa block của mọi claim của container và block của ô đích, rồi dòng Container
       (`yard.lock_container_claim_blocks`; lệnh mới chưa ai thấy nên không cần khóa);
       không có container thì 404; container đã có lệnh đang hoạt động (`ACTIVE`) thì
       409 `CONTAINER_HAS_ORDER` nêu mã lệnh đó;
    2. thêm dòng WorkOrder (`common.codes`, tiền tố `L`);
    3. loại lấy container khỏi ô (`TRANSFER`, `LOAD`, `YARD_OUT`, `RESHUFFLE`):
       `yard.mark_leaving` (container không nằm trong bãi: 409 `INVALID_TRANSITION`; đã
       có lệnh khác lấy đi: 409 `CONTAINER_HAS_ORDER` nêu mã lệnh đó);
    4. `_set_target(target, source)`: ở `PLANNING` chưa có claim `RESERVED`;
    5. nhật ký `WORK_ORDER_CREATE`.
    `target` có thì phải có `source` (ValueError). Bị từ chối thì không ghi gì.
    """
    require_transaction()
    kind = order_rules.OrderKind(kind)
    origin = order_rules.OrderOrigin(origin)
    if target is not None and source is None:
        msg = "Lệnh có ô đích phải có nguồn ô đích (source)."
        raise ValueError(msg)
    yard_services.lock_container_claim_blocks(
        container_id,
        [] if target is None else [target],
    )
    active = (
        WorkOrder.objects.filter(
            container_id=container_id,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .order_by("pk")
        .values_list("code", flat=True)
        .first()
    )
    if active is not None:
        raise DomainError(
            ErrorCode.CONTAINER_HAS_ORDER,
            CONTAINER_HAS_ORDER_MESSAGE.format(
                number=containers_services.lock_container(container_id).number,
                code=active,
            ),
        )
    order = WorkOrder.objects.create(
        code=next_code(CodePrefix.L),
        kind=kind.value,
        container_id=container_id,
        status=order_rules.OrderStatus.PLANNING.value,
        origin=origin.value,
        created_by_id=actor.id if actor.kind is ActorKind.USER else None,
    )
    leaving: tuple[int, ...] = ()
    if kind in order_rules.LEAVING_KINDS:
        try:
            leaving = yard_services.mark_leaving(order.pk, container_id)
        except yard_services.ContainerHasOrderError as error:
            other = (
                WorkOrder.objects.filter(pk=error.order_id)
                .values_list("code", flat=True)
                .first()
            )
            raise DomainError(
                ErrorCode.CONTAINER_HAS_ORDER,
                CONTAINER_HAS_ORDER_MESSAGE.format(
                    number=error.container_number,
                    code=other or error.order_id,
                ),
            ) from error
    orphaned = _set_target(order, target, source)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_CREATE,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        after=_audit_state(order),
    )
    return OrderOutcome(order=_view(order), orphaned=_merge(leaving, orphaned))


@entrypoint
def create_order(  # noqa: PLR0913 (chữ ký của spec 4.2, gọi bằng tên)
    actor: Actor,
    kind: order_rules.OrderKind,
    container_id: int,
    origin: order_rules.OrderOrigin,
    target: Slot | None = None,
    source: order_rules.TargetSource | None = None,
) -> OrderOutcome:
    """Vỏ `@entrypoint` của `create_order_core`."""
    return create_order_core(actor, kind, container_id, origin, target, source)


def _apply_transition(
    actor: Actor,
    order: WorkOrder,
    to: order_rules.OrderStatus,
    *,
    action: str,
    reason: str,
) -> OrderOutcome:
    """Chuyển trạng thái đã khóa và kiểm `version`: luật chuyển (409
    `INVALID_TRANSITION` kèm câu nêu hai trạng thái), `suspended_from`, `version` + 1,
    áp lại `_set_target` với ô hiện có để claim khớp trạng thái mới; vào `DONE` hay
    `CANCELLED` thì gỡ đánh dấu lấy đi của lệnh (`yard.clear_leaving`); nhật ký."""
    current = order_rules.OrderStatus(order.status)
    suspended_from = (
        None
        if order.suspended_from is None
        else order_rules.OrderStatus(order.suspended_from)
    )
    if error := order_rules.transition_error(
        current,
        to,
        suspended_from=suspended_from,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    before = _audit_state(order)
    after_from = order_rules.suspended_from_after(current, to, suspended_from)
    order.status = to.value
    order.suspended_from = None if after_from is None else after_from.value
    order.version += 1
    _save(order, "status", "suspended_from", "version")
    source = (
        None
        if order.target_source is None
        else order_rules.TargetSource(order.target_source)
    )
    orphaned = _set_target(order, _target_slot(order), source)
    if to in order_rules.TERMINAL:
        yard_services.clear_leaving(order.pk, order.container_id)
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
        reason=reason,
    )
    return OrderOutcome(order=_view(order), orphaned=orphaned)


def transition_core(
    actor: Actor,
    order_id: int,
    to: order_rules.OrderStatus,
    version: int,
    reason: str | None = None,
) -> OrderOutcome:
    """Chuyển lệnh sang trạng thái `to` (hàm lõi; story sau gọi).

    Thứ tự: khóa dòng WorkOrder `FOR UPDATE`, rồi block, rồi dòng Container (AD-28;
    không có lệnh: 404); `version` khác bản hiện tại thì 409 `STALE_VERSION`; luật
    chuyển của `operations.rules` (sai thì 409 `INVALID_TRANSITION`); ghi trạng thái,
    `version` + 1, claim khớp trạng thái mới (`_set_target`), nhật ký
    `WORK_ORDER_STATUS` (kèm `reason` nếu có). `to = CANCELLED` đi qua
    `cancel_order_core` (bắt buộc lý do). Bị từ chối thì không ghi gì.
    """
    require_transaction()
    to = order_rules.OrderStatus(to)
    if to is order_rules.OrderStatus.CANCELLED:
        return cancel_order_core(actor, order_id, version, reason)
    clean = _optional_reason(reason)
    order = _lock_order(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    return _apply_transition(
        actor,
        order,
        to,
        action=ACTION_WORK_ORDER_STATUS,
        reason=clean,
    )


@entrypoint
def transition_order(
    actor: Actor,
    order_id: int,
    to: order_rules.OrderStatus,
    version: int,
    reason: str | None = None,
) -> OrderOutcome:
    """Vỏ `@entrypoint` của `transition_core`."""
    return transition_core(actor, order_id, to, version, reason)


def cancel_order_core(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
) -> OrderOutcome:
    """Hủy lệnh, bắt buộc lý do (hàm lõi; story 4.8 gọi).

    Thứ tự: lý do qua `clean_reason` (thiếu: 422 `REASON_REQUIRED`), trước mọi khóa;
    khóa như `transition_core`; `version` cũ thì 409 `STALE_VERSION`; lệnh đã `DONE`
    hay `CANCELLED` thì 409 `INVALID_TRANSITION`; `CANCELLED`, nhả claim `RESERVED`
    (`_set_target`), gỡ đánh dấu lấy đi (`yard.clear_leaving`), nhật ký
    `WORK_ORDER_CANCEL` kèm lý do. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    clean = common_services.clean_reason(reason)
    order = _lock_order(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    return _apply_transition(
        actor,
        order,
        order_rules.OrderStatus.CANCELLED,
        action=ACTION_WORK_ORDER_CANCEL,
        reason=clean,
    )


@entrypoint
def cancel_order(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
) -> OrderOutcome:
    """Vỏ `@entrypoint` của `cancel_order_core`."""
    return cancel_order_core(actor, order_id, version, reason)
