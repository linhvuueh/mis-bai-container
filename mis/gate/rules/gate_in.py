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

Biển số, tên tài xế, seal nhập là dữ liệu cá nhân hoặc gần như vậy: chỉ lưu trên
TruckVisit, không đưa vào nhật ký, sổ sự kiện hay log (`confirm_audit` chỉ có id và
mã).

Python thuần: không import django.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mis.catalog.rules import lane as lane_rules
from mis.containers.rules.iso6346 import normalize_number
from mis.gate.rules.transaction import DROP_KINDS
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus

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
    "Lượt xe {code} không xác nhận gate-in được: chỉ lượt hạ hàng đã duyệt, chưa vào "
    "cổng mới xác nhận được."
)
MISMATCH = "{fields} không khớp hồ sơ giao dịch. Kiểm tra lại."
FIELD_LABELS = {CONTAINER_NUMBER: "Số container", SEAL_NO: "Seal"}


class GateInStage(StrEnum):
    """Giai đoạn gate-in của lượt cho G2 (AD-24): chờ bộ tối ưu, đang dùng luật dự
    phòng, đã có ô, không còn ô."""

    WAITING_OPTIMIZER = "WAITING_OPTIMIZER"
    FALLBACK = "FALLBACK"
    PLACED = "PLACED"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"


class PlacementSource(StrEnum):
    """Nguồn ô của lệnh cổng hiển thị ở G2: bộ tối ưu, luật dự phòng, gán tay."""

    MIP = "MIP"
    FALLBACK = "FALLBACK"
    MANUAL = "MANUAL"


class LaneAttemptKind(StrEnum):
    """Loại lần thử ở làn chưa xong (AD-24, "Xe đang chờ"). Story 5.4 phần A chỉ tạo
    `NO_FEASIBLE_SLOT`; các loại khác ở story 5.5, 5.7, 5.8."""

    HELD = "HELD"
    SEAL_MISMATCH = "SEAL_MISMATCH"
    CONTAINER_MISMATCH = "CONTAINER_MISMATCH"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"
    PICKUP_NOT_DONE = "PICKUP_NOT_DONE"


class LaneAttemptStatus(StrEnum):
    """Trạng thái lần thử: `OPEN → RESOLVED` (gate-in/gate-out xong) `| DISMISSED`
    (GATE bỏ khỏi danh sách, story 5.5)."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


_TRANSITIONS: dict[TruckVisitStatus, frozenset[TruckVisitStatus]] = {
    TruckVisitStatus.APPROVED: frozenset(
        {TruckVisitStatus.GATE_IN_PENDING, TruckVisitStatus.GATED_IN},
    ),
    TruckVisitStatus.GATE_IN_PENDING: frozenset(
        {TruckVisitStatus.GATED_IN, TruckVisitStatus.APPROVED},
    ),
    TruckVisitStatus.GATED_IN: frozenset({TruckVisitStatus.GATED_OUT}),
    TruckVisitStatus.GATED_OUT: frozenset(),
}

_LANE_ATTEMPT_TRANSITIONS: dict[LaneAttemptStatus, frozenset[LaneAttemptStatus]] = {
    LaneAttemptStatus.OPEN: frozenset(
        {LaneAttemptStatus.RESOLVED, LaneAttemptStatus.DISMISSED},
    ),
    LaneAttemptStatus.RESOLVED: frozenset(),
    LaneAttemptStatus.DISMISSED: frozenset(),
}


def truck_visit_transition_allowed(
    current: TruckVisitStatus,
    target: TruckVisitStatus,
) -> bool:
    """Lượt xe được chuyển từ `current` sang `target` không."""
    return TruckVisitStatus(target) in _TRANSITIONS[TruckVisitStatus(current)]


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
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi lượt không xác nhận gate-in hạ hàng được
    (loại không phải hạ hàng, hoặc lượt không `APPROVED`); None khi được."""
    if TransactionKind(kind) in DROP_KINDS and (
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
    number = normalize_number(container_number or "")
    if not number:
        errors[CONTAINER_NUMBER] = [REQUIRED]
    seal = normalize_seal(seal_no)
    if seal and (problem := _text_problem(seal, SEAL_OBSERVED_MAX_LENGTH)):
        errors[SEAL_NO] = [problem]
    plate = _clean_text(plate_no).upper()
    if problem := _text_problem(plate, PLATE_NO_MAX_LENGTH):
        errors[PLATE_NO] = [problem]
    driver = _clean_text(driver_name)
    if problem := _text_problem(driver, DRIVER_NAME_MAX_LENGTH):
        errors[DRIVER_NAME] = [problem]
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


def mismatched_fields(
    entry: GateInEntry,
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
    fallback_ready: bool,
    open_no_feasible_slot: bool,
) -> GateInStage | None:
    """`stage` của endpoint trạng thái; None khi lượt chưa từng xác nhận gate-in (409
    `GATE_IN_NOT_STARTED`).

    - `GATED_IN`, `GATED_OUT`: `PLACED`;
    - `GATE_IN_PENDING`: `FALLBACK` khi job đã quá hạn hoặc thất bại (`job_gave_up`)
      hoặc đã có gợi ý dự phòng, không thì `WAITING_OPTIMIZER`;
    - `APPROVED` có `LaneAttempt` `NO_FEASIBLE_SLOT` `OPEN`: `NO_FEASIBLE_SLOT`."""
    status = TruckVisitStatus(status)
    if status in {TruckVisitStatus.GATED_IN, TruckVisitStatus.GATED_OUT}:
        return GateInStage.PLACED
    if status is TruckVisitStatus.GATE_IN_PENDING:
        if job_gave_up or fallback_ready:
            return GateInStage.FALLBACK
        return GateInStage.WAITING_OPTIMIZER
    if open_no_feasible_slot:
        return GateInStage.NO_FEASIBLE_SLOT
    return None


def confirm_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    transaction_id: int,
    container_id: int,
    lane: str,
    photo_ids: list[int],
    order_id: int,
    job_id: int,
) -> dict[str, Any]:
    """`after` của nhật ký `GATE_IN_CONFIRM`: chỉ id và mã, không biển số, tên tài xế
    hay seal nhập (NFR-17)."""
    return {
        "status": TruckVisitStatus.GATE_IN_PENDING.value,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "lane": lane,
        "photo_ids": sorted(photo_ids),
        "order_id": order_id,
        "job_id": job_id,
    }
