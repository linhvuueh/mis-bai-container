"""Luật đăng ký giao dịch cổng (FR-04, FR-05; story 3.1 phần A).

Bốn loại giao dịch: hạ hàng xuất (`EXPORT_DROP`), lấy hàng nhập (`IMPORT_PICKUP`), hạ
rỗng (`EMPTY_DROP`), lấy rỗng (`EMPTY_PICKUP`). Mỗi loại có tập trường riêng
(`REQUIRED_FIELDS`, `ALLOWED_FIELDS`).

- Kiểm hình thức: `check_new_transaction` (trường bắt buộc theo loại, trường không dùng
  cho loại đó, chứng từ, ngày dự kiến, số container và thuộc tính hàng). Số container
  kiểm bằng `containers.rules.iso6346.check_number`, thuộc tính hàng bằng
  `containers.rules.visit.check_visit_data` (không viết lại luật của `containers`);
  lỗi trả theo tên trường của API gate.
- Kiểm tự động (services gọi sau khi đã nạp dữ liệu): `cutoff_problem`,
  `expected_after_cutoff` (hạ hàng xuất), `pickup_problem` (lấy hàng).
- Nhật ký: `creation_audit`, `approval_audit`, `rejection_audit`.
- Duyệt, từ chối (story 3.2): `can_decide`, `voids_visit`; trạng thái lượt xe
  `TruckVisitStatus`.
- Đọc lượt xe theo mã (story 3.3): `normalize_truck_visit_code`.

Python thuần: không import django, không đọc giờ hệ thống (giờ và ngày truyền vào).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from dataclasses import replace
from datetime import date
from datetime import datetime
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from zoneinfo import ZoneInfo

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.iso6346 import normalize_number
from mis.containers.rules.visit import Stage

if TYPE_CHECKING:
    from decimal import Decimal

type FieldErrors = dict[str, list[str]]

# Giờ máy chủ tính theo giờ Việt Nam khi so ngày (ngày dự kiến, ngày cut-off).
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")


class TransactionKind(StrEnum):
    """Loại giao dịch cổng."""

    EXPORT_DROP = "EXPORT_DROP"
    IMPORT_PICKUP = "IMPORT_PICKUP"
    EMPTY_DROP = "EMPTY_DROP"
    EMPTY_PICKUP = "EMPTY_PICKUP"


class TransactionStatus(StrEnum):
    """Trạng thái giao dịch: `PENDING → APPROVED | REJECTED` (story 3.2); `APPROVED →
    CLOSED` khi Điều độ/Quản trị đóng lượt xe của giao dịch (retro Epic 5 A5)."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CLOSED = "CLOSED"


class TruckVisitStatus(StrEnum):
    """Trạng thái lượt xe (spine): `APPROVED → GATE_IN_PENDING → GATED_IN →
    GATED_OUT`: chờ xe tới, đang xin ô, xe trong cảng, xe đã ra cổng. `CLOSED` (retro
    Epic 5 A5): Điều độ/Quản trị đóng lượt chưa ra cổng, kèm lý do; trạng thái cuối.
    Luật chuyển ở `gate/rules/gate_in.py`."""

    APPROVED = "APPROVED"
    GATE_IN_PENDING = "GATE_IN_PENDING"
    GATED_IN = "GATED_IN"
    GATED_OUT = "GATED_OUT"
    CLOSED = "CLOSED"


class TransactionOrdering(StrEnum):
    """Thứ tự của danh sách giao dịch: mới nhất trước (mặc định), cũ nhất trước (hàng
    chờ duyệt G1 của GATE, story 3.2) hoặc mới xử lý trước (màn "Đã xử lý" của GATE,
    story 3.2 phần D; giao dịch chưa quyết đứng cuối)."""

    CREATED_AT_DESC = "-created_at"
    CREATED_AT = "created_at"
    DECIDED_AT_DESC = "-decided_at"


# Giao dịch còn hiệu lực: container không có thêm giao dịch cùng loại (409
# TRANSACTION_OPEN; unique một phần của CSDL).
OPEN_STATUSES = frozenset({TransactionStatus.PENDING, TransactionStatus.APPROVED})
DROP_KINDS = frozenset({TransactionKind.EXPORT_DROP, TransactionKind.EMPTY_DROP})
PICKUP_KINDS = frozenset({TransactionKind.IMPORT_PICKUP, TransactionKind.EMPTY_PICKUP})
# Hướng hàng của lượt container theo loại giao dịch.
DIRECTIONS: dict[TransactionKind, BlockDirection] = {
    TransactionKind.EXPORT_DROP: BlockDirection.EXPORT,
    TransactionKind.IMPORT_PICKUP: BlockDirection.IMPORT,
    TransactionKind.EMPTY_DROP: BlockDirection.EMPTY,
    TransactionKind.EMPTY_PICKUP: BlockDirection.EMPTY,
}

# Tên trường của API, theo thứ tự hiển thị của form K2.
CONTAINER_NUMBER = "container_number"
CARGO_KIND = "cargo_kind"
BOOKING_NO = "booking_no"
DECLARATION_NO = "declaration_no"
DOCUMENT_NO = "document_no"
VGM_KG = "vgm_kg"
IMDG_CLASS = "imdg_class"
SET_TEMPERATURE_C = "set_temperature_c"
SEAL_NO = "seal_no"
LINE = "line"
VESSEL_VISIT_ID = "vessel_visit_id"
EXPECTED_DATE = "expected_date"
INPUT_FIELDS = (
    CONTAINER_NUMBER,
    CARGO_KIND,
    VESSEL_VISIT_ID,
    BOOKING_NO,
    DECLARATION_NO,
    DOCUMENT_NO,
    VGM_KG,
    IMDG_CLASS,
    SET_TEMPERATURE_C,
    SEAL_NO,
    LINE,
    EXPECTED_DATE,
)
DOCUMENT_FIELDS = (BOOKING_NO, DECLARATION_NO, DOCUMENT_NO)

REQUIRED_FIELDS: dict[TransactionKind, tuple[str, ...]] = {
    TransactionKind.EXPORT_DROP: (
        CONTAINER_NUMBER,
        CARGO_KIND,
        VESSEL_VISIT_ID,
        BOOKING_NO,
        DECLARATION_NO,
        VGM_KG,
        SEAL_NO,
        EXPECTED_DATE,
    ),
    TransactionKind.EMPTY_DROP: (
        CONTAINER_NUMBER,
        CARGO_KIND,
        DOCUMENT_NO,
        EXPECTED_DATE,
    ),
    TransactionKind.IMPORT_PICKUP: (CONTAINER_NUMBER, DOCUMENT_NO, EXPECTED_DATE),
    TransactionKind.EMPTY_PICKUP: (CONTAINER_NUMBER, DOCUMENT_NO, EXPECTED_DATE),
}
# Trường dùng được cho mỗi loại: bắt buộc, cộng trường theo loại hàng (IMDG cho DG,
# nhiệt độ cho RF) của hạ hàng xuất và hãng tàu tùy chọn của hạ rỗng. Trường khác gửi
# kèm mà khác rỗng là lỗi ở chính trường (`NOT_FOR_KIND`).
ALLOWED_FIELDS: dict[TransactionKind, frozenset[str]] = {
    TransactionKind.EXPORT_DROP: frozenset(
        {*REQUIRED_FIELDS[TransactionKind.EXPORT_DROP], IMDG_CLASS, SET_TEMPERATURE_C},
    ),
    TransactionKind.EMPTY_DROP: frozenset(
        {*REQUIRED_FIELDS[TransactionKind.EMPTY_DROP], LINE},
    ),
    TransactionKind.IMPORT_PICKUP: frozenset(
        REQUIRED_FIELDS[TransactionKind.IMPORT_PICKUP],
    ),
    TransactionKind.EMPTY_PICKUP: frozenset(
        REQUIRED_FIELDS[TransactionKind.EMPTY_PICKUP],
    ),
}
# Tên trường của dữ kiện lượt (`containers.rules.visit`) -> tên trường của API gate.
VISIT_FIELD_NAMES: dict[str, str] = {
    visit_rules.NUMBER: CONTAINER_NUMBER,
    visit_rules.KIND: CARGO_KIND,
    visit_rules.IMDG_CLASS: IMDG_CLASS,
    visit_rules.VGM_KG: VGM_KG,
    visit_rules.SET_TEMPERATURE_C: SET_TEMPERATURE_C,
    visit_rules.SEAL_NO: SEAL_NO,
    visit_rules.VESSEL_VISIT_ID: VESSEL_VISIT_ID,
    visit_rules.LINE: LINE,
}

DOCUMENT_MAX_LENGTH = 35
REJECT_REASON_MAX_LENGTH = 500

REQUIRED = "Bắt buộc nhập."
NOT_FOR_KIND = "Không dùng cho loại giao dịch này."
TEMPERATURE_REQUIRED = "Container reefer (RF) phải có nhiệt độ cài đặt."
DOCUMENT_TOO_LONG = f"Tối đa {DOCUMENT_MAX_LENGTH} ký tự."
INVALID_CHARACTER = "Có ký tự không hợp lệ."
EXPECTED_DATE_PAST = "Ngày dự kiến không được trước hôm nay."
EXPECTED_DATE_TOO_FAR = (
    "Ngày dự kiến tối đa {days} ngày kể từ hôm nay (đến hết {last})."
)
EXPECTED_DATE_AFTER_CUTOFF = (
    "Ngày dự kiến không được sau ngày cut-off của chuyến ({cutoff})."
)
VGM_OVER_LIMIT = "VGM vượt {excess} kg (khai {vgm} kg, giới hạn {limit} kg)"
PAST_CUTOFF = "Chuyến {visit} đã quá cut-off ({cutoff}). Chọn chuyến khác."
VESSEL_VISIT_NOT_FOUND = visit_rules.VESSEL_VISIT_NOT_FOUND
# Chuyến đã hủy (story 6.6): hạ hàng xuất bị từ chối, kiểm trước cut-off.
VESSEL_VISIT_CANCELLED = "Chuyến {code} đã hủy."
NOT_IN_YARD = "Container {number} không có trong bãi."
WRONG_DIRECTION: dict[TransactionKind, str] = {
    TransactionKind.IMPORT_PICKUP: "Container {number} không phải hàng nhập.",
    TransactionKind.EMPTY_PICKUP: "Container {number} không phải container rỗng.",
}


@dataclass(frozen=True, slots=True)
class NewTransaction:
    """Dữ liệu đăng ký một giao dịch như client gửi (đã qua schema: đúng kiểu, chưa
    làm sạch). None là không gửi."""

    kind: TransactionKind
    container_number: str | None = None
    cargo_kind: str | None = None
    vessel_visit_id: int | None = None
    booking_no: str | None = None
    declaration_no: str | None = None
    document_no: str | None = None
    vgm_kg: int | None = None
    imdg_class: str | None = None
    set_temperature_c: float | Decimal | str | None = None
    seal_no: str | None = None
    line: str | None = None
    expected_date: date | None = None


@dataclass(frozen=True, slots=True)
class TransactionData:
    """Một giao dịch đã làm sạch và qua kiểm hình thức (chưa kiểm tự động). Trường
    không dùng cho loại này là None. `cargo_kind` của lấy hàng là None (services chép
    từ lượt container)."""

    kind: TransactionKind
    number: str
    expected_date: date
    cargo_kind: CargoKind | None = None
    vessel_visit_id: int | None = None
    booking_no: str | None = None
    declaration_no: str | None = None
    document_no: str | None = None
    vgm_kg: int | None = None
    imdg_class: str | None = None
    set_temperature_c: Decimal | None = None
    seal_no: str | None = None
    line: str | None = None

    @property
    def direction(self) -> BlockDirection:
        return DIRECTIONS[self.kind]

    def visit_data(self) -> dict[str, object]:
        """Dữ kiện lượt cho `containers.services.ensure_visit` (hạ hàng): số, hướng
        hàng và các thuộc tính đã khai."""
        data: dict[str, object] = {
            visit_rules.NUMBER: self.number,
            visit_rules.DIRECTION: self.direction.value,
            visit_rules.KIND: self.cargo_kind.value if self.cargo_kind else None,
            visit_rules.IMDG_CLASS: self.imdg_class,
            visit_rules.VGM_KG: self.vgm_kg,
            visit_rules.SET_TEMPERATURE_C: self.set_temperature_c,
            visit_rules.SEAL_NO: self.seal_no,
            visit_rules.VESSEL_VISIT_ID: self.vessel_visit_id,
            visit_rules.LINE: self.line,
        }
        return {name: value for name, value in data.items() if value is not None}


# ---------------------------------------------------------------------------
# Kiểm hình thức.
# ---------------------------------------------------------------------------


def _blank(value: object) -> bool:
    """Không có giá trị: None, hoặc chuỗi chỉ có khoảng trắng."""
    return value is None or (isinstance(value, str) and not value.strip())


def _format_number(value: int) -> str:
    """Số kiểu vi-VN: `31720` -> `31.720`."""
    return f"{value:,}".replace(",", ".")


def _format_date(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def clean_document(raw: str) -> str:
    """Chứng từ sau khi chuẩn hóa Unicode NFC và bỏ khoảng trắng đầu/cuối."""
    return unicodedata.normalize("NFC", raw).strip()


def check_document(raw: str) -> tuple[str | None, str | None]:
    """(chứng từ đã làm sạch, câu lỗi): dài 1-35 ký tự, không có ký tự điều khiển."""
    text = clean_document(raw)
    if not text:
        return None, REQUIRED
    if not text.isprintable():
        return None, INVALID_CHARACTER
    if len(text) > DOCUMENT_MAX_LENGTH:
        return None, DOCUMENT_TOO_LONG
    return text, None


def check_expected_date(
    value: date,
    *,
    today: date,
    max_days_ahead: int,
) -> str | None:
    """Câu lỗi của ngày dự kiến: không trước `today` (ngày theo giờ Việt Nam của máy
    chủ), không sau `today` + `max_days_ahead` ngày. None là hợp lệ."""
    if value < today:
        return EXPECTED_DATE_PAST
    last = today + timedelta(days=max_days_ahead)
    if value > last:
        return EXPECTED_DATE_TOO_FAR.format(
            days=max_days_ahead,
            last=_format_date(last),
        )
    return None


def vgm_over_limit(vgm_kg: int, max_vgm_kg: int) -> str | None:
    """Câu lỗi khi VGM vượt mức tối đa (FR-05), vd. "VGM vượt 1.240 kg (khai 31.720
    kg, giới hạn 30.480 kg)"; None khi không vượt."""
    if not visit_rules.vgm_exceeded(vgm_kg, max_vgm_kg):
        return None
    return VGM_OVER_LIMIT.format(
        excess=_format_number(vgm_kg - max_vgm_kg),
        vgm=_format_number(vgm_kg),
        limit=_format_number(max_vgm_kg),
    )


def _check_cargo(
    new: NewTransaction,
    allowed: frozenset[str],
) -> tuple[visit_rules.VisitData | None, FieldErrors]:
    """Số container và thuộc tính hàng của hạ hàng qua `check_visit_data` (chỉ các
    trường dùng cho loại này); lỗi đổi sang tên trường của API gate."""
    raw: dict[str, object] = {
        visit_rules.DIRECTION: DIRECTIONS[new.kind].value,
    }
    for visit_name, name in VISIT_FIELD_NAMES.items():
        if name in allowed:
            raw[visit_name] = getattr(new, name)
    data, errors = visit_rules.check_visit_data(raw)
    return data, {
        VISIT_FIELD_NAMES[name]: problems for name, problems in errors.items()
    }


def _check_presence(new: NewTransaction, errors: FieldErrors) -> None:
    """Bước 1-2 của `check_new_transaction`: trường không dùng cho loại, trường bắt
    buộc còn trống, reefer hạ hàng xuất thiếu nhiệt độ."""
    allowed = ALLOWED_FIELDS[new.kind]
    for name in INPUT_FIELDS:
        if name not in allowed and not _blank(getattr(new, name)):
            errors[name] = [NOT_FOR_KIND]
    for name in REQUIRED_FIELDS[new.kind]:
        if _blank(getattr(new, name)):
            errors.setdefault(name, [REQUIRED])
    if (
        new.kind == TransactionKind.EXPORT_DROP
        and new.cargo_kind == CargoKind.RF.value
        and _blank(new.set_temperature_c)
    ):
        errors.setdefault(SET_TEMPERATURE_C, [TEMPERATURE_REQUIRED])


def _check_documents(new: NewTransaction, errors: FieldErrors) -> dict[str, str]:
    """Bước 3: các chứng từ dùng cho loại này, đã làm sạch."""
    allowed = ALLOWED_FIELDS[new.kind]
    documents: dict[str, str] = {}
    for name in DOCUMENT_FIELDS:
        raw = getattr(new, name)
        if name not in allowed or _blank(raw):
            continue
        text, problem = check_document(raw)
        if problem is not None:
            errors.setdefault(name, [problem])
        elif text is not None:
            documents[name] = text
    return documents


def _check_drop_cargo(
    new: NewTransaction,
    errors: FieldErrors,
    max_vgm_kg: int,
) -> visit_rules.VisitData | None:
    """Bước 5 của hạ hàng: số container, thuộc tính hàng, VGM vượt mức."""
    cargo, cargo_errors = _check_cargo(new, ALLOWED_FIELDS[new.kind])
    for name, problems in cargo_errors.items():
        errors.setdefault(name, problems)
    if (
        VGM_KG not in errors
        and new.vgm_kg is not None
        and (problem := vgm_over_limit(new.vgm_kg, max_vgm_kg))
    ):
        errors[VGM_KG] = [problem]
    return cargo


def _check_pickup_number(new: NewTransaction, errors: FieldErrors) -> str | None:
    """Bước 5 của lấy hàng: số container đã chuẩn hóa, hoặc None (trống hay sai)."""
    raw = new.container_number
    if not isinstance(raw, str) or _blank(raw):
        return None
    if (problem := check_number(raw)) is not None:
        errors.setdefault(CONTAINER_NUMBER, [problem])
        return None
    return normalize_number(raw)


def check_new_transaction(
    new: NewTransaction,
    *,
    today: date,
    max_days_ahead: int,
    max_vgm_kg: int,
) -> tuple[TransactionData | None, FieldErrors]:
    """Giao dịch đã làm sạch và lỗi theo trường; có lỗi thì giao dịch là None.

    Thứ tự kiểm (mỗi trường giữ câu lỗi đầu tiên):
    1. trường không dùng cho loại này mà khác rỗng: `NOT_FOR_KIND`;
    2. trường bắt buộc của loại còn trống: `REQUIRED`; hạ hàng xuất reefer thiếu nhiệt
       độ: `TEMPERATURE_REQUIRED`;
    3. chứng từ: NFC, bỏ khoảng trắng đầu/cuối, 1-35 ký tự;
    4. ngày dự kiến: từ `today` tới `today` + `max_days_ahead` ngày;
    5. hạ hàng: số container và thuộc tính hàng qua `check_visit_data` (DG phải có lớp
       IMDG, container rỗng không khai DG...); VGM vượt `max_vgm_kg` là lỗi ở `vgm_kg`.
       Lấy hàng: số container qua `check_number`.
    """
    errors: FieldErrors = {}
    _check_presence(new, errors)
    documents = _check_documents(new, errors)
    if new.expected_date is not None and (
        problem := check_expected_date(
            new.expected_date,
            today=today,
            max_days_ahead=max_days_ahead,
        )
    ):
        errors.setdefault(EXPECTED_DATE, [problem])
    cargo: visit_rules.VisitData | None = None
    if new.kind in DROP_KINDS:
        cargo = _check_drop_cargo(new, errors, max_vgm_kg)
        number = cargo.number if cargo is not None else None
    else:
        number = _check_pickup_number(new, errors)

    if errors or number is None or new.expected_date is None:
        return None, {name: errors[name] for name in INPUT_FIELDS if name in errors}
    data = TransactionData(
        kind=new.kind,
        number=number,
        expected_date=new.expected_date,
        booking_no=documents.get(BOOKING_NO),
        declaration_no=documents.get(DECLARATION_NO),
        document_no=documents.get(DOCUMENT_NO),
    )
    if cargo is None:
        return data, {}
    return replace(
        data,
        cargo_kind=cargo.kind,
        vessel_visit_id=cargo.vessel_visit_id,
        vgm_kg=cargo.vgm_kg,
        imdg_class=cargo.imdg_class,
        set_temperature_c=cargo.set_temperature_c,
        seal_no=cargo.seal_no,
        line=cargo.line,
    ), {}


# ---------------------------------------------------------------------------
# Kiểm tự động (services nạp dữ liệu rồi gọi).
# ---------------------------------------------------------------------------


def vietnam_date(moment: datetime) -> date:
    """Ngày theo giờ Việt Nam của một thời điểm có múi giờ."""
    return moment.astimezone(VIETNAM).date()


def cutoff_problem(visit_label: str, cutoff: datetime, now: datetime) -> str | None:
    """Câu lỗi khi chuyến đã quá cut-off (`cutoff` ≤ `now`), nêu tên chuyến và giờ
    cut-off theo giờ Việt Nam; None khi còn trước cut-off."""
    if cutoff > now:
        return None
    local = cutoff.astimezone(VIETNAM)
    return PAST_CUTOFF.format(
        visit=visit_label,
        cutoff=local.strftime("%H:%M %d/%m/%Y"),
    )


def expected_after_cutoff(expected_date: date, cutoff: datetime) -> FieldErrors:
    """Lỗi ở `expected_date` khi ngày dự kiến sau ngày cut-off (giờ Việt Nam) của
    chuyến; rỗng khi hợp lệ."""
    cutoff_date = vietnam_date(cutoff)
    if expected_date <= cutoff_date:
        return {}
    return {
        EXPECTED_DATE: [
            EXPECTED_DATE_AFTER_CUTOFF.format(cutoff=_format_date(cutoff_date)),
        ],
    }


def pickup_problem(
    kind: TransactionKind,
    number: str,
    stage: Stage | None,
    direction: BlockDirection | None,
) -> str | None:
    """Câu lỗi của lấy hàng theo lượt đang mở của container (`stage`, `direction`;
    None khi không có lượt mở): phải đang IN_YARD, đúng hướng (IMPORT cho lấy hàng
    nhập, EMPTY cho lấy rỗng). None là hợp lệ."""
    display = format_number_display(number)
    if stage != Stage.IN_YARD:
        return NOT_IN_YARD.format(number=display)
    if direction != DIRECTIONS[kind]:
        return WRONG_DIRECTION[kind].format(number=display)
    return None


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


def creation_audit(
    data: TransactionData,
    *,
    company_id: int,
    container_id: int,
    cargo_kind: CargoKind,
    visit_created: bool,
) -> dict[str, Any]:
    """`after` của nhật ký `GATE_TRANSACTION_CREATE`: chỉ id và giá trị (doanh nghiệp
    ghi bằng id, không ghi tên), ngày ISO, nhiệt độ dạng chuỗi."""
    temperature = data.set_temperature_c
    return {
        "kind": data.kind.value,
        "status": TransactionStatus.PENDING.value,
        "company_id": company_id,
        "container_id": container_id,
        "vessel_visit_id": data.vessel_visit_id,
        "booking_no": data.booking_no,
        "declaration_no": data.declaration_no,
        "document_no": data.document_no,
        "cargo_kind": cargo_kind.value,
        "vgm_kg": data.vgm_kg,
        "imdg_class": data.imdg_class,
        "set_temperature_c": str(temperature) if temperature is not None else None,
        "seal_no": data.seal_no,
        "line": data.line,
        "expected_date": data.expected_date.isoformat(),
        "visit_created": visit_created,
    }


# ---------------------------------------------------------------------------
# Duyệt, từ chối (FR-04; story 3.2).
# ---------------------------------------------------------------------------


def normalize_truck_visit_code(raw: str) -> str:
    """Mã lượt xe gõ hoặc sửa trên đường dẫn về dạng lưu (story 3.3): bỏ khoảng trắng
    đầu/cuối, chữ hoa (`" lx-000001 "` → `LX-000001`). Không kiểm dạng: mã không có
    thì services trả 404 như mọi mã lạ."""
    return raw.strip().upper()


def can_decide(status: TransactionStatus) -> bool:
    """Chỉ giao dịch `PENDING` được duyệt hay từ chối (một lần, không hoàn tác);
    trạng thái khác là 409 `INVALID_TRANSITION`."""
    return TransactionStatus(status) == TransactionStatus.PENDING


def voids_visit(
    *,
    visit_created: bool,
    visit_stage: Stage,
    other_open_transactions: bool,
    open_orders: bool,
) -> bool:
    """Từ chối giao dịch hay đóng lượt xe thì lượt container chuyển sang VOID khi và chỉ
    khi: giao dịch này tạo lượt (`visit_created`), lượt còn EXPECTED, không còn giao
    dịch mở nào khác và không còn lệnh chưa kết thúc (`open_orders`, vd. lệnh dỡ tàu;
    retro Epic 6 B5) trên lượt. Ngoài ra lượt giữ nguyên."""
    return (
        visit_created
        and Stage(visit_stage) == Stage.EXPECTED
        and not other_open_transactions
        and not open_orders
    )


def approval_audit(
    *,
    code: str,
    truck_visit_code: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `GATE_TRANSACTION_APPROVE`: trạng thái, mã giao
    dịch và mã lượt xe."""
    return (
        {"status": TransactionStatus.PENDING.value},
        {
            "status": TransactionStatus.APPROVED.value,
            "code": code,
            "truck_visit_code": truck_visit_code,
            "truck_visit_status": TruckVisitStatus.APPROVED.value,
        },
    )


def rejection_audit(
    *,
    container_id: int,
    visit_voided: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `GATE_TRANSACTION_REJECT` (lý do ghi ở
    `AuditEntry.reason`): trạng thái và lượt container có bị VOID không."""
    return (
        {"status": TransactionStatus.PENDING.value},
        {
            "status": TransactionStatus.REJECTED.value,
            "container_id": container_id,
            "visit_voided": visit_voided,
        },
    )
