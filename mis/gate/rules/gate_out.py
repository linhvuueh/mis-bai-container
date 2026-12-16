"""Luật gate-out (FR-07, FR-08, AD-8, UX-DR47; story 5.8 phần A).

- Ai được gate-out: `read_problem` (G4 đọc lượt `GATED_IN`/`GATED_OUT`),
  `confirm_problem` (chỉ lượt `GATED_IN`; lượt đã ra cổng nêu giờ ra, giờ Việt Nam),
  `hold_problem` ("Cho xe chờ" ở làn OUT: chỉ xe lấy hàng `GATED_IN`). Lượt đã bị
  Điều độ đóng (`CLOSED`, retro Epic 5 A5): cả ba báo câu "đã đóng" riêng.
- Đối chiếu ở làn OUT: `clean_plate`, `plate_mismatch` (biển số so với lúc gate-in sau
  cùng cách chuẩn hóa, không tính `-`, `.` và dấu cách); xe lấy hàng thêm
  `clean_cargo` (số container bắt buộc, seal), `cargo_mismatches` (số container so với
  giao dịch, seal so với seal của container khi container có seal).
- Điều gì chặn gate-out xe lấy hàng: `blocker` (lệnh lấy ra chưa xong, rồi container
  chưa đủ điều kiện giao), câu theo UX-DR47; `hold_kind` (loại LaneAttempt của "Cho xe
  chờ" theo blocker).
- Nhật ký `GATE_OUT_CONFIRM`: `confirm_audit` (chỉ id và mã, không biển số).

Xe hạ hàng không bị chặn ở gate-out: container của nó đã ở lại bãi.

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.containers.rules.iso6346 import normalize_number
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.rules.plates import PlateCheckStatus
from mis.gate.rules.transaction import PICKUP_KINDS
from mis.gate.rules.transaction import VIETNAM
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from mis.gate.rules.gate_in import ComparedEntry

type FieldErrors = dict[str, list[str]]

# Tên trường của body xác nhận gate-out (lỗi 422 và chi tiết 409 trả theo các tên này).
PLATE_NO = gate_in_rules.PLATE_NO
CONTAINER_NUMBER = gate_in_rules.CONTAINER_NUMBER
SEAL_NO = gate_in_rules.SEAL_NO

LANE_REQUIRED = "Chọn làn OUT để gate-out."
NOT_GATED_IN = "{code} chưa gate-in. Xe cần vào làn IN trước."
ALREADY_OUT = "{code} đã gate-out lúc {time}."
HOLD_NOT_PICKUP = (
    "{code} là xe hạ hàng: không có gì phải chờ ở làn OUT. Xác nhận gate-out."
)
PICKUP_NOT_DONE = "Lệnh lấy ra {order_code} chưa xong. Container chưa được đặt lên xe."
PICKUP_NOT_DONE_NO_ORDER = "Lệnh lấy ra chưa xong. Container chưa được đặt lên xe."
HELD = "Bị giữ · {reasons} Chưa gate-out được."
NO_BLOCKER = "Không có gì chặn gate-out. Xác nhận gate-out."
PHOTO_REQUIRED = (
    "Cần ít nhất một ảnh mới chụp ở làn OUT của chính lượt này (ảnh gate-in không "
    "tính)."
)
MISMATCH = "{fields} không khớp lượt xe. Kiểm tra lại."
FIELD_LABELS = {
    PLATE_NO: "Biển số",
    CONTAINER_NUMBER: "Số container",
    SEAL_NO: "Seal",
}
FIELD_MESSAGES = {
    PLATE_NO: "Khác biển số lúc gate-in.",
    CONTAINER_NUMBER: "Không khớp hồ sơ giao dịch.",
    SEAL_NO: "Không khớp seal của container.",
}
TIME_FORMAT = "%H:%M"


class GateOutBlockerCode(StrEnum):
    """Điều chặn gate-out xe lấy hàng (UX-DR47): lệnh lấy ra chưa xong (container chưa
    lên xe), container chưa đủ điều kiện giao (bị giữ)."""

    PICKUP_NOT_DONE = "PICKUP_NOT_DONE"
    CONTAINER_HELD = "CONTAINER_HELD"


@dataclass(frozen=True, slots=True)
class GateOutBlocker:
    """Một điều chặn gate-out: mã và câu tiếng Việt cho dải chặn của G4."""

    code: GateOutBlockerCode
    message: str


def gated_out_time(at: datetime) -> str:
    """Giờ ra cổng `HH:MM` theo giờ Việt Nam."""
    return at.astimezone(VIETNAM).strftime(TIME_FORMAT)


def _status_problem(
    code: str,
    status: TruckVisitStatus,
    gated_out_at: datetime | None,
) -> str | None:
    status = TruckVisitStatus(status)
    if status is TruckVisitStatus.GATED_IN:
        return None
    if problem := gate_in_rules.closed_problem(code, status):
        return problem
    if status is TruckVisitStatus.GATED_OUT and gated_out_at is not None:
        return ALREADY_OUT.format(code=code, time=gated_out_time(gated_out_at))
    return NOT_GATED_IN.format(code=code)


def read_problem(code: str, status: TruckVisitStatus) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi G4 không đọc được lượt: chỉ lượt `GATED_IN`
    hoặc `GATED_OUT` (đã ra cổng vẫn đọc được); None khi được. Lượt đã đóng (retro Epic
    5 A5): câu riêng `gate_in.VISIT_CLOSED`."""
    if problem := gate_in_rules.closed_problem(code, status):
        return problem
    if TruckVisitStatus(status) in {
        TruckVisitStatus.GATED_IN,
        TruckVisitStatus.GATED_OUT,
    }:
        return None
    return NOT_GATED_IN.format(code=code)


def confirm_problem(
    code: str,
    status: TruckVisitStatus,
    gated_out_at: datetime | None,
) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi lượt không gate-out được: đã ra cổng ("đã
    gate-out lúc HH:MM", giờ Việt Nam) hoặc chưa vào cổng ("chưa gate-in"); None khi
    lượt `GATED_IN`."""
    return _status_problem(code, status, gated_out_at)


def hold_problem(
    code: str,
    kind: TransactionKind,
    status: TruckVisitStatus,
    gated_out_at: datetime | None,
) -> str | None:
    """Câu 409 `TRUCK_VISIT_NOT_OPEN` khi không "Cho xe chờ" ở làn OUT được: lượt không
    `GATED_IN` (như `confirm_problem`), hoặc là xe hạ hàng (không có gì chặn); None khi
    được."""
    if problem := _status_problem(code, status, gated_out_at):
        return problem
    if TransactionKind(kind) not in PICKUP_KINDS:
        return HOLD_NOT_PICKUP.format(code=code)
    return None


def clean_plate(raw: str | None) -> tuple[str | None, FieldErrors]:
    """(biển số đã làm sạch như gate-in, `gate_in.clean_plate_no`; lỗi theo trường). Có
    lỗi thì biển số là None."""
    plate, problem = gate_in_rules.clean_plate_no(raw)
    if problem:
        return None, {PLATE_NO: [problem]}
    return plate, {}


def clean_cargo(
    *,
    container_number: str | None,
    seal_no: str | None,
) -> tuple[ComparedEntry | None, FieldErrors]:
    """Xe lấy hàng: (số container bắt buộc, chuẩn hóa như `iso6346.normalize_number`;
    seal như `gate_in.normalize_seal`, trống được; lỗi theo trường), như phần đối chiếu
    của gate-in (`gate_in.clean_compared`). Có lỗi thì dữ liệu là None."""
    return gate_in_rules.clean_compared(
        container_number=container_number or "",
        seal_no=seal_no,
    )


_PLATE_SEPARATORS = str.maketrans("", "", "-. ")


def _plate_key(plate_no: str) -> str:
    """Biển số để so: làm sạch như gate-in rồi bỏ `-`, `.` và dấu cách ("51C-123.45",
    "51C-12345", "51C12345" là một biển). Chỉ để so; dạng lưu và hiển thị giữ nguyên."""
    cleaned, _ = gate_in_rules.clean_plate_no(plate_no)
    return cleaned.translate(_PLATE_SEPARATORS)


def plate_mismatch(plate_no: str, *, plate_no_in: str) -> bool:
    """Biển số nhập ở làn OUT khác biển số lúc gate-in, so sau cùng cách chuẩn hóa
    (`_plate_key`: bỏ khoảng trắng thừa, viết hoa, bỏ `-`, `.` và dấu cách)."""
    return _plate_key(plate_no) != _plate_key(plate_no_in)


def cargo_mismatches(
    entry: ComparedEntry,
    *,
    container_number: str,
    expected_seal: str,
) -> list[str]:
    """Xe lấy hàng: tên trường lệch theo thứ tự (`container_number`, `seal_no`); rỗng
    là khớp. Số container so với giao dịch. Seal chỉ so khi container có seal (cả hai
    qua `gate_in.normalize_seal`); container không có seal thì nhận seal nhập."""
    fields: list[str] = []
    if entry.container_number != normalize_number(container_number):
        fields.append(CONTAINER_NUMBER)
    expected = gate_in_rules.normalize_seal(expected_seal)
    if expected and entry.seal_observed != expected:
        fields.append(SEAL_NO)
    return fields


def mismatch_message(fields: list[str]) -> str:
    """Câu 409 `GATE_OUT_MISMATCH` nêu các trường lệch."""
    return MISMATCH.format(fields=" và ".join(FIELD_LABELS[name] for name in fields))


def mismatch_fields(fields: list[str]) -> FieldErrors:
    """`fields` của 409 `GATE_OUT_MISMATCH`: mỗi trường lệch một câu."""
    return {name: [FIELD_MESSAGES[name]] for name in fields}


def pickup_not_done_message(order_code: str | None) -> str:
    """Câu "Lệnh lấy ra L-… chưa xong. Container chưa được đặt lên xe." (UX-DR47)."""
    if not order_code:
        return PICKUP_NOT_DONE_NO_ORDER
    return PICKUP_NOT_DONE.format(order_code=order_code)


def held_message(reasons: Sequence[str]) -> str:
    """Câu "Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa gate-out được."
    (UX-DR47): các lý do không đủ điều kiện giao nối bằng dấu cách."""
    return HELD.format(reasons=" ".join(reason for reason in reasons if reason))


def blocker(
    *,
    order_code: str | None,
    order_done: bool,
    deliver_ok: bool,
    deliver_reasons: Sequence[str],
) -> GateOutBlocker | None:
    """Điều chặn gate-out xe lấy hàng, theo thứ tự: lệnh lấy ra chưa `DONE`
    (`PICKUP_NOT_DONE`), rồi container chưa đủ điều kiện giao (`CONTAINER_HELD`); None
    khi không có gì chặn."""
    if not order_done:
        return GateOutBlocker(
            code=GateOutBlockerCode.PICKUP_NOT_DONE,
            message=pickup_not_done_message(order_code),
        )
    if not deliver_ok:
        return GateOutBlocker(
            code=GateOutBlockerCode.CONTAINER_HELD,
            message=held_message(deliver_reasons),
        )
    return None


_HOLD_KINDS = {
    GateOutBlockerCode.PICKUP_NOT_DONE: LaneAttemptKind.PICKUP_NOT_DONE,
    GateOutBlockerCode.CONTAINER_HELD: LaneAttemptKind.HELD,
}


# Các loại LaneAttempt "Cho xe chờ" ở làn OUT có thể mở.
HOLD_KINDS = frozenset(_HOLD_KINDS.values())


def hold_kind(code: GateOutBlockerCode) -> LaneAttemptKind:
    """Loại LaneAttempt của "Cho xe chờ" ở làn OUT theo điều chặn: lệnh chưa xong là
    `PICKUP_NOT_DONE`, bị giữ là `HELD`."""
    return _HOLD_KINDS[GateOutBlockerCode(code)]


def confirm_audit(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    transaction_id: int,
    container_id: int,
    kind: TransactionKind,
    lane: str,
    photo_ids: list[int],
    order_id: int | None,
    photo_check: PlateCheckStatus,
) -> dict[str, Any]:
    """`after` của nhật ký `GATE_OUT_CONFIRM`: trạng thái sau xác nhận, loại giao dịch,
    làn ra, ảnh, lệnh lấy ra (null với xe hạ hàng). Chỉ id và mã, không biển số
    (NFR-17)."""
    return {
        "status": TruckVisitStatus.GATED_OUT.value,
        "transaction_id": transaction_id,
        "container_id": container_id,
        "kind": TransactionKind(kind).value,
        "lane": lane,
        "photo_ids": sorted(photo_ids),
        "photo_check": PlateCheckStatus(photo_check).value,
        "order_id": order_id,
    }
