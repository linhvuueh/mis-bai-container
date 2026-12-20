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

Lệnh tác nghiệp (story 4.2 phần B): tạm dừng và gỡ lý do chỉ qua `suspend_core` /
`unsuspend_core` (bộ lý do và CASCADE ở `operations.rules.work_order`); lệnh
`orphaned` của tạo, hủy, chuyển trạng thái, phát hành bị tạm dừng `HC_2` trong cùng
transaction (khóa NOWAIT); `release_core` kiểm HC, điều kiện, bị đè rồi chọn RTG
(`pick_rtg`, Equipment `FOR SHARE`); `on_facts_changed` tạm dừng lệnh có claim
`RESERVED` vi phạm HC.

Dời container (story 4.3 phần A): bộ chọn ô `list_transfer_slots` /
`check_transfer_slot` (đánh giá chỉ đọc của `yard.evaluate_slots`, cộng lý do "ô phía
dưới giữ chỗ cho lệnh đang tạm dừng"); `create_transfer` tạo rồi phát hành lệnh
`TRANSFER` trong một transaction (bị chặn thì 409, không ghi gì); `orders_for_bay` đọc
lệnh cho mặt cắt D2.

Hàng đợi tác nghiệp (story 4.4 phần A): `list_work_order_queue` đọc mọi lệnh đang hoạt
động trong phạm vi của tác nhân, nạp dữ kiện theo lô rồi sắp bằng
`operations.rules.queue.order_queue` (tính lúc đọc, không lưu).

Cabin RTG (story 4.5 phần A): `list_cabin_orders` đọc lệnh của RTG trong ca hiện tại
theo thứ tự hàng đợi; `start_core` (kiểm lại, không đạt thì tạm dừng và trả 200) và
`complete_core` (`yard.move` + OperationEvent + `DONE` trong một transaction) là hai
đường chuyển tới duy nhất vào `IN_PROGRESS` và `DONE`; gỡ hết lý do tạm dừng
(`unsuspend_core`, `_release_root`) chỉ trả lệnh về `suspended_from` (có thể là
`IN_PROGRESS`). Story 4.11 phần A: `undo_core` (Hoàn tác ở cabin) là đường duy nhất
`DONE → IN_PROGRESS`: `yard.undo_move` bù sự kiện gốc, lệnh giữ lại ô đích và đánh dấu
lấy đi như trước khi hoàn thành.

Báo sự cố và "Cần xử lý" (story 4.7 phần A): `report_incident_core` (Lái RTG, qua
`suspend_core` với lý do `INCIDENT_*`); `list_attention` (lệnh tạm dừng vì lý do riêng,
bị chặn lúc phát hành, chưa có RTG; mỗi mục một hành động); bộ chọn ô cho lệnh có sẵn
`list_target_slots`/`check_target_slot`; `retarget_core` ("Chọn ô mới": `_set_target`
rồi gỡ lý do nhóm `CHOOSE_SLOT` qua `unsuspend_core`). Cabin chọn lệnh hiện tại theo
`order_rules.cabin_current_index`.

Điều chỉnh lệnh (story 4.8 phần A): `retarget_core` thành "Sửa ô đích" cho mọi lệnh
chưa kết thúc và ghi `target_change` (lần đổi ô đích Lái RTG chưa xem); "Chuyển RTG"
(`reassign_core`, gán tay, `rtg_pinned`); hủy lệnh từ API (`cancel_work_order`, qua
`cancel_order_core`); "Đã xem" (`ack_target_core`). `target_change` chỉ ghi ở
`retarget_core`, xóa ở `ack_target_core`, khi đổi RTG và khi lệnh `DONE`/`CANCELLED`
(`_apply_transition`); "Hoàn thành" bị chặn (409 `TARGET_NOT_ACKED`) khi còn lần đổi.

Sửa tồn bãi (story 4.9 phần A): `correct_inventory_core` (dời, ghi nhận, gỡ khỏi bãi)
là nơi duy nhất ngoài `reset_e2e_containers` gọi `yard.place`/`move`/`remove` với
`cause = CORRECTION`. Lệnh giữ chỗ ở ô đích sửa bị nhả ô và tạm dừng `HC_1`, lệnh mất
chỗ tựa bị tạm dừng `HC_2`, lệnh của container được đánh dấu lấy đi lại và gỡ lý do
"Container không đúng vị trí", rồi `on_facts_changed`.

RTG bảo trì và tính lại RTG (story 4.10): `set_equipment_status_core` và
`assign_rtg_blocks_core` khóa `(RTG_ASSIGNMENT, 0)`, rồi dòng các lệnh có thể bị tính
lại (id tăng), rồi Equipment; sau khi ghi `catalog` thì đọc lại tập lệnh và khóa NOWAIT
phần thêm. Hai hook `after_rtg_status_change`/`after_rtg_blocks_change` tính lại RTG
cho lệnh chưa bắt đầu (`_recompute_rtgs`; tập lệnh ở `order_rules.needs_rtg_recompute`):
RTG bảo trì thì lệnh của nó (kể cả gán tay, bỏ pin) mất RTG hoặc sang RTG đang phụ
trách block; RTG về hoạt động hay block đổi RTG thì lệnh đã phát hành không gán tay
nhận RTG mới. Mỗi lệnh đổi một nhật ký `WORK_ORDER_RTG_RECOMPUTE`; lần đổi RTG cũng
xóa `target_change`.

Lệnh cổng của gate-in hạ hàng (story 5.4 phần A): `gate` gọi `create_gate_order_core`
(lệnh `YARD_IN` `origin = GATE` kèm job GATE_ORDER), `mark_gated_in_core`
(`WorkOrder.gated_in_at`, hạng 2 của hàng đợi), `cancel_gate_order_core` (MIS hủy với
lý do `NO_FEASIBLE_SLOT`), `cancel_gate_order_on_close_core` (Điều độ/Quản trị đóng
lượt xe kẹt, retro Epic 5 A5: hủy lệnh chưa làm kèm lý do), `gate_order_progress` (tiến
độ job cho G2) và `register_gate_order_applier`. Cabin "Hoàn thành" lệnh `YARD_IN` gọi `yard.place`.

Chuỗi đảo chuyển (story 5.6 phần A): phát hành hoặc "Bắt đầu" lệnh lấy một container còn
bị đè yêu cầu job `RESHUFFLE` (`_request_reshuffle`); `apply_job` phân theo loại job,
`apply_reshuffle_outcome` dựng chuỗi (MIP rồi luật dự phòng `plan_reshuffle`) thành các
lệnh `RESHUFFLE` nối `depends_on`, phát hành chúng rồi gỡ `BURIED`. Container đang được
chuỗi của cùng gốc lấy đi không tính là đè (`_blocking_above`). Phía trên có ô giữ cho
chuỗi khác hay cho xe hạ bãi thì không dựng chuỗi, chờ ô đó (`_reserved_above_code`).
Cabin "Hoàn thành" lệnh `RESHUFFLE` gọi `yard.move`; `list_cabin_orders` trả vị trí
trong chuỗi. "Dời container" không còn từ chối container bị đè.

Kế hoạch tàu (story 6.2 phần A): `apply_vessel_plan_job` (đường `VESSEL_PLAN` của
`worker-realtime`) giữ ô cộng dồn cho các lệnh dỡ của kế hoạch theo thứ tự file (gợi ý
MIP, rồi luật dự phòng trên một bãi dự kiến trong bộ nhớ, `optimization.FallbackBatch`)
và chuyển lệnh, kế hoạch sang `PENDING_APPROVAL`; `list_vessel_plans`,
`get_vessel_plan` cho D3; `pending_approval_plans` cho mục "Kế hoạch chờ duyệt" của D1.

Lệnh xếp tàu bị giữ tự phát hành (story 6.5 phần A): lõi `release_held_loads` gắn lệnh
`LOAD` vào claim nguồn khi container đã trong bãi, cập nhật lý do giữ và phát hành khi
hết vướng (lệnh không thuộc kế hoạch, hoặc kế hoạch `APPROVED`); lệnh `YARD_OUT` chưa
phát hành (`PLANNING`/`PENDING_APPROVAL`) bị giữ (`HELD`) cũng tự phát hành theo cùng
đường (retro Epic 5 F3(a)); lệnh bị đè (`BURIED`), cả lệnh dời (`TRANSFER`), được bước
quét thử lại khi chồng phía trên đổi (retro Epic 6 B3), khi mất job hiện hành, hay khi
lần đảo trước thất bại đã qua `MIS_BURIED_RETRY_SECONDS`; lệnh đã `SUSPENDED` vì `HELD`
hay `BURIED` thì chạy tiếp khi hết vướng, và Điều độ tự gỡ sự cố "Khác" bằng
`resume_work_order` (retro Epic 6 B4). Ba chỗ gọi: `on_facts_changed` (G5/G6, sửa tồn
bãi), `complete_core` khi container vừa vào bãi (`YARD_IN`/`DISCHARGE`), và bước quét
`sweep_held_loads` của `worker-realtime`. Gate-in được cho container có lệnh `LOAD` chưa
phát hành mà chưa vào bãi; cabin hoàn thành lệnh `LOAD` qua `yard.remove(VESSEL)`;
`load_order_summaries` cho D7.

Kế hoạch thay thế khi tàu đổi lịch (story 6.6 phần A): `after_vessel_schedule_change`
(ETA hay cut-off đổi, ở D4 hay import tàu/chuyến) sinh cho mỗi kế hoạch mở một kế hoạch
thay thế (`supersedes`) với lệnh mới cho các lệnh chưa bắt đầu (`replaces`), không ô
đích, không claim; job của nó áp dụng không dự phòng, chỉ ghi ô đề xuất (`proposed_*`),
hết hạn hay lỗi thì kế hoạch thay thế bị hủy kèm `failure` (`failed_replacement_plans`
cho D1). Duyệt (`approve_replacement_core`, rẽ nhánh từ `approve_plan_core`) hủy lệnh
chưa bắt đầu của kế hoạch cũ, giữ ô đề xuất qua `_set_target`, kế hoạch cũ
`SUPERSEDED`. Kế hoạch cũ có kế hoạch thay thế đang mở không sửa dòng, tính lại, duyệt
được; hủy nó thì hủy luôn kế hoạch thay thế.

Hủy chuyến (story 6.6 phần B): `cancel_vessel_visit_core` khóa kế hoạch còn sống của
chuyến, lệnh, block và Container (cả lượt `EXPECTED`), rồi dòng chuyến; hủy mọi kế hoạch
còn sống (cả `APPROVED`, chỉ trên đường này) theo luật AD-6 (`_cancel_plan`), chuyển
lượt `EXPECTED` không còn lệnh mở sang `VOID` (`containers.void_expected_visit`), đặt
`cancelled_at` (`catalog.mark_vessel_visit_cancelled_core`). Còn giao dịch cổng mở có
container chờ vào thì từ chối (`register_open_gate_counter`, đăng ký từ `gate`).
`vessel_visit_cancel_impact` cho xem trước ở D4. Chuyến đã hủy không sửa được, không
nhận danh sách dỡ/xếp (`unusable_vessel_visits`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from datetime import datetime
from datetime import timedelta
from enum import StrEnum
from itertools import pairwise
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings
from django.db import DatabaseError
from django.db import IntegrityError
from django.db import transaction
from django.db.models import Count
from django.db.models import Max
from django.db.models import Q
from django.db.models import QuerySet

from mis.audit import services as audit_services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.audit.rules.events import YardExit
from mis.catalog import services as catalog_services
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import vessel_visit as visit_rules
from mis.common import clock
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.actors import ActorKind
from mis.common.codes import CodePrefix
from mis.common.codes import next_code
from mis.common.entrypoint import RETRYABLE_SQLSTATES
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.rules import reason as reason_rules
from mis.common.rules import shifts as shift_rules
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.rules import iso6346
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.identity import services as identity_services
from mis.operations.models import ORDER_PROPOSED
from mis.operations.models import ORDER_TARGET
from mis.operations.models import SHIFT_RTG_UNIQUE
from mis.operations.models import SHIFT_USER_UNIQUE
from mis.operations.models import OrderDependency
from mis.operations.models import ShiftAssignment
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules import inventory_correction as correction_rules
from mis.operations.rules import queue as queue_rules
from mis.operations.rules import shift_assignment as assignment_rules
from mis.operations.rules import vessel_plan as plan_rules
from mis.operations.rules import visit_cancel as visit_cancel_rules
from mis.operations.rules import work_order as order_rules
from mis.optimization import realtime
from mis.optimization import services as optimization_services
from mis.optimization.rules import fallback as fallback_rules
from mis.optimization.rules import result as result_rules
from mis.optimization.rules.fallback import FALLBACK_VERSION
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SubjectKind
from mis.optimization.rules.job import SuggestionSource
from mis.yard import services as yard_services
from mis.yard.rules import hc as hc_rules
from mis.yard.rules.hc import ClaimKind
from mis.yard.rules.hc import HcCode

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Collection
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from collections.abc import Set as AbstractSet
    from datetime import date

    from mis.common.actors import Actor
    from mis.containers.rules.visit import AlertKind
    from mis.optimization.services import JobState
    from mis.optimization.services import JobSummary
    from mis.optimization.services import OptimizerInfo
    from mis.optimization.services import ReshuffleOutcome
    from mis.optimization.services import Suggestion
    from mis.yard.rules.hc import Claim
    from mis.yard.rules.hc import Projection

logger = logging.getLogger(__name__)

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
    actor: Actor,
    rtg_id: int,
    status: equipment_rules.EquipmentStatus,
    orders: Mapping[int, WorkOrder],
) -> None:
    """Phản ứng của Epic 4 (story 4.10) khi một RTG đổi trạng thái: tính lại RTG cho
    các lệnh chưa bắt đầu bị ảnh hưởng.

    `set_equipment_status_core` gọi hàm này sau khi đã ghi trạng thái mới của RTG
    `rtg_id`, cùng transaction, chỉ với RTG, không với STS. `orders`: các lệnh có thể
    thuộc tập cần tính lại, đã khóa dòng (`FOR UPDATE`) trong transaction này.
    - RTG chuyển `MAINTENANCE`: mọi lệnh chưa bắt đầu có `rtg_id` là RTG này, kể cả
      lệnh gán tay (bỏ pin), được tính lại; lệnh đã phát hành thường không còn RTG và
      hiện ở "Cần xử lý" (`NO_RTG`), lệnh chưa phát hành chọn RTG lúc phát hành.
    - RTG về `ACTIVE`: lệnh đã phát hành, chưa bắt đầu, không gán tay, chưa có RTG, ở
      các block RTG này phụ trách được tính lại (nhận RTG này).
    Lệnh `IN_PROGRESS` hay tạm dừng khi đang làm giữ nguyên RTG. Mỗi lệnh đổi: một
    nhật ký `WORK_ORDER_RTG_RECOMPUTE` (`_recompute_rtgs`). Ném DomainError thì cả lần
    đổi trạng thái rollback.

    Khóa: lúc gọi hook, transaction đang giữ `(RTG_ASSIGNMENT, 0)`, khóa dòng các lệnh
    trong `orders` và khóa dòng Equipment của RTG này (thứ tự ở `common/locks.py`).
    Hook không lấy khóa nào đứng trước khóa dòng Equipment; chọn RTG chỉ khóa thêm
    Equipment `FOR SHARE` (`share_block_rtgs`). Block phụ trách giữ nguyên khi RTG bảo
    trì.
    """
    _recompute_rtgs(actor, _status_scope(rtg_id, status), orders)


def set_equipment_status_core(
    actor: Actor,
    code: str,
    status: equipment_rules.EquipmentStatus,
) -> catalog_services.EquipmentView:
    """Chuyển thiết bị sang ACTIVE hoặc MAINTENANCE. Không cần lý do. RTG bảo trì vẫn
    giữ block phụ trách.

    Thứ tự (AD-28, `common/locks.py`):
    1. khóa advisory `(RTG_ASSIGNMENT, 0)`: tập block của RTG không đổi giữa chừng;
    2. không có thiết bị thì 404; với RTG, đọc (chưa khóa) tập lệnh có thể phải tính
       lại (`_recompute_candidates`);
    3. khóa dòng các lệnh đó `FOR UPDATE`, theo id tăng;
    4. khóa dòng Equipment theo id đọc ở bước 2 (không tra lại mã; dòng đã bị xóa
       thì 404);
    5. đang ở đúng trạng thái `status` thì 409 `INVALID_TRANSITION` ("… đang bảo
       trì." / "… đang hoạt động.");
    6. ghi qua `catalog.services` (`version` + 1, nhật ký `EQUIPMENT_STATUS`
       trước/sau);
    7. với RTG: đọc lại tập lệnh; lệnh mới xuất hiện (vd. một lần phát hành vừa chọn
       RTG này rồi commit) thì khóa NOWAIT (`_lock_orders_nowait`; bận thì
       `@entrypoint` chạy lại cả lời gọi);
    8. với RTG: gọi `after_rtg_status_change` với các lệnh đã khóa.
    Bị từ chối thì không ghi gì.
    """
    require_transaction()
    advisory_xact_lock(LockNamespace.RTG_ASSIGNMENT, RTG_ASSIGNMENT_KEY)
    equipment_id = catalog_services.find_equipment_id(code)
    if equipment_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    is_rtg = (
        catalog_services.get_equipment(equipment_id).type
        is equipment_rules.EquipmentType.RTG
    )
    scope = _status_scope(equipment_id, status) if is_rtg else None
    orders = {} if scope is None else _lock_recompute_orders(scope)
    # Khóa theo id đã đọc ở bước 2 (không tra lại mã): một lần đổi mã đồng thời không
    # làm khóa nhầm dòng sau khi tập lệnh đã tính theo `equipment_id`.
    equipment = catalog_services.lock_equipment_rows([equipment_id]).get(equipment_id)
    if equipment is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if equipment.status == status:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=equipment_rules.ALREADY_IN_STATUS[status].format(
                code=equipment.code,
            ),
        )
    catalog_services.write_equipment_status_core(actor, equipment, status)
    if scope is not None:
        orders = _lock_recompute_extra(scope, orders)
        after_rtg_status_change(actor, equipment.id, status, orders)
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
    actor: Actor,
    block_rtgs: Mapping[int, tuple[int | None, int | None]],
    orders: Mapping[int, WorkOrder],
) -> None:
    """Phản ứng của Epic 4 (story 4.10) khi tập block của RTG đổi: tính lại RTG cho lệnh
    đã phát hành, chưa bắt đầu, không gán tay, có block làm việc thuộc các block đổi
    RTG.

    `assign_rtg_blocks_core` gọi hàm này sau khi đã ghi, cùng transaction.
    `block_rtgs`: id block -> (id RTG cũ, id RTG mới), None là không có RTG; chỉ các
    block đổi RTG. `orders`: các lệnh có thể thuộc tập cần tính lại, đã khóa dòng
    (`FOR UPDATE`). Lệnh nhận RTG mới phụ trách block (nếu `ACTIVE`), hoặc không còn
    RTG và hiện ở "Cần xử lý" (`NO_RTG`). Lệnh gán tay giữ RTG; lệnh `IN_PROGRESS` hay
    tạm dừng khi đang làm giữ RTG. Mỗi lệnh đổi: một nhật ký
    `WORK_ORDER_RTG_RECOMPUTE`. Ném DomainError thì cả lần gán rollback.

    Khóa: lúc gọi hook, transaction đang giữ `(RTG_ASSIGNMENT, 0)`, khóa dòng các lệnh
    trong `orders`, khóa dòng Equipment của các RTG đổi tập block và khóa dòng các
    Block đổi RTG (thứ tự ở `common/locks.py`). Hook không lấy khóa nào đứng trước khóa
    dòng Equipment; chọn RTG chỉ khóa thêm Equipment `FOR SHARE`.
    """
    _recompute_rtgs(actor, _blocks_scope(block_rtgs), orders)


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
    ghi gì (`version` giữ nguyên). Lệnh ở các block đổi RTG được tính lại RTG
    (`after_rtg_blocks_change`, story 4.10).

    Thứ tự:
    1. khóa advisory `(RTG_ASSIGNMENT, 0)`: mọi lần gán chạy lần lượt;
    2. không có thiết bị mang mã `code` thì 404 `NOT_FOUND`;
    3. đọc RTG phụ trách của mọi block (không lần gán nào khác đổi được khi đang giữ
       khóa ở bước 1) và lập kế hoạch;
    4. đọc (chưa khóa) rồi khóa dòng các lệnh có thể phải tính lại ở các block đổi RTG
       (`plan.moves`), `FOR UPDATE` theo id tăng (WorkOrder trước `catalog`, AD-28);
    5. khóa dòng Equipment của RTG này và các RTG mất block, theo id tăng, rồi:
       STS thì 409 `INVALID_TRANSITION`; `version` cũ thì 409 `STALE_VERSION`; mã block
       không có trong bãi thì 422 `VALIDATION_ERROR` ở `blocks`;
    6. khóa dòng các block đổi RTG, theo id tăng (Equipment trước Block, AD-28);
    7. ghi qua `catalog.services`; đọc lại tập lệnh, lệnh mới xuất hiện thì khóa NOWAIT
       (`_lock_orders_nowait`); rồi gọi `after_rtg_blocks_change`.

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
    scope = order_rules.RtgRecompute(
        event=order_rules.RtgEvent.BLOCKS,
        blocks=frozenset(blocks[block_code].id for block_code in plan.moves),
    )
    orders = _lock_recompute_orders(scope) if scope.blocks else {}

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
    orders = _lock_recompute_extra(scope, orders) if scope.blocks else orders
    after_rtg_blocks_change(
        actor,
        {move.block.id: (move.block.rtg_id, move.rtg_id) for move in moves},
        orders,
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
        cutoff_after=clock.now() if open_only else None,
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


def lock_vessel_visit_plans(
    visit_id: int,
    *,
    extra_container_ids: Iterable[int] = (),
) -> frozenset[int]:
    """Khóa trước của sửa lịch chuyến (hàm lõi; story 6.6 phần A), qua
    `prelock_visit_plans`, và của hủy chuyến (phần B). Thứ tự ở `common/locks.py`:
    1. dòng VesselPlan còn sống của chuyến (`COMPUTING`, `PENDING_APPROVAL`,
       `APPROVED`; gồm kế hoạch thay thế đang mở), id tăng;
    2. dòng WorkOrder của các kế hoạch đó, id tăng;
    3. block và dòng Container của các lệnh chưa bắt đầu (`plan_cancellable`) của
       chúng, cùng các lượt `extra_container_ids` (hủy chuyến: lượt `EXPECTED` sắp
       `VOID`), trong một lần `yard.lock_containers_blocks` (id tăng): sinh kế hoạch
       thay thế đọc điều kiện xếp và chồng của container, hủy kế hoạch nhả claim.
    Trả id các kế hoạch đã khóa. Không kế hoạch nào và không lượt thêm: không khóa gì.
    Khóa lại trong cùng transaction thì không chờ."""
    require_transaction()
    plans = frozenset(
        VesselPlan.objects.select_for_update()
        .filter(vessel_visit_id=visit_id, status__in=PLAN_LIVE_STATUSES)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    orders = (
        list(
            WorkOrder.objects.select_for_update()
            .filter(vessel_plan_id__in=plans)
            .order_by("pk"),
        )
        if plans
        else []
    )
    containers = {
        order.container_id for order in orders if _plan_cancellable(order)
    } | set(extra_container_ids)
    if containers:
        yard_services.lock_containers_blocks(containers)
    return plans


@dataclass(frozen=True, slots=True)
class PlanPrelock:
    """Kết quả khóa trước của một lần sửa chuyến: `plan_ids` là các kế hoạch đã khóa
    (kèm lệnh, block, Container), None khi không khóa vì lần sửa không đổi ETA hay
    cut-off (so với dòng chuyến đọc không khóa)."""

    plan_ids: frozenset[int] | None


def _changes_eta_or_cutoff(
    current: visit_rules.VesselVisitData,
    after: visit_rules.VesselVisitData,
) -> bool:
    return (after.eta, after.cutoff) != (current.eta, current.cutoff)


def prelock_visit_plans(
    visit_id: int,
    changes: visit_rules.VesselVisitChanges,
) -> PlanPrelock:
    """Khóa trước của sửa chuyến (hàm lõi; story 6.6 phần A): đọc chuyến không khóa;
    `changes` đổi ETA hay cut-off của nó thì khóa kế hoạch, lệnh, block, Container của
    chuyến (`lock_vessel_visit_plans`), không thì không khóa gì (sửa tên, hãng, bến,
    ETB, ETD không chạm kế hoạch). Gọi trước `catalog.lock_vessel_visit_row`;
    `update_vessel_visit_core` kiểm lại trên dòng đã khóa."""
    require_transaction()
    try:
        view = catalog_services.get_vessel_visit(visit_id)
    except DomainError:
        return PlanPrelock(plan_ids=None)
    current = visit_rules.VesselVisitData(
        **{name: getattr(view, name) for name in visit_rules.VISIT_FIELDS},
    )
    after, _ = visit_rules.apply_changes(current, changes)
    if after is None or not _changes_eta_or_cutoff(current, after):
        return PlanPrelock(plan_ids=None)
    return PlanPrelock(plan_ids=lock_vessel_visit_plans(visit_id))


def after_vessel_schedule_change(
    actor: Actor,
    visit_id: int,
    before: visit_rules.VesselSchedule,
    after: visit_rules.VesselSchedule,
    *,
    locked_plan_ids: frozenset[int] = frozenset(),
) -> None:
    """Phản ứng khi lịch một chuyến đổi (FR-17, AD-6; story 6.6 phần A).

    `update_vessel_visit_core` gọi hàm này sau khi đã ghi chuyến `visit_id`, cùng
    transaction, chỉ khi ETA, ETB, ETD hay cut-off đổi; `before`, `after` là lịch trước
    và sau (UTC); `actor` là người sửa lịch. Ném DomainError thì cả lần sửa rollback.

    Chỉ khi ETA hoặc cut-off đổi (ETB, ETD đổi thì không làm gì), theo id tăng, với các
    kế hoạch của chuyến không phải kế hoạch thay thế đang mở (`_replacement_pending`):
    - `PENDING_APPROVAL`/`APPROVED`: sinh một kế hoạch thay thế (`_spawn_replacement`)
      cho các lệnh chưa bắt đầu;
    - `COMPUTING`: job mới trên lịch mới (`_restart_plan_job`); job cũ áp dụng sau chỉ
      là `SUPERSEDED_JOB`.
    Hàng đợi đọc cut-off từ VesselVisit nên lệnh cũ tự sắp lại theo lịch mới.

    Khóa: lúc gọi hook, transaction đang giữ khóa dòng VesselVisit (bước khóa dòng
    `catalog` trong thứ tự khóa ở `common/locks.py`). Khóa dòng VesselPlan, WorkOrder,
    block và Container đứng trước khóa dòng `catalog` (AD-28), nên bên gọi lấy chúng
    trước (`prelock_visit_plans`) và truyền `locked_plan_ids`; hook chỉ dùng các khóa
    đó. Một kế hoạch còn sống của chuyến không nằm trong tập đã khóa (commit sau bước
    khóa trước): 409 `CONFLICT_RETRY`, không ghi gì.
    """
    if before.eta == after.eta and before.cutoff == after.cutoff:
        return
    plans = list(
        VesselPlan.objects.filter(
            vessel_visit_id=visit_id,
            status__in=PLAN_LIVE_STATUSES,
        ).order_by("pk"),
    )
    if any(plan.pk not in locked_plan_ids for plan in plans):
        raise DomainError(ErrorCode.CONFLICT_RETRY)
    for plan in plans:
        if _replacement_pending(plan):
            continue
        if plan.status == plan_rules.PlanStatus.COMPUTING.value:
            _restart_plan_job(actor, plan)
        else:
            _spawn_replacement(actor, plan)


def update_vessel_visit_core(
    actor: Actor,
    visit_id: int,
    changes: visit_rules.VesselVisitChanges,
    *,
    prelocked: PlanPrelock | None = None,
) -> catalog_services.VesselVisitView:
    """Sửa một chuyến (kèm `version`): gửi các trường muốn đổi. Không cần lý do.

    Thứ tự:
    1. khóa trước kế hoạch tàu, lệnh, block và Container của chuyến khi lần sửa đổi ETA
       hay cut-off (`prelock_visit_plans`, story 6.6; import tàu/chuyến đã khóa trước
       và truyền `prelocked`), rồi dòng VesselVisit; không có chuyến thì 404
       `NOT_FOUND`; chuyến đã hủy (story 6.6, đọc dưới khóa) thì 409
       `INVALID_TRANSITION` "Chuyến … đã hủy, không sửa được." (hook lịch không chạy);
    2. `version` khác bản hiện tại thì 409 `STALE_VERSION`;
    3. bản sau khi sửa thiếu trường, sai định dạng hay sai thứ tự thời gian thì 422
       `VALIDATION_ERROR` theo trường (lỗi thứ tự gắn vào trường đứng sau trong cặp so
       sánh, kể cả khi trường đó không gửi);
    4. không có gì thay đổi (kể cả chỉ khác hoa thường, khoảng trắng hay cách viết múi
       giờ của cùng khoảnh khắc) thì trả chuyến như cũ: `version` giữ nguyên, không
       nhật ký;
    5. cặp (tên tàu, số chuyến) mới đã có ở chuyến khác thì 422 ở `voyage_no`;
       ETA hay cut-off đổi so với dòng đã khóa mà bước 1 không khóa trước (dòng đổi
       giữa lúc đọc và lúc khóa): 409 `CONFLICT_RETRY`;
    6. ghi qua `catalog.services`: `version` + 1, nhật ký `VESSEL_VISIT_UPDATE` với
       trước/sau các khóa đã đổi;
    7. lịch (ETA, ETB, ETD, cut-off) đổi thì gọi `after_vessel_schedule_change`
       (ETA hay cut-off đổi: kế hoạch thay thế, story 6.6).

    Hai lần sửa đồng thời cùng chuyến đi lần lượt nhờ khóa dòng: lần sau thấy version
    mới nên nhận 409 `STALE_VERSION`. Bị từ chối thì không ghi gì.
    """
    require_transaction()
    if prelocked is None:
        prelocked = prelock_visit_plans(visit_id, changes)
    visit = catalog_services.lock_vessel_visit_row(visit_id)
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if visit.cancelled_at is not None:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            visit_cancel_rules.VISIT_CANCELLED_NOT_EDITABLE.format(
                code=visit_rules.visit_code(
                    visit.data.vessel_name,
                    visit.data.voyage_no,
                ),
            ),
        )
    if visit.version != changes.version:
        raise DomainError(ErrorCode.STALE_VERSION)
    data, errors = visit_rules.apply_changes(visit.data, changes)
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if data != visit.data:
        _refuse_taken_visit(data, except_id=visit.id)
        if prelocked.plan_ids is None and _changes_eta_or_cutoff(visit.data, data):
            raise DomainError(ErrorCode.CONFLICT_RETRY)
        catalog_services.write_vessel_visit_core(actor, visit, data)
        if data.schedule != visit.data.schedule:
            after_vessel_schedule_change(
                actor,
                visit.id,
                visit.data.schedule,
                data.schedule,
                locked_plan_ids=prelocked.plan_ids or frozenset(),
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
    xếp/giao, cảnh báo đang mở). Gate trả `facts` làm phản hồi. `orders_released`: id
    các lệnh `LOAD`/`YARD_OUT` bị giữ vừa được phát hành (`release_held_loads`, story
    6.5; retro Epic 5 F3(a))."""

    alerts_opened: tuple[AlertKind, ...]
    alerts_resolved: tuple[AlertKind, ...]
    facts: containers_services.PanelFacts
    orders_released: tuple[int, ...] = ()


def lock_container_facts(container_id: int) -> None:
    """Khóa trước của `gate.services.update_container_facts` (hàm lõi): khóa block của
    claim `OCCUPIED` và mọi claim `RESERVED` (story 4.2 phần B: `revalidate` kiểm cả
    claim giữ chỗ) của lượt, rồi dòng Container
    (`yard.services.lock_container_claim_blocks`, thứ tự ở `common/locks.py`). Lượt
    không tồn tại: 404 `NOT_FOUND`."""
    yard_services.lock_container_claim_blocks(container_id)


def lock_containers_facts(container_ids: Iterable[int]) -> None:
    """Khóa trước của một lô import cờ hải quan (hàm lõi; `gate.imports`, story 3.5),
    trước khi đọc snapshot: khóa block của claim `OCCUPIED` và `RESERVED` của mọi lượt
    (id tăng), rồi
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
    2. Claim `RESERVED` của lượt nay vi phạm HC (`reserved_violations` của bước 1;
       story 4.2 phần B): lệnh giữ claim đó bị tạm dừng với mã HC tương ứng
       (`suspend_core`, tác nhân SYSTEM, khóa NOWAIT). Hết vi phạm thì không tự gỡ.
    3. Đọc điều kiện của lượt sau bước 1 (`MIS_MAX_VGM_KG`).
    4. Lệnh `LOAD` và `YARD_OUT` bị giữ của lượt (story 6.5 phần A; retro Epic 5
       F3(a)): `release_held_loads(container, best_effort=True)` gắn lệnh `LOAD` chưa
       phát hành vào claim nguồn khi container đã trong bãi, cập nhật lý do giữ, phát
       hành khi hết vướng (lệnh không thuộc kế hoạch, hoặc kế hoạch `APPROVED`); lệnh đã
       phát hành rồi `SUSPENDED` vì `HELD` mà nay đủ điều kiện thì chạy tiếp (retro Epic
       6 B4). Dòng lệnh bận hay một lệnh bị từ chối thì bỏ qua lệnh đó (quét định kỳ của
       `worker-realtime` làm sau); thao tác gốc không hỏng vì bước này.
    Epic sau gắn thêm phản ứng ở đây mà không đổi chữ ký.
    """
    require_transaction()
    revalidation = yard_services.revalidate(container_id)
    for order_id, violation in sorted(revalidation.reserved_violations.items()):
        suspend_core(
            [order_id],
            order_rules.Reason(
                code=order_rules.hc_reason_code(violation.code),
                params={"message": violation.message},
            ),
            actor=SYSTEM,
        )
    facts = containers_services.panel_facts([container_id])[container_id]
    released = release_held_loads(container_id, best_effort=True)
    return FactsReaction(
        alerts_opened=revalidation.alerts_opened,
        alerts_resolved=revalidation.alerts_resolved,
        facts=facts,
        orders_released=released,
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
    moment = now if now is not None else clock.now()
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
    now = clock.now()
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
    now = clock.now()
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
        clock.now(),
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
# Phần B: phát hành đạt, phát hành bị chặn (`blocked_reason`), thêm lý do (tạm dừng
# hoặc bị chặn do lan), gỡ lý do.
ACTION_WORK_ORDER_RELEASE = "WORK_ORDER_RELEASE"
ACTION_WORK_ORDER_BLOCK = "WORK_ORDER_BLOCK"
ACTION_WORK_ORDER_SUSPEND = "WORK_ORDER_SUSPEND"
ACTION_WORK_ORDER_UNSUSPEND = "WORK_ORDER_UNSUSPEND"
# Chỉ `blocked_reason` của lệnh chưa phát hành đổi (trạng thái giữ nguyên): gỡ mục.
ACTION_WORK_ORDER_UNBLOCK = "WORK_ORDER_UNBLOCK"
# Trường của 422 khi ô đích thuộc block không có.
TARGET_FIELD = "target"
TARGET_MISSING = "Lệnh chưa có ô đích."
CONTAINER_HAS_ORDER_MESSAGE = "Container {number} đã có lệnh {code} đang hoạt động."
# Lệnh tạm dừng vì claim giữ chỗ mất chỗ tựa (HC-2) do lệnh mã `{code}`.
ORPHANED_MESSAGE = "Ô giữ chỗ mất chỗ tựa do lệnh {code}."
# Lý do hủy lệnh đảo chưa làm khi lệnh mã `{code}` mà chuỗi phục vụ bị hủy (retro Epic
# 5 A5, mục hoãn); có lý do gốc thì nối sau dấu hai chấm.
SERVED_CANCELLED_MESSAGE = "Lệnh {code} mà chuỗi đảo phục vụ đã hủy"


@dataclass(frozen=True, slots=True)
class TargetChange:
    """Lần đổi ô đích Lái RTG chưa bấm "Đã xem" (story 4.8): ô Lái RTG đã biết
    (`from_slot`), tên hiển thị của người đổi gần nhất (`by`) và lúc đổi (`at`)."""

    from_slot: str
    by: str
    by_id: int | None
    at: datetime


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
    rtg_pinned: bool
    blocked_reason: order_rules.Reason | None
    suspend_reasons: tuple[order_rules.Reason, ...]
    suspended_from: order_rules.OrderStatus | None
    version: int
    # Lái RTG đã bấm "Bắt đầu" và lúc bấm (story 4.5); None khi chưa bắt đầu.
    started_by_id: int | None = None
    started_at: datetime | None = None
    # Lần đổi ô đích chưa được Lái RTG xem (story 4.8); None khi không có.
    target_change: TargetChange | None = None


@dataclass(frozen=True, slots=True)
class OrderOutcome:
    """Kết quả của một thao tác trên lệnh: lệnh sau thao tác, id các lệnh có claim
    `RESERVED` vừa mất chỗ tựa (`orphaned`, HC-2; đã bị tạm dừng trong cùng
    transaction), và với phát hành (`release_core`) thì lệnh đã phát hành chưa
    (`released`; None ở thao tác khác)."""

    order: WorkOrderView
    orphaned: tuple[int, ...] = ()
    released: bool | None = None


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
        rtg_pinned=order.rtg_pinned,
        blocked_reason=order_rules.blocked_from_json(order.blocked_reason),
        suspend_reasons=order_rules.reasons_from_json(order.suspend_reasons),
        suspended_from=(
            None
            if order.suspended_from is None
            else order_rules.OrderStatus(order.suspended_from)
        ),
        version=order.version,
        started_by_id=order.started_by_id,
        started_at=order.started_at,
        target_change=_target_change(order.target_change),
    )


# Khóa JSON của `WorkOrder.target_change` (story 4.8).
CHANGE_FROM = "from"
CHANGE_BY_ID = "by_id"
CHANGE_BY_NAME = "by_name"
CHANGE_AT = "at"


def _target_change(data: Mapping[str, Any] | None) -> TargetChange | None:
    """`WorkOrder.target_change` (JSON) thành `TargetChange`; None khi không có."""
    if not data:
        return None
    return TargetChange(
        from_slot=str(data[CHANGE_FROM]),
        by=str(data.get(CHANGE_BY_NAME) or ""),
        by_id=data.get(CHANGE_BY_ID),
        at=datetime.fromisoformat(str(data[CHANGE_AT])),
    )


def _audit_state(order: WorkOrder) -> dict[str, object]:
    """Trước/sau của nhật ký lệnh: trạng thái, ô đích, RTG, lý do, phiên bản (không dữ
    liệu cá nhân)."""
    slot = _target_slot(order)
    return {
        "kind": order.kind,
        "status": order.status,
        "origin": order.origin,
        "container_id": order.container_id,
        "target": None if slot is None else str(slot),
        "target_source": order.target_source,
        "target_version": order.target_version,
        "rtg_id": order.rtg_id,
        "rtg_pinned": order.rtg_pinned,
        "blocked_reason": dict(order.blocked_reason or {}),
        "suspend_reasons": list(order.suspend_reasons or []),
        "suspended_from": order.suspended_from,
        "version": order.version,
        # Story 4.5: id tài khoản bấm "Bắt đầu" (không dữ liệu cá nhân) và lúc bấm.
        "started_by": order.started_by_id,
        "started_at": (
            None if order.started_at is None else order.started_at.isoformat()
        ),
        # Story 4.8: lần đổi ô đích chưa xem (ô Lái RTG đã biết, id người đổi, lúc
        # đổi; không ghi tên).
        "target_change": (
            None
            if not order.target_change
            else {
                CHANGE_FROM: order.target_change.get(CHANGE_FROM),
                CHANGE_BY_ID: order.target_change.get(CHANGE_BY_ID),
                CHANGE_AT: order.target_change.get(CHANGE_AT),
            }
        ),
    }


def _save(order: WorkOrder, *fields: str) -> None:
    order.updated_at = clock.now()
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


# Nguồn ô đích ứng với nguồn của gợi ý vị trí (story 5.2 phần B): gợi ý `MIP` của bộ tối
# ưu là `SUGGESTION`, gợi ý của luật dự phòng là `FALLBACK`. Gợi ý `MANUAL` không áp
# dụng qua `_set_target`.
SUGGESTION_TARGET_SOURCES: Mapping[SuggestionSource, order_rules.TargetSource] = {
    SuggestionSource.MIP: order_rules.TargetSource.SUGGESTION,
    SuggestionSource.FALLBACK: order_rules.TargetSource.FALLBACK,
}


def _suggestion_problem(
    order: WorkOrder,
    slot: Slot | None,
    source: order_rules.TargetSource | None,
    suggestion: Suggestion,
) -> str | None:
    """Câu lỗi khi gợi ý không khớp lần ghi ô đích (khác container, khác ô, nguồn không
    tương ứng); None khi khớp."""
    if suggestion.container_id != order.container_id:
        return (
            f"Gợi ý {suggestion.id} của container {suggestion.container_id}, "
            f"không phải của lệnh {order.code}."
        )
    if slot is None or suggestion.slot != slot:
        return f"Gợi ý {suggestion.id} chỉ ô {suggestion.slot}, không phải ô {slot}."
    if SUGGESTION_TARGET_SOURCES.get(suggestion.source) is not source:
        return (
            f"Gợi ý {suggestion.id} nguồn {suggestion.source} không đi với nguồn ô "
            f"đích {source}."
        )
    return None


# Các trường gắn với job của WorkOrder mà `_set_target` ghi (tên thuộc tính).
JOB_FIELDS = ("applied_suggestion_id", "fallback_version", "current_job_id")


def _job_fields(
    order: WorkOrder,
    slot: Slot | None,
    source: order_rules.TargetSource | None,
    suggestion: Suggestion | None,
    *,
    changed: bool,
) -> dict[str, int | None]:
    """Giá trị mới của các trường gắn với job theo một lần ghi ô đích (luật ở
    `_set_target`; `source` là nguồn sau khi ghi, `changed`: ô đổi). Rỗng khi giữ
    nguyên. Gợi ý không khớp, hay nguồn `FALLBACK` không có gợi ý: ValueError."""
    if suggestion is not None:
        if problem := _suggestion_problem(order, slot, source, suggestion):
            raise ValueError(problem)
        return {
            "applied_suggestion_id": suggestion.id,
            "fallback_version": suggestion.fallback_version,
        }
    old = (
        None
        if order.target_source is None
        else order_rules.TargetSource(order.target_source)
    )
    if not changed and source is old:
        return {}
    if source is order_rules.TargetSource.FALLBACK:
        msg = "Ô đích nguồn FALLBACK phải đi kèm gợi ý của luật dự phòng."
        raise ValueError(msg)
    return dict.fromkeys(JOB_FIELDS)


def _set_target(
    order: WorkOrder,
    slot: Slot | None,
    source: order_rules.TargetSource | None,
    suggestion: Suggestion | None = None,
) -> tuple[int, ...]:
    """Nơi duy nhất ghi ô đích của lệnh (`target_block` + `target`, `target_source`,
    `target_version`; AD-9) và các trường gắn với job (`applied_suggestion`,
    `fallback_version`, `current_job_id`; story 5.2 phần B). Hàm lõi: bên gọi đã khóa
    dòng WorkOrder, block (gồm block của `slot`) và dòng Container.

    - Ô đổi thì ghi ô mới, `target_version` + 1; `target_source` là `source` (None khi
      không có ô).
    - Có `suggestion` (áp dụng job): gợi ý phải cùng container, cùng ô, nguồn khớp
      (`MIP` ↔ `SUGGESTION`, `FALLBACK` ↔ `FALLBACK`), sai là ValueError; ghi
      `applied_suggestion` và `fallback_version` của gợi ý.
    - Không có `suggestion` mà ô hoặc nguồn đổi (gán tay thay job, mất ô đích): xóa
      `applied_suggestion`, `fallback_version`, `current_job_id`. Nguồn `FALLBACK` không
      có gợi ý là ValueError.
    - Không có `suggestion`, cùng ô, cùng nguồn (lời gọi đồng bộ claim khi đổi trạng
      thái): các trường gắn với job giữ nguyên.
    - Đồng bộ claim theo cặp (trạng thái, ô đích) hiện tại của `order`: trạng thái
      thuộc `HOLDS_TARGET` và có ô thì `yard.reserve` (giữ, dời hoặc giữ nguyên claim
      `RESERVED`); ngược lại `yard.release_reservation`. Ô đã bị giữ thì 409
      `SLOT_TAKEN`, vi phạm HC thì 409 `HC_VIOLATION`; block không có thì 422 ở
      `target`.
    - Có ô thì xóa ô đề xuất (`proposed_*`, story 6.6) nếu còn.
    - Thay các cạnh `STACK` của lệnh bằng `rests_on` mới; ô đổi hoặc claim bị nhả thì
      xóa cạnh `STACK` của các lệnh đang tựa lên lệnh này.
    Trả id các lệnh có claim `RESERVED` vừa mất chỗ tựa (`orphaned`); bên gọi tạm dừng
    chúng (`_suspend` với `HC_2`) trong cùng transaction. ValueError thì chưa ghi gì.
    """
    require_transaction()
    new_source = (
        None if slot is None or source is None else order_rules.TargetSource(source)
    )
    changed = slot != _target_slot(order)
    job_fields = _job_fields(order, slot, new_source, suggestion, changed=changed)
    block_id = None
    if slot is not None:
        block_id = catalog_services.find_block_id(slot.block_code)
        if block_id is None:
            raise DomainError(
                ErrorCode.VALIDATION_ERROR,
                fields={TARGET_FIELD: [f"Block {slot.block_code} không có trong bãi."]},
            )
    fields = ["target_block", *ORDER_TARGET.columns, "target_source"]
    if changed:
        order.target_block_id = block_id
        for column, value in ORDER_TARGET.values(slot).items():
            setattr(order, column, value)
        order.target_version += 1
        fields.append("target_version")
    order.target_source = new_source
    if slot is not None and order.proposed_block_id is not None:
        # Story 6.6: ô thật thay ô đề xuất của dòng kế hoạch thay thế (dòng bị từ chối
        # giữ ô đề xuất tới khi có ô thật, để D3 hiện ô đã đề xuất).
        _clear_proposed(order)
        fields += ["proposed_block", *ORDER_PROPOSED.columns]
    for name, value in job_fields.items():
        setattr(order, name, value)
    fields += list(job_fields)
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


# ---------------------------------------------------------------------------
# Tạm dừng, CASCADE và gỡ lý do (FR-12, AD-9, AD-28; story 4.2 phần B). Chỉ hai lõi
# `suspend_core`/`unsuspend_core` (và `_end_suspension` khi lệnh kết thúc) ghi
# `suspend_reasons` và đưa lệnh vào hay ra `SUSPENDED`.
# ---------------------------------------------------------------------------


def _lock_orders_nowait(order_ids: Iterable[int]) -> dict[int, WorkOrder]:
    """Khóa dòng các lệnh có id chỉ biết sau khi kiểm (`orphaned`, lệnh phụ thuộc, lệnh
    `revalidate` báo; AD-28): `SELECT … FOR UPDATE NOWAIT` theo id tăng, bọc savepoint.
    Dòng đang bị transaction khác khóa thì 55P03 đi lên `@entrypoint`: chạy lại cả lời
    gọi một lần, rồi 409 `CONFLICT_RETRY`. Id không có thì không có trong kết quả."""
    ids = sorted(set(order_ids))
    if not ids:
        return {}
    with transaction.atomic():
        rows = list(
            WorkOrder.objects.select_for_update(nowait=True)
            .filter(pk__in=ids)
            .order_by("pk"),
        )
    return {row.pk: row for row in rows}


class _Suspension:
    """Một lượt thêm hay gỡ lý do: tác nhân của nhật ký, các dòng WorkOrder đã khóa
    (mỗi lệnh một object, để hai bước không ghi đè nhau), id các lệnh đã ghi."""

    def __init__(self, actor: Actor, seed: Iterable[WorkOrder] = ()) -> None:
        self.actor = actor
        self.orders: dict[int, WorkOrder] = {order.pk: order for order in seed}
        self.changed: list[int] = []

    def lock(self, order_ids: Iterable[int]) -> dict[int, WorkOrder]:
        ids = set(order_ids)
        self.orders |= _lock_orders_nowait(ids - set(self.orders))
        return {order_id: self.orders[order_id] for order_id in ids & set(self.orders)}

    def write(self, order: WorkOrder, before: dict[str, object], action: str) -> None:
        """Ghi lý do và trạng thái của lệnh, `version` + 1, nhật ký."""
        order.version += 1
        _save(
            order,
            "status",
            "suspended_from",
            "suspend_reasons",
            "blocked_reason",
            "version",
        )
        audit_services.record(
            self.actor,
            action=action,
            object_type=AUDIT_OBJECT_WORK_ORDER,
            object_id=order.pk,
            object_code=order.code,
            before=before,
            after=_audit_state(order),
        )
        if order.pk not in self.changed:
            self.changed.append(order.pk)


def _set_reasons(order: WorkOrder, reasons: tuple[order_rules.Reason, ...]) -> None:
    """Tập lý do tạm dừng mới của lệnh, kèm trạng thái và `suspended_from` theo
    `order_rules.state_after` (chưa lưu)."""
    state = order_rules.state_after(
        order_rules.OrderStatus(order.status),
        None
        if order.suspended_from is None
        else order_rules.OrderStatus(order.suspended_from),
        reasons,
    )
    order.suspend_reasons = order_rules.reasons_to_json(reasons)
    order.status = state.status.value
    order.suspended_from = (
        None if state.suspended_from is None else state.suspended_from.value
    )


def _add_reason(
    run: _Suspension,
    order: WorkOrder,
    reason: order_rules.Reason,
) -> bool:
    """Thêm `reason` cho một lệnh đã khóa: lệnh đã phát hành nhận mục trong
    `suspend_reasons` (vào `SUSPENDED` nếu chưa); lệnh chưa phát hành nhận
    `blocked_reason` khi đang trống; lệnh đã kết thúc không nhận. Nhật ký
    `WORK_ORDER_SUSPEND` (đổi `suspend_reasons`) hoặc `WORK_ORDER_BLOCK` (chỉ đổi
    `blocked_reason`). True khi có ghi."""
    effect = order_rules.cascade_effect(order_rules.OrderStatus(order.status))
    before = _audit_state(order)
    if effect is order_rules.CascadeEffect.SUSPEND:
        current = order_rules.reasons_from_json(order.suspend_reasons)
        after = order_rules.add_reason(current, reason)
        if after == current:
            return False
        _set_reasons(order, after)
        action = ACTION_WORK_ORDER_SUSPEND
    elif effect is order_rules.CascadeEffect.BLOCK:
        if order.blocked_reason:
            return False
        order.blocked_reason = order_rules.blocked_to_json(reason)
        action = ACTION_WORK_ORDER_BLOCK
    else:
        return False
    run.write(order, before, action)
    return True


def _neighbors(order_ids: Iterable[int]) -> set[int]:
    """Lệnh nhận lý do lan từ các lệnh `order_ids`: lệnh phụ thuộc chúng
    (`OrderDependency.dependents`) và lệnh chúng phục vụ (`serves`). Đọc không khóa."""
    ids = list(order_ids)
    dependents = OrderDependency.objects.filter(depends_on_id__in=ids).values_list(
        "order_id",
        flat=True,
    )
    served = WorkOrder.objects.filter(pk__in=ids, serves__isnull=False).values_list(
        "serves_id",
        flat=True,
    )
    return set(dependents) | set(served)


def _cascade(run: _Suspension, root: WorkOrder) -> None:
    """Lan `CASCADE{root}` bắc cầu qua lệnh phụ thuộc và lệnh được phục vụ (AD-9): lệnh
    `RELEASED`/`IN_PROGRESS`/`SUSPENDED` nhận mục trong `suspend_reasons`, lệnh
    `PLANNING`/`PENDING_APPROVAL` nhận `blocked_reason` nếu đang trống. Lệnh đã kết thúc
    không nhận và không lan tiếp. Lệnh mới gặp khóa NOWAIT (`_lock_orders_nowait`)."""
    reason = order_rules.cascade(root.pk, root.code)
    seen = {root.pk}
    frontier = [root.pk]
    while frontier:
        found = _neighbors(frontier) - seen
        seen |= found
        orders = run.lock(found)
        frontier = []
        for order_id in sorted(orders):
            order = orders[order_id]
            if order_rules.OrderStatus(order.status) in order_rules.TERMINAL:
                continue
            _add_reason(run, order, reason)
            frontier.append(order_id)


def _suspend(
    run: _Suspension,
    order_ids: Iterable[int],
    reason: order_rules.Reason,
) -> None:
    """Thân của `suspend_core`: mỗi lệnh nhận `reason` (`root` None thì là chính lệnh),
    lệnh vào (hoặc đang ở) `SUSPENDED` thì lan `CASCADE` sang lệnh phụ thuộc."""
    orders = run.lock(order_ids)
    for order_id in sorted(orders):
        order = orders[order_id]
        own = reason if reason.root is not None else reason.with_root(order_id)
        _add_reason(run, order, own)
        if order.status == order_rules.OrderStatus.SUSPENDED.value:
            _cascade(run, order)


def suspend_core(
    orders: Iterable[int],
    reason: order_rules.Reason,
    *,
    actor: Actor = SYSTEM,
) -> tuple[int, ...]:
    """Thêm lý do `reason` cho các lệnh `orders` (hàm lõi; tạm dừng tự động lúc tạo,
    hủy, chuyển trạng thái, khi dữ kiện container đổi, và story sau gọi).

    - Mỗi lệnh khóa NOWAIT (id chỉ biết sau khi kiểm, AD-28; 55P03 thì `@entrypoint`
      chạy lại rồi 409 `CONFLICT_RETRY`). `reason.root` None thì `root` là chính lệnh.
    - Lệnh `RELEASED`/`IN_PROGRESS`: thêm mục vào `suspend_reasons`, chuyển
      `SUSPENDED`, `suspended_from` là trạng thái vừa rời; lệnh `SUSPENDED`: thêm mục.
      Mục cùng (code, root) đã có thì không ghi. Lệnh chưa phát hành nhận
      `blocked_reason` khi đang trống; lệnh đã kết thúc không nhận.
    - Lệnh ở `SUSPENDED` lan `CASCADE{root=lệnh}` (`_cascade`).
    Mỗi lệnh có ghi: `version` + 1, nhật ký `WORK_ORDER_SUSPEND` (tác nhân `actor`).
    Claim `RESERVED` giữ nguyên. Trả id các lệnh có ghi."""
    require_transaction()
    run = _Suspension(actor)
    _suspend(run, orders, reason)
    return tuple(run.changed)


@entrypoint
def suspend_orders(
    orders: Iterable[int],
    reason: order_rules.Reason,
    *,
    actor: Actor,
) -> tuple[int, ...]:
    """Vỏ `@entrypoint` của `suspend_core` (tác nhân bắt buộc: thao tác tay không được
    ghi thành SYSTEM)."""
    return suspend_core(orders, reason, actor=actor)


def _order_code(order_id: int) -> str:
    return WorkOrder.objects.filter(pk=order_id).values_list(
        "code",
        flat=True,
    ).first() or str(order_id)


def _inherited_block(
    order: WorkOrder,
    lifted: set[int],
) -> order_rules.Reason | None:
    """`blocked_reason` `CASCADE` mà lệnh chưa phát hành `order` vẫn phải mang sau khi
    mục cũ được gỡ (`blocked_reason` chỉ giữ một mục): lệnh nó phụ thuộc hoặc lệnh phục
    vụ nó còn tạm dừng hay còn bị chặn do lan. Gốc là chính lệnh đó (lý do riêng) hoặc
    gốc của mục `CASCADE` của nó; bỏ các gốc vừa được gỡ (`lifted`). Đọc không khóa."""
    return _cascade_from(_upstream(order), exclude={*lifted, order.pk})


def _upstream(order: WorkOrder, extra: Iterable[int] = ()) -> set[int]:
    """Lệnh phía trên của `order`: lệnh nó phụ thuộc (`dependencies`), lệnh phục vụ nó
    (`served_by`), và `extra` (vd. `rests_on` dự kiến của ô đích). Đọc không khóa."""
    return (
        set(
            OrderDependency.objects.filter(order=order).values_list(
                "depends_on_id",
                flat=True,
            ),
        )
        | set(WorkOrder.objects.filter(serves=order).values_list("pk", flat=True))
        | set(extra)
    ) - {order.pk}


def _cascade_from(
    upstream: Iterable[int],
    *,
    exclude: set[int],
) -> order_rules.Reason | None:
    """Mục `CASCADE` mà lệnh phía dưới của `upstream` phải mang: lệnh phía trên đang
    tạm dừng (gốc là chính nó nếu có lý do riêng, không thì gốc của mục `CASCADE` của
    nó) hoặc đang bị chặn do lan (gốc của mục đó); bỏ các gốc trong `exclude`. None khi
    không có. Đọc không khóa."""
    rows = WorkOrder.objects.filter(pk__in=set(upstream)).order_by("pk")
    for other in rows.values("pk", "code", "suspend_reasons", "blocked_reason"):
        if (reason := _cascade_root(other, exclude)) is not None:
            return reason
    return None


def _cascade_root(
    row: Mapping[str, Any],
    exclude: set[int],
) -> order_rules.Reason | None:
    """Gốc mà một lệnh phía trên (`row`: pk, code, suspend_reasons, blocked_reason) lan
    cho lệnh phía dưới: chính nó khi đang tạm dừng vì lý do riêng, không thì gốc của mục
    `CASCADE` của nó (trong `suspend_reasons`, rồi `blocked_reason`); bỏ các gốc trong
    `exclude`. None khi lệnh không tạm dừng, không bị chặn do lan. Bộ chọn ô (story 4.3)
    và kiểm phát hành dùng chung, nên cùng nêu một mã lệnh gốc."""
    reasons = order_rules.reasons_from_json(row["suspend_reasons"])
    cascade_code = order_rules.ReasonCode.CASCADE
    candidates: list[tuple[Any, Any]] = []
    if any(reason.code is not cascade_code for reason in reasons):
        candidates.append((row["pk"], row["code"]))
    candidates.extend(
        (reason.root, reason.params.get("root_code"))
        for reason in reasons
        if reason.code is cascade_code
    )
    blocked = order_rules.blocked_from_json(row["blocked_reason"])
    if blocked is not None and blocked.code is cascade_code:
        candidates.append((blocked.root, blocked.params.get("root_code")))
    for root, code in candidates:
        if root is None or root in exclude:
            continue
        return order_rules.cascade(root, str(code or "") or _order_code(root))
    return None


def _remove_reason(
    run: _Suspension,
    order: WorkOrder,
    code: order_rules.ReasonCode,
    root: int | None,
    *,
    lifted: set[int] | None = None,
) -> bool:
    """Gỡ mục (code, root) khỏi `suspend_reasons` (hết lý do thì về `suspended_from`)
    và khỏi `blocked_reason` của một lệnh đã khóa. `blocked_reason` vừa gỡ được thay
    bằng mục lan còn hiệu lực từ lệnh phía trên (`_inherited_block`, bỏ các gốc
    `lifted` vừa được gỡ), nếu có. Nhật ký `WORK_ORDER_UNSUSPEND` (đổi
    `suspend_reasons`), hoặc khi chỉ `blocked_reason` đổi: `WORK_ORDER_UNBLOCK` (gỡ hẳn)
    / `WORK_ORDER_BLOCK` (thay bằng mục lan). True khi có ghi."""
    before = _audit_state(order)
    action = None
    current = order_rules.reasons_from_json(order.suspend_reasons)
    after = order_rules.remove_reason(current, code, root)
    if after != current:
        _set_reasons(order, after)
        action = ACTION_WORK_ORDER_UNSUSPEND
    blocked = order_rules.blocked_from_json(order.blocked_reason)
    if blocked is not None and blocked.key == (order_rules.ReasonCode(code), root):
        inherited = _inherited_block(order, lifted or set())
        order.blocked_reason = order_rules.blocked_to_json(inherited)
        if action is None:
            action = (
                ACTION_WORK_ORDER_UNBLOCK
                if inherited is None
                else ACTION_WORK_ORDER_BLOCK
            )
    if action is not None:
        run.write(order, before, action)
    return action is not None


def _cascade_holders(root: int) -> set[int]:
    """Lệnh mang mục `CASCADE{root}` trong `suspend_reasons` hoặc `blocked_reason`."""
    mark = {"code": order_rules.ReasonCode.CASCADE.value, "root": root}
    return set(
        WorkOrder.objects.filter(
            Q(suspend_reasons__contains=[mark]) | Q(blocked_reason__contains=mark),
        )
        .exclude(pk=root)
        .values_list("pk", flat=True),
    )


def _release_root(run: _Suspension, root: int) -> None:
    """Lệnh `root` hết lý do: gỡ mọi mục `CASCADE{root}` ở lệnh khác (cả
    `blocked_reason`, thay bằng mục lan còn hiệu lực nếu có); lệnh nào vì thế hết lý do
    thì về `suspended_from` và các mục `CASCADE` của nó cũng được gỡ (bắc cầu)."""
    pending = [root]
    done: set[int] = set()
    while pending:
        current = pending.pop(0)
        if current in done:
            continue
        done.add(current)
        orders = run.lock(_cascade_holders(current))
        for order_id in sorted(orders):
            order = orders[order_id]
            removed = _remove_reason(
                run,
                order,
                order_rules.ReasonCode.CASCADE,
                current,
                lifted=done,
            )
            if removed and not order.suspend_reasons:
                pending.append(order_id)


def unsuspend_core(
    order_id: int,
    code: order_rules.ReasonCode,
    root: int,
    *,
    actor: Actor = SYSTEM,
) -> OrderOutcome:
    """Gỡ lý do (code, root) của lệnh `order_id` (hàm lõi; gọi khi hết vướng, vd. chọn
    ô mới ở 4.7, hay `_resume_waiting` khi container đủ điều kiện trở lại). Lý do HC
    không tự gỡ khi dữ kiện hết vi phạm.

    - Khóa dòng lệnh `FOR UPDATE` (bên gọi đã khóa nó theo thứ tự AD-28, hoặc đây là
      khóa đầu tiên); không có lệnh thì 404. Lệnh khác gặp khóa NOWAIT.
    - Gỡ mục khỏi `suspend_reasons` (và khỏi `blocked_reason` nếu trùng). Không có mục
      đó thì không ghi gì.
    - Lệnh hết lý do thì về đúng `suspended_from`, và mọi mục `CASCADE{root=lệnh}` ở
      lệnh khác được gỡ (`_release_root`, bắc cầu).
    Mỗi lệnh có ghi: `version` + 1, nhật ký `WORK_ORDER_UNSUSPEND`."""
    require_transaction()
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    run = _Suspension(actor, [order])
    if _remove_reason(run, order, code, root) and not order.suspend_reasons:
        _release_root(run, order.pk)
    return OrderOutcome(order=_view(order))


@entrypoint
def unsuspend_order(
    order_id: int,
    code: order_rules.ReasonCode,
    root: int,
    *,
    actor: Actor,
) -> OrderOutcome:
    """Vỏ `@entrypoint` của `unsuspend_core` (tác nhân bắt buộc)."""
    return unsuspend_core(order_id, code, root, actor=actor)


def _end_suspension(order: WorkOrder) -> None:
    """Lệnh vừa kết thúc (`DONE`, `CANCELLED`; bên gọi đã đổi trạng thái): xóa
    `suspend_reasons` và `blocked_reason` của nó (lưu ngay; nhật ký của lần chuyển ghi
    trạng thái sau)."""
    if order.suspend_reasons or order.blocked_reason:
        order.suspend_reasons = []
        order.blocked_reason = {}
        _save(order, "suspend_reasons", "blocked_reason")


def _clear_target_change(order: WorkOrder) -> None:
    """Xóa lần đổi ô đích chưa xem của lệnh (lưu ngay): Lái RTG bấm "Đã xem", hoặc lệnh
    vừa `DONE`/`CANCELLED` (story 4.8). Không có thì không ghi gì."""
    if order.target_change is not None:
        order.target_change = None
        _save(order, "target_change")


def _orphaned_reason(order: WorkOrder) -> order_rules.Reason:
    """Lý do `HC_2` của lệnh mất chỗ tựa vì thao tác trên `order`."""
    return order_rules.Reason(
        code=order_rules.ReasonCode.HC_2,
        params={
            "message": ORPHANED_MESSAGE.format(code=order.code),
            "order_id": order.pk,
            "order_code": order.code,
        },
    )


def _suspend_orphaned(
    actor: Actor,
    order: WorkOrder | None,
    orphaned: Iterable[int],
    *,
    reason: order_rules.Reason | None = None,
    run: _Suspension | None = None,
) -> _Suspension:
    """Tạm dừng các lệnh `orphaned` với `HC_2` trong cùng transaction (`_suspend`).

    Lý do mặc định nêu lệnh `order` (`_orphaned_reason`). Sửa tồn bãi (story 4.9)
    truyền `reason` khi chỗ tựa mất không do lệnh nào (`order` None), và `run` để dùng
    chung các dòng lệnh đã khóa của cả lượt sửa."""
    if run is None:
        run = _Suspension(actor, [] if order is None else [order])
    if reason is None:
        if order is None:
            msg = "Thiếu lý do: cần `order` hoặc `reason`."
            raise ValueError(msg)
        reason = _orphaned_reason(order)
    others = [
        order_id for order_id in orphaned if order is None or order_id != order.pk
    ]
    _suspend(run, others, reason)
    return run


# ---------------------------------------------------------------------------
# Tạo, chuyển trạng thái, phát hành, hủy.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlanOrder:
    """Lệnh sinh từ một dòng danh sách dỡ/xếp (story 6.1 phần A), cho
    `create_order_core(plan=...)`: kế hoạch (id, mã), lần import và lý do tự sinh của
    nhật ký."""

    plan_id: int
    plan_code: str
    import_id: int
    reason: str


# Khóa thêm vào `after` của nhật ký `WORK_ORDER_CREATE` khi lệnh sinh từ danh sách
# dỡ/xếp (story 6.1 phần A).
AUDIT_IMPORT_ID = "import_id"
AUDIT_PLAN_CODE = "plan_code"
# Loại đặt container vào bãi từ ngoài (gate-in, dỡ tàu; story 6.5 phần A): tạo được
# khi container còn lệnh `LOAD` chưa phát hành; hoàn thành thì gắn các lệnh đó.
PLACING_KINDS = frozenset(
    {order_rules.OrderKind.YARD_IN, order_rules.OrderKind.DISCHARGE},
)


def _plan_load_blocker(order: WorkOrder, *, in_yard: bool) -> order_rules.Reason | None:
    """`blocked_reason` lúc tạo lệnh `LOAD` của kế hoạch (story 6.1 phần A): container
    chưa vào bãi thì `HELD` kèm `NOT_IN_YARD`; trong bãi mà chưa đủ điều kiện xếp thì
    `HELD` kèm lý do của `container_eligibility` (`_held_blocker`); đủ thì None."""
    if not in_yard:
        return plan_rules.not_in_yard_reason(order.pk)
    return _held_blocker(order)


def create_order_core(  # noqa: PLR0913 (chữ ký của spec 4.2, gọi bằng tên)
    actor: Actor,
    kind: order_rules.OrderKind,
    container_id: int,
    origin: order_rules.OrderOrigin,
    target: Slot | None = None,
    source: order_rules.TargetSource | None = None,
    *,
    serves: int | None = None,
    suggestion: Suggestion | None = None,
    plan: PlanOrder | None = None,
) -> OrderOutcome:
    """Tạo một lệnh ở `PLANNING` (lệnh `LOAD` của kế hoạch tàu: `PENDING_APPROVAL`), mã
    `L-` (hàm lõi; story sau gọi). Không cần lý do.

    Thứ tự:
    1. khóa block của mọi claim của container và block của ô đích, rồi dòng Container
       (`yard.lock_container_claim_blocks`; lệnh mới chưa ai thấy nên không cần khóa);
       không có container thì 404; container đã có lệnh đang hoạt động (`ACTIVE`) thì
       409 `CONTAINER_HAS_ORDER` nêu mã lệnh đó. Dòng của kế hoạch thay thế đang mở
       không tính (`_outside_open_replacements`): lệnh cũ của nó còn hoạt động thì tự
       chặn, đã xong hay đã hủy thì dòng bị hủy lúc duyệt. Ngoại lệ (story 6.5 phần
       A): tạo `YARD_IN`/`DISCHARGE` cho container chưa `IN_YARD` thì bỏ qua lệnh
       `LOAD` chưa phát hành (`PLANNING`/`PENDING_APPROVAL`, bị giữ chờ container vào
       bãi);
    2. thêm dòng WorkOrder (`common.codes`, tiền tố `L`);
    3. loại lấy container khỏi ô (`TRANSFER`, `LOAD`, `YARD_OUT`, `RESHUFFLE`):
       `yard.mark_leaving` (container không nằm trong bãi: 409 `INVALID_TRANSITION`; đã
       có lệnh khác lấy đi: 409 `CONTAINER_HAS_ORDER` nêu mã lệnh đó);
    4. `_set_target(target, source)`: ở `PLANNING` chưa có claim `RESERVED`;
    5. nhật ký `WORK_ORDER_CREATE`;
    6. lệnh mất chỗ tựa (`orphaned` của bước 3-4) bị tạm dừng với `HC_2`
       (`_suspend`, khóa NOWAIT).
    `target` có thì phải có `source` (ValueError). Bị từ chối thì không ghi gì.

    Chuỗi đảo chuyển (story 5.6): `serves` là id lệnh được phục vụ (`WorkOrder.serves`),
    `suggestion` là gợi ý vị trí của ô đích, chuyển cho `_set_target` (ô đích nguồn
    `SUGGESTION`/`FALLBACK`).

    Đường kế hoạch tàu (story 6.1 phần A; `plan` khác None, chỉ với `origin = PLAN`):
    lệnh mang `vessel_plan`; nhật ký `WORK_ORDER_CREATE` thêm `import_id`, `plan_code`
    vào `after` và lý do tự sinh của lần import. `LOAD` không có ô đích nên rời
    `PLANNING` ngay: tạo thẳng ở `PENDING_APPROVAL` (một lần ghi, một nhật ký).
    Container chưa vào bãi (lượt không `IN_YARD`) thì không `mark_leaving` (không 409 như đường
    thường) và lệnh mang `blocked_reason = HELD` kèm `NOT_IN_YARD`; trong bãi thì
    `mark_leaving` như thường, chưa đủ điều kiện xếp thì `HELD` kèm lý do
    (`_plan_load_blocker`). `plan` None: hành vi cũ, không đổi gì.
    """
    require_transaction()
    kind = order_rules.OrderKind(kind)
    origin = order_rules.OrderOrigin(origin)
    if target is not None and source is None:
        msg = "Lệnh có ô đích phải có nguồn ô đích (source)."
        raise ValueError(msg)
    if plan is not None and origin is not order_rules.OrderOrigin.PLAN:
        msg = f"Lệnh của kế hoạch tàu phải có origin PLAN (nhận {origin})."
        raise ValueError(msg)
    yard_services.lock_container_claim_blocks(
        container_id,
        [] if target is None else [target],
    )
    # Dòng Container đã khóa ở trên (`lock_container_claim_blocks`).
    container = containers_services.lock_container(container_id)
    in_yard = container.stage == Stage.IN_YARD.value
    active_orders = WorkOrder.objects.filter(
        _outside_open_replacements(),
        container_id=container_id,
        status__in=[status.value for status in order_rules.ACTIVE],
    )
    if kind in PLACING_KINDS and not in_yard:
        # Story 6.5 phần A: container xuất có lệnh xếp tàu chưa phát hành (bị giữ chờ
        # vào bãi) vẫn gate-in/dỡ được; lệnh `LOAD` gắn vào claim nguồn khi đặt xong.
        active_orders = active_orders.exclude(
            kind=order_rules.OrderKind.LOAD.value,
            status__in=[status.value for status in order_rules.UNRELEASED],
        )
    active = active_orders.order_by("pk").values_list("code", flat=True).first()
    if active is not None:
        raise DomainError(
            ErrorCode.CONTAINER_HAS_ORDER,
            CONTAINER_HAS_ORDER_MESSAGE.format(
                number=container.number,
                code=active,
            ),
        )
    plan_load = plan is not None and kind is order_rules.OrderKind.LOAD
    if not plan_load:
        # Đường thường: `mark_leaving` tự 409 khi container không nằm trong bãi.
        in_yard = True
    status = (
        order_rules.OrderStatus.PENDING_APPROVAL
        if plan_load
        else order_rules.OrderStatus.PLANNING
    )
    order = WorkOrder.objects.create(
        code=next_code(CodePrefix.L),
        kind=kind.value,
        container_id=container_id,
        status=status.value,
        origin=origin.value,
        serves_id=serves,
        vessel_plan_id=None if plan is None else plan.plan_id,
        created_by_id=actor.id if actor.kind is ActorKind.USER else None,
    )
    leaving: tuple[int, ...] = ()
    if kind in order_rules.LEAVING_KINDS and in_yard:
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
    if plan_load and (blocked := _plan_load_blocker(order, in_yard=in_yard)):
        order.blocked_reason = order_rules.blocked_to_json(blocked)
        _save(order, "blocked_reason")
    orphaned = _merge(leaving, _set_target(order, target, source, suggestion))
    extra = (
        {}
        if plan is None
        else {AUDIT_IMPORT_ID: plan.import_id, AUDIT_PLAN_CODE: plan.plan_code}
    )
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_CREATE,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        after={**_audit_state(order), **extra},
        reason="" if plan is None else plan.reason,
    )
    _suspend_orphaned(actor, order, orphaned)
    return OrderOutcome(order=_view(order), orphaned=orphaned)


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


def _apply_transition(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    actor: Actor,
    order: WorkOrder,
    to: order_rules.OrderStatus,
    *,
    action: str,
    reason: str,
    start: bool = False,
    undo: bool = False,
    extra_after: Mapping[str, object] | None = None,
) -> OrderOutcome:
    """Chuyển trạng thái đã khóa và kiểm `version`: luật chuyển (409
    `INVALID_TRANSITION` kèm câu nêu hai trạng thái), `suspended_from`, `version` + 1,
    với `start` (lõi bắt đầu, story 4.5) thì ghi `started_by` (tài khoản của `actor`)
    và `started_at`,
    áp lại `_set_target` với ô hiện có để claim khớp trạng thái mới; vào `DONE` hay
    `CANCELLED` thì gỡ đánh dấu lấy đi (`yard.clear_leaving`) và xóa lý do của lệnh;
    nhật ký; rồi tạm dừng lệnh `orphaned` với `HC_2`, và lệnh vừa kết thúc thì gỡ mọi
    mục `CASCADE` của nó ở lệnh khác. Vào `DONE`/`CANCELLED` cũng xóa `target_change`
    (story 4.8). Vào `CANCELLED` thì lệnh không còn job hiện hành (`current_job_id`
    rỗng, story 5.2 phần B): job đang chạy của nó chỉ được đánh dấu `SUPERSEDED_JOB`.
    `extra_after`: các khóa thêm vào `after` của nhật ký (vd. mã lý do khi MIS tự hủy
    lệnh cổng, story 5.4 phần A). `undo` (lõi hoàn tác, story 4.11): luật chuyển chỉ
    nhận các cặp "chỉ qua hoàn tác" (`DONE → IN_PROGRESS`).

    Lệnh không phải `RESHUFFLE` vào `CANCELLED` thì các lệnh `RESHUFFLE` phục vụ nó mà
    chưa bắt đầu cũng bị hủy (`_cancel_serving_chain`, retro Epic 5 A5): mọi đường hủy
    (hủy lệnh, đóng lượt xe, hủy kế hoạch, MIS tự hủy lệnh cổng) dọn chuỗi đảo chưa
    làm."""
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
        undo=undo,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    before = _audit_state(order)
    after_from = order_rules.suspended_from_after(current, to, suspended_from)
    order.status = to.value
    order.suspended_from = None if after_from is None else after_from.value
    order.version += 1
    fields = ["status", "suspended_from", "version"]
    if start:
        order.started_by_id = actor.id if actor.kind is ActorKind.USER else None
        order.started_at = clock.now()
        fields += ["started_by", "started_at"]
    _save(order, *fields)
    ended = to in order_rules.TERMINAL
    if ended:
        _end_suspension(order)
        _clear_target_change(order)
    if to is order_rules.OrderStatus.CANCELLED and order.current_job_id is not None:
        order.current_job_id = None
        _save(order, "current_job_id")
    source = (
        None
        if order.target_source is None
        else order_rules.TargetSource(order.target_source)
    )
    orphaned = _set_target(order, _target_slot(order), source)
    if ended:
        yard_services.clear_leaving(order.pk, order.container_id)
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after={**_audit_state(order), **(extra_after or {})},
        reason=reason,
    )
    run = _suspend_orphaned(actor, order, orphaned)
    if ended:
        _release_root(run, order.pk)
    if (
        to is order_rules.OrderStatus.CANCELLED
        and order.kind != order_rules.OrderKind.RESHUFFLE.value
    ):
        _cancel_serving_chain(actor, order, reason)
    return OrderOutcome(order=_view(order), orphaned=orphaned)


def _served_cancelled_reason(order: WorkOrder, reason: str) -> str:
    """Lý do hủy lệnh đảo khi lệnh `order` mà chuỗi phục vụ bị hủy: nêu mã lệnh, nối lý
    do gốc nếu có; quá `REASON_MAX_LENGTH` thì cắt bớt đuôi (thêm "…")."""
    text = SERVED_CANCELLED_MESSAGE.format(code=order.code)
    text = f"{text}: {reason}" if reason else f"{text}."
    limit = reason_rules.REASON_MAX_LENGTH
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _cancel_serving_chain(actor: Actor, order: WorkOrder, reason: str) -> None:
    """Lệnh `order` (không phải `RESHUFFLE`) vừa `CANCELLED`: hủy các lệnh `RESHUFFLE`
    phục vụ nó (`serves`) mà chưa bắt đầu (retro Epic 5 A5, mục hoãn), để Lái RTG không
    còn bước đảo vô ích trong hàng đợi và claim ô đích được nhả.

    Luật "hủy được" như hủy kế hoạch tàu (`order_rules.plan_cancellable`: `PLANNING`,
    `PENDING_APPROVAL`, `RELEASED`, `SUSPENDED` từ `RELEASED`); lệnh đảo đang làm (kể cả
    tạm dừng khi đang làm) và lệnh đã kết thúc giữ nguyên.

    Khóa theo mẫu lệnh biết sau (AD-28, bước 1c của `common/locks.py`): dòng lệnh
    `_lock_orders_nowait` (id tăng), rồi block và dòng Container của các lệnh sẽ hủy
    (`yard.lock_containers_blocks`), rồi đọc lại từng lệnh trước khi hủy. Các khóa này
    đến sau khóa WorkOrder, block và Container của lệnh được phục vụ, nên có thể ngược
    thứ tự id: vòng chờ (nếu có) PostgreSQL phát hiện là deadlock, `@entrypoint` chạy
    lại cả lời gọi một lần, rồi 409 `CONFLICT_RETRY`.

    Hủy từ bước sau về bước trước (id giảm): ô đích bước sau có thể chồng lên ô đích
    bước trước, hủy bước trước trước thì bước sau bị tạm dừng `HC_2` vô ích. Mỗi lệnh
    qua `_apply_transition` (cùng tác nhân, nhật ký `WORK_ORDER_CANCEL`, lý do nêu mã
    lệnh gốc và lý do gốc: `_served_cancelled_reason`), không kiểm `version` hay
    `cancel_error`."""
    ids = WorkOrder.objects.filter(
        kind=order_rules.OrderKind.RESHUFFLE.value,
        serves_id=order.pk,
    ).exclude(
        status__in=[status.value for status in order_rules.TERMINAL],
    )
    locked = _lock_orders_nowait(ids.values_list("pk", flat=True))
    doomed = sorted(
        (row.pk for row in locked.values() if _plan_cancellable(row)),
        reverse=True,
    )
    if not doomed:
        return
    yard_services.lock_containers_blocks(locked[pk].container_id for pk in doomed)
    text = _served_cancelled_reason(order, reason)
    for pk in doomed:
        # Đọc lại: hủy bước trước có thể đã đổi bước này (tạm dừng, `version`).
        current = WorkOrder.objects.get(pk=pk)
        if not _plan_cancellable(current):
            continue
        _apply_transition(
            actor,
            current,
            order_rules.OrderStatus.CANCELLED,
            action=ACTION_WORK_ORDER_CANCEL,
            reason=text,
        )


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
    chuyển trực tiếp của `operations.rules` (`direct_transition_error`; sai thì 409
    `INVALID_TRANSITION`): vào hay ra `SUSPENDED` chỉ qua `suspend_core` /
    `unsuspend_core`, vào `RELEASED` chỉ qua `release_core`, vào `IN_PROGRESS` / `DONE`
    chỉ qua `start_core` / `complete_core` (story 4.5); lệnh của kế hoạch thay thế
    đang mở (story 6.6) cũng 409 `INVALID_TRANSITION`; ghi trạng thái, `version`
    + 1, claim khớp trạng thái mới (`_set_target`), nhật ký `WORK_ORDER_STATUS` (kèm
    `reason` nếu có). `to = CANCELLED` đi qua `cancel_order_core` (bắt buộc lý do). Bị
    từ chối thì không ghi gì.
    """
    require_transaction()
    to = order_rules.OrderStatus(to)
    if to is order_rules.OrderStatus.CANCELLED:
        return cancel_order_core(actor, order_id, version, reason)
    clean = _optional_reason(reason)
    order = _lock_order(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    if error := _replacement_order_error(order):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if error := order_rules.direct_transition_error(
        order_rules.OrderStatus(order.status),
        to,
        suspended_from=(
            None
            if order.suspended_from is None
            else order_rules.OrderStatus(order.suspended_from)
        ),
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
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


def _upstream_blocker(order: WorkOrder) -> order_rules.Reason | None:
    """Bước 0 của kiểm phát hành: lệnh phía trên (cạnh phụ thuộc đang có, lệnh phục vụ,
    và lệnh giữ claim `RESERVED` ngay dưới ô đích, tức `rests_on` mà `_set_target` sẽ
    ghi; `yard.reservation_rests_on`, chỉ đọc) còn tạm dừng hay bị chặn do lan thì lệnh
    ở lại với `CASCADE{gốc}` (`_cascade_from`), để gỡ gốc sau đó gỡ luôn mục này."""
    slot = _target_slot(order)
    rests_on = (
        () if slot is None else yard_services.reservation_rests_on(order.pk, slot)
    )
    return _cascade_from(_upstream(order, rests_on), exclude={order.pk})


def _hc_blocker(order: WorkOrder) -> order_rules.Reason | None:
    """Bước 1 của kiểm phát hành: ô đích qua HC (`yard.reservation_violations`, chỉ
    kiểm, loại claim của chính lệnh; ô đã có claim khác là HC-1)."""
    slot = _target_slot(order)
    if slot is None:
        return None
    violations = yard_services.reservation_violations(
        order.pk,
        order.container_id,
        slot,
    )
    if not violations:
        return None
    first = violations[0]
    return order_rules.Reason(
        code=order_rules.hc_reason_code(first.code),
        params={"message": first.message, "slot": str(slot)},
        root=order.pk,
    )


def _held_blocker(order: WorkOrder) -> order_rules.Reason | None:
    """Bước 2: `LOAD` cần container đã vào bãi (lượt khác `IN_YARD`: `HELD` kèm
    `NOT_IN_YARD`, story 6.4) rồi đủ điều kiện xếp, `YARD_OUT` đủ điều kiện giao
    (`containers.rules.evaluate`; dòng Container đã khóa `FOR UPDATE`, mạnh hơn
    `FOR SHARE`). Loại khác không kiểm."""
    kind = order_rules.OrderKind(order.kind)
    if kind not in {order_rules.OrderKind.LOAD, order_rules.OrderKind.YARD_OUT}:
        return None
    container = containers_services.lock_container(order.container_id)
    if kind is order_rules.OrderKind.LOAD and container.stage != Stage.IN_YARD.value:
        return plan_rules.not_in_yard_reason(order.pk)
    eligibility = containers_services.container_eligibility(container)
    if kind is order_rules.OrderKind.LOAD:
        ok, reasons = eligibility.load_ok, eligibility.load_reasons
    else:
        ok, reasons = eligibility.deliver_ok, eligibility.deliver_reasons
    if ok:
        return None
    return order_rules.Reason(
        code=order_rules.ReasonCode.HELD,
        params={
            "held_reasons": [
                {"code": item.code.value, "message": item.message} for item in reasons
            ],
        },
        root=order.pk,
    )


def _chain_root(order: WorkOrder) -> int:
    """Gốc của chuỗi đảo chuyển mà lệnh thuộc về (story 5.6): lệnh được phục vụ với lệnh
    `RESHUFFLE`, còn lại chính lệnh."""
    if order.kind == order_rules.OrderKind.RESHUFFLE.value and order.serves_id:
        return order.serves_id
    return order.pk


def _blocking_above(order: WorkOrder, above: Sequence[Claim]) -> list[Claim]:
    """Các claim phía trên thật sự đè container của lệnh (story 5.6): bỏ container đang
    được một lệnh `RESHUFFLE` còn hoạt động phục vụ cùng gốc (`_chain_root`) lấy đi,
    vì thứ tự đã do `depends_on` của chuỗi bảo đảm. Container mang đánh dấu lấy đi của
    lệnh khác vẫn đè. Giữ thứ tự đầu vào. Đọc không khóa (block đã khóa)."""
    leaving = {
        claim.leaving_order_id for claim in above if claim.leaving_order_id is not None
    }
    chain: set[int] = set()
    if leaving:
        chain = set(
            WorkOrder.objects.filter(
                pk__in=leaving,
                kind=order_rules.OrderKind.RESHUFFLE.value,
                serves_id=_chain_root(order),
                status__in=[status.value for status in order_rules.ACTIVE],
            ).values_list("pk", flat=True),
        )
    return [claim for claim in above if claim.leaving_order_id not in chain]


def _buried_claims(order: WorkOrder) -> list[Claim]:
    """Claim đè container của lệnh (`yard.buried_state` trong khóa block, rồi
    `_blocking_above`), theo tier tăng; rỗng khi không bị đè hay không nằm trong bãi."""
    state = yard_services.buried_state(order.container_id)
    return [] if state is None else _blocking_above(order, state.above)


def _buried_blocker(order: WorkOrder) -> order_rules.Reason | None:
    """Bước 3: loại lấy container đi mà container còn bị đè (claim `OCCUPIED` ở tier
    trên, `_buried_claims`; container đang được chuỗi đảo chuyển của cùng gốc lấy đi
    không tính, story 5.6)."""
    if order_rules.OrderKind(order.kind) not in order_rules.LEAVING_KINDS:
        return None
    above = _buried_claims(order)
    if not above:
        return None
    return order_rules.Reason(
        code=order_rules.ReasonCode.BURIED,
        params={"above": [str(claim.slot) for claim in above]},
        root=order.pk,
    )


def _request_reshuffle(order: WorkOrder) -> JobState | None:
    """Yêu cầu chuỗi đảo chuyển cho lệnh bị chặn hay tạm dừng vì `BURIED` (hàm nội bộ;
    `release_core`, `start_core` gọi khi lệnh vừa bị đè, bước quét `sweep_held_loads`
    gọi khi lệnh vừa chuyển sang bị đè hay tới lúc thử lại: `_release_held_load`,
    `_retry_buried`, `_resume_waiting`; cùng transaction, dòng lệnh đang khóa, block đã
    khóa). Lệnh `RESHUFFLE` không yêu cầu (không bao giờ bị đè bởi chính chuỗi
    của nó).

    `current_job_id` trỏ tới một job `RESHUFFLE` chưa áp dụng thì giữ job đó (không tạo
    job trùng). Ngược lại tạo job `RESHUFFLE` chủ thể `ORDER`: `request.place` là các
    container phía trên (từ trên xuống), `request.retrieve` là container của lệnh, rồi
    ghi `current_job_id`. Không còn gì phía trên: None, không ghi gì."""
    if order.kind == order_rules.OrderKind.RESHUFFLE.value:
        return None
    if order.current_job_id is not None:
        current = optimization_services.find_job(order.current_job_id)
        if (
            current is not None
            and current.kind is JobKind.RESHUFFLE
            and current.applied_at is None
        ):
            return current
    above = sorted(_buried_claims(order), key=lambda claim: -claim.slot.tier)
    if not above:
        return None
    job = optimization_services.create_job_core(
        JobKind.RESHUFFLE,
        SubjectKind.ORDER,
        order.pk,
        [claim.container.container_id for claim in above],
        retrieve_id=order.container_id,
        # Đánh giá chuỗi lúc nộp (story 7.3 phần A) cùng luật với `_mip_chain`.
        avoid_slots=_avoided_slots(order),
    )
    order.current_job_id = job.id
    _save(order, "current_job_id")
    return job


def _release_blocker(order: WorkOrder) -> order_rules.Reason | None:
    """Mục đầu tiên không đạt của kiểm phát hành (None khi đạt): lệnh phía trên còn
    tạm dừng (`CASCADE`), rồi HC của ô đích, điều kiện, bị đè, theo thứ tự."""
    checks = (_upstream_blocker, _hc_blocker, _held_blocker, _buried_blocker)
    for check in checks:
        if (reason := check(order)) is not None:
            return reason
    return None


def _work_block_ids(orders: Iterable[WorkOrder]) -> dict[int, int | None]:
    """Block làm việc (`order_rules.work_block`) theo id lệnh: block nguồn là block của
    claim `OCCUPIED` của container (chỉ đọc cho loại làm việc ở block nguồn), block
    đích là block của ô đích; None khi lệnh không có block đó. Không khóa; số câu SQL
    không tăng theo số lệnh (trừ một câu mỗi mã block nguồn khác nhau)."""
    orders = list(orders)
    slots = yard_services.occupied_slots(
        order.container_id
        for order in orders
        if order_rules.OrderKind(order.kind) in order_rules.SOURCE_BLOCK_KINDS
    )
    block_ids = {
        code: catalog_services.find_block_id(code)
        for code in sorted({slot.block_code for slot in slots.values()})
    }
    result: dict[int, int | None] = {}
    for order in orders:
        slot = slots.get(order.container_id)
        result[order.pk] = order_rules.work_block(
            order_rules.OrderKind(order.kind),
            source=None if slot is None else block_ids[slot.block_code],
            target=order.target_block_id,
        )
    return result


def _work_block_id(order: WorkOrder) -> int | None:
    """Block làm việc của một lệnh (`_work_block_ids`)."""
    return _work_block_ids([order])[order.pk]


def _pick_rtg(order: WorkOrder) -> int | None:
    """RTG của lệnh (`order_rules.pick_rtg`) theo block làm việc (`_work_block_id`);
    RTG phụ trách và trạng thái đọc qua `catalog.share_block_rtgs` (Equipment `FOR
    SHARE`, sau khóa Container, AD-28 bước 4), nên thấy trạng thái mới khi cùng
    transaction đã ghi `catalog` (story 4.10). Lệnh `rtg_pinned` giữ nguyên RTG."""
    if order.rtg_pinned:
        return order.rtg_id
    block = _work_block_id(order)
    # `block` đã là block làm việc: đưa vào cả hai chỗ, `pick_rtg` chọn đúng chỗ theo
    # loại lệnh.
    return order_rules.pick_rtg(
        order_rules.OrderKind(order.kind),
        source=block,
        target=block,
        block_rtgs=catalog_services.share_block_rtgs([] if block is None else [block]),
        current=order.rtg_id,
        pinned=order.rtg_pinned,
    )


def release_core(actor: Actor, order_id: int, version: int) -> OrderOutcome:
    """Phát hành một lệnh `PLANNING`/`PENDING_APPROVAL` (hàm lõi; story sau gọi).

    Thứ tự:
    1. khóa như `transition_core` (WorkOrder, block, Container); không có lệnh: 404;
       `version` cũ: 409 `STALE_VERSION`; lệnh của kế hoạch thay thế đang mở (story
       6.6) hay không ở `PLANNING`/`PENDING_APPROVAL`: 409 `INVALID_TRANSITION`; loại
       cần ô đích trong bãi (mọi loại trừ `LOAD`,
       `YARD_OUT`) mà chưa có ô đích: 422 `VALIDATION_ERROR` ở `target`; lệnh `LOAD`
       của container `IN_YARD` chưa gắn vào claim nguồn thì gắn trước
       (`_attach_load`: `yard.mark_leaving`, lệnh mất chỗ tựa bị tạm dừng `HC_2`),
       dù lệnh có được phát hành hay không;
    2. kiểm theo thứ tự, mục đầu tiên không đạt thành `blocked_reason`
       (`_release_blocker`): lệnh phía trên còn tạm dừng (`CASCADE{gốc}`), HC của ô
       đích (ô đã có claim khác: `HC_1`), điều kiện (`HELD` kèm `held_reasons`), bị đè
       (`BURIED`);
    3. không đạt: lệnh ở lại trạng thái cũ, lưu `blocked_reason`, `version` + 1, nhật
       ký `WORK_ORDER_BLOCK`; trả `released = False`, không ném lỗi. Bị chặn vì
       `BURIED` thì yêu cầu chuỗi đảo chuyển (`_request_reshuffle`, story 5.6: job
       `RESHUFFLE`, `current_job_id`);
    4. đạt: xóa `blocked_reason`, chọn RTG (`_pick_rtg`), `RELEASED`, `version` + 1,
       `_set_target` giữ claim `RESERVED`, nhật ký `WORK_ORDER_RELEASE`; lệnh mất chỗ
       tựa bị tạm dừng với `HC_2`; trả `released = True`.
    """
    require_transaction()
    order = _lock_order(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    if error := _replacement_order_error(order):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if error := order_rules.release_error(order_rules.OrderStatus(order.status)):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if (
        order_rules.OrderKind(order.kind) in order_rules.NEEDS_TARGET
        and order.target_block_id is None
    ):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={TARGET_FIELD: [TARGET_MISSING]},
        )
    if order.kind == order_rules.OrderKind.LOAD.value:
        _attach_load(actor, order)
    before = _audit_state(order)
    blocked = _release_blocker(order)
    if blocked is not None:
        order.blocked_reason = order_rules.blocked_to_json(blocked)
        order.version += 1
        _save(order, "blocked_reason", "version")
        audit_services.record(
            actor,
            action=ACTION_WORK_ORDER_BLOCK,
            object_type=AUDIT_OBJECT_WORK_ORDER,
            object_id=order.pk,
            object_code=order.code,
            before=before,
            after=_audit_state(order),
        )
        if blocked.code is order_rules.ReasonCode.BURIED:
            _request_reshuffle(order)
        return OrderOutcome(order=_view(order), released=False)
    order.blocked_reason = {}
    order.rtg_id = _pick_rtg(order)
    order.status = order_rules.OrderStatus.RELEASED.value
    order.version += 1
    _save(order, "status", "blocked_reason", "rtg", "version")
    source = (
        None
        if order.target_source is None
        else order_rules.TargetSource(order.target_source)
    )
    orphaned = _set_target(order, _target_slot(order), source)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_RELEASE,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
    )
    _suspend_orphaned(actor, order, orphaned)
    return OrderOutcome(order=_view(order), orphaned=orphaned, released=True)


@entrypoint
def release_order(actor: Actor, order_id: int, version: int) -> OrderOutcome:
    """Vỏ `@entrypoint` của `release_core`."""
    return release_core(actor, order_id, version)


# ---------------------------------------------------------------------------
# Lệnh xếp tàu bị giữ tự phát hành (FR-12, AD-9, AD-28; story 6.5 phần A), cả lệnh
# `YARD_OUT` bị giữ (retro Epic 5 F3(a)).
# ---------------------------------------------------------------------------


# SQLSTATE serialization_failure: cùng nhóm "thử lại được" với deadlock và khóa bận.
SERIALIZATION_FAILURE = "40001"
# Lỗi CSDL mà `release_held_loads(best_effort=True)` cuộn savepoint của một lệnh rồi bỏ
# qua lệnh đó (lần quét sau làm): các SQLSTATE `@entrypoint` thử lại, cộng
# serialization_failure.
SKIPPABLE_SQLSTATES = RETRYABLE_SQLSTATES | {SERIALIZATION_FAILURE}

# Loại lệnh lấy container đi mà lệnh bị giữ (`HELD`) tự phát hành khi hết vướng: `LOAD`
# (story 6.5 phần A) và `YARD_OUT` (xe lấy hàng hay Điều độ tạo; retro Epic 5 F3(a)).
# Phần riêng của `LOAD` (gắn claim nguồn, kế hoạch tàu, `NOT_IN_YARD`) chỉ cho `LOAD`.
HELD_RELEASE_KINDS: tuple[str, ...] = (
    order_rules.OrderKind.LOAD.value,
    order_rules.OrderKind.YARD_OUT.value,
)
# Loại lệnh mà bước quét tự thử lại khi bị đè (`BURIED`): thêm lệnh dời (`TRANSFER`),
# chỉ phần bị đè. Bước đảo (`RESHUFFLE`) bị đè thì để Điều độ xử lý (người dùng chốt
# 17/12/2026).
BURIED_RETRY_KINDS: tuple[str, ...] = (
    *HELD_RELEASE_KINDS,
    order_rules.OrderKind.TRANSFER.value,
)


# Lý do tạm dừng tự gỡ khi hết vướng (`_resume_waiting`, retro Epic 6 B4).
AUTO_RESUME_CODES: tuple[order_rules.ReasonCode, ...] = (
    order_rules.ReasonCode.HELD,
    order_rules.ReasonCode.BURIED,
)


def _suspended_for(*codes: order_rules.ReasonCode) -> Q:
    """Điều kiện: lệnh `SUSPENDED` có mục mang một trong các mã `codes`."""
    reasons = Q()
    for code in codes:
        reasons |= Q(suspend_reasons__contains=[{"code": code.value}])
    return Q(status=order_rules.OrderStatus.SUSPENDED.value) & reasons


def _waiting_orders() -> QuerySet[WorkOrder]:
    """Lệnh mà `release_held_loads` xét: `LOAD`/`YARD_OUT` chưa phát hành
    (`PLANNING`/`PENDING_APPROVAL`) hoặc `SUSPENDED` vì bị giữ hay bị đè, và `TRANSFER`
    đang bị đè (`_buried_orders`); trừ dòng của kế hoạch thay thế đang mở (story 6.6:
    chưa gắn claim nguồn tới lúc duyệt; lệnh `YARD_OUT`, `TRANSFER` không thuộc kế hoạch
    nên không bị lọc)."""
    return WorkOrder.objects.filter(
        Q(kind__in=HELD_RELEASE_KINDS)
        & (
            Q(status__in=[status.value for status in order_rules.UNRELEASED])
            | _suspended_for(*AUTO_RESUME_CODES)
        )
        | Q(kind__in=BURIED_RETRY_KINDS) & _buried_orders(),
    ).filter(_outside_open_replacements())


def _buried_orders() -> Q:
    """Điều kiện: lệnh đang mang `BURIED` (`_buried_reason` viết thành bộ lọc)."""
    buried = order_rules.ReasonCode.BURIED
    return Q(
        status__in=[status.value for status in order_rules.UNRELEASED],
        blocked_reason__code=buried.value,
    ) | _suspended_for(buried)


def _buried_reason(order: WorkOrder) -> order_rules.Reason | None:
    """Mục `BURIED` mà lệnh đang mang: `blocked_reason` (lệnh chưa phát hành) hoặc trong
    `suspend_reasons` (lệnh `SUSPENDED`); None khi không có."""
    buried = order_rules.ReasonCode.BURIED
    status = order_rules.OrderStatus(order.status)
    if status in order_rules.UNRELEASED:
        blocked = order_rules.blocked_from_json(order.blocked_reason)
        return blocked if blocked is not None and blocked.code is buried else None
    if status is order_rules.OrderStatus.SUSPENDED:
        reasons = order_rules.reasons_from_json(order.suspend_reasons)
        return next((reason for reason in reasons if reason.code is buried), None)
    return None


def _buried_retry_due(
    order: WorkOrder,
    applied: ReshuffleOutcome | None,
    state: yard_services.BuriedState,
) -> bool:
    """Lệnh đang `BURIED` (loại thuộc `BURIED_RETRY_KINDS`; chưa phát hành, hay
    `SUSPENDED`) có nên thử lại không (retro Epic 6 B3, B4), khi chồng của nó nay là
    `state`. `applied`: lần áp dụng job `RESHUFFLE` hiện hành của lệnh, None khi không
    có job hay job chưa áp dụng.

    - Job hiện hành chưa áp dụng: không, kết quả của job lo.
    - Không còn gì đè (`_blocking_above`): có, vd. container phía trên vừa xếp xong. Trừ
      lệnh `YARD_OUT` không có job: loại này không có ô đích nên không mất job khi đang
      chờ; chưa từng xin chuỗi thì chờ người phát hành.
    - Một container phía trên còn lệnh, hay phía trên còn ô phải chờ
      (`_reserved_above_code`): không, chuỗi đảo chưa tạo được, dù đã chờ bao lâu.
    - Không có job hiện hành (vd. đổi ô đích lúc đang chờ, `_set_target`): có, không ai
      khác xin chuỗi cho lệnh.
    - Lần trước ra `ABOVE_HAS_ORDER`, hoặc tập ô đè nay khác tập ghi ở lý do `BURIED`:
      có.
    - Còn lại là lần trước không ra chuỗi (`NO_FEASIBLE_SLOT`; bỏ cuộc vì áp dụng lỗi:
      `APPLY_FAILED`, hay `SUPERSEDED_JOB` khi lệnh không ở `PLANNING`, vd. `SUSPENDED`,
      xem `give_up_job_core`) mà chồng không đổi: có khi lần áp dụng đó đã qua ít nhất
      `MIS_BURIED_RETRY_SECONDS` (bãi có thể đã có ô trống)."""
    reason = _buried_reason(order)
    if reason is None or (applied is None and order.current_job_id is not None):
        return False
    blocking = _blocking_above(order, state.above)
    if not blocking:
        return applied is not None or order.kind != order_rules.OrderKind.YARD_OUT.value
    if (
        _above_order_code(blocking) is not None
        or _reserved_above_code(order, state) is not None
    ):
        return False
    return (
        applied is None
        or applied.outcome == ApplyOutcome.ABOVE_HAS_ORDER.value
        or _stack_changed(reason, blocking)
        or applied.age >= timedelta(seconds=settings.MIS_BURIED_RETRY_SECONDS)
    )


def _stack_changed(reason: order_rules.Reason, blocking: Sequence[Claim]) -> bool:
    """Tập ô đang đè lệnh khác tập ghi ở lý do `BURIED` của nó."""
    return {str(claim.slot) for claim in blocking} != set(
        reason.params.get("above", ()),
    )


def _buried_applied(order: WorkOrder) -> ReshuffleOutcome | None:
    """Lần áp dụng job `RESHUFFLE` hiện hành của lệnh (`_buried_retry_due`); None khi
    không có job hay job chưa áp dụng. Đọc không khóa: mọi lần áp dụng đều khóa dòng
    lệnh trước, nên kết quả đã đứng yên khi bên gọi giữ khóa dòng lệnh."""
    job_id = order.current_job_id
    if job_id is None:
        return None
    return optimization_services.reshuffle_outcomes([job_id]).get(job_id)


def _retry_buried(order: WorkOrder) -> bool:
    """Thử lại lệnh `BURIED` chưa phát hành (dòng lệnh, block, Container đã khóa) khi
    `_buried_retry_due` và kế hoạch cho phát hành. Trả True khi vừa phát hành.

    Chồng không đổi và bị đè vẫn là lý do chặn đầu tiên (ô đích và điều kiện của
    container vẫn đạt: `_hc_blocker`, `_held_blocker`): chỉ yêu cầu chuỗi đảo mới
    (`_request_reshuffle`), không tăng `version`, không nhật ký `WORK_ORDER_BLOCK`, để
    màn Điều độ đang mở không bị 409. Còn lại qua `release_core(SYSTEM)`: phát hành, hay
    ghi lý do mới (chồng đã đổi thì yêu cầu chuỗi đảo mới; ô đích bị chiếm hay container
    bị giữ thì không, để không đảo vô ích). Bước đảo phục vụ lệnh đang tạm dừng
    (`_upstream_blocker`) thì chờ lần quét sau: ghi `CASCADE` đè lên `BURIED` thì gỡ
    xong lệnh mất lý do giữ chỗ trong hàng chờ."""
    reason = _buried_reason(order)
    if reason is None or not _plan_allows_release(order):
        return False
    state = yard_services.buried_state(order.container_id)
    if (
        state is None
        or not _buried_retry_due(order, _buried_applied(order), state)
        or _upstream_blocker(order) is not None
    ):
        return False
    blocking = _blocking_above(order, state.above)
    if (
        blocking
        and not _stack_changed(reason, blocking)
        and _hc_blocker(order) is None
        and _held_blocker(order) is None
    ):
        _request_reshuffle(order)
        return False
    return release_core(SYSTEM, order.pk, order.version).released


def _resume_waiting(order: WorkOrder) -> None:
    """Lệnh đã phát hành rồi `SUSPENDED` vì container bị giữ hay bị đè (dòng lệnh,
    block, Container đã khóa): gỡ lý do đã hết để lệnh chạy tiếp (retro Epic 6 B4).

    - `HELD` (chỉ `HELD_RELEASE_KINDS`; `HELD` của lệnh `TRANSFER` không tự gỡ) mà
      container đủ điều kiện trở lại (`_held_blocker`): gỡ; còn bị giữ mà lý do đã khác
      thì ghi lý do mới, để màn hình nêu đúng điều còn vướng.
    - `BURIED` mà `_buried_retry_due`: không còn gì đè thì gỡ; còn bị đè thì yêu cầu
      chuỗi đảo chuyển mới (`_request_reshuffle`), chồng đã đổi thì ghi chồng mới vào lý
      do trước (không đổi thì không ghi gì vào lệnh ngoài job hiện hành), trừ khi lệnh
      phía trên còn tạm dừng (`_upstream_blocker`: chờ lần quét sau).
    Lệnh còn lý do khác thì vẫn `SUSPENDED` (`unsuspend_core`)."""
    held = next(
        (
            reason
            for reason in order_rules.reasons_from_json(order.suspend_reasons)
            if reason.code is order_rules.ReasonCode.HELD
        ),
        None,
    )
    if held is not None and order.kind in HELD_RELEASE_KINDS:
        blocked = _held_blocker(order)
        if blocked is None:
            unsuspend_core(order.pk, held.code, held.root or order.pk)
            # `unsuspend_core` ghi trên object khác.
            order.refresh_from_db()
        else:
            _update_reason_params(order, held.code, blocked.params)
    buried = _buried_reason(order)
    state = yard_services.buried_state(order.container_id)
    if (
        buried is None
        or state is None
        or not _buried_retry_due(order, _buried_applied(order), state)
    ):
        return
    blocking = _blocking_above(order, state.above)
    if not blocking:
        unsuspend_core(order.pk, buried.code, buried.root or order.pk)
    elif _upstream_blocker(order) is None:
        above = [str(claim.slot) for claim in blocking]
        _update_reason_params(order, buried.code, {"above": above})
        _request_reshuffle(order)


def _update_reason_params(
    order: WorkOrder,
    code: order_rules.ReasonCode,
    params: Mapping[str, Any],
) -> None:
    """Ghi `params` mới vào mục `code` của lệnh `SUSPENDED` (dòng đã khóa), như
    `release_core` ghi lại `blocked_reason`: lý do giữ đang có hiệu lực, hay các ô đang
    đè (lần quét sau so với đúng chồng mà chuỗi đảo vừa được yêu cầu). Không đổi thì
    không ghi gì."""
    current = order_rules.reasons_from_json(order.suspend_reasons)
    reasons = tuple(
        replace(reason, params=dict(params)) if reason.code is code else reason
        for reason in current
    )
    if order_rules.reasons_to_json(reasons) == order_rules.reasons_to_json(current):
        return
    before = _audit_state(order)
    _set_reasons(order, reasons)
    _Suspension(SYSTEM, [order]).write(order, before, ACTION_WORK_ORDER_SUSPEND)


def _is_held_load_candidate(order: WorkOrder) -> bool:
    """Ứng viên phát hành của `release_held_loads`: lệnh `LOAD` hay `YARD_OUT` chưa
    phát hành (`PLANNING`/`PENDING_APPROVAL`) mà `blocked_reason` mã `HELD`, hoặc lý do
    rỗng mà lệnh thuộc kế hoạch `APPROVED` (đã duyệt, vd. vừa được gỡ `CASCADE`; retro
    Epic 6 B4). Lệnh ngoài kế hoạch có lý do rỗng không phải ứng viên (chờ người phát
    hành, vd. Điều độ tạo tay); mã khác (HC, `CASCADE`, `BURIED`) cũng không."""
    if order.kind not in HELD_RELEASE_KINDS:
        return False
    if order_rules.OrderStatus(order.status) not in order_rules.UNRELEASED:
        return False
    blocked = order_rules.blocked_from_json(order.blocked_reason)
    if blocked is None:
        return order.vessel_plan_id is not None and _plan_allows_release(order)
    return blocked.code is order_rules.ReasonCode.HELD


def _plan_allows_release(order: WorkOrder) -> bool:
    """Lệnh tự phát hành được theo kế hoạch: không thuộc kế hoạch nào, hoặc kế hoạch đã
    `APPROVED`. Chỉ đọc `status` của VesselPlan, không khóa."""
    if order.vessel_plan_id is None:
        return True
    return VesselPlan.objects.filter(
        pk=order.vessel_plan_id,
        status=plan_rules.PlanStatus.APPROVED.value,
    ).exists()


def _attach_load(actor: Actor, order: WorkOrder) -> None:
    """Gắn lệnh `LOAD` (dòng đã khóa) vào claim nguồn: container `IN_YARD` mà claim
    `OCCUPIED` chưa mang dấu rời của lệnh thì `yard.mark_leaving` (claim đã do lệnh
    khác đánh dấu: 409 `CONTAINER_HAS_ORDER`), lệnh giữ chỗ phía trên mất chỗ tựa bị
    tạm dừng `HC_2`. Container chưa vào bãi, hay đã gắn: không làm gì. Bên gọi đã khóa
    block của claim và dòng Container."""
    container_id = order.container_id
    if containers_services.lock_container(container_id).stage != Stage.IN_YARD.value:
        return
    if yard_services.leaving_order_of(container_id) == order.pk:
        return
    leaving = yard_services.mark_leaving(order.pk, container_id)
    _suspend_orphaned(actor, order, leaving)


def _advance_waiting(order_id: int) -> bool:
    """Một lệnh của `release_held_loads` (đang trong savepoint của bên gọi): khóa dòng
    lệnh rồi `_resume_waiting` khi đã tạm dừng, `_release_held_load` khi chưa phát hành.
    Trả True khi lệnh vừa được phát hành (chạy tiếp thì False)."""
    order = _lock_orders_nowait([order_id]).get(order_id)
    if order is None or order.kind not in BURIED_RETRY_KINDS:
        return False
    if order.status == order_rules.OrderStatus.SUSPENDED.value:
        _resume_waiting(order)
        return False
    unreleased = order_rules.OrderStatus(order.status) in order_rules.UNRELEASED
    return unreleased and _release_held_load(order)


def _release_held_load(order: WorkOrder) -> bool:
    """Lệnh chưa phát hành của `_advance_waiting` (dòng đã khóa). Trả True khi lệnh vừa
    được phát hành. Lệnh `TRANSFER` không bao giờ là ứng viên `HELD`
    (`_is_held_load_candidate`), chỉ qua `_retry_buried`.

    Lệnh đang `HELD` mà lý do tính được là `CASCADE` (bước đảo phục vụ nó đang tạm dừng)
    thì không ghi gì, giữ `HELD` để lần quét sau thử lại: lý do lan từ lệnh khác không
    ghi đè lý do giữ của chính lệnh (gỡ `CASCADE` chỉ xóa `blocked_reason`, không phát
    hành lệnh, nên ghi đè là lệnh kẹt)."""
    if order.kind == order_rules.OrderKind.LOAD.value:
        _attach_load(SYSTEM, order)
    if not _is_held_load_candidate(order):
        return _retry_buried(order)
    blocked = _release_blocker(order)
    allowed = _plan_allows_release(order)
    if blocked is None and allowed:
        return release_core(SYSTEM, order.pk, order.version).released
    if (
        order.blocked_reason
        and blocked is not None
        and blocked.code is order_rules.ReasonCode.CASCADE
    ):
        return False
    wanted = order_rules.blocked_to_json(blocked)
    if wanted == dict(order.blocked_reason or {}):
        return False
    before = _audit_state(order)
    order.blocked_reason = wanted
    order.version += 1
    _save(order, "blocked_reason", "version")
    audit_services.record(
        SYSTEM,
        action=ACTION_WORK_ORDER_UNBLOCK
        if blocked is None
        else ACTION_WORK_ORDER_BLOCK,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
    )
    if (
        blocked is not None
        and blocked.code is order_rules.ReasonCode.BURIED
        and allowed
    ):
        _request_reshuffle(order)
    return False


def release_held_loads(
    container_id: int,
    *,
    best_effort: bool,
    transfers: Collection[int] = (),
) -> tuple[int, ...]:
    """Lệnh `LOAD` chưa phát hành của lượt `container_id` gắn vào claim nguồn, lệnh
    `LOAD` và `YARD_OUT` bị giữ tự phát hành, hay chạy tiếp khi đã tạm dừng, khi hết
    vướng (hàm lõi; `on_facts_changed`, `complete_core` khi container vừa vào bãi, quét
    định kỳ `sweep_held_loads`). Bên gọi đã khóa block của claim và dòng
    Container. Trả id các lệnh vừa phát hành. Tên giữ từ story 6.5; `YARD_OUT` thêm
    ở retro Epic 5 F3(a) (xe lấy hàng chờ chuỗi đảo mà container bị giữ rồi đủ điều
    kiện giao trở lại).

    `transfers`: id các lệnh `TRANSFER` bị đè được xét cùng; bên gọi đã khóa dòng lệnh
    và block ô đích của chúng trước dòng Container (phát hành lệnh dời giữ ô đích, có
    thể ở block khác; AD-28). Chỉ bước quét truyền: đổi dữ kiện hay container vừa vào
    bãi không làm lệnh dời hết bị đè.

    Từng lệnh của lượt (`_waiting_orders`), theo id tăng, mỗi lệnh một savepoint:
    1. khóa dòng lệnh `FOR UPDATE NOWAIT` (`_lock_orders_nowait`: bên gọi đã giữ
       block và Container, lệnh có id chỉ biết sau khi kiểm; AD-28 bước 1c), đọc lại.
       Lệnh `SUSPENDED` vì bị giữ hay bị đè: `_resume_waiting` (retro Epic 6 B4), không
       qua các bước sau, không tính vào kết quả trả về;
    2. chỉ lệnh `LOAD`: gắn vào claim nguồn, với mọi lý do bị chặn (`_attach_load`):
       container `IN_YARD` mà claim chưa mang dấu rời của lệnh này thì
       `yard.mark_leaving`, lệnh giữ chỗ phía trên mất chỗ tựa bị tạm dừng `HC_2`
       (`YARD_OUT` đã đánh dấu rời lúc tạo);
    3. chỉ lệnh mang `blocked_reason` mã `HELD`, hoặc lý do rỗng mà thuộc kế hoạch
       `APPROVED`, đi tiếp (lý do rỗng ngoài kế hoạch: lệnh chờ người phát hành). Lệnh
       `BURIED` mà chồng phía trên đã đổi sau lần đảo chuyển trước thì phát hành lại,
       chồng không đổi mà tới lúc thử lại (`MIS_BURIED_RETRY_SECONDS`) hay mất job hiện
       hành thì xin chuỗi đảo mới (`_retry_buried`, retro Epic 6 B3: xếp cả chồng thì
       lần lượt từ trên xuống; việc này chờ lần quét kế, tối đa
       `MIS_HELD_RELEASE_SWEEP_SECONDS` sau khi container phía trên rời đi). Kiểm phát
       hành chỉ đọc
       (`_release_blocker`: `LOAD` cần đủ điều kiện xếp, `YARD_OUT` đủ điều kiện giao).
       Đạt, và lệnh không thuộc kế hoạch hoặc kế hoạch `APPROVED` (không khóa
       VesselPlan; `YARD_OUT` không thuộc kế hoạch): `release_core(SYSTEM)` (RTG theo
       block nguồn, nhật ký `WORK_ORDER_RELEASE`);
    4. không phát hành mà lý do tính được khác `blocked_reason` đang lưu: ghi lý do
       mới, `version` + 1, nhật ký `WORK_ORDER_BLOCK` (`WORK_ORDER_UNBLOCK` khi lý do
       mới rỗng: hết vướng nhưng kế hoạch chưa duyệt), tác nhân SYSTEM. Lý do mới là
       `BURIED` và kế hoạch cho phát hành thì yêu cầu chuỗi đảo chuyển như
       `release_core`. Lý do không đổi thì không ghi gì: quét lặp lại không sinh nhật
       ký, không tăng `version`. Lý do mới là `CASCADE` (bước đảo phục vụ nó đang tạm
       dừng) mà lệnh đang `HELD`: không ghi, giữ `HELD` để lần quét sau thử lại.
    `best_effort`: `DomainError`, hay lỗi CSDL thử lại được (khóa bận 55P03, deadlock
    40P01, serialization 40001) thì cuộn savepoint của lệnh đó, ghi log mức info (mã
    lệnh, mã lỗi) và đi tiếp (lần quét sau làm); không thì lỗi đi lên bên gọi."""
    require_transaction()
    released: list[int] = []
    waiting = _waiting_orders().filter(
        Q(kind__in=HELD_RELEASE_KINDS) | Q(pk__in=transfers),
        container_id=container_id,
    )
    for order in waiting.order_by("pk"):
        try:
            with transaction.atomic():
                if _advance_waiting(order.pk):
                    released.append(order.pk)
        except DomainError as error:
            if not best_effort:
                raise
            logger.info(
                "Bỏ qua lệnh bị giữ %s (lỗi %s), để lần quét sau.",
                order.code,
                error.code,
            )
        except DatabaseError as error:
            state = sqlstate(error)
            if not best_effort or state not in SKIPPABLE_SQLSTATES:
                raise
            logger.info(
                "Bỏ qua lệnh bị giữ %s (SQLSTATE %s), để lần quét sau.",
                order.code,
                state,
            )
    return tuple(released)


def _buried_retry_container_ids() -> set[int]:
    """Lượt có lệnh đang `BURIED` (`BURIED_RETRY_KINDS`) nên thử lại
    (`_buried_retry_due`): chưa phát hành mà kế hoạch cho phát hành, hoặc `SUSPENDED`.
    Chỉ đọc, không khóa: lệnh, job, rồi chồng của các container trong một lần đọc
    bãi."""
    orders = list(
        WorkOrder.objects.filter(
            _buried_orders(),
            Q(status=order_rules.OrderStatus.SUSPENDED.value)
            | Q(vessel_plan_id__isnull=True)
            | Q(vessel_plan__status=plan_rules.PlanStatus.APPROVED.value),
            kind__in=BURIED_RETRY_KINDS,
        ),
    )
    applied = optimization_services.reshuffle_outcomes(
        order.current_job_id for order in orders if order.current_job_id is not None
    )
    # Bỏ lệnh có job chưa áp dụng trước khi đọc bãi; lệnh mất job thì vẫn xét.
    orders = [
        order
        for order in orders
        if order.current_job_id is None or order.current_job_id in applied
    ]
    states = yard_services.buried_states_now(order.container_id for order in orders)
    return {
        order.container_id
        for order in orders
        if (state := states.get(order.container_id)) is not None
        and _buried_retry_due(order, applied.get(order.current_job_id or 0), state)
    }


def held_load_container_ids() -> list[int]:
    """Lượt cần quét định kỳ (`sweep_held_loads`; chỉ đọc, không khóa): lượt có lệnh bị
    đè nên phát hành lại đứng trước (chỉ bước quét lo chúng, nên không để lệnh bị giữ
    lâu chiếm hết lô), rồi các lượt khác, mỗi nhóm id tăng. Một lượt có mặt khi có
    lệnh `LOAD` hay `YARD_OUT` chưa phát hành mà
    - (chỉ `LOAD`) container đang nằm trong bãi (claim `OCCUPIED`) mà claim chưa mang
      dấu rời của lệnh (cần gắn vào claim nguồn), hoặc
    - lệnh mang `HELD` và không thuộc kế hoạch (mọi lệnh `YARD_OUT`) hoặc kế hoạch
      `APPROVED`, hoặc
    - lệnh thuộc kế hoạch `APPROVED` mà lý do rỗng (vd. vừa được gỡ `CASCADE`), hoặc
    - lệnh `LOAD` mang `HELD` kèm `NOT_IN_YARD` mà container nay đã nằm trong bãi, hoặc
    - lệnh `BURIED` (không thuộc kế hoạch hoặc kế hoạch `APPROVED`) mà chồng phía trên
      đã đổi sau lần đảo chuyển trước, hay tới lúc thử lại (`_buried_retry_due`; retro
      Epic 6 B3);
    hoặc khi lượt có lệnh đã `SUSPENDED` vì `HELD`, hay vì `BURIED` mà
    `_buried_retry_due` (retro Epic 6 B4). Lệnh `TRANSFER` chỉ tính phần `BURIED`.
    Dòng của kế hoạch thay thế đang mở không tính (story 6.6)."""
    rows = list(
        WorkOrder.objects.filter(
            kind__in=HELD_RELEASE_KINDS,
            status__in=[status.value for status in order_rules.UNRELEASED],
        )
        .filter(_outside_open_replacements())
        .values_list(
            "pk",
            "kind",
            "container_id",
            "vessel_plan_id",
            "vessel_plan__status",
            "blocked_reason",
        ),
    )
    leaving = yard_services.leaving_orders({row[2] for row in rows})
    buried = _buried_retry_container_ids()
    wanted: set[int] = set()
    for order_id, kind, container_id, plan_id, plan_status, blocked_json in rows:
        in_yard = container_id in leaving
        if (
            kind == order_rules.OrderKind.LOAD.value
            and in_yard
            and leaving[container_id] != order_id
        ):
            wanted.add(container_id)
            continue
        blocked = order_rules.blocked_from_json(blocked_json)
        approved = plan_status == plan_rules.PlanStatus.APPROVED.value
        if blocked is None:
            due = approved
        else:
            due = blocked.code is order_rules.ReasonCode.HELD and (
                plan_id is None
                or approved
                or (plan_rules.is_not_in_yard(blocked) and in_yard)
            )
        if due:
            wanted.add(container_id)
    wanted |= set(
        _waiting_orders()
        .filter(
            _suspended_for(order_rules.ReasonCode.HELD),
            kind__in=HELD_RELEASE_KINDS,
        )
        .values_list("container_id", flat=True),
    )
    return [*sorted(buried), *sorted(wanted - buried)]


@entrypoint
def release_held_loads_of(container_id: int) -> tuple[int, ...]:
    """Một lượt của bước quét (`sweep_held_loads`), transaction riêng: khóa các lệnh
    của lượt mà `release_held_loads` xét (`_waiting_orders`; `FOR UPDATE SKIP LOCKED`,
    id tăng; không khóa được lệnh nào thì để lượt quét sau), rồi block của claim và của
    ô đích các lệnh `TRANSFER` vừa khóa, rồi dòng Container
    (`yard.lock_container_claim_blocks`, thứ tự AD-28), rồi
    `release_held_loads(..., best_effort=True)`. Trả id các lệnh vừa phát hành."""
    locked = list(
        _waiting_orders()
        .select_for_update(skip_locked=True)
        .filter(container_id=container_id)
        .order_by("pk"),
    )
    if not locked:
        return ()
    transfers = [order for order in locked if order.kind not in HELD_RELEASE_KINDS]
    targets = [slot for order in transfers if (slot := _target_slot(order)) is not None]
    yard_services.lock_container_claim_blocks(container_id, targets)
    return release_held_loads(
        container_id,
        best_effort=True,
        transfers=[order.pk for order in transfers],
    )


# Tên bước quét của `sweep_held_loads` trong `worker-realtime` (`register_sweep`).
HELD_LOADS_SWEEP = "held-loads"


def sweep_held_loads() -> int:
    """Bước quét định kỳ của `worker-realtime` (đăng ký ở `operations/apps.py`): tối đa
    `MIS_HELD_RELEASE_SWEEP_BATCH` lượt đầu (id tăng) của `held_load_container_ids`,
    mỗi lượt một transaction (`release_held_loads_of`). Lượt bị từ chối (`DomainError`,
    vd. 409 `CONFLICT_RETRY` khi khóa bận) ghi log mức info; lỗi khác ghi
    `logger.exception` kèm id lượt; cả hai đi tiếp tới lượt sau. Trả số lệnh vừa phát
    hành (để ghi log)."""
    released = 0
    batch = held_load_container_ids()[: settings.MIS_HELD_RELEASE_SWEEP_BATCH]
    for container_id in batch:
        try:
            released += len(release_held_loads_of(container_id))
        except DomainError as error:
            logger.info(
                "Quét lệnh bị giữ: bỏ qua lượt %s (lỗi %s), để lần quét sau.",
                container_id,
                error.code,
            )
        except Exception:
            logger.exception(
                "Quét lệnh bị giữ: lượt %s lỗi, đi tiếp lượt sau.",
                container_id,
            )
    return released


def cancel_order_core(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
    *,
    cleanup: bool = False,
) -> OrderOutcome:
    """Hủy lệnh, bắt buộc lý do (hàm lõi; story 4.8 gọi).

    Thứ tự: lý do qua `clean_reason` (thiếu: 422 `REASON_REQUIRED`), trước mọi khóa;
    khóa như `transition_core`; `version` cũ thì 409 `STALE_VERSION`; lệnh đã `DONE`
    hay `CANCELLED` thì 409 `INVALID_TRANSITION`; lệnh `origin=GATE` của xe đã vào cổng
    (`gated_in_at` có giá trị) cũng 409 `INVALID_TRANSITION`
    (`order_rules.cancel_error`, retro Epic 5 A2), trừ khi `cleanup` (chỉ lệnh dọn dữ
    liệu e2e truyền); `CANCELLED`, xóa lý do của lệnh, nhả claim `RESERVED`
    (`_set_target`), gỡ đánh dấu lấy đi (`yard.clear_leaving`), nhật ký
    `WORK_ORDER_CANCEL` kèm lý do; lệnh phụ thuộc (Epic 4 chỉ có cạnh `STACK`: chính
    là `orphaned`) bị tạm dừng với `HC_2`; mục `CASCADE` của lệnh ở lệnh khác được gỡ.
    Bị từ chối thì không ghi gì.
    """
    require_transaction()
    clean = common_services.clean_reason(reason)
    order = _lock_order(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    if not cleanup and (
        error := order_rules.cancel_error(
            order_rules.OrderStatus(order.status),
            origin=order_rules.OrderOrigin(order.origin),
            gated_in=order.gated_in_at is not None,
        )
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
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


# ---------------------------------------------------------------------------
# Dời container (`TRANSFER`) bằng bộ chọn ô (FR-10, FR-11, NFR-05; story 4.3 phần A):
# đánh giá ô (chỉ đọc, `yard.evaluate_slots`), tạo và phát hành lệnh trong một
# transaction. Đọc lệnh cho mặt cắt D2 (`reporting`).
# ---------------------------------------------------------------------------

SLOT_FIELD = "slot"
# Mã và câu của ô tựa lên claim giữ chỗ của một lệnh đang tạm dừng (hoặc bị chặn do
# lan) trong `violations` của bộ chọn ô; lúc ghi, ô đó cho 409 `ORDER_BLOCKED`.
PAUSED_BELOW_CODE = "ORDER_BLOCKED"
# `{code}`: lệnh gốc đang tạm dừng (`_cascade_root`, cùng mã với 409 lúc ghi); lệnh giữ
# ô phía dưới là chính nó, hoặc một lệnh bị chặn do lan từ nó.
PAUSED_BELOW_MESSAGE = "Ô này phụ thuộc lệnh {code} đang tạm dừng."
TRANSFER_CASCADE_MESSAGE = (
    "Ô {slot} phụ thuộc lệnh {code} đang tạm dừng, lệnh chưa phát hành được. Chọn ô "
    "khác."
)
TRANSFER_NOT_RELEASED = "Lệnh dời container chưa phát hành được."
_HC_REASONS = frozenset(
    code for code in order_rules.ReasonCode if code.value.startswith("HC_")
)


@dataclass(frozen=True, slots=True)
class OrderContainer:
    """Container của một lệnh: id lượt, số dạng lưu và dạng hiển thị."""

    id: int
    number: str
    number_display: str


@dataclass(frozen=True, slots=True)
class WorkOrderSummary:
    """Một lệnh cho API (`WorkOrderOut`): mã, loại, trạng thái, container, ô đích,
    nguồn ô đích, mã RTG (None khi chưa có RTG), `version`."""

    id: int
    code: str
    kind: order_rules.OrderKind
    status: order_rules.OrderStatus
    container: OrderContainer
    target: Slot | None
    target_source: order_rules.TargetSource | None
    rtg_code: str | None
    version: int
    # Lần đổi ô đích chưa được Lái RTG xem (story 4.8); None khi không có.
    target_change: TargetChange | None = None


def _summary(order: WorkOrderView) -> WorkOrderSummary:
    label = containers_services.visit_labels([order.container_id])[order.container_id]
    rtg = (
        None
        if order.rtg_id is None
        else catalog_services.equipment_by_ids([order.rtg_id]).get(order.rtg_id)
    )
    return WorkOrderSummary(
        id=order.id,
        code=order.code,
        kind=order.kind,
        status=order.status,
        container=OrderContainer(
            id=label.id,
            number=label.number,
            number_display=label.number_display,
        ),
        target=order.target,
        target_source=order.target_source,
        rtg_code=None if rtg is None else rtg.code,
        version=order.version,
        target_change=order.target_change,
    )


def _parse_slot(raw: str, field: str) -> Slot:
    """Mã ô gõ tay qua `Slot.parse`; sai dạng thì 422 ở `field` kèm câu của `Slot`."""
    try:
        return Slot.parse(raw)
    except ValueError as error:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={field: [str(error)]},
        ) from None


def _paused_codes(
    order_ids: Iterable[int | None],
    exclude: frozenset[int] = frozenset(),
) -> dict[int, str]:
    """Lệnh trong `order_ids` đang tạm dừng hoặc bị chặn do lan → mã lệnh gốc
    (`_cascade_root`, như `_upstream_blocker` lúc ghi; bỏ các gốc trong `exclude`):
    lệnh tựa lên chúng không phát hành được. Một câu SQL; không có id nào thì không
    truy vấn."""
    ids = sorted({order_id for order_id in order_ids if order_id is not None})
    if not ids:
        return {}
    paused: dict[int, str] = {}
    rows = WorkOrder.objects.filter(pk__in=ids).values(
        "pk",
        "code",
        "suspend_reasons",
        "blocked_reason",
    )
    for row in rows:
        if (reason := _cascade_root(row, set(exclude))) is not None:
            paused[row["pk"]] = str(reason.params.get("root_code") or "")
    return paused


def _refuse_unmovable(container_id: int) -> None:
    """Bộ chọn ô từ chối như lúc ghi khi mọi ô đều sẽ bị từ chối: container đã có lệnh
    đang hoạt động (409 `CONTAINER_HAS_ORDER` nêu mã lệnh, như `create_order_core`,
    trừ dòng của kế hoạch thay thế đang mở). Container bị đè không còn bị từ chối
    (story 5.6: lệnh được tạo và chờ chuỗi đảo chuyển). Chỉ đọc, không khóa."""
    active = (
        WorkOrder.objects.filter(
            _outside_open_replacements(),
            container_id=container_id,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .order_by("pk")
        .values_list("code", flat=True)
        .first()
    )
    if active is not None:
        label = containers_services.visit_labels([container_id]).get(container_id)
        raise DomainError(
            ErrorCode.CONTAINER_HAS_ORDER,
            CONTAINER_HAS_ORDER_MESSAGE.format(
                number="" if label is None else label.number,
                code=active,
            ),
        )


def _with_paused_below(
    evaluation: yard_services.SlotEvaluation,
    paused: Mapping[int, str],
) -> yard_services.SlotEvaluation:
    """Ô tựa lên claim giữ chỗ của một lệnh đang tạm dừng: thêm lý do không đạt
    (`yard` không biết trạng thái lệnh)."""
    if evaluation.rests_on is None or evaluation.rests_on not in paused:
        return evaluation
    issue = yard_services.SlotIssue(
        code=PAUSED_BELOW_CODE,
        message=PAUSED_BELOW_MESSAGE.format(code=paused[evaluation.rests_on]),
    )
    return replace(evaluation, violations=(*evaluation.violations, issue))


def list_transfer_slots(
    container_id: int,
    block_code: str,
    bay: int,
) -> yard_services.BayEvaluation:
    """Bộ chọn ô của lệnh dời container (GET /api/work-orders/transfer-slots): đánh giá
    mọi ô của một bay (`yard.evaluate_slots`, chỉ đọc, không khóa), cộng lý do "ô phía
    dưới đang giữ chỗ cho lệnh đang tạm dừng". Lượt không có: 404; không nằm trong bãi:
    409 `INVALID_TRANSITION`; đã có lệnh đang hoạt động: 409 `CONTAINER_HAS_ORDER`;
    block hay bay sai: 422 ở `block`/`bay`. Container bị đè vẫn được đánh giá (story
    5.6)."""
    _refuse_unmovable(container_id)
    evaluation = yard_services.evaluate_slots(container_id, block_code, bay)
    paused = _paused_codes(slot.rests_on for slot in evaluation.slots)
    return replace(
        evaluation,
        slots=tuple(_with_paused_below(slot, paused) for slot in evaluation.slots),
    )


def check_transfer_slot(container_id: int, slot: str) -> yard_services.SlotEvaluation:
    """Một mã ô gõ tay của bộ chọn ô (GET /api/work-orders/transfer-slots/check): parse
    qua `Slot` (sai dạng: 422 ở `slot`), rồi đánh giá như `list_transfer_slots`. Block
    không có, hoặc bay, row, tier ngoài block: 422 ở `slot`."""
    target = _parse_slot(slot, SLOT_FIELD)
    _refuse_unmovable(container_id)
    evaluation = yard_services.evaluate_slot(container_id, target, field=SLOT_FIELD)
    return _with_paused_below(evaluation, _paused_codes([evaluation.rests_on]))


def _transfer_refusal(order: WorkOrderView, slot: Slot) -> DomainError:
    """Lỗi 409 của lệnh dời container bị chặn lúc phát hành (`blocked_reason`): ô vừa bị
    lệnh khác giữ chỗ và chỉ vướng HC-1 (`SLOT_TAKEN`), vi phạm HC khác (`HC_VIOLATION`,
    đủ `hc_violations` kiểm lại trong cùng transaction), phụ thuộc lệnh đang tạm dừng
    (`ORDER_BLOCKED`, nêu mã lệnh gốc). Bị đè (`BURIED`) không tới đây:
    `create_transfer_core` trả lệnh `PLANNING` chờ chuỗi đảo chuyển (story 5.6)."""
    reason = order.blocked_reason
    if reason is None:
        return DomainError(ErrorCode.INVALID_TRANSITION, TRANSFER_NOT_RELEASED)
    if reason.code in _HC_REASONS:
        violations = yard_services.reservation_violations(
            order.id,
            order.container_id,
            slot,
        )
        # Chỉ vướng HC-1 vì ô vừa được lệnh khác giữ chỗ: câu chuẩn "vừa được gán".
        only_hc1 = [violation.code for violation in violations] == [HcCode.HC_1]
        if only_hc1 and yard_services.claim_kind_at(slot) is ClaimKind.RESERVED:
            return DomainError(
                ErrorCode.SLOT_TAKEN,
                yard_services.SLOT_TAKEN_MESSAGE.format(slot=slot),
            )
        return DomainError(
            ErrorCode.HC_VIOLATION,
            " ".join(violation.message for violation in violations)
            or str(reason.params.get("message") or ""),
            hc_violations=[
                {"code": violation.code.value, "message": violation.message}
                for violation in violations
            ],
        )
    if reason.code is order_rules.ReasonCode.CASCADE:
        root_code = str(reason.params.get("root_code") or "") or (
            "" if reason.root is None else _order_code(reason.root)
        )
        return DomainError(
            ErrorCode.ORDER_BLOCKED,
            TRANSFER_CASCADE_MESSAGE.format(slot=slot, code=root_code),
        )
    return DomainError(ErrorCode.INVALID_TRANSITION, TRANSFER_NOT_RELEASED)


def create_transfer_core(
    actor: Actor,
    container_id: int,
    target: str,
) -> WorkOrderSummary:
    """Tạo và phát hành một lệnh dời container (hàm lõi; POST
    /api/work-orders/transfers). Không cần lý do.

    1. `target` qua `Slot.parse` và `yard.check_slot_in_yard` như bộ chọn ô (sai dạng,
       block không có, bay, row, tier ngoài block: 422 ở `target`);
    2. `create_order_core(TRANSFER, origin=DISPATCHER, target, source=MANUAL)`: không có
       lượt: 404; đã có lệnh đang hoạt động: 409 `CONTAINER_HAS_ORDER` nêu mã lệnh;
       không nằm trong bãi: 409 `INVALID_TRANSITION`; block không có: 422 ở `target`;
       nhật ký `WORK_ORDER_CREATE`;
    3. `release_core`: kiểm lệnh phía trên, HC của ô đích (bay, row ngoài block: 422 ở
       `target`), bị đè; chọn RTG theo block nguồn; giữ claim `RESERVED`; nhật ký
       `WORK_ORDER_RELEASE`;
    4. bị chặn chỉ vì container bị đè (`BURIED`, story 5.6): trả lệnh `PLANNING` (201);
       `release_core` đã yêu cầu job `RESHUFFLE`, lệnh phát hành khi chuỗi đảo chuyển
       được áp dụng;
    5. bị chặn vì lý do khác (`released = False`): ném lỗi 409 theo `blocked_reason`
       (`_transfer_refusal`), cả transaction rollback: không còn lệnh, claim hay dòng
       nhật ký nào.
    Hai yêu cầu cùng ô đích đi lần lượt nhờ khóa block đích: đúng một lệnh được tạo,
    yêu cầu sau nhận 409 `SLOT_TAKEN` (NFR-05). Lệnh của container bị đè chưa giữ ô
    đích cho tới khi chuỗi đảo chuyển được áp dụng (lần phát hành đó có thể bị chặn vì
    HC/`SLOT_TAKEN`)."""
    require_transaction()
    slot = _parse_slot(target, TARGET_FIELD)
    yard_services.check_slot_in_yard(slot, TARGET_FIELD)
    created = create_order_core(
        actor,
        order_rules.OrderKind.TRANSFER,
        container_id,
        order_rules.OrderOrigin.DISPATCHER,
        slot,
        order_rules.TargetSource.MANUAL,
    )
    outcome = release_core(actor, created.order.id, created.order.version)
    if not outcome.released and not _waits_for_reshuffle(outcome.order):
        raise _transfer_refusal(outcome.order, slot)
    return _summary(outcome.order)


def _waits_for_reshuffle(order: WorkOrderView) -> bool:
    """Lệnh chưa phát hành chỉ vì container bị đè (`blocked_reason` `BURIED`): lệnh ở
    lại `PLANNING` và chờ chuỗi đảo chuyển (story 5.6; `release_core` đã yêu cầu
    job)."""
    reason = order.blocked_reason
    return reason is not None and reason.code is order_rules.ReasonCode.BURIED


@entrypoint
def create_transfer(actor: Actor, container_id: int, target: str) -> WorkOrderSummary:
    """Vỏ `@entrypoint` của `create_transfer_core` (tác nhân bắt buộc)."""
    return create_transfer_core(actor, container_id, target)


@dataclass(frozen=True, slots=True)
class OrderRef:
    """Mã và id của một lệnh, cho ô của mặt cắt D2."""

    id: int
    code: str


@dataclass(frozen=True, slots=True)
class BayOrders:
    """Lệnh của một bay cho mặt cắt D2: lệnh đang hoạt động (chưa `DONE`/`CANCELLED`)
    theo id lượt container (`active`), mã lệnh theo id (`codes`, gồm các lệnh giữ ô)."""

    active: dict[int, OrderRef]
    codes: dict[int, str]


def orders_for_bay(
    container_ids: Iterable[int],
    order_ids: Iterable[int | None],
) -> BayOrders:
    """Lệnh đang hoạt động của các lượt `container_ids` và mã các lệnh `order_ids` (lệnh
    giữ claim `RESERVED`), gom cho cả bay: một câu SQL dù bao nhiêu ô, không có id nào
    thì không truy vấn. Mỗi lượt tối đa một lệnh đang hoạt động (`create_order_core` từ
    chối lệnh thứ hai), trừ lệnh `LOAD` chưa phát hành chờ container vào bãi cạnh lệnh
    `YARD_IN` (gate-in) hay `DISCHARGE` (dỡ tàu) (story 6.5 phần A): khi đó lấy lệnh
    kia; còn lại lấy lệnh id
    nhỏ nhất. Chỉ đọc, không khóa (`reporting` gọi trong snapshot của nó)."""
    containers = sorted(set(container_ids))
    orders = sorted({order_id for order_id in order_ids if order_id is not None})
    if not containers and not orders:
        return BayOrders(active={}, codes={})
    active_values = [status.value for status in order_rules.ACTIVE]
    rows = (
        WorkOrder.objects.filter(
            (
                Q(container_id__in=containers, status__in=active_values)
                & _outside_open_replacements()
            )
            | Q(pk__in=orders),
        )
        .order_by("pk")
        .values_list("pk", "code", "container_id", "status", "kind")
    )
    unreleased_values = {status.value for status in order_rules.UNRELEASED}
    active: dict[int, OrderRef] = {}
    waiting: dict[int, OrderRef] = {}
    codes: dict[int, str] = {}
    wanted = set(containers)
    for pk, code, container_id, status, kind in rows:
        codes[pk] = code
        if container_id not in wanted or status not in active_values:
            continue
        ref = OrderRef(id=pk, code=code)
        if kind == order_rules.OrderKind.LOAD.value and status in unreleased_values:
            waiting.setdefault(container_id, ref)
        else:
            active.setdefault(container_id, ref)
    return BayOrders(active={**waiting, **active}, codes=codes)


@dataclass(frozen=True, slots=True)
class LoadOrderSummary:
    """Lệnh xếp tàu của một lượt cho chi tiết container D7 (story 6.5 phần A): mã,
    trạng thái và nhãn, `held` (lệnh chưa phát hành bị giữ: `blocked_reason` mã
    `HELD`), `reasons` (các câu lý do, `queue_rules.reason_sentences`: mục `HELD` tách
    từng câu, vd. "Container chưa vào bãi.", lý do hải quan; rỗng khi không có)."""

    code: str
    status: order_rules.OrderStatus
    status_label: str
    held: bool
    reasons: tuple[str, ...]


def load_order_summaries(container_ids: Iterable[int]) -> dict[int, LoadOrderSummary]:
    """Lệnh `LOAD` còn hoạt động mới nhất (id lớn nhất, chưa `DONE`/`CANCELLED`) theo id
    lượt, trừ dòng của kế hoạch thay thế đang mở (story 6.6: lệnh cũ vẫn là lệnh xếp
    của container tới lúc duyệt); lượt không có thì không có trong kết quả. Một câu SQL
    dù bao nhiêu lượt, không có id nào thì không truy vấn. Chỉ đọc, không khóa
    (`reporting` gọi trong snapshot của nó)."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        WorkOrder.objects.filter(
            container_id__in=ids,
            kind=order_rules.OrderKind.LOAD.value,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .filter(_outside_open_replacements())
        .order_by("container_id", "-pk")
    )
    result: dict[int, LoadOrderSummary] = {}
    for order in rows:
        if order.container_id in result:
            continue
        status = order_rules.OrderStatus(order.status)
        blocked = (
            order_rules.blocked_from_json(order.blocked_reason)
            if status in order_rules.UNRELEASED
            else None
        )
        suspended = order_rules.reasons_from_json(order.suspend_reasons)
        result[order.container_id] = LoadOrderSummary(
            code=order.code,
            status=status,
            status_label=status.label,
            held=order_rules.is_held(status, blocked, suspended),
            reasons=tuple(queue_rules.reason_sentences(blocked, suspended)),
        )
    return result


# ---------------------------------------------------------------------------
# Hàng đợi tác nghiệp (story 4.4 phần A; FR-11, UX-DR56).
# ---------------------------------------------------------------------------

# `?rtg=` mang giá trị này (không phân biệt hoa thường): chỉ lệnh chưa có RTG.
QUEUE_NO_RTG = "none"


@dataclass(frozen=True, slots=True)
class QueueRow:
    """Một dòng của hàng đợi (`WorkOrderQueueItemOut`): lệnh, container, ô nguồn (claim
    `OCCUPIED` hiện tại; None khi container không nằm trong bãi), ô đích, mã RTG, dòng
    lý do ưu tiên (`operations.rules.queue`) và câu tóm tắt lý do bị chặn/tạm dừng
    (`issue`; None khi không có)."""

    id: int
    code: str
    kind: order_rules.OrderKind
    kind_label: str
    status: order_rules.OrderStatus
    status_label: str
    container: OrderContainer
    source: Slot | None
    target: Slot | None
    rtg_code: str | None
    target_source: order_rules.TargetSource | None
    priority_reason: str
    issue: str | None
    created_at: datetime
    version: int
    # Cho cabin (story 4.5; `WorkOrderQueueItemOut` không trả): cut-off của chuyến tàu
    # (chỉ lệnh `LOAD`, None khi không có), giá trị bảo vệ (`target_version`, `rtg_id`)
    # và người đã bấm "Bắt đầu".
    cut_off: datetime | None = None
    target_version: int = 0
    rtg_id: int | None = None
    started_by_id: int | None = None
    # Story 4.8: RTG do Điều độ gán tay (hàng đợi trả); lần đổi ô đích chưa xem (cabin
    # trả).
    rtg_pinned: bool = False
    target_change: TargetChange | None = None
    # Story 6.5 phần B: lệnh bị giữ (`order_rules.is_held`; D5 hiện chip "Bị giữ").
    held: bool = False
    # Retro Epic 6 B4: lệnh tạm dừng vì sự cố "Khác", Điều độ bấm "Tiếp tục lệnh" được.
    resumable: bool = False
    # Story 7.3 phần B: job, nguồn cuối cùng và lý do qua bộ tối ưu (D5 "Chi tiết tối
    # ưu"); None khi lệnh không qua bộ tối ưu (hay cabin, không nạp).
    optimizer: OptimizerInfo | None = None
    # "Chuyển RTG" của lệnh lúc này (D5 mở hay khóa nút theo trường này).
    reassign: order_rules.ReassignMode = order_rules.ReassignMode.LOCKED


@dataclass(frozen=True, slots=True)
class WorkOrderQueue:
    """Một trang hàng đợi: `count` là số lệnh của cả hàng đợi (sau lọc), `items` đã
    theo thứ tự hàng đợi."""

    items: list[QueueRow]
    count: int


@dataclass(frozen=True, slots=True)
class _QueueScope:
    """Lọc RTG của hàng đợi, áp lên danh sách đã sắp: `empty` là chắc chắn rỗng; không
    `empty` thì giữ lệnh có `rtg_id` thuộc `rtg_ids` (None trong tập là lệnh chưa có
    RTG); `rtg_ids` None là không lọc."""

    empty: bool = False
    rtg_ids: frozenset[int | None] | None = None

    def keeps(self, order: WorkOrder) -> bool:
        return not self.empty and (self.rtg_ids is None or order.rtg_id in self.rtg_ids)


def _queue_scope(actor: Actor, rtg: str | None) -> _QueueScope:
    """Lọc RTG của hàng đợi.

    - `rtg` rỗng hay chỉ có khoảng trắng: không lọc; `none` (không phân biệt hoa
      thường): lệnh chưa có RTG; một mã: lệnh của RTG đó (mã không có thì rỗng).
    - Phạm vi "(r)" của Lái RTG: chỉ lệnh của RTG trong phân công của ca hiện tại; chưa
      được gán thì rỗng; `rtg` khác RTG của mình (kể cả `none`) cũng rỗng."""
    nothing = _QueueScope(empty=True)
    operator = _is_rtg_operator(actor)
    rtg = (rtg or "").strip()
    wanted: int | None = None
    if rtg:
        if rtg.lower() == QUEUE_NO_RTG:
            return nothing if operator else _QueueScope(rtg_ids=frozenset({None}))
        wanted = catalog_services.find_equipment_id(rtg)
        if wanted is None:
            return nothing
    if not operator:
        return (
            _QueueScope()
            if wanted is None
            else _QueueScope(rtg_ids=frozenset({wanted}))
        )
    own = _current_rtg_id(actor.id)
    if own is None or (wanted is not None and wanted != own):
        return nothing
    return _QueueScope(rtg_ids=frozenset({own}))


def _queue_items(
    orders: Sequence[WorkOrder],
) -> list[queue_rules.QueueItem]:
    """Dữ kiện hàng đợi của các lệnh: cut-off của chuyến tàu của container cho lệnh
    `LOAD` (`Container.vessel_visit`, hai câu SQL dù bao nhiêu lệnh). `gated_in_at` đọc
    từ `WorkOrder.gated_in_at` (story 5.4 phần A: `gate` ghi qua `mark_gated_in_core`
    khi áp dụng job GATE_ORDER giữ được ô; `operations` không import `gate`)."""
    loads = [
        order.container_id
        for order in orders
        if order.kind == order_rules.OrderKind.LOAD.value
    ]
    visits = containers_services.vessel_visit_ids(loads)
    cutoffs = catalog_services.vessel_cutoffs(visits.values())
    return [
        queue_rules.QueueItem(
            id=order.pk,
            code=order.code,
            kind=order_rules.OrderKind(order.kind),
            status=order_rules.OrderStatus(order.status),
            created_at=order.created_at,
            serves_id=order.serves_id,
            cut_off=(
                cutoffs.get(visits[order.container_id])
                if order.kind == order_rules.OrderKind.LOAD.value
                and order.container_id in visits
                else None
            ),
            gated_in_at=order.gated_in_at,
        )
        for order in orders
    ]


def _suspended_from(order: WorkOrder) -> order_rules.OrderStatus | None:
    return (
        None
        if order.suspended_from is None
        else order_rules.OrderStatus(order.suspended_from)
    )


def _started_outside_rtg(
    order: WorkOrder,
    target_block: str | None,
    rtg: catalog_services.EquipmentView | None,
) -> bool:
    """`order_rules.started_outside_rtg` của lệnh với ô đích ở block `target_block` và
    RTG hiện tại `rtg` (None khi lệnh chưa có RTG)."""
    return order_rules.started_outside_rtg(
        order_rules.OrderStatus(order.status),
        _suspended_from(order),
        kind=order_rules.OrderKind(order.kind),
        target_block=target_block,
        rtg_blocks=None if rtg is None else rtg.blocks,
    )


def _queue_rows(
    entries: Sequence[queue_rules.QueueEntry],
    orders: Mapping[int, WorkOrder],
    *,
    with_optimizer: bool = False,
) -> list[QueueRow]:
    """Dòng API của một trang hàng đợi, gom theo lô: nhãn container (một câu), ô nguồn
    (`yard.occupied_slots`, tối đa hai câu), mã block của ô đích (một câu), RTG
    (`catalog.equipment_by_ids`, tối đa hai câu); `with_optimizer` (D5): job và lý do
    qua bộ tối ưu (`_optimizer_infos`, tối đa ba câu). Không truy vấn theo từng dòng."""
    page = [orders[entry.item.id] for entry in entries]
    optimizer = _optimizer_infos(page)[0] if with_optimizer else {}
    container_ids = [order.container_id for order in page]
    labels = containers_services.visit_labels(container_ids)
    sources = yard_services.occupied_slots(container_ids)
    target_blocks = {
        order.target_block_id for order in page if order.target_block_id is not None
    }
    blocks = catalog_services.block_snapshots(target_blocks) if target_blocks else {}
    rtg_ids = {order.rtg_id for order in page if order.rtg_id is not None}
    rtgs = catalog_services.equipment_by_ids(rtg_ids) if rtg_ids else {}
    rows = []
    for entry, order in zip(entries, page, strict=True):
        kind = order_rules.OrderKind(order.kind)
        status = order_rules.OrderStatus(order.status)
        label = labels[order.container_id]
        block = blocks.get(order.target_block_id)
        rtg = rtgs.get(order.rtg_id) if order.rtg_id is not None else None
        blocked = order_rules.blocked_from_json(order.blocked_reason)
        suspended = order_rules.reasons_from_json(order.suspend_reasons)
        rows.append(
            QueueRow(
                id=order.pk,
                code=order.code,
                kind=kind,
                kind_label=kind.label,
                status=status,
                status_label=status.label,
                container=OrderContainer(
                    id=label.id,
                    number=label.number,
                    number_display=label.number_display,
                ),
                source=sources.get(order.container_id),
                target=None
                if block is None
                else ORDER_TARGET.to_slot(order, block.code),
                rtg_code=None if rtg is None else rtg.code,
                target_source=(
                    None
                    if order.target_source is None
                    else order_rules.TargetSource(order.target_source)
                ),
                priority_reason=entry.reason,
                issue=queue_rules.issue_text(blocked, suspended),
                held=order_rules.is_held(status, blocked, suspended),
                resumable=order_rules.resume_error(status, suspended) is None,
                created_at=order.created_at,
                version=order.version,
                cut_off=entry.item.cut_off,
                target_version=order.target_version,
                rtg_id=order.rtg_id,
                started_by_id=order.started_by_id,
                rtg_pinned=order.rtg_pinned,
                target_change=_target_change(order.target_change),
                optimizer=optimizer.get(order.pk),
                reassign=order_rules.reassign_mode(
                    status,
                    _suspended_from(order),
                    outside_rtg=_started_outside_rtg(
                        order,
                        None if block is None else block.code,
                        rtg,
                    ),
                ),
            ),
        )
    return rows


# Nguồn ô đích của lệnh -> nguồn gợi ý (nguồn cuối cùng của "Chi tiết tối ưu").
TARGET_SUGGESTION_SOURCES: Mapping[order_rules.TargetSource, SuggestionSource] = {
    order_rules.TargetSource.SUGGESTION: SuggestionSource.MIP,
    order_rules.TargetSource.FALLBACK: SuggestionSource.FALLBACK,
    order_rules.TargetSource.MANUAL: SuggestionSource.MANUAL,
}


def _order_jobs(orders: Sequence[WorkOrder]) -> dict[int, int]:
    """Job của mỗi lệnh qua bộ tối ưu (id lệnh -> id job): `current_job_id`, không có
    thì job của gợi ý đã áp dụng (lệnh của chuỗi đảo chuyển). Lệnh gán tay (hai trường
    đều rỗng) không có. Tối đa một câu SQL."""
    jobs = {
        order.pk: order.current_job_id
        for order in orders
        if order.current_job_id is not None
    }
    missing = [
        order.pk
        for order in orders
        if order.current_job_id is None and order.applied_suggestion_id is not None
    ]
    if missing:
        jobs.update(
            WorkOrder.objects.filter(
                pk__in=missing,
                applied_suggestion__job__isnull=False,
            ).values_list("pk", "applied_suggestion__job_id"),
        )
    return jobs


def _optimizer_infos(
    orders: Sequence[WorkOrder],
    extra_job_ids: Iterable[int] = (),
) -> tuple[dict[int, OptimizerInfo], dict[int, JobSummary]]:
    """Job, nguồn cuối cùng và lý do qua bộ tối ưu của từng lệnh (story 7.3 phần B;
    `optimization.explain`), theo id lệnh; lệnh không qua bộ tối ưu không có. Kèm tóm
    tắt các job đã nạp (gồm `extra_job_ids`, vd. job của kế hoạch). Tối đa ba câu SQL
    dù bao nhiêu lệnh."""
    jobs = _order_jobs(orders)
    summaries = optimization_services.job_summaries({*jobs.values(), *extra_job_ids})
    infos: dict[int, OptimizerInfo] = {}
    for order in orders:
        summary = summaries.get(jobs.get(order.pk, -1))
        if summary is None:
            continue
        infos[order.pk] = optimization_services.explain(
            summary,
            order_id=order.pk,
            container_id=order.container_id,
            target_source=(
                None
                if order.target_source is None
                else TARGET_SUGGESTION_SOURCES[
                    order_rules.TargetSource(order.target_source)
                ]
            ),
        )
    return infos, summaries


def _sorted_active() -> tuple[dict[int, WorkOrder], list[queue_rules.QueueEntry]]:
    """Mọi lệnh đang hoạt động (chưa `DONE`/`CANCELLED`) theo id, và cả hàng đợi đã sắp
    (`operations.rules.queue.order_queue`, tính lúc đọc với giờ máy chủ, ngưỡng
    `MIS_LOAD_PRIORITY_CUTOFF_HOURS` và múi giờ `MIS_TIME_ZONE`; không lưu). Bên gọi
    lọc sau khi sắp: lệnh đảo chuyển giữ nhóm (vị trí, dòng lý do) của lệnh nó phục vụ
    dù lệnh đó bị lọc ra. Ba câu SQL dù bao nhiêu lệnh."""
    orders = {
        order.pk: order
        for order in WorkOrder.objects.filter(
            _outside_open_replacements(),
            status__in=[status.value for status in order_rules.ACTIVE],
        ).order_by("pk")
    }
    entries = queue_rules.order_queue(
        _queue_items(list(orders.values())),
        now=clock.now(),
        cutoff_hours=settings.MIS_LOAD_PRIORITY_CUTOFF_HOURS,
        tz=common_services.shift_clock().tz,
    )
    return orders, list(entries)


def list_work_order_queue(
    actor: Actor,
    *,
    rtg: str | None = None,
    limit: int,
    offset: int = 0,
) -> WorkOrderQueue:
    """Hàng đợi tác nghiệp (`GET /api/work-orders/queue`): mọi lệnh đang hoạt động (chưa
    `DONE`/`CANCELLED`) theo thứ tự ưu tiên (`operations.rules.queue.order_queue`, tính
    lúc đọc với giờ máy chủ, ngưỡng `MIS_LOAD_PRIORITY_CUTOFF_HOURS` và múi giờ
    `MIS_TIME_ZONE`; không lưu), kèm dòng lý do; sắp cả hàng đợi rồi mới cắt trang
    (`offset`, `limit`). Lọc và phạm vi theo `_queue_scope`, áp sau khi sắp. Số câu SQL
    không tăng theo số lệnh. Chỉ đọc, không khóa.

    `limit` (>= 1) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng là lỗi
    lập trình."""
    if limit < 1 or offset < 0:
        msg = f"limit phải >= 1 và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    scope = _queue_scope(actor, rtg)
    if scope.empty:
        return WorkOrderQueue(items=[], count=0)
    # Sắp cả tập lệnh đang hoạt động trước, rồi mới lọc theo RTG: lệnh đảo chuyển giữ
    # nhóm (vị trí, dòng lý do) của lệnh nó phục vụ dù lệnh đó thuộc RTG khác.
    orders, ordered = _sorted_active()
    entries = [entry for entry in ordered if scope.keeps(orders[entry.item.id])]
    return WorkOrderQueue(
        items=_queue_rows(
            entries[offset : offset + limit],
            orders,
            with_optimizer=True,
        ),
        count=len(entries),
    )


# ---------------------------------------------------------------------------
# Cabin RTG: danh sách lệnh, Bắt đầu, Hoàn thành (story 4.5 phần A; FR-13, FR-14, AD-6,
# AD-9, AD-26).
# ---------------------------------------------------------------------------

ACTION_WORK_ORDER_START = "WORK_ORDER_START"
ACTION_WORK_ORDER_COMPLETE = "WORK_ORDER_COMPLETE"
# 403 khi người gọi không có phân công ca hiện tại trên RTG của lệnh (và, với hoàn
# thành, không phải người đã bấm "Bắt đầu").
NOT_YOUR_ORDER = "Lệnh này không thuộc RTG của bạn trong ca hiện tại."


@dataclass(frozen=True, slots=True)
class ReshuffleStep:
    """Vị trí của một lệnh `RESHUFFLE` trong chuỗi đảo chuyển của nó (story 5.6): bước
    thứ `step` (từ 1) trên `total` lệnh không hủy cùng phục vụ lệnh `serves_code`."""

    step: int
    total: int
    serves_code: str


@dataclass(frozen=True, slots=True)
class ReshuffleDone:
    """Lệnh có chuỗi đảo chuyển đã xong (story 5.6): `total` lệnh `RESHUFFLE` không hủy
    phục vụ nó, tất cả đã `DONE`."""

    total: int


@dataclass(frozen=True, slots=True)
class CabinOrder:
    """Một lệnh của cabin (`CabinOrderOut`): như một dòng hàng đợi, thêm giá trị bảo vệ
    (`target_version`, `rtg_id`), cut-off (chỉ `LOAD`), STS (luôn None ở Epic 4), cờ
    "chính người gọi đã bấm Bắt đầu", và vị trí trong chuỗi đảo chuyển (`reshuffle`,
    chỉ lệnh `RESHUFFLE`) hay chuỗi đảo chuyển đã xong (`reshuffled`), story 5.6."""

    id: int
    code: str
    kind: order_rules.OrderKind
    kind_label: str
    status: order_rules.OrderStatus
    status_label: str
    container: OrderContainer
    source: Slot | None
    target: Slot | None
    target_version: int
    rtg_id: int | None
    target_source: order_rules.TargetSource | None
    priority_reason: str
    issue: str | None
    cut_off: datetime | None
    sts: str | None
    started_by_me: bool
    version: int
    # Lần đổi ô đích chưa bấm "Đã xem" (story 4.8); None khi không có.
    target_change: TargetChange | None = None
    reshuffle: ReshuffleStep | None = None
    reshuffled: ReshuffleDone | None = None


@dataclass(frozen=True, slots=True)
class CabinOrders:
    """Màn cabin của một Lái RTG: mã RTG của ca hiện tại (None khi chưa được gán), lệnh
    hiện tại, tối đa `CABIN_NEXT_COUNT` lệnh kế tiếp và tổng số lệnh của RTG."""

    rtg_code: str | None
    current: CabinOrder | None
    next: list[CabinOrder]
    count: int


@dataclass(frozen=True, slots=True)
class _ChainInfo:
    """Chuỗi đảo chuyển của các lệnh hiện ở cabin: vị trí của lệnh `RESHUFFLE`, và lệnh
    có chuỗi đã xong, theo id lệnh."""

    steps: dict[int, ReshuffleStep]
    done: dict[int, ReshuffleDone]


def _chain_info(shown: Sequence[WorkOrder]) -> _ChainInfo:
    """Chuỗi đảo chuyển của các lệnh `shown` (story 5.6): lệnh `RESHUFFLE` không hủy
    cùng `serves_id` và cùng job đã tạo chúng (job của gợi ý đã áp dụng; một lệnh được
    phục vụ có thể có chuỗi mới sau khi chuỗi cũ bị hủy một phần), theo id tăng.
    `reshuffled` xét chuỗi mới nhất (job lớn nhất) của lệnh. Một câu SQL (kèm mã lệnh
    được phục vụ và job)."""
    reshuffle = order_rules.OrderKind.RESHUFFLE.value
    roots = {order.pk for order in shown} | {
        order.serves_id
        for order in shown
        if order.kind == reshuffle and order.serves_id is not None
    }
    # (serves_id, job_id) -> [(id lệnh, trạng thái)]; job None xếp trước mọi job.
    chains: dict[tuple[int, int], list[tuple[int, str]]] = {}
    member: dict[int, tuple[int, int]] = {}
    codes: dict[int, str] = {}
    rows = (
        WorkOrder.objects.filter(kind=reshuffle, serves_id__in=roots)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .order_by("pk")
        .values_list(
            "pk",
            "serves_id",
            "status",
            "serves__code",
            "applied_suggestion__job_id",
        )
    )
    for pk, serves_id, status, serves_code, job_id in rows:
        key = (serves_id, -1 if job_id is None else job_id)
        chains.setdefault(key, []).append((pk, status))
        member[pk] = key
        codes[serves_id] = serves_code
    latest: dict[int, tuple[int, int]] = {}
    for key in chains:
        served, job_id = key
        if served not in latest or job_id > latest[served][1]:
            latest[served] = key
    steps: dict[int, ReshuffleStep] = {}
    done: dict[int, ReshuffleDone] = {}
    for order in shown:
        if order.kind == reshuffle and (key := member.get(order.pk)) is not None:
            ids = [pk for pk, _status in chains[key]]
            steps[order.pk] = ReshuffleStep(
                step=ids.index(order.pk) + 1,
                total=len(ids),
                serves_code=codes[key[0]],
            )
        own = chains[latest[order.pk]] if order.pk in latest else []
        if own and all(
            status == order_rules.OrderStatus.DONE.value for _pk, status in own
        ):
            done[order.pk] = ReshuffleDone(total=len(own))
    return _ChainInfo(steps=steps, done=done)


def _cabin_order(row: QueueRow, actor: Actor, chain: _ChainInfo) -> CabinOrder:
    return CabinOrder(
        id=row.id,
        code=row.code,
        kind=row.kind,
        kind_label=row.kind_label,
        status=row.status,
        status_label=row.status_label,
        container=row.container,
        source=row.source,
        target=row.target,
        target_version=row.target_version,
        rtg_id=row.rtg_id,
        target_source=row.target_source,
        priority_reason=row.priority_reason,
        issue=row.issue,
        cut_off=row.cut_off,
        # STS của lệnh xếp/dỡ tàu do kế hoạch tàu cấp (Epic 6).
        sts=None,
        started_by_me=(
            actor.kind is ActorKind.USER
            and row.started_by_id is not None
            and row.started_by_id == actor.id
        ),
        version=row.version,
        target_change=row.target_change,
        reshuffle=chain.steps.get(row.id),
        reshuffled=chain.done.get(row.id),
    )


def list_cabin_orders(actor: Actor) -> CabinOrders:
    """Màn cabin (`GET /api/cabin/orders`, chỉ Lái RTG theo ma trận quyền). Chỉ đọc.

    - RTG là RTG trong phân công ca hiện tại của người gọi; chưa được gán thì
      `{rtg_code: None, current: None, next: [], count: 0}`.
    - Lệnh `RELEASED`/`IN_PROGRESS`/`SUSPENDED` có `rtg_id` là RTG đó, theo đúng thứ tự
      hàng đợi (`_sorted_active`: sắp cả hàng đợi rồi mới lọc).
    - `current` (`order_rules.cabin_current_index`, story 4.7): lệnh `IN_PROGRESS`;
      không có thì lệnh tạm dừng khi đang làm; không có nữa thì lệnh đầu tiên không
      tạm dừng; mọi lệnh đều tạm dừng thì lệnh đầu. `next`: tối đa `CABIN_NEXT_COUNT`
      lệnh tiếp theo theo thứ tự hàng đợi (bỏ lệnh hiện tại, gồm cả lệnh tạm dừng);
      `count`: số lệnh của RTG.
    Số câu SQL không tăng theo số lệnh."""
    rtg_id = _current_rtg_id(actor.id)
    if rtg_id is None:
        return CabinOrders(rtg_code=None, current=None, next=[], count=0)
    rtg = catalog_services.equipment_by_ids([rtg_id])[rtg_id]
    orders, ordered = _sorted_active()
    statuses = {status.value for status in order_rules.CABIN_STATUSES}
    mine = [
        entry
        for entry in ordered
        if orders[entry.item.id].rtg_id == rtg_id
        and orders[entry.item.id].status in statuses
    ]
    if not mine:
        return CabinOrders(rtg_code=rtg.code, current=None, next=[], count=0)
    index = order_rules.cabin_current_index(
        [
            (
                order_rules.OrderStatus(orders[entry.item.id].status),
                None
                if orders[entry.item.id].suspended_from is None
                else order_rules.OrderStatus(orders[entry.item.id].suspended_from),
            )
            for entry in mine
        ],
    )
    rest = [entry for position, entry in enumerate(mine) if position != index]
    shown = [mine[index], *rest[: order_rules.CABIN_NEXT_COUNT]]
    chain = _chain_info([orders[entry.item.id] for entry in shown])
    cabin = [_cabin_order(row, actor, chain) for row in _queue_rows(shown, orders)]
    return CabinOrders(
        rtg_code=rtg.code,
        current=cabin[0],
        next=cabin[1:],
        count=len(mine),
    )


@dataclass(frozen=True, slots=True)
class CabinReason:
    """Lý do lệnh tạm dừng lúc "Bắt đầu": mã (`ReasonCode`) và câu tiếng Việt."""

    code: order_rules.ReasonCode
    message: str


@dataclass(frozen=True, slots=True)
class CabinActionResult:
    """Kết quả 200 của Bắt đầu/Hoàn thành (`CabinActionOut`): `outcome`, lệnh sau thao
    tác, và lý do tạm dừng (chỉ khi `outcome = SUSPENDED`)."""

    outcome: order_rules.CabinOutcome
    order: WorkOrderSummary
    reason: CabinReason | None = None


def _has_current_assignment(actor: Actor, order: WorkOrder) -> bool:
    """Người gọi có phân công ca hiện tại trên RTG của lệnh."""
    return (
        actor.kind is ActorKind.USER
        and order.rtg_id is not None
        and _current_rtg_id(actor.id) == order.rtg_id
    )


def _refuse_changed_target(order: WorkOrder, guard: order_rules.CabinGuard) -> None:
    """Giá trị bảo vệ lệch với lệnh đã khóa: 409 `TARGET_CHANGED`."""
    if not guard.matches(target_version=order.target_version, rtg_id=order.rtg_id):
        raise DomainError(ErrorCode.TARGET_CHANGED)


def _waiting_on(order: WorkOrder) -> str | None:
    """Mã lệnh đầu tiên (id tăng) mà `order` phụ thuộc (`depends_on`) và chưa kết thúc
    (`DONE` hay `CANCELLED`: cạnh `RESHUFFLE` còn lại sau khi hủy không chặn mãi);
    None khi mọi lệnh đó đã kết thúc. Đọc không khóa."""
    return (
        OrderDependency.objects.filter(order=order)
        .exclude(
            depends_on__status__in=[status.value for status in order_rules.TERMINAL],
        )
        .order_by("depends_on_id")
        .values_list("depends_on__code", flat=True)
        .first()
    )


def _busy_with(order: WorkOrder) -> str | None:
    """Mã lệnh khác (id nhỏ nhất) đang `IN_PROGRESS` trên cùng RTG với `order`; None
    khi không có. Đọc không khóa."""
    return (
        WorkOrder.objects.filter(
            rtg_id=order.rtg_id,
            status=order_rules.OrderStatus.IN_PROGRESS.value,
        )
        .exclude(pk=order.pk)
        .order_by("pk")
        .values_list("code", flat=True)
        .first()
    )


def start_core(
    actor: Actor,
    order_id: int,
    guard: order_rules.CabinGuard,
) -> CabinActionResult:
    """Lái RTG bấm "Bắt đầu" (hàm lõi; POST /api/work-orders/{id}/start).

    Thứ tự:
    1. khóa như các lõi khác (WorkOrder, block, Container; AD-28); không có lệnh: 404;
    2. người gọi không có phân công ca hiện tại trên `rtg_id` của lệnh: 403;
    3. lệnh không ở `RELEASED`: 409 `INVALID_TRANSITION`;
    4. giá trị bảo vệ lệch: 409 `TARGET_CHANGED`;
    5. RTG đang làm một lệnh khác (`IN_PROGRESS`): 409 `INVALID_TRANSITION` "RTG-07
       đang làm lệnh {mã}. Hoàn thành lệnh đó trước.";
    6. còn `depends_on` chưa kết thúc (`DONE`/`CANCELLED`): 409 `ORDER_WAITING` "Chờ
       lệnh {mã} hoàn thành trước.";
    7. kiểm lại như lúc phát hành (`_release_blocker`): lệnh phục vụ nó (`served_by`,
       Epic 5) còn tạm dừng thì `CASCADE` (cạnh `depends_on` đã qua bước 6, lệnh đã
       kết thúc không lan lý do); rồi HC của ô đích, điều kiện, bị đè. Không đạt:
       `suspend_core` với lý do đầu tiên (lệnh `SUSPENDED`, lan `CASCADE` sang lệnh phụ
       thuộc nó), trả `outcome = SUSPENDED` kèm lý do, không ném lỗi. Tạm dừng vì
       `BURIED` thì yêu cầu chuỗi đảo chuyển (`_request_reshuffle`, story 5.6);
    8. đạt: `IN_PROGRESS`, `started_by`/`started_at`, `version` + 1, nhật ký
       `WORK_ORDER_START`; trả `outcome = STARTED`.
    Bị từ chối (bước 1-6) thì không ghi gì.
    """
    require_transaction()
    order = _lock_order(order_id)
    if not _has_current_assignment(actor, order):
        raise DomainError(ErrorCode.PERMISSION_DENIED, NOT_YOUR_ORDER)
    if error := order_rules.start_error(order_rules.OrderStatus(order.status)):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    _refuse_changed_target(order, guard)
    if (busy := _busy_with(order)) is not None:
        rtg = catalog_services.equipment_by_ids([order.rtg_id])[order.rtg_id]
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            order_rules.RTG_BUSY_MESSAGE.format(rtg=rtg.code, code=busy),
        )
    if (code := _waiting_on(order)) is not None:
        raise DomainError(
            ErrorCode.ORDER_WAITING,
            order_rules.ORDER_WAITING_MESSAGE.format(code=code),
        )
    blocked = _release_blocker(order)
    if blocked is not None:
        suspend_core([order.pk], blocked, actor=actor)
        # `suspend_core` ghi trên object khác (khóa lại qua `_lock_orders_nowait`).
        order = WorkOrder.objects.get(pk=order.pk)
        if blocked.code is order_rules.ReasonCode.BURIED:
            _request_reshuffle(order)
        return CabinActionResult(
            outcome=order_rules.CabinOutcome.SUSPENDED,
            order=_summary(_view(order)),
            reason=CabinReason(
                code=blocked.code,
                message=queue_rules.reason_text(blocked),
            ),
        )
    outcome = _apply_transition(
        actor,
        order,
        order_rules.OrderStatus.IN_PROGRESS,
        action=ACTION_WORK_ORDER_START,
        reason="",
        start=True,
    )
    return CabinActionResult(
        outcome=order_rules.CabinOutcome.STARTED,
        order=_summary(outcome.order),
    )


@entrypoint
def start_order(
    actor: Actor,
    order_id: int,
    guard: order_rules.CabinGuard,
) -> CabinActionResult:
    """Vỏ `@entrypoint` của `start_core`."""
    return start_core(actor, order_id, guard)


def complete_core(
    actor: Actor,
    order_id: int,
    guard: order_rules.CabinGuard,
) -> CabinActionResult:
    """Lái RTG bấm "Hoàn thành" (hàm lõi; POST /api/work-orders/{id}/complete).

    Thứ tự:
    1. khóa như các lõi khác; không có lệnh: 404;
    2. người gọi không có phân công ca hiện tại trên `rtg_id`, cũng không phải người đã
       bấm "Bắt đầu" (`started_by`): 403 (trước bước 3: lệnh vừa được chuyển sang RTG
       khác về `RELEASED`, lái RTG cũ cần biết lệnh không còn của mình);
    3. lệnh không ở `IN_PROGRESS`: 409 `INVALID_TRANSITION`;
    4. giá trị bảo vệ lệch: 409 `TARGET_CHANGED`;
    4b. ô đích đã đổi mà Lái RTG chưa bấm "Đã xem" (`target_change` còn; story 4.8):
       409 `TARGET_NOT_ACKED`;
    5. loại lệnh ngoài `COMPLETABLE_KINDS` (`TRANSFER`, `YARD_IN`, `RESHUFFLE`,
       `YARD_OUT`, `DISCHARGE`): 409 `INVALID_TRANSITION` kèm câu;
    6. `TRANSFER`, `RESHUFFLE` (story 5.6): `yard.move(holder_order_id=lệnh,
       cause=ORDER, order=EventOrder(...))`; `YARD_IN` (story 5.4 phần A) và
       `DISCHARGE` (story 6.4 phần A): `yard.place(...)` cùng tham số, container
       `EXPECTED` thành `IN_YARD`. Claim `RESERVED` ở ô đích thành `OCCUPIED`, đúng
       một OperationEvent (`MOVE` hay
       `PLACE`; `order_id`, `order_kind`, `equipment_id` là RTG, `suggestion_source` là
       `target_source`, `fallback_version` của lệnh khi ô đích từ luật dự phòng).
       `YARD_OUT` (story 5.7 phần A, không có ô đích): `yard.remove(exit_via=TRUCK,
       cause=ORDER, order=EventOrder(...))`, xóa claim `OCCUPIED`, container thành
       `ON_TRUCK`, đúng một OperationEvent `REMOVE`. `LOAD` (story 6.5 phần A, không
       có ô đích): `yard.remove(exit_via=VESSEL, ...)`, container thành `DEPARTED`
       (`exit_via = VESSEL`), đúng một OperationEvent `REMOVE`. Vi phạm HC lúc này:
       409 `HC_VIOLATION`;
    7. `DONE` qua `_apply_transition` (xóa lý do, gỡ đánh dấu lấy đi, gỡ `CASCADE`),
       nhật ký `WORK_ORDER_COMPLETE`;
    8. lệnh có claim `RESERVED` mất chỗ tựa ở ô nguồn (`orphaned` của `move`) bị tạm
       dừng `HC_2`;
    9. container vừa vào bãi (`YARD_IN`, `DISCHARGE`; story 6.5 phần A): lệnh `LOAD`
       bị giữ của nó gắn vào claim nguồn và phát hành khi hết vướng
       (`release_held_loads(best_effort=True)`: lỗi của bước này không làm hỏng lần
       hoàn thành).
    Tất cả trong transaction của `@entrypoint`: lỗi ở bước nào cũng không ghi gì.
    """
    require_transaction()
    order = _lock_order(order_id)
    started_by_me = actor.kind is ActorKind.USER and order.started_by_id == actor.id
    if not (started_by_me or _has_current_assignment(actor, order)):
        raise DomainError(ErrorCode.PERMISSION_DENIED, NOT_YOUR_ORDER)
    if error := order_rules.complete_error(order_rules.OrderStatus(order.status)):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    _refuse_changed_target(order, guard)
    if order.target_change is not None:
        raise DomainError(
            ErrorCode.TARGET_NOT_ACKED,
            order_rules.TARGET_NOT_ACKED_MESSAGE,
        )
    kind = order_rules.OrderKind(order.kind)
    if error := order_rules.complete_kind_error(kind):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    slot = _target_slot(order)
    removing = kind in {order_rules.OrderKind.YARD_OUT, order_rules.OrderKind.LOAD}
    placing = kind in PLACING_KINDS
    if (slot is None and not removing) or order.rtg_id is None:
        raise DomainError(ErrorCode.INVALID_TRANSITION, TARGET_MISSING)
    event_order = EventOrder(
        order_id=order.pk,
        order_kind=kind.value,
        equipment_id=order.rtg_id,
        suggestion_source=order.target_source,
        fallback_version=(
            None if order.fallback_version is None else str(order.fallback_version)
        ),
    )
    placement: yard_services.Placement | yard_services.Removal
    if removing:
        placement = yard_services.remove(
            actor,
            container_id=order.container_id,
            exit_via=(
                YardExit.VESSEL
                if kind is order_rules.OrderKind.LOAD
                else YardExit.TRUCK
            ),
            cause=EventCause.ORDER,
            order=event_order,
        )
    elif placing:
        assert slot is not None  # Đã kiểm ở trên: chỉ loại lấy ra không có ô đích.
        placement = yard_services.place(
            actor,
            container_id=order.container_id,
            slot=slot,
            cause=EventCause.ORDER,
            holder_order_id=order.pk,
            order=event_order,
        )
    else:
        assert slot is not None  # Đã kiểm ở trên: chỉ loại lấy ra không có ô đích.
        placement = yard_services.move(
            actor,
            container_id=order.container_id,
            target=slot,
            cause=EventCause.ORDER,
            holder_order_id=order.pk,
            order=event_order,
        )
    outcome = _apply_transition(
        actor,
        order,
        order_rules.OrderStatus.DONE,
        action=ACTION_WORK_ORDER_COMPLETE,
        reason="",
    )
    orphaned = tuple(
        dict.fromkeys(
            claim.holder_order_id
            for claim in placement.orphaned
            if claim.holder_order_id is not None
        ),
    )
    _suspend_orphaned(actor, order, orphaned)
    if placing:
        release_held_loads(order.container_id, best_effort=True)
    return CabinActionResult(
        outcome=order_rules.CabinOutcome.DONE,
        order=_summary(outcome.order),
    )


@entrypoint
def complete_order(
    actor: Actor,
    order_id: int,
    guard: order_rules.CabinGuard,
) -> CabinActionResult:
    """Vỏ `@entrypoint` của `complete_core`."""
    return complete_core(actor, order_id, guard)


# ---------------------------------------------------------------------------
# Hoàn tác "Hoàn thành" ở cabin (story 4.11 phần A; AD-5, AD-10, AD-11, UX-DR36).
# ---------------------------------------------------------------------------

ACTION_WORK_ORDER_UNDO = "WORK_ORDER_UNDO"
# Khóa thêm vào `after` của nhật ký hoàn tác: id sự kiện gốc bị bù.
UNDO_REVERSES_KEY = "reverses_id"


@dataclass(frozen=True, slots=True)
class CabinUndoResult:
    """Kết quả 200 của Hoàn tác (`CabinUndoOut`): lệnh sau khi hoàn tác (Đang làm)."""

    order: WorkOrderSummary


def _undo_dependents(order: WorkOrder) -> list[order_rules.UndoDependent]:
    """Các lệnh phụ thuộc `order` (`OrderDependency.depends_on`), theo id. Đọc không
    khóa: lệnh phụ thuộc chỉ bắt đầu được khi `order` đã `DONE`, và lần bắt đầu đó chờ
    khóa block mà lõi hoàn tác đang giữ."""
    rows = (
        OrderDependency.objects.filter(depends_on=order)
        .order_by("order_id")
        .values_list("order__code", "order__status", "order__suspended_from")
    )
    return [
        order_rules.UndoDependent(
            code=code,
            status=order_rules.OrderStatus(status),
            suspended_from=(
                None
                if suspended_from is None
                else order_rules.OrderStatus(suspended_from)
            ),
        )
        for code, status, suspended_from in rows
    ]


def _undo_refused(message: str) -> DomainError:
    return DomainError(ErrorCode.UNDO_NOT_ALLOWED, message)


def undo_core(actor: Actor, order_id: int) -> CabinUndoResult:
    """Lái RTG bấm "Hoàn tác" ngay sau "Hoàn thành" (hàm lõi; POST
    /api/work-orders/{id}/undo). Thao tác bù, không xóa lịch sử.

    Thứ tự:
    1. khóa dòng WorkOrder; không có lệnh: 404. Đọc sự kiện gốc: OperationEvent `MOVE`
       mới nhất của lệnh có `cause = ORDER` (kèm cờ bị bù); rồi khóa block (gồm block
       ô nguồn của sự kiện gốc, id tăng dần) và dòng Container (`_lock_order`);
    2. điều kiện 1-5 (`order_rules.undo_error`): lệnh `DONE` loại `TRANSFER`/
       `RESHUFFLE`; có sự kiện gốc chưa bị bù; người gọi là tác nhân của sự kiện gốc;
       còn trong `MIS_UNDO_WINDOW_SECONDS` (`clock.now()` so với `occurred_at`); không
       lệnh nào phụ thuộc nó đã bắt đầu. Rồi RTG không đang làm lệnh khác
       (`_busy_with`). Sai: 409 `UNDO_NOT_ALLOWED` kèm câu;
    3. `yard.undo_move`: kiểm "chưa ai chạm" trong khóa block, rồi đưa container về ô
       nguồn, ghi OperationEvent `MOVE` `cause = UNDO`, `reverses_id` = sự kiện gốc,
       cùng lệnh/thiết bị của sự kiện gốc (409 `UNDO_NOT_ALLOWED` khi không đạt);
    4. `DONE → IN_PROGRESS` qua `_apply_transition(undo=True)`: `version` + 1, claim
       `RESERVED` ở ô đích cũ tạo lại (`target*`, `target_version` giữ nguyên),
       `started_by`/`started_at` giữ nguyên, nhật ký `WORK_ORDER_UNDO` kèm
       `reverses_id`;
    5. `yard.mark_leaving`: claim nguồn lại mang `leaving_order_id` = lệnh; lệnh giữ
       chỗ tựa lên ô nguồn (nếu có) bị tạm dừng `HC_2` như lúc tạo lệnh.
    Tất cả trong transaction của `@entrypoint`: bị từ chối ở bước nào cũng không ghi gì.
    """
    require_transaction()
    locked = (
        WorkOrder.objects.select_for_update()
        .filter(pk=order_id)
        .values_list("pk", flat=True)
        .first()
    )
    if locked is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    original = audit_services.latest_order_event(
        order_id,
        kind=EventKind.MOVE,
        cause=EventCause.ORDER,
    )
    source = None if original is None else original.source
    order = _lock_order(order_id, [] if source is None else [source.slot])
    error = order_rules.undo_error(
        order_rules.OrderStatus(order.status),
        order_rules.OrderKind(order.kind),
        original=(
            None
            if original is None
            else order_rules.UndoOriginal(
                actor_id=original.actor_id,
                occurred_at=original.occurred_at,
                reversed=original.reversed,
            )
        ),
        actor_id=actor.id if actor.kind is ActorKind.USER else None,
        now=clock.now(),
        window_seconds=settings.MIS_UNDO_WINDOW_SECONDS,
        dependents=_undo_dependents(order),
    )
    if error is not None:
        raise _undo_refused(error)
    assert original is not None  # `undo_error` đã từ chối khi không có sự kiện gốc.
    if (busy := _busy_with(order)) is not None:
        # Sau "Hoàn thành" lái RTG đã "Bắt đầu" lệnh khác: một RTG chỉ một lệnh
        # `IN_PROGRESS` (như `start_core`).
        rtg = catalog_services.equipment_by_ids([order.rtg_id])[order.rtg_id]
        raise _undo_refused(
            order_rules.UNDO_RTG_BUSY.format(rtg=rtg.code, code=busy),
        )
    yard_services.undo_move(
        actor,
        container_id=order.container_id,
        original_event_id=original.id,
        order=original.order,
    )
    try:
        outcome = _apply_transition(
            actor,
            order,
            order_rules.OrderStatus.IN_PROGRESS,
            action=ACTION_WORK_ORDER_UNDO,
            reason="",
            undo=True,
            extra_after={UNDO_REVERSES_KEY: original.id},
        )
    except DomainError as refused:
        # Ô đích cũ không giữ lại được (HC, ô vừa bị giữ): hoàn tác không đạt.
        if refused.code not in {ErrorCode.SLOT_TAKEN, ErrorCode.HC_VIOLATION}:
            raise
        raise _undo_refused(refused.message) from refused
    leaving = yard_services.mark_leaving(order.pk, order.container_id)
    _suspend_orphaned(actor, order, leaving)
    return CabinUndoResult(order=_summary(outcome.order))


@entrypoint
def undo_order(actor: Actor, order_id: int) -> CabinUndoResult:
    """Vỏ `@entrypoint` của `undo_core`."""
    return undo_core(actor, order_id)


# ---------------------------------------------------------------------------
# Báo sự cố, "Cần xử lý", chọn ô mới (story 4.7 phần A; FR-15, AD-9, UX-DR52).
# ---------------------------------------------------------------------------

ACTION_WORK_ORDER_RETARGET = "WORK_ORDER_RETARGET"
# 409 `ORDER_BLOCKED` khi ô mới tựa lên ô giữ chỗ của một lệnh đang tạm dừng.
RETARGET_CASCADE_MESSAGE = "Ô {slot} phụ thuộc lệnh {code} đang tạm dừng. Chọn ô khác."


@dataclass(frozen=True, slots=True)
class IncidentResult:
    """Kết quả 200 của "Báo sự cố" (`IncidentOut`): lệnh sau khi tạm dừng."""

    order: WorkOrderSummary


def report_incident_core(
    actor: Actor,
    order_id: int,
    kind: order_rules.IncidentKind,
    note: str | None,
    guard: order_rules.CabinGuard,
) -> IncidentResult:
    """Lái RTG báo sự cố ở cabin (hàm lõi; POST /api/work-orders/{id}/incident).

    Ghi chú qua `clean_incident_note` trước mọi khóa (`OTHER` thiếu ghi chú, hay ghi
    chú quá 500 ký tự: 422 `VALIDATION_ERROR` ở `note`). Rồi, theo mẫu `complete_core`:
    1. khóa như các lõi khác; không có lệnh: 404;
    2. người gọi không có phân công ca hiện tại trên `rtg_id`, cũng không phải
       `started_by`: 403;
    3. lệnh không ở `RELEASED`/`IN_PROGRESS`, hay sự cố "Ô đích đã có container" cho
       loại lệnh không có ô đích trong bãi (`LOAD`, `YARD_OUT`): 409
       `INVALID_TRANSITION`;
    4. giá trị bảo vệ lệch: 409 `TARGET_CHANGED`.
    Ghi qua `suspend_core([lệnh], Reason(INCIDENT_*, {note}))`: lệnh `SUSPENDED`, lan
    `CASCADE` sang lệnh phụ thuộc, nhật ký `WORK_ORDER_SUSPEND` (tác nhân là người
    báo). Claim `RESERVED` giữ nguyên. Bị từ chối thì không ghi gì."""
    require_transaction()
    kind = order_rules.IncidentKind(kind)
    text, problems = order_rules.clean_incident_note(kind, note)
    if problems:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={order_rules.NOTE: problems},
        )
    order = _lock_order(order_id)
    started_by_me = actor.kind is ActorKind.USER and order.started_by_id == actor.id
    if not (started_by_me or _has_current_assignment(actor, order)):
        raise DomainError(ErrorCode.PERMISSION_DENIED, NOT_YOUR_ORDER)
    if error := order_rules.incident_error(order_rules.OrderStatus(order.status)):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if error := order_rules.incident_kind_error(
        order_rules.OrderKind(order.kind),
        kind,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    _refuse_changed_target(order, guard)
    suspend_core([order.pk], order_rules.incident_reason(kind, text), actor=actor)
    # `suspend_core` ghi trên object khác (khóa lại qua `_lock_orders_nowait`).
    order = WorkOrder.objects.get(pk=order.pk)
    return IncidentResult(order=_summary(_view(order)))


@entrypoint
def report_incident(
    actor: Actor,
    order_id: int,
    kind: order_rules.IncidentKind,
    note: str | None,
    guard: order_rules.CabinGuard,
) -> IncidentResult:
    """Vỏ `@entrypoint` của `report_incident_core`."""
    return report_incident_core(actor, order_id, kind, note, guard)


@dataclass(frozen=True, slots=True)
class AttentionItem:
    """Một mục "Cần xử lý" (`AttentionItemOut`): lệnh (dòng hàng đợi), loại mục, câu
    lý do, hành động, số lệnh đang tạm dừng theo nó (mục `CASCADE{lệnh}`)."""

    order: QueueRow
    kind: order_rules.AttentionKind
    reason: str
    action: order_rules.AttentionAction
    cascade_count: int


@dataclass(frozen=True, slots=True)
class AttentionList:
    """Danh sách "Cần xử lý" đã sắp và số mục."""

    items: list[AttentionItem]
    count: int


def list_attention() -> AttentionList:
    """Danh sách "Cần xử lý" (`GET /api/work-orders/attention`; D1). Chỉ đọc.

    Mỗi lệnh đang hoạt động tối đa một mục (`order_rules.attention_of`): tạm dừng vì lý
    do riêng (`SUSPENDED`), bị chặn lúc phát hành (`BLOCKED`), đã phát hành chưa có RTG
    (`NO_RTG`). Sắp theo nhóm `SUSPENDED`, `BLOCKED`, `NO_RTG`; trong nhóm, mục mới
    trước (`updated_at` giảm, rồi id giảm). `cascade_count`: số lệnh mang mục
    `CASCADE{lệnh}` trong `suspend_reasons`. Dùng lại `_sorted_active`/`_queue_rows`:
    số câu SQL không tăng theo số lệnh."""
    orders, ordered = _sorted_active()
    cascade_counts: dict[int, int] = {}
    for order in orders.values():
        for reason in order_rules.reasons_from_json(order.suspend_reasons):
            root = reason.root
            if reason.code is order_rules.ReasonCode.CASCADE and root is not None:
                cascade_counts[root] = cascade_counts.get(root, 0) + 1
    found: list[tuple[queue_rules.QueueEntry, WorkOrder, order_rules.Attention]] = []
    for entry in ordered:
        order = orders[entry.item.id]
        attention = order_rules.attention_of(
            order_rules.OrderStatus(order.status),
            kind=order_rules.OrderKind(order.kind),
            rtg_id=order.rtg_id,
            blocked=order_rules.blocked_from_json(order.blocked_reason),
            reasons=order_rules.reasons_from_json(order.suspend_reasons),
        )
        if attention is not None:
            found.append((entry, order, attention))
    found.sort(key=lambda item: (item[1].updated_at, item[1].pk), reverse=True)
    found.sort(key=lambda item: order_rules.ATTENTION_RANK[item[2].kind])
    rows = _queue_rows([entry for entry, _, _ in found], orders)
    items = [
        AttentionItem(
            order=row,
            kind=attention.kind,
            reason=queue_rules.attention_text(attention),
            action=attention.action,
            cascade_count=cascade_counts.get(order.pk, 0),
        )
        for row, (_, order, attention) in zip(rows, found, strict=True)
    ]
    return AttentionList(items=items, count=len(items))


def _retarget_error(order: WorkOrder) -> str | None:
    """Luật "Sửa ô đích" (`order_rules.retarget_error`) trên một dòng lệnh."""
    return order_rules.retarget_error(
        order_rules.OrderStatus(order.status),
        kind=order_rules.OrderKind(order.kind),
    )


ORDER_IN_UNRELEASED_PLAN = (
    "Lệnh {code} thuộc kế hoạch tàu {plan} và chưa phát hành; sửa ô đích ở màn Kế "
    "hoạch tàu."
)


def _unreleased_plan_row_error(order: WorkOrder) -> str | None:
    """Câu 409 khi "Sửa ô đích" ngoài màn D3 một dòng chưa phát hành của kế hoạch tàu
    (kể cả kế hoạch thay thế đang mở, dòng chưa giữ ô nào); None khi không. Dòng đó chỉ
    sửa qua `retarget_plan_item_core`, nơi kiểm trạng thái kế hoạch, kế hoạch thay thế
    và gỡ cảnh báo của dòng (đối xứng với `PLAN_ITEM_RELEASED`)."""
    if (
        order.vessel_plan_id is None
        or order_rules.OrderStatus(order.status) not in order_rules.UNRELEASED
    ):
        return None
    plan_code = VesselPlan.objects.values_list("code", flat=True).get(
        pk=order.vessel_plan_id,
    )
    return ORDER_IN_UNRELEASED_PLAN.format(code=order.code, plan=plan_code)


def _retargetable_order(order_id: int) -> WorkOrder:
    """Lệnh của bộ chọn ô "Sửa ô đích" (đọc không khóa): không có thì 404; không sửa ô
    đích được (cùng luật với lúc ghi: lệnh đã `DONE`/`CANCELLED`, loại không có ô đích
    trong bãi, dòng chưa phát hành của kế hoạch tàu) thì 409 `INVALID_TRANSITION`."""
    order = WorkOrder.objects.filter(pk=order_id).first()
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if error := _retarget_error(order) or _unreleased_plan_row_error(order):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    return order


def _leaves_source(order: WorkOrder) -> bool:
    return order_rules.OrderKind(order.kind) in order_rules.LEAVING_KINDS


def _unplaced(order: WorkOrder) -> bool:
    """Lệnh đưa container vào bãi (`DISCHARGE`, `YARD_IN`) mà container chưa vào bãi:
    bộ chọn ô không có ô nguồn (retro Epic 6 B1). Đọc không khóa."""
    return not _leaves_source(order) and not yard_services.occupied_slots(
        [order.container_id],
    )


STARTED_OUTSIDE_RTG_BLOCKS = (
    "Lệnh đã bắt đầu nên vẫn do {rtg} làm, nhưng {rtg} không phụ trách block {block}. "
    'Lưu ô xong, bấm "Chuyển RTG" ở Hàng đợi để giao lệnh cho RTG khác.'
)


def _started_rtg_warning(order: WorkOrder, block_code: str) -> str | None:
    """Cảnh báo của bộ chọn ô "Sửa ô đích": lệnh dỡ tàu, hạ bãi đã bắt đầu giữ RTG dù ô
    sang block khác (AD-9, `_repick_rtg_after_retarget`), nên báo khi RTG đó không phụ
    trách block của ô, kèm bước "Chuyển RTG" (lưu ô rồi thì `reassign_core` cho chuyển).
    Không chặn việc chọn (người dùng chốt 15/12/2026). None khi không cần báo. Đọc không
    khóa."""
    if order.rtg_id is None:
        return None
    rtg = catalog_services.equipment_by_ids([order.rtg_id])[order.rtg_id]
    if not _started_outside_rtg(order, block_code, rtg):
        return None
    return STARTED_OUTSIDE_RTG_BLOCKS.format(rtg=rtg.code, block=block_code)


def list_target_slots(
    order_id: int,
    block_code: str,
    bay: int,
) -> yard_services.BayEvaluation | yard_services.UnplacedBayEvaluation:
    """Bộ chọn ô của "Sửa ô đích" (GET /api/work-orders/{id}/target-slots): như
    `list_transfer_slots` nhưng cho lệnh có sẵn (`yard.evaluate_order_slots`: bỏ claim
    `RESERVED` của chính lệnh; ô nguồn đánh dấu đang rời chỉ khi loại lệnh thuộc
    `LEAVING_KINDS`), cộng lý do "ô phía dưới giữ chỗ cho lệnh đang tạm dừng" (không
    tính lệnh chỉ dừng theo chính lệnh này). Lệnh dỡ tàu, hạ bãi có container chưa vào
    bãi (`_unplaced`): không có ô nguồn (`yard.evaluate_unplaced_order_slots`). Không có
    lệnh: 404; lệnh không sửa ô đích được (`_retargetable_order`), hay lệnh lấy
    container khỏi ô mà container không nằm trong bãi: 409 `INVALID_TRANSITION`; block
    hay bay sai: 422 ở `block`/`bay`. Mỗi ô kèm cảnh báo RTG (`_started_rtg_warning`).
    Chỉ đọc."""
    order = _retargetable_order(order_id)
    evaluation: yard_services.BayEvaluation | yard_services.UnplacedBayEvaluation
    if _unplaced(order):
        evaluation = yard_services.evaluate_unplaced_order_slots(
            order.pk,
            order.container_id,
            block_code,
            bay,
        )
    else:
        evaluation = yard_services.evaluate_order_slots(
            order.pk,
            order.container_id,
            block_code,
            bay,
            leaving=_leaves_source(order),
        )
    paused = _paused_codes(
        (slot.rests_on for slot in evaluation.slots),
        exclude=frozenset({order.pk}),
    )
    warning = _started_rtg_warning(order, evaluation.block_code)
    return replace(
        evaluation,
        slots=tuple(
            replace(_with_paused_below(slot, paused), warning=warning)
            for slot in evaluation.slots
        ),
    )


def check_target_slot(order_id: int, slot: str) -> yard_services.SlotEvaluation:
    """Một mã ô gõ tay của bộ chọn ô "Sửa ô đích" (GET …/target-slots/check): parse qua
    `Slot` (sai dạng: 422 ở `slot`), rồi đánh giá như `list_target_slots`."""
    target = _parse_slot(slot, SLOT_FIELD)
    order = _retargetable_order(order_id)
    if _unplaced(order):
        evaluation = yard_services.evaluate_unplaced_order_slot(
            order.pk,
            order.container_id,
            target,
            field=SLOT_FIELD,
        )
    else:
        evaluation = yard_services.evaluate_order_slot(
            order.pk,
            order.container_id,
            target,
            leaving=_leaves_source(order),
            field=SLOT_FIELD,
        )
    return replace(
        _with_paused_below(
            evaluation,
            _paused_codes([evaluation.rests_on], exclude=frozenset({order.pk})),
        ),
        warning=_started_rtg_warning(order, target.block_code),
    )


def _refuse_same_slot_violations(order: WorkOrder, slot: Slot) -> None:
    """Chọn lại đúng ô đích hiện tại: `reserve` giữ nguyên claim mà không kiểm, nên kiểm
    lại ở đây như `reserve` kiểm ô mới (`yard.reservation_violations`): HC-1 thì 409
    `SLOT_TAKEN`, vi phạm khác thì 409 `HC_VIOLATION` kèm `hc_violations`."""
    violations = yard_services.reservation_violations(
        order.pk,
        order.container_id,
        slot,
    )
    if any(violation.code is HcCode.HC_1 for violation in violations):
        raise DomainError(
            ErrorCode.SLOT_TAKEN,
            yard_services.SLOT_TAKEN_MESSAGE.format(slot=slot),
        )
    if violations:
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            " ".join(violation.message for violation in violations),
            hc_violations=[
                {"code": violation.code.value, "message": violation.message}
                for violation in violations
            ],
        )


# Tên người đổi ô đích khi tác nhân không phải tài khoản và không có nhãn (SYSTEM).
SYSTEM_NAME = "Hệ thống"


def _actor_name(actor: Actor) -> str:
    """Tên hiển thị của tác nhân cho dòng "Ô đích đổi" trên cabin: tên tài khoản (chưa
    có tên thì tên đăng nhập); không phải tài khoản thì nhãn của tác nhân, hoặc "Hệ
    thống"."""
    brief = (
        identity_services.user_brief(actor.id) if actor.kind is ActorKind.USER else None
    )
    if brief is not None:
        return brief.display_name
    return actor.label or SYSTEM_NAME


def _record_target_change(
    actor: Actor,
    order: WorkOrder,
    *,
    status: order_rules.OrderStatus,
    old: Slot | None,
) -> bool:
    """Ghi lần đổi ô đích chưa xem lên `order` (chưa lưu; story 4.8) khi lệnh đang ở
    `RECORDS_TARGET_CHANGE` lúc đổi và có ô cũ: đã có lần đổi chưa xem thì giữ `from`
    (ô Lái RTG đã biết), chỉ cập nhật người đổi và lúc đổi; ô mới trùng `from` (đổi về
    ô Lái RTG đã biết) thì xóa `target_change`. Trả True khi có ghi."""
    if status not in order_rules.RECORDS_TARGET_CHANGE or old is None:
        return False
    previous = order.target_change or {}
    known = previous.get(CHANGE_FROM) or str(old)
    if known == str(_target_slot(order)):
        # Đổi về đúng ô Lái RTG đã biết: không còn gì để xem.
        order.target_change = None
        return True
    order.target_change = {
        CHANGE_FROM: known,
        CHANGE_BY_ID: actor.id if actor.kind is ActorKind.USER else None,
        CHANGE_BY_NAME: _actor_name(actor),
        CHANGE_AT: clock.now().isoformat(),
    }
    return True


def _repick_rtg_after_retarget(order: WorkOrder, old: Slot | None) -> bool:
    """Ô đích vừa sang block khác: chọn lại RTG (`_pick_rtg`; chưa lưu) cho lệnh làm
    việc ở block đích (`DISCHARGE`, `YARD_IN`) đã phát hành mà chưa bắt đầu, không gán
    tay (AD-9, retro Epic 6 B1). Lệnh chưa phát hành chọn RTG lúc phát hành; lệnh đang
    làm giữ RTG (container có thể đang trên RTG; Điều độ tự chuyển qua
    `reassign_core`). Đổi RTG thì xóa `target_change` (Lái RTG mới chưa từng biết ô cũ,
    như `_recompute_rtg`). Trả True khi `rtg_id` đổi."""
    slot = _target_slot(order)
    if (
        order.rtg_pinned
        or order_rules.OrderKind(order.kind) in order_rules.SOURCE_BLOCK_KINDS
        or slot is None
        or (old is not None and old.block_code == slot.block_code)
        or not order_rules.released_not_started(
            order_rules.OrderStatus(order.status),
            None
            if order.suspended_from is None
            else order_rules.OrderStatus(order.suspended_from),
        )
    ):
        return False
    new_rtg = _pick_rtg(order)
    if new_rtg == order.rtg_id:
        return False
    order.rtg_id = new_rtg
    order.target_change = None
    return True


def retarget_core(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    actor: Actor,
    order_id: int,
    target: str,
    version: int,
    reason: str | None,
    *,
    extra_after: Mapping[str, object] | None = None,
    plan_item: bool = False,
) -> WorkOrderSummary:
    """Sửa ô đích của một lệnh chưa kết thúc (hàm lõi; POST
    /api/work-orders/{id}/retarget; "Chọn ô mới" của story 4.7, mở rộng ở 4.8). Bắt
    buộc lý do.

    Thứ tự:
    0. lý do qua `clean_reason` (thiếu: 422 `REASON_REQUIRED`; quá 500 ký tự: 422 ở
       `reason`), trước mọi khóa;
    1. `target` qua `Slot.parse` và `yard.check_slot_in_yard` (422 ở `target`);
    2. khóa lệnh, block (gồm block của ô mới), Container (`_lock_order`, AD-28); không
       có lệnh: 404;
    3. `version` cũ: 409 `STALE_VERSION`;
    4. lệnh đã `DONE`/`CANCELLED`, loại không có ô đích trong bãi (`LOAD`,
       `YARD_OUT`), hay dòng chưa phát hành của kế hoạch tàu khi không gọi từ màn D3
       (`plan_item`; `_unreleased_plan_row_error`): 409 `INVALID_TRANSITION`.
    Ghi:
    - `_set_target(ô mới, MANUAL)` (ô đổi thì `target_version` + 1): lệnh giữ claim
      (`HOLDS_TARGET`) thì claim dời theo; ô đã bị giữ thì 409 `SLOT_TAKEN`; vi phạm
      HC: 409 `HC_VIOLATION` kèm `hc_violations`. Lệnh `PLANNING` chưa giữ claim: chỉ
      ghi ô, HC kiểm lúc phát hành. Chọn lại đúng ô hiện tại thì kiểm lại ô đó
      (`_refuse_same_slot_violations`). Ô mới tựa lên ô giữ chỗ của một lệnh đang tạm
      dừng (chỉ xét `rests_on` của ô mới): 409 `ORDER_BLOCKED`.
    - Ô đổi thật, lệnh ở `RELEASED`/`IN_PROGRESS`/`SUSPENDED` và có ô cũ: ghi
      `target_change` (`_record_target_change`; giữ `from` của lần đổi chưa xem).
    - Ô sang block khác: chọn lại RTG cho lệnh dỡ tàu, hạ bãi chưa bắt đầu
      (`_repick_rtg_after_retarget`); đổi RTG thì không còn `target_change`.
    - `version` + 1; lệnh mất chỗ tựa (`orphaned`) bị tạm dừng `HC_2`.
    - Lệnh `SUSPENDED`: gỡ mọi lý do nhóm `CHOOSE_SLOT` qua `unsuspend_core`; hết lý do
      thì lệnh về `suspended_from` và mục `CASCADE` của nó ở lệnh khác được gỡ; lý do
      khác (vd. `HELD`) còn thì lệnh vẫn `SUSPENDED`. `INCIDENT_WRONG_POSITION` không
      bao giờ bị gỡ ở đây (story 4.9).
    - `plan_item` (sửa dòng kế hoạch tàu, story 6.3): gỡ `blocked_reason`
      `NO_FEASIBLE_SLOT`/HC của lệnh (`_clear_plan_block`) trước khi lưu.
    - Nhật ký `WORK_ORDER_RETARGET`: trước (ô cũ), sau (ô mới, trạng thái cuối) kèm
      `lifted_reasons` (mã các lý do vừa gỡ) và các khóa của `extra_after` (vd. mã kế
      hoạch khi sửa dòng kế hoạch tàu, story 6.3; không ghi đè khóa của nhật ký), lý
      do.
    Bị từ chối thì không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    slot = _parse_slot(target, TARGET_FIELD)
    yard_services.check_slot_in_yard(slot, TARGET_FIELD)
    order = _lock_order(order_id, [slot])
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    error = _retarget_error(order)
    if error is None and not plan_item:
        error = _unreleased_plan_row_error(order)
    if error:
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    status = order_rules.OrderStatus(order.status)
    lifted = order_rules.choose_slot_reasons(
        order_rules.reasons_from_json(order.suspend_reasons),
    )
    before = _audit_state(order)
    old = _target_slot(order)
    old_version = order.target_version
    if slot == old:
        _refuse_same_slot_violations(order, slot)
    orphaned = _set_target(order, slot, order_rules.TargetSource.MANUAL)
    # Chỉ xét lệnh giữ ô ngay dưới ô mới: lệnh phía trên khác (cạnh `RESHUFFLE`, lệnh
    # phục vụ) đang tạm dừng đã lan `CASCADE` sang lệnh này, nên lệnh chỉ ở lại Tạm
    # dừng sau khi gỡ lý do, không chặn việc chọn ô.
    rests_on = yard_services.reservation_rests_on(order.pk, slot)
    if (blocked := _cascade_from(rests_on, exclude={order.pk})) is not None:
        raise DomainError(
            ErrorCode.ORDER_BLOCKED,
            RETARGET_CASCADE_MESSAGE.format(
                slot=slot,
                code=str(blocked.params.get("root_code") or ""),
            ),
        )
    fields = ["version"]
    if order.target_version != old_version and _record_target_change(
        actor,
        order,
        status=status,
        old=old,
    ):
        fields.append("target_change")
    if _repick_rtg_after_retarget(order, old):
        fields += ["rtg", "target_change"]
    if plan_item and _clear_plan_block(order):
        fields.append("blocked_reason")
    order.version += 1
    _save(order, *fields)
    _suspend_orphaned(actor, order, orphaned)
    for item in lifted:
        root = order.pk if item.root is None else item.root
        unsuspend_core(order.pk, item.code, root, actor=actor)
    final = WorkOrder.objects.get(pk=order.pk)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_RETARGET,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=final.pk,
        object_code=final.code,
        before=before,
        after={
            **(extra_after or {}),
            **_audit_state(final),
            "lifted_reasons": [item.code.value for item in lifted],
        },
        reason=clean,
    )
    return _summary(_view(final))


@entrypoint
def retarget_order(
    actor: Actor,
    order_id: int,
    target: str,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """Vỏ `@entrypoint` của `retarget_core`."""
    return retarget_core(actor, order_id, target, version, reason)


# ---------------------------------------------------------------------------
# Chuyển RTG, hủy lệnh, "Đã xem" ô đích đổi (story 4.8 phần A; FR-12c, AD-9,
# UX-DR19), "Tiếp tục lệnh" (retro Epic 6 B4).
# ---------------------------------------------------------------------------

ACTION_WORK_ORDER_REASSIGN = "WORK_ORDER_REASSIGN"
ACTION_WORK_ORDER_RESUME = "WORK_ORDER_RESUME"
ACTION_WORK_ORDER_TARGET_ACK = "WORK_ORDER_TARGET_ACK"


def _lock_order_row(order_id: int) -> WorkOrder:
    """Khóa riêng dòng WorkOrder (`FOR UPDATE`; bước đầu của AD-28, không khóa block hay
    Container vì thao tác không đụng claim). Không có lệnh: 404."""
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return order


def _outside_current_rtg(order: WorkOrder) -> bool:
    """`_started_outside_rtg` với ô đích và RTG đang lưu của lệnh. Đọc không khóa."""
    if order.rtg_id is None or not order_rules.started(
        order_rules.OrderStatus(order.status),
        _suspended_from(order),
    ):
        return False
    slot = _target_slot(order)
    return _started_outside_rtg(
        order,
        None if slot is None else slot.block_code,
        catalog_services.equipment_by_ids([order.rtg_id])[order.rtg_id],
    )


def reassign_core(
    actor: Actor,
    order_id: int,
    rtg_id: int,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """Chuyển lệnh sang RTG khác (hàm lõi; POST /api/work-orders/{id}/reassign). Bắt
    buộc lý do. Không đòi RTG mới phụ trách block làm việc: Điều độ gán tay.

    Lệnh đã bắt đầu chỉ chuyển được khi là lệnh dỡ tàu, hạ bãi có ô đích ở block RTG
    hiện tại không phụ trách (`order_rules.started_outside_rtg`; chốt 17/12/2026).
    Chuyển xong, lệnh chưa bắt đầu lại. MIS không biết container còn trên xe hay đang
    treo trên cẩu: D5 nhắc Điều độ hỏi lái RTG cũ.

    Thứ tự:
    1. lý do qua `clean_reason` (422 `REASON_REQUIRED` / 422 ở `reason`), trước mọi
       khóa;
    2. khóa dòng lệnh (không có: 404), rồi dòng Equipment của RTG mới `FOR SHARE`
       (`catalog.share_equipment_rows`; AD-28: WorkOrder trước `catalog`);
    3. `version` cũ: 409 `STALE_VERSION`;
    4. lệnh đã kết thúc, hoặc đã bắt đầu (`IN_PROGRESS`, `SUSPENDED` có
       `suspended_from = IN_PROGRESS`) mà không thuộc trường hợp trên: 409
       `INVALID_TRANSITION` kèm câu (`order_rules.reassign_error`);
    5. `rtg_id` không có hoặc không phải RTG: 422 ở `rtg_id`; RTG không `ACTIVE`: 409
       `INVALID_TRANSITION` "RTG-0X không hoạt động.";
    6. trùng RTG hiện tại: 409 `INVALID_TRANSITION` "Lệnh đã ở RTG-0X.".
    Ghi: `rtg_id` mới, `rtg_pinned = True` (tính lại RTG bỏ qua lệnh này), xóa
    `target_change` (Lái RTG mới chưa từng biết ô cũ), `version` + 1, nhật ký
    `WORK_ORDER_REASSIGN` (trước/sau, lý do). Lệnh đã bắt đầu thì thêm: `IN_PROGRESS` về
    `RELEASED`, `SUSPENDED` vẫn tạm dừng với `suspended_from = RELEASED`
    (`order_rules.restarted_state`), xóa `started_by`, `started_at`. Ô đích và claim giữ
    nguyên (trước và sau đều là trạng thái giữ ô, nên không khóa block). Bị từ chối thì
    không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    order = _lock_order_row(order_id)
    rtg = catalog_services.share_equipment_rows([rtg_id]).get(rtg_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    status = order_rules.OrderStatus(order.status)
    suspended_from = _suspended_from(order)
    if error := order_rules.reassign_error(
        status,
        suspended_from,
        outside_rtg=_outside_current_rtg(order),
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if rtg is None or rtg.type is not equipment_rules.EquipmentType.RTG:
        message = (
            order_rules.RTG_MISSING
            if rtg is None
            else order_rules.NOT_AN_RTG.format(code=rtg.code)
        )
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={order_rules.RTG_ID: [message]},
        )
    if rtg.status is not equipment_rules.EquipmentStatus.ACTIVE:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            order_rules.RTG_NOT_ACTIVE.format(rtg=rtg.code),
        )
    if order.rtg_id == rtg.id:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            order_rules.REASSIGN_SAME_RTG.format(rtg=rtg.code),
        )
    before = _audit_state(order)
    order.rtg_id = rtg.id
    order.rtg_pinned = True
    order.target_change = None
    order.version += 1
    fields = ["rtg", "rtg_pinned", "target_change", "version"]
    if order_rules.started(status, suspended_from):
        state = order_rules.restarted_state(status, suspended_from)
        order.status = state.status.value
        order.suspended_from = (
            None if state.suspended_from is None else state.suspended_from.value
        )
        order.started_by_id = None
        order.started_at = None
        fields += ["status", "suspended_from", "started_by", "started_at"]
    _save(order, *fields)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_REASSIGN,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
        reason=clean,
    )
    return _summary(_view(order))


@entrypoint
def reassign_order(
    actor: Actor,
    order_id: int,
    rtg_id: int,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """Vỏ `@entrypoint` của `reassign_core`."""
    return reassign_core(actor, order_id, rtg_id, version, reason)


@entrypoint
def cancel_work_order(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """Hủy lệnh từ API (POST /api/work-orders/{id}/cancel): `cancel_order_core` (lý do
    bắt buộc, nhả claim, gỡ đánh dấu lấy đi, lệnh tựa lên ô bị `HC_2`, gỡ `CASCADE`,
    xóa `target_change`, nhật ký `WORK_ORDER_CANCEL`), trả lệnh cho `WorkOrderOut`."""
    return _summary(cancel_order_core(actor, order_id, version, reason).order)


def resume_core(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """ "Tiếp tục lệnh" ở Hàng đợi (hàm lõi; POST /api/work-orders/{id}/resume; retro
    Epic 6 B4): gỡ sự cố "Khác" mà Lái RTG đã báo, khi người ngoài hiện trường xử lý xong.
    Các lý do tạm dừng khác có cách gỡ riêng (chọn ô mới, sửa tồn bãi, tự gỡ).

    Thứ tự:
    1. lý do qua `clean_reason` (422 `REASON_REQUIRED` / 422 ở `reason`), trước mọi
       khóa;
    2. khóa dòng lệnh (không có: 404); `version` cũ: 409 `STALE_VERSION`;
    3. lệnh không `SUSPENDED`, hay không có mục `INCIDENT_OTHER` của chính nó: 409
       `INVALID_TRANSITION` kèm câu (`order_rules.resume_error`).
    Ghi: `unsuspend_core` (lệnh hết lý do thì về trạng thái trước khi tạm dừng và lệnh
    phụ thuộc được gỡ `CASCADE`; còn lý do khác thì vẫn `SUSPENDED`), rồi nhật ký
    `WORK_ORDER_RESUME` kèm lý do. Bị từ chối thì không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    order = _lock_order_row(order_id)
    if order.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    reasons = order_rules.reasons_from_json(order.suspend_reasons)
    status = order_rules.OrderStatus(order.status)
    if error := order_rules.resume_error(status, reasons):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    before = _audit_state(order)
    for item in order_rules.resumable_reasons(reasons):
        unsuspend_core(order.pk, item.code, item.root or order.pk, actor=actor)
    final = WorkOrder.objects.get(pk=order.pk)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_RESUME,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=final.pk,
        object_code=final.code,
        before=before,
        after=_audit_state(final),
        reason=clean,
    )
    return _summary(_view(final))


@entrypoint
def resume_work_order(
    actor: Actor,
    order_id: int,
    version: int,
    reason: str | None,
) -> WorkOrderSummary:
    """Vỏ `@entrypoint` của `resume_core`."""
    return resume_core(actor, order_id, version, reason)


def ack_target_core(
    actor: Actor,
    order_id: int,
    target_version: int,
) -> WorkOrderSummary:
    """Lái RTG bấm "Đã xem" lần đổi ô đích (hàm lõi; POST
    /api/work-orders/{id}/ack-target).

    Thứ tự:
    1. khóa dòng lệnh; không có lệnh: 404;
    2. người gọi không có phân công ca hiện tại trên `rtg_id`, cũng không phải người đã
       bấm "Bắt đầu" (`started_by`; như "Hoàn thành"): 403;
    3. `target_version` lệch: 409 `TARGET_CHANGED` (ô đích lại vừa đổi), kiểm trước
       bước 4 nên cả khi lệnh không có lần đổi chưa xem;
    4. có `target_change`: xóa, nhật ký `WORK_ORDER_TARGET_ACK`; không có thì 200,
       không ghi gì. `version` không đổi (thao tác của Điều độ không bị `STALE_VERSION`)."""
    require_transaction()
    order = _lock_order_row(order_id)
    started_by_me = actor.kind is ActorKind.USER and order.started_by_id == actor.id
    if not (started_by_me or _has_current_assignment(actor, order)):
        raise DomainError(ErrorCode.PERMISSION_DENIED, NOT_YOUR_ORDER)
    if order.target_version != target_version:
        raise DomainError(ErrorCode.TARGET_CHANGED)
    if order.target_change is not None:
        before = _audit_state(order)
        _clear_target_change(order)
        audit_services.record(
            actor,
            action=ACTION_WORK_ORDER_TARGET_ACK,
            object_type=AUDIT_OBJECT_WORK_ORDER,
            object_id=order.pk,
            object_code=order.code,
            before=before,
            after=_audit_state(order),
        )
    return _summary(_view(order))


@entrypoint
def ack_target(
    actor: Actor,
    order_id: int,
    target_version: int,
) -> WorkOrderSummary:
    """Vỏ `@entrypoint` của `ack_target_core`."""
    return ack_target_core(actor, order_id, target_version)


# ---------------------------------------------------------------------------
# Tính lại RTG khi RTG chuyển bảo trì, về hoạt động hoặc đổi block phụ trách (story
# 4.10; FR-03, AD-4, AD-9, AD-28). Hai hàm lõi của thiết bị khóa lệnh, hai hook gọi
# `_recompute_rtgs`.
# ---------------------------------------------------------------------------

ACTION_WORK_ORDER_RTG_RECOMPUTE = "WORK_ORDER_RTG_RECOMPUTE"


def _status_scope(
    rtg_id: int,
    status: equipment_rules.EquipmentStatus,
) -> order_rules.RtgRecompute:
    """Phạm vi tính lại khi RTG `rtg_id` chuyển sang `status`: bảo trì thì lệnh của RTG
    đó; hoạt động thì lệnh chưa có RTG ở các block RTG đó phụ trách (đọc sau khóa
    `(RTG_ASSIGNMENT, 0)`, nên tập block không đổi tới hết transaction)."""
    if equipment_rules.EquipmentStatus(status) is (
        equipment_rules.EquipmentStatus.MAINTENANCE
    ):
        return order_rules.RtgRecompute(
            event=order_rules.RtgEvent.MAINTENANCE,
            rtg_id=rtg_id,
        )
    return order_rules.RtgRecompute(
        event=order_rules.RtgEvent.ACTIVE,
        rtg_id=rtg_id,
        blocks=frozenset(
            block.id
            for block in catalog_services.list_block_rtgs()
            if block.rtg_id == rtg_id
        ),
    )


def _blocks_scope(
    block_rtgs: Mapping[int, tuple[int | None, int | None]],
) -> order_rules.RtgRecompute:
    """Phạm vi tính lại khi các block trong `block_rtgs` đổi RTG phụ trách."""
    return order_rules.RtgRecompute(
        event=order_rules.RtgEvent.BLOCKS,
        blocks=frozenset(block_rtgs),
    )


def _recompute_matches(
    scope: order_rules.RtgRecompute,
    orders: Iterable[WorkOrder],
) -> list[WorkOrder]:
    """Các lệnh trong `orders` thuộc tập cần tính lại của `scope`
    (`order_rules.needs_rtg_recompute`), theo id tăng. Block làm việc chỉ đọc khi sự
    kiện cần (`ACTIVE`, `BLOCKS`)."""
    orders = sorted(orders, key=lambda order: order.pk)
    work_blocks = (
        {}
        if scope.event is order_rules.RtgEvent.MAINTENANCE
        else _work_block_ids(orders)
    )
    return [
        order
        for order in orders
        if order_rules.needs_rtg_recompute(
            scope,
            status=order_rules.OrderStatus(order.status),
            suspended_from=(
                None
                if order.suspended_from is None
                else order_rules.OrderStatus(order.suspended_from)
            ),
            rtg_id=order.rtg_id,
            pinned=order.rtg_pinned,
            work_block=work_blocks.get(order.pk),
        )
    ]


def _recompute_candidates(scope: order_rules.RtgRecompute) -> set[int]:
    """Id các lệnh thuộc tập cần tính lại của `scope`, đọc không khóa (lọc thô bằng SQL
    rồi lọc đúng bằng `_recompute_matches`)."""
    rows = WorkOrder.objects.filter(
        status__in=[status.value for status in order_rules.ACTIVE],
    )
    if scope.event is order_rules.RtgEvent.MAINTENANCE:
        rows = rows.filter(rtg_id=scope.rtg_id)
    else:
        rows = rows.filter(
            rtg_pinned=False,
            status__in=[
                order_rules.OrderStatus.RELEASED.value,
                order_rules.OrderStatus.SUSPENDED.value,
            ],
        )
        if scope.event is order_rules.RtgEvent.ACTIVE:
            rows = rows.filter(rtg__isnull=True)
    return {order.pk for order in _recompute_matches(scope, rows)}


def _lock_recompute_orders(scope: order_rules.RtgRecompute) -> dict[int, WorkOrder]:
    """Lượt khóa một (AD-28, `common/locks.py` bước 1c): khóa dòng các lệnh đọc được
    của tập cần tính lại (`_recompute_candidates`), `FOR UPDATE` theo id tăng; bên gọi
    làm việc này trước khi khóa dòng Equipment."""
    ids = sorted(_recompute_candidates(scope))
    if not ids:
        return {}
    return {
        order.pk: order
        for order in WorkOrder.objects.select_for_update()
        .filter(pk__in=ids)
        .order_by("pk")
    }


def _lock_recompute_extra(
    scope: order_rules.RtgRecompute,
    locked: Mapping[int, WorkOrder],
) -> dict[int, WorkOrder]:
    """Lượt khóa hai, sau khi đã giữ Equipment `FOR UPDATE` và ghi `catalog`: đọc lại
    tập cần tính lại; lệnh mới xuất hiện (vd. một lần phát hành vừa chọn RTG rồi
    commit) thì khóa NOWAIT (`_lock_orders_nowait`; bận thì `@entrypoint` chạy lại cả
    lời gọi). Trả mọi lệnh đã khóa của hai lượt."""
    extra = _recompute_candidates(scope) - set(locked)
    return {**locked, **_lock_orders_nowait(extra)}


def _recompute_rtgs(
    actor: Actor,
    scope: order_rules.RtgRecompute,
    orders: Mapping[int, WorkOrder],
) -> None:
    """Tính lại RTG cho các lệnh đã khóa `orders` còn thuộc tập của `scope` (lọc lại
    theo dữ liệu trong khóa: lệnh vừa `IN_PROGRESS` hay vừa được chuyển RTG thì bỏ).
    Không lấy khóa dòng nào mới ngoài Equipment `FOR SHARE` của lần chọn RTG."""
    for order in _recompute_matches(scope, orders.values()):
        _recompute_rtg(actor, order)


def _recompute_rtg(actor: Actor, order: WorkOrder) -> None:
    """Tính lại RTG của một lệnh đã khóa.

    Lệnh gán tay (chỉ có trong tập khi RTG của nó chuyển bảo trì) bỏ pin. RTG mới: lệnh
    chưa phát hành không có RTG (chọn lúc phát hành); lệnh đã phát hành chọn qua
    `_pick_rtg` (đọc trạng thái và RTG phụ trách mới, cùng transaction). Chỉ ghi khi
    `rtg_id` hoặc `rtg_pinned` đổi: `rtg_id` mới (có thể rỗng), `rtg_pinned`, xóa
    `target_change` khi đổi RTG (Lái RTG mới chưa từng biết ô cũ), `version` + 1, nhật
    ký `WORK_ORDER_RTG_RECOMPUTE` (trước/sau, không lý do)."""
    unpin = order.rtg_pinned
    status = order_rules.OrderStatus(order.status)
    before = _audit_state(order)
    order.rtg_pinned = False
    new_rtg = None if status in order_rules.UNRELEASED else _pick_rtg(order)
    if new_rtg == order.rtg_id and not unpin:
        return
    fields = ["rtg", "rtg_pinned", "version"]
    if new_rtg != order.rtg_id:
        order.rtg_id = new_rtg
        order.target_change = None
        fields.append("target_change")
    order.version += 1
    _save(order, *fields)
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_RTG_RECOMPUTE,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
    )


# ---------------------------------------------------------------------------
# Sửa tồn bãi (story 4.9 phần A; FR-15, AD-4, NFR-06): dời container sang ô khác, ghi
# nhận container đang nằm ở một ô, gỡ container khỏi bãi.
# ---------------------------------------------------------------------------

ACTION_INVENTORY_CORRECT = "INVENTORY_CORRECT"
# Giai đoạn mà "Ghi nhận" (`PLACE`) nhận: container chờ vào bãi hoặc đang trong bãi.
_PLACEABLE_STAGES = frozenset({Stage.EXPECTED, Stage.IN_YARD})


@dataclass(frozen=True, slots=True)
class InventoryCorrection:
    """Kết quả 200 của sửa tồn bãi (`InventoryCorrectionOut`): kiểu sửa, số container
    (dạng lưu), ô trước và sau (None khi container không ở ô nào), mã các lệnh vừa bị
    tạm dừng, các lệnh vừa được gỡ lý do "Container không đúng vị trí", và các lệnh đưa
    container vào bãi vừa bị hủy vì container đã ở trong bãi (retro Epic 6 B5)."""

    kind: correction_rules.CorrectionKind
    container_number: str
    from_slot: Slot | None
    to_slot: Slot | None
    suspended: tuple[str, ...]
    resumed: tuple[str, ...]
    cancelled: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _CorrectionInput:
    """Đầu vào đã kiểm của sửa tồn bãi (bước 2, trước mọi khóa)."""

    kind: correction_rules.CorrectionKind
    number: str
    slot: Slot | None
    expected: Slot | None


def _parse_correction(
    kind: correction_rules.CorrectionKind,
    container_number: str,
    slot: str | None,
    expected_slot: str | None,
) -> _CorrectionInput:
    """Bước 2 (chỉ đọc, không khóa): số container qua ISO 6346, trường thừa/thiếu theo
    kiểu sửa, mã ô qua `Slot.parse`; mọi lỗi gom thành một 422 theo trường. Rồi ô đích
    sửa (`slot`) phải nằm trong bãi (`yard.check_slot_in_yard`, 422 ở `slot`); dời sang
    đúng ô hiện tại: 422 ở `slot`."""
    kind = correction_rules.CorrectionKind(kind)
    errors = correction_rules.field_errors(
        kind,
        {correction_rules.SLOT: slot, correction_rules.EXPECTED_SLOT: expected_slot},
    )
    if problem := iso6346.check_number(container_number):
        errors[correction_rules.CONTAINER_NUMBER] = [problem]
    parsed: dict[str, Slot] = {}
    wanted = correction_rules.REQUIRED_FIELDS[kind]
    for name, raw in (
        (correction_rules.SLOT, slot),
        (correction_rules.EXPECTED_SLOT, expected_slot),
    ):
        if name in errors or name not in wanted or raw is None:
            continue
        try:
            parsed[name] = Slot.parse(raw)
        except ValueError as error:
            errors[name] = [str(error)]
    if errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    target = parsed.get(correction_rules.SLOT)
    expected = parsed.get(correction_rules.EXPECTED_SLOT)
    if target is not None:
        yard_services.check_slot_in_yard(target, correction_rules.SLOT)
    if target is not None and target == expected:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={
                correction_rules.SLOT: [
                    correction_rules.SAME_SLOT.format(slot=target),
                ],
            },
        )
    return _CorrectionInput(
        kind=kind,
        number=iso6346.normalize_number(container_number),
        slot=target,
        expected=expected,
    )


def _not_registered(number: str) -> DomainError:
    return DomainError(
        ErrorCode.VALIDATION_ERROR,
        fields={
            correction_rules.CONTAINER_NUMBER: [
                correction_rules.NOT_REGISTERED.format(number=number),
            ],
        },
    )


def _correction_order_ids(container_id: int, slot: Slot | None) -> set[int]:
    """Lệnh mà lượt sửa có thể ghi: lệnh đang hoạt động của container, và lệnh giữ
    claim `RESERVED` ở ô đích sửa (`yard.reserved_holder_at`). Đọc không khóa."""
    ids = set(
        WorkOrder.objects.filter(
            _outside_open_replacements(),
            container_id=container_id,
            status__in=[status.value for status in order_rules.ACTIVE],
        ).values_list("pk", flat=True),
    )
    if slot is not None and (holder := yard_services.reserved_holder_at(slot)):
        ids.add(holder)
    return ids


def _lock_correction(
    container_id: int,
    data: _CorrectionInput,
) -> dict[int, WorkOrder]:
    """Bước 3 (AD-28, `common/locks.py`): khóa dòng các lệnh có thể bị ghi
    (`_correction_order_ids`, `FOR UPDATE` theo id tăng), rồi block của mọi claim của
    container cùng block của `slot` và `expected_slot`, rồi dòng Container
    (`yard.lock_container_claim_blocks`). Đọc lại tập lệnh trong khóa; lệnh mới xuất
    hiện giữa lúc đọc và lúc khóa thì khóa NOWAIT (`_lock_orders_nowait`). Lệnh giữ
    chỗ ở `slot` chỉ bị nhả claim, không cần khóa dòng Container của nó."""
    ids = sorted(_correction_order_ids(container_id, data.slot))
    locked = {
        order.pk: order
        for order in WorkOrder.objects.select_for_update()
        .filter(pk__in=ids)
        .order_by("pk")
    }
    yard_services.lock_container_claim_blocks(
        container_id,
        [slot for slot in (data.slot, data.expected) if slot is not None],
    )
    extra = _correction_order_ids(container_id, data.slot) - set(locked)
    locked |= _lock_orders_nowait(extra)
    return locked


def _refuse_busy_container(
    kind: correction_rules.CorrectionKind,
    own: list[WorkOrder],
) -> None:
    """Container có lệnh `IN_PROGRESS`: 409 `INVALID_TRANSITION` (mọi kiểu sửa). Lệnh
    cổng `YARD_IN` mà xe chưa vào cổng (đang chờ ô ở làn vào, retro Epic 6 B5): 409,
    vì hủy lệnh lúc này để lượt xe kẹt ở làn. Gỡ khỏi bãi khi container còn lệnh chưa
    xong: 409 `INVALID_TRANSITION` nêu mã lệnh (không tự hủy, không tạm dừng)."""
    for order in own:
        if (
            order.kind == order_rules.OrderKind.YARD_IN.value
            and order.origin == order_rules.OrderOrigin.GATE.value
            and order.gated_in_at is None
        ):
            raise DomainError(
                ErrorCode.INVALID_TRANSITION,
                correction_rules.TRUCK_AT_GATE.format(code=order.code),
            )
        if order.status == order_rules.OrderStatus.IN_PROGRESS.value:
            raise DomainError(
                ErrorCode.INVALID_TRANSITION,
                correction_rules.ORDER_IN_PROGRESS.format(code=order.code),
            )
    if kind is correction_rules.CorrectionKind.REMOVE and own:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            correction_rules.ORDER_PENDING.format(code=own[0].code),
        )


def _orphan_holders(claims: Iterable[Claim]) -> tuple[int, ...]:
    """Id lệnh giữ các claim `RESERVED` mất chỗ tựa (`orphaned` của `yard`)."""
    return tuple(
        dict.fromkeys(
            claim.holder_order_id
            for claim in claims
            if claim.holder_order_id is not None
        ),
    )


def _apply_correction(
    actor: Actor,
    container_id: int,
    data: _CorrectionInput,
    stage: Stage,
) -> tuple[int, ...]:
    """Bước 2 của trình tự ghi: `yard.place`/`move`/`remove` với `cause = CORRECTION`
    (nhân HC kiểm; vi phạm: 409 `HC_VIOLATION` kèm `hc_violations`). Gỡ khỏi bãi: rời
    bãi qua xe rồi `DEPARTED` qua cổng (như `reset_e2e_containers`). Trả id lệnh có
    claim `RESERVED` mất chỗ tựa ở ô container vừa rời."""
    kind = data.kind
    if kind is correction_rules.CorrectionKind.REMOVE:
        removal = yard_services.remove(
            actor,
            container_id=container_id,
            exit_via=YardExit.TRUCK,
            cause=EventCause.CORRECTION,
        )
        containers_services.set_stage(
            container_id,
            Stage.DEPARTED,
            exit_via=ExitVia.GATE,
        )
        return _orphan_holders(removal.orphaned)
    assert data.slot is not None  # MOVE, PLACE luôn có `slot` (bước 2)
    if stage is Stage.EXPECTED:
        yard_services.place(
            actor,
            container_id=container_id,
            slot=data.slot,
            cause=EventCause.CORRECTION,
        )
        return ()
    placement = yard_services.move(
        actor,
        container_id=container_id,
        target=data.slot,
        cause=EventCause.CORRECTION,
    )
    return _orphan_holders(placement.orphaned)


def _refuse_position(
    data: _CorrectionInput,
    number: str,
    stage: Stage,
    current: Slot | None,
) -> None:
    """Bước 4-5, trong khóa: `MOVE`/`REMOVE` mà container không còn ở `expected_slot`
    (kể cả không ở ô nào): 409 `STALE_VERSION`; `PLACE` mà lượt vừa rời giai đoạn nhận
    được: 422 ở `container_number`; `PLACE` vào đúng ô hiện tại: 422 ở `slot`."""
    if data.kind is not correction_rules.CorrectionKind.PLACE:
        if current != data.expected:
            raise DomainError(
                ErrorCode.STALE_VERSION,
                correction_rules.STALE_SLOT.format(number=number, slot=data.expected),
            )
        return
    if stage not in _PLACEABLE_STAGES:
        raise _not_registered(number)
    if current is not None and current == data.slot:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={
                correction_rules.SLOT: [
                    correction_rules.ALREADY_THERE.format(number=number, slot=current),
                ],
            },
        )


def _free_correction_slot(
    run: _Suspension,
    data: _CorrectionInput,
    locked: Mapping[int, WorkOrder],
) -> tuple[WorkOrder | None, tuple[int, ...]]:
    """Bước 1 của trình tự ghi: lệnh giữ claim `RESERVED` ở `slot` (đã khóa, kể cả
    lệnh của chính container) mất ô đích (`_set_target(None)`) rồi tạm dừng `HC_1` "Ô
    {ô} có container sau khi sửa tồn bãi.". Trả lệnh đó (None khi ô không có ô giữ
    chỗ) và id các lệnh tựa lên ô giữ chỗ vừa nhả (`orphaned`, bên gọi tạm dừng)."""
    if data.slot is None:
        return None, ()
    holder_id = yard_services.reserved_holder_at(data.slot)
    if holder_id is None:
        return None, ()
    holder = locked[holder_id]
    released = _set_target(holder, None, None)
    _suspend(
        run,
        [holder.pk],
        order_rules.Reason(
            code=order_rules.ReasonCode.HC_1,
            params={
                "message": correction_rules.SLOT_NOW_OCCUPIED.format(slot=data.slot),
                "slot": str(data.slot),
            },
        ),
    )
    return holder, released


def _cancel_entry_orders(
    actor: Actor,
    own: Iterable[WorkOrder],
    reason: str,
) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """Container chờ vào bãi vừa được "Ghi nhận" ở một ô (retro Epic 6 B5): hủy các lệnh
    đưa nó vào bãi (`DISCHARGE`, `YARD_IN`; đã khóa, không `IN_PROGRESS`), vì việc của
    lệnh đã xong ngoài thực tế và lệnh không hoàn thành được nữa (`yard.place` chỉ nhận
    container Dự kiến). Lệnh tạm dừng khi đang làm cũng bị hủy: container không còn trên
    RTG. Nhả ô giữ chỗ, nhật ký `WORK_ORDER_CANCEL` kèm lý do sửa tồn bãi. Không qua
    `cancel_error`: luật "xe đã vào cổng" để container không kẹt Dự kiến, ở đây
    container đã vào bãi. Trả mã các lệnh đã hủy và id các lệnh mất chỗ tựa vừa bị tạm
    dừng."""
    entering = {
        order_rules.OrderKind.DISCHARGE.value,
        order_rules.OrderKind.YARD_IN.value,
    }
    text = correction_rules.entry_cancel_reason(reason)
    codes = []
    orphaned: list[int] = []
    for order in own:
        if order.kind not in entering:
            continue
        outcome = _apply_transition(
            actor,
            order,
            order_rules.OrderStatus.CANCELLED,
            action=ACTION_WORK_ORDER_CANCEL,
            reason=text,
        )
        codes.append(order.code)
        orphaned += outcome.orphaned
    return tuple(codes), tuple(orphaned)


def _follow_own_orders(
    actor: Actor,
    run: _Suspension,
    own: list[WorkOrder],
    container_id: int,
) -> tuple[list[int], list[int]]:
    """Bước 4 của trình tự ghi, cho lệnh đang hoạt động của container (`MOVE`/`PLACE`;
    `REMOVE` đã bị từ chối khi còn lệnh): loại lấy container đi thì `yard.mark_leaving`
    lại ở ô mới (`yard.move` xóa `leaving_order_id`), lệnh giữ chỗ phía trên ô mới bị
    tạm dừng `HC_2`; lý do `INCIDENT_WRONG_POSITION` được gỡ qua `unsuspend_core`. Trả
    id các lệnh vừa tạm dừng vì đánh dấu lại và id các lệnh vừa được gỡ lý do."""
    orphaned: list[int] = []
    resumed: list[int] = []
    for order in own:
        if order_rules.OrderKind(order.kind) in order_rules.LEAVING_KINDS:
            leaving = yard_services.mark_leaving(order.pk, container_id)
            _suspend_orphaned(actor, order, leaving, run=run)
            orphaned.extend(order_id for order_id in leaving if order_id != order.pk)
        wrong = [
            item
            for item in order_rules.reasons_from_json(order.suspend_reasons)
            if item.code is order_rules.ReasonCode.INCIDENT_WRONG_POSITION
        ]
        for item in wrong:
            root = order.pk if item.root is None else item.root
            unsuspend_core(order.pk, item.code, root, actor=actor)
        if wrong:
            resumed.append(order.pk)
    return orphaned, resumed


def correct_inventory_core(  # noqa: PLR0913 (các trường của body, gọi bằng tên)
    actor: Actor,
    *,
    kind: correction_rules.CorrectionKind,
    container_number: str,
    slot: str | None,
    expected_slot: str | None,
    reason: str | None,
) -> InventoryCorrection:
    """Sửa tồn bãi khi thực tế lệch với hệ thống (hàm lõi; POST
    /api/inventory-corrections). Bắt buộc lý do.

    - `MOVE`: container ở `expected_slot` được dời sang `slot`.
    - `PLACE`: container đang thực sự nằm ở `slot`: lượt `IN_YARD` ở ô khác thì
      `yard.move`, lượt `EXPECTED` thì `yard.place`.
    - `REMOVE`: container ở `expected_slot` được gỡ khỏi bãi (rời qua xe rồi
      `DEPARTED` qua cổng).

    Thứ tự kiểm:
    1. lý do qua `clean_reason` (422 `REASON_REQUIRED` / 422 ở `reason`);
    2. số container (ISO 6346), trường thừa/thiếu theo kiểu, mã ô (`_parse_correction`;
       422 theo trường); không có lượt mở (`PLACE`: lượt không `EXPECTED`/`IN_YARD`):
       422 ở `container_number`;
    3. khóa (`_lock_correction`: lệnh, block, Container);
    4. `MOVE`/`REMOVE`: container không còn ở `expected_slot`: 409 `STALE_VERSION`;
    5. `PLACE` vào đúng ô hiện tại: 422 ở `slot`;
    6. container có lệnh `IN_PROGRESS`, xe chở nó đang chờ ô ở làn vào, hay `REMOVE`
       khi còn lệnh chưa xong: 409
       `INVALID_TRANSITION` (`_refuse_busy_container`).
    Ghi (AD-4), một transaction (`PLACE` của lượt `EXPECTED`: trước hết hủy lệnh
    `DISCHARGE` hay `YARD_IN` của nó, `_cancel_entry_orders`):
    1. lệnh đang hoạt động giữ claim `RESERVED` ở `slot` (kể cả lệnh của chính
       container): `_set_target(None)` rồi tạm dừng `HC_1` "Ô {ô} có container sau khi
       sửa tồn bãi." (nhóm `CHOOSE_SLOT`, hiện ở "Cần xử lý");
    2. `yard.place`/`move`/`remove` với `cause = CORRECTION` (`_apply_correction`);
    3. lệnh mất chỗ tựa (`orphaned` của bước 1 và 2) bị tạm dừng `HC_2`
       (`_suspend_orphaned`);
    4. lệnh đang hoạt động của container (`MOVE`/`PLACE`): loại lấy container đi thì
       `yard.mark_leaving` lại (`yard.move` xóa `leaving_order_id`; lệnh mất chỗ tựa
       vì thế bị tạm dừng `HC_2`); gỡ lý do `INCIDENT_WRONG_POSITION` qua
       `unsuspend_core`;
    5. kiểm lại: `on_facts_changed(container)`.
    Đúng một OperationEvent `cause = CORRECTION` và một AuditEntry `INVENTORY_CORRECT`
    (Container, trước/sau là ô, kèm lý do); lệnh bị tạm dừng hay gỡ lý do có nhật ký
    của lõi tạm dừng. Bị từ chối (kể cả vi phạm HC ở bước 2) thì không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    data = _parse_correction(kind, container_number, slot, expected_slot)
    visit = containers_services.open_visits([data.number]).get(data.number)
    placing = data.kind is correction_rules.CorrectionKind.PLACE
    if visit is None or (placing and visit.stage not in _PLACEABLE_STAGES):
        raise _not_registered(data.number)
    container_id = visit.id
    locked = _lock_correction(container_id, data)
    container = containers_services.lock_container(container_id)
    stage = Stage(container.stage)
    current = yard_services.occupied_slots([container_id]).get(container_id)
    _refuse_position(data, container.number, stage, current)
    own = sorted(
        (
            order
            for order in locked.values()
            if order.container_id == container_id
            and order_rules.OrderStatus(order.status) in order_rules.ACTIVE
        ),
        key=lambda order: order.pk,
    )
    _refuse_busy_container(data.kind, own)
    cancelled: tuple[str, ...] = ()
    unsupported: tuple[int, ...] = ()
    if stage is Stage.EXPECTED:
        cancelled, unsupported = _cancel_entry_orders(actor, own, clean)
        # Hủy ghi trên object khác (lệnh mất chỗ tựa, lệnh được gỡ `CASCADE`).
        for order in locked.values():
            order.refresh_from_db()
        own = [
            order
            for order in own
            if order_rules.OrderStatus(order.status) in order_rules.ACTIVE
        ]

    run = _Suspension(actor, locked.values())
    holder, released = _free_correction_slot(run, data, locked)
    vacated = _apply_correction(actor, container_id, data, stage)
    if holder is not None:
        _suspend_orphaned(actor, holder, released, run=run)
    _suspend_orphaned(
        actor,
        None,
        vacated,
        reason=order_rules.Reason(
            code=order_rules.ReasonCode.HC_2,
            params={
                "message": correction_rules.ORPHANED_BY_CORRECTION.format(
                    number=container.number,
                ),
            },
        ),
        run=run,
    )
    leaving, resumed = _follow_own_orders(actor, run, own, container_id)
    lock_container_facts(container_id)
    on_facts_changed(container_id)
    audit_services.record(
        actor,
        action=ACTION_INVENTORY_CORRECT,
        object_type=containers_services.AUDIT_OBJECT_CONTAINER,
        object_id=container_id,
        object_code=container.number,
        before={
            "slot": None if current is None else str(current),
            "stage": stage.value,
        },
        after={
            "kind": data.kind.value,
            "slot": None if data.slot is None else str(data.slot),
            "stage": containers_services.lock_container(container_id).stage,
        },
        reason=clean,
    )
    direct = [*([] if holder is None else [holder.pk]), *released, *vacated, *leaving]
    suspended = [
        *unsupported,
        *(
            order_id
            for order_id in dict.fromkeys(direct)
            if order_id in run.changed and order_id not in unsupported
        ),
    ]
    codes = dict(
        WorkOrder.objects.filter(pk__in=[*suspended, *resumed]).values_list(
            "pk",
            "code",
        ),
    )
    return InventoryCorrection(
        kind=data.kind,
        container_number=container.number,
        from_slot=current,
        to_slot=data.slot,
        suspended=tuple(codes[order_id] for order_id in suspended),
        resumed=tuple(codes[order_id] for order_id in resumed),
        cancelled=cancelled,
    )


@entrypoint
def correct_inventory(  # noqa: PLR0913 (các trường của body, gọi bằng tên)
    actor: Actor,
    *,
    kind: correction_rules.CorrectionKind,
    container_number: str,
    slot: str | None,
    expected_slot: str | None,
    reason: str | None,
) -> InventoryCorrection:
    """Vỏ `@entrypoint` của `correct_inventory_core`."""
    return correct_inventory_core(
        actor,
        kind=kind,
        container_number=container_number,
        slot=slot,
        expected_slot=expected_slot,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Job tối ưu của lệnh (FR-10, FR-24, NFR-11, AD-12, AD-13; story 5.2 phần B): tạo job
# đặt chỗ cho lệnh, áp dụng kết quả của job lên lệnh. `worker-realtime` gọi `apply_job`
# qua bảng điều phối `optimization.realtime` (đăng ký ở `operations/apps.py`); gate gọi
# thẳng `apply_job_outcome` (story 5.4).
# ---------------------------------------------------------------------------

AUDIT_OBJECT_OPTIMIZATION_JOB = "OptimizationJob"
# MIS tự dùng luật dự phòng cho một job (tác nhân SYSTEM).
ACTION_OPTIMIZATION_JOB_FALLBACK = "OPTIMIZATION_JOB_FALLBACK"
# MIS áp dụng một job `RESHUFFLE` mà không dùng luật dự phòng (story 5.6; tác nhân
# SYSTEM): chuỗi theo bộ tối ưu, không còn bị đè, phía trên có lệnh khác.
ACTION_OPTIMIZATION_JOB_APPLY = "OPTIMIZATION_JOB_APPLY"
PLACEMENT_JOB_NOT_PLANNING = (
    "Lệnh {code} đang ở trạng thái {status}; chỉ lệnh Đang lập mới xin gợi ý vị trí."
)


class ApplyOutcome(StrEnum):
    """Kết quả áp dụng một job lên lệnh (`apply_result.outcome`)."""

    # Lệnh đã phát hành, giữ ô đích theo gợi ý.
    PLACED = "PLACED"
    # Lệnh có ô đích nhưng phát hành bị chặn vì lý do không phải HC (`blocked_reason`).
    BLOCKED = "BLOCKED"
    # Hết ứng viên: lệnh vẫn `PLANNING`, không đổi gì.
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"
    # Job không còn là job hiện hành của lệnh (đã gán tay, đã hủy, có job mới): lệnh
    # không đổi gì.
    SUPERSEDED_JOB = "SUPERSEDED_JOB"
    # Job `RESHUFFLE` (story 5.6): đã tạo chuỗi lệnh đảo chuyển và gỡ `BURIED`.
    CHAIN_CREATED = "CHAIN_CREATED"
    # Job `RESHUFFLE`: lúc áp dụng container không còn bị đè, chỉ gỡ `BURIED`.
    NOT_BURIED = "NOT_BURIED"
    # Job `RESHUFFLE`: một container phía trên đang có lệnh khác, hay ô phía trên đang
    # giữ cho lệnh phải chờ (`_reserved_above_code`), giữ `BURIED`.
    ABOVE_HAS_ORDER = "ABOVE_HAS_ORDER"
    # Job `VESSEL_BATCH` (story 6.2): đã giữ ô cho các dòng dỡ của kế hoạch, kế hoạch
    # sang `PENDING_APPROVAL` (`apply_result` kèm số dòng có ô / không có ô).
    PLAN_APPLIED = "PLAN_APPLIED"
    # Job `VESSEL_BATCH` của kế hoạch thay thế (story 6.6) lỗi, quá hạn hay không có
    # gợi ý nào: kế hoạch thay thế bị hủy, không dùng luật dự phòng.
    REPLACEMENT_FAILED = "REPLACEMENT_FAILED"
    # Retro Epic 5 A4: áp dụng lỗi quá `MIS_JOB_APPLY_MAX_ATTEMPTS` lần, `worker-realtime`
    # bỏ cuộc (`Applier.give_up`) với job còn hiện hành. Lệnh cổng của lượt còn chờ
    # gate-in: `gate` đi đường "không giữ được ô". Lệnh thường và kế hoạch tàu thường:
    # chỉ đánh dấu job, lệnh/kế hoạch không đổi, Điều độ xử lý. (Kế hoạch thay thế đang
    # mở đi `_fail_replacement`, outcome `REPLACEMENT_FAILED`.)
    APPLY_FAILED = "APPLY_FAILED"


class FallbackReason(StrEnum):
    """Vì sao MIS dùng luật dự phòng cho job."""

    # Job quá hạn trước khi có kết quả của bộ tối ưu.
    EXPIRED = "EXPIRED"
    # Bộ tối ưu báo không giải được.
    FAILED = "FAILED"
    # Job `SUCCEEDED` nhưng không có gợi ý `MIP` cho container.
    NO_MIP_RESULT = "NO_MIP_RESULT"
    # Gợi ý `MIP` bị từ chối khi kiểm lại HC trong khóa.
    MIP_REJECTED = "MIP_REJECTED"


# Loại chủ thể mà id là id lệnh: `apply_job_outcome` chỉ áp dụng job của các loại này.
ORDER_SUBJECT_KINDS = frozenset({SubjectKind.ORDER, SubjectKind.GATE_ORDER})

_STATUS_FALLBACK_REASONS: Mapping[JobStatus, FallbackReason] = {
    JobStatus.EXPIRED: FallbackReason.EXPIRED,
    JobStatus.FAILED: FallbackReason.FAILED,
}


@dataclass(frozen=True, slots=True)
class JobApplication:
    """Kết quả áp dụng một job lên lệnh. `to_json()` là `apply_result` của job.

    `suggestion_id`, `source`, `slot`: gợi ý được dùng cho ô đích (None khi không có ô).
    `fallback_reason`: có dùng luật dự phòng thì vì sao (None khi không dùng).
    `recomputed`: gợi ý dự phòng bị từ chối và được tính lại. `fallback_version`: phiên
    bản luật dự phòng của lần tìm ô (chỉ có khi dùng luật dự phòng; ghi ở nhật ký, không
    thuộc `apply_result`)."""

    outcome: ApplyOutcome
    order_id: int
    suggestion_id: int | None = None
    source: SuggestionSource | None = None
    slot: Slot | None = None
    fallback_reason: FallbackReason | None = None
    recomputed: bool = False
    fallback_version: int | None = None
    # Mã vi phạm của đề xuất MIP bị loại lúc nộp (story 7.3 phần A; chỉ khi
    # `fallback_reason = MIP_REJECTED` vì đề xuất bị loại): thêm vào `apply_result`.
    hc_codes: tuple[str, ...] | None = None

    def to_json(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "outcome": self.outcome.value,
            "order_id": self.order_id,
            "suggestion_id": self.suggestion_id,
            "source": None if self.source is None else self.source.value,
            "slot": None if self.slot is None else str(self.slot),
            "fallback_reason": (
                None if self.fallback_reason is None else self.fallback_reason.value
            ),
            "recomputed": self.recomputed,
        }
        if self.hc_codes is not None:
            result["hc_codes"] = list(self.hc_codes)
        return result


def create_placement_job_core(
    order_id: int,
    subject_kind: SubjectKind = SubjectKind.ORDER,
) -> JobState:
    """Tạo job `SINGLE` xin ô đích cho container của lệnh (hàm lõi).

    Khóa dòng lệnh (`_lock_order_row`; không có lệnh: 404). Loại lệnh không có ô đích
    trong bãi (ngoài `NEEDS_TARGET`) là ValueError (lỗi của bên gọi); lệnh không ở
    `PLANNING` thì 409 `INVALID_TRANSITION`. Tạo job (`optimization.create_job_core`,
    chủ thể `subject_kind` với id của lệnh) rồi đặt `current_job_id` = job mới: job cũ
    (nếu có) không còn hiện hành, lúc áp dụng chỉ được đánh dấu `SUPERSEDED_JOB`."""
    require_transaction()
    order = _lock_order_row(order_id)
    kind = order_rules.OrderKind(order.kind)
    if kind not in order_rules.NEEDS_TARGET:
        msg = f"Lệnh {order.code} loại {kind} không có ô đích trong bãi."
        raise ValueError(msg)
    status = order_rules.OrderStatus(order.status)
    if status is not order_rules.OrderStatus.PLANNING:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            PLACEMENT_JOB_NOT_PLANNING.format(code=order.code, status=status.label),
        )
    job = optimization_services.create_job_core(
        JobKind.SINGLE,
        subject_kind,
        order.pk,
        [order.container_id],
    )
    order.current_job_id = job.id
    _save(order, "current_job_id")
    return job


@entrypoint
def create_placement_job(
    order_id: int,
    subject_kind: SubjectKind = SubjectKind.ORDER,
) -> JobState:
    """Vỏ `@entrypoint` của `create_placement_job_core`."""
    return create_placement_job_core(order_id, subject_kind)


def placement_containers(order_id: int) -> list[int]:
    """Container của lệnh (`Applier.containers` của chủ thể `ORDER`): container của
    lệnh; rỗng khi không có lệnh. Lệnh có job hiện hành `RESHUFFLE` (story 5.6): thêm
    các container đang đè nó (theo `_blocking_above`, từ trên xuống), là các container
    áp dụng job sẽ khóa và dời. Chỉ đọc, không khóa."""
    order = WorkOrder.objects.filter(pk=order_id).first()
    if order is None:
        return []
    if order.current_job_id is None:
        return [order.container_id]
    job = optimization_services.find_job(order.current_job_id)
    if job is None or job.kind is not JobKind.RESHUFFLE:
        return [order.container_id]
    state = yard_services.buried_state_now(order.container_id)
    above = [] if state is None else _blocking_above(order, state.above)
    return [
        order.container_id,
        *(
            claim.container.container_id
            for claim in sorted(above, key=lambda claim: -claim.slot.tier)
        ),
    ]


class _Rejected(Exception):  # noqa: N818 (tín hiệu nội bộ, không phải lỗi)
    """Ứng viên bị chặn vì HC lúc phát hành: rollback savepoint, thử ứng viên sau."""


def _try_suggestion(order_id: int, suggestion: Suggestion) -> OrderOutcome | None:
    """Thử giữ ô của một gợi ý cho lệnh trong một savepoint: khóa block của ô và dòng
    Container, `_set_target(ô, nguồn, gợi ý)`, rồi `release_core(SYSTEM)` (kiểm lại HC
    trong khóa, chọn RTG, `yard.reserve`, nhật ký `WORK_ORDER_RELEASE`).

    Phát hành bị chặn mà ô vi phạm HC (`_hc_blocker`; kiểm cả khi `blocked_reason` là
    `CASCADE`, vì kiểm phát hành dừng ở mục không đạt đầu tiên, trước HC), hoặc
    `SLOT_TAKEN` / `HC_VIOLATION`: rollback savepoint, trả None. Còn lại trả kết quả
    phát hành (đạt, hoặc bị chặn vì lý do khác, giữ ô đích và `blocked_reason` như khi
    phát hành tay)."""
    source = SUGGESTION_TARGET_SOURCES[suggestion.source]
    try:
        with transaction.atomic():
            # Đọc lại dòng lệnh: lần thử trước đã rollback (dòng đã khóa từ đầu lần áp
            # dụng, không chờ).
            order = _lock_order_row(order_id)
            yard_services.lock_container_claim_blocks(
                order.container_id,
                [suggestion.slot],
            )
            _set_target(order, suggestion.slot, source, suggestion)
            outcome = release_core(SYSTEM, order.pk, order.version)
            if not outcome.released and _hc_blocker(order) is not None:
                raise _Rejected  # noqa: TRY301 (rollback savepoint)
    except _Rejected:
        return None
    except DomainError as error:
        if error.code in {ErrorCode.SLOT_TAKEN, ErrorCode.HC_VIOLATION}:
            return None
        raise
    return outcome


def _applied(
    order_id: int,
    outcome: OrderOutcome,
    suggestion: Suggestion,
    *,
    reason: FallbackReason | None = None,
    recomputed: bool = False,
    hc_codes: tuple[str, ...] | None = None,
) -> JobApplication:
    return JobApplication(
        outcome=ApplyOutcome.PLACED if outcome.released else ApplyOutcome.BLOCKED,
        order_id=order_id,
        suggestion_id=suggestion.id,
        source=suggestion.source,
        slot=suggestion.slot,
        fallback_reason=reason,
        recomputed=recomputed,
        fallback_version=suggestion.fallback_version,
        hc_codes=hc_codes,
    )


def _place_from_job(order: WorkOrder, job: JobState) -> JobApplication:
    """Bước 3-5 của `apply_job_outcome`: thử lần lượt gợi ý `MIP` (job `SUCCEEDED`),
    gợi ý `FALLBACK` tính sẵn (chưa có thì tính ngay), rồi tính lại dự phòng một lần
    nếu gợi ý dự phòng bị từ chối. Job `SUCCEEDED` không có gợi ý `MIP` cho container:
    đề xuất của container bị loại lúc nộp (`optimization.rejections`, story 7.3 phần
    A) thì `MIP_REJECTED` kèm `hc_codes`, không có đề xuất thì `NO_MIP_RESULT`."""
    container_id = order.container_id
    hc_codes: tuple[str, ...] | None = None
    if job.status is JobStatus.SUCCEEDED:
        mip = optimization_services.find_suggestion(
            job.id,
            container_id,
            SuggestionSource.MIP,
        )
        if mip is None:
            codes = optimization_services.rejections(job.id).get(container_id)
            if codes is None:
                reason = FallbackReason.NO_MIP_RESULT
            else:
                reason = FallbackReason.MIP_REJECTED
                hc_codes = tuple(codes)
        else:
            if (placed := _try_suggestion(order.pk, mip)) is not None:
                return _applied(order.pk, placed, mip)
            reason = FallbackReason.MIP_REJECTED
    else:
        reason = _STATUS_FALLBACK_REASONS[job.status]
    suggestion = optimization_services.find_suggestion(
        job.id,
        container_id,
        SuggestionSource.FALLBACK,
    ) or optimization_services.suggest_fallback_core(container_id, job_id=job.id)
    recomputed = False
    while suggestion is not None:
        if (placed := _try_suggestion(order.pk, suggestion)) is not None:
            return _applied(
                order.pk,
                placed,
                suggestion,
                reason=reason,
                recomputed=recomputed,
                hc_codes=hc_codes,
            )
        if recomputed:
            break
        recomputed = True
        suggestion = optimization_services.suggest_fallback_core(
            container_id,
            job_id=job.id,
        )
    return JobApplication(
        outcome=ApplyOutcome.NO_FEASIBLE_SLOT,
        order_id=order.pk,
        fallback_reason=reason,
        recomputed=recomputed,
        fallback_version=FALLBACK_VERSION,
        hc_codes=hc_codes,
    )


def _record_fallback(
    job: JobState,
    result: JobApplication | ReshuffleApplication,
) -> None:
    """Nhật ký `OPTIMIZATION_JOB_FALLBACK` (tác nhân SYSTEM) khi lần áp dụng dùng luật
    dự phòng: lý do, có tính lại không, ô (null khi hết ô, và với chuỗi đảo chuyển),
    phiên bản luật; chuỗi đảo chuyển thêm mã các lệnh (`order_codes`, story 5.6)."""
    assert result.fallback_reason is not None
    extra = result.audit_extra() if isinstance(result, ReshuffleApplication) else {}
    audit_services.record(
        SYSTEM,
        action=ACTION_OPTIMIZATION_JOB_FALLBACK,
        object_type=AUDIT_OBJECT_OPTIMIZATION_JOB,
        object_id=job.id,
        object_code=job.code,
        after={
            "reason": result.fallback_reason.value,
            "recomputed": result.recomputed,
            "slot": None if result.slot is None else str(result.slot),
            "fallback_version": result.fallback_version,
            "outcome": result.outcome.value,
            "order_id": result.order_id,
            **extra,
        },
    )


def apply_job_outcome(
    order_id: int,
    job_id: int,
    *,
    place: bool = True,
) -> JobApplication | None:
    """Áp dụng kết quả của job `SINGLE` lên lệnh (hàm lõi; `apply_job` của
    `worker-realtime` và gate ở story 5.4 gọi). Trả None khi job đã áp dụng.

    `place=False` (gate: lượt xe của lệnh cổng không còn `GATE_IN_PENDING`): không thử
    ô nào, chỉ đóng job như bước 2 (`SUPERSEDED_JOB`, lệnh và claim không đổi) để
    `worker-realtime` không nhận lại job mãi.

    1. Khóa dòng lệnh, rồi dòng job (`optimization.lock_for_apply`; AD-28: WorkOrder →
       job → block → Container). Job đã áp dụng: None, không ghi gì. Job không phải của
       lệnh (`subject_id` khác `order_id`, hoặc chủ thể không phải `ORDER`/`GATE_ORDER`)
       hay khác loại `SINGLE`: ValueError (lỗi của bên gọi).
    2. Lệnh không có, không ở `PLANNING`, hoặc `current_job_id` khác job: chỉ đánh dấu
       job đã áp dụng với `SUPERSEDED_JOB`, lệnh và claim không đổi.
    3. Ứng viên lần lượt: gợi ý `MIP` của job cho container (chỉ khi job `SUCCEEDED`);
       gợi ý `FALLBACK` tính sẵn của job, chưa có thì tính ngay
       (`optimization.suggest_fallback_core`); gợi ý dự phòng bị từ chối thì tính lại
       một lần.
    4. Mỗi ứng viên thử trong một savepoint (`_try_suggestion`); bị chặn vì HC thì
       rollback và sang ứng viên sau.
    5. Kết quả `PLACED` (đã phát hành), `BLOCKED` (bị chặn vì lý do không phải HC, giữ
       ô đích và `blocked_reason`), `NO_FEASIBLE_SLOT` (lệnh vẫn `PLANNING`).
    6. Có dùng luật dự phòng thì nhật ký `OPTIMIZATION_JOB_FALLBACK` (SYSTEM).
    7. `optimization.mark_applied` trong cùng transaction, `apply_result` =
       `JobApplication.to_json()`.
    Ứng viên ở block khác lấy khóa block muộn (có thể id nhỏ hơn): gặp deadlock thì
    `@entrypoint` chạy lại cả lần áp dụng, như `yard.lock_container_claim_blocks`.
    `current_job_id` giữ nguyên sau khi áp dụng (story 5.4 đọc trạng thái job qua nó).
    """
    require_transaction()
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    job = optimization_services.lock_for_apply(job_id)
    if job is None:
        return None
    if job.subject_id != order_id or job.subject_kind not in ORDER_SUBJECT_KINDS:
        msg = (
            f"Job {job.code} thuộc {job.subject_kind} {job.subject_id}, "
            f"không phải lệnh {order_id}."
        )
        raise ValueError(msg)
    if job.kind is not JobKind.SINGLE:
        msg = f"Job {job.code} loại {job.kind}: chỉ áp dụng job SINGLE lên lệnh."
        raise ValueError(msg)
    if (
        not place
        or order is None
        or order.status != order_rules.OrderStatus.PLANNING
        or order.current_job_id != job.id
    ):
        result = JobApplication(outcome=ApplyOutcome.SUPERSEDED_JOB, order_id=order_id)
    else:
        result = _place_from_job(order, job)
        if result.fallback_reason is not None:
            _record_fallback(job, result)
    optimization_services.mark_applied(job.id, result.to_json())
    return result


@entrypoint
def apply_job(
    job_id: int,
    subject_id: int,
) -> JobApplication | ReshuffleApplication | None:
    """`Applier.apply` của chủ thể `ORDER` (`subject_id` là id lệnh), phân theo loại job
    (đọc không khóa; hàm lõi khóa và kiểm lại): `RESHUFFLE` đi qua
    `apply_reshuffle_outcome` (story 5.6), còn lại qua `apply_job_outcome`. Job không
    có: 404."""
    job = optimization_services.get_job(job_id)
    if job.kind is JobKind.RESHUFFLE:
        return apply_reshuffle_outcome(subject_id, job_id)
    return apply_job_outcome(subject_id, job_id)


def give_up_job_core(order_id: int, job_id: int) -> JobApplication | None:
    """Bỏ cuộc với job của lệnh áp dụng lỗi quá `MIS_JOB_APPLY_MAX_ATTEMPTS` lần (hàm
    lõi; retro Epic 5 A4; `give_up_job` và `gate.give_up_gate_in_core` gọi). Khóa dòng
    lệnh, rồi dòng job (`optimization.lock_for_apply`, kiểm lại `applied_at` trong
    khóa): job đã áp dụng thì None, không ghi gì. Job không phải của lệnh: ValueError.
    Job không còn hiện hành (lệnh không có, không `PLANNING`, hay `current_job_id`
    khác job; như `apply_job_outcome`): chỉ đánh dấu job `SUPERSEDED_JOB`. Còn lại
    đánh dấu job `APPLY_FAILED`; lệnh (và container `BURIED` của job `RESHUFFLE`)
    không đổi, như `NO_FEASIBLE_SLOT`."""
    require_transaction()
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    job = optimization_services.lock_for_apply(job_id)
    if job is None:
        return None
    if job.subject_id != order_id or job.subject_kind not in ORDER_SUBJECT_KINDS:
        msg = (
            f"Job {job.code} thuộc {job.subject_kind} {job.subject_id}, "
            f"không phải lệnh {order_id}."
        )
        raise ValueError(msg)
    current = (
        order is not None
        and order.status == order_rules.OrderStatus.PLANNING
        and order.current_job_id == job.id
    )
    outcome = ApplyOutcome.APPLY_FAILED if current else ApplyOutcome.SUPERSEDED_JOB
    result = JobApplication(outcome=outcome, order_id=order_id)
    optimization_services.mark_applied(job.id, result.to_json())
    return result


@entrypoint
def give_up_job(job_id: int, subject_id: int) -> JobApplication | None:
    """`Applier.give_up` của chủ thể `ORDER` (`subject_id` là id lệnh): vỏ
    `@entrypoint` của `give_up_job_core`."""
    return give_up_job_core(subject_id, job_id)


# ---------------------------------------------------------------------------
# Chuỗi đảo chuyển (FR-16, AD-9, AD-13; story 5.6 phần A): áp dụng job `RESHUFFLE` lên
# lệnh lấy một container còn bị đè. Yêu cầu job ở `_request_reshuffle` (phát hành và
# "Bắt đầu" gặp `BURIED`).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChainStep:
    """Một bước của chuỗi đã tạo: lệnh `RESHUFFLE`, container, ô nguồn, ô đích và gợi ý
    vị trí của ô đích."""

    order_id: int
    order_code: str
    container_id: int
    source: Slot
    target: Slot
    suggestion_id: int

    def to_json(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "order_code": self.order_code,
            "container_id": self.container_id,
            "from": str(self.source),
            "to": str(self.target),
            "suggestion_id": self.suggestion_id,
        }


@dataclass(frozen=True, slots=True)
class ReshuffleApplication:
    """Kết quả áp dụng một job `RESHUFFLE` lên lệnh được phục vụ. `to_json()` là
    `apply_result` của job.

    `steps`: các lệnh của chuỗi vừa tạo theo thứ tự (chỉ `CHAIN_CREATED`); `source`:
    nguồn của chuỗi (`MIP`/`FALLBACK`); `above_order_code`: lệnh đang hoạt động của một
    container phía trên, hay lệnh giữ ô phía trên (chỉ `ABOVE_HAS_ORDER`);
    `fallback_reason`, `recomputed`, `fallback_version` như `JobApplication` (chỉ khi
    dùng luật dự phòng)."""

    outcome: ApplyOutcome
    order_id: int
    steps: tuple[ChainStep, ...] = ()
    source: SuggestionSource | None = None
    above_order_code: str | None = None
    fallback_reason: FallbackReason | None = None
    recomputed: bool = False
    fallback_version: int | None = None
    # `JobApplication` có ô đích; chuỗi không có một ô duy nhất (nhật ký dự phòng).
    slot: Slot | None = None
    # Mã vi phạm của chuỗi MIP bị loại lúc nộp (story 7.3 phần A): thêm vào
    # `apply_result` khi có.
    hc_codes: tuple[str, ...] | None = None

    def to_json(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "outcome": self.outcome.value,
            "order_id": self.order_id,
            "source": None if self.source is None else self.source.value,
            "order_codes": [step.order_code for step in self.steps],
            "steps": [step.to_json() for step in self.steps],
            "above_order_code": self.above_order_code,
            "fallback_reason": (
                None if self.fallback_reason is None else self.fallback_reason.value
            ),
            "recomputed": self.recomputed,
        }
        if self.hc_codes is not None:
            result["hc_codes"] = list(self.hc_codes)
        return result

    def audit_extra(self) -> dict[str, Any]:
        """Khóa thêm vào nhật ký dự phòng: mã các lệnh của chuỗi."""
        return {"order_codes": [step.order_code for step in self.steps]}


@dataclass(frozen=True, slots=True)
class _PlannedStep:
    """Một bước dự kiến của chuỗi: container dời từ `source` sang ô của `suggestion`."""

    container_id: int
    source: Slot
    suggestion: Suggestion


def _buried_root(order: WorkOrder) -> int | None:
    """`root` của lý do `BURIED` mà lệnh đang chờ chuỗi đảo chuyển mang: trong
    `blocked_reason` (lệnh chưa phát hành, `PLANNING` hay `PENDING_APPROVAL`) hoặc
    `suspend_reasons` (lệnh `SUSPENDED`). None khi lệnh không chờ (job áp dụng chỉ
    được đánh dấu `SUPERSEDED_JOB`)."""
    buried = order_rules.ReasonCode.BURIED
    status = order_rules.OrderStatus(order.status)
    if status in order_rules.UNRELEASED:
        blocked = order_rules.blocked_from_json(order.blocked_reason)
        if blocked is not None and blocked.code is buried:
            return blocked.root if blocked.root is not None else order.pk
    elif status is order_rules.OrderStatus.SUSPENDED:
        for reason in order_rules.reasons_from_json(order.suspend_reasons):
            if reason.code is buried:
                return reason.root if reason.root is not None else order.pk
    return None


def _lift_buried(order_id: int) -> None:
    """Gỡ `BURIED` khỏi lệnh được phục vụ (dòng đã khóa): lệnh chưa phát hành
    (`PLANNING` hay `PENDING_APPROVAL`) phát hành lại (`release_core(SYSTEM)`; có thể
    vẫn bị chặn vì lý do khác, là kết quả hợp lệ); lệnh `SUSPENDED` gỡ mục `BURIED`
    (`unsuspend_core`)."""
    order = _lock_order_row(order_id)
    root = _buried_root(order)
    if root is None:
        return
    if order_rules.OrderStatus(order.status) in order_rules.UNRELEASED:
        release_core(SYSTEM, order.pk, order.version)
    else:
        unsuspend_core(order.pk, order_rules.ReasonCode.BURIED, root)


def _above_order_code(above: Sequence[Claim]) -> str | None:
    """Mã lệnh đang hoạt động (id nhỏ nhất) của một container phía trên; None khi
    không có. Đọc không khóa (block đã khóa)."""
    return (
        WorkOrder.objects.filter(
            _outside_open_replacements(),
            container_id__in=[claim.container.container_id for claim in above],
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .order_by("pk")
        .values_list("code", flat=True)
        .first()
    )


def _reserved_above_code(
    order: WorkOrder,
    state: yard_services.BuriedState,
) -> str | None:
    """Mã lệnh giữ ô phía trên container của lệnh mà chuỗi đảo phải chờ; None khi không
    phải chờ. Dời container đang đỡ ô đó thì lệnh kia bị tạm dừng `HC_2`.

    Chỉ xét claim `RESERVED` thấp nhất phía trên (cùng chồng, tier cao hơn): các ô giữ
    chỗ cao hơn tựa lên nó nên không xong trước nó được. Phải chờ khi lệnh giữ ô đó chưa
    kết thúc và thuộc loại `RESHUFFLE` khác gốc chuỗi, hay `YARD_IN`. Không chờ
    `DISCHARGE` (tàu có thể còn nhiều giờ) và `TRANSFER` (hai lệnh dời cùng bị đè có thể
    chờ lẫn nhau).

    Lệnh chờ mà chưa phát hành thì không giữ ô nào, nên không tạo vòng chờ. Lệnh
    `TRANSFER` đã `SUSPENDED` vì `BURIED` vẫn giữ ô đích, nên vẫn có thể có vòng chờ khi
    lệnh giữ ô phía trên lại phải đợi ô đích đó. Đọc không khóa (block đã khóa, hay bên
    gọi chỉ đọc)."""
    slot = state.slot
    reserved = [
        claim
        for other, claim in state.projection.claims.items()
        if claim.kind is ClaimKind.RESERVED
        and (other.block_code, other.bay, other.row)
        == (slot.block_code, slot.bay, slot.row)
        and other.tier > slot.tier
    ]
    if not reserved:
        return None
    lowest = min(reserved, key=lambda claim: claim.slot.tier)
    other_chain = Q(kind=order_rules.OrderKind.RESHUFFLE.value) & ~Q(
        serves_id=_chain_root(order),
    )
    return (
        WorkOrder.objects.filter(
            other_chain | Q(kind=order_rules.OrderKind.YARD_IN.value),
            pk=lowest.holder_order_id,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .values_list("code", flat=True)
        .first()
    )


def _top_down(above: Sequence[Claim]) -> list[Claim]:
    return sorted(above, key=lambda claim: -claim.slot.tier)


def _avoided_slots(order: WorkOrder) -> tuple[Slot, ...]:
    """Ô chuỗi đảo chuyển không được dùng: ô đích của lệnh được phục vụ (lệnh chưa phát
    hành chưa giữ claim nên bãi dự kiến không thấy ô đó)."""
    target = _target_slot(order)
    return () if target is None else (target,)


def _mip_chain(
    job: JobState,
    above: Sequence[Claim],
    projection: Projection,
    avoid: Sequence[Slot],
    retrieve_slot: Slot | None = None,
) -> tuple[list[_PlannedStep] | None, bool]:
    """Chuỗi của bộ tối ưu: mọi container phía trên có gợi ý `MIP` của job. Gợi ý mang
    `seq` (bộ tối ưu nộp qua API, story 7.3 phần A) thì theo `seq` tăng dần; không thì
    từ trên xuống (dữ liệu cũ). Trả (bước, đạt HC): bước None khi thiếu gợi ý; đạt HC
    False khi một bước phạm luật riêng của chuỗi (`rules.result.chain_target_problem`:
    ô trên chồng của container cần lấy, hay ô `avoid`, ô đích của lệnh được phục vụ),
    hay `check_sequence` có một bước vi phạm (hay ô ngoài block của bãi dự kiến), là
    loại cả chuỗi."""
    steps: list[_PlannedStep] = []
    for claim in _top_down(above):
        container_id = claim.container.container_id
        mip = optimization_services.find_suggestion(
            job.id,
            container_id,
            SuggestionSource.MIP,
        )
        if mip is None:
            return None, False
        steps.append(
            _PlannedStep(container_id=container_id, source=claim.slot, suggestion=mip),
        )
    if all(step.suggestion.seq is not None for step in steps):
        steps.sort(key=lambda step: step.suggestion.seq)
    if any(
        result_rules.chain_target_problem(
            step.suggestion.slot,
            retrieve_slot=retrieve_slot,
            avoid=avoid,
        )
        is not None
        for step in steps
    ):
        return steps, False
    try:
        violation = hc_rules.check_sequence(
            projection,
            [
                hc_rules.Move(source=step.source, target=step.suggestion.slot)
                for step in steps
            ],
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
    except ValueError:
        return steps, False
    return steps, violation is None


def _fallback_chain(
    order: WorkOrder,
    job: JobState,
) -> list[_PlannedStep] | None:
    """Chuỗi dự phòng (`plan_reshuffle`) trên bãi dự kiến của block lúc này (đọc trong
    khóa block), cho các container còn đè, tránh ô đích của lệnh (`_avoided_slots`);
    mỗi bước ghi một gợi ý `FALLBACK` của job. Không còn ô cho một container: None
    (không ghi gợi ý nào)."""
    state = yard_services.buried_state(order.container_id)
    if state is None:
        return None
    above = _blocking_above(order, state.above)
    moves = fallback_rules.plan_reshuffle(
        state.projection,
        state.slot,
        [claim.slot for claim in above],
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
        avoid=_avoided_slots(order),
    )
    if moves is None:
        return None
    return [
        _PlannedStep(
            container_id=move.container_id,
            source=move.source,
            suggestion=optimization_services.record_suggestion_core(
                move.container_id,
                move.target,
                SuggestionSource.FALLBACK,
                job_id=job.id,
            ),
        )
        for move in moves
    ]


def _write_chain(
    order_id: int,
    planned: Sequence[_PlannedStep],
) -> list[ChainStep] | None:
    """Ghi một chuỗi trong savepoint: mỗi bước một lệnh `RESHUFFLE` (`origin =
    RESHUFFLE`, `serves`, ô đích theo gợi ý qua `_set_target`), lệnh bước i phụ thuộc
    lệnh bước i-1 và lệnh được phục vụ phụ thuộc mọi lệnh của chuỗi (cause
    `RESHUFFLE`), phát hành từng lệnh (`release_core(SYSTEM)`), rồi gỡ `BURIED` khỏi
    lệnh được phục vụ (`_lift_buried`). Một lệnh không phát hành được, hoặc
    `SLOT_TAKEN` / `HC_VIOLATION`: rollback savepoint, trả None (cả chuỗi vi
    phạm)."""
    reshuffle = order_rules.DependencyCause.RESHUFFLE.value
    try:
        with transaction.atomic():
            created: list[OrderOutcome] = []
            for step in planned:
                source = SUGGESTION_TARGET_SOURCES[step.suggestion.source]
                created.append(
                    create_order_core(
                        SYSTEM,
                        order_rules.OrderKind.RESHUFFLE,
                        step.container_id,
                        order_rules.OrderOrigin.RESHUFFLE,
                        step.suggestion.slot,
                        source,
                        serves=order_id,
                        suggestion=step.suggestion,
                    ),
                )
            ids = [outcome.order.id for outcome in created]
            OrderDependency.objects.bulk_create(
                [
                    *(
                        OrderDependency(
                            order_id=later,
                            depends_on_id=earlier,
                            cause=reshuffle,
                        )
                        for earlier, later in pairwise(ids)
                    ),
                    *(
                        OrderDependency(
                            order_id=order_id,
                            depends_on_id=chain_id,
                            cause=reshuffle,
                        )
                        for chain_id in ids
                    ),
                ],
            )
            for outcome in created:
                current = WorkOrder.objects.get(pk=outcome.order.id)
                if not release_core(SYSTEM, current.pk, current.version).released:
                    raise _Rejected  # noqa: TRY301 (rollback savepoint)
            _lift_buried(order_id)
    except _Rejected:
        return None
    except DomainError as error:
        if error.code in {ErrorCode.SLOT_TAKEN, ErrorCode.HC_VIOLATION}:
            return None
        raise
    return [
        ChainStep(
            order_id=outcome.order.id,
            order_code=outcome.order.code,
            container_id=step.container_id,
            source=step.source,
            target=step.suggestion.slot,
            suggestion_id=step.suggestion.id,
        )
        for outcome, step in zip(created, planned, strict=True)
    ]


def _chain_from_job(
    order: WorkOrder,
    job: JobState,
    above: Sequence[Claim],
    projection: Projection,
    retrieve_slot: Slot | None = None,
) -> ReshuffleApplication:
    """Bước "còn lại" của `apply_reshuffle_outcome`: thử lần lượt chuỗi của bộ tối ưu
    (job `SUCCEEDED`), chuỗi dự phòng trên bãi lúc này, rồi tính lại dự phòng một lần
    sau khi rollback; mỗi chuỗi ghi trong một savepoint (`_write_chain`). Chuỗi bị
    loại lúc nộp (`optimization.rejections`, story 7.3 phần A) không có gợi ý `MIP`:
    `MIP_REJECTED` kèm `hc_codes`."""
    hc_codes: tuple[str, ...] | None = None
    if job.status is JobStatus.SUCCEEDED:
        mip, feasible = _mip_chain(
            job,
            above,
            projection,
            _avoided_slots(order),
            retrieve_slot,
        )
        rejected = optimization_services.rejections(job.id) if mip is None else {}
        if rejected:
            reason = FallbackReason.MIP_REJECTED
            hc_codes = tuple(
                dict.fromkeys(code for codes in rejected.values() for code in codes),
            )
        elif mip is None:
            reason = FallbackReason.NO_MIP_RESULT
        else:
            if feasible and (steps := _write_chain(order.pk, mip)) is not None:
                return ReshuffleApplication(
                    outcome=ApplyOutcome.CHAIN_CREATED,
                    order_id=order.pk,
                    steps=tuple(steps),
                    source=SuggestionSource.MIP,
                )
            reason = FallbackReason.MIP_REJECTED
    else:
        reason = _STATUS_FALLBACK_REASONS[job.status]
    recomputed = False
    planned = _fallback_chain(order, job)
    while planned is not None:
        if (steps := _write_chain(order.pk, planned)) is not None:
            return ReshuffleApplication(
                outcome=ApplyOutcome.CHAIN_CREATED,
                order_id=order.pk,
                steps=tuple(steps),
                source=SuggestionSource.FALLBACK,
                fallback_reason=reason,
                recomputed=recomputed,
                fallback_version=FALLBACK_VERSION,
                hc_codes=hc_codes,
            )
        if recomputed:
            break
        recomputed = True
        planned = _fallback_chain(order, job)
    return ReshuffleApplication(
        outcome=ApplyOutcome.NO_FEASIBLE_SLOT,
        order_id=order.pk,
        fallback_reason=reason,
        recomputed=recomputed,
        fallback_version=FALLBACK_VERSION,
        hc_codes=hc_codes,
    )


def _record_reshuffle_apply(job: JobState, result: ReshuffleApplication) -> None:
    """Nhật ký `OPTIMIZATION_JOB_APPLY` (tác nhân SYSTEM) của lần áp dụng job
    `RESHUFFLE` không dùng luật dự phòng: `after` là `apply_result`."""
    audit_services.record(
        SYSTEM,
        action=ACTION_OPTIMIZATION_JOB_APPLY,
        object_type=AUDIT_OBJECT_OPTIMIZATION_JOB,
        object_id=job.id,
        object_code=job.code,
        after=result.to_json(),
    )


def apply_reshuffle_outcome(order_id: int, job_id: int) -> ReshuffleApplication | None:
    """Áp dụng kết quả của job `RESHUFFLE` lên lệnh được phục vụ (hàm lõi; vỏ là
    `apply_job`). Trả None khi job đã áp dụng.

    1. Khóa dòng lệnh, rồi dòng job (`optimization.lock_for_apply`), rồi block và
       Container (`yard.lock_container_claim_blocks`; AD-28: WorkOrder → job → block →
       Container). Job đã áp dụng: None, không ghi gì. Job không phải của lệnh (chủ thể
       khác `ORDER` hay id khác) hoặc khác loại `RESHUFFLE`: ValueError.
    2. Lệnh không còn chờ chuỗi này (không có; không ở `PLANNING`/`PENDING_APPROVAL`
       với `blocked_reason` `BURIED`; không `SUSPENDED` với `BURIED` trong
       `suspend_reasons`; hay `current_job_id` khác job): chỉ đánh dấu job
       `SUPERSEDED_JOB`, không ghi gì khác.
    3. Đọc các container còn đè dưới khóa block (`yard.buried_state`,
       `_blocking_above`):
       - không còn: gỡ `BURIED` (`_lift_buried`), `NOT_BURIED`;
       - một container phía trên có lệnh đang hoạt động khác: giữ `BURIED`,
         `ABOVE_HAS_ORDER` nêu mã lệnh đó;
       - ô giữ chỗ thấp nhất phía trên là của chuỗi đảo khác hay của xe hạ bãi
         (`_reserved_above_code`): giữ `BURIED`, `ABOVE_HAS_ORDER` nêu mã lệnh giữ ô,
         kể cả khi bộ tối ưu nộp chuỗi hợp lệ. Lệnh đó xong hoặc nhả ô thì bước quét
         `sweep_held_loads` xin chuỗi mới;
       - còn lại (`_chain_from_job`): chuỗi `MIP`, chuỗi dự phòng, tính lại dự phòng một
         lần; đạt thì `CHAIN_CREATED` (mã các lệnh, nguồn), hết ứng viên thì
         `NO_FEASIBLE_SLOT` (giữ `BURIED`; bước quét thử lại sau
         `MIS_BURIED_RETRY_SECONDS`).
    4. Nhật ký tác nhân SYSTEM: `OPTIMIZATION_JOB_FALLBACK` (`_record_fallback`) khi
       dùng luật dự phòng, không thì `OPTIMIZATION_JOB_APPLY`.
    5. `optimization.mark_applied` trong cùng transaction, `apply_result` =
       `ReshuffleApplication.to_json()`.
    Lệnh được phục vụ bị hủy thì `_apply_transition` hủy các lệnh đảo chưa bắt đầu của
    chuỗi (`_cancel_serving_chain`); job chưa áp dụng của nó ra `SUPERSEDED_JOB` (lệnh
    đã mất `current_job_id`). Đổi ô thì không đụng chuỗi."""
    require_transaction()
    order = WorkOrder.objects.select_for_update().filter(pk=order_id).first()
    job = optimization_services.lock_for_apply(job_id)
    if job is None:
        return None
    if job.subject_id != order_id or job.subject_kind is not SubjectKind.ORDER:
        msg = (
            f"Job {job.code} thuộc {job.subject_kind} {job.subject_id}, "
            f"không phải lệnh {order_id}."
        )
        raise ValueError(msg)
    if job.kind is not JobKind.RESHUFFLE:
        msg = f"Job {job.code} loại {job.kind}: không phải job RESHUFFLE."
        raise ValueError(msg)
    if order is None or order.current_job_id != job.id or _buried_root(order) is None:
        result = ReshuffleApplication(
            outcome=ApplyOutcome.SUPERSEDED_JOB,
            order_id=order_id,
        )
        optimization_services.mark_applied(job.id, result.to_json())
        return result
    yard_services.lock_container_claim_blocks(order.container_id)
    state = yard_services.buried_state(order.container_id)
    above = [] if state is None else _blocking_above(order, state.above)
    if state is None or not above:
        _lift_buried(order.pk)
        result = ReshuffleApplication(
            outcome=ApplyOutcome.NOT_BURIED,
            order_id=order.pk,
        )
    elif (
        busy := _above_order_code(above) or _reserved_above_code(order, state)
    ) is not None:
        result = ReshuffleApplication(
            outcome=ApplyOutcome.ABOVE_HAS_ORDER,
            order_id=order.pk,
            above_order_code=busy,
        )
    else:
        result = _chain_from_job(order, job, above, state.projection, state.slot)
    if result.fallback_reason is not None:
        _record_fallback(job, result)
    else:
        _record_reshuffle_apply(job, result)
    optimization_services.mark_applied(job.id, result.to_json())
    return result


# ---------------------------------------------------------------------------
# Lệnh cổng của gate-in hạ hàng (FR-07, FR-09, NFR-11; story 5.4 phần A) và lệnh lấy
# ra của xe lấy hàng (`ensure_pickup_order`, story 5.7 phần A). `gate` gọi các hàm dưới
# (`operations` không import `gate`); `gate` không import `optimization`, nên đăng ký
# applier GATE_ORDER và đọc tiến độ job cũng đi qua đây.
# ---------------------------------------------------------------------------

# Nhật ký khi MIS tự hủy lệnh cổng không còn ô (khóa thêm vào `after`).
GATE_ORDER_CANCEL_CODE_KEY = "reason_code"


@dataclass(frozen=True, slots=True)
class GateOrderStart:
    """Lệnh cổng vừa tạo kèm job GATE_ORDER của nó."""

    order_id: int
    order_code: str
    job_id: int
    job_code: str


@dataclass(frozen=True, slots=True)
class GateOrderProgress:
    """Tiến độ của lệnh cổng cho endpoint trạng thái gate-in (chỉ đọc).

    `job_gave_up`: không còn chờ bộ tối ưu cho container (story 7.3 phần A): job hiện
    hành đã quá hạn hoặc bộ tối ưu báo không giải được (`EXPIRED`, `FAILED`), hoặc
    `SUCCEEDED` mà container không có gợi ý `MIP` (đề xuất bị loại hay không gửi);
    `fallback_ready`: job hiện hành đã có gợi ý dự phòng tính sẵn cho container (chỉ
    để tham khảo: không làm `stage` thành `FALLBACK`; cả hai False khi lệnh không còn
    job hiện hành); `target`, `source`,
    `rtg_id`, `rtg_code`: ô đích, nguồn ô đích, RTG của lệnh (None khi chưa có).
    `origin_slot` (lệnh lấy container khỏi ô, vd. `YARD_OUT` của xe lấy hàng, story 5.7
    phần A): ô container đang nằm (claim `OCCUPIED`); None với loại khác hoặc khi
    container không còn ở ô nào."""

    order_id: int
    order_code: str
    status: order_rules.OrderStatus
    job_gave_up: bool
    fallback_ready: bool
    target: Slot | None
    source: order_rules.TargetSource | None
    rtg_id: int | None
    rtg_code: str | None
    origin_slot: Slot | None = None


def create_gate_order_core(actor: Actor, container_id: int) -> GateOrderStart:
    """Tạo lệnh `YARD_IN` (`origin = GATE`) ở `PLANNING` cho container của lượt xe vừa
    xác nhận gate-in, rồi job `SINGLE` chủ thể `GATE_ORDER` xin ô đích (hàm lõi; gate
    gọi sau khi đã khóa dòng TruckVisit, đúng thứ tự khóa toàn cục).

    Lỗi giữ nguyên của `create_order_core` (container đã có lệnh đang hoạt động: 409
    `CONTAINER_HAS_ORDER`) và `create_placement_job_core`."""
    require_transaction()
    outcome = create_order_core(
        actor,
        order_rules.OrderKind.YARD_IN,
        container_id,
        order_rules.OrderOrigin.GATE,
    )
    job = create_placement_job_core(outcome.order.id, SubjectKind.GATE_ORDER)
    return GateOrderStart(
        order_id=outcome.order.id,
        order_code=outcome.order.code,
        job_id=job.id,
        job_code=job.code,
    )


def _refuse_non_gate(order: WorkOrder) -> WorkOrder:
    """Lệnh không phải lệnh cổng là ValueError (lỗi của bên gọi)."""
    if order.origin != order_rules.OrderOrigin.GATE.value:
        msg = f"Lệnh {order.code} không phải lệnh cổng (origin {order.origin})."
        raise ValueError(msg)
    return order


def mark_gated_in_core(order_id: int, at: datetime) -> None:
    """Ghi lúc xe của lệnh cổng qua cổng vào (`WorkOrder.gated_in_at`, hạng 2 của hàng
    đợi). Khóa dòng lệnh (404 khi không có); lệnh không phải lệnh cổng là ValueError."""
    require_transaction()
    order = _refuse_non_gate(_lock_order_row(order_id))
    order.gated_in_at = at
    _save(order, "gated_in_at")


def cancel_gate_order_core(order_id: int) -> WorkOrderView:
    """MIS tự hủy lệnh cổng khi áp dụng job không giữ được ô (tác nhân SYSTEM).

    Khóa như `cancel_order_core` (lệnh, block, Container); không kiểm `version` (MIS
    hủy ngay trong lần áp dụng đang giữ khóa lệnh). `CANCELLED` qua `_apply_transition`
    (nhả claim, xóa lý do, `current_job_id` rỗng), nhật ký `WORK_ORDER_CANCEL` với lý do
    là câu của `NO_FEASIBLE_SLOT` và `after.reason_code = NO_FEASIBLE_SLOT`. Lệnh không
    phải lệnh cổng là ValueError; lệnh đã kết thúc: 409 `INVALID_TRANSITION`."""
    require_transaction()
    order = _refuse_non_gate(_lock_order(order_id))
    reason = order_rules.Reason(code=order_rules.ReasonCode.NO_FEASIBLE_SLOT)
    outcome = _apply_transition(
        SYSTEM,
        order,
        order_rules.OrderStatus.CANCELLED,
        action=ACTION_WORK_ORDER_CANCEL,
        reason=f"{queue_rules.reason_text(reason)}.",
        extra_after={GATE_ORDER_CANCEL_CODE_KEY: reason.code.value},
    )
    return outcome.order


@dataclass(frozen=True, slots=True)
class GateOrderClosing:
    """Lệnh cổng của lượt xe Điều độ/Quản trị vừa đóng (retro Epic 5 A5): trạng thái
    trước và sau (`status_after` khác `status_before` chỉ khi vừa hủy). `working`: lệnh
    đang làm (`IN_PROGRESS`, hay `SUSPENDED` tạm dừng khi đang làm), không hủy."""

    order_id: int
    order_code: str
    status_before: order_rules.OrderStatus
    status_after: order_rules.OrderStatus
    working: bool


def cancel_gate_order_on_close_core(
    actor: Actor,
    order_id: int,
    reason: str,
) -> GateOrderClosing:
    """Hủy lệnh cổng khi Điều độ/Quản trị đóng lượt xe của nó (retro Epic 5 A5; hàm lõi,
    gate gọi sau khi đã khóa lượt và giao dịch).

    Như `cancel_gate_order_core` nhưng tác nhân là người dùng và lý do là lý do đóng lượt
    (bên gọi đã qua `clean_reason`); không kiểm `version`, bỏ qua `cancel_error` (xe đã
    vào cổng vẫn hủy được: chính lượt xe đang được đóng). Khóa như `cancel_order_core`
    (lệnh, block, Container). Lệnh đã kết thúc (`DONE`, `CANCELLED`): không đổi gì. Lệnh
    đang làm (`IN_PROGRESS`, hay `SUSPENDED` từ `IN_PROGRESS`: RTG có thể đang nâng
    container): không đổi gì, `working` True để bên gọi từ chối. Còn lại `CANCELLED` qua
    `_apply_transition` (nhả claim, xóa lý do, `current_job_id` rỗng; job đang chạy chỉ
    còn được đánh dấu `SUPERSEDED_JOB`; các lệnh `RESHUFFLE` chưa bắt đầu của chuỗi đảo
    phục vụ lệnh cũng bị hủy, lệnh đảo đang làm giữ nguyên), nhật ký
    `WORK_ORDER_CANCEL` kèm lý do. Lệnh không phải lệnh cổng là ValueError."""
    require_transaction()
    order = _refuse_non_gate(_lock_order(order_id))
    before = order_rules.OrderStatus(order.status)
    suspended_from = (
        None
        if order.suspended_from is None
        else order_rules.OrderStatus(order.suspended_from)
    )
    working = before is order_rules.OrderStatus.IN_PROGRESS or (
        before is order_rules.OrderStatus.SUSPENDED
        and suspended_from is order_rules.OrderStatus.IN_PROGRESS
    )
    after = before
    if not working and before not in order_rules.TERMINAL:
        _apply_transition(
            actor,
            order,
            order_rules.OrderStatus.CANCELLED,
            action=ACTION_WORK_ORDER_CANCEL,
            reason=reason,
        )
        after = order_rules.OrderStatus.CANCELLED
    return GateOrderClosing(
        order_id=order.pk,
        order_code=order.code,
        status_before=before,
        status_after=after,
        working=working,
    )


@dataclass(frozen=True, slots=True)
class GateOrderUndone:
    """Lệnh cổng vừa hủy vì GATE hoàn tác "Xác nhận gate-in" (story 5.11 phần A):
    trạng thái trước khi hủy."""

    order_id: int
    order_code: str
    status_before: order_rules.OrderStatus


def _serving_reshuffles(order: WorkOrder) -> list[order_rules.UndoDependent]:
    """Các lệnh `RESHUFFLE` phục vụ `order` (`serves`), theo id. Lệnh chưa kết thúc
    được khóa trước khi đọc (`_lock_orders_nowait`, như `_cancel_serving_chain`), để
    không lệnh nào bắt đầu giữa lúc kiểm và lúc hủy; lệnh đã kết thúc không đổi nữa."""
    rows = WorkOrder.objects.filter(
        kind=order_rules.OrderKind.RESHUFFLE.value,
        serves_id=order.pk,
    )
    _lock_orders_nowait(
        rows.exclude(
            status__in=[status.value for status in order_rules.TERMINAL],
        ).values_list("pk", flat=True),
    )
    return [
        order_rules.UndoDependent(
            code=code,
            status=order_rules.OrderStatus(status),
            suspended_from=(
                None
                if suspended_from is None
                else order_rules.OrderStatus(suspended_from)
            ),
        )
        for code, status, suspended_from in rows.order_by("pk").values_list(
            "code",
            "status",
            "suspended_from",
        )
    ]


def cancel_gate_order_on_undo_core(actor: Actor, order_id: int) -> GateOrderUndone:
    """Hủy lệnh cổng khi GATE hoàn tác "Xác nhận gate-in" (story 5.11 phần A; hàm lõi,
    gate gọi sau khi đã khóa lượt xe).

    Khóa như `cancel_order_core` (lệnh, block, Container), rồi các lệnh đảo chưa kết
    thúc phục vụ lệnh (`_serving_reshuffles`). Điều kiện 5-6
    (`order_rules.gate_undo_order_error`): lệnh cổng chưa bắt đầu, không lệnh đảo phục
    vụ nó đã bắt đầu; sai thì 409 `UNDO_NOT_ALLOWED` kèm câu, không ghi gì. Đạt:
    `CANCELLED` qua `_apply_transition` (nhả claim `RESERVED`, `clear_leaving` của lệnh
    lấy ra, xóa lý do, `current_job_id` rỗng, hủy chuỗi đảo chưa bắt đầu), nhật ký
    `WORK_ORDER_CANCEL` với lý do cố định `GATE_UNDO_CANCEL_REASON`. Không kiểm
    `version`, bỏ qua `cancel_error` (lệnh cổng đã gate-in: chính lần vào cổng đang
    được hoàn tác). Lệnh không phải lệnh cổng là ValueError."""
    require_transaction()
    order = _refuse_non_gate(_lock_order(order_id))
    before = order_rules.OrderStatus(order.status)
    suspended_from = (
        None
        if order.suspended_from is None
        else order_rules.OrderStatus(order.suspended_from)
    )
    if error := order_rules.gate_undo_order_error(
        order.code,
        before,
        suspended_from,
        serving=_serving_reshuffles(order),
    ):
        raise _undo_refused(error)
    _apply_transition(
        actor,
        order,
        order_rules.OrderStatus.CANCELLED,
        action=ACTION_WORK_ORDER_CANCEL,
        reason=order_rules.GATE_UNDO_CANCEL_REASON,
    )
    return GateOrderUndone(
        order_id=order.pk,
        order_code=order.code,
        status_before=before,
    )


def gate_order_progress(order_id: int) -> GateOrderProgress | None:
    """Tiến độ của lệnh cổng (chỉ đọc, không khóa); None khi không có lệnh."""
    order = WorkOrder.objects.filter(pk=order_id).first()
    if order is None:
        return None
    job_gave_up = False
    fallback_ready = False
    if order.current_job_id is not None:
        job = optimization_services.get_job(order.current_job_id)
        job_gave_up = job.status in {JobStatus.EXPIRED, JobStatus.FAILED} or (
            job.status is JobStatus.SUCCEEDED
            and optimization_services.find_suggestion(
                job.id,
                order.container_id,
                SuggestionSource.MIP,
            )
            is None
        )
        fallback_ready = (
            optimization_services.find_suggestion(
                job.id,
                order.container_id,
                SuggestionSource.FALLBACK,
            )
            is not None
        )
    rtg_code = None
    if order.rtg_id is not None:
        rtg = catalog_services.equipment_by_ids([order.rtg_id]).get(order.rtg_id)
        rtg_code = None if rtg is None else rtg.code
    origin_slot = None
    if order_rules.OrderKind(order.kind) in order_rules.LEAVING_KINDS:
        origin_slot = yard_services.occupied_slots([order.container_id]).get(
            order.container_id,
        )
    return GateOrderProgress(
        order_id=order.pk,
        order_code=order.code,
        status=order_rules.OrderStatus(order.status),
        job_gave_up=job_gave_up,
        fallback_ready=fallback_ready,
        target=_target_slot(order),
        source=(
            None
            if order.target_source is None
            else order_rules.TargetSource(order.target_source)
        ),
        rtg_id=order.rtg_id,
        rtg_code=rtg_code,
        origin_slot=origin_slot,
    )


def order_codes(order_ids: Iterable[int]) -> dict[int, str]:
    """Mã `L-` theo id lệnh (id không có thì bỏ qua). Một câu SQL; không có id nào thì
    không truy vấn. Chỉ đọc (vd. "Xe đang chờ" của `gate` nêu lệnh lấy ra)."""
    ids = sorted(set(order_ids))
    if not ids:
        return {}
    return dict(WorkOrder.objects.filter(pk__in=ids).values_list("pk", "code"))


def gate_order_slots(order_ids: Iterable[int]) -> dict[int, Slot | None]:
    """Ô xe cần tới theo id lệnh cổng (story 5.8 phần A: block-bay ở K3), đọc theo lô:
    lệnh lấy container khỏi ô (`LEAVING_KINDS`, vd. `YARD_OUT` của xe lấy hàng) là ô
    container đang nằm (claim `OCCUPIED`; đã nhấc lên xe thì None), lệnh khác (vd.
    `YARD_IN` của xe hạ hàng) là ô đích đang lưu (chưa có thì None). Lệnh `CANCELLED`
    luôn là None (không chỉ xe tới ô của lệnh đã hủy). Id không có thì bỏ qua. Số câu
    SQL không đổi theo số lệnh (lệnh, claim, mã block); không có id nào thì
    không truy vấn. Không khóa: bên gọi cần khớp với các câu khác thì chạy trong một
    transaction REPEATABLE READ."""
    ids = sorted(set(order_ids))
    if not ids:
        return {}
    all_orders = list(WorkOrder.objects.filter(pk__in=ids))
    cancelled = [
        order
        for order in all_orders
        if order.status == order_rules.OrderStatus.CANCELLED
    ]
    orders = [order for order in all_orders if order not in cancelled]
    leaving = {
        order.pk
        for order in orders
        if order_rules.OrderKind(order.kind) in order_rules.LEAVING_KINDS
    }
    occupied = yard_services.occupied_slots(
        order.container_id for order in orders if order.pk in leaving
    )
    target_block_ids = sorted(
        {
            order.target_block_id
            for order in orders
            if order.pk not in leaving and order.target_block_id is not None
        },
    )
    blocks = (
        catalog_services.block_snapshots(target_block_ids) if target_block_ids else {}
    )
    slots: dict[int, Slot | None] = {order.pk: None for order in cancelled}
    for order in orders:
        if order.pk in leaving:
            slots[order.pk] = occupied.get(order.container_id)
        elif order.target_block_id is not None and order.target_block_id in blocks:
            block = blocks[order.target_block_id]
            slots[order.pk] = ORDER_TARGET.to_slot(order, block.code)
        else:
            slots[order.pk] = None
    return slots


@dataclass(frozen=True, slots=True)
class PickupOrder:
    """Lệnh lấy ra (`YARD_OUT`) của xe lấy hàng; `created`: vừa tạo trong lời gọi này
    (False khi trả lệnh đang hoạt động sẵn có)."""

    order_id: int
    order_code: str
    created: bool


def ensure_pickup_order(actor: Actor, container_id: int) -> PickupOrder:
    """Nơi duy nhất tạo lệnh lấy ra (`YARD_OUT`) cho xe lấy hàng (hàm lõi; story 5.7
    phần A, AD-24). `gate` gọi khi container đủ điều kiện giao, sau khi đã khóa block
    (`lock_container_facts`) rồi dòng Container.

    - Container đã có lệnh `YARD_OUT` `origin = GATE` chưa kết thúc: trả lệnh đó
      (`created=False`), không ghi gì. Lệnh `YARD_OUT` khác nguồn (vd. Điều độ tạo)
      không dùng lại: `create_order_core` từ chối 409 `CONTAINER_HAS_ORDER`. Dòng
      lệnh khóa `FOR UPDATE NOWAIT` (lệnh có id chỉ biết sau khóa block/Container,
      `common/locks.py` bước 1c): bận thì PostgreSQL báo 55P03 và `@entrypoint` chạy
      lại cả lời gọi.
    - Chưa có: `create_order_core(YARD_OUT, origin=GATE)` rồi `release_core`. Phát hành
      có thể để lệnh ở `PLANNING` với `BURIED` (đã yêu cầu job `RESHUFFLE`, story 5.6):
      kết quả hợp lệ.
    Lỗi giữ nguyên của `create_order_core` (409 `CONTAINER_HAS_ORDER` khi container có
    lệnh khác; 409 `INVALID_TRANSITION` khi container không còn ô `OCCUPIED`). Unique
    một phần `operations_workorder_one_open_yard_out` chặn lệnh thứ hai ở CSDL."""
    require_transaction()
    existing = (
        WorkOrder.objects.select_for_update(nowait=True)
        .filter(
            container_id=container_id,
            kind=order_rules.OrderKind.YARD_OUT.value,
            origin=order_rules.OrderOrigin.GATE.value,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .order_by("pk")
        .first()
    )
    if existing is not None:
        return PickupOrder(
            order_id=existing.pk,
            order_code=existing.code,
            created=False,
        )
    outcome = create_order_core(
        actor,
        order_rules.OrderKind.YARD_OUT,
        container_id,
        order_rules.OrderOrigin.GATE,
    )
    release_core(actor, outcome.order.id, outcome.order.version)
    return PickupOrder(
        order_id=outcome.order.id,
        order_code=outcome.order.code,
        created=True,
    )


def register_gate_order_applier(
    apply: Callable[[int, int], object],
    give_up: Callable[[int, int], object],
) -> None:
    """Đăng ký cách áp dụng job chủ thể `GATE_ORDER` cho `worker-realtime` (gọi từ
    `gate.apps.ready()`; `gate` không import được `optimization`). Container cần xếp
    là container của lệnh cổng (`placement_containers`); `apply(job_id, order_id)` và
    `give_up(job_id, order_id)` (retro Epic 5 A4) là vỏ `@entrypoint` của `gate`."""
    realtime.register(
        SubjectKind.GATE_ORDER,
        realtime.Applier(
            containers=placement_containers,
            apply=apply,
            give_up=give_up,
        ),
    )


# ---------------------------------------------------------------------------
# Kế hoạch tàu từ danh sách dỡ/xếp (FR-14, AD-9, AD-13, AD-20, AD-28; story 6.1 phần
# A). Handler import (`operations/vessel_list_imports.py`) gọi các hàm lõi ở đây trong
# transaction của từng lô; job `VESSEL_BATCH` tạo ở hook kết thúc import.
# ---------------------------------------------------------------------------

AUDIT_OBJECT_VESSEL_PLAN = "VesselPlan"
ACTION_VESSEL_PLAN_CREATE = "VESSEL_PLAN_CREATE"
PLAN_NOT_COMPUTING = (
    "Kế hoạch {code} đang ở trạng thái {status}, không nhận thêm dòng của lần import."
)
PLAN_VOYAGE_MISSING = "Lần import không có chuyến hợp lệ để lập kế hoạch."


@dataclass(frozen=True, slots=True)
class PlanRef:
    """Một kế hoạch tàu (đọc): id, mã `KH-`, chuyến, trạng thái, job hiện hành."""

    id: int
    code: str
    vessel_visit_id: int
    status: plan_rules.PlanStatus
    current_job_id: int | None


def _plan_ref(plan: VesselPlan) -> PlanRef:
    return PlanRef(
        id=plan.pk,
        code=plan.code,
        vessel_visit_id=plan.vessel_visit_id,
        status=plan_rules.PlanStatus(plan.status),
        current_job_id=plan.current_job_id,
    )


def import_plan(import_id: int) -> PlanRef | None:
    """Kế hoạch của lần import `import_id` (None khi chưa có, vd. ở pha kiểm). Chỉ đọc,
    không khóa (lô ghi đã khóa dòng ở `lock_import_plan_core`)."""
    plan = VesselPlan.objects.filter(import_task_id=import_id).first()
    return None if plan is None else _plan_ref(plan)


def _creator_id(actor: Actor) -> int | None:
    """Tài khoản đứng sau tác nhân: chính tài khoản (USER), hay tài khoản được SYSTEM
    làm thay (bước của worker, AD-28); None khi không có."""
    if actor.kind is ActorKind.USER:
        return actor.id
    if actor.kind is ActorKind.SYSTEM:
        return actor.on_behalf_of
    return None


def lock_import_plan_core(
    actor: Actor,
    *,
    import_id: int,
    vessel_visit_id: int | None,
) -> PlanRef:
    """Kế hoạch của lần import, khóa dòng `FOR UPDATE` (hàm lõi; đầu mỗi lô ghi của danh
    sách dỡ/xếp, sau khóa dòng task kiểm và trước khóa block, thứ tự ở
    `common/locks.py`).

    - Chưa có (lô đầu): tạo kế hoạch `KH-…` của chuyến `vessel_visit_id`, `COMPUTING`,
      `import_task_id = import_id`, người tạo là người import. Chưa ghi nhật ký: hook
      kết thúc (`finish_import_plan_core`) ghi một lần `VESSEL_PLAN_CREATE` khi đã biết
      số lệnh. `vessel_visit_id` None: 422 `VALIDATION_ERROR`.
    - Đã có (lô sau, lần chạy lại): dùng lại. Kế hoạch không còn `COMPUTING` hay đã có
      job (vd. vừa bị hủy) thì 409 `INVALID_TRANSITION`: lô không ghi gì.
    Hai lô của cùng lần import đi lần lượt nhờ khóa dòng task kiểm của pipeline.
    """
    require_transaction()
    plan = (
        VesselPlan.objects.select_for_update().filter(import_task_id=import_id).first()
    )
    if plan is None:
        if vessel_visit_id is None:
            raise DomainError(ErrorCode.VALIDATION_ERROR, PLAN_VOYAGE_MISSING)
        plan = VesselPlan.objects.create(
            code=next_code(CodePrefix.KH),
            vessel_visit_id=vessel_visit_id,
            status=plan_rules.PlanStatus.COMPUTING.value,
            import_task_id=import_id,
            created_by_id=_creator_id(actor),
        )
        return _plan_ref(plan)
    status = plan_rules.PlanStatus(plan.status)
    if status is not plan_rules.PlanStatus.COMPUTING or plan.current_job_id is not None:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            PLAN_NOT_COMPUTING.format(code=plan.code, status=status.label),
        )
    return _plan_ref(plan)


@dataclass(frozen=True, slots=True)
class VesselListFacts:
    """Dữ kiện mà kiểm file danh sách dỡ/xếp cần (chỉ đọc):
    - `listed`: cặp (id chuyến, id lượt container) đã có trong danh sách của chuyến (có
      VesselListItem mà lệnh chưa `CANCELLED` và lượt container còn mở, cùng nghĩa "mở"
      với `containers.services.open_visits`: lượt đã đóng không thể vào file nữa);
    - `active_orders`: mã lệnh đang hoạt động (chưa `DONE`/`CANCELLED`) theo id lượt
      (lệnh id nhỏ nhất khi có nhiều);
    - `unusable_voyages`: câu lỗi theo id chuyến không dùng được cho danh sách
      (`unusable_vessel_visits`)."""

    listed: frozenset[tuple[int, int]]
    active_orders: Mapping[int, str]
    unusable_voyages: Mapping[int, str]


def unusable_vessel_visits() -> dict[int, str]:
    """Chuyến không nhận danh sách dỡ/xếp, theo id: câu lỗi cho dòng của file. Hiện là
    các chuyến đã hủy (story 6.6): "Chuyến … đã hủy.". Chuyến không tồn tại đã bị báo
    khi đọc cặp (Tên tàu, Số chuyến). Chỉ đọc."""
    return {
        visit_id: visit_cancel_rules.VISIT_CANCELLED.format(code=code)
        for visit_id, code in catalog_services.cancelled_vessel_visit_codes().items()
    }


def vessel_list_facts() -> VesselListFacts:
    """`VesselListFacts` (ba câu SQL `values_list`). Chỉ đọc.

    Dòng danh sách của kế hoạch thay thế chưa duyệt không tính: lệnh cũ còn sống thì
    dòng của nó đã tính, lệnh cũ đã hủy thì container import lại được (dòng thay thế
    của nó tự hủy lúc duyệt)."""
    listed = frozenset(
        VesselListItem.objects.exclude(
            work_order__status=order_rules.OrderStatus.CANCELLED.value,
        )
        .exclude(container__stage__in=containers_services.CLOSED_STAGE_VALUES)
        .exclude(plan_id__in=_pending_replacement_plan_ids())
        .order_by()
        .values_list("vessel_visit_id", "container_id"),
    )
    active: dict[int, str] = {}
    rows = (
        WorkOrder.objects.filter(
            _outside_open_replacements(),
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .order_by("pk")
        .values_list("container_id", "code")
    )
    for container_id, code in rows:
        active.setdefault(container_id, code)
    return VesselListFacts(
        listed=listed,
        active_orders=active,
        unusable_voyages=unusable_vessel_visits(),
    )


def create_plan_order_core(  # noqa: PLR0913 (một dòng của danh sách, gọi bằng tên)
    actor: Actor,
    plan: PlanRef,
    kind: plan_rules.ListKind,
    container_id: int,
    *,
    import_id: int,
    reason: str,
) -> WorkOrderView:
    """Một dòng hợp lệ của danh sách dỡ/xếp (hàm lõi; trong savepoint của dòng, sau khi
    lô đã khóa kế hoạch, block và dòng Container): đúng một lệnh và đúng một
    VesselListItem.

    - `DISCHARGE`: lệnh `DISCHARGE` `origin = PLAN` ở `PLANNING`, chưa có ô đích (job
      `VESSEL_BATCH` của hook kết thúc gợi ý ô; story 6.2 áp dụng).
    - `LOAD`: lệnh `LOAD` `origin = PLAN` ở `PENDING_APPROVAL`; container trong bãi thì
      đánh dấu lấy đi trên claim nguồn, chưa vào bãi hay chưa đủ điều kiện xếp thì
      `HELD` (`create_order_core(plan=...)`).
    Lỗi giữ nguyên của `create_order_core` (vd. 409 `CONTAINER_HAS_ORDER`)."""
    require_transaction()
    kind = plan_rules.ListKind(kind)
    outcome = create_order_core(
        actor,
        kind.order_kind,
        container_id,
        order_rules.OrderOrigin.PLAN,
        plan=PlanOrder(
            plan_id=plan.id,
            plan_code=plan.code,
            import_id=import_id,
            reason=reason,
        ),
    )
    VesselListItem.objects.create(
        vessel_visit_id=plan.vessel_visit_id,
        container_id=container_id,
        kind=kind.value,
        plan_id=plan.id,
        work_order_id=outcome.order.id,
    )
    return outcome.order


def finish_import_plan_core(actor: Actor, *, import_id: int, reason: str) -> None:
    """Hook kết thúc của import danh sách dỡ/xếp (hàm lõi; pipeline gọi một lần sau lô
    cuối, trong transaction riêng đã khóa dòng task kiểm). Idempotent.

    Khóa kế hoạch của lần import (`FOR UPDATE`), rồi các lệnh chưa `CANCELLED` của nó
    (id tăng; thứ tự VesselPlan → WorkOrder ở `common/locks.py`). Kế hoạch không có,
    hoặc đã kết thúc bước này (không còn `COMPUTING`, hay đã có job) thì không làm gì.
    Còn lại:
    - có lệnh `DISCHARGE`: kế hoạch ở `COMPUTING`; tạo job `VESSEL_BATCH` chủ thể
      `VESSEL_PLAN` hỏi ô cho container của các lệnh dỡ (theo id lệnh), hạn
      `MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS`; ghi `current_job_id` lên kế hoạch và từng
      lệnh dỡ. `worker-realtime` áp dụng job qua `apply_vessel_plan_job` (story 6.2);
    - chỉ có lệnh `LOAD`: kế hoạch sang `PENDING_APPROVAL`, không job;
    - không còn lệnh nào (mọi dòng bị bỏ): kế hoạch sang `CANCELLED`.
    Rồi nhật ký `VESSEL_PLAN_CREATE` (một lần): `after` gồm `import_id`, chuyến, trạng
    thái, số lệnh dỡ/xếp và `job_code` khi có job; lý do tự sinh của lần import.
    """
    require_transaction()
    plan = (
        VesselPlan.objects.select_for_update().filter(import_task_id=import_id).first()
    )
    if plan is None:
        return
    status = plan_rules.PlanStatus(plan.status)
    if status is not plan_rules.PlanStatus.COMPUTING or plan.current_job_id is not None:
        return
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan=plan)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .order_by("pk"),
    )
    discharge = [
        order for order in orders if order.kind == order_rules.OrderKind.DISCHARGE.value
    ]
    job = None
    target: plan_rules.PlanStatus | None = None
    if not orders:
        target = plan_rules.PlanStatus.CANCELLED
    elif discharge:
        job = optimization_services.create_job_core(
            JobKind.VESSEL_BATCH,
            SubjectKind.VESSEL_PLAN,
            plan.pk,
            [order.container_id for order in discharge],
        )
        WorkOrder.objects.filter(pk__in=[order.pk for order in discharge]).update(
            current_job_id=job.id,
            updated_at=clock.now(),
        )
        plan.current_job_id = job.id
    else:
        target = plan_rules.PlanStatus.PENDING_APPROVAL
    if target is not None:
        if error := plan_rules.plan_transition_error(status, target):
            raise DomainError(ErrorCode.INVALID_TRANSITION, error)
        plan.status = target.value
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "current_job_id", "updated_at"])
    after: dict[str, object] = {
        AUDIT_IMPORT_ID: import_id,
        "vessel_visit_id": plan.vessel_visit_id,
        "status": plan.status,
        "discharge_count": len(discharge),
        "load_count": len(orders) - len(discharge),
    }
    if job is not None:
        after["job_code"] = job.code
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_CREATE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        after=after,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Danh sách chuyến của D4 kèm số lệnh (story 6.1 phần A).
# ---------------------------------------------------------------------------

# Vai trò thấy số lệnh của chuyến ở D4; vai trò khác nhận None.
ORDER_COUNT_ROLES = frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER})


@dataclass(frozen=True, slots=True)
class VesselVisitRow(catalog_services.VesselVisitView):
    """Một chuyến của `GET /api/vessel-visits` kèm số lệnh (`order_count`: lệnh chưa
    `CANCELLED` thuộc kế hoạch tàu của chuyến; None với vai trò không được thấy)."""

    order_count: int | None = None


@dataclass(frozen=True, slots=True)
class VesselVisitRowPage:
    items: list[VesselVisitRow]
    # Tổng số chuyến, không chỉ trang này.
    count: int


def vessel_visit_order_counts(visit_ids: Iterable[int]) -> dict[int, int]:
    """Số lệnh chưa `CANCELLED` có `vessel_plan.vessel_visit` thuộc các chuyến, theo id
    chuyến (chuyến không có lệnh thì không có khóa), trừ dòng của kế hoạch thay thế
    đang mở (story 6.6: chúng thay lệnh cũ còn đếm ở kế hoạch bị thay). Một câu SQL
    gộp; không có id nào thì không truy vấn. Chỉ đọc."""
    ids = sorted(set(visit_ids))
    if not ids:
        return {}
    rows = (
        WorkOrder.objects.filter(vessel_plan__vessel_visit_id__in=ids)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .filter(_outside_open_replacements())
        .order_by()
        .values("vessel_plan__vessel_visit_id")
        .annotate(count=Count("pk"))
        .values_list("vessel_plan__vessel_visit_id", "count")
    )
    return dict(rows)


def list_vessel_visit_rows(
    actor: Actor,
    *,
    limit: int = MAX_LIMIT,
    offset: int = 0,
    open_only: bool = False,
) -> VesselVisitRowPage:
    """Danh sách chuyến (`list_vessel_visits`) kèm `order_count` cho D4. Chỉ Điều
    độ/Quản trị và Quản lý nhận số (vai trò đọc lại từ `identity`); vai trò khác
    (Khách hàng, GATE) nhận None. Số câu SQL không đổi theo số chuyến của trang. Chỉ
    đọc."""
    page = list_vessel_visits(limit=limit, offset=offset, open_only=open_only)
    return VesselVisitRowPage(
        items=_visit_rows(actor, page.items),
        count=page.count,
    )


def _visit_rows(
    actor: Actor,
    views: Sequence[catalog_services.VesselVisitView],
) -> list[VesselVisitRow]:
    """Các chuyến kèm `order_count` (None với vai trò không được thấy)."""
    brief = identity_services.user_brief(actor.id)
    sees = brief is not None and brief.role in ORDER_COUNT_ROLES
    counts = vessel_visit_order_counts(view.id for view in views) if sees else {}
    return [
        VesselVisitRow(
            **{name: getattr(view, name) for name in _VISIT_VIEW_FIELDS},
            order_count=counts.get(view.id, 0) if sees else None,
        )
        for view in views
    ]


def vessel_visit_row(actor: Actor, visit_id: int) -> VesselVisitRow:
    """Một chuyến như hàng của D4 (kèm `order_count`); không có: 404. Chỉ đọc."""
    return _visit_rows(actor, [catalog_services.get_vessel_visit(visit_id)])[0]


_VISIT_VIEW_FIELDS = tuple(
    field.name for field in dataclass_fields(catalog_services.VesselVisitView)
)


# ---------------------------------------------------------------------------
# Áp dụng job `VESSEL_BATCH` lên kế hoạch tàu (FR-14, AD-5, AD-13, NFR-08; story 6.2
# phần A): đường `VESSEL_PLAN` của `worker-realtime` (đăng ký ở `operations/apps.py`).
# ---------------------------------------------------------------------------

# MIS đổi trạng thái kế hoạch tàu (tác nhân SYSTEM khi áp dụng job).
ACTION_VESSEL_PLAN_STATUS = "VESSEL_PLAN_STATUS"
# Điều độ/Quản trị yêu cầu tính lại và hủy kế hoạch tàu (story 6.3 phần A).
ACTION_VESSEL_PLAN_RECOMPUTE = "VESSEL_PLAN_RECOMPUTE"
ACTION_VESSEL_PLAN_CANCEL = "VESSEL_PLAN_CANCEL"
# Điều độ/Quản trị duyệt kế hoạch tàu, hay phát hành tiếp các dòng còn lại của kế hoạch
# đã duyệt (story 6.4 phần A).
ACTION_VESSEL_PLAN_APPROVE = "VESSEL_PLAN_APPROVE"
# Khóa của `apply_result` và của nhật ký dùng luật dự phòng.
PLAN_PLACED_COUNT = "placed_count"
PLAN_UNPLACED_COUNT = "unplaced_count"
# Job đã kết thúc ở các trạng thái này (đã áp dụng): kế hoạch dùng luật dự phòng vì bộ
# tối ưu không trả kết quả (`fallback_used` của D3, banner "120 giây").
PLAN_FALLBACK_STATUSES = frozenset(_STATUS_FALLBACK_REASONS)


@dataclass(frozen=True, slots=True)
class PlanApplication:
    """Kết quả áp dụng một job `VESSEL_BATCH` lên kế hoạch. `to_json()` là
    `apply_result` của job: `PLAN_APPLIED` kèm số dòng có ô / không có ô, hoặc
    `SUPERSEDED_JOB` (kế hoạch không đổi gì)."""

    outcome: ApplyOutcome
    plan_id: int
    placed_count: int = 0
    unplaced_count: int = 0
    # Mã vi phạm (không trùng, theo thứ tự gặp) của các đề xuất MIP bị loại lúc nộp
    # (story 7.3 phần A); None khi không có đề xuất nào bị loại.
    hc_codes: tuple[str, ...] | None = None

    def to_json(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "outcome": self.outcome.value,
            "plan_id": self.plan_id,
            PLAN_PLACED_COUNT: self.placed_count,
            PLAN_UNPLACED_COUNT: self.unplaced_count,
        }
        if self.hc_codes is not None:
            result["hc_codes"] = list(self.hc_codes)
        return result


def vessel_plan_containers(plan_id: int) -> list[int]:
    """`Applier.containers` của chủ thể `VESSEL_PLAN`: container của các lệnh
    `DISCHARGE` chưa hủy của kế hoạch, theo thứ tự kế hoạch (`VesselListItem.id`); rỗng
    khi không có kế hoạch. Chỉ đọc, không khóa. (Bước tính sẵn của `worker-realtime`
    chỉ xét job `SINGLE`, nên hiện chỉ để đủ hợp đồng của bảng điều phối.)"""
    return list(
        WorkOrder.objects.filter(
            vessel_plan_id=plan_id,
            kind=order_rules.OrderKind.DISCHARGE.value,
        )
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .order_by("vessel_list_item__id", "pk")
        .values_list("container_id", flat=True),
    )


def _to_pending_approval(order: WorkOrder, plan_code: str) -> None:
    """Lệnh dỡ của kế hoạch sang `PENDING_APPROVAL` (tác nhân SYSTEM, nhật ký
    `WORK_ORDER_STATUS` kèm mã kế hoạch); có ô đích thì `yard.reserve` kiểm HC."""
    _apply_transition(
        SYSTEM,
        order,
        order_rules.OrderStatus.PENDING_APPROVAL,
        action=ACTION_WORK_ORDER_STATUS,
        reason="",
        extra_after={AUDIT_PLAN_CODE: plan_code},
    )


def _try_plan_suggestion(
    order_id: int,
    suggestion: Suggestion,
    plan_code: str,
    job_code: str,
) -> bool:
    """Thử giữ ô của một gợi ý cho lệnh dỡ của kế hoạch trong một savepoint: đọc lại
    dòng lệnh (đã khóa), khóa block của ô và dòng Container
    (`yard.lock_container_claim_blocks`), rồi:
    - lệnh còn `PLANNING`: `_set_target(ô, nguồn, gợi ý)`, rồi sang `PENDING_APPROVAL`:
      bước này gọi `yard.reserve`, nên HC được kiểm lại trong khóa và thấy cả claim
      của các dòng trước;
    - lệnh đã `PENDING_APPROVAL` (dòng của lần tính lại, story 6.3): `_set_target(ô,
      nguồn, gợi ý)` gọi thẳng `yard.reserve` (kiểm HC trong khóa), không chuyển trạng
      thái; gỡ `NO_FEASIBLE_SLOT`/HC (`_clear_plan_block`), `version` + 1, nhật ký
      `WORK_ORDER_PLAN_TARGET` (SYSTEM).

    Mọi `DomainError` trong savepoint (`SLOT_TAKEN`, `HC_VIOLATION`, ô ngoài block đã
    đổi bố cục...) là ứng viên bị từ chối: rollback savepoint, False. Một dòng lỗi
    không làm hỏng cả lần áp dụng (job không bị nhận lại mãi). Lỗi khác vẫn ném."""
    source = SUGGESTION_TARGET_SOURCES[suggestion.source]
    try:
        with transaction.atomic():
            order = _lock_order_row(order_id)
            yard_services.lock_container_claim_blocks(
                order.container_id,
                [suggestion.slot],
            )
            if order.status == order_rules.OrderStatus.PENDING_APPROVAL.value:
                before = _audit_state(order)
                orphaned = _set_target(order, suggestion.slot, source, suggestion)
                _clear_plan_block(order)
                order.version += 1
                _save(order, "blocked_reason", "version")
                _record_plan_target(
                    SYSTEM,
                    order,
                    before,
                    plan_code=plan_code,
                    job_code=job_code,
                )
                _suspend_orphaned(SYSTEM, order, orphaned)
            else:
                _set_target(order, suggestion.slot, source, suggestion)
                _to_pending_approval(order, plan_code)
    except DomainError:
        return False
    return True


def _clear_plan_block(order: WorkOrder) -> bool:
    """Gỡ `blocked_reason` thuộc ô đích của dòng kế hoạch (chưa lưu): `NO_FEASIBLE_SLOT`
    hay mã HC (`HC_1`…, như `order_rules.hc_reason_code`). Dòng vừa nhả ô hay vừa nhận
    ô mới đã kiểm HC thì cảnh báo cũ không còn đúng. `CASCADE` và lý do khác giữ
    nguyên. Trả True khi có gỡ."""
    blocked = order_rules.blocked_from_json(order.blocked_reason)
    if blocked is None or (
        blocked.code is not order_rules.ReasonCode.NO_FEASIBLE_SLOT
        and blocked.code not in _HC_REASONS
    ):
        return False
    order.blocked_reason = {}
    return True


# Ô đích của dòng kế hoạch tàu đổi do tính lại (nhả ô) hay do áp dụng job lên dòng
# đã `PENDING_APPROVAL` (story 6.3); dòng đổi trạng thái thì dùng `WORK_ORDER_STATUS`.
ACTION_WORK_ORDER_PLAN_TARGET = "WORK_ORDER_PLAN_TARGET"


def _record_plan_target(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    actor: Actor,
    order: WorkOrder,
    before: dict[str, object],
    *,
    plan_code: str,
    job_code: str,
    reason: str = "",
) -> None:
    """Nhật ký `WORK_ORDER_PLAN_TARGET` của một dòng kế hoạch: trạng thái trước/sau
    (`_audit_state`) kèm mã kế hoạch và mã job."""
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_PLAN_TARGET,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after={
            **_audit_state(order),
            AUDIT_PLAN_CODE: plan_code,
            "job_code": job_code,
        },
        reason=reason,
    )


def _plan_row_without_slot(order_id: int, plan_code: str, job_code: str) -> None:
    """Dòng không còn ô khả thi: không có ô đích (ô đang có, nếu có, bị bỏ),
    `blocked_reason = NO_FEASIBLE_SLOT` (hiện ở "Cần xử lý" và cảnh báo của D3). Lệnh
    `PLANNING` sang `PENDING_APPROVAL`; lệnh đã `PENDING_APPROVAL` (dòng của lần tính
    lại, story 6.3) giữ trạng thái, `version` + 1, nhật ký `WORK_ORDER_PLAN_TARGET`
    (SYSTEM)."""
    order = _lock_order(order_id)
    before = _audit_state(order)
    orphaned: tuple[int, ...] = ()
    if order.target_block_id is not None:
        orphaned = _set_target(order, None, None)
    reason = order_rules.Reason(
        code=order_rules.ReasonCode.NO_FEASIBLE_SLOT,
        root=order.pk,
    )
    order.blocked_reason = order_rules.blocked_to_json(reason)
    if order.status == order_rules.OrderStatus.PENDING_APPROVAL.value:
        order.version += 1
        _save(order, "blocked_reason", "version")
        _record_plan_target(
            SYSTEM,
            order,
            before,
            plan_code=plan_code,
            job_code=job_code,
        )
        _suspend_orphaned(SYSTEM, order, orphaned)
        return
    _save(order, "blocked_reason")
    _to_pending_approval(order, plan_code)


def _keep_plan_target(order_id: int, plan_code: str) -> bool:
    """Lệnh dỡ `PLANNING` của kế hoạch không thuộc job đang áp dụng (vd. đã sửa tay):
    sang `PENDING_APPROVAL` giữ ô đích và nguồn đang có, trong một savepoint (`reserve`
    kiểm lại HC). Không có ô đích, hoặc bị từ chối (`DomainError`): rollback, False."""
    try:
        with transaction.atomic():
            order = _lock_order(order_id)
            if order.target_block_id is None:
                raise _Rejected  # noqa: TRY301 (rollback savepoint)
            _to_pending_approval(order, plan_code)
    except _Rejected, DomainError:
        return False
    return True


class _PlanPlacer:
    """Chọn và giữ ô cho từng dòng dỡ của một lần áp dụng, theo thứ tự kế hoạch.

    Gợi ý dự phòng của cả lô tính cộng dồn trên một bãi dự kiến trong bộ nhớ
    (`optimization.FallbackBatch`), tạo lần đầu cần tới (dòng đầu tiên phải dùng dự
    phòng): bãi đọc lúc đó đã gồm các ô MIP vừa giữ trong transaction này.
    `used_fallback`: có dòng phải dùng luật dự phòng; `mip_rejected`: có gợi ý MIP bị
    từ chối."""

    def __init__(
        self,
        job: JobState,
        plan_code: str,
        container_ids: Sequence[int],
    ) -> None:
        self.job = job
        self.plan_code = plan_code
        self.container_ids = container_ids
        self._batch: optimization_services.FallbackBatch | None = None
        self.used_fallback = False
        self.mip_rejected = False
        # Đề xuất bị loại lúc nộp (story 7.3 phần A): container -> mã vi phạm.
        self._rejections = (
            optimization_services.rejections(job.id)
            if job.status is JobStatus.SUCCEEDED
            else {}
        )
        self._hc_codes: dict[str, None] = {}

    @property
    def batch(self) -> optimization_services.FallbackBatch:
        if self._batch is None:
            self._batch = optimization_services.FallbackBatch(
                self.container_ids,
                job_id=self.job.id,
            )
        return self._batch

    def _accept(self, container_id: int, suggestion: Suggestion) -> None:
        if self._batch is not None:
            self._batch.accept(container_id, suggestion.slot)

    def _fallback(self, order: WorkOrder) -> bool:
        """Ô dự phòng trên bãi trong bộ nhớ; không có ô hoặc bị từ chối thì đọc lại bãi
        và thử đúng một lần nữa."""
        self.used_fallback = True
        container_id = order.container_id
        for attempt in range(2):
            if attempt:
                self.batch.refresh()
            suggestion = self.batch.suggest(container_id)
            if suggestion is not None and _try_plan_suggestion(
                order.pk,
                suggestion,
                self.plan_code,
                self.job.code,
            ):
                self._accept(container_id, suggestion)
                return True
        return False

    def place(self, order: WorkOrder) -> bool:
        """Giữ ô cho một dòng; False khi không còn ô (dòng đã sang `PENDING_APPROVAL`
        không ô đích). Ứng viên lần lượt: gợi ý MIP của job (chỉ khi `SUCCEEDED`), rồi
        luật dự phòng (`_fallback`)."""
        container_id = order.container_id
        if self.job.status is JobStatus.SUCCEEDED:
            mip = optimization_services.find_suggestion(
                self.job.id,
                container_id,
                SuggestionSource.MIP,
            )
            if mip is not None:
                if _try_plan_suggestion(order.pk, mip, self.plan_code, self.job.code):
                    self._accept(container_id, mip)
                    return True
                self.mip_rejected = True
            elif (codes := self._rejections.get(container_id)) is not None:
                self.mip_rejected = True
                self._hc_codes.update(dict.fromkeys(codes))
        if self._fallback(order):
            return True
        _plan_row_without_slot(order.pk, self.plan_code, self.job.code)
        return False

    def fallback_reason(self) -> FallbackReason | None:
        """Vì sao lần áp dụng dùng luật dự phòng (None khi không dòng nào dùng): job
        `EXPIRED`/`FAILED`; job `SUCCEEDED` mà có gợi ý MIP bị từ chối thì
        `MIP_REJECTED`, còn lại `NO_MIP_RESULT`."""
        if not self.used_fallback:
            return None
        if (reason := _STATUS_FALLBACK_REASONS.get(self.job.status)) is not None:
            return reason
        if self.mip_rejected:
            return FallbackReason.MIP_REJECTED
        return FallbackReason.NO_MIP_RESULT

    def hc_codes(self) -> tuple[str, ...] | None:
        """Mã vi phạm của các đề xuất bị loại lúc nộp mà lần áp dụng gặp; None khi
        không có."""
        return tuple(self._hc_codes) or None


def _plan_rows(
    plan_id: int,
    orders: Sequence[WorkOrder],
    job_id: int,
) -> list[WorkOrder]:
    """Dòng được xét của lần áp dụng: lệnh `DISCHARGE` chưa phát hành (`PLANNING`, hay
    `PENDING_APPROVAL` của lần tính lại, story 6.3) có job hiện hành là job đang áp
    dụng, theo thứ tự kế hoạch (`VesselListItem.id`, thứ tự file). Dòng sửa tay đã mất
    `current_job_id` nên không bao giờ bị ghi đè."""
    return _in_plan_order(
        plan_id,
        [
            order
            for order in orders
            if order.kind == order_rules.OrderKind.DISCHARGE.value
            and order_rules.OrderStatus(order.status) in order_rules.UNRELEASED
            and order.current_job_id == job_id
        ],
    )


def _in_plan_order(plan_id: int, orders: Iterable[WorkOrder]) -> list[WorkOrder]:
    """Các lệnh của kế hoạch theo thứ tự kế hoạch (`VesselListItem.id`, thứ tự file)."""
    item_ids = dict(
        VesselListItem.objects.filter(plan_id=plan_id)
        .order_by()
        .values_list("work_order_id", "pk"),
    )
    return sorted(orders, key=lambda order: (item_ids.get(order.pk, 0), order.pk))


def _finish_plan(
    plan: VesselPlan,
    job: JobState,
    result: PlanApplication,
    *,
    target: plan_rules.PlanStatus,
    reason: FallbackReason | None,
) -> None:
    """Cuối lần áp dụng: kế hoạch `COMPUTING → target` (`PENDING_APPROVAL`, hoặc
    `CANCELLED` khi không còn lệnh nào chưa hủy) kèm nhật ký `VESSEL_PLAN_STATUS`
    (SYSTEM); có dòng dùng luật dự phòng (`reason`) thì đúng một nhật ký
    `OPTIMIZATION_JOB_FALLBACK` (SYSTEM) cho job."""
    current = plan_rules.PlanStatus(plan.status)
    if error := plan_rules.plan_transition_error(current, target):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    plan.status = target.value
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "updated_at"])
    audit_services.record(
        SYSTEM,
        action=ACTION_VESSEL_PLAN_STATUS,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": current.value},
        after={"status": target.value, "job_code": job.code},
    )
    if reason is not None:
        audit_services.record(
            SYSTEM,
            action=ACTION_OPTIMIZATION_JOB_FALLBACK,
            object_type=AUDIT_OBJECT_OPTIMIZATION_JOB,
            object_id=job.id,
            object_code=job.code,
            after={
                "reason": reason.value,
                AUDIT_PLAN_CODE: plan.code,
                PLAN_PLACED_COUNT: result.placed_count,
                PLAN_UNPLACED_COUNT: result.unplaced_count,
                "fallback_version": FALLBACK_VERSION,
                "outcome": result.outcome.value,
            },
        )


def apply_vessel_plan_outcome(plan_id: int, job_id: int) -> PlanApplication | None:
    """Áp dụng kết quả của job `VESSEL_BATCH` lên kế hoạch tàu (hàm lõi; vỏ là
    `apply_vessel_plan_job`). Trả None khi job đã áp dụng.

    1. Khóa kế hoạch, rồi mọi WorkOrder của kế hoạch (id tăng), rồi dòng job
       (`optimization.lock_for_apply`; thứ tự ở `common/locks.py`), rồi block/Container
       theo từng dòng. Job đã áp dụng: None, không ghi gì. Job không phải của kế hoạch
       (`subject_id`/`subject_kind`) hay khác loại `VESSEL_BATCH`: ValueError.
    2. Job không còn hiện hành (kế hoạch không có, không `COMPUTING`, hoặc
       `current_job_id` khác job): chỉ đánh dấu job `SUPERSEDED_JOB`.
    3. Mỗi dòng (`_plan_rows`, thứ tự file; gồm dòng `PENDING_APPROVAL` của lần tính
       lại, story 6.3) qua `_PlanPlacer.place`: ô MIP (job `SUCCEEDED`) rồi ô dự phòng
       cộng dồn; không có ô hoặc bị từ chối thì thử lại đúng một lần với ô dự phòng
       trên bãi đọc lại; vẫn không có thì `PENDING_APPROVAL` không ô đích,
       `NO_FEASIBLE_SLOT`. Dòng đã `PENDING_APPROVAL` không chuyển trạng thái.
    4. Lệnh dỡ `PLANNING` khác của kế hoạch (không thuộc job, vd. đã sửa tay): sang
       `PENDING_APPROVAL` giữ ô đích (`_keep_plan_target`); không được thì không ô
       đích, `NO_FEASIBLE_SLOT`. Lệnh đã hủy và lệnh `LOAD` không đổi.
    5. Kế hoạch `PENDING_APPROVAL` (không còn lệnh nào chưa hủy: `CANCELLED`), nhật ký
       (`_finish_plan`), rồi `optimization.mark_applied` với `PLAN_APPLIED` và số dòng
       có ô / không có ô.
    Kế hoạch thay thế đang mở (story 6.6, `_replacement_pending`) đi nhánh riêng
    `_apply_replacement_outcome` thay cho bước 3-5: ô đề xuất, không claim, không
    bao giờ dùng luật dự phòng.
    Ứng viên ở block khác lấy khóa block muộn: gặp deadlock thì `@entrypoint` chạy lại
    cả lần áp dụng, như `apply_job_outcome`.
    """
    require_transaction()
    plan = VesselPlan.objects.select_for_update().filter(pk=plan_id).first()
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan_id=plan_id)
        .order_by("pk"),
    )
    job = optimization_services.lock_for_apply(job_id)
    if job is None:
        return None
    if job.subject_id != plan_id or job.subject_kind is not SubjectKind.VESSEL_PLAN:
        msg = (
            f"Job {job.code} thuộc {job.subject_kind} {job.subject_id}, "
            f"không phải kế hoạch {plan_id}."
        )
        raise ValueError(msg)
    if job.kind is not JobKind.VESSEL_BATCH:
        msg = f"Job {job.code} loại {job.kind}: chỉ áp dụng job VESSEL_BATCH."
        raise ValueError(msg)
    if (
        plan is None
        or plan.status != plan_rules.PlanStatus.COMPUTING.value
        or plan.current_job_id != job.id
    ):
        result = PlanApplication(outcome=ApplyOutcome.SUPERSEDED_JOB, plan_id=plan_id)
        optimization_services.mark_applied(job.id, result.to_json())
        return result
    if _replacement_pending(plan):
        result = _apply_replacement_outcome(plan, orders, job)
        optimization_services.mark_applied(job.id, result.to_json())
        return result
    rows = _plan_rows(plan.pk, orders, job.id)
    placer = _PlanPlacer(job, plan.code, [order.container_id for order in rows])
    placed = sum(1 for order in rows if placer.place(order))
    row_ids = {order.pk for order in rows}
    strays = [
        order
        for order in orders
        if order.pk not in row_ids
        and order.kind == order_rules.OrderKind.DISCHARGE.value
        and order.status == order_rules.OrderStatus.PLANNING.value
    ]
    for order in strays:
        if _keep_plan_target(order.pk, plan.code):
            placed += 1
        else:
            _plan_row_without_slot(order.pk, plan.code, job.code)
    result = PlanApplication(
        outcome=ApplyOutcome.PLAN_APPLIED,
        plan_id=plan.pk,
        placed_count=placed,
        unplaced_count=len(rows) + len(strays) - placed,
        hc_codes=placer.hc_codes(),
    )
    alive = any(
        order.status != order_rules.OrderStatus.CANCELLED.value for order in orders
    )
    _finish_plan(
        plan,
        job,
        result,
        target=(
            plan_rules.PlanStatus.PENDING_APPROVAL
            if alive
            else plan_rules.PlanStatus.CANCELLED
        ),
        reason=placer.fallback_reason(),
    )
    optimization_services.mark_applied(job.id, result.to_json())
    return result


@entrypoint
def apply_vessel_plan_job(job_id: int, plan_id: int) -> PlanApplication | None:
    """`Applier.apply` của chủ thể `VESSEL_PLAN` (`plan_id` là id kế hoạch): vỏ
    `@entrypoint` của `apply_vessel_plan_outcome` (tác nhân SYSTEM)."""
    return apply_vessel_plan_outcome(plan_id, job_id)


def give_up_vessel_plan_job_core(plan_id: int, job_id: int) -> PlanApplication | None:
    """Bỏ cuộc với job `VESSEL_BATCH` áp dụng lỗi quá `MIS_JOB_APPLY_MAX_ATTEMPTS` lần
    (hàm lõi; retro Epic 5 A4). Khóa như `apply_vessel_plan_outcome` (kế hoạch, mọi
    WorkOrder của kế hoạch theo id tăng, rồi job; kiểm lại `applied_at` trong khóa):
    job đã áp dụng thì None, không ghi gì. Job không phải của kế hoạch: ValueError.
    Job không còn hiện hành (kế hoạch không có, không `COMPUTING`, hay
    `current_job_id` khác job): chỉ đánh dấu job `SUPERSEDED_JOB`. Kế hoạch thay thế
    đang mở (story 6.6): `_fail_replacement` như job không có kết quả (kế hoạch
    `CANCELLED` kèm `failure`, outcome `REPLACEMENT_FAILED`). Còn lại chỉ đánh dấu job
    `APPLY_FAILED`; kế hoạch giữ `COMPUTING` (Điều độ hủy rồi tạo lại bằng nút có
    sẵn)."""
    require_transaction()
    plan = VesselPlan.objects.select_for_update().filter(pk=plan_id).first()
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan_id=plan_id)
        .order_by("pk"),
    )
    job = optimization_services.lock_for_apply(job_id)
    if job is None:
        return None
    if job.subject_id != plan_id or job.subject_kind is not SubjectKind.VESSEL_PLAN:
        msg = (
            f"Job {job.code} thuộc {job.subject_kind} {job.subject_id}, "
            f"không phải kế hoạch {plan_id}."
        )
        raise ValueError(msg)
    if (
        plan is None
        or plan.status != plan_rules.PlanStatus.COMPUTING.value
        or plan.current_job_id != job.id
    ):
        result = PlanApplication(outcome=ApplyOutcome.SUPERSEDED_JOB, plan_id=plan_id)
    elif _replacement_pending(plan):
        result = _fail_replacement(plan, job, _plan_rows(plan.pk, orders, job.id))
    else:
        result = PlanApplication(outcome=ApplyOutcome.APPLY_FAILED, plan_id=plan_id)
    optimization_services.mark_applied(job.id, result.to_json())
    return result


@entrypoint
def give_up_vessel_plan_job(job_id: int, plan_id: int) -> PlanApplication | None:
    """`Applier.give_up` của chủ thể `VESSEL_PLAN`: vỏ `@entrypoint` của
    `give_up_vessel_plan_job_core`."""
    return give_up_vessel_plan_job_core(plan_id, job_id)


# ---------------------------------------------------------------------------
# Đọc kế hoạch tàu cho D3 và mục "Kế hoạch chờ duyệt" của D1 (story 6.2 phần A).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VesselPlanRow:
    """Một kế hoạch tàu của danh sách D3: mã, chuyến, trạng thái, số lệnh chưa hủy
    (tổng, dỡ, xếp); `supersedes_code`: mã kế hoạch mà kế hoạch này thay (kế hoạch thay
    thế, story 6.6), None với kế hoạch thường."""

    id: int
    code: str
    vessel_visit_id: int
    visit_code: str
    status: plan_rules.PlanStatus
    status_label: str
    order_count: int
    discharge_count: int
    load_count: int
    created_at: datetime
    updated_at: datetime
    supersedes_code: str | None


@dataclass(frozen=True, slots=True)
class VesselPlanPage:
    items: list[VesselPlanRow]
    # Tổng số kế hoạch (sau lọc), không chỉ trang này.
    count: int


@dataclass(frozen=True, slots=True)
class PlanIssue:
    """Vấn đề của một dòng kế hoạch (`blocked_reason` của lệnh): mã và câu tiếng Việt
    (`queue_rules.reason_text`)."""

    reason_code: order_rules.ReasonCode
    message: str


@dataclass(frozen=True, slots=True)
class VesselPlanItem:
    """Một lệnh chưa hủy của kế hoạch, theo thứ tự kế hoạch."""

    id: int
    code: str
    kind: order_rules.OrderKind
    kind_label: str
    container: OrderContainer
    status: order_rules.OrderStatus
    status_label: str
    target: Slot | None
    target_source: order_rules.TargetSource | None
    issue: PlanIssue | None
    # `version` của lệnh (sửa dòng gửi lại; story 6.3).
    version: int
    # Mã RTG nhận lệnh (story 6.4: hiện sau khi duyệt); None khi chưa gán.
    rtg_code: str | None
    # Kế hoạch thay thế (story 6.6): mã ô đề xuất (chưa giữ chỗ) và mã lệnh cũ mà dòng
    # thay cho; None khi không có.
    proposed_target: str | None
    replaces_code: str | None
    # Story 7.3 phần B: job, nguồn cuối cùng và lý do qua bộ tối ưu; None khi dòng không
    # có job (lệnh xếp, hay sửa tay đã xóa `current_job_id` và gợi ý đã áp dụng). Dòng
    # còn job mà ô đích nguồn MANUAL: lý do `MANUAL_OVERRIDE`.
    optimizer: OptimizerInfo | None = None


@dataclass(frozen=True, slots=True)
class VesselPlanSummary:
    """Thanh tóm tắt của D3: số lệnh chưa hủy, số dòng sửa tay (nguồn `MANUAL`), số
    dòng dự phòng (nguồn `FALLBACK`), số cảnh báo (lệnh chưa hủy có
    `blocked_reason`)."""

    order_count: int
    edited_count: int
    fallback_count: int
    warning_count: int


@dataclass(frozen=True, slots=True)
class VesselPlanDetail(VesselPlanRow):
    """Chi tiết kế hoạch: phần đầu như dòng danh sách, hạn job khi `COMPUTING`,
    `fallback_used` (job hiện hành đã áp dụng và kết thúc ở `EXPIRED`/`FAILED`, tức bộ
    tối ưu không trả kết quả: banner "120 giây" của D3; job `SUCCEEDED` mà vài dòng
    dùng dự phòng thì vẫn False, các dòng đó có nguồn `FALLBACK`), thanh tóm tắt và các
    lệnh. `cancel_count`: số lệnh mà hủy kế hoạch lúc này sẽ hủy (`plan_cancellable`;
    0 khi kế hoạch không còn hủy được; câu xác nhận của D3, story 6.3).
    `approve_count`: số dòng mà duyệt lúc này sẽ xét (`_approve_count`; 0 khi trạng
    thái kế hoạch không cho duyệt hay đang có kế hoạch thay thế mở; nút "Duyệt N lệnh"
    của D3, story 6.4). `replacement_code`: kế hoạch thay thế đang mở của kế hoạch này
    (story 6.6), None khi không có; `failure`: lý do job của kế hoạch thay thế không có
    kết quả (None khi không có); `latest_replacement`: kế hoạch thay thế mới nhất của
    kế hoạch này, mọi trạng thái (None khi chưa từng có). `gave_up`: kế hoạch còn
    `COMPUTING` mà `worker-realtime` đã bỏ cuộc với job hiện hành, không còn gì chạy
    nữa. `open_replacement`: chính kế hoạch này là kế hoạch thay thế
    chưa duyệt (`_replacement_pending`; retro Epic 6 B7)."""

    job_deadline: datetime | None
    fallback_used: bool
    summary: VesselPlanSummary
    items: list[VesselPlanItem]
    cancel_count: int
    approve_count: int
    replacement_code: str | None
    failure: PlanFailure | None
    latest_replacement: LatestReplacement | None
    gave_up: bool
    open_replacement: bool
    # Story 7.3 phần B: job tối ưu hiện hành của kế hoạch (mã, trạng thái, muộn, lý do
    # lỗi, giờ kết thúc); None khi kế hoạch chưa có job.
    job: JobSummary | None = None


@dataclass(frozen=True, slots=True)
class LatestReplacement:
    """Kế hoạch thay thế mới nhất của một kế hoạch (story 6.6 phần C): mã, trạng thái,
    mã lý do khi bị hủy vì job không có kết quả (None khi không có)."""

    code: str
    status: plan_rules.PlanStatus
    failure_code: str | None


@dataclass(frozen=True, slots=True)
class PlanFailure:
    """Vì sao job của kế hoạch thay thế không có kết quả (story 6.6): mã (trạng thái job
    `EXPIRED`/`FAILED`, hay `NO_RESULT`) và câu tiếng Việt."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class _PlanCounts:
    total: int = 0
    discharge: int = 0
    load: int = 0


def _plan_counts(plan_ids: Iterable[int]) -> dict[int, _PlanCounts]:
    """Số lệnh chưa hủy (tổng, dỡ, xếp) theo id kế hoạch; một câu SQL gộp, không có id
    nào thì không truy vấn."""
    ids = sorted(set(plan_ids))
    if not ids:
        return {}
    rows = (
        WorkOrder.objects.filter(vessel_plan_id__in=ids)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .order_by()
        .values("vessel_plan_id")
        .annotate(
            total=Count("pk"),
            discharge=Count(
                "pk",
                filter=Q(kind=order_rules.OrderKind.DISCHARGE.value),
            ),
            load=Count("pk", filter=Q(kind=order_rules.OrderKind.LOAD.value)),
        )
        .values_list("vessel_plan_id", "total", "discharge", "load")
    )
    return {
        plan_id: _PlanCounts(total=total, discharge=discharge, load=load)
        for plan_id, total, discharge, load in rows
    }


def _plan_rows_of(plans: Sequence[VesselPlan]) -> list[VesselPlanRow]:
    """Dòng danh sách của các kế hoạch: số lệnh và mã chuyến nạp theo lô (hai câu SQL,
    không truy vấn theo từng kế hoạch)."""
    counts = _plan_counts(plan.pk for plan in plans)
    visits = catalog_services.vessel_visit_codes(plan.vessel_visit_id for plan in plans)
    superseded = _plan_codes(
        plan.supersedes_id for plan in plans if plan.supersedes_id is not None
    )
    rows = []
    for plan in plans:
        status = plan_rules.PlanStatus(plan.status)
        count = counts.get(plan.pk, _PlanCounts())
        rows.append(
            VesselPlanRow(
                id=plan.pk,
                code=plan.code,
                vessel_visit_id=plan.vessel_visit_id,
                visit_code=visits.get(plan.vessel_visit_id, ""),
                status=status,
                status_label=status.label,
                order_count=count.total,
                discharge_count=count.discharge,
                load_count=count.load,
                created_at=plan.created_at,
                updated_at=plan.updated_at,
                supersedes_code=(
                    None
                    if plan.supersedes_id is None
                    else superseded.get(plan.supersedes_id)
                ),
            ),
        )
    return rows


def _plan_codes(plan_ids: Iterable[int]) -> dict[int, str]:
    """Mã `KH-` theo id kế hoạch; một câu SQL, không có id nào thì không truy vấn."""
    ids = sorted(set(plan_ids))
    if not ids:
        return {}
    return dict(
        VesselPlan.objects.filter(pk__in=ids).order_by().values_list("pk", "code"),
    )


def list_vessel_plans(
    *,
    status: plan_rules.PlanStatus | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> VesselPlanPage:
    """Danh sách kế hoạch tàu của D3 (`GET /api/vessel-plans`), mới nhất trước; lọc tùy
    chọn theo trạng thái; phân trang `limit`/`offset`. Số câu SQL không đổi theo số kế
    hoạch. Chỉ đọc."""
    plans = VesselPlan.objects.all()
    if status is not None:
        plans = plans.filter(status=plan_rules.PlanStatus(status).value)
    count = plans.count()
    page = list(plans.order_by("-created_at", "-pk")[offset : offset + limit])
    return VesselPlanPage(items=_plan_rows_of(page), count=count)


def pending_approval_plans() -> list[VesselPlanRow]:
    """Kế hoạch `PENDING_APPROVAL` cho mục "Kế hoạch chờ duyệt" của D1 (reporting gộp),
    chờ lâu nhất trước (`updated_at` tăng), trừ kế hoạch đang có kế hoạch thay thế mở
    (story 6.6: duyệt nó là 409; kế hoạch thay thế được liệt kê thay nó). Chỉ đọc."""
    plans = list(
        VesselPlan.objects.filter(
            status=plan_rules.PlanStatus.PENDING_APPROVAL.value,
        )
        .exclude(
            pk__in=VesselPlan.objects.filter(
                supersedes__isnull=False,
                status__in=REPLACEMENT_OPEN_STATUSES,
            ).values("supersedes_id"),
        )
        .order_by("updated_at", "pk"),
    )
    return _plan_rows_of(plans)


def _plan_issue(order: WorkOrder) -> PlanIssue | None:
    """Vấn đề của một dòng kế hoạch: `blocked_reason` của lệnh chưa phát hành, hoặc của
    lệnh `SUSPENDED` (retro Epic 6 B4) mục tạm dừng đầu tiên, mục của chính lệnh đứng
    trước mục lan (`CASCADE`); None khi không có."""
    reason = order_rules.blocked_from_json(order.blocked_reason)
    if reason is None:
        reasons = order_rules.reasons_from_json(order.suspend_reasons)
        reason = min(
            reasons,
            key=lambda item: item.code is order_rules.ReasonCode.CASCADE,
            default=None,
        )
    if reason is None:
        return None
    return PlanIssue(reason_code=reason.code, message=queue_rules.reason_text(reason))


def _plan_items(
    orders: Sequence[WorkOrder],
    optimizer: Mapping[int, OptimizerInfo] | None = None,
) -> list[VesselPlanItem]:
    """Dòng lệnh của chi tiết kế hoạch; nhãn container, block của ô đích và RTG
    (`catalog.equipment_by_ids`, như `_queue_rows`) nạp theo lô; lý do qua bộ tối ưu
    (`optimizer`, không truyền thì nạp bằng `_optimizer_infos`)."""
    if optimizer is None:
        optimizer = _optimizer_infos(orders)[0]
    labels = containers_services.visit_labels(order.container_id for order in orders)
    target_blocks = {
        block_id
        for order in orders
        for block_id in (order.target_block_id, order.proposed_block_id)
        if block_id is not None
    }
    blocks = catalog_services.block_snapshots(target_blocks) if target_blocks else {}
    rtg_ids = {order.rtg_id for order in orders if order.rtg_id is not None}
    rtgs = catalog_services.equipment_by_ids(rtg_ids) if rtg_ids else {}
    replaced = order_codes(
        order.replaces_id for order in orders if order.replaces_id is not None
    )
    items = []
    for order in orders:
        kind = order_rules.OrderKind(order.kind)
        status = order_rules.OrderStatus(order.status)
        label = labels[order.container_id]
        block = None if order.target_block_id is None else blocks[order.target_block_id]
        rtg = None if order.rtg_id is None else rtgs.get(order.rtg_id)
        items.append(
            VesselPlanItem(
                id=order.pk,
                code=order.code,
                kind=kind,
                kind_label=kind.label,
                container=OrderContainer(
                    id=label.id,
                    number=label.number,
                    number_display=label.number_display,
                ),
                status=status,
                status_label=status.label,
                target=None
                if block is None
                else ORDER_TARGET.to_slot(order, block.code),
                target_source=(
                    None
                    if order.target_source is None
                    else order_rules.TargetSource(order.target_source)
                ),
                issue=_plan_issue(order),
                version=order.version,
                rtg_code=None if rtg is None else rtg.code,
                proposed_target=(
                    None
                    if order.proposed_block_id is None
                    else str(
                        ORDER_PROPOSED.to_slot(
                            order,
                            blocks[order.proposed_block_id].code,
                        ),
                    )
                ),
                replaces_code=(
                    None
                    if order.replaces_id is None
                    else replaced.get(order.replaces_id)
                ),
                optimizer=optimizer.get(order.pk),
            ),
        )
    return items


def _plan_summary(orders: Sequence[WorkOrder]) -> VesselPlanSummary:
    sources = [order.target_source for order in orders]
    return VesselPlanSummary(
        order_count=len(orders),
        edited_count=sources.count(order_rules.TargetSource.MANUAL.value),
        fallback_count=sources.count(order_rules.TargetSource.FALLBACK.value),
        warning_count=sum(1 for order in orders if _plan_issue(order) is not None),
    )


def get_vessel_plan(code: str) -> VesselPlanDetail:
    """Chi tiết kế hoạch tàu theo mã `KH-` (`GET /api/vessel-plans/{code}`; nhận chữ
    thường và khoảng trắng đầu/cuối). Không có: 404 `NOT_FOUND`. Chỉ đọc.

    - `job_deadline`: hạn của job hiện hành khi kế hoạch `COMPUTING`, không thì None.
    - `fallback_used`: kế hoạch đã có kết quả từ luật dự phòng, tức không còn
      `COMPUTING`, không phải kế hoạch thay thế bị hủy vì job lỗi (`failure`), và job
      hiện hành đã áp dụng (không phải bỏ cuộc), kết thúc ở `EXPIRED`/`FAILED` (bộ
      tối ưu không trả kết quả trong hạn, banner của D3); job `SUCCEEDED` mà vài dòng
      dùng dự phòng vẫn là False (các dòng đó mang nguồn `FALLBACK`).
    - `gave_up`: kế hoạch `COMPUTING` mà `worker-realtime` đã thôi áp dụng job hiện
      hành (`JobState.gave_up`): không còn gì chạy, chỉ còn hủy kế hoạch. Xét theo kết
      quả ghi trên job, không theo `applied_at`: kế hoạch và job đọc bằng hai câu SQL,
      job vừa áp dụng xong ở giữa không phải là bỏ cuộc.
    - `items`: mọi lệnh chưa hủy theo thứ tự kế hoạch (`VesselListItem.id`).
    - `cancel_count`: số lệnh hủy kế hoạch lúc này sẽ hủy (`_cancel_count`).
    - `approve_count`: số dòng duyệt lúc này sẽ xét (`_approve_count`).
    - `supersedes_code`, `replacement_code` (kế hoạch thay thế đang mở), `failure`,
      `latest_replacement` (kế hoạch thay thế mới nhất, mọi trạng thái),
      `open_replacement` (chính nó là kế hoạch thay thế chưa duyệt) (story 6.6);
      mỗi dòng thêm `proposed_target` và `replaces_code`.
    - `job` (job hiện hành của kế hoạch) và `optimizer` của mỗi dòng (job, nguồn cuối
      cùng, lý do qua bộ tối ưu; story 7.3 phần B), nạp theo lô.
    """
    plan = _plan_by_code(code)
    orders = list(
        WorkOrder.objects.filter(vessel_plan=plan)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .order_by("vessel_list_item__id", "pk"),
    )
    job = (
        None
        if plan.current_job_id is None
        else optimization_services.find_job(plan.current_job_id)
    )
    computing = plan.status == plan_rules.PlanStatus.COMPUTING.value
    [row] = _plan_rows_of([plan])
    optimizer, summaries = _optimizer_infos(
        orders,
        () if plan.current_job_id is None else (plan.current_job_id,),
    )
    return VesselPlanDetail(
        **{field.name: getattr(row, field.name) for field in dataclass_fields(row)},
        job_deadline=job.deadline_at if computing and job is not None else None,
        fallback_used=(
            not computing
            and not plan.failure
            and job is not None
            and job.applied_at is not None
            and not job.gave_up
            and job.status in PLAN_FALLBACK_STATUSES
        ),
        summary=_plan_summary(orders),
        items=_plan_items(orders, optimizer),
        cancel_count=_cancel_count(plan, orders),
        approve_count=_approve_count(plan, orders),
        replacement_code=(
            None
            if (replacement := _open_replacement(plan)) is None
            else replacement.code
        ),
        failure=(
            PlanFailure(
                code=str(plan.failure.get("code", "")),
                message=str(plan.failure.get("message", "")),
            )
            if plan.failure
            else None
        ),
        latest_replacement=_latest_replacement(plan),
        gave_up=computing and job is not None and job.gave_up,
        open_replacement=_replacement_pending(plan),
        job=(
            None
            if plan.current_job_id is None
            else summaries.get(plan.current_job_id)
        ),
    )


def _latest_replacement(plan: VesselPlan) -> LatestReplacement | None:
    """Kế hoạch thay thế mới nhất (id lớn nhất) mà `supersedes` là `plan`, mọi trạng
    thái; không có thì None. Một câu SQL."""
    latest = (
        VesselPlan.objects.filter(supersedes=plan)
        .order_by("-pk")
        .only("code", "status", "failure")
        .first()
    )
    if latest is None:
        return None
    code = (latest.failure or {}).get("code")
    return LatestReplacement(
        code=latest.code,
        status=plan_rules.PlanStatus(latest.status),
        failure_code=str(code) if code else None,
    )


def _plan_by_code(code: str, *, lock: bool = False) -> VesselPlan:
    """Kế hoạch theo mã `KH-` (nhận chữ thường và khoảng trắng đầu/cuối); `lock`: khóa
    dòng (`FOR UPDATE`). Không có: 404 `NOT_FOUND`."""
    plans = VesselPlan.objects.select_for_update() if lock else VesselPlan.objects
    plan = plans.filter(code=code.strip().upper()).first()
    if plan is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return plan


def vessel_plan_id(code: str) -> int:
    """Id kế hoạch theo mã (đối tượng của `Idempotency-Key` ở các endpoint ghi của kế
    hoạch). Không có: 404. Chỉ đọc."""
    return _plan_by_code(code).pk


def _plan_cancellable(order: WorkOrder) -> bool:
    return order_rules.plan_cancellable(
        order_rules.OrderStatus(order.status),
        (
            None
            if order.suspended_from is None
            else order_rules.OrderStatus(order.suspended_from)
        ),
    )


def _cancel_count(plan: VesselPlan, orders: Iterable[WorkOrder]) -> int:
    """Số lệnh mà hủy kế hoạch lúc này sẽ hủy: 0 khi kế hoạch không hủy được (không
    `COMPUTING`/`PENDING_APPROVAL`), không thì số lệnh `plan_cancellable`."""
    if plan_rules.plan_transition_error(
        plan_rules.PlanStatus(plan.status),
        plan_rules.PlanStatus.CANCELLED,
    ):
        return 0
    return sum(1 for order in orders if _plan_cancellable(order))


# ---------------------------------------------------------------------------
# Sửa dòng, tính lại, hủy kế hoạch tàu (FR-14, AD-6, AD-13; story 6.3 phần A). Chỉ
# Điều độ/Quản trị (ma trận quyền). Thứ tự khóa: VesselPlan → WorkOrder (id tăng) →
# OptimizationJob → block → Container (`common/locks.py`).
# ---------------------------------------------------------------------------

PLAN_ITEM_PLAN_NOT_EDITABLE = (
    "Chỉ sửa được dòng của kế hoạch đang chờ duyệt hoặc đã duyệt."
)
# Trạng thái kế hoạch còn dòng chưa phát hành để sửa và duyệt: chờ duyệt (story 6.3),
# đã duyệt (story 6.4: dòng ở lại, sửa rồi duyệt lại để phát hành). Sửa dòng
# (`_plan_item_error`) và duyệt (`PLAN_APPROVABLE`) dùng chung.
PLAN_OPEN_STATUSES = frozenset(
    {
        plan_rules.PlanStatus.PENDING_APPROVAL.value,
        plan_rules.PlanStatus.APPROVED.value,
    },
)
PLAN_ITEM_NOT_EDITABLE = (
    "Lệnh {code} không phải dòng dỡ đang chờ duyệt; không sửa ô đích được."
)
PLAN_ITEM_RELEASED = "Lệnh đã phát hành; sửa ô đích ở Hàng đợi lệnh."
# Trạng thái của lệnh đã phát hành (sửa ô đích ở D5, không ở kế hoạch).
_PLAN_ITEM_RELEASED_STATUSES = frozenset(
    {
        order_rules.OrderStatus.RELEASED.value,
        order_rules.OrderStatus.IN_PROGRESS.value,
        order_rules.OrderStatus.SUSPENDED.value,
    },
)
PLAN_RECOMPUTE_NOT_PENDING = "Chỉ tính lại được kế hoạch đang chờ duyệt."
PLAN_RECOMPUTE_EMPTY = (
    "Không có dòng nào để tính lại: mọi dòng dỡ đã sửa tay, hoặc kế hoạch chỉ có lệnh "
    "xếp."
)
# Khóa của `after` trong nhật ký tính lại / hủy kế hoạch.
PLAN_RECOMPUTE_COUNT = "recompute_count"
PLAN_CANCELLED_COUNT = "cancelled_count"


def _plan_item_error(plan: VesselPlan, order: WorkOrder) -> str | None:
    """Dòng có sửa ô đích được không: kế hoạch `PENDING_APPROVAL` hoặc `APPROVED` (story
    6.4: dòng ở lại sau lần duyệt), lệnh `DISCHARGE` `PENDING_APPROVAL` (chưa phát
    hành); không thì câu 409 `INVALID_TRANSITION` (lệnh đã phát hành:
    `PLAN_ITEM_RELEASED`). Kế hoạch thay thế đang mở, hay kế hoạch đang có kế hoạch
    thay thế mở (story 6.6): câu của `_replacement_error`."""
    if plan.status not in PLAN_OPEN_STATUSES:
        return PLAN_ITEM_PLAN_NOT_EDITABLE
    if error := _replacement_error(plan):
        return error
    if order.status in _PLAN_ITEM_RELEASED_STATUSES:
        return PLAN_ITEM_RELEASED
    if (
        order.kind != order_rules.OrderKind.DISCHARGE.value
        or order.status != order_rules.OrderStatus.PENDING_APPROVAL.value
    ):
        return PLAN_ITEM_NOT_EDITABLE.format(code=order.code)
    return None


def _plan_item_order(code: str, order_id: int) -> WorkOrder:
    """Lệnh của bộ chọn ô dòng kế hoạch (đọc không khóa): kế hoạch hay lệnh không có,
    lệnh không thuộc kế hoạch: 404; không sửa được (`_plan_item_error`): 409
    `INVALID_TRANSITION`."""
    plan = _plan_by_code(code)
    order = WorkOrder.objects.filter(pk=order_id, vessel_plan=plan).first()
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if error := _plan_item_error(plan, order):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    return order


def list_plan_item_slots(
    code: str,
    order_id: int,
    block_code: str,
    bay: int,
) -> yard_services.UnplacedBayEvaluation:
    """Bộ chọn ô của dòng dỡ trong kế hoạch tàu (GET
    /api/vessel-plans/{code}/items/{order_id}/target-slots): như `list_target_slots`
    nhưng container còn trên tàu (`yard.evaluate_unplaced_order_slots`: bỏ claim
    `RESERVED` của chính lệnh, không có ô nguồn), cộng lý do "ô phía dưới giữ chỗ cho
    lệnh đang tạm dừng". Chỉ dòng dỡ `PENDING_APPROVAL` của kế hoạch `PENDING_APPROVAL`
    hoặc `APPROVED` (`_plan_item_error`; khác: 409 `INVALID_TRANSITION`); không có:
    404; block hay bay sai: 422. Chỉ đọc."""
    order = _plan_item_order(code, order_id)
    evaluation = yard_services.evaluate_unplaced_order_slots(
        order.pk,
        order.container_id,
        block_code,
        bay,
    )
    paused = _paused_codes(
        (slot.rests_on for slot in evaluation.slots),
        exclude=frozenset({order.pk}),
    )
    return replace(
        evaluation,
        slots=tuple(_with_paused_below(slot, paused) for slot in evaluation.slots),
    )


def check_plan_item_slot(
    code: str,
    order_id: int,
    slot: str,
) -> yard_services.SlotEvaluation:
    """Một mã ô gõ tay của bộ chọn ô dòng kế hoạch (GET …/target-slots/check): parse
    qua `Slot` (sai dạng: 422 ở `slot`), rồi đánh giá như `list_plan_item_slots`."""
    target = _parse_slot(slot, SLOT_FIELD)
    order = _plan_item_order(code, order_id)
    evaluation = yard_services.evaluate_unplaced_order_slot(
        order.pk,
        order.container_id,
        target,
        field=SLOT_FIELD,
    )
    return _with_paused_below(
        evaluation,
        _paused_codes([evaluation.rests_on], exclude=frozenset({order.pk})),
    )


def retarget_plan_item_core(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    actor: Actor,
    code: str,
    order_id: int,
    *,
    target: str,
    version: int,
    reason: str | None,
) -> VesselPlanItem:
    """Sửa ô đích của một dòng dỡ trong kế hoạch tàu (hàm lõi; POST
    /api/vessel-plans/{code}/items/{order_id}/retarget). Bắt buộc lý do.

    0. Lý do qua `clean_reason` (thiếu: 422 `REASON_REQUIRED`), trước mọi khóa.
    1. Khóa kế hoạch (`FOR UPDATE`; không có: 404), rồi dòng lệnh (không có hay không
       thuộc kế hoạch: 404). Kế hoạch khác `PENDING_APPROVAL`/`APPROVED`, hay lệnh khác
       `DISCHARGE` `PENDING_APPROVAL`: 409 `INVALID_TRANSITION` (`_plan_item_error`).
       Sửa dòng không phát hành lệnh: dòng của kế hoạch `APPROVED` chờ lần duyệt lại.
    2. `retarget_core` (giữ mọi lỗi của nó: `STALE_VERSION`, `SLOT_TAKEN`,
       `HC_VIOLATION`, `ORDER_BLOCKED`, 422 ở `target`): nguồn `MANUAL`, `_set_target`
       xóa `current_job_id` của lệnh (job sau không ghi đè dòng này), `version` + 1,
       nhật ký `WORK_ORDER_RETARGET` kèm lý do và mã kế hoạch.
    3. Gỡ `NO_FEASIBLE_SLOT`/HC của dòng (`plan_item`, trước nhật ký của
       `retarget_core`); `plan.updated_at`.
    Trả dòng sau khi sửa. Bị từ chối thì không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    plan = _plan_by_code(code, lock=True)
    order = (
        WorkOrder.objects.select_for_update()
        .filter(pk=order_id, vessel_plan=plan)
        .first()
    )
    if order is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if error := _plan_item_error(plan, order):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    retarget_core(
        actor,
        order.pk,
        target,
        version,
        clean,
        extra_after={AUDIT_PLAN_CODE: plan.code},
        plan_item=True,
    )
    final = WorkOrder.objects.get(pk=order.pk)
    plan.updated_at = clock.now()
    plan.save(update_fields=["updated_at"])
    [item] = _plan_items([final])
    return item


@entrypoint
def retarget_vessel_plan_item(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    actor: Actor,
    code: str,
    order_id: int,
    *,
    target: str,
    version: int,
    reason: str | None,
) -> VesselPlanItem:
    """Vỏ `@entrypoint` của `retarget_plan_item_core`."""
    return retarget_plan_item_core(
        actor,
        code,
        order_id,
        target=target,
        version=version,
        reason=reason,
    )


def _recompute_rows(plan_id: int, orders: Iterable[WorkOrder]) -> list[WorkOrder]:
    """Dòng của lần tính lại: lệnh `DISCHARGE` `PENDING_APPROVAL` không sửa tay
    (`target_source` khác `MANUAL`, kể cả không có nguồn như dòng `NO_FEASIBLE_SLOT`),
    theo thứ tự kế hoạch."""
    return _in_plan_order(
        plan_id,
        [
            order
            for order in orders
            if order.kind == order_rules.OrderKind.DISCHARGE.value
            and order.status == order_rules.OrderStatus.PENDING_APPROVAL.value
            and order.target_source != order_rules.TargetSource.MANUAL.value
        ],
    )


def recompute_plan_core(
    actor: Actor,
    code: str,
    reason: str | None = None,
) -> VesselPlanDetail:
    """Yêu cầu tính lại kế hoạch tàu (hàm lõi; POST /api/vessel-plans/{code}/recompute).
    Lý do không bắt buộc (có thì kiểm như `clean_reason`, trước mọi khóa).

    1. Khóa kế hoạch (không có: 404), rồi mọi lệnh của nó (id tăng). Kế hoạch khác
       `PENDING_APPROVAL`, kế hoạch thay thế đang mở hay kế hoạch đang có kế hoạch thay
       thế mở (story 6.6, `_replacement_error`): 409 `INVALID_TRANSITION`.
    2. Dòng tính lại (`_recompute_rows`); không có dòng nào: 409 `INVALID_TRANSITION`,
       không ghi gì. Dòng sửa tay giữ nguyên ô.
    3. Khóa block và dòng Container của các dòng (`yard.lock_containers_blocks`); mỗi
       dòng nhả ô (`_set_target(None)`: lệnh vẫn `PENDING_APPROVAL`, không ô đích), gỡ
       `NO_FEASIBLE_SLOT`/HC (`_clear_plan_block`) và ô đề xuất đã bị từ chối,
       `version` + 1, nhật ký
       `WORK_ORDER_PLAN_TARGET` (người gọi, lý do của lần tính lại). Lệnh khác mất chỗ
       tựa (`orphaned`, không thuộc các dòng) bị tạm dừng / chặn `HC_2` như
       `retarget_core`.
    4. Job `VESSEL_BATCH` mới (container theo thứ tự kế hoạch, đọc bãi đã nhả ô) làm
       job hiện hành của các dòng và của kế hoạch; kế hoạch `PENDING_APPROVAL →
       COMPUTING`. `worker-realtime` áp dụng job như lần đầu (`apply_vessel_plan_job`).
    5. Nhật ký `VESSEL_PLAN_RECOMPUTE` (tác nhân là người gọi): trạng thái trước/sau,
       `job_code`, số dòng tính lại; lý do (có thể rỗng).
    Trả chi tiết kế hoạch."""
    require_transaction()
    clean = _optional_reason(reason)
    plan = _plan_by_code(code, lock=True)
    orders = list(
        WorkOrder.objects.select_for_update().filter(vessel_plan=plan).order_by("pk"),
    )
    status = plan_rules.PlanStatus(plan.status)
    target = plan_rules.PlanStatus.COMPUTING
    if status is not plan_rules.PlanStatus.PENDING_APPROVAL:
        raise DomainError(ErrorCode.INVALID_TRANSITION, PLAN_RECOMPUTE_NOT_PENDING)
    if error := plan_rules.plan_transition_error(status, target):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if error := _replacement_error(plan):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    rows = _recompute_rows(plan.pk, orders)
    if not rows:
        raise DomainError(ErrorCode.INVALID_TRANSITION, PLAN_RECOMPUTE_EMPTY)
    yard_services.lock_containers_blocks(order.container_id for order in rows)
    row_ids = frozenset(order.pk for order in rows)
    orphaned: list[tuple[WorkOrder, tuple[int, ...]]] = []
    befores: list[tuple[WorkOrder, dict[str, object]]] = []
    for order in rows:
        befores.append((order, _audit_state(order)))
        lost = _set_target(order, None, None)
        _clear_plan_block(order)
        # Kế hoạch từng là kế hoạch thay thế: ô đề xuất bị từ chối lúc duyệt hết nghĩa.
        _clear_proposed(order)
        order.version += 1
        _save(
            order,
            "blocked_reason",
            "version",
            "proposed_block",
            *ORDER_PROPOSED.columns,
        )
        orphaned.append((order, lost))
    run = _Suspension(actor, rows)
    for order, lost in orphaned:
        # Dòng khác của lần tính lại cũng vừa nhả ô: không tạm dừng chúng.
        _suspend_orphaned(
            actor,
            order,
            [order_id for order_id in lost if order_id not in row_ids],
            run=run,
        )
    job = optimization_services.create_job_core(
        JobKind.VESSEL_BATCH,
        SubjectKind.VESSEL_PLAN,
        plan.pk,
        [order.container_id for order in rows],
    )
    WorkOrder.objects.filter(pk__in=row_ids).update(
        current_job_id=job.id,
        updated_at=clock.now(),
    )
    for order, before in befores:
        _record_plan_target(
            actor,
            order,
            before,
            plan_code=plan.code,
            job_code=job.code,
            reason=clean,
        )
    plan.status = target.value
    plan.current_job_id = job.id
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "current_job_id", "updated_at"])
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_RECOMPUTE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": status.value},
        after={
            "status": target.value,
            "job_code": job.code,
            PLAN_RECOMPUTE_COUNT: len(rows),
        },
        reason=clean,
    )
    return get_vessel_plan(plan.code)


@entrypoint
def recompute_vessel_plan(
    actor: Actor,
    code: str,
    reason: str | None = None,
) -> VesselPlanDetail:
    """Vỏ `@entrypoint` của `recompute_plan_core`."""
    return recompute_plan_core(actor, code, reason)


def _cancel_plan_orders(actor: Actor, plan: VesselPlan, reason: str) -> int:
    """Hủy các lệnh của kế hoạch theo luật AD-6 (hàm lõi; bên gọi đã khóa kế hoạch và
    kiểm trạng thái; hủy kế hoạch của story 6.3, kế hoạch bị thay và hủy chuyến của
    story 6.6 gọi lại). Trả số lệnh đã hủy.

    Khóa mọi lệnh của kế hoạch (id tăng), rồi block và dòng Container của các lệnh sẽ
    hủy (`yard.lock_containers_blocks`). Lệnh `plan_cancellable` (`PLANNING`,
    `PENDING_APPROVAL`, `RELEASED`, `SUSPENDED` từ `RELEASED`) qua `cancel_order_core`
    với `version` đọc lại (hủy lệnh trước có thể đã tạm dừng lệnh này) và lý do: nhả
    claim, gỡ đánh dấu lấy đi, tạm dừng lệnh phụ thuộc, nhật ký từng lệnh. Lệnh
    `IN_PROGRESS` (kể cả tạm dừng khi đang làm) và lệnh đã kết thúc giữ nguyên."""
    require_transaction()
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan_id=plan.pk)
        .order_by("pk"),
    )
    doomed = [order for order in orders if _plan_cancellable(order)]
    if not doomed:
        return 0
    yard_services.lock_containers_blocks(order.container_id for order in doomed)
    cancelled = 0
    for order in doomed:
        # Đọc lại: hủy lệnh trước có thể đã tạm dừng lệnh này (`version` tăng).
        current = WorkOrder.objects.get(pk=order.pk)
        if not _plan_cancellable(current):
            continue
        cancel_order_core(actor, current.pk, current.version, reason)
        cancelled += 1
    return cancelled


def _cancel_plan(actor: Actor, plan: VesselPlan, reason: str) -> int:
    """Hủy một kế hoạch đã khóa (lệnh, block, Container đã khóa; bên gọi đã kiểm trạng
    thái được hủy): lệnh theo luật AD-6 (`_cancel_plan_orders`), kế hoạch `CANCELLED`,
    nhật ký `VESSEL_PLAN_CANCEL` của `actor` (trạng thái trước/sau, số lệnh đã hủy, lý
    do). Trả số lệnh đã hủy. Dùng chung cho hủy kế hoạch (D3), hủy kế hoạch thay thế và
    hủy chuyến."""
    status = plan_rules.PlanStatus(plan.status)
    target = plan_rules.PlanStatus.CANCELLED
    cancelled = _cancel_plan_orders(actor, plan, reason)
    plan.status = target.value
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "updated_at"])
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_CANCEL,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": status.value},
        after={"status": target.value, PLAN_CANCELLED_COUNT: cancelled},
        reason=reason,
    )
    return cancelled


def cancel_plan_core(actor: Actor, code: str, reason: str | None) -> VesselPlanDetail:
    """Hủy kế hoạch tàu (hàm lõi; POST /api/vessel-plans/{code}/cancel). Bắt buộc lý do
    (`clean_reason`, trước mọi khóa: thiếu thì 422 `REASON_REQUIRED`).

    1. Khóa kế hoạch (không có: 404). Kế hoạch phải `COMPUTING` hoặc
       `PENDING_APPROVAL` (`PLAN_TRANSITIONS`); khác: 409 `INVALID_TRANSITION`.
    1b. Story 6.6: khóa kế hoạch thay thế đang mở của kế hoạch (id tăng, sau kế hoạch),
       rồi mọi lệnh của cả hai (id tăng), rồi block và Container của các lệnh sẽ hủy;
       hủy kế hoạch thay thế trước (`_cancel_replacement`, người gọi, cùng lý do).
    2. Hủy lệnh theo luật AD-6 (`_cancel_plan_orders`, mỗi lệnh một nhật ký kèm lý do).
    3. Kế hoạch `→ CANCELLED`; nhật ký `VESSEL_PLAN_CANCEL` (người gọi): trạng thái
       trước/sau, số lệnh đã hủy, lý do. Job đang chạy (kế hoạch `COMPUTING`) khi áp
       dụng sau này chỉ được đánh dấu `SUPERSEDED_JOB`.
    Trả chi tiết kế hoạch. Bị từ chối thì không ghi gì."""
    require_transaction()
    clean = common_services.clean_reason(reason)
    plan = _plan_by_code(code, lock=True)
    status = plan_rules.PlanStatus(plan.status)
    target = plan_rules.PlanStatus.CANCELLED
    if error := plan_rules.plan_transition_error(status, target):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    replacements = _lock_open_replacements(plan)
    for replacement in replacements:
        _cancel_replacement(actor, replacement, clean)
    _cancel_plan(actor, plan, clean)
    return get_vessel_plan(plan.code)


@entrypoint
def cancel_vessel_plan(
    actor: Actor,
    code: str,
    reason: str | None,
) -> VesselPlanDetail:
    """Vỏ `@entrypoint` của `cancel_plan_core`."""
    return cancel_plan_core(actor, code, reason)


# ---------------------------------------------------------------------------
# Duyệt kế hoạch tàu (FR-14, AD-13, NFR-08; story 6.4 phần A): phát hành từng lệnh chưa
# phát hành qua `release_core` (kiểm lại HC, điều kiện, bị đè); dòng bị chặn ở lại kèm
# lý do, các dòng khác vẫn phát hành. Chỉ Điều độ/Quản trị (ma trận quyền). Thứ tự
# khóa: VesselPlan → WorkOrder (id tăng) → block → Container (`common/locks.py`).
# ---------------------------------------------------------------------------

# Trạng thái kế hoạch cho duyệt: chờ duyệt (lần đầu), đã duyệt (phát hành tiếp các dòng
# còn lại sau khi Điều độ sửa dòng). Cùng tập với sửa dòng.
PLAN_APPROVABLE = PLAN_OPEN_STATUSES
PLAN_APPROVE_EMPTY = "Không còn lệnh nào chờ phát hành."
# Khóa của `after` trong nhật ký duyệt kế hoạch.
PLAN_RELEASED_COUNT = "released_count"
PLAN_KEPT_COUNT = "kept_count"
PLAN_KEPT = "kept"
PLAN_KEPT_REASON = "reason_code"
PLAN_KEPT_ERROR = "error_code"


@dataclass(frozen=True, slots=True)
class PlanApproval:
    """Kết quả một lần duyệt: chi tiết kế hoạch sau khi duyệt, số lệnh vừa phát hành,
    số dòng ở lại chưa phát hành (bị chặn, không có ô đích, lỗi khác)."""

    detail: VesselPlanDetail
    released_count: int
    kept_count: int


def _unreleased(orders: Iterable[WorkOrder]) -> list[WorkOrder]:
    """Lệnh chưa phát hành (`UNRELEASED`: `PLANNING`, `PENDING_APPROVAL`; lệnh đã hủy
    không thuộc nhóm này)."""
    unreleased = {status.value for status in order_rules.UNRELEASED}
    return [order for order in orders if order.status in unreleased]


def _approve_count(plan: VesselPlan, orders: Iterable[WorkOrder]) -> int:
    """Số dòng mà duyệt lúc này sẽ xét: 0 khi kế hoạch không `PENDING_APPROVAL` /
    `APPROVED` hay đang có kế hoạch thay thế mở (story 6.6: duyệt bị từ chối), không
    thì số lệnh chưa phát hành (`_unreleased`)."""
    if plan.status not in PLAN_APPROVABLE or _open_replacement(plan) is not None:
        return 0
    return len(_unreleased(orders))


def _approve_rows(plan_id: int, orders: Iterable[WorkOrder]) -> list[WorkOrder]:
    """Dòng của lần duyệt theo thứ tự phát hành: lệnh `DISCHARGE` có ô đích theo tier ô
    đích tăng rồi theo thứ tự kế hoạch (dòng dưới phát hành trước dòng tựa lên nó, để
    kiểm `CASCADE`/HC đúng), rồi lệnh `DISCHARGE` không có ô đích, rồi lệnh `LOAD` theo
    thứ tự kế hoạch."""
    rows = _in_plan_order(plan_id, _unreleased(orders))
    discharge = [
        order for order in rows if order.kind == order_rules.OrderKind.DISCHARGE.value
    ]
    placed = sorted(
        (order for order in discharge if order.target_block_id is not None),
        key=lambda order: getattr(order, ORDER_TARGET.tier),
    )
    unplaced = [order for order in discharge if order.target_block_id is None]
    others = [
        order for order in rows if order.kind != order_rules.OrderKind.DISCHARGE.value
    ]
    return [*placed, *unplaced, *others]


def _keep_unplaced(actor: Actor, order: WorkOrder) -> None:
    """Dòng dỡ không có ô đích ở lại (không gọi `release_core`, vốn ném 422): bảo đảm
    `blocked_reason = NO_FEASIBLE_SLOT`. Chưa có thì ghi (`_keep_blocked`); đã có thì
    không ghi gì."""
    blocked = order_rules.blocked_from_json(order.blocked_reason)
    if blocked is not None and blocked.code is order_rules.ReasonCode.NO_FEASIBLE_SLOT:
        return
    _keep_blocked(
        actor,
        order,
        order_rules.Reason(code=order_rules.ReasonCode.NO_FEASIBLE_SLOT, root=order.pk),
    )


def _unreleased_support(order: WorkOrder) -> order_rules.Reason | None:
    """Ô đích của dòng dỡ tựa lên claim `RESERVED` của một lệnh còn chưa phát hành (dòng
    dưới vừa ở lại trong lần duyệt này, hay dòng chưa phát hành khác;
    `yard.reservation_rests_on`, block đã khóa): mục `CASCADE` gốc ở lệnh đó (hay gốc
    của mục `CASCADE` nó đang mang, `_cascade_from`). None khi không có. Claim giữ chỗ
    của lệnh chưa phát hành vẫn tính là chỗ tựa trong kiểm HC, nên phải chặn ở đây:
    lệnh phía trên phát hành rồi sẽ không hoàn thành được ở cabin (chưa có container
    dưới)."""
    slot = _target_slot(order)
    if slot is None:
        return None
    below = yard_services.reservation_rests_on(order.pk, slot)
    holder = (
        WorkOrder.objects.filter(
            pk__in=below,
            status__in=[status.value for status in order_rules.UNRELEASED],
        )
        .order_by("pk")
        .values_list("pk", "code")
        .first()
    )
    if holder is None:
        return None
    holder_id, holder_code = holder
    return _cascade_from([holder_id], exclude={order.pk}) or order_rules.cascade(
        holder_id,
        holder_code,
    )


def _keep_blocked(actor: Actor, order: WorkOrder, reason: order_rules.Reason) -> None:
    """Dòng ở lại với `blocked_reason = reason` như lệnh bị chặn lúc phát hành
    (`release_core`): `version` + 1, nhật ký `WORK_ORDER_BLOCK`."""
    before = _audit_state(order)
    order.blocked_reason = order_rules.blocked_to_json(reason)
    order.version += 1
    _save(order, "blocked_reason", "version")
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_BLOCK,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after=_audit_state(order),
    )


def _approve_row(actor: Actor, order_id: int) -> tuple[bool, str | None]:
    """Phát hành một dòng của lần duyệt; trả (lệnh `RELEASED` chưa, mã lỗi khi
    `release_core` ném `DomainError`). Đọc lại lệnh và `version` (dòng trước có thể đã
    đổi lệnh này, như `_cancel_plan_orders`).

    - Không còn chưa phát hành: ở lại.
    - `DISCHARGE` không có ô đích: `_keep_unplaced`, ở lại.
    - `DISCHARGE` tựa lên claim giữ chỗ của lệnh chưa phát hành (`_unreleased_support`):
      ở lại với `CASCADE` (`_keep_blocked`), không gọi `release_core`.
    - Còn lại: `release_core` trong một savepoint. `released = False`: lệnh ở lại với
      lý do `release_core` đã ghi (HC, `HELD`, `BURIED`, `CASCADE`). `DomainError`
      khác: rollback savepoint, lệnh không đổi, trả mã lỗi. Không dòng nào làm hỏng cả
      lần duyệt."""
    order = WorkOrder.objects.get(pk=order_id)
    if not _unreleased([order]):
        return False, None
    if order.kind == order_rules.OrderKind.DISCHARGE.value:
        if order.target_block_id is None:
            _keep_unplaced(actor, order)
            return False, None
        if (cascade := _unreleased_support(order)) is not None:
            _keep_blocked(actor, order, cascade)
            return False, None
    try:
        with transaction.atomic():
            outcome = release_core(actor, order.pk, order.version)
    except DomainError as error:
        return False, error.code.value
    return bool(outcome.released), None


def _kept_entries(errors: Mapping[int, str | None]) -> list[dict[str, object]]:
    """Mục của các dòng ở lại, theo thứ tự `errors` (id → mã lỗi): `{order_code,
    error_code}` khi `release_core` ném lỗi (savepoint đã rollback, `blocked_reason` cũ
    không phải lý do lần này), không thì `{order_code, reason_code}` (`reason_code` None
    khi lệnh không có `blocked_reason`)."""
    orders = WorkOrder.objects.in_bulk(list(errors))
    entries: list[dict[str, object]] = []
    for row_id, error in errors.items():
        order = orders[row_id]
        if error is not None:
            entries.append({"order_code": order.code, PLAN_KEPT_ERROR: error})
            continue
        blocked = order_rules.blocked_from_json(order.blocked_reason)
        entries.append(
            {
                "order_code": order.code,
                PLAN_KEPT_REASON: None if blocked is None else blocked.code.value,
            },
        )
    return entries


def _any_waiting(kept: Mapping[int, str | None]) -> bool:
    """Có dòng ở lại (không lỗi) rồi sẽ tự phát hành không: `blocked_reason` mã `HELD`
    (chờ hết vướng, story 6.5) hay `BURIED` (chờ chuỗi đảo chuyển hay container phía
    trên đi, retro Epic 6 B3)."""
    waiting = {
        order_rules.ReasonCode.HELD.value,
        order_rules.ReasonCode.BURIED.value,
    }
    return any(
        (order.blocked_reason or {}).get("code") in waiting
        for order in WorkOrder.objects.filter(
            pk__in=[row_id for row_id, error in kept.items() if error is None],
        )
    )


def approve_plan_core(actor: Actor, code: str) -> PlanApproval:
    """Duyệt kế hoạch tàu (hàm lõi; POST /api/vessel-plans/{code}/approve). Không cần lý
    do. Gọi lại trên kế hoạch `APPROVED` thì phát hành tiếp các dòng còn lại (sau khi
    Điều độ sửa dòng).

    1. Khóa kế hoạch (không có: 404). Trạng thái phải `PENDING_APPROVAL` (chuyển sang
       `APPROVED` qua `plan_transition_error`) hoặc `APPROVED`; khác: 409
       `INVALID_TRANSITION`. Khóa mọi lệnh của kế hoạch (id tăng).
    2. Dòng xét: lệnh chưa phát hành (`_unreleased`), theo thứ tự `_approve_rows`.
       Không có dòng nào: 409 `INVALID_TRANSITION` "Không còn lệnh nào chờ phát hành.",
       không ghi gì.
    3. Khóa block và dòng Container của các dòng (`yard.lock_containers_blocks`), rồi
       mỗi dòng qua `_approve_row`: phát hành (`release_core`: RTG theo block làm việc,
       claim `RESERVED` giữ nguyên) hoặc ở lại kèm lý do (dòng tựa lên dòng ở lại:
       `CASCADE`).
    4. Kế hoạch `PENDING_APPROVAL → APPROVED` khi có ít nhất một lệnh phát hành, hoặc
       có ít nhất một dòng ở lại vì bị giữ hay bị đè (`blocked_reason` mã `HELD`, vd.
       lệnh xếp của container chưa vào bãi hay chưa đủ điều kiện xếp, hoặc `BURIED`:
       các lệnh đó tự phát hành sau, và chỉ khi kế hoạch đã `APPROVED`). Không lệnh nào
       phát hành và không dòng ở lại nào bị giữ hay bị đè (chỉ thiếu ô,
       vi phạm HC, …) thì giữ `PENDING_APPROVAL` (còn hủy, tính lại được). Đã
       `APPROVED` thì giữ. `updated_at`. Dòng `BURIED` mà chuỗi đảo không tìm được ô
       (`NO_FEASIBLE_SLOT`) thì duyệt lại để xin chuỗi mới.
    5. Nhật ký `VESSEL_PLAN_APPROVE` (người gọi): trạng thái trước/sau, số lệnh phát
       hành, số dòng ở lại và danh sách dòng ở lại (`_kept_entries`: mã lý do, hay mã
       lỗi khi `release_core` ném lỗi). Ghi cả khi không lệnh nào phát hành.
    Trả chi tiết kế hoạch kèm hai con số.

    Story 6.6: kế hoạch thay thế đang mở (`_replacement_pending`, đọc không khóa) đi
    `approve_replacement_core`; kế hoạch đang có kế hoạch thay thế mở (kiểm sau khi
    khóa): 409 `INVALID_TRANSITION` nêu mã kế hoạch thay thế."""
    require_transaction()
    seen = _plan_by_code(code)
    if _replacement_pending(seen):
        return _approve_replacement(actor, seen)
    return _approve_plan(actor, code)


def _approve_plan(actor: Actor, code: str) -> PlanApproval:
    """Duyệt thường (bước 1-5 của `approve_plan_core`)."""
    plan = _plan_by_code(code, lock=True)
    status = plan_rules.PlanStatus(plan.status)
    approved = plan_rules.PlanStatus.APPROVED
    if status is not approved and (
        error := plan_rules.plan_transition_error(status, approved)
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    if error := _replacement_error(plan):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    orders = list(
        WorkOrder.objects.select_for_update().filter(vessel_plan=plan).order_by("pk"),
    )
    rows = _approve_rows(plan.pk, orders)
    if not rows:
        raise DomainError(ErrorCode.INVALID_TRANSITION, PLAN_APPROVE_EMPTY)
    yard_services.lock_containers_blocks(order.container_id for order in rows)
    return _release_plan_rows(actor, plan, rows, status)


def _release_plan_rows(  # noqa: PLR0913, PLR0917 (bước chung của hai lõi duyệt)
    actor: Actor,
    plan: VesselPlan,
    rows: Sequence[WorkOrder],
    status: plan_rules.PlanStatus,
    extra_after: Mapping[str, object] | None = None,
    kept_before: Mapping[int, str | None] | None = None,
    *,
    force_approved: bool = False,
) -> PlanApproval:
    """Bước 3-5 của `approve_plan_core` (cũng là bước 6-7 của
    `approve_replacement_core`): phát hành từng dòng (`_approve_row`, thứ tự
    `_approve_rows`; block và Container đã khóa), kế hoạch sang `APPROVED` theo luật
    của bước 4, nhật ký `VESSEL_PLAN_APPROVE` (thêm `extra_after`). `status`: trạng thái
    kế hoạch lúc bắt đầu lần duyệt. `kept_before`: dòng đã ở lại trước bước phát hành
    (không nằm trong `rows`; duyệt kế hoạch thay thế: dòng có ô đề xuất vi phạm HC),
    đếm và ghi nhật ký như dòng ở lại. `force_approved` (duyệt kế hoạch thay thế mà mọi
    dòng đã bị hủy, hay có lệnh chuyển sang đã phát hành từ trước): sang `APPROVED` dù
    lần duyệt này không phát hành được dòng nào."""
    approved = plan_rules.PlanStatus.APPROVED
    kept: dict[int, str | None] = dict(kept_before or {})
    for order in rows:
        released_row, error = _approve_row(actor, order.pk)
        if not released_row:
            kept[order.pk] = error
    released = len(rows) + len(kept_before or {}) - len(kept)
    final = (
        approved
        if released
        or status is approved
        or _any_waiting(kept)
        or force_approved
        else status
    )
    plan.status = final.value
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "updated_at"])
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_APPROVE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": status.value},
        after={
            "status": final.value,
            PLAN_RELEASED_COUNT: released,
            PLAN_KEPT_COUNT: len(kept),
            PLAN_KEPT: _kept_entries(kept),
            **(extra_after or {}),
        },
    )
    return PlanApproval(
        detail=get_vessel_plan(plan.code),
        released_count=released,
        kept_count=len(kept),
    )


@entrypoint
def approve_vessel_plan(actor: Actor, code: str) -> PlanApproval:
    """Vỏ `@entrypoint` của `approve_plan_core`."""
    return approve_plan_core(actor, code)


# ---------------------------------------------------------------------------
# Tàu đổi lịch: kế hoạch thay thế (FR-17, AD-6, AD-13; story 6.6 phần A). Đổi ETA hay
# cut-off (D4, import tàu/chuyến) sinh, cho mỗi kế hoạch mở của chuyến, một kế hoạch
# thay thế (`supersedes`) gồm lệnh mới cho các lệnh chưa bắt đầu: dòng giữ ô đề xuất
# (`proposed_*`), không claim. Job của nó không bao giờ dùng luật dự phòng. Duyệt kế
# hoạch thay thế hủy lệnh chưa bắt đầu của kế hoạch cũ, giữ ô đề xuất cộng dồn, kế hoạch
# cũ `SUPERSEDED`, rồi phát hành như duyệt thường. Lệnh cũ mà người đã can thiệp (sự
# cố, RTG gán tay, ô sửa tay) cùng các lệnh mà ô của nó tựa lên (`_kept_order_ids`)
# không bị thay: chuyển nguyên sang kế hoạch thay thế (retro Epic 6 B6).
# ---------------------------------------------------------------------------

# Kế hoạch còn sống của chuyến (khóa trước khi sửa lịch): còn lệnh có thể đổi.
PLAN_LIVE_STATUSES = frozenset(
    {
        plan_rules.PlanStatus.COMPUTING.value,
        plan_rules.PlanStatus.PENDING_APPROVAL.value,
        plan_rules.PlanStatus.APPROVED.value,
    },
)
# Trạng thái của kế hoạch thay thế chưa duyệt (đang tính hay chờ duyệt).
REPLACEMENT_OPEN_STATUSES = frozenset(
    {
        plan_rules.PlanStatus.COMPUTING.value,
        plan_rules.PlanStatus.PENDING_APPROVAL.value,
    },
)
# Kế hoạch bị thay sau khi duyệt kế hoạch thay thế (story 6.6).
ACTION_VESSEL_PLAN_SUPERSEDE = "VESSEL_PLAN_SUPERSEDE"
# Lý do tự sinh của nhật ký.
SCHEDULE_CHANGE_REASON = "Lịch chuyến đổi (ETA hoặc cut-off)"
REPLACED_AGAIN_REASON = "Lịch tàu đổi lần nữa"
REPLACEMENT_NO_RESULT = "Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên."
REPLACEMENT_NO_RESULT_CODE = "NO_RESULT"
REPLACED_BY_REASON = "Thay bằng kế hoạch {code}"
OLD_ORDER_STARTED_REASON = "Lệnh cũ đã bắt đầu"
OLD_ORDER_CANCELLED_REASON = "Lệnh cũ đã hủy."
OLD_ORDER_KEPT_REASON = (
    "Giữ lệnh cũ: lệnh (hay lệnh nằm trên nó) đang có sự cố, RTG gán tay hoặc ô đích "
    "sửa tay"
)
# Câu 409.
PLAN_HAS_REPLACEMENT = "Kế hoạch đang có kế hoạch thay thế chờ duyệt ({code})."
PLAN_IS_REPLACEMENT = (
    "Kế hoạch thay thế {code} chưa duyệt: không sửa dòng hay tính lại được. Duyệt hoặc "
    "hủy kế hoạch này."
)
ORDER_IN_OPEN_REPLACEMENT = (
    "Lệnh {code} thuộc kế hoạch thay thế {plan} chưa duyệt: chỉ phát hành được khi "
    "duyệt kế hoạch đó."
)
REPLACEMENT_NOT_PENDING = (
    "Kế hoạch thay thế {code} đang ở trạng thái {status}; chỉ duyệt được kế hoạch "
    "thay thế đang chờ duyệt."
)
REPLACED_PLAN_CLOSED = (
    "Kế hoạch cũ {code} đang ở trạng thái {status}, không còn thay được. Hủy kế hoạch "
    "thay thế {replacement}."
)
# Khóa của `after` trong nhật ký.
AUDIT_SUPERSEDES = "supersedes"
AUDIT_REPLACES = "replaces"
AUDIT_REPLACEMENT = "replacement"
AUDIT_PROPOSED_TARGET = "proposed_target"
AUDIT_MOVED = "moved"


def _pending_replacement_plan_ids() -> Any:
    """Truy vấn con (chưa chạy) id các kế hoạch thay thế đang mở: có `supersedes`, đang
    `COMPUTING`/`PENDING_APPROVAL`, kế hoạch bị thay chưa `SUPERSEDED` (chưa duyệt kế
    hoạch thay thế nào của nó). Dùng trong `exclude(vessel_plan_id__in=...)`."""
    return (
        VesselPlan.objects.filter(
            supersedes__isnull=False,
            status__in=REPLACEMENT_OPEN_STATUSES,
        )
        .exclude(supersedes__status=plan_rules.PlanStatus.SUPERSEDED.value)
        .values("pk")
    )


def _outside_open_replacements() -> Q:
    """Điều kiện lọc WorkOrder: không thuộc kế hoạch thay thế đang mở (story 6.6). Dòng
    của kế hoạch thay thế chưa duyệt chưa là lệnh tác nghiệp: tạo lệnh, bộ chọn ô "Dời
    container", hàng đợi D5, sửa tồn bãi, mặt cắt bay, chuỗi đảo chuyển, kiểm danh sách
    dỡ/xếp, lệnh xếp bị giữ, D7, số lệnh của D4 và KPI số lệnh theo trạng thái đều chỉ
    thấy lệnh cũ."""
    return ~Q(vessel_plan_id__in=_pending_replacement_plan_ids())


def _replacement_order_error(order: WorkOrder) -> str | None:
    """Câu 409 khi phát hành hay đổi trạng thái một lệnh của kế hoạch thay thế đang mở
    (story 6.6: lệnh chỉ thành lệnh tác nghiệp khi kế hoạch được duyệt); None khi
    không. Hủy lệnh không bị chặn."""
    if order.vessel_plan_id is None:
        return None
    plan_code = (
        VesselPlan.objects.filter(pk=order.vessel_plan_id)
        .filter(pk__in=_pending_replacement_plan_ids())
        .values_list("code", flat=True)
        .first()
    )
    if plan_code is None:
        return None
    return ORDER_IN_OPEN_REPLACEMENT.format(code=order.code, plan=plan_code)


def _replacement_pending(plan: VesselPlan) -> bool:
    """Kế hoạch là kế hoạch thay thế đang mở (chưa duyệt): có `supersedes`, đang
    `COMPUTING`/`PENDING_APPROVAL`, và kế hoạch bị thay chưa `SUPERSEDED`. Kế hoạch thay
    thế đã duyệt (kể cả lần duyệt không phát hành được dòng nào, vẫn `PENDING_APPROVAL`)
    là kế hoạch thường. Đọc không khóa."""
    if plan.supersedes_id is None or plan.status not in REPLACEMENT_OPEN_STATUSES:
        return False
    return (
        VesselPlan.objects.filter(pk=plan.supersedes_id)
        .exclude(status=plan_rules.PlanStatus.SUPERSEDED.value)
        .exists()
    )


def _open_replacement(plan: VesselPlan) -> VesselPlan | None:
    """Kế hoạch thay thế đang mở của `plan` (mới nhất), None khi không có hay `plan` đã
    `SUPERSEDED`. Đọc không khóa."""
    if plan.status == plan_rules.PlanStatus.SUPERSEDED.value:
        return None
    return (
        VesselPlan.objects.filter(supersedes=plan, status__in=REPLACEMENT_OPEN_STATUSES)
        .order_by("-pk")
        .first()
    )


def _replacement_error(plan: VesselPlan) -> str | None:
    """Câu 409 khi thao tác trên dòng, tính lại hay duyệt bị chặn vì kế hoạch thay thế:
    `plan` là kế hoạch thay thế đang mở (`PLAN_IS_REPLACEMENT`; duyệt đi đường riêng),
    hay `plan` đang có kế hoạch thay thế mở (`PLAN_HAS_REPLACEMENT`). None khi không."""
    if _replacement_pending(plan):
        return PLAN_IS_REPLACEMENT.format(code=plan.code)
    if (replacement := _open_replacement(plan)) is not None:
        return PLAN_HAS_REPLACEMENT.format(code=replacement.code)
    return None


def _lock_open_replacements(plan: VesselPlan) -> list[VesselPlan]:
    """Khóa (`FOR UPDATE`, id tăng; sau dòng `plan` đã khóa: kế hoạch thay thế luôn có
    id lớn hơn) các kế hoạch thay thế đang mở của `plan`, rồi mọi lệnh của `plan` và của
    chúng (id tăng), rồi block và Container của các lệnh chưa bắt đầu. Không có kế hoạch
    thay thế nào: không khóa gì, trả rỗng."""
    if plan.status == plan_rules.PlanStatus.SUPERSEDED.value:
        return []
    replacements = list(
        VesselPlan.objects.select_for_update()
        .filter(supersedes=plan, status__in=REPLACEMENT_OPEN_STATUSES)
        .order_by("pk"),
    )
    if not replacements:
        return []
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan_id__in=[plan.pk, *(r.pk for r in replacements)])
        .order_by("pk"),
    )
    yard_services.lock_containers_blocks(
        order.container_id for order in orders if _plan_cancellable(order)
    )
    return replacements


def _cancel_replacement(actor: Actor, plan: VesselPlan, reason: str) -> None:
    """Hủy một kế hoạch thay thế đang mở (đã khóa; lệnh, block, Container đã khóa): hủy
    lệnh của nó (`_cancel_plan_orders`; không có claim nên không nhả gì), kế hoạch
    `CANCELLED`, nhật ký `VESSEL_PLAN_CANCEL` của `actor` kèm lý do (`_cancel_plan`)."""
    if error := plan_rules.plan_transition_error(
        plan_rules.PlanStatus(plan.status),
        plan_rules.PlanStatus.CANCELLED,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    _cancel_plan(actor, plan, reason)


def _hand_touched(order: WorkOrder) -> bool:
    """`order_rules.hand_touched` của một dòng lệnh."""
    return order_rules.hand_touched(
        rtg_pinned=order.rtg_pinned,
        target_source=(
            None
            if order.target_source is None
            else order_rules.TargetSource(order.target_source)
        ),
        reasons=order_rules.reasons_from_json(order.suspend_reasons),
    )


def _kept_order_ids(old_orders: Iterable[WorkOrder]) -> set[int]:
    """Id các lệnh chưa bắt đầu của kế hoạch cũ mà kế hoạch thay thế giữ nguyên: lệnh
    người đã can thiệp (`_hand_touched`), và mọi lệnh chưa bắt đầu của cùng kế hoạch mà
    ô của nó tựa lên (cạnh `STACK`, bắc cầu): hủy lệnh dưới thì lệnh giữ lại mất chỗ
    tựa. `old_orders`: mọi lệnh của kế hoạch cũ."""
    unstarted = {order.pk: order for order in old_orders if _plan_cancellable(order)}
    kept = {order_id for order_id, order in unstarted.items() if _hand_touched(order)}
    if not kept:
        return kept
    below: dict[int, set[int]] = {}
    for order_id, depends_on in OrderDependency.objects.filter(
        order_id__in=unstarted,
        depends_on_id__in=unstarted,
        cause=order_rules.DependencyCause.STACK.value,
    ).values_list("order_id", "depends_on_id"):
        below.setdefault(order_id, set()).add(depends_on)
    pending = list(kept)
    while pending:
        for order_id in below.get(pending.pop(), set()) - kept:
            kept.add(order_id)
            pending.append(order_id)
    return kept


def _not_replaceable(old: WorkOrder | None, kept: AbstractSet[int]) -> str | None:
    """Vì sao dòng thay thế của lệnh cũ `old` không dùng nữa (lý do hủy dòng); None khi
    `old` còn thay được: chưa bắt đầu và không thuộc `kept` (`_kept_order_ids`)."""
    if old is None:
        return OLD_ORDER_STARTED_REASON
    if old.status == order_rules.OrderStatus.CANCELLED.value:
        return OLD_ORDER_CANCELLED_REASON
    if not _plan_cancellable(old):
        return OLD_ORDER_STARTED_REASON
    if old.pk in kept:
        return OLD_ORDER_KEPT_REASON
    return None


def _create_replacement_row(
    actor: Actor,
    plan: VesselPlan,
    old: WorkOrder,
    item: VesselListItem,
) -> WorkOrder:
    """Một dòng của kế hoạch thay thế `plan` cho lệnh cũ `old` (dòng danh sách `item`):
    lệnh mới cùng loại, cùng container, `origin = PLAN`, `PENDING_APPROVAL`, không ô
    đích, không claim, không đánh dấu lấy đi, `replaces = old`; kèm một VesselListItem
    chép dòng cũ, gắn `plan`. Lệnh `LOAD` mang `blocked_reason` của kiểm phát hành chỉ
    đọc (`_release_blocker`: chưa vào bãi, chưa đủ điều kiện xếp, bị đè), như lúc
    import. Nhật ký `WORK_ORDER_CREATE` (`actor`) kèm mã kế hoạch và mã lệnh cũ. Không
    qua `create_order_core` (kiểm `CONTAINER_HAS_ORDER`, claim)."""
    order = WorkOrder.objects.create(
        code=next_code(CodePrefix.L),
        kind=old.kind,
        container_id=old.container_id,
        status=order_rules.OrderStatus.PENDING_APPROVAL.value,
        origin=order_rules.OrderOrigin.PLAN.value,
        vessel_plan_id=plan.pk,
        replaces_id=old.pk,
        created_by_id=_creator_id(actor),
    )
    if order.kind == order_rules.OrderKind.LOAD.value and (
        blocked := _release_blocker(order)
    ):
        order.blocked_reason = order_rules.blocked_to_json(blocked)
        _save(order, "blocked_reason")
    VesselListItem.objects.create(
        vessel_visit_id=item.vessel_visit_id,
        container_id=item.container_id,
        kind=item.kind,
        plan_id=plan.pk,
        work_order_id=order.pk,
    )
    audit_services.record(
        actor,
        action=ACTION_WORK_ORDER_CREATE,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        after={
            **_audit_state(order),
            AUDIT_PLAN_CODE: plan.code,
            AUDIT_REPLACES: old.code,
        },
        reason=SCHEDULE_CHANGE_REASON,
    )
    return order


def _spawn_replacement(actor: Actor, plan: VesselPlan) -> VesselPlan | None:
    """Sinh kế hoạch thay thế cho kế hoạch mở `plan` (hàm lõi của
    `after_vessel_schedule_change`; kế hoạch, lệnh, block, Container đã khóa). Trả kế
    hoạch mới, None khi không sinh.

    1. Kế hoạch thay thế đang mở cũ của `plan`: hủy (`_cancel_replacement`, SYSTEM, lý
       do "Lịch tàu đổi lần nữa"); job của nó áp dụng sau chỉ là `SUPERSEDED_JOB`.
    2. Lệnh chưa bắt đầu của `plan` (`plan_cancellable`) không thuộc `_kept_order_ids`,
       theo thứ tự kế hoạch. Không còn lệnh nào: không sinh. Lệnh được giữ không có
       dòng thay: giữ ô, và lúc duyệt được chuyển nguyên sang kế hoạch mới.
    3. Kế hoạch mới `KH-…` cùng chuyến, `supersedes = plan`, `COMPUTING` khi có dòng
       `DISCHARGE`, không thì `PENDING_APPROVAL` (luật 6.1); người tạo là người sửa
       lịch. Mỗi lệnh cũ một dòng (`_create_replacement_row`).
    4. Có dòng `DISCHARGE`: job `VESSEL_BATCH` chủ thể `VESSEL_PLAN` cho container của
       các dòng dỡ (thứ tự kế hoạch); payload bỏ claim `RESERVED` của các lệnh có
       dòng thay (ô của chúng sẽ được nhả khi duyệt). Job là job hiện hành của kế
       hoạch mới và các dòng dỡ.
    5. Nhật ký `VESSEL_PLAN_CREATE` (người sửa lịch): chuyến, trạng thái, số dòng dỡ /
       xếp, `supersedes` (mã kế hoạch cũ), `job_code` khi có job."""
    for old_replacement in VesselPlan.objects.filter(
        supersedes=plan,
        status__in=REPLACEMENT_OPEN_STATUSES,
    ).order_by("pk"):
        _cancel_replacement(SYSTEM, old_replacement, REPLACED_AGAIN_REASON)
    old_orders = list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk"))
    kept = _kept_order_ids(old_orders)
    pending = [
        order
        for order in _in_plan_order(plan.pk, old_orders)
        if _plan_cancellable(order) and order.pk not in kept
    ]
    items = {
        item.work_order_id: item
        for item in VesselListItem.objects.filter(plan=plan).order_by()
    }
    # Lệnh cũ không có dòng danh sách (không thể với lệnh của kế hoạch) thì bỏ qua: lệnh
    # đó không có dòng thay, lúc duyệt được chuyển nguyên sang kế hoạch mới.
    pending = [order for order in pending if order.pk in items]
    if not pending:
        return None
    has_discharge = any(
        order.kind == order_rules.OrderKind.DISCHARGE.value for order in pending
    )
    status = (
        plan_rules.PlanStatus.COMPUTING
        if has_discharge
        else plan_rules.PlanStatus.PENDING_APPROVAL
    )
    replacement = VesselPlan.objects.create(
        code=next_code(CodePrefix.KH),
        vessel_visit_id=plan.vessel_visit_id,
        status=status.value,
        supersedes=plan,
        created_by_id=_creator_id(actor),
    )
    rows = [
        _create_replacement_row(actor, replacement, old, items[old.pk])
        for old in pending
    ]
    discharge = [
        row for row in rows if row.kind == order_rules.OrderKind.DISCHARGE.value
    ]
    job = None
    if discharge:
        job = optimization_services.create_job_core(
            JobKind.VESSEL_BATCH,
            SubjectKind.VESSEL_PLAN,
            replacement.pk,
            [row.container_id for row in discharge],
            exclude_holder_order_ids=[order.pk for order in pending],
        )
        WorkOrder.objects.filter(pk__in=[row.pk for row in discharge]).update(
            current_job_id=job.id,
            updated_at=clock.now(),
        )
        replacement.current_job_id = job.id
        replacement.save(update_fields=["current_job_id"])
    after: dict[str, object] = {
        "vessel_visit_id": replacement.vessel_visit_id,
        "status": replacement.status,
        "discharge_count": len(discharge),
        "load_count": len(rows) - len(discharge),
        AUDIT_SUPERSEDES: plan.code,
    }
    if job is not None:
        after["job_code"] = job.code
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_CREATE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=replacement.pk,
        object_code=replacement.code,
        after=after,
        reason=SCHEDULE_CHANGE_REASON,
    )
    return replacement


def _restart_plan_job(actor: Actor, plan: VesselPlan) -> None:
    """Kế hoạch `COMPUTING` khi tàu đổi lịch (hàm lõi của
    `after_vessel_schedule_change`; kế hoạch, lệnh, block, Container đã khóa): job
    `VESSEL_BATCH` mới cho các dòng dỡ chưa có ô của job hiện hành (`_plan_rows`, thứ
    tự kế hoạch), như tính lại; job mới là job hiện hành của các dòng và của kế
    hoạch, job cũ áp dụng sau chỉ là `SUPERSEDED_JOB`. Nhật ký `VESSEL_PLAN_RECOMPUTE` (người sửa lịch, lý do "Lịch
    chuyến đổi (ETA hoặc cut-off)"). Không có dòng nào: không làm gì."""
    if plan.current_job_id is None:
        return
    orders = list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk"))
    rows = _plan_rows(plan.pk, orders, plan.current_job_id)
    if not rows:
        return
    job = optimization_services.create_job_core(
        JobKind.VESSEL_BATCH,
        SubjectKind.VESSEL_PLAN,
        plan.pk,
        [order.container_id for order in rows],
    )
    WorkOrder.objects.filter(pk__in=[order.pk for order in rows]).update(
        current_job_id=job.id,
        updated_at=clock.now(),
    )
    plan.current_job_id = job.id
    plan.updated_at = clock.now()
    plan.save(update_fields=["current_job_id", "updated_at"])
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_RECOMPUTE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": plan.status},
        after={
            "status": plan.status,
            "job_code": job.code,
            PLAN_RECOMPUTE_COUNT: len(rows),
        },
        reason=SCHEDULE_CHANGE_REASON,
    )


def _drop_stale_rows(
    old_plan_id: int,
    rows: Iterable[WorkOrder],
) -> list[WorkOrder]:
    """Các dòng dỡ còn dùng được lúc áp dụng job của kế hoạch thay thế. Dòng mà lệnh cũ
    (của kế hoạch `old_plan_id`) đã bắt đầu, đã xong, đã hủy hay nay phải giữ
    (`_not_replaceable`; đọc lệnh cũ không khóa, duyệt kiểm lại trong khóa) bị hủy ngay
    (SYSTEM): dòng đó không được đề xuất ô, để dòng khác không tựa lên một ô sẽ không có
    container. Dòng xếp không có ô nên để lúc duyệt."""
    old = {
        order.pk: order
        for order in WorkOrder.objects.filter(vessel_plan_id=old_plan_id)
    }
    kept = _kept_order_ids(old.values())
    usable = []
    for row in rows:
        reason = _not_replaceable(old.get(row.replaces_id or 0), kept)
        if reason is None:
            usable.append(row)
        else:
            cancel_order_core(SYSTEM, row.pk, row.version, reason)
    return usable


def _propose(
    order: WorkOrder,
    slot: Slot | None,
    *,
    plan_code: str,
    job_code: str,
) -> None:
    """Ghi ô đề xuất cho một dòng dỡ của kế hoạch thay thế (dòng đã khóa), không claim,
    không ô đích (`target_source` để trống tới lúc duyệt): có ô thì `proposed_*`, gỡ
    `NO_FEASIBLE_SLOT`/HC; không có thì xóa `proposed_*`, `blocked_reason =
    NO_FEASIBLE_SLOT`. `version` + 1, nhật ký `WORK_ORDER_PLAN_TARGET` (SYSTEM) kèm ô
    đề xuất."""
    before = _audit_state(order)
    if slot is None:
        order.proposed_block_id = None
        order.blocked_reason = order_rules.blocked_to_json(
            order_rules.Reason(
                code=order_rules.ReasonCode.NO_FEASIBLE_SLOT,
                root=order.pk,
            ),
        )
    else:
        order.proposed_block_id = catalog_services.find_block_id(slot.block_code)
        _clear_plan_block(order)
    for column, value in ORDER_PROPOSED.values(slot).items():
        setattr(order, column, value)
    order.version += 1
    _save(
        order,
        "proposed_block",
        *ORDER_PROPOSED.columns,
        "blocked_reason",
        "version",
    )
    audit_services.record(
        SYSTEM,
        action=ACTION_WORK_ORDER_PLAN_TARGET,
        object_type=AUDIT_OBJECT_WORK_ORDER,
        object_id=order.pk,
        object_code=order.code,
        before=before,
        after={
            **_audit_state(order),
            AUDIT_PLAN_CODE: plan_code,
            "job_code": job_code,
            AUDIT_PROPOSED_TARGET: None if slot is None else str(slot),
        },
    )


def _fail_replacement(
    plan: VesselPlan,
    job: JobState,
    rows: Sequence[WorkOrder],
) -> PlanApplication:
    """Job của kế hoạch thay thế không có kết quả (`EXPIRED`, `FAILED`, hay
    `SUCCEEDED` mà không có gợi ý MIP nào): không dùng luật dự phòng. Hủy lệnh của kế
    hoạch thay thế (`_cancel_plan_orders`, SYSTEM), kế hoạch `CANCELLED` kèm `failure =
    {code, message}`, nhật ký `VESSEL_PLAN_STATUS` (SYSTEM). Kế hoạch cũ giữ nguyên;
    mục "Kế hoạch thay thế không có kết quả" của D1 (`failed_replacement_plans`)."""
    code = (
        job.status.value
        if job.status in _STATUS_FALLBACK_REASONS
        else REPLACEMENT_NO_RESULT_CODE
    )
    failure = {"code": code, "message": REPLACEMENT_NO_RESULT}
    current = plan_rules.PlanStatus(plan.status)
    target = plan_rules.PlanStatus.CANCELLED
    if error := plan_rules.plan_transition_error(current, target):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    _cancel_plan_orders(SYSTEM, plan, REPLACEMENT_NO_RESULT)
    plan.status = target.value
    plan.failure = failure
    plan.updated_at = clock.now()
    plan.save(update_fields=["status", "failure", "updated_at"])
    audit_services.record(
        SYSTEM,
        action=ACTION_VESSEL_PLAN_STATUS,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=plan.pk,
        object_code=plan.code,
        before={"status": current.value},
        after={"status": target.value, "job_code": job.code, "failure": failure},
    )
    return PlanApplication(
        outcome=ApplyOutcome.REPLACEMENT_FAILED,
        plan_id=plan.pk,
        unplaced_count=len(rows),
    )


def _apply_replacement_outcome(
    plan: VesselPlan,
    orders: Sequence[WorkOrder],
    job: JobState,
) -> PlanApplication:
    """Nhánh áp dụng job của kế hoạch thay thế đang mở (`apply_vessel_plan_outcome`
    bước 3-5; kế hoạch, lệnh, job đã khóa). Không `_set_target`, không claim, không bao
    giờ dùng luật dự phòng.

    - Dòng xét: dòng dỡ có job hiện hành là job này (`_plan_rows`), thứ tự kế hoạch,
      trừ dòng không còn dùng được (`_drop_stale_rows`, bị hủy). Không còn dòng xét
      nào: kế hoạch sang `PENDING_APPROVAL` khi còn dòng xếp, không thì không còn gì để
      thay nên `CANCELLED` (không `failure`; kế hoạch cũ chạy tiếp và hết bị khóa).
    - Bãi dự kiến trong bộ nhớ bỏ claim `RESERVED` của lệnh cũ của các dòng xét
      (`yard.ProposalYard`, nhân HC thuần), cộng dần các đề xuất đã
      nhận; gợi ý MIP của dòng qua HC thì được nhận.
    - Job không `SUCCEEDED`, hay không gợi ý MIP nào được nhận (không có, hay đều vi
      phạm): `_fail_replacement` (mã `NO_RESULT` khi job đã `SUCCEEDED`).
    - Còn lại: dòng có gợi ý được nhận thành ô đề xuất (`_propose`); dòng thiếu gợi ý
      hay vi phạm: không đề xuất, `NO_FEASIBLE_SLOT`. Kế hoạch sang `PENDING_APPROVAL`
      (`_finish_plan`, không nhật ký dự phòng)."""
    if plan.supersedes_id is None:
        msg = f"Kế hoạch {plan.code} không phải kế hoạch thay thế."
        raise ValueError(msg)
    rows = _drop_stale_rows(
        plan.supersedes_id,
        _plan_rows(plan.pk, orders, job.id),
    )
    accepted: dict[int, Slot] = {}
    if job.status is JobStatus.SUCCEEDED:
        board = yard_services.ProposalYard(
            [order.container_id for order in rows],
            exclude_holder_order_ids=[
                row.replaces_id for row in rows if row.replaces_id is not None
            ],
        )
        for order in rows:
            mip = optimization_services.find_suggestion(
                job.id,
                order.container_id,
                SuggestionSource.MIP,
            )
            if mip is not None and board.accept(
                order.pk,
                order.container_id,
                mip.slot,
            ):
                accepted[order.pk] = mip.slot
    if rows and not accepted:
        return _fail_replacement(plan, job, rows)
    for order in rows:
        _propose(
            order,
            accepted.get(order.pk),
            plan_code=plan.code,
            job_code=job.code,
        )
    placed = len(accepted)
    result = PlanApplication(
        outcome=ApplyOutcome.PLAN_APPLIED,
        plan_id=plan.pk,
        placed_count=placed,
        unplaced_count=len(rows) - placed,
    )
    alive = (
        WorkOrder.objects.filter(vessel_plan=plan)
        .exclude(status=order_rules.OrderStatus.CANCELLED.value)
        .exists()
    )
    _finish_plan(
        plan,
        job,
        result,
        target=(
            plan_rules.PlanStatus.PENDING_APPROVAL
            if alive
            else plan_rules.PlanStatus.CANCELLED
        ),
        reason=None,
    )
    return result


@dataclass(frozen=True, slots=True)
class ReplacementFailure:
    """Một kế hoạch thay thế không có kết quả cho D1 "Cần xử lý" (story 6.6): mã kế
    hoạch thay thế, mã kế hoạch cũ (vẫn chạy), chuyến, mã lý do (`EXPIRED`, `FAILED`,
    `NO_RESULT`) và câu lý do, lúc hủy."""

    code: str
    supersedes_code: str
    vessel_visit_id: int
    visit_code: str
    failure_code: str
    message: str
    updated_at: datetime


def failed_replacement_plans() -> list[ReplacementFailure]:
    """Kế hoạch thay thế `CANCELLED` có `failure` mà kế hoạch cũ vẫn mở
    (`PENDING_APPROVAL`/`APPROVED`) và kế hoạch cũ chưa có kế hoạch thay thế nào mới
    hơn, cũ nhất trước (`updated_at` tăng); cho mục "Kế hoạch thay thế không có kết
    quả" của D1 (reporting gộp). Ba câu SQL. Chỉ đọc."""
    failed = list(
        VesselPlan.objects.filter(
            status=plan_rules.PlanStatus.CANCELLED.value,
            supersedes__status__in=PLAN_OPEN_STATUSES,
        )
        .exclude(failure={})
        .select_related("supersedes")
        .order_by("updated_at", "pk"),
    )
    if not failed:
        return []
    latest = dict(
        VesselPlan.objects.filter(
            supersedes_id__in={plan.supersedes_id for plan in failed},
        )
        .order_by()
        .values("supersedes_id")
        .annotate(latest=Max("pk"))
        .values_list("supersedes_id", "latest"),
    )
    visits = catalog_services.vessel_visit_codes(
        plan.vessel_visit_id for plan in failed
    )
    result = []
    for plan in failed:
        if plan.supersedes is None or latest.get(plan.supersedes.pk) != plan.pk:
            continue
        result.append(
            ReplacementFailure(
                code=plan.code,
                supersedes_code=plan.supersedes.code,
                vessel_visit_id=plan.vessel_visit_id,
                visit_code=visits.get(plan.vessel_visit_id, ""),
                failure_code=str(plan.failure.get("code", "")),
                message=str(plan.failure.get("message", "")),
                updated_at=plan.updated_at,
            ),
        )
    return result


def _proposed_slot(order: WorkOrder) -> Slot | None:
    """Ô đề xuất đang lưu của dòng kế hoạch thay thế (None khi không có)."""
    if order.proposed_block_id is None:
        return None
    block = catalog_services.block_snapshots([order.proposed_block_id])[
        order.proposed_block_id
    ]
    return ORDER_PROPOSED.to_slot(order, block.code)


def _clear_proposed(order: WorkOrder) -> None:
    """Xóa ô đề xuất của dòng (chưa lưu)."""
    order.proposed_block_id = None
    for column, value in ORDER_PROPOSED.values(None).items():
        setattr(order, column, value)


def _proposal_violations(order: WorkOrder, slot: Slot) -> list[Any] | None:
    """Vi phạm HC của ô đề xuất trên bãi thật (`yard.reservation_violations`); None khi
    chính bước kiểm từ chối (DomainError, vd. bố cục block đã thu nhỏ, ô nằm ngoài
    block)."""
    try:
        return list(
            yard_services.reservation_violations(order.pk, order.container_id, slot),
        )
    except DomainError:
        return None


def _hold_proposed(
    order: WorkOrder,
    slot: Slot,
    *,
    plan_code: str,
    job_code: str,
) -> None:
    """Ô đề xuất `slot` thành ô đích của dòng (claim `RESERVED`, xóa ô đề xuất và lý do
    chặn cũ của ô), `version` + 1, nhật ký `WORK_ORDER_PLAN_TARGET` (SYSTEM); lệnh mất
    chỗ tựa bị tạm dừng."""
    before = _audit_state(order)
    orphaned = _set_target(order, slot, order_rules.TargetSource.SUGGESTION)
    _clear_plan_block(order)
    order.version += 1
    _save(order, "blocked_reason", "version")
    _record_plan_target(
        SYSTEM,
        order,
        before,
        plan_code=plan_code,
        job_code=job_code,
    )
    _suspend_orphaned(SYSTEM, order, orphaned)


def _place_proposed(order_id: int, *, plan_code: str, job_code: str) -> bool:
    """Bước 4 của `approve_replacement_core` cho một dòng dỡ có ô đề xuất (dòng, block
    của ô và Container đã khóa): kiểm HC trên bãi thật (`_proposal_violations`, ô đã có
    claim khác là HC-1). Đạt: `_set_target(ô đề xuất, SUGGESTION)` trong một savepoint
    (giữ claim `RESERVED`, xóa ô đề xuất, kế hoạch vẫn chờ phát hành), `version` + 1,
    nhật ký `WORK_ORDER_PLAN_TARGET` (SYSTEM). Vi phạm: dòng ở lại `PENDING_APPROVAL`,
    không ô đích, giữ ô đề xuất (D3 hiện ô đã đề xuất), `blocked_reason` mã HC tương
    ứng (`order_rules.hc_reason_code`); bước kiểm hay `_set_target` từ chối mà không
    có vi phạm nào: `NO_FEASIBLE_SLOT`. Hai trường hợp ở lại: `version` + 1, nhật ký
    `WORK_ORDER_BLOCK` (SYSTEM). Không bao giờ ném DomainError (một dòng không làm hỏng
    cả lần duyệt). Trả True khi dòng giữ được ô."""
    order = WorkOrder.objects.get(pk=order_id)
    slot = _proposed_slot(order)
    violations = None if slot is None else _proposal_violations(order, slot)
    if slot is not None and violations == []:
        try:
            with transaction.atomic():
                _hold_proposed(order, slot, plan_code=plan_code, job_code=job_code)
        except DomainError:
            order = WorkOrder.objects.get(pk=order_id)
            violations = _proposal_violations(order, slot)
        else:
            return True
    if violations:
        reason = order_rules.Reason(
            code=order_rules.hc_reason_code(violations[0].code),
            params={"message": violations[0].message, "slot": str(slot)},
            root=order.pk,
        )
    else:
        reason = order_rules.Reason(
            code=order_rules.ReasonCode.NO_FEASIBLE_SLOT,
            root=order.pk,
        )
    _keep_blocked(SYSTEM, order, reason)
    return False


def _hand_over_slots(
    rows: Iterable[WorkOrder],
    replaced: Mapping[int, WorkOrder],
    *,
    plan_code: str,
    job_code: str,
) -> None:
    """Dòng thay thế được đề xuất đúng ô mà lệnh cũ của nó đang giữ (cùng container) thì
    nhận luôn claim của lệnh cũ (`yard.hand_over_reservation`), trước khi lệnh cũ bị hủy
    (retro Epic 6 B6): ô không bị nhả rồi giữ lại, nên lệnh khác tựa lên nó không bị tạm
    dừng `HC_2`. `replaced`: lệnh cũ sắp bị hủy, theo id.

    Xét theo tier tăng. Bỏ qua (đi đường thường: hủy rồi `_place_proposed`) khi ô tựa
    lên ô của một lệnh cũ sắp nhả, hay ô nay vi phạm HC. Kế hoạch, lệnh, block và
    Container đã khóa."""
    same: list[tuple[Slot, WorkOrder, WorkOrder]] = []
    for row in rows:
        old = replaced.get(row.replaces_id or 0)
        if old is None or order_rules.OrderStatus(old.status) not in (
            order_rules.HOLDS_TARGET
        ):
            continue
        slot = _proposed_slot(row)
        if slot is not None and slot == _target_slot(old):
            same.append((slot, old, row))
    for slot, old, row in sorted(same, key=lambda item: (item[0].tier, item[2].pk)):
        if _proposal_violations(old, slot) != []:
            continue
        # Ô đã chuyển thì `rests_on` trả dòng thay, không còn là lệnh cũ.
        if replaced.keys() & set(yard_services.reservation_rests_on(old.pk, slot)):
            continue
        yard_services.hand_over_reservation(old.pk, row.pk)
        _hold_proposed(row, slot, plan_code=plan_code, job_code=job_code)
        # Sau `_set_target` của dòng: ô đổi thì nó xóa cạnh của các lệnh tựa lên dòng.
        OrderDependency.objects.filter(
            depends_on=old,
            cause=order_rules.DependencyCause.STACK.value,
        ).update(depends_on=row)


def _attach_replacement_load(order_id: int) -> None:
    """Bước 4 của `approve_replacement_core` cho dòng `LOAD`: gắn vào claim nguồn khi
    container trong bãi (`_attach_load`, SYSTEM) trong một savepoint; claim đã do lệnh
    khác đánh dấu (409 `CONTAINER_HAS_ORDER`) thì bỏ qua (lúc phát hành `release_core`
    thử lại)."""
    order = WorkOrder.objects.get(pk=order_id)
    try:
        with transaction.atomic():
            _attach_load(SYSTEM, order)
    except DomainError:
        return


def approve_replacement_core(actor: Actor, code: str) -> PlanApproval:
    """Duyệt kế hoạch thay thế (hàm lõi; POST /api/vessel-plans/{code}/approve qua
    `approve_plan_core`, rẽ nhánh khi kế hoạch là kế hoạch thay thế đang mở). Xem
    `_approve_replacement`."""
    require_transaction()
    return _approve_replacement(actor, _plan_by_code(code))


def _approve_replacement(actor: Actor, seen: VesselPlan) -> PlanApproval:  # noqa: C901, PLR0912, PLR0915 (các bước của một lần duyệt thay thế)
    """Duyệt kế hoạch thay thế `seen` (đọc không khóa). Một transaction:

    1. Khóa kế hoạch cũ và kế hoạch thay thế (id tăng), rồi mọi lệnh của cả hai (id
       tăng), rồi block của mọi claim của các container liên quan cùng block của các ô
       đề xuất, rồi dòng Container (`yard.lock_containers_blocks`).
    2. Kế hoạch thay thế phải `PENDING_APPROVAL`; khác: 409 `INVALID_TRANSITION`
       (`REPLACEMENT_NOT_PENDING`). Kế hoạch cũ đã `SUPERSEDED` (một lần duyệt khác
       của kế hoạch thay thế đã xong, kế hoạch này nay là kế hoạch thường): duyệt
       thường (`_approve_plan`). Kế hoạch cũ không `PENDING_APPROVAL`/`APPROVED`: 409.
    3. Hủy các lệnh chưa bắt đầu của kế hoạch cũ có dòng thay (`replaces`;
       `cancel_order_core`, SYSTEM, lý do "Thay bằng kế hoạch {mã}": nhả claim, gỡ dấu
       rời, nhật ký `WORK_ORDER_CANCEL`). Trước đó dòng được đề xuất đúng ô lệnh cũ
       đang giữ thì nhận luôn claim (`_hand_over_slots`). Lệnh chưa bắt đầu không có
       dòng thay (lúc sinh nó đang làm, sau đó quay lại), hay phải giữ
       (`_kept_order_ids`: sự cố, RTG gán tay, ô sửa tay, và lệnh mà ô của chúng tựa
       lên), được chuyển nguyên sang kế hoạch thay thế (giữ ô đích, claim, RTG, trạng
       thái; cùng dòng danh sách). Lệnh đang làm hay đã xong
       không đổi.
    4. Từng dòng của kế hoạch thay thế (id tăng): lệnh cũ không còn chưa bắt đầu lúc
       duyệt hay được giữ nguyên ở bước 3 thì hủy dòng (SYSTEM, lý do của
       `_not_replaceable`); dòng có ô đề xuất thì `_place_proposed` (kiểm HC trên bãi
       thật, giữ ô cộng dồn hay ở lại kèm mã); dòng `LOAD` gắn claim nguồn
       (`_attach_replacement_load`).
    5. Kế hoạch cũ `SUPERSEDED`; nhật ký `VESSEL_PLAN_SUPERSEDE` (người gọi) kèm mã kế
       hoạch thay thế và mã các lệnh chuyển sang.
    6. Phát hành các dòng như `approve_plan_core` (`_approve_rows`: thứ tự tier,
       CASCADE, `_any_waiting`); kế hoạch thay thế sang `APPROVED` theo đúng luật đó, và
       cũng sang `APPROVED` khi sau bước 4 không còn dòng nào chờ phát hành (mọi dòng
       bị hủy: việc thay đã xong), hay khi có lệnh chuyển sang đã phát hành từ trước
       (kế hoạch không quay về "chờ duyệt" để hủy được lệnh đó).
    7. Nhật ký `VESSEL_PLAN_APPROVE` (thêm `supersedes`). Trả như duyệt thường.
    Dòng có ô đề xuất bị từ chối ở bước 4 không qua bước 6 (giữ mã), được đếm là ở
    lại."""
    if seen.supersedes_id is None:
        return _approve_plan(actor, seen.code)
    plans = {
        plan.pk: plan
        for plan in VesselPlan.objects.select_for_update()
        .filter(pk__in=[seen.pk, seen.supersedes_id])
        .order_by("pk")
    }
    plan = plans[seen.pk]
    old_plan = plans[seen.supersedes_id]
    orders = list(
        WorkOrder.objects.select_for_update()
        .filter(vessel_plan_id__in=[plan.pk, old_plan.pk])
        .order_by("pk"),
    )
    status = plan_rules.PlanStatus(plan.status)
    if status is not plan_rules.PlanStatus.PENDING_APPROVAL:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            REPLACEMENT_NOT_PENDING.format(code=plan.code, status=status.label),
        )
    old_status = plan_rules.PlanStatus(old_plan.status)
    if old_status is plan_rules.PlanStatus.SUPERSEDED:
        return _approve_plan(actor, plan.code)
    if old_plan.status not in PLAN_OPEN_STATUSES:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            REPLACED_PLAN_CLOSED.format(
                code=old_plan.code,
                status=old_status.label,
                replacement=plan.code,
            ),
        )
    if error := plan_rules.plan_transition_error(
        old_status,
        plan_rules.PlanStatus.SUPERSEDED,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    rows = [
        order
        for order in orders
        if order.vessel_plan_id == plan.pk
        and order.status != order_rules.OrderStatus.CANCELLED.value
    ]
    proposed_blocks = {
        order.proposed_block_id for order in rows if order.proposed_block_id is not None
    }
    yard_services.lock_containers_blocks(
        {
            order.container_id
            for order in orders
            if order.vessel_plan_id == plan.pk or _plan_cancellable(order)
        },
        extra_block_ids=proposed_blocks,
    )
    covered = {order.replaces_id for order in rows if order.replaces_id is not None}
    old_orders = {
        order.pk: order for order in orders if order.vessel_plan_id == old_plan.pk
    }
    kept_ids = _kept_order_ids(old_orders.values())
    replaced = {
        order_id: order
        for order_id, order in old_orders.items()
        if order_id in covered and _not_replaceable(order, kept_ids) is None
    }
    job = (
        None
        if plan.current_job_id is None
        else optimization_services.find_job(plan.current_job_id)
    )
    job_code = "" if job is None else job.code
    _hand_over_slots(rows, replaced, plan_code=plan.code, job_code=job_code)
    moved: list[str] = []
    replaced_by = REPLACED_BY_REASON.format(code=plan.code)
    for old_id in old_orders:
        # Đọc lại: hủy lệnh trước có thể đã tạm dừng lệnh này (`version` tăng).
        current = WorkOrder.objects.get(pk=old_id)
        if not _plan_cancellable(current):
            continue
        if old_id in replaced:
            cancel_order_core(SYSTEM, current.pk, current.version, replaced_by)
            continue
        WorkOrder.objects.filter(pk=current.pk).update(
            vessel_plan_id=plan.pk,
            updated_at=clock.now(),
        )
        VesselListItem.objects.filter(work_order_id=current.pk).update(plan_id=plan.pk)
        moved.append(current.code)
    refused: dict[int, str | None] = {}
    for row in rows:
        current = WorkOrder.objects.get(pk=row.pk)
        if order_rules.OrderStatus(current.status) not in order_rules.UNRELEASED:
            continue
        if current.replaces_id is not None and current.replaces_id not in replaced:
            cancel_order_core(
                SYSTEM,
                current.pk,
                current.version,
                _not_replaceable(old_orders.get(current.replaces_id), kept_ids)
                or OLD_ORDER_STARTED_REASON,
            )
            continue
        if current.proposed_block_id is not None:
            if not _place_proposed(
                current.pk,
                plan_code=plan.code,
                job_code=job_code,
            ):
                refused[current.pk] = None
        elif current.kind == order_rules.OrderKind.LOAD.value:
            _attach_replacement_load(current.pk)
    old_plan.status = plan_rules.PlanStatus.SUPERSEDED.value
    old_plan.updated_at = clock.now()
    old_plan.save(update_fields=["status", "updated_at"])
    superseded_after: dict[str, object] = {
        "status": plan_rules.PlanStatus.SUPERSEDED.value,
        AUDIT_REPLACEMENT: plan.code,
    }
    if moved:
        superseded_after[AUDIT_MOVED] = moved
    audit_services.record(
        actor,
        action=ACTION_VESSEL_PLAN_SUPERSEDE,
        object_type=AUDIT_OBJECT_VESSEL_PLAN,
        object_id=old_plan.pk,
        object_code=old_plan.code,
        before={"status": old_status.value},
        after=superseded_after,
    )
    current_rows = [
        order
        for order in WorkOrder.objects.filter(vessel_plan_id=plan.pk).order_by("pk")
        if order.pk not in refused
    ]
    released_before = any(
        order_rules.OrderStatus(order.status) in order_rules.ACTIVE
        and order_rules.OrderStatus(order.status) not in order_rules.UNRELEASED
        for order in current_rows
    )
    to_release = _approve_rows(plan.pk, current_rows)
    return _release_plan_rows(
        actor,
        plan,
        to_release,
        status,
        extra_after={AUDIT_SUPERSEDES: old_plan.code},
        kept_before=refused,
        force_approved=released_before or (not to_release and not refused),
    )


# ---------------------------------------------------------------------------
# Hủy chuyến (FR-17, AD-6; story 6.6 phần B). Chỉ Điều độ/Quản trị (ma trận quyền).
# Thứ tự khóa (`common/locks.py`): VesselPlan còn sống của chuyến (id tăng) → WorkOrder
# của chúng (id tăng) → block và Container (lệnh sẽ hủy và lượt `EXPECTED`, một lần
# `yard.lock_containers_blocks`) → dòng VesselVisit.
# ---------------------------------------------------------------------------

# Đếm giao dịch cổng đang mở của chuyến (`gate.services.count_open_visit_transactions`,
# đăng ký ở `gate.apps.ready()`; `operations` không import `gate`).
_open_gate_counters: list[Callable[[int, Iterable[int]], int]] = []


def register_open_gate_counter(count: Callable[[int, Iterable[int]], int]) -> None:
    """Đăng ký hàm đếm giao dịch cổng đang mở của chuyến: `count(visit_id,
    container_ids)` là số giao dịch `PENDING`/`APPROVED` gắn chuyến mà lượt container
    nằm trong `container_ids` (gọi từ `gate.apps.ready()`). Đăng ký lại thì thay."""
    _open_gate_counters[:] = [count]


def _open_gate_count(visit_id: int, container_ids: Iterable[int]) -> int:
    if not _open_gate_counters:
        msg = "Chưa đăng ký hàm đếm giao dịch cổng (gate.apps.ready)."
        raise RuntimeError(msg)
    return _open_gate_counters[0](visit_id, container_ids)


@dataclass(frozen=True, slots=True)
class VesselVisitCancelImpact:
    """Xem trước của hủy chuyến (`VesselVisitCancelImpactOut`): các số đọc không khóa
    lúc gọi, theo cùng luật với `cancel_vessel_visit_core`."""

    vessel_visit_id: int
    version: int
    cancelled_at: datetime | None
    plan_count: int
    cancel_order_count: int
    kept_order_count: int
    container_count: int
    kept_container_count: int
    open_gate_count: int


def _live_visit_plans(visit_id: int) -> list[VesselPlan]:
    """Kế hoạch còn sống của chuyến (`PLAN_LIVE_STATUSES`, gồm kế hoạch thay thế đang
    mở), id tăng. Không khóa (bên gọi đã khóa khi cần)."""
    return list(
        VesselPlan.objects.filter(
            vessel_visit_id=visit_id,
            status__in=PLAN_LIVE_STATUSES,
        ).order_by("pk"),
    )


def _containers_with_open_orders(
    container_ids: Iterable[int],
    *,
    except_order_ids: Iterable[int] = (),
) -> set[int]:
    """Các lượt trong `container_ids` còn lệnh chưa kết thúc (không `DONE`/`CANCELLED`),
    bỏ qua các lệnh `except_order_ids` (xem trước: lệnh sắp bị hủy). Một câu SQL."""
    ids = sorted(set(container_ids))
    if not ids:
        return set()
    return set(
        WorkOrder.objects.filter(
            container_id__in=ids,
            status__in=[status.value for status in order_rules.ACTIVE],
        )
        .exclude(pk__in=sorted(set(except_order_ids)))
        .order_by()
        .values_list("container_id", flat=True),
    )


def has_open_orders(container_id: int) -> bool:
    """Lượt container còn lệnh chưa kết thúc không (mọi loại, mọi nguồn). `gate` hỏi
    trước khi `VOID` lượt (retro Epic 6 B5): lượt đã VOID thì lệnh của nó không hoàn
    thành được nữa. Dòng của kế hoạch thay thế chưa duyệt không tính: lệnh cũ còn sống
    thì chính nó giữ lượt, lệnh cũ đã hủy thì dòng đó cũng bị hủy lúc duyệt."""
    return WorkOrder.objects.filter(
        _outside_open_replacements(),
        container_id=container_id,
        status__in=[status.value for status in order_rules.ACTIVE],
    ).exists()


def vessel_visit_cancel_impact(actor: Actor, visit_id: int) -> VesselVisitCancelImpact:
    """Xem trước ảnh hưởng của hủy chuyến (GET
    /api/vessel-visits/{id}/cancel-impact; `actor` đã qua ma trận quyền). Đọc không
    khóa: số kế hoạch còn sống, số lệnh sẽ hủy (`plan_cancellable`), số lệnh của các kế
    hoạch đó được giữ (chưa kết thúc mà không hủy được, tức đang làm), số lượt
    `EXPECTED` sẽ `VOID` (không còn lệnh mở ngoài các lệnh sắp hủy) và số lượt được giữ
    (còn lệnh mở, như bước 6 của `cancel_vessel_visit_core`), số giao dịch cổng còn mở.
    Không có chuyến: 404. Chuyến đã hủy: `cancelled_at` kèm mọi số bằng 0 (không còn gì
    để hủy)."""
    del actor  # Quyền đã kiểm ở API; xem trước không phụ thuộc vai trò.
    view = catalog_services.get_vessel_visit(visit_id)
    if view.cancelled_at is not None:
        return VesselVisitCancelImpact(
            vessel_visit_id=view.id,
            version=view.version,
            cancelled_at=view.cancelled_at,
            plan_count=0,
            cancel_order_count=0,
            kept_order_count=0,
            container_count=0,
            kept_container_count=0,
            open_gate_count=0,
        )
    plans = _live_visit_plans(visit_id)
    orders = (
        list(WorkOrder.objects.filter(vessel_plan_id__in=[plan.pk for plan in plans]))
        if plans
        else []
    )
    doomed = {order.pk for order in orders if _plan_cancellable(order)}
    kept = sum(
        1
        for order in orders
        if order.pk not in doomed
        and order_rules.OrderStatus(order.status) in order_rules.ACTIVE
    )
    expected = containers_services.expected_visit_ids(visit_id)
    busy = _containers_with_open_orders(expected, except_order_ids=doomed)
    return VesselVisitCancelImpact(
        vessel_visit_id=view.id,
        version=view.version,
        cancelled_at=view.cancelled_at,
        plan_count=len(plans),
        cancel_order_count=len(doomed),
        kept_order_count=kept,
        container_count=sum(1 for container_id in expected if container_id not in busy),
        kept_container_count=sum(1 for container_id in expected if container_id in busy),
        open_gate_count=_open_gate_count(visit_id, expected),
    )


def _cancel_visit_plans(actor: Actor, plans: list[VesselPlan], reason: str) -> int:
    """Hủy mọi kế hoạch còn sống của chuyến (đã khóa cùng lệnh, block, Container) theo
    thứ tự `plan_cancel_sequence` (kế hoạch thay thế trước). Trả tổng số lệnh đã hủy."""
    by_id = {plan.pk: plan for plan in plans}
    cancelled = 0
    for plan_id in visit_cancel_rules.plan_cancel_sequence(
        visit_cancel_rules.PlanToCancel(id=plan.pk, supersedes_id=plan.supersedes_id)
        for plan in plans
    ):
        plan = by_id[plan_id]
        status = plan_rules.PlanStatus(plan.status)
        if not visit_cancel_rules.visit_cancel_allows(status):
            raise DomainError(
                ErrorCode.INVALID_TRANSITION,
                plan_rules.plan_transition_error(
                    status,
                    plan_rules.PlanStatus.CANCELLED,
                ),
            )
        cancelled += _cancel_plan(actor, plan, reason)
    return cancelled


def _void_expected_visits(
    actor: Actor,
    container_ids: list[int],
    reason: str,
) -> tuple[int, int]:
    """Lượt `EXPECTED` của chuyến (đã khóa), id tăng: còn lệnh chưa kết thúc (lệnh
    đang làm được giữ, hay lệnh ngoài kế hoạch) thì giữ nguyên, không thì `VOID` qua
    `containers.void_expected_visit` (nhật ký `CONTAINER_VISIT_VOID` kèm lý do). Trả
    (số lượt đã `VOID`, số lượt giữ)."""
    busy = _containers_with_open_orders(container_ids)
    voided = 0
    for container_id in sorted(container_ids):
        if container_id in busy:
            continue
        containers_services.void_expected_visit(actor, container_id, reason)
        voided += 1
    return voided, len(container_ids) - voided


def cancel_vessel_visit_core(
    actor: Actor,
    visit_id: int,
    version: int,
    reason: str | None,
) -> VesselVisitRow:
    """Hủy chuyến (hàm lõi; POST /api/vessel-visits/{id}/cancel). Bắt buộc lý do.

    1. Lý do qua `clean_reason` trước mọi khóa (thiếu: 422 `REASON_REQUIRED`).
    2. Đọc không khóa các lượt `EXPECTED` của chuyến.
    3. Khóa (`lock_vessel_visit_plans`): kế hoạch còn sống, lệnh của chúng, block và
       Container của lệnh sẽ hủy cùng các lượt ở bước 2; rồi dòng chuyến.
    4. Dưới khóa: không có chuyến: 404; đã hủy: 409 `INVALID_TRANSITION` "Chuyến … đã
       hủy." (kiểm trước `version` để lần gọi thứ hai luôn nhận câu này); `version`
       lệch: 409 `STALE_VERSION`; tập kế hoạch còn sống khác tập đã khóa, hay có lượt
       `EXPECTED` mới ngoài tập đã khóa: 409 `CONFLICT_RETRY`; còn giao dịch cổng mở có
       container chờ vào: 409 `INVALID_TRANSITION` kèm số giao dịch.
    5. Hủy mọi kế hoạch còn sống (cả `APPROVED`, chỉ trên đường này;
       `visit_cancel_allows`), kế hoạch thay thế trước, qua `_cancel_plan` (nhả claim,
       giữ lệnh `IN_PROGRESS`, nhật ký kế hoạch và từng lệnh kèm lý do).
    6. Lượt `EXPECTED` không còn lệnh mở thì `VOID` (nhật ký từng lượt); còn lệnh mở thì
       giữ.
    7. `catalog.mark_vessel_visit_cancelled_core`: `cancelled_at`, `version` + 1.
    8. Nhật ký `VESSEL_VISIT_CANCEL` kèm lý do và các số.
    Trả hàng D4 của chuyến (kèm `order_count`). Bị từ chối thì không ghi gì.
    """
    require_transaction()
    clean = common_services.clean_reason(reason)
    expected_before = containers_services.expected_visit_ids(visit_id)
    locked_plans = lock_vessel_visit_plans(
        visit_id,
        extra_container_ids=expected_before,
    )
    visit = catalog_services.lock_vessel_visit_row(visit_id)
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    code = visit_rules.visit_code(visit.data.vessel_name, visit.data.voyage_no)
    if visit.cancelled_at is not None:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            visit_cancel_rules.VISIT_CANCELLED.format(code=code),
        )
    if visit.version != version:
        raise DomainError(ErrorCode.STALE_VERSION)
    plans = _live_visit_plans(visit_id)
    expected = containers_services.expected_visit_ids(visit_id)
    if {plan.pk for plan in plans} != locked_plans or not set(expected) <= set(
        expected_before,
    ):
        raise DomainError(ErrorCode.CONFLICT_RETRY)
    if error := visit_cancel_rules.visit_cancel_error(
        code,
        cancelled=False,
        open_gate_count=_open_gate_count(visit_id, expected),
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, error)
    cancelled = _cancel_visit_plans(actor, plans, clean)
    voided, kept = _void_expected_visits(actor, expected, clean)
    at = clock.now()
    catalog_services.mark_vessel_visit_cancelled_core(visit, at)
    audit_services.record(
        actor,
        action=catalog_services.ACTION_VESSEL_VISIT_CANCEL,
        object_type=catalog_services.AUDIT_OBJECT_VESSEL_VISIT,
        object_id=visit.id,
        object_code=code,
        before={"cancelled_at": None},
        after=visit_cancel_rules.visit_cancel_audit(
            at=at,
            plan_count=len(plans),
            cancelled_count=cancelled,
            voided_count=voided,
            kept_container_count=kept,
        ),
        reason=clean,
    )
    return vessel_visit_row(actor, visit.id)


@entrypoint
def cancel_vessel_visit(
    actor: Actor,
    visit_id: int,
    version: int,
    reason: str | None,
) -> VesselVisitRow:
    """Vỏ `@entrypoint` của `cancel_vessel_visit_core`."""
    return cancel_vessel_visit_core(actor, visit_id, version, reason)


# ---------------------------------------------------------------------------
# Số lệnh theo trạng thái cho KPI của `reporting` (Epic 8; story 8.1). Chỉ đọc.
# ---------------------------------------------------------------------------


def count_orders_by_status(
    vessel_visit_id: int | None = None,
) -> dict[order_rules.OrderStatus, int]:
    """Số WorkOrder hiện có theo trạng thái (một câu GROUP BY); trạng thái không có
    lệnh thì không có khóa. Không đếm dòng của kế hoạch thay thế chưa duyệt, và dòng
    thay thế bị hủy khi chưa từng là lệnh thật (chưa giữ ô, chưa có RTG): mỗi lần tàu
    đổi lịch sinh một bộ dòng mới. `vessel_visit_id`: chỉ lệnh của các kế hoạch tàu thuộc chuyến đó
    (`vessel_plan__vessel_visit`)."""
    queryset = WorkOrder.objects.filter(_outside_open_replacements()).exclude(
        status=order_rules.OrderStatus.CANCELLED.value,
        replaces__isnull=False,
        target_version=0,
        rtg__isnull=True,
    )
    if vessel_visit_id is not None:
        queryset = queryset.filter(vessel_plan__vessel_visit_id=vessel_visit_id)
    rows = queryset.order_by().values_list("status").annotate(count=Count("pk"))
    return {order_rules.OrderStatus(status): count for status, count in rows}
