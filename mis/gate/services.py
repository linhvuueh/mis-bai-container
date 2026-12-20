"""Lớp services của `gate` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Giao dịch cổng (story 3.1 phần A):
- `create_transaction` (`@entrypoint`, lõi `create_transaction_core`): Khách hàng đăng
  ký một giao dịch cho doanh nghiệp của mình; kiểm hình thức, kiểm tự động, tạo hoặc
  dùng lại lượt container (hạ hàng), ghi GateTransaction PENDING và nhật ký.
- `list_transactions`, `get_transaction`: đọc, có phạm vi "(r)": Khách hàng chỉ thấy
  giao dịch của doanh nghiệp mình (lọc ở đây, không ở api hay frontend); nhân viên thấy
  mọi doanh nghiệp. Giao dịch của doanh nghiệp khác là 404, như id không tồn tại. Mỗi
  dòng mang điều kiện hiện tại của container (`containers.services.panel_facts`, đọc
  theo lô) và mã lượt xe. Người duyệt/từ chối (`decided_by`, story 3.2 phần D) chỉ
  trả cho nhân viên: với Khách hàng luôn None (không lộ tên nhân viên cảng). GATE lọc
  "của tôi" (`mine`) và xếp mới xử lý trước (`ordering=-decided_at`) cho màn "Đã xử lý".
- `get_truck_visit` (story 3.3): một lượt xe theo mã `LX-`, cùng phạm vi "(r)" (lọc qua
  `_scoped`), kèm giao dịch của lượt.

Duyệt, từ chối (story 3.2 phần A), GATE:
- `approve_transaction` (lõi `approve_transaction_core`): khóa dòng giao dịch, PENDING →
  APPROVED, cấp mã `GD-` (`common.codes`), tạo TruckVisit APPROVED mã `LX-`.
- `reject_transaction` (lõi `reject_transaction_core`): lý do bắt buộc
  (`common.rules.reason`); khóa dòng giao dịch rồi lượt container (thứ tự khóa toàn cục
  ở `common/locks.py`); lượt EXPECTED do giao dịch tạo mà không còn giao dịch mở khác
  thì VOID (`containers.services.set_stage`).
Không chặn duyệt theo điều kiện container (FR-04: GATE tự đánh giá).

Đổi dữ kiện container (story 3.4 phần A), GATE và Điều độ/Quản trị:
- `update_container_facts` (lõi `update_container_facts_core`, AD-4): điểm vào cho thao
  tác của người dùng đổi dữ kiện ảnh hưởng điều kiện xếp/giao hoặc HC (cờ hải quan, gỡ
  cảnh báo; sau này VGM, reefer, IMDG). Trình tự: khóa (block qua `operations`, rồi
  Container) → ghi `containers` → `operations.services.on_facts_changed` →
  `complete_pickup` (story 5.7: xe lấy hàng đang chờ ở làn vào cổng khi container vừa đủ
  điều kiện giao) → nhật ký. Lý do bắt buộc (`common.services.clean_reason`).
  Ngoại lệ: import container (`containers.services.import_arrival_visit` /
  `ensure_visit`) vẫn điền VGM, seal... vào lượt đang mở mà không qua điểm vào này;
  import cờ hải quan (story 3.5, `gate/imports.py`) thì gọi hàm lõi cho mỗi dòng, lý
  do tự sinh, `after.import_id` gắn nhật ký với lần import.

Làn cổng đang chọn (story 5.1 phần A), GATE:
- `select_lane`: chuẩn hóa mã, kiểm làn có trong `catalog`, ghi mã vào phiên Django
  (khóa `SESSION_LANE_KEY`). Không ghi CSDL nên không cần transaction, Idempotency-Key
  hay nhật ký: chọn lại cùng làn cho cùng kết quả. Nhiều GATE chọn được cùng một làn.
- `list_lanes`: mọi làn GATE chọn được (IN trước OUT, mỗi chiều theo số), đọc từ
  `catalog`.
- `current_lane`: làn đang chọn của phiên, đọc lại từ `catalog` (làn đã bị xóa thì
  None). `reporting.services.get_me` gọi cho vai trò GATE.
Đăng xuất xóa phiên nên xóa luôn làn đang chọn.

Ảnh gate (story 5.3 phần A). File nằm trong kho riêng `STORAGES["private"]` (volume
`private_files`, không URL công khai), chỉ ra ngoài qua `open_photo_file`. Ghi file
không chạy lại được nên luôn nằm ngoài transaction của `@entrypoint`; xóa file chỉ chạy
sau commit (`transaction.on_commit`):
- `read_photo_upload`: đọc file tải lên, quá `MIS_GATE_PHOTO_MAX_BYTES` thì 400
  `PHOTO_TOO_LARGE`; trả byte và sha256 (cho `request_hash` của Idempotency-Key).
- `upload_photo` (GATE): mã hóa lại ảnh (`gate/rules/photos.py`), ghi file, rồi gọi vỏ
  `create_photo` (lõi `create_photo_core`) kèm Idempotency-Key; lỗi hoặc gửi lại cùng
  key thì xóa file vừa ghi. Lượt phải `APPROVED` hoặc `GATED_IN`.
- `list_photos` (GATE, Điều độ/Quản trị): ảnh của một lượt, không ghi nhật ký.
- `open_photo_file` (lõi `open_photo_file_core`; GATE, Điều độ/Quản trị): nội dung
  JPEG; ghi nhật ký "xem đầy đủ" trừ khi người tải lên xem ảnh nháp của mình.
- `delete_photo` (lõi `delete_photo_core`, GATE): xóa ảnh chưa xác nhận.
- `purge_unconfirmed_photos` (hàm lõi): `worker-tasks` xóa ảnh chưa xác nhận quá
  `MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS` giờ (đăng ký qua `common.purges`).
Gắn ảnh chính thức lúc xác nhận gate-in thuộc story 5.4. Nhật ký chỉ có `photo_id`,
`truck_visit` (mã `LX-`), `source`: không biển số, tên tài xế hay đường dẫn file.

Gate-in xe hạ hàng (story 5.4 phần A; AD-24):
- `confirm_gate_in` (lõi `confirm_gate_in_core`, GATE): dưới `SET LOCAL lock_timeout`,
  kiểm làn IN, lượt `APPROVED` hạ hàng, số container và seal khớp, ảnh của lượt; gắn
  ảnh chính thức, tạo lệnh `YARD_IN` kèm job `GATE_ORDER` (qua `operations`), lượt
  `GATE_IN_PENDING`. Biển số, tên tài xế, seal nhập chỉ lưu trên TruckVisit.
- `complete_gate_in` (lõi `complete_gate_in_core`): applier `GATE_ORDER` của
  `worker-realtime` (đăng ký ở `GateConfig.ready()` qua
  `operations.register_gate_order_applier`); khóa lượt rồi gọi
  `operations.apply_job_outcome`: giữ được ô thì lượt `GATED_IN` + OperationEvent
  `GATE_IN`; không còn ô thì MIS hủy lệnh, lượt về `APPROVED`, mở LaneAttempt
  `NO_FEASIBLE_SLOT`.
- `give_up_gate_in` (lõi `give_up_gate_in_core`; retro Epic 5 A4): `Applier.give_up`
  `GATE_ORDER`, áp dụng lỗi quá `MIS_JOB_APPLY_MAX_ATTEMPTS` lần: job `APPLY_FAILED`,
  lượt còn chờ gate-in thì đi đường không còn ô như trên.
- `gate_in_status` (GATE, Điều độ/Quản trị): `stage` cho G2 hỏi lặp.

Lỗi ở làn cổng và "Xe đang chờ" (story 5.5 phần A; AD-24):
- `hold_at_lane` (lõi `hold_at_lane_core`, GATE): "Cho xe chờ" khi số container hoặc
  seal lệch hồ sơ: mở LaneAttempt `CONTAINER_MISMATCH`/`SEAL_MISMATCH` và Alert cùng
  loại trên container (qua `update_container_facts_core`, `OpenAlert`); lượt vẫn
  `APPROVED`.
- `confirm_gate_in` nhận `seal_override_reason`: chỉ seal lệch thì MIS mở rồi gỡ Alert
  `SEAL_MISMATCH` của lượt kèm lý do, rồi gate-in tiếp.
- `list_waiting_attempts` (GATE): LaneAttempt `OPEN` của làn đang chọn trong ca hiện
  tại; `dismiss_lane_attempt` (lõi `dismiss_lane_attempt_core`, GATE): bỏ khỏi danh
  sách (`DISMISSED`), không đụng Alert.
- `list_open_lane_attempts`: mọi LaneAttempt `OPEN`, `reporting` gộp vào "Cần xử lý" của
  D1.

Gate-in xe lấy hàng (story 5.7 phần A; AD-24, FR-06):
- `confirm_gate_in` với lượt `IMPORT_PICKUP`/`EMPTY_PICKUP`: chỉ biển số, tên tài xế,
  ảnh có tác dụng (xe vào rỗng). Khóa block rồi Container (qua `operations`), đọc điều
  kiện giao (`containers.services.container_eligibility`): đủ thì
  `operations.ensure_pickup_order` tạo và phát hành lệnh `YARD_OUT`, lượt `GATED_IN`;
  chưa đủ thì mở LaneAttempt `HELD`, lượt vẫn `APPROVED` (giữ làn vào, biển số, tên tài
  xế, ảnh đã gắn chính thức).
- `complete_pickup` (bước 4 của `update_container_facts_core`): container vừa đủ điều
  kiện giao thì các lượt có dòng `HELD` `OPEN` mở từ đầu ca hiện tại vào cổng như trên,
  tác nhân SYSTEM thay mặt người cập nhật dữ kiện. Dòng `HELD` của ca trước (xe có thể
  đã bỏ về) không được tự cho vào cổng; nó vẫn `OPEN` ở "Cần xử lý" của D1 tới khi GATE
  hoặc Điều độ/Quản trị bỏ, hoặc GATE xác nhận lại lượt (`_open_held` đóng dòng cũ, mở
  dòng mới).
- `list_waiting_attempts` có thêm dòng `HELD` vừa `RESOLVED` (10 phút gần nhất) kèm mã
  lệnh lấy ra.

Gate-out (story 5.8 phần A; AD-8, FR-07, FR-08):
- `gate_out_status` (GATE): dữ liệu G4 của lượt đã vào cổng (biển số lúc gate-in, seal
  của container, điều kiện giao, lệnh lấy ra, điều chặn theo UX-DR47). Chỉ đọc.
- `confirm_gate_out` (lõi `confirm_gate_out_core`, GATE): ở làn OUT, đối chiếu biển số
  (xe lấy hàng thêm số container, seal), ảnh mới; xe lấy hàng phải có lệnh lấy ra
  `DONE` và container đủ điều kiện giao (đọc sau khi khóa block rồi Container), rồi
  container `ON_TRUCK → DEPARTED` qua cổng và OperationEvent `GATE_OUT`; lượt
  `GATED_OUT` (`gated_out_at`, `lane_out`).
- `hold_at_gate_out` (lõi `hold_at_gate_out_core`, GATE): "Cho xe chờ" ở làn OUT, mở
  LaneAttempt `PICKUP_NOT_DONE` hoặc `HELD`; lượt vẫn `GATED_IN`.
- K3: `TransactionView.visit` và `TruckVisitView` mang giờ vào/ra cổng và block-bay xe
  cần tới (`operations.gate_order_slots`, đọc theo lô).

Lượt xe D6 và dữ liệu cá nhân (story 5.10 phần A; AD-10, AD-18, AD-21, NFR-17):
- `list_truck_visits_monitor` (Điều độ/Quản trị, Quản lý): danh sách lượt xe mọi doanh
  nghiệp, không biển số, tên tài xế hay ảnh; chỉ đọc.
- `get_truck_visit_monitor` (lõi `get_truck_visit_monitor_core`): chi tiết lượt xe;
  dữ liệu cá nhân theo vai trò (`gate/rules/personal_data.py`): Điều độ/Quản trị nhận
  đầy đủ và lần mở không phải poll ghi nhật ký `TRUCK_VISIT_VIEW_FULL`; Quản lý nhận
  biển số đã che, không tên tài xế, không ảnh. `get_truck_visit` (K3) không đổi.
- `purge_personal_data` (hàm lõi): `worker-tasks` xóa biển số, tên tài xế, seal nhập và
  ảnh của lượt quá `MIS_GATE_PERSONAL_DATA_RETENTION_DAYS` ngày (đăng ký qua
  `common.purges`).

Đóng lượt xe kẹt (retro Epic 5 A5), Điều độ/Quản trị trên D6:
- `close_truck_visit` (lõi `close_truck_visit_core`): lượt chưa ra cổng sang `CLOSED`
  kèm lý do, giao dịch sang `CLOSED` (rời tập "đang mở"); hủy lệnh cổng chưa bắt đầu
  (`operations.cancel_gate_order_on_close_core`), container hạ hàng `EXPECTED` do giao
  dịch tạo thì `VOID`, container lấy hàng đã lên xe thì rời cảng qua cổng, lần thử ở
  làn còn mở thì `DISMISSED`; nhật ký `TRUCK_VISIT_CLOSE`. G2, G4 báo lượt đã đóng
  (`gate_in.closed_problem`); `complete_pickup` chỉ nhận lượt `APPROVED` nên bỏ qua lượt
  đã đóng.

Hoàn tác "Xác nhận gate-in" (story 5.11 phần A), GATE ở G3:
- `undo_gate_in` (lõi `undo_gate_in_core`): người vừa xác nhận gate-in, trong
  `MIS_UNDO_WINDOW_SECONDS`, khi lệnh cổng chưa bắt đầu: hủy lệnh cổng
  (`operations.cancel_gate_order_on_undo_core`), OperationEvent `GATE_IN` bù (`cause =
  UNDO`, `reverses_id`), lượt `GATED_IN → APPROVED` như chưa từng vào cổng, nhật ký
  `GATE_IN_UNDO`.

Doanh nghiệp của tác nhân đọc qua `identity.services.company_id_of` (`Actor` không
mang doanh nghiệp). Lượt container chỉ tạo qua `containers.services.ensure_visit()`.
"""

from __future__ import annotations

import hashlib
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol
from typing import assert_never
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import IntegrityError
from django.db import connection
from django.db import transaction
from django.db.models import DateTimeField
from django.db.models import Exists
from django.db.models import ExpressionWrapper
from django.db.models import F
from django.db.models import Func
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Value
from django.db.models.functions import Coalesce

from mis.audit import services as audit_services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.catalog import services as catalog_services
from mis.catalog.rules import lane as lane_rules
from mis.catalog.rules.vessel_visit import visit_code
from mis.common import clock
from mis.common.actors import SYSTEM
from mis.common.actors import ActorKind
from mis.common.codes import CodePrefix
from mis.common.codes import next_code
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.reason import REASON as REASON_FIELD
from mis.common.services import clean_reason
from mis.common.services import shift_clock
from mis.common.tasks import owner_id
from mis.common.tasks import system_actor_for
from mis.containers import services as containers_services
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import HC_STILL_VIOLATED
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitPurpose
from mis.gate.models import OPEN_TRANSACTION_UNIQUE
from mis.gate.models import GatePhoto
from mis.gate.models import GateTransaction
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.plate_reader import PlateReaderUnavailable
from mis.gate.plate_reader import read_plates
from mis.gate.rules import facts as facts_rules
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.rules import gate_out as gate_out_rules
from mis.gate.rules import personal_data as personal_data_rules
from mis.gate.rules import photos as photo_rules
from mis.gate.rules import plates as plate_rules
from mis.gate.rules import transaction as rules
from mis.gate.rules.facts import OpenAlert
from mis.gate.rules.facts import ResolveAlert
from mis.gate.rules.facts import SetCustoms
from mis.gate.rules.gate_in import GateInStage
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.rules.gate_in import LaneAttemptStatus
from mis.gate.rules.gate_in import PickupOutcome
from mis.gate.rules.gate_in import PlacementSource
from mis.gate.rules.photos import PhotoSource
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionOrdering
from mis.gate.rules.transaction import TransactionStatus
from mis.gate.rules.transaction import TruckVisitStatus
from mis.identity import services as identity_services
from mis.operations import services as operations_services
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import TargetSource

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping
    from datetime import date
    from datetime import datetime
    from decimal import Decimal

    from django.contrib.sessions.backends.base import SessionBase
    from django.core.files.storage import Storage
    from django.db.models import OrderBy
    from django.db.models import QuerySet

    from mis.common.actors import Actor
    from mis.common.idempotency import Idempotency
    from mis.common.idempotency import Reply
    from mis.common.rules.slot import Slot
    from mis.containers.models import Container
    from mis.containers.rules.eligibility import HoldReason
    from mis.gate.rules.facts import FactChange
    from mis.gate.rules.gate_out import GateOutBlocker
    from mis.gate.rules.plates import PlateCheck
    from mis.gate.rules.plates import PlateCheckStatus

logger = logging.getLogger(__name__)

ACTION_GATE_TRANSACTION_CREATE = "GATE_TRANSACTION_CREATE"
ACTION_GATE_TRANSACTION_APPROVE = "GATE_TRANSACTION_APPROVE"
ACTION_GATE_TRANSACTION_REJECT = "GATE_TRANSACTION_REJECT"
AUDIT_OBJECT_GATE_TRANSACTION = "GateTransaction"
# SQLSTATE unique_violation của PostgreSQL.
UNIQUE_VIOLATION = "23505"
# Thứ tự của danh sách: mới nhất trước (mặc định), cũ nhất trước, hoặc mới xử lý trước
# (giao dịch chưa quyết đứng cuối); `id` để thứ tự không đổi giữa các trang (nhiều giao
# dịch có thể cùng thời điểm).
LIST_ORDER: dict[TransactionOrdering, tuple[str | OrderBy, ...]] = {
    TransactionOrdering.CREATED_AT_DESC: ("-created_at", "-id"),
    TransactionOrdering.CREATED_AT: ("created_at", "id"),
    TransactionOrdering.DECIDED_AT_DESC: (
        F("decided_at").desc(nulls_last=True),
        "-id",
    ),
}
OPEN_STATUS_VALUES = tuple(sorted(status.value for status in rules.OPEN_STATUSES))


@dataclass(frozen=True, slots=True)
class CompanyRef:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class VesselVisitRef:
    """Chuyến của giao dịch: id và nhãn `TÊN TÀU / SỐ CHUYẾN`."""

    id: int
    label: str


@dataclass(frozen=True, slots=True)
class UserRef:
    """Một tài khoản cho API: id và tên hiển thị (`identity.services.display_name`)."""

    id: int
    label: str


@dataclass(frozen=True, slots=True)
class ContainerCondition:
    """Điều kiện hiện tại của lượt container của giao dịch: cờ hải quan (story 3.4),
    "Bị giữ" kèm lý do, đúng như `containers.services.panel_facts` (không tự tính ở
    gate)."""

    customs_status: CustomsStatus
    held: bool
    held_reasons: tuple[HoldReason, ...]


@dataclass(frozen=True, slots=True)
class BlockBay:
    """Block-bay xe cần tới (K3, story 5.8 phần A): mã block và bay của ô."""

    block_code: str
    bay: int


@dataclass(frozen=True, slots=True)
class TransactionVisitView:
    """Lượt xe của giao dịch cho K3 (story 5.8 phần A; không biển số, tên tài xế):
    trạng thái, giờ vào/ra cổng, block-bay xe cần tới. `slot` chỉ có khi lượt
    `GATED_IN`: hạ hàng là ô đích của lệnh `YARD_IN`, lấy hàng là ô container đang nằm
    (đã nhấc lên xe thì None); trạng thái khác là None."""

    status: TruckVisitStatus
    gated_in_at: datetime | None
    gated_out_at: datetime | None
    slot: BlockBay | None


@dataclass(frozen=True, slots=True)
class TransactionView:
    """Một giao dịch cho API. Chuỗi trống của CSDL là None. `code` (mã `GD-`) và
    `truck_visit_code` (mã `LX-`) có khi đã duyệt, còn lại None. `decided_by` (người
    duyệt/từ chối) None khi chưa quyết, và luôn None với Khách hàng. `visit` (story 5.8
    phần A): lượt xe của giao dịch cho K3, None khi chưa có lượt."""

    id: int
    code: str | None
    kind: TransactionKind
    status: TransactionStatus
    company: CompanyRef
    container_number: str
    container_number_display: str
    cargo_kind: CargoKind
    vessel_visit: VesselVisitRef | None
    booking_no: str | None
    declaration_no: str | None
    document_no: str | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: Decimal | None
    seal_no: str | None
    line: str | None
    expected_date: date
    truck_visit_code: str | None
    reject_reason: str | None
    container_condition: ContainerCondition
    decided_at: datetime | None
    decided_by: UserRef | None
    created_at: datetime
    visit: TransactionVisitView | None


@dataclass(frozen=True, slots=True)
class LaneRef:
    """Một làn cổng cho API: mã và tên hiển thị ("Làn IN 3", tính từ mã)."""

    code: str
    label: str


def _lane_ref(code: str) -> LaneRef | None:
    """Làn theo mã đã lưu ("" là chưa có: None). Tên tính từ mã, không đọc `catalog`."""
    if not code:
        return None
    return LaneRef(code=code, label=lane_rules.lane_label(code))


@dataclass(frozen=True, slots=True)
class TruckVisitView:
    """Một lượt xe cho API (story 3.3): mã `LX-`, trạng thái, thời điểm tạo và giao
    dịch của lượt (cùng dạng với danh sách giao dịch, gồm điều kiện container). Story
    5.5 phần A thêm `gated_in_at` (giờ vào cổng) và `lane_in` (làn vào), None khi chưa
    có. Story 5.8 phần A thêm `gated_out_at` (giờ ra cổng), `lane_out` (làn ra) và
    `slot` (block-bay xe cần tới, như `TransactionVisitView.slot`)."""

    code: str
    status: TruckVisitStatus
    created_at: datetime
    transaction: TransactionView
    gated_in_at: datetime | None
    lane_in: LaneRef | None
    gated_out_at: datetime | None
    lane_out: LaneRef | None
    slot: BlockBay | None


@dataclass(frozen=True, slots=True)
class TransactionPage:
    items: list[TransactionView]
    # Tổng số giao dịch khớp lọc trong phạm vi của tác nhân (mọi trang).
    count: int


def _none_if_blank(value: str) -> str | None:
    return value or None


def _truck_visit(row: GateTransaction) -> TruckVisit | None:
    """Lượt xe của giao dịch (`truck_visit` đã nạp qua select_related), hoặc None."""
    try:
        return row.truck_visit
    except TruckVisit.DoesNotExist:
        return None


def _truck_visit_code(row: GateTransaction) -> str | None:
    """Mã lượt xe của giao dịch (`truck_visit` đã nạp qua select_related), hoặc None."""
    visit = _truck_visit(row)
    return None if visit is None else visit.code


def _visit_slots(rows: list[GateTransaction]) -> dict[int, Slot | None]:
    """Ô xe cần tới theo id lệnh cổng, cho các lượt `GATED_IN` của các giao dịch; đọc
    theo lô qua `operations.gate_order_slots` (số câu SQL không đổi theo số dòng; không
    có lượt `GATED_IN` thì không truy vấn)."""
    order_ids = [
        visit.gate_order_id
        for row in rows
        if (visit := _truck_visit(row)) is not None
        and visit.status == TruckVisitStatus.GATED_IN.value
        and visit.gate_order_id is not None
    ]
    return operations_services.gate_order_slots(order_ids)


def _block_bay(slot: Slot | None) -> BlockBay | None:
    return None if slot is None else BlockBay(block_code=slot.block_code, bay=slot.bay)


def _visit_view(
    row: GateTransaction,
    slots: Mapping[int, Slot | None],
) -> TransactionVisitView | None:
    """Lượt xe của giao dịch cho K3 (None khi chưa có lượt); `slot` chỉ khi `GATED_IN`
    (`slots` của `_visit_slots`)."""
    visit = _truck_visit(row)
    if visit is None:
        return None
    status = TruckVisitStatus(visit.status)
    slot = None
    if status is TruckVisitStatus.GATED_IN and visit.gate_order_id is not None:
        slot = _block_bay(slots.get(visit.gate_order_id))
    return TransactionVisitView(
        status=status,
        gated_in_at=visit.gated_in_at,
        gated_out_at=visit.gated_out_at,
        slot=slot,
    )


def _conditions(rows: list[GateTransaction]) -> dict[int, ContainerCondition]:
    """Điều kiện hiện tại của lượt container của các giao dịch, theo id lượt; đọc theo
    lô (`panel_facts`: hai câu SQL dù bao nhiêu dòng) với `MIS_MAX_VGM_KG`."""
    facts = containers_services.panel_facts(
        [row.container_id for row in rows],
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    return {
        container_id: ContainerCondition(
            customs_status=fact.customs_status,
            held=fact.held,
            held_reasons=fact.held_reasons,
        )
        for container_id, fact in facts.items()
    }


def _decider(row: GateTransaction) -> UserRef | None:
    """Người duyệt/từ chối (`decided_by` đã nạp qua select_related), hoặc None."""
    user = row.decided_by
    if user is None:
        return None
    return UserRef(id=user.pk, label=identity_services.display_name(user))


def _views(
    rows: list[GateTransaction],
    *,
    show_decider: bool,
) -> list[TransactionView]:
    """`show_decider` False (Khách hàng) thì `decided_by` luôn None."""
    conditions = _conditions(rows)
    slots = _visit_slots(rows)
    return [
        _view(
            row,
            conditions[row.container_id],
            _decider(row) if show_decider else None,
            _visit_view(row, slots),
        )
        for row in rows
    ]


def _view(
    row: GateTransaction,
    condition: ContainerCondition,
    decided_by: UserRef | None,
    visit_view: TransactionVisitView | None,
) -> TransactionView:
    """`row` đã nạp `company`, `container`, `vessel_visit`, `truck_visit`, và
    `decided_by` khi tác nhân là nhân viên (select_related)."""
    visit = row.vessel_visit
    return TransactionView(
        id=row.pk,
        code=row.code,
        kind=TransactionKind(row.kind),
        status=TransactionStatus(row.status),
        company=CompanyRef(id=row.company.pk, name=row.company.name),
        container_number=row.container.number,
        container_number_display=format_number_display(row.container.number),
        cargo_kind=CargoKind(row.cargo_kind),
        vessel_visit=(
            VesselVisitRef(
                id=visit.pk,
                label=visit_code(visit.vessel_name, visit.voyage_no),
            )
            if visit is not None
            else None
        ),
        booking_no=_none_if_blank(row.booking_no),
        declaration_no=_none_if_blank(row.declaration_no),
        document_no=_none_if_blank(row.document_no),
        vgm_kg=row.vgm_kg,
        imdg_class=_none_if_blank(row.imdg_class),
        set_temperature_c=row.set_temperature_c,
        seal_no=_none_if_blank(row.seal_no),
        line=_none_if_blank(row.line),
        expected_date=row.expected_date,
        truck_visit_code=_truck_visit_code(row),
        reject_reason=_none_if_blank(row.reject_reason),
        container_condition=condition,
        decided_at=row.decided_at,
        decided_by=decided_by,
        created_at=row.created_at,
        visit=visit_view,
    )


@dataclass(frozen=True, slots=True)
class _Scope:
    """Giao dịch tác nhân được thấy, và tác nhân có phải Khách hàng không."""

    queryset: QuerySet[GateTransaction]
    customer: bool


def _scoped(actor: Actor) -> _Scope:
    """Giao dịch tác nhân được thấy (phạm vi "(r)"): Khách hàng chỉ của doanh nghiệp
    mình, nhân viên thấy mọi doanh nghiệp. Ma trận quyền đã chặn vai trò không được
    đọc; CSDL giữ "Khách hàng khi và chỉ khi có doanh nghiệp", nên tác nhân có doanh
    nghiệp là Khách hàng (không được thấy người xử lý, nên không join `decided_by`)."""
    queryset = GateTransaction.objects.select_related(
        "company",
        "container",
        "vessel_visit",
        "truck_visit",
    )
    company_id = identity_services.company_id_of(actor.id)
    if company_id is not None:
        queryset = queryset.filter(company_id=company_id)
    else:
        queryset = queryset.select_related("decided_by")
    return _Scope(queryset=queryset, customer=company_id is not None)


def list_transactions(  # noqa: PLR0913 (bộ lọc của danh sách, gọi bằng tên)
    actor: Actor,
    *,
    statuses: Iterable[TransactionStatus] = (),
    ordering: TransactionOrdering = TransactionOrdering.CREATED_AT_DESC,
    mine: bool = False,
    limit: int,
    offset: int = 0,
) -> TransactionPage:
    """Một trang giao dịch trong phạm vi của tác nhân, mới nhất trước (`created_at`
    rồi `id` giảm), cũ nhất trước (`ordering=created_at`, hàng chờ G1) hoặc mới xử lý
    trước (`ordering=-decided_at`, chưa quyết đứng cuối, rồi `id` giảm); `statuses`
    rỗng thì không lọc trạng thái; `mine` thì chỉ giao dịch do chính tác nhân duyệt
    hoặc từ chối. Bốn câu SQL dù bao nhiêu dòng (đếm, trang kèm người xử lý qua join,
    hai câu điều kiện container) cộng một câu đọc doanh nghiệp của tác nhân. Chỉ đọc.

    `limit` (>= 1) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng là lỗi
    lập trình.
    """
    if limit < 1 or offset < 0:
        msg = f"limit phải >= 1 và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    scope = _scoped(actor)
    queryset = scope.queryset
    wanted = sorted({TransactionStatus(status).value for status in statuses})
    if wanted:
        queryset = queryset.filter(status__in=wanted)
    if mine:
        # Tác nhân SYSTEM (id None) không quyết giao dịch nào.
        queryset = (
            queryset.filter(decided_by_id=actor.id)
            if actor.id is not None
            else queryset.none()
        )
    order = LIST_ORDER[TransactionOrdering(ordering)]
    rows = list(queryset.order_by(*order)[offset : offset + limit])
    return TransactionPage(
        items=_views(rows, show_decider=not scope.customer),
        count=queryset.count(),
    )


def count_transactions() -> int:
    """Số giao dịch cổng (mọi doanh nghiệp, mọi trạng thái). Chỉ đọc; `seed_demo` dùng
    để biết CSDL đã có giao dịch chưa."""
    return GateTransaction.objects.count()


def count_open_visit_transactions(visit_id: int, container_ids: Iterable[int]) -> int:
    """Số giao dịch cổng đang mở (`PENDING`, `APPROVED`) gắn chuyến `visit_id` mà lượt
    container nằm trong `container_ids` (bên gọi truyền các lượt `EXPECTED` của chuyến).
    Hủy chuyến (story 6.6, `operations`) dùng để chặn khi xe còn có thể tới cổng với
    lượt sắp bị hủy; đăng ký qua `operations.register_open_gate_counter` ở
    `gate.apps.ready()` (`operations` không import `gate`). Không có lượt nào thì không
    truy vấn. Chỉ đọc."""
    ids = sorted(set(container_ids))
    if not ids:
        return 0
    return GateTransaction.objects.filter(
        vessel_visit_id=visit_id,
        container_id__in=ids,
        status__in=OPEN_STATUS_VALUES,
    ).count()


@dataclass(frozen=True, slots=True)
class TruckTurn:
    """Một lượt xe đã ra cổng, cho KPI thời gian xe trong cảng (story 8.1): giờ vào,
    giờ ra cổng, lượt container của giao dịch. Không có biển số hay tên tài xế."""

    gated_in_at: datetime
    gated_out_at: datetime
    container_id: int


def gated_out_truck_visits(
    start: datetime,
    end: datetime,
    *,
    container_ids: Iterable[int] | None = None,
) -> list[TruckTurn]:
    """Lượt xe `GATED_OUT` có `start <= gated_out_at < end`, theo giờ ra cổng rồi id.
    `container_ids`: chỉ lượt xe mà giao dịch gắn các lượt container này (None là mọi
    lượt; rỗng thì không truy vấn). Một câu SQL. Chỉ đọc."""
    ids = None if container_ids is None else sorted(set(container_ids))
    if ids == []:
        return []
    queryset = TruckVisit.objects.filter(
        status=TruckVisitStatus.GATED_OUT.value,
        gated_out_at__gte=start,
        gated_out_at__lt=end,
    )
    if ids is not None:
        queryset = queryset.filter(transaction__container_id__in=ids)
    rows = queryset.order_by("gated_out_at", "id").values_list(
        "gated_in_at",
        "gated_out_at",
        "transaction__container_id",
    )
    return [
        TruckTurn(gated_in_at=gated_in, gated_out_at=gated_out, container_id=container)
        for gated_in, gated_out, container in rows
        # Lượt GATED_OUT luôn có cả hai giờ (CheckConstraint); vế này chỉ cho mypy.
        if gated_in is not None and gated_out is not None
    ]


def get_transaction(actor: Actor, transaction_id: int) -> TransactionView:
    """Một giao dịch trong phạm vi của tác nhân; không có, hoặc của doanh nghiệp khác
    (Khách hàng), là 404 `NOT_FOUND` như nhau. Chỉ đọc."""
    scope = _scoped(actor)
    row = scope.queryset.filter(pk=transaction_id).first()
    if row is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _views([row], show_decider=not scope.customer)[0]


def get_truck_visit(actor: Actor, code: str) -> TruckVisitView:
    """Một lượt xe theo mã `LX-` (story 3.3), trong phạm vi "(r)" của tác nhân (lọc
    qua `_scoped`, như `get_transaction`). Mã bỏ khoảng trắng đầu/cuối, không phân biệt
    hoa thường. Không có lượt, hoặc lượt của doanh nghiệp khác (Khách hàng), là 404
    `NOT_FOUND` như nhau. Chỉ đọc."""
    return _scoped_truck_visit(actor, code)[0]


def _scoped_truck_visit(actor: Actor, code: str) -> tuple[TruckVisitView, TruckVisit]:
    """Lượt xe theo mã `LX-` trong phạm vi "(r)" của tác nhân (404 như
    `get_truck_visit`): view cho API và dòng TruckVisit đã nạp (không khóa)."""
    wanted = rules.normalize_truck_visit_code(code)
    scope = _scoped(actor)
    row = scope.queryset.filter(truck_visit__code=wanted).first()
    if row is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    visit = row.truck_visit
    transaction_view = _views([row], show_decider=not scope.customer)[0]
    view = TruckVisitView(
        code=visit.code,
        status=TruckVisitStatus(visit.status),
        created_at=visit.created_at,
        transaction=transaction_view,
        gated_in_at=visit.gated_in_at,
        lane_in=_lane_ref(visit.lane_in),
        gated_out_at=visit.gated_out_at,
        lane_out=_lane_ref(visit.lane_out),
        slot=None if transaction_view.visit is None else transaction_view.visit.slot,
    )
    return view, visit


# ---------------------------------------------------------------------------
# Đăng ký giao dịch.
# ---------------------------------------------------------------------------


def _automatic_problem(message: str) -> DomainError:
    """Kiểm tự động không đạt: 422 chỉ có `message` (K2 đặt ở đầu form)."""
    return DomainError(ErrorCode.VALIDATION_ERROR, message)


def _check_export_visit(data: rules.TransactionData, now: datetime) -> None:
    """Hạ hàng xuất: chuyến tồn tại, chưa hủy (story 6.6), còn trước cut-off, ngày dự
    kiến không sau ngày cut-off. Đọc chuyến, không khóa."""
    assert data.vessel_visit_id is not None  # Luật bắt buộc với hạ hàng xuất.
    try:
        visit = catalog_services.get_vessel_visit(data.vessel_visit_id)
    except DomainError as error:
        if error.code != ErrorCode.NOT_FOUND:
            raise
        raise _automatic_problem(rules.VESSEL_VISIT_NOT_FOUND) from None
    label = visit_code(visit.vessel_name, visit.voyage_no)
    if visit.cancelled_at is not None:
        raise _automatic_problem(rules.VESSEL_VISIT_CANCELLED.format(code=label))
    if (problem := rules.cutoff_problem(label, visit.cutoff, now)) is not None:
        raise _automatic_problem(problem)
    if errors := rules.expected_after_cutoff(data.expected_date, visit.cutoff):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)


def _drop_visit(data: rules.TransactionData) -> tuple[int, CargoKind, bool]:
    """Hạ hàng: lượt EXPECTED dùng lại hoặc vừa tạo (`ensure_visit`, khóa dòng). Trả
    (id lượt, loại hàng đã khai, có vừa tạo lượt không). `VISIT_CONFLICT` (409) đi qua
    nguyên mã và câu."""
    result = containers_services.ensure_visit(
        purpose=VisitPurpose.ARRIVAL,
        data=data.visit_data(),
    )
    assert data.cargo_kind is not None  # Luật bắt buộc với hạ hàng.
    return result.container.pk, data.cargo_kind, result.created


def _pickup_visit(data: rules.TransactionData) -> tuple[int, CargoKind, bool]:
    """Lấy hàng: lượt đang mở của số container, khóa `FOR UPDATE`, phải IN_YARD đúng
    hướng; không đạt thì 422 chỉ có `message`. Loại hàng chép từ lượt."""
    visit = containers_services.lock_open_visit(data.number)
    problem = rules.pickup_problem(
        data.kind,
        data.number,
        visit.stage if visit is not None else None,
        visit.direction if visit is not None else None,
    )
    if problem is not None:
        raise _automatic_problem(problem)
    assert visit is not None  # Không có lượt mở thì đã báo lỗi.
    return visit.id, visit.attributes.kind, False


def _refuse_open_transaction(container_id: int, kind: TransactionKind) -> None:
    """Lượt (đã khóa) đã có giao dịch cùng loại PENDING hoặc APPROVED, của bất kỳ doanh
    nghiệp nào: 409 `TRANSACTION_OPEN` (câu không nêu doanh nghiệp)."""
    open_transactions = GateTransaction.objects.filter(
        container_id=container_id,
        kind=kind.value,
        status__in=OPEN_STATUS_VALUES,
    )
    if open_transactions.exists():
        raise DomainError(ErrorCode.TRANSACTION_OPEN)


def _violates_open_unique(error: IntegrityError) -> bool:
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == OPEN_TRANSACTION_UNIQUE


def _insert(  # noqa: PLR0913 (các phần của một giao dịch, gọi bằng tên)
    data: rules.TransactionData,
    *,
    company_id: int,
    created_by_id: int,
    container_id: int,
    cargo_kind: CargoKind,
    visit_created: bool,
) -> GateTransaction:
    """Ghi GateTransaction PENDING trong một savepoint; chạm unique một phần (giao dịch
    cùng loại vừa ghi đồng thời trên cùng lượt) thì 409 `TRANSACTION_OPEN`, không
    500."""
    try:
        with transaction.atomic():
            return GateTransaction.objects.create(
                company_id=company_id,
                container_id=container_id,
                vessel_visit_id=data.vessel_visit_id,
                created_by_id=created_by_id,
                kind=data.kind.value,
                status=TransactionStatus.PENDING.value,
                booking_no=data.booking_no or "",
                declaration_no=data.declaration_no or "",
                document_no=data.document_no or "",
                cargo_kind=cargo_kind.value,
                vgm_kg=data.vgm_kg,
                imdg_class=data.imdg_class or "",
                set_temperature_c=data.set_temperature_c,
                seal_no=data.seal_no or "",
                line=data.line or "",
                expected_date=data.expected_date,
                visit_created=visit_created,
            )
    except IntegrityError as error:
        if not _violates_open_unique(error):
            raise
        raise DomainError(ErrorCode.TRANSACTION_OPEN) from error


def create_transaction_core(
    actor: Actor,
    new: rules.NewTransaction,
) -> TransactionView:
    """Đăng ký một giao dịch cho doanh nghiệp của tác nhân (FR-04, FR-05): PENDING.

    Thứ tự:
    1. tác nhân không có doanh nghiệp (không phải Khách hàng) thì 403
       `PERMISSION_DENIED` (ma trận quyền đã chặn trước; đây là chốt chặn cuối);
    2. kiểm hình thức (`rules.check_new_transaction`, hôm nay theo giờ Việt Nam của máy
       chủ): sai thì 422 `VALIDATION_ERROR` kèm `fields`;
    3. kiểm tự động: hạ hàng xuất thì chuyến tồn tại và còn trước cut-off (sai: 422 chỉ
       `message`), ngày dự kiến không sau ngày cut-off (sai: 422 ở `expected_date`);
    4. lượt container (khóa dòng `FOR UPDATE`): hạ hàng qua `ensure_visit(ARRIVAL)`
       (409 `VISIT_CONFLICT` đi qua nguyên vẹn); lấy hàng thì lượt mở phải IN_YARD đúng
       hướng (sai: 422 chỉ `message`);
    5. lượt đã có giao dịch cùng loại PENDING/APPROVED (sau khi khóa lượt) thì 409
       `TRANSACTION_OPEN`; unique một phần của CSDL là chốt chặn cuối;
    6. ghi giao dịch và nhật ký `GATE_TRANSACTION_CREATE`.

    Bị từ chối thì không ghi gì: lượt EXPECTED vừa tạo rollback cùng transaction.
    """
    require_transaction()
    company_id = identity_services.company_id_of(actor.id)
    if company_id is None or actor.id is None:
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    now = clock.now()
    data, errors = rules.check_new_transaction(
        new,
        today=rules.vietnam_date(now),
        max_days_ahead=settings.MIS_TRANSACTION_MAX_DAYS_AHEAD,
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if data.kind == TransactionKind.EXPORT_DROP:
        _check_export_visit(data, now)
    if data.kind in rules.DROP_KINDS:
        container_id, cargo_kind, visit_created = _drop_visit(data)
    else:
        container_id, cargo_kind, visit_created = _pickup_visit(data)
    _refuse_open_transaction(container_id, data.kind)
    row = _insert(
        data,
        company_id=company_id,
        created_by_id=actor.id,
        container_id=container_id,
        cargo_kind=cargo_kind,
        visit_created=visit_created,
    )
    audit_services.record(
        actor,
        action=ACTION_GATE_TRANSACTION_CREATE,
        object_type=AUDIT_OBJECT_GATE_TRANSACTION,
        object_id=row.pk,
        object_code=data.number,
        after=rules.creation_audit(
            data,
            company_id=company_id,
            container_id=container_id,
            cargo_kind=cargo_kind,
            visit_created=visit_created,
        ),
    )
    return get_transaction(actor, row.pk)


@entrypoint
def create_transaction(
    actor: Actor,
    new: rules.NewTransaction,
) -> TransactionView:
    """Vỏ `@entrypoint` của `create_transaction_core` (POST /api/gate-transactions)."""
    return create_transaction_core(actor, new)


# ---------------------------------------------------------------------------
# Duyệt, từ chối (FR-04; story 3.2). Lớp api gọi vỏ kèm `Idempotency-Key`
# (`vỏ.idempotent(...)`, AD-26): gửi lại cùng key thì nhận lại phản hồi cũ, không cấp
# mã mới.
# ---------------------------------------------------------------------------


def _lock_pending_row(transaction_id: int) -> GateTransaction:
    """Khóa dòng giao dịch `FOR UPDATE` (bước đầu của thứ tự khóa toàn cục, trước lượt
    container) rồi mới kiểm trạng thái: không có thì 404 `NOT_FOUND`; không còn PENDING
    thì 409 `INVALID_TRANSITION`. Hai GATE duyệt/từ chối cùng lúc: người sau chờ khóa,
    đọc lại trạng thái đã đổi và nhận 409."""
    row = GateTransaction.objects.select_for_update().filter(pk=transaction_id).first()
    if row is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if not rules.can_decide(TransactionStatus(row.status)):
        raise DomainError(ErrorCode.INVALID_TRANSITION)
    return row


def _record_decision(  # noqa: PLR0913 (các phần của một bản ghi nhật ký, gọi bằng tên)
    actor: Actor,
    row: GateTransaction,
    *,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    reason: str = "",
) -> None:
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_GATE_TRANSACTION,
        object_id=row.pk,
        object_code=row.container.number,
        before=before,
        after=after,
        reason=reason,
    )


def approve_transaction_core(actor: Actor, transaction_id: int) -> TransactionView:
    """GATE duyệt giao dịch (FR-04): PENDING → APPROVED.

    1. Khóa dòng giao dịch; không có thì 404, không còn PENDING thì 409
       `INVALID_TRANSITION` (không ghi gì).
    2. Cấp mã giao dịch `GD-` (`common.codes.next_code`), ghi thời điểm và người duyệt.
    3. Tạo TruckVisit APPROVED mã `LX-`.
    4. Ghi `GATE_TRANSACTION_APPROVE` có cả hai mã.

    Container đang "Bị giữ" vẫn duyệt được: GATE tự đánh giá, không chạy lại kiểm tự
    động.
    """
    require_transaction()
    row = _lock_pending_row(transaction_id)
    now = clock.now()
    code = next_code(CodePrefix.GD)
    truck_visit_code = next_code(CodePrefix.LX)
    row.status = TransactionStatus.APPROVED.value
    row.code = code
    row.decided_at = now
    row.decided_by_id = actor.id
    row.updated_at = now
    row.save(update_fields=["status", "code", "decided_at", "decided_by", "updated_at"])
    TruckVisit.objects.create(
        code=truck_visit_code,
        transaction=row,
        status=TruckVisitStatus.APPROVED.value,
    )
    before, after = rules.approval_audit(code=code, truck_visit_code=truck_visit_code)
    _record_decision(
        actor,
        row,
        action=ACTION_GATE_TRANSACTION_APPROVE,
        before=before,
        after=after,
    )
    return get_transaction(actor, row.pk)


@entrypoint
def approve_transaction(actor: Actor, transaction_id: int) -> TransactionView:
    """Vỏ `@entrypoint` của `approve_transaction_core`
    (POST /api/gate-transactions/{id}/approve)."""
    return approve_transaction_core(actor, transaction_id)


def _void_created_visit(row: GateTransaction) -> bool:
    """Từ chối giao dịch hay đóng lượt xe: lượt container do giao dịch này tạo
    (`visit_created`) mà còn EXPECTED, không còn giao dịch mở nào khác và không còn lệnh
    chưa kết thúc (vd. container cũng nằm trong danh sách dỡ tàu) thì chuyển sang VOID
    (`containers.services.set_stage`); bên gọi đã hủy lệnh cổng của chính giao dịch.
    Khóa lượt sau dòng giao dịch (thứ tự khóa toàn cục). Trả lượt có bị VOID không."""
    if not row.visit_created:
        return False
    visit = containers_services.lock_container(row.container_id)
    others = (
        GateTransaction.objects.filter(
            container_id=row.container_id,
            status__in=OPEN_STATUS_VALUES,
        )
        .exclude(pk=row.pk)
        .exists()
    )
    if not rules.voids_visit(
        visit_created=row.visit_created,
        visit_stage=Stage(visit.stage),
        other_open_transactions=others,
        open_orders=operations_services.has_open_orders(row.container_id),
    ):
        return False
    containers_services.set_stage(row.container_id, Stage.VOID)
    return True


def reject_transaction_core(
    actor: Actor,
    transaction_id: int,
    reason: str | None,
) -> TransactionView:
    """GATE từ chối giao dịch kèm lý do (FR-04): PENDING → REJECTED.

    Thứ tự từ chối (không ghi gì): lý do thiếu hay rỗng thì 422 `REASON_REQUIRED`, lý
    do sai thì 422 `VALIDATION_ERROR` ở `reason` (kiểm trước khi khóa); không có giao
    dịch thì 404; không còn PENDING thì 409 `INVALID_TRANSITION`.

    Lượt EXPECTED do giao dịch tạo (không còn giao dịch mở khác hay lệnh chưa kết thúc)
    chuyển sang VOID;
    lượt dùng lại hay lượt đang trong bãi giữ nguyên. Ghi `GATE_TRANSACTION_REJECT` với
    lý do.
    """
    require_transaction()
    reason = clean_reason(reason)
    row = _lock_pending_row(transaction_id)
    voided = _void_created_visit(row)
    now = clock.now()
    row.status = TransactionStatus.REJECTED.value
    row.reject_reason = reason
    row.decided_at = now
    row.decided_by_id = actor.id
    row.updated_at = now
    row.save(
        update_fields=[
            "status",
            "reject_reason",
            "decided_at",
            "decided_by",
            "updated_at",
        ],
    )
    before, after = rules.rejection_audit(
        container_id=row.container_id,
        visit_voided=voided,
    )
    _record_decision(
        actor,
        row,
        action=ACTION_GATE_TRANSACTION_REJECT,
        before=before,
        after=after,
        reason=reason,
    )
    return get_transaction(actor, row.pk)


@entrypoint
def reject_transaction(
    actor: Actor,
    transaction_id: int,
    reason: str | None,
) -> TransactionView:
    """Vỏ `@entrypoint` của `reject_transaction_core`
    (POST /api/gate-transactions/{id}/reject)."""
    return reject_transaction_core(actor, transaction_id, reason)


# ---------------------------------------------------------------------------
# Đổi dữ kiện container: cờ hải quan, gỡ cảnh báo (AD-4, FR-05, FR-06; story 3.4
# phần A). `update_container_facts` là điểm vào cho thao tác của người dùng đổi dữ
# kiện ảnh hưởng điều kiện xếp/giao hoặc HC (ngoại lệ: import container, xem docstring
# module); lớp api gọi vỏ kèm `Idempotency-Key`.
# ---------------------------------------------------------------------------

ACTION_CONTAINER_CUSTOMS_UPDATE = "CONTAINER_CUSTOMS_UPDATE"
ACTION_ALERT_RESOLVE = "ALERT_RESOLVE"
ACTION_ALERT_OPEN = "ALERT_OPEN"


@dataclass(frozen=True, slots=True)
class ContainerFactsView:
    """Cờ hải quan, điều kiện ("Bị giữ" kèm lý do) và cảnh báo đang mở của một lượt,
    đúng như `containers.services.panel_facts` (không tự tính ở gate)."""

    container_id: int
    number: str
    number_display: str
    customs_status: CustomsStatus
    held: bool
    held_reasons: tuple[HoldReason, ...]
    open_alerts: tuple[containers_services.OpenAlert, ...]


@dataclass(frozen=True, slots=True)
class _Written:
    """Một thay đổi đã ghi vào `containers`: tên nhật ký, `before`, `after`."""

    action: str
    before: dict[str, Any] | None
    after: dict[str, Any]


def container_facts(container_id: int) -> ContainerFactsView:
    """Dữ kiện của lượt cho phản hồi khi không có gì đổi (hai câu SQL, `panel_facts`
    với `MIS_MAX_VGM_KG`). Lượt không tồn tại: 404 `NOT_FOUND`. Chỉ đọc."""
    fact = containers_services.panel_facts(
        [container_id],
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    ).get(container_id)
    if fact is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _facts_view(fact)


def _facts_view(fact: containers_services.PanelFacts) -> ContainerFactsView:
    return ContainerFactsView(
        container_id=fact.id,
        number=fact.number,
        number_display=fact.number_display,
        customs_status=fact.customs_status,
        held=fact.held,
        held_reasons=fact.held_reasons,
        open_alerts=fact.open_alerts,
    )


def complete_pickup(actor: Actor, container_id: int) -> None:
    """Bước 4 của `update_container_facts` (hàm lõi), sau
    `operations.services.on_facts_changed`, cùng transaction (story 5.7 phần A).

    Container vừa đủ điều kiện giao mà có xe lấy hàng đang chờ ở làn (lượt `APPROVED`
    có LaneAttempt `HELD` `OPEN` mở từ đầu ca hiện tại, cùng mốc với "Xe đang chờ"
    `list_waiting_attempts`; dòng `DISMISSED` và dòng của ca trước không tính: xe có
    thể đã bỏ về) thì cho các xe đó vào cổng. Tác nhân ghi là SYSTEM thay mặt người
    cập nhật dữ kiện (`actor` USER: chính người đó; SYSTEM: giữ `on_behalf_of`, vd.
    import G6 chạy thay mặt người commit).

    - Container chưa đủ điều kiện giao: không làm gì.
    - Lượt khóa bằng `FOR UPDATE SKIP LOCKED` (đang giữ khóa block và Container, khóa
      chờ lượt sẽ trái thứ tự ở `common/locks.py`): lượt đang bị thao tác khác khóa (xác
      nhận lại, tải ảnh, bỏ khỏi danh sách...) thì bị bỏ qua và vẫn `HELD`. Nếu thao tác
      đó là xác nhận gate-in thì nó tự đọc lại điều kiện sau khi lấy khóa Container;
      còn lại xe chờ tới khi GATE xác nhận lại (lần đó đánh giá lại điều kiện).
    - Mỗi lượt trong một savepoint: `operations.ensure_pickup_order` → `GATED_IN`
      (`_pickup_gated_in`) → nhật ký `GATE_IN_COMPLETE`. `DomainError` (vd. container có
      lệnh khác đang hoạt động) thì rollback savepoint, lượt vẫn `HELD`; bản cập nhật
      dữ kiện vẫn commit.
    Gọi lại khi không còn lượt `HELD` thì không ghi gì.
    """
    require_transaction()
    container = containers_services.lock_container(container_id)
    if not containers_services.container_eligibility(container).deliver_ok:
        return
    since = gate_in_rules.waiting_since(clock.now(), shift_clock())
    held = LaneAttempt.objects.filter(
        kind=LaneAttemptKind.HELD.value,
        status=LaneAttemptStatus.OPEN.value,
        created_at__gte=since,
        truck_visit__transaction__container_id=container_id,
    ).values("truck_visit_id")
    visits = list(
        TruckVisit.objects.select_for_update(skip_locked=True)
        .filter(pk__in=held, status=TruckVisitStatus.APPROVED.value)
        .order_by("pk"),
    )
    if not visits:
        return
    system = system_actor_for(owner_id(actor))
    for visit in visits:
        # Đọc lại trong khóa: lần xác nhận vừa commit có thể đã cho lượt vào cổng.
        current_held = _open_attempts(visit).filter(
            kind=LaneAttemptKind.HELD.value,
            created_at__gte=since,
        )
        if not current_held.exists():
            continue
        try:
            with transaction.atomic():
                order = operations_services.ensure_pickup_order(system, container_id)
                _pickup_gated_in(system, visit, container_id, order)
                audit_services.record(
                    system,
                    action=ACTION_GATE_IN_COMPLETE,
                    object_type=AUDIT_OBJECT_TRUCK_VISIT,
                    object_id=visit.pk,
                    object_code=visit.code,
                    before={"status": TruckVisitStatus.APPROVED.value},
                    after={
                        "status": TruckVisitStatus.GATED_IN.value,
                        "order_id": order.order_id,
                        "container_id": container_id,
                        "outcome": PickupOutcome.GATED_IN.value,
                    },
                )
        except DomainError as error:
            logger.info(
                "Lượt %s vẫn chờ ở làn: không tạo được lệnh lấy ra (%s).",
                visit.code,
                error.code,
            )


def _set_customs(container: Container, change: SetCustoms) -> _Written | None:
    """Đổi cờ hải quan của lượt đã khóa; lượt không còn mở thì 409
    `INVALID_TRANSITION`; cờ không đổi thì None (không ghi gì). Đổi qua import
    (`change.import_id`) thì `after` của nhật ký có `import_id`."""
    status = CustomsStatus(change.status)
    problem = facts_rules.customs_problem(container.number, Stage(container.stage))
    if problem is not None:
        raise DomainError(ErrorCode.INVALID_TRANSITION, problem)
    current = CustomsStatus(container.customs_status)
    if current == status:
        return None
    containers_services.set_customs_status(container.pk, status)
    before, after = facts_rules.customs_audit(
        current,
        status,
        import_id=change.import_id,
    )
    return _Written(
        action=ACTION_CONTAINER_CUSTOMS_UPDATE,
        before=before,
        after=after,
    )


def _resolve_alert(
    actor: Actor,
    container_id: int,
    alert_id: int,
    reason: str,
) -> _Written:
    """Gỡ cảnh báo của lượt (`containers.services.lock_open_alert`, `resolve_alert`):
    404 khi không thuộc lượt, 409 `INVALID_TRANSITION` khi không còn OPEN. Alert
    HC_VIOLATION mà claim `OCCUPIED` của container vẫn vi phạm HC
    (`operations.services.hc_still_violated`) thì 409 `INVALID_TRANSITION` và không đổi
    gì: hệ thống tự gỡ khi vi phạm hết. Không xét giai đoạn của lượt."""
    alert = containers_services.lock_open_alert(alert_id, container_id)
    kind = AlertKind(alert.kind)
    if kind == AlertKind.HC_VIOLATION and operations_services.hc_still_violated(
        container_id,
    ):
        raise DomainError(ErrorCode.INVALID_TRANSITION, HC_STILL_VIOLATED)
    containers_services.resolve_alert(
        alert_id,
        container_id,
        by=actor.id,
        reason=reason,
    )
    return _Written(
        action=ACTION_ALERT_RESOLVE,
        before=None,
        after=facts_rules.alert_resolve_audit(alert.pk, kind, alert.detail),
    )


def _open_alert(container_id: int, change: OpenAlert) -> _Written | None:
    """MIS mở một Alert cho lượt đã khóa (`containers.services.open_alert`); đã có
    Alert OPEN cùng loại và cùng `data` thì None (không ghi gì)."""
    kind = AlertKind(change.kind)
    alert = containers_services.open_alert(
        container_id,
        kind,
        detail=change.detail,
        data=change.data,
    )
    if alert is None:
        return None
    return _Written(
        action=ACTION_ALERT_OPEN,
        before=None,
        after=facts_rules.alert_open_audit(alert.pk, kind, alert.detail),
    )


def update_container_facts_core(
    actor: Actor,
    container_id: int,
    change: FactChange,
    *,
    reason: str | None,
) -> ContainerFactsView:
    """Đổi một dữ kiện của lượt container (AD-4): điểm vào cho thao tác của người dùng
    đổi dữ kiện ảnh hưởng điều kiện xếp/giao hoặc HC (ngoại lệ: import container, xem
    docstring module). `change` là `SetCustoms`, `ResolveAlert` hoặc `OpenAlert`; Epic
    sau thêm loại (VGM, reefer, IMDG) mà không đổi chữ ký.

    Trình tự, trong transaction của vỏ:
    0. lý do bắt buộc (`common.services.clean_reason`), kiểm trước khi khóa: thiếu hay
       rỗng thì 422 `REASON_REQUIRED`, sai thì 422 `VALIDATION_ERROR` ở `reason`.
       Riêng `OpenAlert` (MIS tự mở, story 5.5 phần A) không cần lý do: `reason` bị bỏ
       qua, nhật ký không có lý do;
    1. khóa block của claim `OCCUPIED` (nếu có) qua `operations`, rồi dòng Container
       (thứ tự khóa ở `common/locks.py`); lượt không có: 404;
    2. ghi `containers`:
       - `SetCustoms`: lượt không còn EXPECTED/IN_YARD thì 409 `INVALID_TRANSITION`;
         cờ không đổi thì trả dữ kiện như cũ, không gọi bước 3-5, không nhật ký;
       - `ResolveAlert` (mọi giai đoạn lượt): Alert không thuộc lượt thì 404, không còn
         OPEN thì 409 `INVALID_TRANSITION`; HC_VIOLATION mà claim vẫn vi phạm thì 409
         `INVALID_TRANSITION` "Vi phạm HC vẫn còn…";
       - `OpenAlert` (mọi giai đoạn lượt): đã có Alert OPEN cùng loại, cùng `data` thì
         trả dữ kiện như cũ, không gọi bước 3-5, không nhật ký;
    3. `operations.services.on_facts_changed` (kiểm lại claim `OCCUPIED`: mở, thay hoặc
       tự gỡ Alert HC_VIOLATION; đọc điều kiện sau đó);
    4. `complete_pickup(actor, container_id)` (story 5.7: xe lấy hàng đang chờ ở làn
       vào cổng khi container vừa đủ điều kiện giao; lỗi của từng lượt không làm hỏng
       bản cập nhật);
    5. nhật ký `CONTAINER_CUSTOMS_UPDATE`, `ALERT_RESOLVE` hoặc `ALERT_OPEN`
       (`object_code` là số container, lý do ở `AuditEntry.reason`; Alert hệ thống vừa
       mở / tự gỡ ở bước 3 ghi ở `after.alerts_opened` / `after.alerts_resolved`).
    Trả dữ kiện của lượt đọc ở bước 3 (`complete_pickup` không đổi cờ hải quan hay
    cảnh báo: chỉ tạo lệnh lấy ra và cho xe vào cổng).
    """
    require_transaction()
    reason = "" if isinstance(change, OpenAlert) else clean_reason(reason)
    operations_services.lock_container_facts(container_id)
    container = containers_services.lock_container(container_id)
    match change:
        case SetCustoms():
            written = _set_customs(container, change)
        case ResolveAlert(alert_id=alert_id):
            written = _resolve_alert(actor, container_id, alert_id, reason)
        case OpenAlert():
            written = _open_alert(container_id, change)
        case _:
            assert_never(change)
    if written is None:
        return container_facts(container_id)
    reaction = operations_services.on_facts_changed(container_id)
    complete_pickup(actor, container_id)
    extra: dict[str, list[str]] = {}
    if reaction.alerts_opened:
        extra[containers_services.AUDIT_ALERTS_OPENED] = [
            kind.value for kind in reaction.alerts_opened
        ]
    if reaction.alerts_resolved:
        extra[containers_services.AUDIT_ALERTS_RESOLVED] = [
            kind.value for kind in reaction.alerts_resolved
        ]
    audit_services.record(
        actor,
        action=written.action,
        object_type=containers_services.AUDIT_OBJECT_CONTAINER,
        object_id=container_id,
        object_code=container.number,
        before=written.before,
        after={**written.after, **extra},
        reason=reason,
    )
    return _facts_view(reaction.facts)


@entrypoint
def update_container_facts(
    actor: Actor,
    container_id: int,
    change: FactChange,
    *,
    reason: str | None,
) -> ContainerFactsView:
    """Vỏ `@entrypoint` của `update_container_facts_core`
    (POST /api/containers/{container_id}/customs-status,
    POST /api/containers/{container_id}/alerts/{alert_id}/resolve)."""
    return update_container_facts_core(actor, container_id, change, reason=reason)


# ---------------------------------------------------------------------------
# Làn cổng đang chọn (AD-18, AD-24; story 5.1 phần A).
# ---------------------------------------------------------------------------

# Khóa trong phiên Django: mã làn GATE đang chọn (chuỗi, vd. "IN-3").
SESSION_LANE_KEY = "_mis_gate_lane"


def list_lanes() -> list[catalog_services.LaneView]:
    """Mọi làn GATE chọn được: IN-1…IN-4 rồi OUT-1…OUT-4 (IN trước OUT, mỗi chiều theo
    số). Chỉ đọc, không đụng phiên."""
    return catalog_services.list_lanes()


def select_lane(session: SessionBase, lane_code: str) -> catalog_services.LaneView:
    """GATE chọn làn mình trực: bỏ khoảng trắng đầu/cuối, viết hoa (`in-3` như `IN-3`),
    kiểm làn có trong `catalog`, rồi ghi mã vào phiên (SessionMiddleware lưu phiên ở
    cuối request). Trả làn vừa chọn.

    Mã rỗng hoặc không có làn: DomainError 422 `VALIDATION_ERROR` ở `lane_code`, phiên
    giữ nguyên làn cũ. Không ghi CSDL nên không mở transaction, không nhật ký.
    """
    code = lane_rules.clean_code(lane_code)
    lane = catalog_services.find_lane(code) if code else None
    if lane is None:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={lane_rules.LANE_CODE: lane_rules.check_choice(code, exists=False)},
        )
    session[SESSION_LANE_KEY] = lane.code
    return lane


def current_lane(session: SessionBase) -> catalog_services.LaneView | None:
    """Làn đang chọn của phiên; None khi chưa chọn, hoặc mã trong phiên không còn là
    một làn của `catalog` (vd. làn đã bị xóa). Chỉ đọc, không sửa phiên."""
    code = session.get(SESSION_LANE_KEY)
    if not isinstance(code, str):
        return None
    return catalog_services.find_lane(code)


# ---------------------------------------------------------------------------
# Ảnh gate và kho file riêng (FR-07, NFR-17; story 5.3 phần A). File nằm trong
# `STORAGES["private"]`, chỉ ra ngoài qua `open_photo_file` (API có kiểm quyền).
# ---------------------------------------------------------------------------

ACTION_GATE_PHOTO_UPLOAD = "GATE_PHOTO_UPLOAD"
ACTION_GATE_PHOTO_DELETE = "GATE_PHOTO_DELETE"
ACTION_GATE_PHOTO_VIEW_FULL = "GATE_PHOTO_VIEW_FULL"
AUDIT_OBJECT_GATE_PHOTO = "GatePhoto"
PRIVATE_STORAGE = "private"
PHOTO_CONTENT_TYPE = "image/jpeg"


class PhotoUploadFile(Protocol):
    """File ảnh tải lên (`UploadedFile` của Django)."""

    @property
    def size(self) -> int | None: ...

    def read(self) -> bytes: ...


@dataclass(frozen=True, slots=True)
class PhotoUpload:
    """Byte ảnh người dùng gửi (đã qua kiểm dung lượng) và sha256 của chúng, dùng cho
    `request_hash` của Idempotency-Key. Byte này không bao giờ được lưu nguyên."""

    data: bytes = field(repr=False)
    sha256: str


@dataclass(frozen=True, slots=True)
class StoredPhoto:
    """File đã mã hóa lại và ghi vào kho riêng, chờ ghi dòng GatePhoto."""

    storage_name: str
    width: int
    height: int
    size_bytes: int


@dataclass(frozen=True, slots=True)
class GatePhotoView:
    """Một ảnh gate cho API: không có tên file trong kho, không có người tải lên."""

    id: int
    truck_visit_code: str
    source: PhotoSource
    captured_at: datetime
    confirmed: bool
    width: int
    height: int
    size_bytes: int


@dataclass(frozen=True, slots=True)
class PhotoFile:
    """Nội dung file JPEG của một ảnh, cho endpoint tải file."""

    content: bytes = field(repr=False)
    file_name: str
    content_type: str = PHOTO_CONTENT_TYPE


def _private_storage() -> Storage:
    return storages[PRIVATE_STORAGE]


def _remove_file(storage_name: str) -> None:
    """Xóa một file của kho riêng; file không còn thì thôi. Lỗi chỉ ghi log (không kèm
    đường dẫn file, NFR-17), không ném: dọn file không được che lỗi gốc hay làm hỏng
    commit đã xong."""
    try:
        _private_storage().delete(storage_name)
    except OSError:
        logger.exception("Không xóa được một file ảnh trong kho riêng.")


def _remove_file_on_commit(storage_name: str) -> None:
    """Xóa file sau khi transaction hiện tại commit (rollback thì file còn nguyên)."""
    transaction.on_commit(partial(_remove_file, storage_name), robust=True)


def _photo_view(photo: GatePhoto, truck_visit_code: str) -> GatePhotoView:
    return GatePhotoView(
        id=photo.pk,
        truck_visit_code=truck_visit_code,
        source=PhotoSource(photo.source),
        captured_at=photo.captured_at,
        confirmed=photo.confirmed_at is not None,
        width=photo.width,
        height=photo.height,
        size_bytes=photo.size_bytes,
    )


def _photo_ref(photo: GatePhoto, truck_visit_code: str) -> photo_rules.PhotoRef:
    return photo_rules.PhotoRef(
        photo_id=photo.pk,
        truck_visit=truck_visit_code,
        source=PhotoSource(photo.source),
    )


def _record_photo(
    actor: Actor,
    photo: GatePhoto,
    truck_visit_code: str,
    *,
    action: str,
    before: bool = False,
) -> None:
    """Nhật ký ảnh: `object_code` là mã lượt `LX-`; `after` (hoặc `before` khi xóa)
    chỉ có `photo_id`, `truck_visit`, `source`."""
    state = photo_rules.photo_audit(_photo_ref(photo, truck_visit_code))
    audit_services.record(
        actor,
        action=action,
        object_type=AUDIT_OBJECT_GATE_PHOTO,
        object_id=photo.pk,
        object_code=truck_visit_code,
        before=state if before else None,
        after=None if before else state,
    )


def read_photo_upload(upload: PhotoUploadFile) -> PhotoUpload:
    """Đọc file ảnh tải lên. Quá `MIS_GATE_PHOTO_MAX_BYTES` thì 400 `PHOTO_TOO_LARGE`
    (kiểm dung lượng khai báo trước khi đọc vào bộ nhớ, rồi kiểm lại số byte đọc
    được). Không ghi gì."""
    max_bytes = settings.MIS_GATE_PHOTO_MAX_BYTES
    too_large = DomainError(
        ErrorCode.PHOTO_TOO_LARGE,
        photo_rules.too_large_message(max_bytes),
    )
    if photo_rules.is_too_large(upload.size, max_bytes):
        raise too_large
    data = upload.read()
    if photo_rules.is_too_large(len(data), max_bytes):
        raise too_large
    return PhotoUpload(data=data, sha256=hashlib.sha256(data).hexdigest())


def _lock_truck_visit(code: str) -> TruckVisit:
    """Khóa dòng lượt xe theo mã `LX-` (bỏ khoảng trắng, không phân biệt hoa thường;
    bước `gate` của thứ tự khóa toàn cục): không có thì 404 `NOT_FOUND`."""
    wanted = rules.normalize_truck_visit_code(code)
    visit = TruckVisit.objects.select_for_update().filter(code=wanted).first()
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return visit


def create_photo_core(
    actor: Actor,
    code: str,
    source: PhotoSource,
    stored: StoredPhoto,
) -> GatePhotoView:
    """Ghi dòng GatePhoto chưa xác nhận cho file đã nằm trong kho riêng (`stored`).

    Khóa lượt xe (không có: 404); lượt không ở `APPROVED`/`GATED_IN` thì 409
    `TRUCK_VISIT_NOT_OPEN`. `captured_at` là giờ máy chủ lúc nhận. Ghi nhật ký
    `GATE_PHOTO_UPLOAD`. Không đụng file: `upload_photo` ghi file trước và dọn file
    khi lời gọi này lỗi.
    """
    require_transaction()
    if actor.id is None:
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    visit = _lock_truck_visit(code)
    if not photo_rules.accepts_photos(TruckVisitStatus(visit.status)):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, photo_rules.NOT_OPEN_MESSAGE)
    photo = GatePhoto.objects.create(
        truck_visit=visit,
        storage_name=stored.storage_name,
        source=PhotoSource(source).value,
        captured_at=clock.now(),
        uploaded_by_id=actor.id,
        width=stored.width,
        height=stored.height,
        size_bytes=stored.size_bytes,
    )
    _record_photo(actor, photo, visit.code, action=ACTION_GATE_PHOTO_UPLOAD)
    return _photo_view(photo, visit.code)


@entrypoint
def create_photo(
    actor: Actor,
    code: str,
    source: PhotoSource,
    stored: StoredPhoto,
) -> GatePhotoView:
    """Vỏ `@entrypoint` của `create_photo_core`; chỉ `upload_photo` gọi."""
    return create_photo_core(actor, code, source, stored)


def upload_photo(
    idempotency: Idempotency[GatePhotoView],
    actor: Actor,
    code: str,
    source: PhotoSource,
    upload: PhotoUpload,
) -> Reply:
    """GATE tải một ảnh cho lượt xe (POST /api/gate/truck-visits/{code}/photos).

    Ngoài transaction (ghi file không chạy lại được, nên không nằm trong `@entrypoint`):
    1. mã hóa lại ảnh (`photo_rules.reencode`: xoay theo EXIF, RGB, cạnh dài tối đa
       `MIS_GATE_PHOTO_MAX_EDGE_PX`, JPEG không EXIF/GPS/ICC); không phải ảnh đọc được
       thì 400 `INVALID_IMAGE`, chưa ghi gì;
    2. ghi file vào kho riêng, tên `gate-photos/<yyyy>/<mm>/<uuid4>.jpg`;
    3. gọi `create_photo` kèm Idempotency-Key (`create_photo.idempotent`).
    Bước 3 ném lỗi (lỗi nghiệp vụ, lỗi CSDL) thì xóa file vừa ghi rồi ném tiếp. Bước 3
    là lần gửi lại cùng key (`Reply.replayed`: trả ảnh đã tạo lần trước) thì cũng xóa
    file vừa ghi. Bảo đảm: mọi lỗi ném ra trong tiến trình và mọi lần gửi lại đều dọn
    file ngay trong tiến trình. Không bảo đảm: tiến trình bị giết hẳn (SIGKILL, mất
    điện) giữa lúc ghi file và lúc commit, hoặc lệnh xóa file lỗi (`_remove_file` chỉ
    ghi log), vẫn để lại file mồ côi không có dòng GatePhoto nào trỏ tới.
    """
    try:
        encoded = photo_rules.reencode(
            upload.data,
            settings.MIS_GATE_PHOTO_MAX_EDGE_PX,
        )
    except photo_rules.InvalidImage:
        raise DomainError(
            ErrorCode.INVALID_IMAGE,
            photo_rules.INVALID_IMAGE_MESSAGE,
        ) from None
    storage_name = _private_storage().save(
        photo_rules.storage_name(clock.now(), uuid4()),
        ContentFile(encoded.data),
    )
    stored = StoredPhoto(
        storage_name=storage_name,
        width=encoded.width,
        height=encoded.height,
        size_bytes=len(encoded.data),
    )
    try:
        reply = create_photo.idempotent(idempotency, actor, code, source, stored)
    except BaseException:
        _remove_file(storage_name)
        raise
    if reply.replayed:
        _remove_file(storage_name)
    return reply


def list_photos(actor: Actor, code: str) -> list[GatePhotoView]:
    """Mọi ảnh của lượt xe (đã và chưa xác nhận), cũ nhất trước. Lượt không có: 404
    `NOT_FOUND`. Chỉ đọc, không ghi nhật ký (danh sách không phải "xem đầy đủ")."""
    wanted = rules.normalize_truck_visit_code(code)
    visit = TruckVisit.objects.filter(code=wanted).first()
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    photos = GatePhoto.objects.filter(truck_visit=visit).order_by("captured_at", "id")
    return [_photo_view(photo, visit.code) for photo in photos]


def open_photo_file_core(actor: Actor, photo_id: int) -> PhotoFile:
    """Đọc file JPEG của một ảnh. Ảnh không có (hoặc file không còn trong kho): 404
    `NOT_FOUND`.

    Ghi nhật ký `GATE_PHOTO_VIEW_FULL` ("xem đầy đủ"), trừ khi chính người tải lên
    xem ảnh chưa xác nhận của mình (bước Ảnh hiện ảnh vừa chụp). Đọc file không có tác
    dụng phụ nên chạy được trong `@entrypoint`.
    """
    require_transaction()
    photo = GatePhoto.objects.select_related("truck_visit").filter(pk=photo_id).first()
    if photo is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    try:
        with _private_storage().open(photo.storage_name, "rb") as handle:
            content = handle.read()
    except FileNotFoundError:
        raise DomainError(ErrorCode.NOT_FOUND) from None
    own_draft = photo.confirmed_at is None and photo.uploaded_by_id == actor.id
    if not own_draft:
        _record_photo(
            actor,
            photo,
            photo.truck_visit.code,
            action=ACTION_GATE_PHOTO_VIEW_FULL,
        )
    return PhotoFile(content=content, file_name=f"anh-gate-{photo.pk}.jpg")


@entrypoint
def open_photo_file(actor: Actor, photo_id: int) -> PhotoFile:
    """Vỏ `@entrypoint` của `open_photo_file_core` (GET /api/gate/photos/{id}/file)."""
    return open_photo_file_core(actor, photo_id)


def delete_photo_core(actor: Actor, photo_id: int) -> None:
    """GATE xóa một ảnh chưa xác nhận: khóa dòng ảnh (không có: 404), đã xác nhận thì
    409 `PHOTO_CONFIRMED`. Dòng mất ngay, file mất sau commit (`on_commit`; rollback
    thì file còn nguyên). Ghi nhật ký `GATE_PHOTO_DELETE`."""
    require_transaction()
    photo = (
        GatePhoto.objects.select_for_update(of=("self",))
        .select_related("truck_visit")
        .filter(pk=photo_id)
        .first()
    )
    if photo is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if photo.confirmed_at is not None:
        raise DomainError(ErrorCode.PHOTO_CONFIRMED, photo_rules.CONFIRMED_MESSAGE)
    truck_visit_code = photo.truck_visit.code
    storage_name = photo.storage_name
    _record_photo(
        actor,
        photo,
        truck_visit_code,
        action=ACTION_GATE_PHOTO_DELETE,
        before=True,
    )
    photo.delete()
    _remove_file_on_commit(storage_name)


@entrypoint
def delete_photo(actor: Actor, photo_id: int) -> None:
    """Vỏ `@entrypoint` của `delete_photo_core` (DELETE /api/gate/photos/{id})."""
    delete_photo_core(actor, photo_id)


# Một lần so dừng sau chừng này giây (bình thường dưới một giây cho vài ảnh): tiến trình
# web không bị giữ bởi một lượt có rất nhiều ảnh.
PLATE_CHECK_BUDGET_S = 8


@dataclass(frozen=True, slots=True)
class PlateCheckView:
    """Kết quả so biển số cho bước Ảnh. `message` có thể chứa biển số đọc trên ảnh (dữ
    liệu cá nhân): chỉ trả cho GATE."""

    status: PlateCheckStatus
    message: str | None


def _read_plate(visit: TruckVisit, plate_no: str, photo_ids: list[int]) -> PlateCheck:
    """So `plate_no` với biển số đọc được trên các ảnh `photo_ids` của lượt; có ảnh
    trùng hẳn thì không đọc tiếp, gần trùng thì phải đọc hết mới kết luận. Bộ đọc không
    chạy, kho ảnh lỗi, hoặc đọc quá `PLATE_CHECK_BUDGET_S`: `UNAVAILABLE` (không
    chặn)."""
    reads: list[plate_rules.PlateRead] = []
    stop_at = time.monotonic() + PLATE_CHECK_BUDGET_S
    names = (
        GatePhoto.objects.filter(truck_visit=visit, pk__in=photo_ids)
        .order_by("pk")
        .values_list("storage_name", flat=True)
    )
    for name in names:
        if time.monotonic() > stop_at:
            logger.warning("So biển số quá lâu, bỏ qua (lượt %s).", visit.code)
            return plate_rules.UNAVAILABLE
        try:
            with _private_storage().open(name, "rb") as handle:
                reads.extend(read_plates(handle.read()))
        except FileNotFoundError:
            continue
        except OSError:
            logger.exception("Không mở được ảnh gate để đọc biển số.")
            return plate_rules.UNAVAILABLE
        except PlateReaderUnavailable:
            return plate_rules.UNAVAILABLE
        if plate_rules.shows(plate_no, reads):
            break
    return plate_rules.compare(plate_no, reads)


def read_confirmed_plate(code: str, plate_no: str, photo_ids: list[int]) -> PlateCheck:
    """So biển số cho một lần xác nhận gate-in, gate-out. Gọi trước transaction: chạy mô
    hình mất vài trăm mili giây, không được giữ khóa trong lúc đó (như `upload_photo` mã
    hóa lại ảnh). File ảnh không bao giờ đổi nên kết quả còn đúng khi vào transaction.

    Không báo lỗi: lượt, biển số, ảnh sai thì lần xác nhận tự từ chối, với mã lỗi của
    nó."""
    if not settings.MIS_GATE_PLATE_CHECK_ENABLED:
        return plate_rules.UNAVAILABLE
    wanted = rules.normalize_truck_visit_code(code)
    visit = TruckVisit.objects.filter(code=wanted).first()
    if visit is None:
        return plate_rules.UNAVAILABLE
    return _read_plate(visit, plate_no, photo_ids)


def check_plate(code: str, plate_no: str, photo_ids: list[int]) -> PlateCheckView:
    """Bước Ảnh của G2, G4: ảnh đã có cho thấy biển số đã nhập chưa (POST
    /api/gate/truck-visits/{code}/plate-check). Chỉ đọc. Không có lượt: 404; biển số sai
    dạng: 422 `VALIDATION_ERROR`; thiếu ảnh hoặc ảnh của lượt khác: 422
    `PHOTO_REQUIRED`. Lượt không còn nhận ảnh (đã ra cổng…): 409 `TRUCK_VISIT_NOT_OPEN`,
    xem ảnh cũ thì qua đường có ghi nhật ký."""
    wanted = rules.normalize_truck_visit_code(code)
    visit = TruckVisit.objects.filter(code=wanted).first()
    if visit is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if not photo_rules.accepts_photos(visit.status):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, photo_rules.NOT_OPEN_MESSAGE)
    plate, errors = gate_out_rules.clean_plate(plate_no)
    if plate is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    own = set(
        GatePhoto.objects.filter(truck_visit=visit, pk__in=photo_ids).values_list(
            "pk",
            flat=True,
        ),
    )
    if gate_in_rules.photos_problem(photo_ids, own):
        raise DomainError(ErrorCode.PHOTO_REQUIRED)
    check = (
        _read_plate(visit, plate, photo_ids)
        if settings.MIS_GATE_PLATE_CHECK_ENABLED
        else plate_rules.UNAVAILABLE
    )
    return PlateCheckView(
        status=check.status,
        message=plate_rules.problem(check) if check.blocks else None,
    )


def purge_unconfirmed_photos() -> int:
    """Xóa ảnh chưa xác nhận tạo cách đây hơn `MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS`
    giờ (theo giờ CSDL): dòng xóa trong transaction của người gọi, file xóa sau commit.
    Trả số ảnh đã xóa.

    Hàm lõi: `worker-tasks` gọi trong `common.worker.purge_expired` (đăng ký ở
    `GateConfig.ready()` qua `common.purges`). Bỏ qua dòng đang bị khóa (`SKIP
    LOCKED`, vd. đang được xác nhận ở gate-in): lần dọn sau xét lại.
    """
    require_transaction()
    ttl = timedelta(hours=settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS)
    expired = list(
        GatePhoto.objects.select_for_update(skip_locked=True)
        .filter(
            confirmed_at__isnull=True,
            created_at__lt=ExpressionWrapper(
                _db_now_expr() - Value(ttl),
                output_field=DateTimeField(),
            ),
        )
        .values_list("pk", "storage_name"),
    )
    if not expired:
        return 0
    GatePhoto.objects.filter(pk__in=[pk for pk, _ in expired]).delete()
    for _, storage_name in expired:
        _remove_file_on_commit(storage_name)
    return len(expired)


# ---------------------------------------------------------------------------
# Gate-in xe hạ hàng (FR-07, FR-09, NFR-11, AD-24; story 5.4 phần A).
# ---------------------------------------------------------------------------

ACTION_GATE_IN_CONFIRM = "GATE_IN_CONFIRM"
ACTION_GATE_IN_COMPLETE = "GATE_IN_COMPLETE"
ACTION_GATE_IN_NO_FEASIBLE_SLOT = "GATE_IN_NO_FEASIBLE_SLOT"
AUDIT_OBJECT_TRUCK_VISIT = "TruckVisit"
# Nguồn ô đích của lệnh (`operations`) → nguồn hiển thị ở G2.
PLACEMENT_SOURCES: dict[TargetSource, PlacementSource] = {
    TargetSource.SUGGESTION: PlacementSource.MIP,
    TargetSource.FALLBACK: PlacementSource.FALLBACK,
    TargetSource.MANUAL: PlacementSource.MANUAL,
}
MISMATCH_FIELD_MESSAGE = "Không khớp hồ sơ giao dịch."


@dataclass(frozen=True, slots=True)
class GateInConfirmation:
    """Dữ liệu GATE gửi lúc xác nhận gate-in (chưa làm sạch). Xe lấy hàng (story 5.7)
    chỉ dùng biển số, tên tài xế, ảnh; số container, seal, lý do gỡ seal bị bỏ qua."""

    container_number: str | None
    seal_no: str | None
    plate_no: str
    driver_name: str
    photo_ids: list[int]
    # Lý do gỡ cảnh báo sai seal (story 5.5 phần A); None là không gỡ.
    seal_override_reason: str | None = None
    # Lý do cho qua khi ảnh không cho thấy biển số đã nhập; None là không cho qua.
    plate_override_reason: str | None = None


@dataclass(frozen=True, slots=True)
class GateInStatusView:
    """Trạng thái gate-in của lượt cho G2 (không biển số, tên tài xế hay seal nhập).

    `order_code`: lệnh cổng hiện có (None khi không có: chưa xác nhận lại sau
    `NO_FEASIBLE_SLOT`, hoặc xe lấy hàng đang `HELD`). `slot`, `source`, `rtg_code`: ô,
    nguồn ô, RTG của lệnh khi có (đủ khi `stage = PLACED`). Xe lấy hàng (story 5.7):
    `order_code` là lệnh lấy ra, `slot` là ô container đang nằm (None khi đã nhấc),
    `source` luôn None. `gated_in_at`: giờ CSDL lúc vào cổng."""

    code: str
    kind: TransactionKind
    status: TruckVisitStatus
    stage: GateInStage
    lane_in: str | None
    order_code: str | None
    slot: Slot | None
    source: PlacementSource | None
    rtg_code: str | None
    gated_in_at: datetime | None


def _db_now() -> datetime:
    """Giờ CSDL lúc câu lệnh chạy (`mis_statement_now()`, đồng hồ hệ thống AD-10), gọi
    khi đã giữ khóa."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT mis_statement_now()")
        (now,) = cursor.fetchone()
    return now


def _db_now_expr() -> Func:
    """Giờ câu lệnh của CSDL (`mis_statement_now()`) trong biểu thức ORM: cùng đồng hồ
    với `_db_now()`."""
    return Func(function="mis_statement_now", output_field=DateTimeField())


@contextmanager
def _snapshot() -> Iterator[None]:
    """Các câu đọc trong một transaction REPEATABLE READ READ ONLY (cùng ảnh chụp: lượt,
    lệnh, job, lần thử khớp nhau). Đã ở trong transaction của bên gọi (vd. test) thì
    dùng luôn transaction đó: `SET TRANSACTION` chỉ hợp lệ ở câu đầu tiên."""
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield


def gate_in_lock_timeout_ms() -> int:
    """`MIS_GATE_IN_LOCK_TIMEOUT_MS` đã kiểm (`gate.apps.ready()` gọi lúc khởi động và
    mỗi lần xác nhận). Không phải số nguyên dương (0 tắt hẳn lock_timeout, số âm
    PostgreSQL báo lỗi): `ImproperlyConfigured`."""
    timeout = settings.MIS_GATE_IN_LOCK_TIMEOUT_MS
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        msg = (
            "MIS_GATE_IN_LOCK_TIMEOUT_MS phải là số nguyên dương (mili giây), "
            f"đang là {timeout!r}."
        )
        raise ImproperlyConfigured(msg)
    return timeout


def _set_gate_in_lock_timeout() -> None:
    """`SET LOCAL lock_timeout` cho phần còn lại của transaction: chờ khóa quá
    `MIS_GATE_IN_LOCK_TIMEOUT_MS` thì PostgreSQL báo 55P03, `@entrypoint` thử lại một
    lần rồi trả 409 `CONFLICT_RETRY`. Setting sai: `ImproperlyConfigured` (chưa ghi
    gì)."""
    timeout = gate_in_lock_timeout_ms()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('lock_timeout', %s, true)",
            [f"{timeout}ms"],
        )


def _open_attempts(visit: TruckVisit) -> QuerySet[LaneAttempt]:
    return LaneAttempt.objects.filter(
        truck_visit=visit,
        status=LaneAttemptStatus.OPEN.value,
    )


def _resolve_open_attempts(visit: TruckVisit) -> None:
    """Đóng mọi lần thử `OPEN` của lượt thành `RESOLVED` (không có thì thôi)."""
    _open_attempts(visit).update(
        status=LaneAttemptStatus.RESOLVED.value,
        closed_at=_db_now_expr(),
    )


def _status_view(visit: TruckVisit) -> GateInStatusView:
    """Trạng thái gate-in của lượt (đọc lệnh cổng qua `operations`). Lượt chưa từng xác
    nhận gate-in: 409 `GATE_IN_NOT_STARTED`. Xe lấy hàng (story 5.7): `HELD` khi đang
    chờ ở làn; đã vào cổng thì ô là ô container đang nằm, không có nguồn ô."""
    status = TruckVisitStatus(visit.status)
    if problem := gate_in_rules.closed_problem(visit.code, status):
        # Lượt bị Điều độ đóng (retro Epic 5 A5) giữa lúc G2 hỏi lặp.
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
    kind = TransactionKind(
        GateTransaction.objects.values_list("kind", flat=True).get(
            pk=visit.transaction_id,
        ),
    )
    pickup = kind in rules.PICKUP_KINDS
    progress = (
        None
        if visit.gate_order_id is None
        else operations_services.gate_order_progress(visit.gate_order_id)
    )
    open_kinds = set(_open_attempts(visit).values_list("kind", flat=True))
    stage = gate_in_rules.gate_in_stage(
        status,
        job_gave_up=progress is not None and progress.job_gave_up,
        open_no_feasible_slot=LaneAttemptKind.NO_FEASIBLE_SLOT.value in open_kinds,
        open_held=pickup and LaneAttemptKind.HELD.value in open_kinds,
    )
    if stage is None:
        raise DomainError(ErrorCode.GATE_IN_NOT_STARTED)
    slot = None
    source = None
    if progress is not None:
        slot = progress.origin_slot if pickup else progress.target
        if not pickup and progress.source is not None:
            source = PLACEMENT_SOURCES[progress.source]
    return GateInStatusView(
        code=visit.code,
        kind=kind,
        status=status,
        stage=stage,
        lane_in=visit.lane_in or None,
        order_code=None if progress is None else progress.order_code,
        slot=slot,
        source=source,
        rtg_code=None if progress is None else progress.rtg_code,
        gated_in_at=visit.gated_in_at,
    )


def _lock_confirmed_photos(visit: TruckVisit, photo_ids: list[int]) -> list[int]:
    """Khóa các ảnh của lần xác nhận (ngay sau dòng TruckVisit) và gắn chính thức
    (`confirmed_at`, ảnh đã gắn thì giữ giờ cũ). `photo_ids` rỗng hoặc có id không phải
    ảnh của lượt: 422 `PHOTO_REQUIRED`."""
    wanted = list(dict.fromkeys(photo_ids))
    own = set(
        GatePhoto.objects.select_for_update()
        .filter(truck_visit=visit, pk__in=wanted)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    if gate_in_rules.photos_problem(wanted, own):
        raise DomainError(ErrorCode.PHOTO_REQUIRED)
    GatePhoto.objects.filter(pk__in=wanted, confirmed_at__isnull=True).update(
        confirmed_at=_db_now_expr(),
    )
    return wanted


def _mismatch_error(mismatched: list[str]) -> DomainError:
    """409 `GATE_IN_MISMATCH`, `fields` nêu trường lệch."""
    return DomainError(
        ErrorCode.GATE_IN_MISMATCH,
        gate_in_rules.mismatch_message(mismatched),
        fields={name: [MISMATCH_FIELD_MESSAGE] for name in mismatched},
    )


def _seal_override_reason(mismatched: list[str], raw: str | None) -> str | None:
    """Lý do gỡ cảnh báo sai seal đã làm sạch, chỉ khi đúng một trường lệch là seal và
    có gửi lý do; còn lại None (khớp hết thì bỏ qua lý do; lệch số container thì lý do
    không có tác dụng). Lý do rỗng hay sai: 422 `REASON_REQUIRED` / `VALIDATION_ERROR`
    ở `seal_override_reason`."""
    if raw is None or mismatched != [gate_in_rules.SEAL_NO]:
        return None
    return _clean_override_reason(raw, gate_in_rules.SEAL_OVERRIDE_REASON)


def _clean_override_reason(raw: str, field: str) -> str:
    """`clean_reason` cho một ô lý do không tên `reason`: lỗi 422 nằm ở `field`."""
    try:
        return clean_reason(raw)
    except DomainError as error:
        raise DomainError(
            error.code,
            fields={field: error.fields.get(REASON_FIELD, [error.message])},
        ) from None


def _plate_override_reason(
    check: PlateCheck,
    plate_no: str,
    raw: str | None,
) -> str:
    """Lý do cho qua khi ảnh không cho thấy biển số đã nhập (vào cột `reason` của nhật
    ký xác nhận); "" khi không cần. Cần mà không gửi: 409 `PLATE_NOT_VERIFIED`; rỗng hay
    có nhắc biển số: 422 ở `plate_override_reason`."""
    if not check.blocks:
        return ""
    if raw is None:
        raise DomainError(
            ErrorCode.PLATE_NOT_VERIFIED,
            plate_rules.problem(check),
        )
    reason = _clean_override_reason(raw, plate_rules.PLATE_OVERRIDE_REASON)
    if plate_rules.named_in(reason, (plate_no, *check.seen)):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            plate_rules.NO_PLATE_IN_REASON,
            fields={
                plate_rules.PLATE_OVERRIDE_REASON: [plate_rules.NO_PLATE_IN_REASON],
            },
        )
    return reason


def _lane_alert(
    actor: Actor,
    visit: TruckVisit,
    container_id: int,
    lane_code: str,
    kind: LaneAttemptKind,
) -> int:
    """Id Alert OPEN sai số container / sai seal ở làn của lượt (đã khóa dòng lượt):
    đã có (mở ở bất kỳ làn nào) thì dùng lại; chưa có thì mở qua
    `update_container_facts_core` (`OpenAlert`, nhật ký `ALERT_OPEN`). Không có biển
    số, tên tài xế, số container hay seal xe mang trong Alert."""
    alert_kind = gate_in_rules.lane_alert_kind(kind)
    match = gate_in_rules.lane_alert_match(visit.code)
    existing = containers_services.find_open_alert(
        container_id,
        alert_kind,
        data_contains=match,
    )
    if existing is not None:
        return existing
    detail = gate_in_rules.lane_alert_detail(alert_kind, lane_code, visit.code)
    facts = update_container_facts_core(
        actor,
        container_id,
        OpenAlert(
            kind=alert_kind,
            detail=detail,
            data=gate_in_rules.lane_alert_data(visit.code, lane_code),
        ),
        reason=None,
    )
    # Câu nêu mã lượt, và lượt chưa có Alert ở làn loại này: Alert vừa mở là duy nhất.
    for alert in facts.open_alerts:
        if alert.kind is alert_kind and alert.detail == detail:
            return alert.id
    msg = f"Không thấy Alert {alert_kind.value} vừa mở cho lượt {visit.code}."
    raise RuntimeError(msg)


def _override_seal_alert(
    actor: Actor,
    visit: TruckVisit,
    container_id: int,
    lane: catalog_services.LaneView,
    reason: str,
) -> None:
    """GATE gỡ cảnh báo sai seal lúc xác nhận gate-in (story 5.5 phần A): lấy Alert
    `SEAL_MISMATCH` OPEN của lượt (chưa có thì mở, như "Cho xe chờ"), rồi gỡ qua
    `update_container_facts_core` (`resolved_by` là GATE, lý do; nhật ký
    `ALERT_RESOLVE`)."""
    alert_id = _lane_alert(
        actor,
        visit,
        container_id,
        lane.code,
        LaneAttemptKind.SEAL_MISMATCH,
    )
    update_container_facts_core(
        actor,
        container_id,
        ResolveAlert(alert_id=alert_id),
        reason=reason,
    )


def confirm_gate_in_core(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    confirmation: GateInConfirmation,
    plate_check: PlateCheck,
) -> GateInStatusView:
    """GATE xác nhận gate-in (POST /api/gate/truck-visits/{code}/gate-in).

    Chạy dưới `SET LOCAL lock_timeout` (`MIS_GATE_IN_LOCK_TIMEOUT_MS`). Thứ tự:
    1. `lane` (làn đang chọn của phiên) không phải làn hướng vào: 409
       `GATE_LANE_REQUIRED`;
    2. khóa dòng TruckVisit (404 khi không có); lượt không `APPROVED`: 409
       `TRUCK_VISIT_NOT_OPEN`. Lượt lấy hàng đi tiếp ở `_confirm_pickup` (story 5.7);
       các bước dưới là của hạ hàng;
    3. làm sạch biển số, tên tài xế, số container (thiếu hay rỗng: 422 ở
       `container_number`), seal (422 `VALIDATION_ERROR`);
    4. số container hoặc seal lệch hồ sơ giao dịch: 409 `GATE_IN_MISMATCH`, `fields`
       nêu trường lệch. Container đã ở trong bãi (sửa tồn bãi đã ghi nhận nó, retro
       Epic 6 B5): 409 `TRUCK_VISIT_NOT_OPEN`, vì lệnh hạ bãi không hoàn thành được.
       Ngoại lệ (story 5.5 phần A): chỉ seal lệch và có
       `seal_override_reason` (qua `clean_reason`; sai thì 422 ở
       `seal_override_reason`) thì đi tiếp; lệch số container thì lý do không giúp gì;
    5. khóa ảnh trong `photo_ids` (rỗng hoặc có ảnh không thuộc lượt: 422
       `PHOTO_REQUIRED`), gắn chính thức (`confirmed_at`);
    5b. `plate_check` (kết quả so biển số trên ảnh, tính trước transaction bằng
       `read_confirmed_plate`) không khớp mà thiếu `plate_override_reason`: 409
       `PLATE_NOT_VERIFIED`; có lý do thì đi tiếp, lý do vào nhật ký ở bước 8;
    6. đóng mọi `LaneAttempt` `OPEN` cũ của lượt (`RESOLVED`);
    7. tạo lệnh `YARD_IN` `origin = GATE` kèm job `SINGLE` `GATE_ORDER`
       (`operations.create_gate_order_core`; container đã có lệnh đang hoạt động: 409
       `CONTAINER_HAS_ORDER`);
    7b. gỡ cảnh báo sai seal khi có lý do ở bước 4 (`_override_seal_alert`: mở rồi gỡ
       Alert `SEAL_MISMATCH` của lượt qua `update_container_facts_core`, khóa block
       rồi Container sau lệnh cổng, đúng thứ tự khóa toàn cục);
    8. lượt `GATE_IN_PENDING`, lưu `gate_order`, `lane_in`, biển số, tên tài xế, seal
       nhập; nhật ký `GATE_IN_CONFIRM` (chỉ id và mã, không dữ liệu cá nhân).
    Bị từ chối ở bước nào cũng không ghi gì.
    """
    require_transaction()
    _set_gate_in_lock_timeout()
    if lane is None or lane.direction is not lane_rules.LaneDirection.IN:
        raise DomainError(ErrorCode.GATE_LANE_REQUIRED)
    visit = _lock_truck_visit(code)
    row = GateTransaction.objects.select_related("container").get(
        pk=visit.transaction_id,
    )
    if problem := gate_in_rules.confirm_problem(
        visit.code,
        TransactionKind(row.kind),
        TruckVisitStatus(visit.status),
    ):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
    if TransactionKind(row.kind) in rules.PICKUP_KINDS:
        return _confirm_pickup(actor, visit, row, lane, confirmation, plate_check)
    entry, errors = gate_in_rules.clean_entry(
        container_number=confirmation.container_number or "",
        seal_no=confirmation.seal_no,
        plate_no=confirmation.plate_no,
        driver_name=confirmation.driver_name,
    )
    if entry is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    mismatched = gate_in_rules.mismatched_fields(
        entry,
        container_number=row.container.number,
        seal_no=row.seal_no,
    )
    override = _seal_override_reason(mismatched, confirmation.seal_override_reason)
    if mismatched and override is None:
        raise _mismatch_error(mismatched)
    if Stage(row.container.stage) is Stage.IN_YARD:
        raise DomainError(
            ErrorCode.TRUCK_VISIT_NOT_OPEN,
            gate_in_rules.ALREADY_IN_YARD.format(
                number=row.container.number,
                code=visit.code,
            ),
        )
    photo_ids = _lock_confirmed_photos(visit, confirmation.photo_ids)
    plate_reason = _plate_override_reason(
        plate_check,
        confirmation.plate_no,
        confirmation.plate_override_reason,
    )
    _resolve_open_attempts(visit)
    start = operations_services.create_gate_order_core(actor, row.container_id)
    if override is not None:
        # Sau khi tạo lệnh cổng: giữ thứ tự khóa WorkOrder → block → Container.
        _override_seal_alert(actor, visit, row.container_id, lane, override)
    visit.status = TruckVisitStatus.GATE_IN_PENDING.value
    visit.gate_order_id = start.order_id
    visit.lane_in = lane.code
    visit.plate_no = entry.plate_no
    visit.driver_name = entry.driver_name
    visit.seal_observed = entry.seal_observed
    visit.updated_at = clock.now()
    visit.save(
        update_fields=[
            "status",
            "gate_order",
            "lane_in",
            "plate_no",
            "driver_name",
            "seal_observed",
            "updated_at",
        ],
    )
    audit_services.record(
        actor,
        action=ACTION_GATE_IN_CONFIRM,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before={"status": TruckVisitStatus.APPROVED.value},
        after=gate_in_rules.confirm_audit(
            transaction_id=row.pk,
            container_id=row.container_id,
            lane=lane.code,
            photo_ids=photo_ids,
            order_id=start.order_id,
            job_id=start.job_id,
            photo_check=plate_check.status,
        ),
        reason=plate_reason,
    )
    return _status_view(visit)


def _confirm_pickup(  # noqa: PLR0913, PLR0917 (các phần của một lần xác nhận)
    actor: Actor,
    visit: TruckVisit,
    row: GateTransaction,
    lane: catalog_services.LaneView,
    confirmation: GateInConfirmation,
    plate_check: PlateCheck,
) -> GateInStatusView:
    """Phần lấy hàng của `confirm_gate_in_core` (story 5.7 phần A), sau khi đã kiểm làn
    IN và khóa lượt `APPROVED`:
    1. làm sạch biển số, tên tài xế (422 `VALIDATION_ERROR`); số container, seal, lý do
       gỡ seal bị bỏ qua (xe vào rỗng), `seal_observed` để trống;
    2. khóa ảnh trong `photo_ids` và gắn chính thức (422 `PHOTO_REQUIRED`); ảnh không
       cho thấy biển số đã nhập mà thiếu lý do: 409 `PLATE_NOT_VERIFIED`;
    3. lưu làn vào, biển số, tên tài xế trên lượt (lượt vẫn `APPROVED`);
    4. `_complete_pickup_visit`: đủ điều kiện giao thì lệnh lấy ra và `GATED_IN`, chưa
       đủ thì LaneAttempt `HELD` (đã có dòng `OPEN` thì giữ). Lỗi của
       `ensure_pickup_order` (409 `CONTAINER_HAS_ORDER`, `INVALID_TRANSITION`) đi qua
       nguyên, không ghi gì;
    5. nhật ký `GATE_IN_CONFIRM` (`after.outcome`, `after.order_id`; không dữ liệu cá
       nhân).
    """
    entry, errors = gate_in_rules.clean_pickup_entry(
        plate_no=confirmation.plate_no,
        driver_name=confirmation.driver_name,
    )
    if entry is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    photo_ids = _lock_confirmed_photos(visit, confirmation.photo_ids)
    plate_reason = _plate_override_reason(
        plate_check,
        confirmation.plate_no,
        confirmation.plate_override_reason,
    )
    visit.lane_in = lane.code
    visit.plate_no = entry.plate_no
    visit.driver_name = entry.driver_name
    visit.seal_observed = ""
    visit.updated_at = clock.now()
    visit.save(
        update_fields=[
            "lane_in",
            "plate_no",
            "driver_name",
            "seal_observed",
            "updated_at",
        ],
    )
    outcome, order = _complete_pickup_visit(actor, visit, row.container_id)
    audit_services.record(
        actor,
        action=ACTION_GATE_IN_CONFIRM,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before={"status": TruckVisitStatus.APPROVED.value},
        after=gate_in_rules.pickup_confirm_audit(
            transaction_id=row.pk,
            container_id=row.container_id,
            lane=lane.code,
            photo_ids=photo_ids,
            outcome=outcome,
            order_id=None if order is None else order.order_id,
            photo_check=plate_check.status,
        ),
        reason=plate_reason,
    )
    return _status_view(visit)


def _complete_pickup_visit(
    actor: Actor,
    visit: TruckVisit,
    container_id: int,
) -> tuple[PickupOutcome, operations_services.PickupOrder | None]:
    """Quyết định lượt lấy hàng (đã khóa, `APPROVED`, đã có `lane_in`) vào cổng hay chờ
    ở làn: khóa block (`operations.lock_container_facts`) rồi dòng Container, đọc điều
    kiện giao (`containers.services.container_eligibility`). Đủ: lệnh lấy ra
    (`operations.ensure_pickup_order`) và `_pickup_gated_in`. Chưa đủ: `_open_held`."""
    operations_services.lock_container_facts(container_id)
    container = containers_services.lock_container(container_id)
    if not containers_services.container_eligibility(container).deliver_ok:
        _open_held(actor, visit)
        return PickupOutcome.HELD, None
    order = operations_services.ensure_pickup_order(actor, container_id)
    _pickup_gated_in(actor, visit, container_id, order)
    return PickupOutcome.GATED_IN, order


def _open_held(actor: Actor, visit: TruckVisit) -> None:
    """Mở LaneAttempt `HELD` `OPEN` ở làn vào của lượt; đã có dòng `OPEN` loại này mở
    từ đầu ca hiện tại thì giữ (không mở dòng thứ hai), chỉ chuyển nó sang làn vào hiện
    tại khi GATE xác nhận lại ở làn khác (xe hiện ở "Xe đang chờ" của làn nó đang đứng).
    Dòng `OPEN` của ca trước thì đóng (`DISMISSED`, có `closed_at`, nhật ký
    `LANE_ATTEMPT_DISMISS` của `actor` như `dismiss_lane_attempt_core`) rồi mở dòng mới:
    dòng cũ không hiện ở "Xe đang chờ" và `complete_pickup` không nhận nó. Lượt đã
    khóa. Không mở Alert."""
    kind = LaneAttemptKind.HELD
    since = gate_in_rules.waiting_since(clock.now(), shift_clock())
    existing = _open_attempts(visit).filter(kind=kind.value).first()
    if existing is not None and existing.created_at < since:
        existing.status = LaneAttemptStatus.DISMISSED.value
        existing.closed_at = clock.now()
        existing.save(update_fields=["status", "closed_at"])
        audit_services.record(
            actor,
            action=ACTION_LANE_ATTEMPT_DISMISS,
            object_type=AUDIT_OBJECT_TRUCK_VISIT,
            object_id=visit.pk,
            object_code=visit.code,
            after=gate_in_rules.lane_attempt_audit(
                lane_attempt_id=existing.pk,
                kind=kind,
                lane=existing.lane,
            ),
        )
        existing = None
    if existing is not None:
        if existing.lane != visit.lane_in:
            existing.lane = visit.lane_in
            existing.save(update_fields=["lane"])
        return
    LaneAttempt.objects.create(
        truck_visit=visit,
        lane=visit.lane_in,
        kind=kind.value,
        status=LaneAttemptStatus.OPEN.value,
    )


def _enter_gated_in(
    visit: TruckVisit,
    order_id: int,
    *fields: str,
) -> datetime:
    """Phần chung của vào cổng (hạ hàng và lấy hàng): lượt `GATED_IN` với giờ CSDL (lưu
    thêm `fields` bên gọi đã gán), `WorkOrder.gated_in_at` (`mark_gated_in_core`), đóng
    mọi lần thử `OPEN` của lượt (`RESOLVED`). Trả giờ vào cổng."""
    now = _db_now()
    visit.status = TruckVisitStatus.GATED_IN.value
    visit.gated_in_at = now
    visit.updated_at = now
    visit.save(update_fields=["status", "gated_in_at", "updated_at", *fields])
    operations_services.mark_gated_in_core(order_id, now)
    _resolve_open_attempts(visit)
    return now


def _pickup_gated_in(
    actor: Actor,
    visit: TruckVisit,
    container_id: int,
    order: operations_services.PickupOrder,
) -> None:
    """Xe lấy hàng vào cổng (story 5.7): lượt `GATED_IN`, `gate_order` là lệnh lấy ra,
    `_enter_gated_in`, OperationEvent `GATE_IN` (`cause ORDER`, `order_kind YARD_OUT`,
    RTG của lệnh, null khi chưa có, không nguồn gợi ý). Dòng Container đã khóa."""
    visit.gate_order_id = order.order_id
    _enter_gated_in(visit, order.order_id, "gate_order")
    progress = operations_services.gate_order_progress(order.order_id)
    assert progress is not None
    container = containers_services.lock_container(container_id)
    audit_services.record_event(
        actor,
        kind=EventKind.GATE_IN,
        cause=EventCause.ORDER,
        container_id=container.pk,
        container_number=container.number,
        order=EventOrder(
            order_id=order.order_id,
            order_kind=OrderKind.YARD_OUT.value,
            equipment_id=progress.rtg_id,
        ),
    )


@entrypoint
def confirm_gate_in(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    confirmation: GateInConfirmation,
    plate_check: PlateCheck,
) -> GateInStatusView:
    """Vỏ `@entrypoint` của `confirm_gate_in_core`."""
    return confirm_gate_in_core(actor, code, lane, confirmation, plate_check)


def _record_visit(
    visit: TruckVisit,
    *,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
) -> None:
    audit_services.record(
        SYSTEM,
        action=action,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before=before,
        after=after,
    )


def _gated_in(
    visit: TruckVisit,
    order_id: int,
    application: operations_services.JobApplication,
) -> None:
    """Áp dụng giữ được ô: lượt `GATED_IN` với giờ CSDL, `WorkOrder.gated_in_at`, đóng
    lần thử `OPEN`, OperationEvent `GATE_IN` (không ô) và nhật ký SYSTEM."""
    _enter_gated_in(visit, order_id)
    progress = operations_services.gate_order_progress(order_id)
    assert progress is not None
    container = containers_services.lock_container(visit.transaction.container_id)
    audit_services.record_event(
        SYSTEM,
        kind=EventKind.GATE_IN,
        cause=EventCause.ORDER,
        container_id=container.pk,
        container_number=container.number,
        order=EventOrder(
            order_id=order_id,
            order_kind=OrderKind.YARD_IN.value,
            equipment_id=progress.rtg_id,
            suggestion_source=(
                None if progress.source is None else progress.source.value
            ),
            fallback_version=(
                None
                if application.fallback_version is None
                or progress.source is not TargetSource.FALLBACK
                else str(application.fallback_version)
            ),
        ),
    )
    _record_visit(
        visit,
        action=ACTION_GATE_IN_COMPLETE,
        before={"status": TruckVisitStatus.GATE_IN_PENDING.value},
        after={
            "status": TruckVisitStatus.GATED_IN.value,
            "order_id": order_id,
            "container_id": container.pk,
            "slot": None if progress.target is None else str(progress.target),
            "source": None if progress.source is None else progress.source.value,
            "rtg_id": progress.rtg_id,
            "outcome": application.outcome.value,
        },
    )


def _no_feasible_slot(
    visit: TruckVisit,
    order_id: int,
    application: operations_services.JobApplication,
) -> None:
    """Áp dụng không giữ được ô (`NO_FEASIBLE_SLOT`, `BLOCKED`, hoặc `APPLY_FAILED` khi
    `worker-realtime` bỏ cuộc, retro Epic 5 A4; chỉ đọc `application.outcome`): MIS
    hủy lệnh cổng (`operations.cancel_gate_order_core`), lượt về `APPROVED` không còn
    `gate_order`, mở `LaneAttempt` `NO_FEASIBLE_SLOT` ở làn vào (đã có dòng `OPEN` thì
    giữ), nhật ký SYSTEM."""
    operations_services.cancel_gate_order_core(order_id)
    visit.status = TruckVisitStatus.APPROVED.value
    visit.gate_order_id = None
    visit.updated_at = clock.now()
    visit.save(update_fields=["status", "gate_order", "updated_at"])
    kind = LaneAttemptKind.NO_FEASIBLE_SLOT
    if not _open_attempts(visit).filter(kind=kind.value).exists():
        LaneAttempt.objects.create(
            truck_visit=visit,
            lane=visit.lane_in,
            kind=kind.value,
            status=LaneAttemptStatus.OPEN.value,
        )
    _record_visit(
        visit,
        action=ACTION_GATE_IN_NO_FEASIBLE_SLOT,
        before={"status": TruckVisitStatus.GATE_IN_PENDING.value},
        after={
            "status": TruckVisitStatus.APPROVED.value,
            "order_id": order_id,
            "outcome": application.outcome.value,
            "lane": visit.lane_in,
            "lane_attempt": kind.value,
        },
    )


def complete_gate_in_core(
    job_id: int,
    order_id: int,
) -> operations_services.JobApplication | None:
    """Áp dụng job `GATE_ORDER` lên lượt xe (`Applier.apply` của `worker-realtime`,
    đăng ký qua `operations.register_gate_order_applier`).

    Khóa dòng TruckVisit có `gate_order = order_id` trước (bước `gate` của thứ tự khóa
    toàn cục), rồi luôn gọi `operations.apply_job_outcome` (khóa lệnh, rồi job; đánh
    dấu job đã áp dụng). Không có lượt `GATE_IN_PENDING` của lệnh: gọi với
    `place=False`, chỉ đóng job (`SUPERSEDED_JOB`), không giữ ô, không phát hành lệnh,
    lượt không đổi. Còn lại theo kết quả:
    - None (job đã áp dụng) hoặc `SUPERSEDED_JOB`: lượt không đổi;
    - `PLACED`: `_gated_in`;
    - `NO_FEASIBLE_SLOT`, `BLOCKED`: `_no_feasible_slot`.
    """
    require_transaction()
    visit = (
        TruckVisit.objects.select_for_update().filter(gate_order_id=order_id).first()
    )
    pending = (
        visit is not None and visit.status == TruckVisitStatus.GATE_IN_PENDING.value
    )
    application = operations_services.apply_job_outcome(
        order_id,
        job_id,
        place=pending,
    )
    if application is None or visit is None or not pending:
        return application
    outcome = application.outcome
    if outcome is operations_services.ApplyOutcome.PLACED:
        _gated_in(visit, order_id, application)
    elif outcome in {
        operations_services.ApplyOutcome.NO_FEASIBLE_SLOT,
        operations_services.ApplyOutcome.BLOCKED,
    }:
        _no_feasible_slot(visit, order_id, application)
    return application


@entrypoint
def complete_gate_in(
    job_id: int,
    order_id: int,
) -> operations_services.JobApplication | None:
    """Vỏ `@entrypoint` của `complete_gate_in_core`."""
    return complete_gate_in_core(job_id, order_id)


def give_up_gate_in_core(
    job_id: int,
    order_id: int,
) -> operations_services.JobApplication | None:
    """Bỏ cuộc với job `GATE_ORDER` áp dụng lỗi quá `MIS_JOB_APPLY_MAX_ATTEMPTS` lần
    (`Applier.give_up` của `worker-realtime`, retro Epic 5 A4).

    Khóa dòng TruckVisit có `gate_order = order_id` trước, rồi
    `operations.give_up_job_core` (khóa lệnh, rồi job, kiểm lại `applied_at`; đánh dấu
    job `APPLY_FAILED`, hay `SUPERSEDED_JOB` khi job không còn hiện hành của lệnh).
    Job đã áp dụng: None, không ghi gì. Kết quả `APPLY_FAILED` và lượt còn
    `GATE_IN_PENDING` thì đi đường không giữ được ô (`_no_feasible_slot`: hủy lệnh, lượt
    về `APPROVED`, `LaneAttempt` `NO_FEASIBLE_SLOT`); còn lại lượt không đổi."""
    require_transaction()
    visit = (
        TruckVisit.objects.select_for_update().filter(gate_order_id=order_id).first()
    )
    application = operations_services.give_up_job_core(order_id, job_id)
    if (
        application is None
        or application.outcome is not operations_services.ApplyOutcome.APPLY_FAILED
        or visit is None
        or visit.status != TruckVisitStatus.GATE_IN_PENDING.value
    ):
        return application
    _no_feasible_slot(visit, order_id, application)
    return application


@entrypoint
def give_up_gate_in(
    job_id: int,
    order_id: int,
) -> operations_services.JobApplication | None:
    """Vỏ `@entrypoint` của `give_up_gate_in_core`."""
    return give_up_gate_in_core(job_id, order_id)


def gate_in_status(code: str) -> GateInStatusView:
    """Trạng thái gate-in của lượt (GET /api/gate/truck-visits/{code}/gate-in; G2 hỏi
    lặp). Chỉ đọc, trong một snapshot. Không có lượt: 404; lượt chưa từng xác nhận
    gate-in: 409 `GATE_IN_NOT_STARTED`."""
    wanted = rules.normalize_truck_visit_code(code)
    with _snapshot():
        visit = TruckVisit.objects.filter(code=wanted).first()
        if visit is None:
            raise DomainError(ErrorCode.NOT_FOUND)
        return _status_view(visit)


# ---------------------------------------------------------------------------
# Lỗi ở làn cổng và "Xe đang chờ" (FR-07, AD-24; story 5.5 phần A).
# ---------------------------------------------------------------------------

ACTION_LANE_ATTEMPT_OPEN = "LANE_ATTEMPT_OPEN"
ACTION_LANE_ATTEMPT_DISMISS = "LANE_ATTEMPT_DISMISS"
WAITING_LANE_REQUIRED = "Chọn làn trước khi xem danh sách xe đang chờ."


@dataclass(frozen=True, slots=True)
class LaneComparison:
    """Số container và seal GATE đọc ở cổng lúc bấm "Cho xe chờ" (chưa làm sạch)."""

    container_number: str
    seal_no: str | None


@dataclass(frozen=True, slots=True)
class LaneHoldView:
    """Kết quả "Cho xe chờ": lần thử ở làn và Alert đang mở của lượt."""

    outcome: gate_in_rules.HoldOutcome
    kind: LaneAttemptKind
    lane_attempt_id: int
    alert_id: int


@dataclass(frozen=True, slots=True)
class LaneAttemptView:
    """Một lần thử ở làn cho API (không biển số, tên tài xế, seal xe mang): số container
    là số của giao dịch. `order_code`: lệnh cổng của lượt khi lần thử đã `RESOLVED`
    (vd. lệnh lấy ra của xe `HELD` vừa vào cổng, story 5.7), hoặc khi lần thử `OPEN`
    loại `PICKUP_NOT_DONE` (lệnh lấy ra còn chờ ở làn OUT, story 5.8); còn lại None.
    `lane_direction` (story 5.8): chiều của làn, để giao diện ghi "Đã gate-in" hay "Đã
    gate-out"."""

    id: int
    kind: LaneAttemptKind
    lane: str
    lane_label: str
    lane_direction: lane_rules.LaneDirection
    status: LaneAttemptStatus
    created_at: datetime
    closed_at: datetime | None
    truck_visit_code: str
    container_number: str
    container_number_display: str
    order_code: str | None = None


def _shows_order_code(attempt: LaneAttempt) -> bool:
    """Lần thử nêu lệnh cổng của lượt: dòng `RESOLVED`, hoặc dòng `OPEN` loại
    `PICKUP_NOT_DONE` (lệnh lấy ra chưa xong, story 5.8)."""
    if attempt.truck_visit.gate_order_id is None:
        return False
    return attempt.status == LaneAttemptStatus.RESOLVED.value or (
        attempt.status == LaneAttemptStatus.OPEN.value
        and attempt.kind == LaneAttemptKind.PICKUP_NOT_DONE.value
    )


def _lane_attempt_views(attempts: Iterable[LaneAttempt]) -> list[LaneAttemptView]:
    """Các lần thử (đã nạp `truck_visit__transaction__container`) cho API; mã lệnh cổng
    (`_shows_order_code`) đọc theo lô qua `operations` (một câu SQL)."""
    attempts = list(attempts)
    codes = operations_services.order_codes(
        attempt.truck_visit.gate_order_id
        for attempt in attempts
        if attempt.truck_visit.gate_order_id is not None and _shows_order_code(attempt)
    )
    return [_lane_attempt_view(attempt, codes) for attempt in attempts]


def _lane_attempt_view(
    attempt: LaneAttempt,
    order_codes: Mapping[int, str] | None = None,
) -> LaneAttemptView:
    """`attempt` đã nạp `truck_visit__transaction__container` (select_related).
    `order_codes`: mã lệnh theo id (`_lane_attempt_views`); None thì đọc riêng."""
    number = attempt.truck_visit.transaction.container.number
    order_code = None
    order_id = attempt.truck_visit.gate_order_id
    if order_id is not None and _shows_order_code(attempt):
        if order_codes is None:
            order_codes = operations_services.order_codes([order_id])
        order_code = order_codes.get(order_id)
    return LaneAttemptView(
        id=attempt.pk,
        kind=LaneAttemptKind(attempt.kind),
        lane=attempt.lane,
        lane_label=lane_rules.lane_label(attempt.lane),
        lane_direction=lane_rules.lane_direction(attempt.lane),
        status=LaneAttemptStatus(attempt.status),
        created_at=attempt.created_at,
        closed_at=attempt.closed_at,
        truck_visit_code=attempt.truck_visit.code,
        container_number=number,
        container_number_display=format_number_display(number),
        order_code=order_code,
    )


def _attempts_with_visit() -> QuerySet[LaneAttempt]:
    return LaneAttempt.objects.select_related("truck_visit__transaction__container")


def hold_at_lane_core(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    comparison: LaneComparison,
) -> LaneHoldView:
    """GATE bấm "Cho xe chờ" khi số container hoặc seal lệch hồ sơ
    (POST /api/gate/truck-visits/{code}/hold).

    Thứ tự (bị từ chối ở bước nào cũng không ghi gì):
    1. `lane` không phải làn hướng vào: 409 `GATE_LANE_REQUIRED`;
    2. khóa dòng TruckVisit (404 khi không có; bước `gate` của thứ tự khóa toàn cục);
       lượt không `APPROVED` hoặc không phải hạ hàng: 409 `TRUCK_VISIT_NOT_OPEN`;
    3. làm sạch số container, seal (422 `VALIDATION_ERROR`); khớp cả hai: 409
       `NO_MISMATCH`. Lệch số container là `CONTAINER_MISMATCH` (kể cả khi seal cũng
       lệch), chỉ lệch seal là `SEAL_MISMATCH`;
    4. mở `LaneAttempt` loại đó ở làn đang chọn (đã có dòng `OPEN` cùng loại thì giữ);
    5. mở Alert cùng loại trên container (`_lane_alert`: qua
       `update_container_facts_core`, khóa block rồi Container; đã có Alert OPEN của
       lượt cùng loại thì giữ);
    6. lần thử vừa mở: nhật ký `LANE_ATTEMPT_OPEN` (TruckVisit; loại, làn, id).
    Lượt vẫn `APPROVED`. Chạy dưới `SET LOCAL lock_timeout` như xác nhận gate-in: chờ
    khóa quá `MIS_GATE_IN_LOCK_TIMEOUT_MS` thì 409 `CONFLICT_RETRY`.
    """
    require_transaction()
    _set_gate_in_lock_timeout()
    if lane is None or lane.direction is not lane_rules.LaneDirection.IN:
        raise DomainError(ErrorCode.GATE_LANE_REQUIRED)
    visit = _lock_truck_visit(code)
    row = GateTransaction.objects.select_related("container").get(
        pk=visit.transaction_id,
    )
    if problem := gate_in_rules.hold_problem(
        visit.code,
        TransactionKind(row.kind),
        TruckVisitStatus(visit.status),
    ):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
    entry, errors = gate_in_rules.clean_compared(
        container_number=comparison.container_number,
        seal_no=comparison.seal_no,
    )
    if entry is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    kind = gate_in_rules.mismatch_kind(
        gate_in_rules.mismatched_fields(
            entry,
            container_number=row.container.number,
            seal_no=row.seal_no,
        ),
    )
    if kind is None:
        raise DomainError(ErrorCode.NO_MISMATCH, gate_in_rules.NO_MISMATCH)
    attempt = _open_attempts(visit).filter(kind=kind.value).first()
    created = attempt is None
    if attempt is None:
        attempt = LaneAttempt.objects.create(
            truck_visit=visit,
            lane=lane.code,
            kind=kind.value,
            status=LaneAttemptStatus.OPEN.value,
        )
    alert_id = _lane_alert(actor, visit, row.container_id, lane.code, kind)
    if created:
        audit_services.record(
            actor,
            action=ACTION_LANE_ATTEMPT_OPEN,
            object_type=AUDIT_OBJECT_TRUCK_VISIT,
            object_id=visit.pk,
            object_code=visit.code,
            after=gate_in_rules.lane_attempt_audit(
                lane_attempt_id=attempt.pk,
                kind=kind,
                lane=lane.code,
                alert_id=alert_id,
            ),
        )
    return LaneHoldView(
        outcome=gate_in_rules.HoldOutcome.HELD_AT_LANE,
        kind=kind,
        lane_attempt_id=attempt.pk,
        alert_id=alert_id,
    )


@entrypoint
def hold_at_lane(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    comparison: LaneComparison,
) -> LaneHoldView:
    """Vỏ `@entrypoint` của `hold_at_lane_core`."""
    return hold_at_lane_core(actor, code, lane, comparison)


def list_waiting_attempts(
    lane: catalog_services.LaneView | None,
) -> list[LaneAttemptView]:
    """Danh sách "Xe đang chờ" của làn đang chọn (GET /api/gate/lane-attempts/waiting):
    lần thử `OPEN` ở làn đó, mở từ đầu ca hiện tại (`common.services.shift_clock`),
    cùng dòng `HELD` hoặc `PICKUP_NOT_DONE` `RESOLVED` ở làn đó vừa đóng (xe lấy hàng
    vừa vào cổng ở làn IN, story 5.7, hoặc vừa ra cổng ở làn OUT, story 5.8; UX-DR50:
    trong `RESOLVED_SHOWN_MINUTES` phút gần nhất và từ đầu ca), xếp chung theo
    `created_at`, cũ nhất trước. Chưa chọn làn: 409 `GATE_LANE_REQUIRED`. Chỉ đọc."""
    if lane is None:
        raise DomainError(ErrorCode.GATE_LANE_REQUIRED, WAITING_LANE_REQUIRED)
    now = clock.now()
    since = gate_in_rules.waiting_since(now, shift_clock())
    resolved_since = gate_in_rules.resolved_shown_since(now, since)
    rows = _attempts_with_visit().filter(
        Q(status=LaneAttemptStatus.OPEN.value, created_at__gte=since)
        | Q(
            status=LaneAttemptStatus.RESOLVED.value,
            kind__in=[kind.value for kind in gate_in_rules.RESOLVED_SHOWN_KINDS],
            closed_at__gte=resolved_since,
        ),
        lane=lane.code,
    )
    return _lane_attempt_views(rows.order_by("created_at", "pk"))


def list_open_lane_attempts() -> list[LaneAttemptView]:
    """Mọi lần thử ở làn `OPEN` (mọi làn, không lọc ca), cũ nhất trước. Chỉ đọc;
    `reporting` gộp vào mục "Cần xử lý" của D1."""
    rows = _attempts_with_visit().filter(status=LaneAttemptStatus.OPEN.value)
    return _lane_attempt_views(rows.order_by("created_at", "pk"))


def dismiss_lane_attempt_core(actor: Actor, attempt_id: int) -> LaneAttemptView:
    """GATE bỏ một lần thử khỏi "Xe đang chờ", hoặc Điều độ/Quản trị bỏ trên thẻ "Ở làn
    cổng" của D1 (retro Epic 5 A1; mọi loại lần thử)
    (POST /api/gate/lane-attempts/{id}/dismiss).

    Khóa dòng lượt xe của lần thử rồi chính lần thử (cùng thứ tự với xác nhận gate-in);
    không có: 404. Không còn `OPEN`: 409 `LANE_ATTEMPT_CLOSED`. `OPEN → DISMISSED` kèm
    `closed_at`; nhật ký `LANE_ATTEMPT_DISMISS` (TruckVisit). Không đụng Alert.
    """
    require_transaction()
    visit_id = (
        LaneAttempt.objects.filter(pk=attempt_id)
        .values_list("truck_visit_id", flat=True)
        .first()
    )
    if visit_id is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    visit = TruckVisit.objects.select_for_update().filter(pk=visit_id).first()
    attempt = (
        _attempts_with_visit()
        .select_for_update(of=("self",))
        .filter(pk=attempt_id, truck_visit_id=visit_id)
        .first()
    )
    if visit is None or attempt is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if not gate_in_rules.lane_attempt_transition_allowed(
        LaneAttemptStatus(attempt.status),
        LaneAttemptStatus.DISMISSED,
    ):
        raise DomainError(
            ErrorCode.LANE_ATTEMPT_CLOSED,
            gate_in_rules.LANE_ATTEMPT_CLOSED,
        )
    attempt.status = LaneAttemptStatus.DISMISSED.value
    attempt.closed_at = clock.now()
    attempt.save(update_fields=["status", "closed_at"])
    audit_services.record(
        actor,
        action=ACTION_LANE_ATTEMPT_DISMISS,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        after=gate_in_rules.lane_attempt_audit(
            lane_attempt_id=attempt.pk,
            kind=LaneAttemptKind(attempt.kind),
            lane=attempt.lane,
        ),
    )
    return _lane_attempt_view(attempt)


@entrypoint
def dismiss_lane_attempt(actor: Actor, attempt_id: int) -> LaneAttemptView:
    """Vỏ `@entrypoint` của `dismiss_lane_attempt_core`."""
    return dismiss_lane_attempt_core(actor, attempt_id)


# ---------------------------------------------------------------------------
# Gate-out (FR-07, FR-08, AD-8, UX-DR47; story 5.8 phần A).
# ---------------------------------------------------------------------------

ACTION_GATE_OUT_CONFIRM = "GATE_OUT_CONFIRM"


@dataclass(frozen=True, slots=True)
class GateOutConfirmation:
    """Dữ liệu GATE gửi lúc xác nhận gate-out (chưa làm sạch). Xe hạ hàng chỉ dùng biển
    số và ảnh; số container, seal bị bỏ qua."""

    plate_no: str
    photo_ids: list[int]
    container_number: str | None = None
    seal_no: str | None = None
    # Lý do cho qua khi ảnh không cho thấy biển số đã nhập; None là không cho qua.
    plate_override_reason: str | None = None


@dataclass(frozen=True, slots=True)
class GateOutStatusView:
    """Dữ liệu G4 đọc cho một lượt đã vào cổng. Có biển số lúc gate-in (dữ liệu cá
    nhân, NFR-17): chỉ GATE đọc được, chỉ trả ở đây.

    `expected_seal`: seal của container ("" khi không có). `deliver_ok`,
    `deliver_reasons`: điều kiện giao của container (xe hạ hàng: True, rỗng).
    `order_code`, `order_done`: lệnh lấy ra của xe lấy hàng (xe hạ hàng: None, None).
    `blocker`: điều chặn gate-out xe lấy hàng (UX-DR47), None khi không có gì chặn
    hoặc lượt đã ra cổng."""

    code: str
    status: TruckVisitStatus
    kind: TransactionKind
    container_number: str
    container_number_display: str
    expected_seal: str
    plate_no_in: str
    gated_in_at: datetime | None
    lane_in: str | None
    gated_out_at: datetime | None
    lane_out: str | None
    deliver_ok: bool
    deliver_reasons: list[str]
    order_code: str | None
    order_done: bool | None
    blocker: GateOutBlocker | None


@dataclass(frozen=True, slots=True)
class GateOutResultView:
    """Kết quả xác nhận gate-out (không biển số): giờ vào/ra cổng để giao diện tính thời
    gian xe trong cảng, làn ra."""

    code: str
    status: TruckVisitStatus
    kind: TransactionKind
    gated_in_at: datetime | None
    gated_out_at: datetime
    lane_out: str


@dataclass(frozen=True, slots=True)
class GateOutHoldView:
    """Kết quả "Cho xe chờ" ở làn OUT: mã lượt, loại lần thử đang mở, mã làn."""

    code: str
    kind: LaneAttemptKind
    lane: str


@dataclass(frozen=True, slots=True)
class _PickupCheck:
    """Lệnh lấy ra và điều kiện giao của xe lấy hàng lúc gate-out: `progress` của lệnh
    cổng (None khi lượt không còn lệnh), `container` khi đã đọc điều kiện giao (có khóa:
    lệnh chưa xong thì không đọc), điều chặn."""

    progress: operations_services.GateOrderProgress | None
    order_done: bool
    deliver_ok: bool
    deliver_reasons: list[str]
    blocker: GateOutBlocker | None
    container: Container | None


def _pickup_check(
    visit: TruckVisit,
    row: GateTransaction,
    *,
    lock: bool,
) -> _PickupCheck:
    """Điều chặn gate-out của xe lấy hàng, theo thứ tự: lệnh lấy ra (`gate_order`) chưa
    `DONE` thì `PICKUP_NOT_DONE`; rồi điều kiện giao của container
    (`containers.services.container_eligibility`). `lock`: chỉ khi lệnh đã xong, khóa
    block (`operations.lock_container_facts`) rồi dòng Container `FOR UPDATE` trước khi
    đọc điều kiện giao (AD-8 nói `FOR SHARE`; `FOR UPDATE` mạnh hơn, như các đường khác
    của gate). Không khóa: luôn đọc điều kiện giao trên dòng Container đã nạp của giao
    dịch (G4 chỉ đọc)."""
    progress = (
        None
        if visit.gate_order_id is None
        else operations_services.gate_order_progress(visit.gate_order_id)
    )
    order_done = progress is not None and progress.status is OrderStatus.DONE
    order_code = None if progress is None else progress.order_code
    container = None
    deliver_ok = False
    reasons: list[str] = []
    if lock and order_done:
        operations_services.lock_container_facts(row.container_id)
        container = containers_services.lock_container(row.container_id)
    elif not lock:
        # G4 thấy chip điều kiện giao hiện tại kể cả khi lệnh chưa xong.
        container = row.container
    if container is not None:
        eligibility = containers_services.container_eligibility(container)
        deliver_ok = eligibility.deliver_ok
        reasons = [reason.message for reason in eligibility.deliver_reasons]
    return _PickupCheck(
        progress=progress,
        order_done=order_done,
        deliver_ok=deliver_ok,
        deliver_reasons=reasons,
        blocker=gate_out_rules.blocker(
            order_code=order_code,
            order_done=order_done,
            deliver_ok=deliver_ok,
            deliver_reasons=reasons,
        ),
        container=container,
    )


def _gate_out_lane_required(lane: catalog_services.LaneView | None) -> None:
    if lane is None or lane.direction is not lane_rules.LaneDirection.OUT:
        raise DomainError(ErrorCode.GATE_LANE_REQUIRED, gate_out_rules.LANE_REQUIRED)


def gate_out_status(code: str) -> GateOutStatusView:
    """Dữ liệu G4 của lượt (GET /api/gate/truck-visits/{code}/gate-out; chỉ GATE). Chỉ
    đọc, không khóa, trong một snapshot. Không có lượt: 404; lượt chưa vào cổng: 409
    `TRUCK_VISIT_NOT_OPEN` ("LX-… chưa gate-in. Xe cần vào làn IN trước."); lượt đã ra
    cổng vẫn trả 200 (không có điều chặn)."""
    wanted = rules.normalize_truck_visit_code(code)
    with _snapshot():
        visit = TruckVisit.objects.filter(code=wanted).first()
        if visit is None:
            raise DomainError(ErrorCode.NOT_FOUND)
        status = TruckVisitStatus(visit.status)
        if problem := gate_out_rules.read_problem(visit.code, status):
            raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
        row = GateTransaction.objects.select_related("container").get(
            pk=visit.transaction_id,
        )
        kind = TransactionKind(row.kind)
        deliver_ok = True
        deliver_reasons: list[str] = []
        order_code = None
        order_done = None
        blocker = None
        if kind in rules.PICKUP_KINDS:
            check = _pickup_check(visit, row, lock=False)
            deliver_ok = check.deliver_ok
            deliver_reasons = check.deliver_reasons
            order_code = None if check.progress is None else check.progress.order_code
            order_done = check.order_done
            if status is TruckVisitStatus.GATED_IN:
                blocker = check.blocker
        number = row.container.number
        return GateOutStatusView(
            code=visit.code,
            status=status,
            kind=kind,
            container_number=number,
            container_number_display=format_number_display(number),
            expected_seal=row.container.seal_no,
            plate_no_in=visit.plate_no,
            gated_in_at=visit.gated_in_at,
            lane_in=visit.lane_in or None,
            gated_out_at=visit.gated_out_at,
            lane_out=visit.lane_out or None,
            deliver_ok=deliver_ok,
            deliver_reasons=deliver_reasons,
            order_code=order_code,
            order_done=order_done,
            blocker=blocker,
        )


def _lock_gate_out_photos(visit: TruckVisit, photo_ids: list[int]) -> list[int]:
    """Khóa các ảnh của lần gate-out (ngay sau dòng TruckVisit) và gắn chính thức
    (`confirmed_at`). Chỉ ảnh của lượt mà chưa gắn chính thức mới tính (ảnh gate-in đã
    gắn lúc xác nhận gate-in): rỗng, hoặc có id không phải ảnh mới của lượt, là 422
    `PHOTO_REQUIRED`."""
    wanted = list(dict.fromkeys(photo_ids))
    fresh = set(
        GatePhoto.objects.select_for_update()
        .filter(truck_visit=visit, pk__in=wanted, confirmed_at__isnull=True)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    if gate_in_rules.photos_problem(wanted, fresh):
        raise DomainError(ErrorCode.PHOTO_REQUIRED, gate_out_rules.PHOTO_REQUIRED)
    GatePhoto.objects.filter(pk__in=wanted).update(confirmed_at=_db_now_expr())
    return wanted


def _gate_out_mismatch(fields: list[str]) -> DomainError:
    """409 `GATE_OUT_MISMATCH`, `fields` nêu trường lệch."""
    return DomainError(
        ErrorCode.GATE_OUT_MISMATCH,
        gate_out_rules.mismatch_message(fields),
        fields=gate_out_rules.mismatch_fields(fields),
    )


def _container_departs(
    actor: Actor,
    container_id: int,
    progress: operations_services.GateOrderProgress,
) -> None:
    """Container của xe lấy hàng rời cảng qua cổng (dòng Container đã khóa sau block):
    `ON_TRUCK → DEPARTED` (`exit_via GATE`, `containers.services.set_stage`),
    OperationEvent `GATE_OUT` (`cause ORDER`, `order_kind YARD_OUT`, RTG của lệnh lấy
    ra `progress`). Gate-out xe lấy hàng và đóng lượt xe lấy hàng mà container đã lên
    xe (retro Epic 5 A5) dùng chung."""
    container = containers_services.set_stage(
        container_id,
        Stage.DEPARTED,
        exit_via=ExitVia.GATE,
    )
    audit_services.record_event(
        actor,
        kind=EventKind.GATE_OUT,
        cause=EventCause.ORDER,
        container_id=container.pk,
        container_number=container.number,
        order=EventOrder(
            order_id=progress.order_id,
            order_kind=OrderKind.YARD_OUT.value,
            equipment_id=progress.rtg_id,
        ),
    )


def _pickup_departs(
    actor: Actor,
    visit: TruckVisit,
    row: GateTransaction,
) -> int:
    """Bước 6 của gate-out xe lấy hàng: lệnh lấy ra chưa `DONE` là 409
    `PICKUP_NOT_DONE`; khóa block rồi Container, chưa đủ điều kiện giao là 409
    `CONTAINER_HELD` (câu UX-DR47). Đủ: `_container_departs`. Trả id lệnh lấy ra."""
    check = _pickup_check(visit, row, lock=True)
    if check.blocker is not None:
        code = (
            ErrorCode.PICKUP_NOT_DONE
            if check.blocker.code is gate_out_rules.GateOutBlockerCode.PICKUP_NOT_DONE
            else ErrorCode.CONTAINER_HELD
        )
        raise DomainError(code, check.blocker.message)
    assert check.progress is not None  # Lệnh đã DONE.
    assert check.container is not None  # Đã đọc điều kiện giao trong khóa.
    _container_departs(actor, check.container.pk, check.progress)
    return check.progress.order_id


def confirm_gate_out_core(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    confirmation: GateOutConfirmation,
    plate_check: PlateCheck,
) -> GateOutResultView:
    """GATE xác nhận gate-out (POST /api/gate/truck-visits/{code}/gate-out).

    Chạy dưới `SET LOCAL lock_timeout` như gate-in. Thứ tự (bị từ chối ở bước nào cũng
    không ghi gì):
    1. `lane` không phải làn hướng ra: 409 `GATE_LANE_REQUIRED` ("Chọn làn OUT để
       gate-out.");
    2. khóa dòng TruckVisit (404 khi không có); lượt `GATED_OUT`: 409
       `TRUCK_VISIT_NOT_OPEN` ("LX-… đã gate-out lúc HH:MM.", giờ Việt Nam); lượt khác
       `GATED_IN`: 409 `TRUCK_VISIT_NOT_OPEN` ("LX-… chưa gate-in…");
    3. làm sạch biển số (422 `VALIDATION_ERROR`); khác biển số lúc gate-in: 409
       `GATE_OUT_MISMATCH`, `fields.plate_no`;
    4. xe lấy hàng: làm sạch số container (bắt buộc) và seal (422); số container khác
       giao dịch, hoặc seal khác seal của container (chỉ so khi container có seal): 409
       `GATE_OUT_MISMATCH`, `fields` nêu trường lệch. Xe hạ hàng bỏ qua hai trường này;
    5. khóa ảnh trong `photo_ids`: ít nhất một, mọi ảnh của lượt và chưa gắn chính thức
       (ảnh gate-in không tính), sai thì 422 `PHOTO_REQUIRED`; gắn chính thức. Ảnh không
       cho thấy biển số đã nhập (`plate_check`) mà thiếu `plate_override_reason`: 409
       `PLATE_NOT_VERIFIED`; có lý do thì đi tiếp, lý do vào nhật ký ở bước 8;
    6. xe lấy hàng: `_pickup_departs` (lệnh chưa xong: 409 `PICKUP_NOT_DONE`; bị giữ:
       409 `CONTAINER_HELD`; đủ: container `DEPARTED` qua cổng, OperationEvent
       `GATE_OUT`). Xe hạ hàng không kiểm lệnh hay điều kiện giao, không ghi
       OperationEvent (container của nó ở lại bãi);
    7. mọi LaneAttempt `OPEN` của lượt → `RESOLVED`;
    8. lượt `GATED_OUT`, `gated_out_at` giờ CSDL, `lane_out` mã làn; nhật ký
       `GATE_OUT_CONFIRM` (không dữ liệu cá nhân).
    Thứ tự khóa: TruckVisit → GatePhoto → block → Container (`common/locks.py`).
    """
    require_transaction()
    _set_gate_in_lock_timeout()
    _gate_out_lane_required(lane)
    assert lane is not None  # `_gate_out_lane_required` đã kiểm.
    visit = _lock_truck_visit(code)
    if problem := gate_out_rules.confirm_problem(
        visit.code,
        TruckVisitStatus(visit.status),
        visit.gated_out_at,
    ):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
    row = GateTransaction.objects.select_related("container").get(
        pk=visit.transaction_id,
    )
    kind = TransactionKind(row.kind)
    pickup = kind in rules.PICKUP_KINDS
    plate, errors = gate_out_rules.clean_plate(confirmation.plate_no)
    if plate is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if gate_out_rules.plate_mismatch(plate, plate_no_in=visit.plate_no):
        raise _gate_out_mismatch([gate_out_rules.PLATE_NO])
    if pickup:
        entry, errors = gate_out_rules.clean_cargo(
            container_number=confirmation.container_number,
            seal_no=confirmation.seal_no,
        )
        if entry is None:
            raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
        if mismatched := gate_out_rules.cargo_mismatches(
            entry,
            container_number=row.container.number,
            expected_seal=row.container.seal_no,
        ):
            raise _gate_out_mismatch(mismatched)
    photo_ids = _lock_gate_out_photos(visit, confirmation.photo_ids)
    plate_reason = _plate_override_reason(
        plate_check,
        confirmation.plate_no,
        confirmation.plate_override_reason,
    )
    order_id = _pickup_departs(actor, visit, row) if pickup else None
    _resolve_open_attempts(visit)
    now = _db_now()
    visit.status = TruckVisitStatus.GATED_OUT.value
    visit.gated_out_at = now
    visit.lane_out = lane.code
    visit.updated_at = now
    visit.save(update_fields=["status", "gated_out_at", "lane_out", "updated_at"])
    audit_services.record(
        actor,
        action=ACTION_GATE_OUT_CONFIRM,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before={"status": TruckVisitStatus.GATED_IN.value},
        after=gate_out_rules.confirm_audit(
            transaction_id=row.pk,
            container_id=row.container_id,
            kind=kind,
            lane=lane.code,
            photo_ids=photo_ids,
            order_id=order_id,
            photo_check=plate_check.status,
        ),
        reason=plate_reason,
    )
    return GateOutResultView(
        code=visit.code,
        status=TruckVisitStatus.GATED_OUT,
        kind=kind,
        gated_in_at=visit.gated_in_at,
        gated_out_at=now,
        lane_out=lane.code,
    )


@entrypoint
def confirm_gate_out(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
    confirmation: GateOutConfirmation,
    plate_check: PlateCheck,
) -> GateOutResultView:
    """Vỏ `@entrypoint` của `confirm_gate_out_core`."""
    return confirm_gate_out_core(actor, code, lane, confirmation, plate_check)


def hold_at_gate_out_core(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
) -> GateOutHoldView:
    """GATE bấm "Cho xe chờ" ở làn OUT (POST /api/gate/truck-visits/{code}/gate-out/
    hold) khi xe lấy hàng chưa gate-out được.

    Thứ tự (bị từ chối ở bước nào cũng không ghi gì), dưới `SET LOCAL lock_timeout`:
    1. `lane` không phải làn hướng ra: 409 `GATE_LANE_REQUIRED`;
    2. khóa dòng TruckVisit (404); lượt không `GATED_IN`, hoặc là xe hạ hàng: 409
       `TRUCK_VISIT_NOT_OPEN`;
    3. đọc điều chặn như bước 6 của gate-out (`_pickup_check`, cùng khóa block rồi
       Container): lệnh lấy ra chưa xong là loại `PICKUP_NOT_DONE`, container chưa đủ
       điều kiện giao là `HELD`; không có gì chặn: 409 `NO_MISMATCH`;
    4. dòng `OPEN` của loại chặn kia (điều chặn đã đổi từ lần bấm trước) thành
       `DISMISSED`; mở LaneAttempt loại đó ở làn hiện tại; đã có dòng `OPEN` cùng loại
       thì giữ, chỉ chuyển nó sang làn này;
    5. dòng vừa mở: nhật ký `LANE_ATTEMPT_OPEN` (loại, làn, id).
    Lượt vẫn `GATED_IN`; không mở Alert.
    """
    require_transaction()
    _set_gate_in_lock_timeout()
    _gate_out_lane_required(lane)
    assert lane is not None  # `_gate_out_lane_required` đã kiểm.
    visit = _lock_truck_visit(code)
    row = GateTransaction.objects.select_related("container").get(
        pk=visit.transaction_id,
    )
    if problem := gate_out_rules.hold_problem(
        visit.code,
        TransactionKind(row.kind),
        TruckVisitStatus(visit.status),
        visit.gated_out_at,
    ):
        raise DomainError(ErrorCode.TRUCK_VISIT_NOT_OPEN, problem)
    blocker = _pickup_check(visit, row, lock=True).blocker
    if blocker is None:
        raise DomainError(ErrorCode.NO_MISMATCH, gate_out_rules.NO_BLOCKER)
    kind = gate_out_rules.hold_kind(blocker.code)
    # Điều chặn đã đổi từ lần bấm trước: dòng loại kia không còn đúng, bỏ khỏi danh
    # sách (`DISMISSED`, không phải `RESOLVED`: RESOLVED hiện là đã xong 10 phút).
    _open_attempts(visit).filter(
        kind__in=[k.value for k in gate_out_rules.HOLD_KINDS if k is not kind],
    ).update(status=LaneAttemptStatus.DISMISSED.value, closed_at=_db_now_expr())
    attempt = _open_attempts(visit).filter(kind=kind.value).first()
    if attempt is None:
        attempt = LaneAttempt.objects.create(
            truck_visit=visit,
            lane=lane.code,
            kind=kind.value,
            status=LaneAttemptStatus.OPEN.value,
        )
        audit_services.record(
            actor,
            action=ACTION_LANE_ATTEMPT_OPEN,
            object_type=AUDIT_OBJECT_TRUCK_VISIT,
            object_id=visit.pk,
            object_code=visit.code,
            after=gate_in_rules.lane_attempt_audit(
                lane_attempt_id=attempt.pk,
                kind=kind,
                lane=lane.code,
            ),
        )
    elif attempt.lane != lane.code:
        attempt.lane = lane.code
        attempt.save(update_fields=["lane"])
    return GateOutHoldView(code=visit.code, kind=kind, lane=lane.code)


@entrypoint
def hold_at_gate_out(
    actor: Actor,
    code: str,
    lane: catalog_services.LaneView | None,
) -> GateOutHoldView:
    """Vỏ `@entrypoint` của `hold_at_gate_out_core`."""
    return hold_at_gate_out_core(actor, code, lane)


# ---------------------------------------------------------------------------
# Lượt xe cho Điều độ/Quản trị và Quản lý (D6), che dữ liệu cá nhân theo vai trò, dọn
# dữ liệu cá nhân quá hạn (AD-10, AD-18, AD-21, NFR-17; story 5.10 phần A).
# ---------------------------------------------------------------------------

ACTION_TRUCK_VISIT_VIEW_FULL = "TRUCK_VISIT_VIEW_FULL"
# Mỗi lần dọn dữ liệu cá nhân xét tối đa chừng này lượt; phần còn lại để lần sau.
PERSONAL_DATA_PURGE_BATCH = 500


@dataclass(frozen=True, slots=True)
class TruckVisitMonitorItem:
    """Một dòng danh sách lượt xe D6. Không biển số, tên tài xế hay ảnh nên giống nhau
    ở mọi vai trò. `waiting`: lượt có lần thử ở làn `OPEN` ("Xe đang chờ")."""

    code: str
    status: TruckVisitStatus
    kind: TransactionKind
    container_number: str
    container_number_display: str
    company_name: str
    lane_in: LaneRef | None
    lane_out: LaneRef | None
    gated_in_at: datetime | None
    gated_out_at: datetime | None
    waiting: bool


@dataclass(frozen=True, slots=True)
class TruckVisitMonitorPage:
    items: list[TruckVisitMonitorItem]
    # Tổng số lượt khớp lọc (mọi trang).
    count: int


@dataclass(frozen=True, slots=True)
class TruckVisitPhotoRef:
    """Một ảnh đã xác nhận của lượt cho D6: chỉ id, nguồn, giờ nhận (file tải qua
    `open_photo_file`, có nhật ký "xem đầy đủ" riêng)."""

    id: int
    source: PhotoSource
    captured_at: datetime


@dataclass(frozen=True, slots=True)
class TruckVisitLaneAttemptRef:
    """Một lần thử ở làn của lượt cho D6 (không dữ liệu cá nhân)."""

    id: int
    kind: LaneAttemptKind
    status: LaneAttemptStatus
    lane: str
    lane_label: str
    lane_direction: lane_rules.LaneDirection
    created_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True, slots=True)
class TruckVisitMonitorView:
    """Chi tiết lượt xe D6: đủ trường của `TruckVisitView`, thêm dữ liệu cá nhân theo
    vai trò và các lần thử ở làn.

    Điều độ/Quản trị (`personal_data_hidden` False): `plate_no` đầy đủ, `driver_name`,
    `photos` (ảnh đã xác nhận, cũ nhất trước). Quản lý (`personal_data_hidden` True):
    `plate_no` bản che (`plate_masked` True), `driver_name` và `photos` None. Chưa nhập
    biển số / tên tài xế thì None (và `plate_masked` False).

    `closed_at`, `close_reason` (retro Epic 5 A5): lúc và lý do Điều độ/Quản trị đóng
    lượt; None khi lượt chưa đóng. Chỉ D6 có lý do (K3 chỉ thấy trạng thái)."""

    code: str
    status: TruckVisitStatus
    created_at: datetime
    transaction: TransactionView
    gated_in_at: datetime | None
    lane_in: LaneRef | None
    gated_out_at: datetime | None
    lane_out: LaneRef | None
    slot: BlockBay | None
    closed_at: datetime | None
    close_reason: str | None
    plate_no: str | None
    plate_masked: bool
    driver_name: str | None
    photos: list[TruckVisitPhotoRef] | None
    personal_data_hidden: bool
    lane_attempts: list[TruckVisitLaneAttemptRef]


def list_truck_visits_monitor(
    *,
    status: TruckVisitStatus | None = None,
    limit: int,
    offset: int = 0,
) -> TruckVisitMonitorPage:
    """Một trang lượt xe D6 (GET /api/truck-visits/monitor), mọi doanh nghiệp, mới nhất
    trước (`created_at` rồi `id` giảm); `status` None thì mọi trạng thái. Hai câu SQL
    dù bao nhiêu dòng (trang kèm giao dịch, doanh nghiệp, container qua join và cờ
    "đang chờ" qua EXISTS; đếm). Chỉ đọc, không ghi nhật ký (dòng không có dữ liệu cá
    nhân).

    `limit` (>= 1) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng là lỗi
    lập trình.
    """
    if limit < 1 or offset < 0:
        msg = f"limit phải >= 1 và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    queryset = TruckVisit.objects.all()
    if status is not None:
        queryset = queryset.filter(status=TruckVisitStatus(status).value)
    waiting = Exists(
        LaneAttempt.objects.filter(
            truck_visit=OuterRef("pk"),
            status=LaneAttemptStatus.OPEN.value,
        ),
    )
    rows = list(
        queryset.select_related("transaction__company", "transaction__container")
        .annotate(waiting=waiting)
        .order_by("-created_at", "-id")[offset : offset + limit],
    )
    return TruckVisitMonitorPage(
        items=[_monitor_item(row) for row in rows],
        count=queryset.count(),
    )


def _monitor_item(visit: TruckVisit) -> TruckVisitMonitorItem:
    """`visit` đã nạp `transaction__company`, `transaction__container` và chú thích
    `waiting`."""
    row = visit.transaction
    number = row.container.number
    return TruckVisitMonitorItem(
        code=visit.code,
        status=TruckVisitStatus(visit.status),
        kind=TransactionKind(row.kind),
        container_number=number,
        container_number_display=format_number_display(number),
        company_name=row.company.name,
        lane_in=_lane_ref(visit.lane_in),
        lane_out=_lane_ref(visit.lane_out),
        gated_in_at=visit.gated_in_at,
        gated_out_at=visit.gated_out_at,
        waiting=bool(visit.waiting),  # type: ignore[attr-defined]
    )


def _monitor_attempts(visit: TruckVisit) -> list[TruckVisitLaneAttemptRef]:
    """Mọi lần thử ở làn của lượt, mới nhất trước."""
    attempts = LaneAttempt.objects.filter(truck_visit=visit).order_by(
        "-created_at",
        "-id",
    )
    return [
        TruckVisitLaneAttemptRef(
            id=attempt.pk,
            kind=LaneAttemptKind(attempt.kind),
            status=LaneAttemptStatus(attempt.status),
            lane=attempt.lane,
            lane_label=lane_rules.lane_label(attempt.lane),
            lane_direction=lane_rules.lane_direction(attempt.lane),
            created_at=attempt.created_at,
            closed_at=attempt.closed_at,
        )
        for attempt in attempts
    ]


def _confirmed_photos(visit: TruckVisit) -> list[TruckVisitPhotoRef]:
    """Ảnh đã xác nhận của lượt (ảnh nháp chưa là ảnh của lượt), cũ nhất trước."""
    photos = GatePhoto.objects.filter(
        truck_visit=visit,
        confirmed_at__isnull=False,
    ).order_by("captured_at", "id")
    return [
        TruckVisitPhotoRef(
            id=photo.pk,
            source=PhotoSource(photo.source),
            captured_at=photo.captured_at,
        )
        for photo in photos
    ]


def get_truck_visit_monitor_core(
    actor: Actor,
    code: str,
    *,
    role: object,
    poll: bool,
) -> TruckVisitMonitorView:
    """Chi tiết lượt xe D6 (GET /api/truck-visits/{code}/monitor). Mã như
    `get_truck_visit` (bỏ khoảng trắng, không phân biệt hoa thường); không có: 404
    `NOT_FOUND`.

    Dữ liệu cá nhân theo `role` (`personal_data_rules.shows_personal_data`): Điều
    độ/Quản trị (và GATE, dù ma trận quyền chưa cho GATE gọi D6) nhận biển số, tên tài
    xế, ảnh đã xác nhận đầy đủ; vai trò khác (Quản lý) nhận biển số đã che
    (`mask_plate`), không tên tài xế, không ảnh.

    Trả dữ liệu đầy đủ, request không phải poll (`poll` False: lần mở chi tiết, không
    phải lần tự cập nhật mang `X-MIS-Poll: 1`) và có ít nhất một trường cá nhân thật sự
    trả (biển số, tên tài xế, ảnh đã xác nhận) thì ghi nhật ký `TRUCK_VISIT_VIEW_FULL`
    trong transaction của request; `after.fields` chỉ tên các trường đó, không giá trị.
    Bản che, poll và lượt chưa có (hoặc đã bị dọn) dữ liệu cá nhân không ghi gì.
    """
    require_transaction()
    view, visit = _scoped_truck_visit(actor, code)
    full = personal_data_rules.shows_personal_data(role)
    plate = visit.plate_no or None
    if plate is not None and not full:
        plate = personal_data_rules.mask_plate(plate)
    driver = (visit.driver_name or None) if full else None
    photos = _confirmed_photos(visit) if full else None
    returned = [
        name
        for name, value in (
            ("plate_no", plate),
            ("driver_name", driver),
            ("photos", photos),
        )
        if value
    ]
    if full and not poll and returned:
        audit_services.record(
            actor,
            action=ACTION_TRUCK_VISIT_VIEW_FULL,
            object_type=AUDIT_OBJECT_TRUCK_VISIT,
            object_id=visit.pk,
            object_code=visit.code,
            after=personal_data_rules.view_full_audit(returned),
        )
    return TruckVisitMonitorView(
        code=view.code,
        status=view.status,
        created_at=view.created_at,
        transaction=view.transaction,
        gated_in_at=view.gated_in_at,
        lane_in=view.lane_in,
        gated_out_at=view.gated_out_at,
        lane_out=view.lane_out,
        slot=view.slot,
        closed_at=visit.closed_at,
        close_reason=visit.close_reason or None,
        plate_no=plate,
        plate_masked=plate is not None and not full,
        driver_name=driver,
        photos=photos,
        personal_data_hidden=not full,
        lane_attempts=_monitor_attempts(visit),
    )


@entrypoint
def get_truck_visit_monitor(
    actor: Actor,
    code: str,
    *,
    role: object,
    poll: bool,
) -> TruckVisitMonitorView:
    """Vỏ `@entrypoint` của `get_truck_visit_monitor_core` (GET có thể ghi nhật ký)."""
    return get_truck_visit_monitor_core(actor, code, role=role, poll=poll)


# ---------------------------------------------------------------------------
# Đóng lượt xe kẹt (retro Epic 5 A5; FR-07), Điều độ/Quản trị trên D6.
# ---------------------------------------------------------------------------

ACTION_TRUCK_VISIT_CLOSE = "TRUCK_VISIT_CLOSE"


def _monitor_without_personal_data(actor: Actor, code: str) -> TruckVisitMonitorView:
    """Chi tiết D6 của lượt, không biển số, tên tài xế hay ảnh (`personal_data_hidden`
    True), không ghi nhật ký "xem đầy đủ": phản hồi của thao tác ghi được lưu lại cho
    Idempotency-Key, nên không mang dữ liệu cá nhân (NFR-17). Màn đọc lại chi tiết."""
    view, visit = _scoped_truck_visit(actor, code)
    return TruckVisitMonitorView(
        code=view.code,
        status=view.status,
        created_at=view.created_at,
        transaction=view.transaction,
        gated_in_at=view.gated_in_at,
        lane_in=view.lane_in,
        gated_out_at=view.gated_out_at,
        lane_out=view.lane_out,
        slot=view.slot,
        closed_at=visit.closed_at,
        close_reason=visit.close_reason or None,
        plate_no=None,
        plate_masked=False,
        driver_name=None,
        photos=None,
        personal_data_hidden=True,
        lane_attempts=_monitor_attempts(visit),
    )


def close_truck_visit_core(
    actor: Actor,
    code: str,
    reason: str | None,
) -> TruckVisitMonitorView:
    """Điều độ/Quản trị đóng một lượt xe kẹt, kèm lý do
    (POST /api/truck-visits/{code}/close; retro Epic 5 A5).

    Thứ tự (bị từ chối ở bước nào cũng không ghi gì):
    1. lý do qua `clean_reason` trước mọi khóa (thiếu: 422 `REASON_REQUIRED`; sai: 422
       `VALIDATION_ERROR` ở `reason`);
    2. khóa dòng TruckVisit (404 khi không có); lượt đã kết thúc (`GATED_OUT`,
       `CLOSED`): 409 `INVALID_TRANSITION`;
    3. khóa dòng GateTransaction (trước Container, như từ chối giao dịch);
    4. lệnh cổng của lượt (nếu có) qua `operations.cancel_gate_order_on_close_core`
       (chỉ khóa WorkOrder; block rồi Container khóa sau, ở đây): chưa bắt đầu thì hủy
       kèm lý do; đang làm
       (`IN_PROGRESS`, hay `SUSPENDED` từ `IN_PROGRESS`): 409 `INVALID_TRANSITION`; đã
       kết thúc thì giữ;
    5. xe lấy hàng mà lệnh lấy ra đã `DONE` và container `ON_TRUCK`: container rời cảng
       qua cổng (`_container_departs`; coi như xe đã chở đi), nhưng lượt không ghi
       `lane_out`/`gated_out_at` (không phải xe ra cổng thật). Trước đó đọc điều kiện
       giao như gate-out (`container_eligibility`): container bị giữ thì 409
       `INVALID_TRANSITION` (Điều độ gỡ giữ trước), không cho rời cảng;
    6. container hạ hàng `EXPECTED` do giao dịch tạo, không còn giao dịch mở khác hay
       lệnh khác chưa kết thúc: `VOID` (`_void_created_visit`, như từ chối giao
       dịch); container lấy hàng còn trong bãi giữ `IN_YARD`;
    7. mọi lần thử ở làn `OPEN` của lượt → `DISMISSED`;
    8. lượt `CLOSED` (`closed_at`, `close_reason`), giao dịch `CLOSED` (rời tập "đang
       mở": Khách hàng đăng ký lại cùng container được);
    9. nhật ký `TRUCK_VISIT_CLOSE` của người đóng, kèm lý do; `before`/`after` có trạng
       thái lượt, giao dịch, lệnh, container (không dữ liệu cá nhân).
    Trả chi tiết D6 không dữ liệu cá nhân (`_monitor_without_personal_data`).
    """
    require_transaction()
    reason = clean_reason(reason)
    visit = _lock_truck_visit(code)
    status = TruckVisitStatus(visit.status)
    if problem := gate_in_rules.close_error(visit.code, status):
        raise DomainError(ErrorCode.INVALID_TRANSITION, problem)
    row = GateTransaction.objects.select_for_update().get(pk=visit.transaction_id)
    closing = None
    if visit.gate_order_id is not None:
        closing = operations_services.cancel_gate_order_on_close_core(
            actor,
            visit.gate_order_id,
            reason,
        )
        if problem := gate_in_rules.close_error(
            visit.code,
            status,
            working_order=closing.order_code if closing.working else None,
        ):
            raise DomainError(ErrorCode.INVALID_TRANSITION, problem)
    operations_services.lock_container_facts(row.container_id)
    container = containers_services.lock_container(row.container_id)
    stage_before = Stage(container.stage)
    if (
        closing is not None
        and closing.status_before is OrderStatus.DONE
        and TransactionKind(row.kind) in rules.PICKUP_KINDS
        and stage_before is Stage.ON_TRUCK
    ):
        eligibility = containers_services.container_eligibility(container)
        if not eligibility.deliver_ok:
            raise DomainError(
                ErrorCode.INVALID_TRANSITION,
                gate_in_rules.close_held_error(
                    visit.code,
                    container.number,
                    [reason.message for reason in eligibility.deliver_reasons],
                ),
            )
        progress = operations_services.gate_order_progress(closing.order_id)
        assert progress is not None  # Lệnh vừa khóa ở trên.
        _container_departs(actor, row.container_id, progress)
    _void_created_visit(row)
    stage_after = Stage(containers_services.lock_container(row.container_id).stage)
    attempt_ids = list(_open_attempts(visit).values_list("pk", flat=True))
    _open_attempts(visit).update(
        status=LaneAttemptStatus.DISMISSED.value,
        closed_at=_db_now_expr(),
    )
    now = clock.now()
    visit.status = TruckVisitStatus.CLOSED.value
    visit.closed_at = now
    visit.close_reason = reason
    visit.updated_at = now
    visit.save(update_fields=["status", "closed_at", "close_reason", "updated_at"])
    row.status = TransactionStatus.CLOSED.value
    row.updated_at = now
    row.save(update_fields=["status", "updated_at"])
    before, after = gate_in_rules.close_audit(
        status=status,
        transaction_id=row.pk,
        container_id=row.container_id,
        container_stage_before=stage_before.value,
        container_stage_after=stage_after.value,
        order_id=None if closing is None else closing.order_id,
        order_status_before=None if closing is None else closing.status_before.value,
        order_status_after=None if closing is None else closing.status_after.value,
        lane_attempt_ids=attempt_ids,
    )
    audit_services.record(
        actor,
        action=ACTION_TRUCK_VISIT_CLOSE,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before=before,
        after=after,
        reason=reason,
    )
    return _monitor_without_personal_data(actor, visit.code)


@entrypoint
def close_truck_visit(
    actor: Actor,
    code: str,
    reason: str | None,
) -> TruckVisitMonitorView:
    """Vỏ `@entrypoint` của `close_truck_visit_core`."""
    return close_truck_visit_core(actor, code, reason)


# ---------------------------------------------------------------------------
# Hoàn tác "Xác nhận gate-in" (story 5.11 phần A; AD-10, AD-11, UX-DR36), GATE ở G3.
# ---------------------------------------------------------------------------

ACTION_GATE_IN_UNDO = "GATE_IN_UNDO"


def _gate_in_original(visit: TruckVisit) -> audit_services.UndoableEvent | None:
    """Sự kiện `GATE_IN` gốc của lần vào cổng hiện tại: OperationEvent mới nhất của
    lệnh cổng có `kind = GATE_IN`, `cause = ORDER` (kèm cờ bị bù); None khi lượt không
    có lệnh cổng hay không có sự kiện."""
    if visit.gate_order_id is None:
        return None
    return audit_services.latest_order_event(
        visit.gate_order_id,
        kind=EventKind.GATE_IN,
        cause=EventCause.ORDER,
    )


def _gate_in_confirmer(visit: TruckVisit) -> int | None:
    """Tài khoản đã xác nhận gate-in dẫn tới lệnh cổng hiện tại (nhật ký
    `GATE_IN_CONFIRM` mới nhất của lượt, `gate_in_rules.confirmer_of`); None khi không
    có (vd. lượt lấy hàng MIS cho vào cổng sau khi chờ ở làn)."""
    entry = audit_services.latest_entry(
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        action=ACTION_GATE_IN_CONFIRM,
    )
    if entry is None:
        return None
    return gate_in_rules.confirmer_of(
        user_id=entry.user_id,
        confirmed_order_id=(entry.after or {}).get("order_id"),
        gate_order_id=visit.gate_order_id,
    )


def _unconfirm_gate_in_photos(visit: TruckVisit) -> None:
    """Bỏ xác nhận các ảnh mà lần "Xác nhận gate-in" đang hoàn tác đã gắn (khóa ngay sau
    dòng TruckVisit, cùng thứ tự với `_lock_confirmed_photos`). Lần đó là nhật ký
    `GATE_IN_CONFIRM` mới nhất của lượt (như `_gate_in_confirmer`): ảnh trong
    `photo_ids` của nhật ký mà `confirmed_at` không sớm hơn thời điểm của nó. Ảnh đã gắn
    từ lần xác nhận trước (vd. xe lấy hàng `HELD` rồi xác nhận lại) giữ nguyên."""
    entry = audit_services.latest_entry(
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        action=ACTION_GATE_IN_CONFIRM,
    )
    if entry is None:
        return
    wanted = (entry.after or {}).get(gate_in_rules.PHOTO_IDS) or []
    photo_ids = list(
        GatePhoto.objects.select_for_update()
        .filter(
            truck_visit=visit,
            pk__in=wanted,
            confirmed_at__gte=entry.occurred_at,
        )
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    if photo_ids:
        GatePhoto.objects.filter(pk__in=photo_ids).update(confirmed_at=None)


def undo_gate_in_core(actor: Actor, code: str) -> TruckVisitView:
    """GATE hoàn tác lần "Xác nhận gate-in" vừa bấm (POST
    /api/truck-visits/{code}/undo). Thao tác bù, không xóa lịch sử.

    Chạy dưới `SET LOCAL lock_timeout` như xác nhận gate-in. Thứ tự:
    1. khóa dòng TruckVisit (404 khi không có); đọc sự kiện `GATE_IN` gốc của lệnh cổng
       (`_gate_in_original`) và người đã xác nhận (`_gate_in_confirmer`);
    2. điều kiện 1-4 (`gate_in_rules.gate_undo_error`): lượt `GATED_IN`, có sự kiện gốc
       chưa bị bù, người gọi là người đã xác nhận, còn trong `MIS_UNDO_WINDOW_SECONDS`
       tính từ `gated_in_at`. Sai: 409 `UNDO_NOT_ALLOWED` kèm câu;
    3. `operations.cancel_gate_order_on_undo_core` (khóa lệnh, block, Container, các
       lệnh đảo phục vụ nó): lệnh cổng chưa bắt đầu và không lệnh đảo phục vụ nó đã bắt
       đầu (sai: 409 `UNDO_NOT_ALLOWED`), rồi hủy lệnh (nhả claim, `clear_leaving`, hủy
       chuỗi đảo chưa bắt đầu, nhật ký `WORK_ORDER_CANCEL`);
    4. OperationEvent `GATE_IN` `cause = UNDO`, `reverses_id` = sự kiện gốc, cùng
       lệnh/thiết bị của sự kiện gốc, tác nhân là người hoàn tác;
    5. lượt `GATED_IN → APPROVED` (chuyển "chỉ qua hoàn tác"): `gate_order`,
       `gated_in_at` rỗng; `lane_in`, biển số, tên tài xế, seal nhập về chuỗi trống như
       trước khi xác nhận. Ảnh mà lần xác nhận này gắn bỏ xác nhận
       (`_unconfirm_gate_in_photos`) để G2 xóa, chụp lại được và lần xác nhận sau gắn
       lại; như mọi ảnh nháp, worker dọn chúng sau
       `MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS` tính từ lúc tải lên. Lần thử ở làn đã đóng, Alert đã xử lý, `Container.stage` giữ
       nguyên;
    6. nhật ký `GATE_IN_UNDO` (`gate_in_rules.undo_audit`, không dữ liệu cá nhân).
    Tất cả trong transaction của `@entrypoint`: bị từ chối ở bước nào cũng không ghi
    gì. Trả lượt như GET /api/truck-visits/{code}.
    """
    require_transaction()
    _set_gate_in_lock_timeout()
    visit = _lock_truck_visit(code)
    status = TruckVisitStatus(visit.status)
    gated_in = status is TruckVisitStatus.GATED_IN
    original = _gate_in_original(visit) if gated_in else None
    if problem := gate_in_rules.gate_undo_error(
        visit.code,
        status,
        original=(
            None
            if original is None
            else gate_in_rules.GateInOriginal(
                event_id=original.id,
                reversed=original.reversed,
            )
        ),
        confirmer_id=_gate_in_confirmer(visit) if gated_in else None,
        actor_id=actor.id if actor.kind is ActorKind.USER else None,
        gated_in_at=visit.gated_in_at,
        now=clock.now(),
        window_seconds=settings.MIS_UNDO_WINDOW_SECONDS,
    ):
        raise DomainError(ErrorCode.UNDO_NOT_ALLOWED, problem)
    assert original is not None  # `gate_undo_error` đã từ chối khi không có.
    assert visit.gate_order_id is not None  # Có sự kiện gốc của lệnh cổng.
    _unconfirm_gate_in_photos(visit)
    assert gate_in_rules.truck_visit_transition_allowed(
        status,
        TruckVisitStatus.APPROVED,
        undo=True,
    )
    container_id = GateTransaction.objects.values_list("container_id", flat=True).get(
        pk=visit.transaction_id,
    )
    undone = operations_services.cancel_gate_order_on_undo_core(
        actor,
        visit.gate_order_id,
    )
    container = containers_services.lock_container(container_id)
    undo_event_id = audit_services.record_event(
        actor,
        kind=EventKind.GATE_IN,
        cause=EventCause.UNDO,
        container_id=container.pk,
        container_number=container.number,
        order=original.order,
        reverses_id=original.id,
    )
    gated_in_at = visit.gated_in_at
    lane_in = visit.lane_in
    visit.status = TruckVisitStatus.APPROVED.value
    visit.gate_order_id = None
    visit.gated_in_at = None
    visit.lane_in = ""
    visit.plate_no = ""
    visit.driver_name = ""
    visit.seal_observed = ""
    visit.updated_at = _db_now()
    visit.save(
        update_fields=[
            "status",
            "gate_order",
            "gated_in_at",
            "lane_in",
            "plate_no",
            "driver_name",
            "seal_observed",
            "updated_at",
        ],
    )
    before, after = gate_in_rules.undo_audit(
        transaction_id=visit.transaction_id,
        container_id=container_id,
        order_id=undone.order_id,
        order_code=undone.order_code,
        order_status_before=undone.status_before.value,
        order_status_after=OrderStatus.CANCELLED.value,
        reverses_id=original.id,
        undo_event_id=undo_event_id,
        gated_in_at=None if gated_in_at is None else gated_in_at.isoformat(),
        lane_in=lane_in,
    )
    audit_services.record(
        actor,
        action=ACTION_GATE_IN_UNDO,
        object_type=AUDIT_OBJECT_TRUCK_VISIT,
        object_id=visit.pk,
        object_code=visit.code,
        before=before,
        after=after,
    )
    return get_truck_visit(actor, visit.code)


@entrypoint
def undo_gate_in(actor: Actor, code: str) -> TruckVisitView:
    """Vỏ `@entrypoint` của `undo_gate_in_core`."""
    return undo_gate_in_core(actor, code)


def personal_data_retention_days() -> int:
    """`MIS_GATE_PERSONAL_DATA_RETENTION_DAYS` đã kiểm. Không phải số nguyên ≥ 1 (0 hay
    số âm sẽ xóa sạch dữ liệu cá nhân ở lần dọn sau, không lấy lại được):
    `ImproperlyConfigured`, không dọn gì."""
    days = settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        msg = (
            "MIS_GATE_PERSONAL_DATA_RETENTION_DAYS phải là số nguyên ≥ 1 (ngày), "
            f"đang là {days!r}."
        )
        raise ImproperlyConfigured(msg)
    return days


def purge_personal_data() -> int:
    """Dọn dữ liệu cá nhân của lượt xe quá `MIS_GATE_PERSONAL_DATA_RETENTION_DAYS` ngày
    (AD-21, NFR-17): xóa ảnh đã xác nhận (dòng xóa trong transaction của người gọi, file
    xóa sau commit), đặt `plate_no`, `driver_name`, `seal_observed` về "". Trả số lượt
    đã dọn. Ảnh nháp (chưa xác nhận) không đụng tới: xe có thể đang ở làn với ảnh vừa
    chụp; ảnh nháp có hạn riêng (`purge_unconfirmed_photos`). Setting không phải số
    nguyên ≥ 1: `ImproperlyConfigured` (`personal_data_retention_days`).

    Chọn lượt có `coalesce(gated_out_at, updated_at)` cũ hơn hạn (so bằng giờ CSDL) mà
    còn biển số, tên tài xế, seal nhập hoặc ảnh đã xác nhận. `updated_at` đóng vai
    `last_activity_at` của AD-21: services đặt tay ở mỗi lần chuyển trạng thái của lượt
    (không thêm cột), nên lượt kẹt `GATED_IN` lâu không hoạt động cũng bị dọn. Không đổi
    `updated_at`, làn hay giờ gate (giữ các CheckConstraint của lượt).

    Hàm lõi: `worker-tasks` gọi trong `common.worker.purge_expired` (đăng ký ở
    `GateConfig.ready()` qua `common.purges`). Mỗi lần tối đa
    `PERSONAL_DATA_PURGE_BATCH` lượt, cũ nhất trước; phần còn lại để lần sau. Thứ tự
    khóa TruckVisit → GatePhoto; bỏ qua lượt đang bị khóa (`SKIP LOCKED`, vd. đang
    gate-out): lần dọn sau xét lại.
    """
    require_transaction()
    retention = timedelta(days=personal_data_retention_days())
    confirmed_photos = GatePhoto.objects.filter(confirmed_at__isnull=False)
    has_personal_data = (
        ~Q(plate_no="")
        | ~Q(driver_name="")
        | ~Q(seal_observed="")
        | Exists(confirmed_photos.filter(truck_visit=OuterRef("pk")))
    )
    visit_ids = list(
        TruckVisit.objects.select_for_update(skip_locked=True)
        .annotate(last_activity_at=Coalesce("gated_out_at", "updated_at"))
        .filter(
            has_personal_data,
            last_activity_at__lt=ExpressionWrapper(
                _db_now_expr() - Value(retention),
                output_field=DateTimeField(),
            ),
        )
        .order_by("last_activity_at", "pk")
        .values_list("pk", flat=True)[:PERSONAL_DATA_PURGE_BATCH],
    )
    if not visit_ids:
        return 0
    photos = list(
        confirmed_photos.select_for_update()
        .filter(truck_visit_id__in=visit_ids)
        .order_by("pk")
        .values_list("pk", "storage_name"),
    )
    if photos:
        GatePhoto.objects.filter(pk__in=[pk for pk, _ in photos]).delete()
    TruckVisit.objects.filter(pk__in=visit_ids).update(
        plate_no="",
        driver_name="",
        seal_observed="",
    )
    for _, storage_name in photos:
        _remove_file_on_commit(storage_name)
    return len(visit_ids)
