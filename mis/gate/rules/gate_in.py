"""Luật gate-in xe hạ hàng (FR-07, FR-09, AD-24; story 5.4 phần A).

- Chuyển trạng thái lượt xe: `truck_visit_transition_allowed` (`APPROVED →
  GATE_IN_PENDING → GATED_IN → GATED_OUT`, `GATE_IN_PENDING → APPROVED` khi không còn
  ô; `APPROVED → GATED_IN` thẳng dành cho lấy hàng, story 5.7).
- Xác nhận gate-in: `confirm_problem` (lượt `APPROVED` và loại hạ hàng), `clean_entry`
  (biển số, tên tài xế, seal nhập), `mismatched_fields` (số container và seal so với
  hồ sơ giao dịch).
- `LaneAttempt` (lần thử ở làn chưa xong): loại theo AD-24 và trạng thái
  `OPEN → RESOLVED | DISMISSED`.
- Endpoint trạng thái: `gate_in_stage`.
- Đóng lượt xe (retro Epic 5 A5): `close_error` (lượt chưa kết thúc, lệnh cổng không
  đang làm), `closed_problem` (G2, G4 báo lượt đã đóng), nhật ký `close_audit`.
- Hoàn tác "Xác nhận gate-in" (story 5.11 phần A): `GATED_IN → APPROVED` là chuyển
  "chỉ qua hoàn tác" (`UNDO_ONLY_VISIT`, `truck_visit_transition_allowed(...,
  undo=True)`), `gate_undo_error` (điều kiện 1-4), nhật ký `undo_audit`.
- Gate-in xe lấy hàng (story 5.7 phần A): `confirm_problem` nhận cả loại lấy hàng,
  `clean_pickup_entry` (biển số, tên tài xế; xe vào rỗng nên không có số container,
  seal), `PickupOutcome` (`GATED_IN` hoặc `HELD`: container chưa đủ điều kiện giao),
  `pickup_confirm_audit`, `resolved_shown_since` (dòng `HELD` vừa đổi sang thành công
  của "Xe đang chờ").
- Lỗi ở làn cổng (story 5.5 phần A): `clean_compared` (số container, seal của "Cho xe
  chờ"), `hold_problem`, `mismatch_kind` (sai số container ưu tiên hơn sai seal),
  `lane_alert_detail`, `lane_alert_data` (Alert MIS mở ở làn), `waiting_since` (đầu ca
  của "Xe đang chờ"), nhật ký `lane_attempt_audit`.

Biển số, tên tài xế, seal nhập là dữ liệu cá nhân hoặc gần như vậy: chỉ lưu trên
TruckVisit, không đưa vào nhật ký, sổ sự kiện hay log (`confirm_audit` chỉ có id và
mã).

Python thuần: không import django.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules import lane as lane_rules
from mis.common.rules.shifts import current_shift
from mis.common.rules.shifts import shift_start
from mis.containers.rules.iso6346 import normalize_number
from mis.containers.rules.visit import AlertKind
from mis.gate.rules.plates import PlateCheckStatus
from mis.gate.rules.transaction import DROP_KINDS
from mis.gate.rules.transaction import PICKUP_KINDS
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionStatus
from mis.gate.rules.transaction import TruckVisitStatus

if TYPE_CHECKING:
    from datetime import datetime

    from mis.common.rules.shifts import ShiftClock

type FieldErrors = dict[str, list[str]]

# Tên trường của body xác nhận gate-in (lỗi 422 và chi tiết 409 trả theo các tên này).
CONTAINER_NUMBER = "container_number"
SEAL_NO = "seal_no"
PLATE_NO = "plate_no"
DRIVER_NAME = "driver_name"
PHOTO_IDS = "photo_ids"

PLATE_NO_MAX_LENGTH = 15
DRIVER_NAME_MAX_LENGTH = 100
SEAL_OBSERVED_MAX_LENGTH = 20
# Mã làn lưu ở TruckVisit.lane_in và LaneAttempt.lane (như `catalog.Lane.code`).
LANE_CODE_MAX_LENGTH = lane_rules.CODE_MAX_LENGTH

REQUIRED = "Bắt buộc nhập."
INVALID_CHARACTER = "Có ký tự không hợp lệ."
TOO_LONG = "Tối đa {limit} ký tự."
NOT_OPEN = (
    "Lượt xe {code} không xác nhận gate-in được: chỉ lượt đã duyệt, chưa vào cổng mới "
    "xác nhận được."
)
# "Xe đang chờ" (story 5.7 phần A): dòng `HELD` vừa đổi sang thành công (`RESOLVED`)
# còn hiện thêm chừng này phút sau khi đóng (UX-DR50).
RESOLVED_SHOWN_MINUTES = 10
MISMATCH = "{fields} không khớp hồ sơ giao dịch. Kiểm tra lại."
FIELD_LABELS = {CONTAINER_NUMBER: "Số container", SEAL_NO: "Seal"}
# "Cho xe chờ" (story 5.5 phần A).
SEAL_OVERRIDE_REASON = "seal_override_reason"
HOLD_NOT_OPEN = (
    "Lượt xe {code} không cho chờ ở làn được: chỉ lượt hạ hàng đã duyệt, chưa vào cổng "
    "mới cho chờ được."
)
NO_MISMATCH = (
    "Số container và seal khớp hồ sơ giao dịch, không có gì để cho xe chờ. Xác nhận "
    "gate-in như thường."
)
# Gate-in hạ hàng khi container đã được ghi nhận trong bãi (sửa tồn bãi, retro Epic 6
# B5).
ALREADY_IN_YARD = (
    "Container {number} đã được ghi nhận ở trong bãi. Báo Điều độ đóng lượt xe {code}."
)
# Đóng lượt xe (retro Epic 5 A5).
VISIT_CLOSED = (
    "Lượt xe {code} đã được Điều độ đóng, không làm tiếp ở cổng được. Khách hàng cần "
    "đăng ký giao dịch mới."
)
CLOSE_FINISHED = "Lượt xe {code} {state}, không đóng được nữa."
CLOSE_FINISHED_STATES = {
    TruckVisitStatus.GATED_OUT: "đã ra cổng",
    TruckVisitStatus.CLOSED: "đã đóng",
}
CLOSE_ORDER_WORKING = (
    "Lệnh {order} của lượt xe {code} đang làm (RTG có thể đang nâng container). Chờ "
    "lệnh xong rồi mới đóng lượt."
)
CLOSE_CONTAINER_HELD = (
    "Container {container} của lượt xe {code} đang bị giữ: {reasons} Đóng lượt sẽ cho "
    "container rời cảng, nên Điều độ cần gỡ giữ container trước rồi mới đóng lượt."
)
LANE_ATTEMPT_CLOSED = (
    "Lần thử ở làn này đã đóng (đã vào cổng hoặc đã bỏ khỏi danh sách)."
)
# Alert MIS mở ở làn cổng: `data.source` (lệnh dọn e2e lọc theo giá trị này).
LANE_ALERT_SOURCE = "LANE"
LANE_ALERT_DETAIL = "{what} ở {lane} ({code})"
LANE_ALERT_WHAT = {
    AlertKind.CONTAINER_MISMATCH: "Sai số container",
    AlertKind.SEAL_MISMATCH: "Sai seal",
}


class GateInStage(StrEnum):
    """Giai đoạn gate-in của lượt cho G2 (AD-24): chờ bộ tối ưu, đang dùng luật dự
    phòng, đã có ô (lấy hàng: đã có lệnh lấy ra), không còn ô, xe lấy hàng chờ ở làn
    vì container chưa đủ điều kiện giao (`HELD`, story 5.7 phần A)."""

    WAITING_OPTIMIZER = "WAITING_OPTIMIZER"
    FALLBACK = "FALLBACK"
    PLACED = "PLACED"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"
    HELD = "HELD"


class PickupOutcome(StrEnum):
    """Kết quả xác nhận gate-in xe lấy hàng (story 5.7 phần A): vào cổng có lệnh lấy
    ra, hoặc chờ ở làn (container chưa đủ điều kiện giao, LaneAttempt `HELD`)."""

    GATED_IN = "GATED_IN"
    HELD = "HELD"


class PlacementSource(StrEnum):
    """Nguồn ô của lệnh cổng hiển thị ở G2: bộ tối ưu, luật dự phòng, gán tay."""

    MIP = "MIP"
    FALLBACK = "FALLBACK"
    MANUAL = "MANUAL"


class LaneAttemptKind(StrEnum):
    """Loại lần thử ở làn chưa xong (AD-24, "Xe đang chờ"): `NO_FEASIBLE_SLOT` (story
    5.4), `SEAL_MISMATCH`/`CONTAINER_MISMATCH` (5.5), `HELD` (5.7: xe lấy hàng mà
    container chưa đủ điều kiện giao), `PICKUP_NOT_DONE` (5.8)."""

    HELD = "HELD"
    SEAL_MISMATCH = "SEAL_MISMATCH"
    CONTAINER_MISMATCH = "CONTAINER_MISMATCH"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"
    PICKUP_NOT_DONE = "PICKUP_NOT_DONE"


# "Xe đang chờ": loại lần thử mà dòng vừa `RESOLVED` còn hiện thêm (dòng "đổi sang
# thành công" của UX-DR50): xe lấy hàng vừa vào cổng (`HELD`, story 5.7) hoặc vừa ra
# cổng sau khi chờ ở làn OUT (`HELD`, `PICKUP_NOT_DONE`, story 5.8).
RESOLVED_SHOWN_KINDS: frozenset[LaneAttemptKind] = frozenset(
    {LaneAttemptKind.HELD, LaneAttemptKind.PICKUP_NOT_DONE},
)


class LaneAttemptStatus(StrEnum):
    """Trạng thái lần thử: `OPEN → RESOLVED` (gate-in/gate-out xong) `| DISMISSED`
    (GATE bỏ khỏi danh sách, story 5.5)."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


class HoldOutcome(StrEnum):
    """Kết quả "Cho xe chờ" (story 5.5 phần A): xe chờ ở làn, lượt vẫn `APPROVED`."""

    HELD_AT_LANE = "HELD_AT_LANE"


# Mọi trạng thái chưa kết thúc còn sang được `CLOSED` (Điều độ/Quản trị đóng lượt xe,
# retro Epic 5 A5); `GATED_OUT` và `CLOSED` là trạng thái cuối.
_TRANSITIONS: dict[TruckVisitStatus, frozenset[TruckVisitStatus]] = {
    TruckVisitStatus.APPROVED: frozenset(
        {
            TruckVisitStatus.GATE_IN_PENDING,
            TruckVisitStatus.GATED_IN,
            TruckVisitStatus.CLOSED,
        },
    ),
    TruckVisitStatus.GATE_IN_PENDING: frozenset(
        {
            TruckVisitStatus.GATED_IN,
            TruckVisitStatus.APPROVED,
            TruckVisitStatus.CLOSED,
        },
    ),
    TruckVisitStatus.GATED_IN: frozenset(
        {TruckVisitStatus.GATED_OUT, TruckVisitStatus.CLOSED},
    ),
    TruckVisitStatus.GATED_OUT: frozenset(),
    TruckVisitStatus.CLOSED: frozenset(),
}

_LANE_ATTEMPT_TRANSITIONS: dict[LaneAttemptStatus, frozenset[LaneAttemptStatus]] = {
    LaneAttemptStatus.OPEN: frozenset(
        {LaneAttemptStatus.RESOLVED, LaneAttemptStatus.DISMISSED},
    ),
    LaneAttemptStatus.RESOLVED: frozenset(),
    LaneAttemptStatus.DISMISSED: frozenset(),
}


# Chuyển ngược chỉ đi được qua hoàn tác "Xác nhận gate-in" (story 5.11, AD-11); đường
# thường từ chối (như `UNDO_ONLY` của WorkOrder, story 4.11).
UNDO_ONLY_VISIT: frozenset[tuple[TruckVisitStatus, TruckVisitStatus]] = frozenset(
    {(TruckVisitStatus.GATED_IN, TruckVisitStatus.APPROVED)},
)


def truck_visit_transition_allowed(
    current: TruckVisitStatus,
    target: TruckVisitStatus,
    *,
    undo: bool = False,
) -> bool:
    """Lượt xe được chuyển từ `current` sang `target` không. `undo` (lõi hoàn tác
    gate-in, story 5.11): chỉ đúng các cặp trong `UNDO_ONLY_VISIT`; đường thường không
    bao giờ nhận các cặp đó."""
    pair = (TruckVisitStatus(current), TruckVisitStatus(target))
    if undo:
        return pair in UNDO_ONLY_VISIT
    return pair[1] in _TRANSITIONS[pair[0]]


def closed_problem(code: str, status: TruckVisitStatus) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` của G2, G4 khi lượt đã bị Điều độ/Quản trị đóng
    (retro Epic 5 A5): không làm tiếp gì ở cổng. Lượt khác: None."""
    if TruckVisitStatus(status) is TruckVisitStatus.CLOSED:
        return VISIT_CLOSED.format(code=code)
    return None


def close_error(
    code: str,
    status: TruckVisitStatus,
    *,
    working_order: str | None = None,
) -> str | None:
    """Câu 409 `INVALID_TRANSITION` khi Điều độ/Quản trị không đóng được lượt (retro
    Epic 5 A5); None khi được.

    - Lượt đã kết thúc (`GATED_OUT`, `CLOSED`): không đóng lại.
    - Lệnh cổng của lượt đang làm (`working_order`: mã lệnh khi lệnh `IN_PROGRESS`, hay
      `SUSPENDED` tạm dừng khi đang làm; RTG có thể đang nâng container): chờ lệnh
      xong."""
    status = TruckVisitStatus(status)
    if not truck_visit_transition_allowed(status, TruckVisitStatus.CLOSED):
        return CLOSE_FINISHED.format(code=code, state=CLOSE_FINISHED_STATES[status])
    if working_order is not None:
        return CLOSE_ORDER_WORKING.format(code=code, order=working_order)
    return None


def close_held_error(code: str, container: str, reasons: list[str]) -> str:
    """Câu 409 `INVALID_TRANSITION` khi đóng lượt lấy hàng mà container đã lên xe
    (`ON_TRUCK`, sẽ rời cảng) nhưng đang bị giữ theo điều kiện giao như gate-out
    (`CONTAINER_HELD`): Điều độ gỡ giữ trước."""
    text = " ".join(reason.strip() for reason in reasons if reason.strip())
    return CLOSE_CONTAINER_HELD.format(code=code, container=container, reasons=text)


def close_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    status: TruckVisitStatus,
    transaction_id: int,
    container_id: int,
    container_stage_before: str,
    container_stage_after: str,
    order_id: int | None,
    order_status_before: str | None,
    order_status_after: str | None,
    lane_attempt_ids: list[int],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `TRUCK_VISIT_CLOSE` (lý do ở `AuditEntry.reason`):
    trạng thái lượt, giao dịch, lệnh cổng, container; các lần thử ở làn vừa bỏ. Chỉ id
    và trạng thái, không biển số, tên tài xế hay seal nhập (NFR-17)."""
    before: dict[str, Any] = {
        "status": TruckVisitStatus(status).value,
        "transaction_id": transaction_id,
        "transaction_status": TransactionStatus.APPROVED.value,
        "container_id": container_id,
        "container_stage": container_stage_before,
        "order_id": order_id,
        "order_status": order_status_before,
    }
    after: dict[str, Any] = {
        "status": TruckVisitStatus.CLOSED.value,
        "transaction_id": transaction_id,
        "transaction_status": TransactionStatus.CLOSED.value,
        "container_id": container_id,
        "container_stage": container_stage_after,
        "order_id": order_id,
        "order_status": order_status_after,
        "dismissed_lane_attempt_ids": sorted(lane_attempt_ids),
    }
    return before, after


def lane_attempt_transition_allowed(
    current: LaneAttemptStatus,
    target: LaneAttemptStatus,
) -> bool:
    """Lần thử ở làn được chuyển từ `current` sang `target` không."""
    allowed = _LANE_ATTEMPT_TRANSITIONS[LaneAttemptStatus(current)]
    return LaneAttemptStatus(target) in allowed


def confirm_problem(
    code: str,
    kind: TransactionKind,
    status: TruckVisitStatus,
) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi lượt không xác nhận gate-in được (lượt không
    `APPROVED`); None khi được. Hạ hàng và lấy hàng (story 5.7 phần A) đều được; lượt
    lấy hàng đang chờ ở làn (`HELD`) vẫn `APPROVED` nên xác nhận lại được. Lượt đã đóng
    (retro Epic 5 A5): câu riêng `VISIT_CLOSED`."""
    if problem := closed_problem(code, status):
        return problem
    kind = TransactionKind(kind)
    if (kind in DROP_KINDS or kind in PICKUP_KINDS) and (
        TruckVisitStatus(status) is TruckVisitStatus.APPROVED
    ):
        return None
    return NOT_OPEN.format(code=code)


def normalize_seal(raw: str | None) -> str:
    """Seal để so: bỏ mọi khoảng trắng, viết hoa (chỉ khi toàn ASCII, như số
    container); None là chuỗi trống."""
    if raw is None:
        return ""
    joined = "".join(unicodedata.normalize("NFC", raw).split())
    return joined.upper() if joined.isascii() else joined


def _clean_text(raw: str | None) -> str:
    """NFC, bỏ khoảng trắng đầu/cuối, gộp khoảng trắng giữa thành một dấu cách."""
    if raw is None:
        return ""
    return " ".join(unicodedata.normalize("NFC", raw).split())


@dataclass(frozen=True, slots=True)
class GateInEntry:
    """Dữ liệu GATE nhập lúc xác nhận gate-in, đã làm sạch."""

    container_number: str
    seal_observed: str
    plate_no: str
    driver_name: str


def _text_problem(text: str, limit: int) -> str | None:
    if not text:
        return REQUIRED
    if not text.isprintable():
        return INVALID_CHARACTER
    if len(text) > limit:
        return TOO_LONG.format(limit=limit)
    return None


@dataclass(frozen=True, slots=True)
class ComparedEntry:
    """Số container và seal GATE đọc ở cổng, đã làm sạch ("Cho xe chờ", story 5.5)."""

    container_number: str
    seal_observed: str


def _clean_compared(
    container_number: str,
    seal_no: str | None,
    errors: FieldErrors,
) -> tuple[str, str]:
    number = normalize_number(container_number or "")
    if not number:
        errors[CONTAINER_NUMBER] = [REQUIRED]
    seal = normalize_seal(seal_no)
    if seal and (problem := _text_problem(seal, SEAL_OBSERVED_MAX_LENGTH)):
        errors[SEAL_NO] = [problem]
    return number, seal


def clean_compared(
    *,
    container_number: str,
    seal_no: str | None,
) -> tuple[ComparedEntry | None, FieldErrors]:
    """(số container và seal đã làm sạch, lỗi theo trường), như phần tương ứng của
    `clean_entry`. Có lỗi thì dữ liệu là None."""
    errors: FieldErrors = {}
    number, seal = _clean_compared(container_number, seal_no, errors)
    if errors:
        return None, errors
    return ComparedEntry(container_number=number, seal_observed=seal), {}


def clean_entry(
    *,
    container_number: str,
    seal_no: str | None,
    plate_no: str,
    driver_name: str,
) -> tuple[GateInEntry | None, FieldErrors]:
    """(dữ liệu đã làm sạch, lỗi theo trường). Biển số viết hoa, 1-15 ký tự; tên tài
    xế 1-100 ký tự; số container chuẩn hóa như `iso6346.normalize_number`; seal như
    `normalize_seal` (tối đa 20 ký tự, trống được). Có lỗi thì dữ liệu là None."""
    errors: FieldErrors = {}
    number, seal = _clean_compared(container_number, seal_no, errors)
    plate, driver = _clean_people(plate_no, driver_name, errors)
    if errors:
        return None, errors
    return (
        GateInEntry(
            container_number=number,
            seal_observed=seal,
            plate_no=plate,
            driver_name=driver,
        ),
        {},
    )


def clean_plate_no(raw: str | None) -> tuple[str, str | None]:
    """(biển số đã làm sạch, câu lỗi hoặc None): bỏ khoảng trắng thừa, viết hoa, 1-15
    ký tự in được. Dùng chung cho gate-in và gate-out (story 5.8: so với biển số lúc
    gate-in sau cùng cách chuẩn hóa)."""
    plate = _clean_text(raw).upper()
    return plate, _text_problem(plate, PLATE_NO_MAX_LENGTH)


def _clean_people(
    plate_no: str,
    driver_name: str,
    errors: FieldErrors,
) -> tuple[str, str]:
    plate, problem = clean_plate_no(plate_no)
    if problem:
        errors[PLATE_NO] = [problem]
    driver = _clean_text(driver_name)
    if problem := _text_problem(driver, DRIVER_NAME_MAX_LENGTH):
        errors[DRIVER_NAME] = [problem]
    return plate, driver


@dataclass(frozen=True, slots=True)
class PickupEntry:
    """Dữ liệu GATE nhập lúc xác nhận gate-in xe lấy hàng, đã làm sạch (xe vào rỗng:
    không số container, không seal)."""

    plate_no: str
    driver_name: str


def clean_pickup_entry(
    *,
    plate_no: str,
    driver_name: str,
) -> tuple[PickupEntry | None, FieldErrors]:
    """(biển số và tên tài xế đã làm sạch như `clean_entry`, lỗi theo trường). Có lỗi
    thì dữ liệu là None."""
    errors: FieldErrors = {}
    plate, driver = _clean_people(plate_no, driver_name, errors)
    if errors:
        return None, errors
    return PickupEntry(plate_no=plate, driver_name=driver), {}


def mismatched_fields(
    entry: GateInEntry | ComparedEntry,
    *,
    container_number: str,
    seal_no: str | None,
) -> list[str]:
    """Tên các trường nhập lệch hồ sơ giao dịch (`container_number`, `seal_no`), theo
    thứ tự đó; rỗng là khớp. Giao dịch không có seal thì seal nhập phải trống."""
    fields: list[str] = []
    if entry.container_number != normalize_number(container_number):
        fields.append(CONTAINER_NUMBER)
    if entry.seal_observed != normalize_seal(seal_no):
        fields.append(SEAL_NO)
    return fields


def mismatch_message(fields: list[str]) -> str:
    """Câu 409 `GATE_IN_MISMATCH` nêu các trường lệch."""
    return MISMATCH.format(fields=" và ".join(FIELD_LABELS[name] for name in fields))


def photos_problem(photo_ids: list[int], own_photo_ids: set[int]) -> bool:
    """Ảnh của lần xác nhận không hợp lệ: rỗng, hoặc có id không phải ảnh của lượt."""
    return not photo_ids or not set(photo_ids) <= own_photo_ids


def gate_in_stage(
    status: TruckVisitStatus,
    *,
    job_gave_up: bool,
    open_no_feasible_slot: bool,
    open_held: bool = False,
) -> GateInStage | None:
    """`stage` của endpoint trạng thái; None khi lượt chưa từng xác nhận gate-in (409
    `GATE_IN_NOT_STARTED`).

    - `GATED_IN`, `GATED_OUT`: `PLACED` (lấy hàng: đã có lệnh lấy ra);
    - `GATE_IN_PENDING`: `FALLBACK` khi đã thôi chờ bộ tối ưu (`job_gave_up`: job quá
      hạn, thất bại, hay `SUCCEEDED` mà container không có gợi ý MIP), không thì
      `WAITING_OPTIMIZER` (story 7.3 phần A: gợi ý dự phòng tính sẵn không đủ để chuyển
      `FALLBACK`, nên bộ tối ưu trả đúng hạn thì G2 đi thẳng `WAITING_OPTIMIZER →
      PLACED`);
    - `APPROVED` có `LaneAttempt` `NO_FEASIBLE_SLOT` `OPEN`: `NO_FEASIBLE_SLOT`;
    - `APPROVED` có `LaneAttempt` `HELD` `OPEN` (xe lấy hàng chờ ở làn, story 5.7):
      `HELD`."""
    status = TruckVisitStatus(status)
    if status in {TruckVisitStatus.GATED_IN, TruckVisitStatus.GATED_OUT}:
        return GateInStage.PLACED
    if status is TruckVisitStatus.GATE_IN_PENDING:
        if job_gave_up:
            return GateInStage.FALLBACK
        return GateInStage.WAITING_OPTIMIZER
    if open_no_feasible_slot:
        return GateInStage.NO_FEASIBLE_SLOT
    if open_held:
        return GateInStage.HELD
    return None


def confirm_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    transaction_id: int,
    container_id: int,
    lane: str,
    photo_ids: list[int],
    order_id: int,
    job_id: int,
    photo_check: PlateCheckStatus,
) -> dict[str, Any]:
    """`after` của nhật ký `GATE_IN_CONFIRM`: chỉ id và mã, không biển số, tên tài xế
    hay seal nhập (NFR-17). `photo_check`: ảnh có cho thấy đúng biển số đã nhập không
    (cho qua thì lý do ở cột `reason`)."""
    return {
        "status": TruckVisitStatus.GATE_IN_PENDING.value,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "lane": lane,
        "photo_ids": sorted(photo_ids),
        "photo_check": PlateCheckStatus(photo_check).value,
        "order_id": order_id,
        "job_id": job_id,
    }


def pickup_confirm_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    transaction_id: int,
    container_id: int,
    lane: str,
    photo_ids: list[int],
    outcome: PickupOutcome,
    order_id: int | None,
    photo_check: PlateCheckStatus,
) -> dict[str, Any]:
    """`after` của nhật ký `GATE_IN_CONFIRM` của xe lấy hàng (story 5.7 phần A): trạng
    thái lượt sau xác nhận, kết quả (`GATED_IN` | `HELD`), lệnh lấy ra (null khi
    `HELD`). Chỉ id và mã, không biển số hay tên tài xế (NFR-17)."""
    outcome = PickupOutcome(outcome)
    status = (
        TruckVisitStatus.GATED_IN
        if outcome is PickupOutcome.GATED_IN
        else TruckVisitStatus.APPROVED
    )
    return {
        "status": status.value,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "lane": lane,
        "photo_ids": sorted(photo_ids),
        "photo_check": PlateCheckStatus(photo_check).value,
        "outcome": outcome.value,
        "order_id": order_id,
    }


def resolved_shown_since(now: datetime, shift_began: datetime) -> datetime:
    """Mốc đóng sớm nhất của dòng `HELD` `RESOLVED` còn hiện ở "Xe đang chờ": trong
    `RESOLVED_SHOWN_MINUTES` phút gần nhất và không trước đầu ca."""
    return max(now - timedelta(minutes=RESOLVED_SHOWN_MINUTES), shift_began)


# ---------------------------------------------------------------------------
# Lỗi ở làn cổng và "Xe đang chờ" (story 5.5 phần A).
# ---------------------------------------------------------------------------


def hold_problem(
    code: str,
    kind: TransactionKind,
    status: TruckVisitStatus,
) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi lượt không cho chờ ở làn được: chỉ lượt hạ
    hàng `APPROVED` (lượt lấy hàng chờ ở làn qua xác nhận gate-in, story 5.7); None khi
    được. Lượt đã đóng (retro Epic 5 A5): câu riêng `VISIT_CLOSED`."""
    if problem := closed_problem(code, status):
        return problem
    if TransactionKind(kind) in DROP_KINDS and (
        TruckVisitStatus(status) is TruckVisitStatus.APPROVED
    ):
        return None
    return HOLD_NOT_OPEN.format(code=code)


def mismatch_kind(fields: list[str]) -> LaneAttemptKind | None:
    """Loại lần thử ở làn theo các trường lệch (`mismatched_fields`): lệch số container
    là `CONTAINER_MISMATCH` (kể cả khi seal cũng lệch), chỉ lệch seal là
    `SEAL_MISMATCH`; không lệch là None."""
    if CONTAINER_NUMBER in fields:
        return LaneAttemptKind.CONTAINER_MISMATCH
    if SEAL_NO in fields:
        return LaneAttemptKind.SEAL_MISMATCH
    return None


def lane_alert_kind(kind: LaneAttemptKind) -> AlertKind:
    """Loại Alert MIS mở cùng lần thử sai số container / sai seal (cùng tên)."""
    return AlertKind(LaneAttemptKind(kind).value)


def lane_alert_detail(kind: AlertKind, lane_code: str, truck_visit_code: str) -> str:
    """Câu của Alert MIS mở ở làn: "Sai số container ở làn IN 3 (LX-000457)" hoặc "Sai
    seal ở làn IN 3 (LX-000457)". Không có biển số, tên tài xế, số container hay seal
    xe mang."""
    label = lane_rules.lane_label(lane_code)
    return LANE_ALERT_DETAIL.format(
        what=LANE_ALERT_WHAT[AlertKind(kind)],
        lane=label[:1].lower() + label[1:],
        code=truck_visit_code,
    )


def lane_alert_data(truck_visit_code: str, lane_code: str) -> dict[str, Any]:
    """`data` của Alert MIS mở ở làn: mã lượt, mã làn, `source = "LANE"`."""
    return {
        "truck_visit": truck_visit_code,
        "lane": lane_code,
        "source": LANE_ALERT_SOURCE,
    }


def lane_alert_match(truck_visit_code: str) -> dict[str, Any]:
    """Phần `data` nhận ra Alert ở làn của một lượt (bất kể làn nào đã mở)."""
    return {"truck_visit": truck_visit_code, "source": LANE_ALERT_SOURCE}


def waiting_since(now: datetime, clock: ShiftClock) -> datetime:
    """Đầu ca hiện tại: "Xe đang chờ" chỉ gồm lần thử mở từ lúc này."""
    key = current_shift(now, clock)
    return shift_start(key.date, key.shift, clock)


def lane_attempt_audit(
    *,
    lane_attempt_id: int,
    kind: LaneAttemptKind,
    lane: str,
    alert_id: int | None = None,
) -> dict[str, Any]:
    """`after` của nhật ký `LANE_ATTEMPT_OPEN` (kèm `alert_id`) và
    `LANE_ATTEMPT_DISMISS`: chỉ id, loại, mã làn (NFR-17)."""
    after: dict[str, Any] = {
        "lane_attempt_id": lane_attempt_id,
        "kind": LaneAttemptKind(kind).value,
        "lane": lane,
    }
    if alert_id is not None:
        after["alert_id"] = alert_id
    return after


# ---------------------------------------------------------------------------
# Hoàn tác "Xác nhận gate-in" (story 5.11 phần A; AD-11, UX-DR36).
# ---------------------------------------------------------------------------

UNDO_NOT_GATED_IN = (
    "Lượt xe {code} {state}; chỉ hoàn tác được lượt vừa xác nhận gate-in."
)
UNDO_NOT_GATED_IN_STATES = {
    TruckVisitStatus.APPROVED: "chưa vào cổng",
    TruckVisitStatus.GATE_IN_PENDING: "đang chờ ô, chưa vào cổng",
    TruckVisitStatus.GATED_OUT: "đã ra cổng",
    TruckVisitStatus.CLOSED: "đã đóng",
}
UNDO_NO_GATE_IN = "Không tìm thấy lần vào cổng của lượt xe {code} để hoàn tác."
UNDO_GATE_IN_REVERSED = "Lần vào cổng này của lượt xe {code} đã được hoàn tác."
UNDO_NOT_CONFIRMER = "Chỉ người đã xác nhận gate-in lượt xe này mới hoàn tác được."
UNDO_WINDOW_PASSED = "Đã quá thời gian hoàn tác."


@dataclass(frozen=True, slots=True)
class GateInOriginal:
    """Sự kiện `GATE_IN` gốc của lượt (OperationEvent `cause = ORDER` của lệnh cổng):
    id và đã bị bù chưa."""

    event_id: int
    reversed: bool


def gate_undo_error(  # noqa: PLR0913 (đủ dữ kiện của điều kiện 1-4, gọi bằng tên)
    code: str,
    status: TruckVisitStatus,
    *,
    original: GateInOriginal | None,
    confirmer_id: int | None,
    actor_id: int | None,
    gated_in_at: datetime | None,
    now: datetime,
    window_seconds: int,
) -> str | None:
    """Câu 409 `UNDO_NOT_ALLOWED` của điều kiện 1-4 của hoàn tác gate-in, kiểm theo thứ
    tự; None khi đạt (điều kiện về lệnh cổng do `operations` kiểm dưới khóa lệnh):
    1. lượt ở `GATED_IN`;
    2. có sự kiện `GATE_IN` gốc và nó chưa bị bù;
    3. người gọi (`actor_id`) là người đã xác nhận gate-in (`confirmer_id`: tác nhân
       người dùng của nhật ký `GATE_IN_CONFIRM` mới nhất của lượt, khi nhật ký đó dẫn
       tới chính lệnh cổng hiện tại; None khi không có: lượt lấy hàng vào cổng muộn
       qua "Xe đang chờ" do MIS cho vào);
    4. `now - gated_in_at ≤ window_seconds`.
    """
    status = TruckVisitStatus(status)
    if status is not TruckVisitStatus.GATED_IN:
        return UNDO_NOT_GATED_IN.format(
            code=code,
            state=UNDO_NOT_GATED_IN_STATES[status],
        )
    if original is None:
        return UNDO_NO_GATE_IN.format(code=code)
    if original.reversed:
        return UNDO_GATE_IN_REVERSED.format(code=code)
    if actor_id is None or confirmer_id != actor_id:
        return UNDO_NOT_CONFIRMER
    if gated_in_at is None or (now - gated_in_at).total_seconds() > window_seconds:
        return UNDO_WINDOW_PASSED
    return None


def confirmer_of(
    *,
    user_id: int | None,
    confirmed_order_id: object,
    gate_order_id: int | None,
) -> int | None:
    """Người đã xác nhận gate-in dẫn tới lệnh cổng hiện tại: tài khoản người dùng của
    nhật ký `GATE_IN_CONFIRM` mới nhất (`user_id`, None khi tác nhân không phải người
    dùng), khi `after.order_id` của nhật ký đó là lệnh cổng hiện tại của lượt. Lượt lấy
    hàng chờ ở làn (`after.order_id` null) rồi được MIS cho vào cổng: None."""
    if user_id is None or gate_order_id is None:
        return None
    if confirmed_order_id != gate_order_id:
        return None
    return user_id


def undo_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    transaction_id: int,
    container_id: int,
    order_id: int,
    order_code: str,
    order_status_before: str,
    order_status_after: str,
    reverses_id: int,
    undo_event_id: int,
    gated_in_at: str | None,
    lane_in: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `GATE_IN_UNDO`: trạng thái lượt, lệnh cổng (trước:
    trạng thái cũ; sau: đã hủy), sự kiện `GATE_IN` gốc bị bù (`reverses_id`) và
    sự kiện bù; `before` giữ giờ vào cổng (ISO) và làn vào mà hoàn tác xóa khỏi lượt.
    Chỉ id và mã, không biển số, tên tài xế hay seal nhập (NFR-17)."""
    before: dict[str, Any] = {
        "status": TruckVisitStatus.GATED_IN.value,
        "gated_in_at": gated_in_at,
        "lane_in": lane_in,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "order_id": order_id,
        "order_code": order_code,
        "order_status": order_status_before,
    }
    after: dict[str, Any] = {
        "status": TruckVisitStatus.APPROVED.value,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "order_id": order_id,
        "order_code": order_code,
        "order_status": order_status_after,
        "reverses_id": reverses_id,
        "undo_event_id": undo_event_id,
    }
    return before, after
