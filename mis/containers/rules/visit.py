"""Luật lượt container (AD-8; story 2.5).

Mỗi dòng Container là một lượt vào cảng. Số container chỉ có tối đa một lượt mở (chưa
DEPARTED/VOID); lượt đã xong thì lượt sau cùng số là dòng mới.

- `check_visit_data`: kiểm và làm sạch dữ kiện một lượt (dữ liệu thô từ cổng, import,
  seed); lỗi trả theo trường `{trường: [câu tiếng Việt]}`.
- `visit_compatibility`: lượt đang mở có dùng lại được cho một nguồn mới không
  (`VisitPurpose`); không được thì `visit_conflict_message`.
- `merge_attributes`: dùng lại lượt có thuộc tính khác: trường trống thì điền, trường
  đã có giá trị khác thì giữ giá trị cũ và báo lệch (không ghi đè ngầm);
  `mismatch_alert`, `vgm_alert`, `hc_violation_alert` (story 3.4) là câu và dữ liệu
  của Alert.
- `check_transition`: bảng chuyển `stage`.
- `VisitOrdering`: các thứ tự của danh sách lượt (story 2.9).

Tên trường là tên của dữ liệu vào `ensure_visit` (`containers.services`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import fields
from decimal import Decimal
from decimal import InvalidOperation
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import NUMBER_INVALID
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.iso6346 import normalize_number

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping

type FieldErrors = dict[str, list[str]]


class Stage(StrEnum):
    """Giai đoạn của một lượt (AD-8)."""

    EXPECTED = "EXPECTED"
    IN_YARD = "IN_YARD"
    ON_TRUCK = "ON_TRUCK"
    DEPARTED = "DEPARTED"
    VOID = "VOID"


class ExitVia(StrEnum):
    """Nơi container rời cảng (chỉ có khi DEPARTED)."""

    VESSEL = "VESSEL"
    GATE = "GATE"


class CustomsStatus(StrEnum):
    """Trạng thái hải quan."""

    CLEARED = "CLEARED"
    NOT_CLEARED = "NOT_CLEARED"


class AlertKind(StrEnum):
    """Loại cảnh báo của container."""

    ATTRIBUTE_MISMATCH = "ATTRIBUTE_MISMATCH"
    VGM_EXCEEDED = "VGM_EXCEEDED"
    SEAL_MISMATCH = "SEAL_MISMATCH"
    CONTAINER_MISMATCH = "CONTAINER_MISMATCH"
    HC_VIOLATION = "HC_VIOLATION"


class AlertStatus(StrEnum):
    """Trạng thái cảnh báo."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class VisitPurpose(StrEnum):
    """Nguồn gọi `ensure_visit`.

    - ARRIVAL: container sắp vào bãi (hạ hàng qua cổng, dỡ tàu, tồn bãi ban đầu, seed).
    - VESSEL_LOAD: danh sách xếp tàu; chấp nhận cả container đã ở bãi.
    """

    ARRIVAL = "ARRIVAL"
    VESSEL_LOAD = "VESSEL_LOAD"


class VisitOrdering(StrEnum):
    """Thứ tự của danh sách lượt (story 2.9): theo số container hoặc thời điểm tạo
    lượt, `-` là giảm dần."""

    NUMBER = "number"
    NUMBER_DESC = "-number"
    CREATED_AT = "created_at"
    CREATED_AT_DESC = "-created_at"


# Lượt đã xong: không còn giữ số container (unique một phần của CSDL).
CLOSED_STAGES = frozenset({Stage.DEPARTED, Stage.VOID})
OPEN_STAGES = frozenset(Stage) - CLOSED_STAGES

STAGE_LABELS: dict[Stage, str] = {
    Stage.EXPECTED: "Dự kiến",
    Stage.IN_YARD: "Trong bãi",
    Stage.ON_TRUCK: "Trên xe",
    Stage.DEPARTED: "Đã rời cảng",
    Stage.VOID: "Đã hủy",
}
EXIT_VIA_LABELS: dict[ExitVia, str] = {
    ExitVia.VESSEL: "tàu",
    ExitVia.GATE: "cổng",
}
DIRECTION_LABELS: dict[BlockDirection, str] = {
    BlockDirection.EXPORT: "hàng xuất",
    BlockDirection.IMPORT: "hàng nhập",
    BlockDirection.EMPTY: "container rỗng",
}
ALERT_KIND_LABELS: dict[AlertKind, str] = {
    AlertKind.ATTRIBUTE_MISMATCH: "Dữ kiện lệch",
    AlertKind.VGM_EXCEEDED: "VGM vượt mức",
    AlertKind.SEAL_MISMATCH: "Sai seal",
    AlertKind.CONTAINER_MISMATCH: "Sai số container",
    AlertKind.HC_VIOLATION: "Vi phạm ràng buộc cứng",
}
# Loại Alert người dùng gỡ được (kèm lý do). HC_VIOLATION thì không: hệ thống tự gỡ khi
# vi phạm hết (story 3.4), nên mục "Cần xử lý" của D1 không mời gỡ (story 5.5 phần A).
USER_RESOLVABLE_ALERT_KINDS = frozenset(AlertKind) - {AlertKind.HC_VIOLATION}

# Tên trường của dữ liệu vào.
NUMBER = "number"
DIRECTION = "direction"
KIND = "kind"
IMDG_CLASS = "imdg_class"
VGM_KG = "vgm_kg"
SET_TEMPERATURE_C = "set_temperature_c"
SEAL_NO = "seal_no"
VESSEL_VISIT_ID = "vessel_visit_id"
POD = "pod"
LINE = "line"
VISIT_FIELDS = (
    NUMBER,
    DIRECTION,
    KIND,
    IMDG_CLASS,
    VGM_KG,
    SET_TEMPERATURE_C,
    SEAL_NO,
    VESSEL_VISIT_ID,
    POD,
    LINE,
)

# Lớp IMDG dạng chuẩn (chuỗi), để HC-7 so đúng chuỗi: "3" chứ không "3.0".
IMDG_CLASSES: tuple[str, ...] = (
    "1.1",
    "1.2",
    "1.3",
    "1.4",
    "1.5",
    "1.6",
    "2.1",
    "2.2",
    "2.3",
    "3",
    "4.1",
    "4.2",
    "4.3",
    "5.1",
    "5.2",
    "6.1",
    "6.2",
    "7",
    "8",
    "9",
)
MIN_VGM_KG = 1
MAX_ID = 2**63 - 1
MAX_VGM_KG_INPUT = 99_999
# [GIẢ ĐỊNH] khoảng nhiệt độ cài đặt của reefer, một chữ số thập phân.
MIN_TEMPERATURE_C = Decimal("-40.0")
MAX_TEMPERATURE_C = Decimal("30.0")
TEMPERATURE_PLACES = 1
SEAL_NO_MAX_LENGTH = 20
SEAL_NO_PATTERN = re.compile(rf"[A-Z0-9-]{{1,{SEAL_NO_MAX_LENGTH}}}")
POD_LENGTH = 5
POD_PATTERN = re.compile(r"[A-Z]{2}[A-Z2-9]{3}")
LINE_MAX_LENGTH = 60

REQUIRED = "Bắt buộc nhập."
NOT_IN_LIST = "Giá trị không nằm trong danh sách cho phép."
IMDG_REQUIRED = "Hàng DG phải có lớp IMDG."
IMDG_INVALID = (
    "Lớp IMDG phải ở dạng chuẩn: 1.1-1.6, 2.1-2.3, 3, 4.1-4.3, 5.1, 5.2, 6.1, 6.2, 7, "
    "8 hoặc 9."
)
IMDG_NOT_DG = "Chỉ hàng DG có lớp IMDG."
EMPTY_NOT_DG = "Container rỗng không khai loại DG."
VGM_INVALID = f"VGM là số nguyên từ {MIN_VGM_KG} đến {MAX_VGM_KG_INPUT:,} kg.".replace(
    ",",
    ".",
)
TEMPERATURE_INVALID = (
    "Nhiệt độ cài đặt từ -40,0 đến 30,0 °C, tối đa một chữ số thập phân."
)
TEMPERATURE_NOT_REEFER = "Chỉ container reefer (RF) có nhiệt độ cài đặt."
SEAL_NO_INVALID = (
    f"Số seal dài 1 đến {SEAL_NO_MAX_LENGTH} ký tự, chỉ gồm chữ không dấu, số và dấu "
    "gạch ngang."
)
POD_INVALID = "Cảng đích theo mã UN/LOCODE 5 ký tự, vd. SGSIN."
LINE_TOO_LONG = f"Tối đa {LINE_MAX_LENGTH} ký tự."
INVALID_CHARACTER = "Có ký tự không hợp lệ."
VESSEL_VISIT_INVALID = "Mã chuyến phải là số nguyên dương."
VESSEL_VISIT_NOT_FOUND = "Không có chuyến tàu này."
# Chuyến đã hủy (story 6.6): không gắn lượt mới vào chuyến này.
VESSEL_VISIT_CANCELLED = "Chuyến này đã hủy."


@dataclass(frozen=True, slots=True)
class VisitAttributes:
    """Các thuộc tính của lượt được so khi dùng lại lượt (None là trống)."""

    kind: CargoKind
    imdg_class: str | None = None
    vgm_kg: int | None = None
    set_temperature_c: Decimal | None = None
    seal_no: str | None = None
    vessel_visit: int | None = None
    pod: str | None = None
    line: str | None = None


ATTRIBUTE_FIELDS: tuple[str, ...] = tuple(
    field.name for field in fields(VisitAttributes)
)
ATTRIBUTE_LABELS: dict[str, str] = {
    "kind": "loại hàng",
    "imdg_class": "lớp IMDG",
    "vgm_kg": "VGM",
    "set_temperature_c": "nhiệt độ cài đặt",
    "seal_no": "số seal",
    "vessel_visit": "chuyến tàu",
    "pod": "cảng đích",
    "line": "hãng tàu",
}
# Trường an toàn: lệch ở các trường này (Alert ATTRIBUTE_MISMATCH đang mở) chặn xếp tới
# khi gỡ cảnh báo; lệch ở trường khác chỉ cảnh báo (`rules.eligibility`).
SAFETY_FIELDS: tuple[str, ...] = ("kind", "imdg_class", "vgm_kg")


@dataclass(frozen=True, slots=True)
class VisitData:
    """Dữ kiện một lượt đã làm sạch và qua luật (chưa kiểm chuyến có tồn tại)."""

    number: str
    direction: BlockDirection
    kind: CargoKind
    imdg_class: str | None = None
    vgm_kg: int | None = None
    set_temperature_c: Decimal | None = None
    seal_no: str | None = None
    vessel_visit_id: int | None = None
    pod: str | None = None
    line: str | None = None

    @property
    def attributes(self) -> VisitAttributes:
        return VisitAttributes(
            kind=self.kind,
            imdg_class=self.imdg_class,
            vgm_kg=self.vgm_kg,
            set_temperature_c=self.set_temperature_c,
            seal_no=self.seal_no,
            vessel_visit=self.vessel_visit_id,
            pod=self.pod,
            line=self.line,
        )


# ---------------------------------------------------------------------------
# Kiểm dữ kiện lượt.
# ---------------------------------------------------------------------------


def _blank(value: object) -> bool:
    """Không có giá trị: None, hoặc chuỗi chỉ có khoảng trắng."""
    return value is None or (isinstance(value, str) and not value.strip())


def _is_integer(value: object) -> bool:
    # bool là lớp con của int nhưng không phải số.
    return isinstance(value, int) and not isinstance(value, bool)


def _upper_ascii(text: str) -> str:
    """Viết hoa khi chuỗi toàn ASCII (tránh "ß" thành "SS")."""
    return text.upper() if text.isascii() else text


def _enum_value[E: StrEnum](enum: type[E], raw: object) -> E | None:
    if isinstance(raw, str) and raw in {member.value for member in enum}:
        return enum(raw)
    return None


def _parse_integer(raw: object) -> int | None:
    """Số nguyên từ dữ liệu thô: số nguyên, số thực có giá trị nguyên (ô số của bảng
    tính), chuỗi chữ số ASCII (bỏ khoảng trắng hai đầu). Dạng khác là None."""
    if _is_integer(raw):
        return int(raw)  # type: ignore[call-overload]
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str) and raw.strip().isascii() and raw.strip().isdigit():
        return int(raw.strip())
    return None


def _parse_vgm(raw: object) -> int | None:
    """VGM: số nguyên (`_parse_integer`) trong 1..99.999; sai là None."""
    value = _parse_integer(raw)
    if value is None or not MIN_VGM_KG <= value <= MAX_VGM_KG_INPUT:
        return None
    return value


def _parse_id(raw: object) -> int | None:
    """Id (khóa bigint): số nguyên (`_parse_integer`) từ 1 đến 2^63 - 1; sai là None."""
    value = _parse_integer(raw)
    if value is None or not 1 <= value <= MAX_ID:
        return None
    return value


def _parse_temperature(raw: object) -> Decimal | None:
    """Nhiệt độ: số (số nguyên, số thực, Decimal, chuỗi; dấu thập phân là chấm hoặc
    phẩy) trong -40,0..30,0, giá trị có tối đa một chữ số thập phân ("-18.50" được,
    "-18.55" không); trả Decimal một chữ số thập phân, sai là None."""
    if isinstance(raw, bool) or not isinstance(raw, int | float | Decimal | str):
        return None
    try:
        value = Decimal(str(raw).strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    # Bỏ số 0 thừa ở cuối trước khi đếm chữ số thập phân.
    exponent = value.normalize().as_tuple().exponent
    if not isinstance(exponent, int) or -exponent > TEMPERATURE_PLACES:
        return None
    if not MIN_TEMPERATURE_C <= value <= MAX_TEMPERATURE_C:
        return None
    return value.quantize(Decimal("0.1"))


def _parse_imdg(raw: object) -> str | None:
    """Lớp IMDG dạng chuẩn ("3", "2.1"); số nguyên đổi sang chuỗi. Sai là None."""
    if _is_integer(raw):
        raw = str(raw)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    return text if text in IMDG_CLASSES else None


def _check_text(
    raw: object,
    pattern: re.Pattern[str],
    message: str,
) -> tuple[str | None, str | None]:
    """Chuỗi bỏ khoảng trắng hai đầu, viết hoa, khớp `pattern`: (giá trị, câu lỗi)."""
    if not isinstance(raw, str):
        return None, message
    text = _upper_ascii(raw.strip())
    if pattern.fullmatch(text) is None:
        return None, message
    return text, None


def _check_line(raw: object) -> tuple[str | None, str | None]:
    if not isinstance(raw, str):
        return None, INVALID_CHARACTER
    text = raw.strip()
    if not text.isprintable():
        return None, INVALID_CHARACTER
    if len(text) > LINE_MAX_LENGTH:
        return None, LINE_TOO_LONG
    return text, None


def _check_kind_fields(
    kind: CargoKind | None,
    direction: BlockDirection | None,
    raw: Mapping[str, object],
    errors: FieldErrors,
) -> dict[str, Any]:
    """`kind` và các trường phụ thuộc loại hàng (`imdg_class`, `set_temperature_c`)."""
    values: dict[str, Any] = {}
    if kind is None:
        errors[KIND] = [REQUIRED if _blank(raw.get(KIND)) else NOT_IN_LIST]
        return values
    if kind == CargoKind.DG and direction == BlockDirection.EMPTY:
        errors[KIND] = [EMPTY_NOT_DG]
        return values
    values[KIND] = kind

    imdg_raw = raw.get(IMDG_CLASS)
    if kind == CargoKind.DG:
        if _blank(imdg_raw):
            errors[IMDG_CLASS] = [IMDG_REQUIRED]
        elif (imdg := _parse_imdg(imdg_raw)) is None:
            errors[IMDG_CLASS] = [IMDG_INVALID]
        else:
            values[IMDG_CLASS] = imdg
    elif not _blank(imdg_raw):
        errors[IMDG_CLASS] = [IMDG_NOT_DG]

    temperature_raw = raw.get(SET_TEMPERATURE_C)
    if not _blank(temperature_raw):
        if kind != CargoKind.RF:
            errors[SET_TEMPERATURE_C] = [TEMPERATURE_NOT_REEFER]
        elif (temperature := _parse_temperature(temperature_raw)) is None:
            errors[SET_TEMPERATURE_C] = [TEMPERATURE_INVALID]
        else:
            values[SET_TEMPERATURE_C] = temperature
    return values


def _check_optional_fields(
    raw: Mapping[str, object],
    errors: FieldErrors,
) -> dict[str, Any]:
    """Các trường không bắt buộc, không phụ thuộc loại hàng."""
    values: dict[str, Any] = {}
    if not _blank(vgm_raw := raw.get(VGM_KG)):
        if (vgm := _parse_vgm(vgm_raw)) is None:
            errors[VGM_KG] = [VGM_INVALID]
        else:
            values[VGM_KG] = vgm
    checks = (
        (SEAL_NO, lambda value: _check_text(value, SEAL_NO_PATTERN, SEAL_NO_INVALID)),
        (POD, lambda value: _check_text(value, POD_PATTERN, POD_INVALID)),
        (LINE, _check_line),
    )
    for name, check in checks:
        if _blank(field_raw := raw.get(name)):
            continue
        text, problem = check(field_raw)
        if problem is not None:
            errors[name] = [problem]
        elif text:
            values[name] = text
    if not _blank(visit_raw := raw.get(VESSEL_VISIT_ID)):
        if (visit_id := _parse_id(visit_raw)) is not None:
            values[VESSEL_VISIT_ID] = visit_id
        else:
            errors[VESSEL_VISIT_ID] = [VESSEL_VISIT_INVALID]
    return values


def check_visit_data(raw: Mapping[str, object]) -> tuple[VisitData | None, FieldErrors]:
    """Dữ kiện một lượt từ dữ liệu thô, và lỗi theo trường; có lỗi thì dữ kiện là None.

    - `number`: ISO 6346 (`iso6346.check_number`), lưu dạng liền viết hoa.
    - `direction`: EXPORT/IMPORT/EMPTY; `kind`: GP/RF/DG. Bắt buộc. Container rỗng
      không khai DG (lỗi ở `kind`); reefer rỗng hợp lệ.
    - `imdg_class`: bắt buộc với DG, dạng chuẩn `IMDG_CLASSES`; loại khác để trống.
    - `vgm_kg`: số nguyên 1..99.999. Vượt VGM tối đa vẫn hợp lệ (cảnh báo, không chặn).
    - `set_temperature_c`: chỉ RF, -40,0..30,0, một chữ số thập phân `[GIẢ ĐỊNH]`.
    - `seal_no`: `[A-Z0-9-]{1,20}`; `pod`: UN/LOCODE; `line`: tối đa 60 ký tự. Bỏ
      khoảng trắng hai đầu; `seal_no`, `pod` viết hoa.
    - `vessel_visit_id`: số nguyên dương, nhận cả chuỗi chữ số như `vgm_kg` (có tồn tại
      hay không do services kiểm).
    Trường không bắt buộc để None hoặc chuỗi trống là không có. Khóa lạ là lỗi lập
    trình (ValueError).
    """
    unknown = sorted(map(str, set(raw) - set(VISIT_FIELDS)))
    if unknown:
        msg = f"Trường không có trong dữ kiện lượt: {', '.join(unknown)}."
        raise ValueError(msg)
    errors: FieldErrors = {}
    values: dict[str, Any] = {}

    number_raw = raw.get(NUMBER)
    if _blank(number_raw):
        errors[NUMBER] = [REQUIRED]
    elif not isinstance(number_raw, str):
        errors[NUMBER] = [NUMBER_INVALID]
    elif (problem := check_number(number_raw)) is not None:
        errors[NUMBER] = [problem]
    else:
        values[NUMBER] = normalize_number(number_raw)

    direction = _enum_value(BlockDirection, raw.get(DIRECTION))
    if direction is None:
        errors[DIRECTION] = [REQUIRED if _blank(raw.get(DIRECTION)) else NOT_IN_LIST]
    else:
        values[DIRECTION] = direction

    kind = _enum_value(CargoKind, raw.get(KIND))
    values.update(_check_kind_fields(kind, direction, raw, errors))
    values.update(_check_optional_fields(raw, errors))

    if errors:
        return None, {name: errors[name] for name in VISIT_FIELDS if name in errors}
    return VisitData(**values), {}


# ---------------------------------------------------------------------------
# Dùng lại lượt đang mở.
# ---------------------------------------------------------------------------


def visit_compatibility(
    purpose: VisitPurpose,
    open_stage: Stage,
    open_direction: BlockDirection,
    direction: BlockDirection,
) -> bool:
    """Lượt đang mở (`open_stage`, `open_direction`) có dùng lại được cho nguồn mới
    (`purpose`, `direction`) không.

    - Luôn phải cùng hướng hàng.
    - ARRIVAL: lượt đang là EXPECTED.
    - VESSEL_LOAD: lượt đang là EXPECTED hoặc IN_YARD.
    """
    if open_direction != direction:
        return False
    if purpose == VisitPurpose.ARRIVAL:
        return open_stage == Stage.EXPECTED
    return open_stage in {Stage.EXPECTED, Stage.IN_YARD}


def visit_conflict_message(
    number: str,
    open_stage: Stage,
    open_direction: BlockDirection,
) -> str:
    """Câu của 409 VISIT_CONFLICT: nêu lượt đang mở."""
    return (
        f"Container {format_number_display(number)} đang có một lượt chưa xong "
        f"({DIRECTION_LABELS[open_direction]}, {STAGE_LABELS[open_stage]}). "
        "Hoàn tất hoặc hủy lượt đó trước."
    )


def _fits_kind(name: str, kind: CargoKind) -> bool:
    """Trường điền được vào lượt có loại hàng `kind` (lớp IMDG chỉ DG, nhiệt độ chỉ
    RF)."""
    if name == "imdg_class":
        return kind == CargoKind.DG
    if name == "set_temperature_c":
        return kind == CargoKind.RF
    return True


def merge_attributes(
    current: VisitAttributes,
    new: VisitAttributes,
) -> tuple[VisitAttributes, dict[str, tuple[object, object]]]:
    """Thuộc tính sau khi dùng lại lượt `current` cho nguồn mới `new`, và các trường
    lệch `{trường: (cũ, mới)}`.

    - Nguồn mới để trống: giữ giá trị cũ, không lệch.
    - Lượt cũ trống: điền giá trị mới, trừ khi không hợp với loại hàng giữ lại (vd. lớp
      IMDG cho lượt không phải DG): khi đó giữ trống và báo lệch.
    - Cả hai có giá trị khác nhau: giữ giá trị cũ và báo lệch (không ghi đè ngầm).
    """
    merged: dict[str, Any] = {}
    mismatches: dict[str, tuple[object, object]] = {}
    for name in ATTRIBUTE_FIELDS:
        old, value = getattr(current, name), getattr(new, name)
        merged[name] = old
        if value is None or old == value:
            continue
        if old is None and _fits_kind(name, merged["kind"]):
            merged[name] = value
        else:
            mismatches[name] = (old, value)
    return VisitAttributes(**merged), mismatches


def _json_value(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    return value


def mismatch_alert(
    mismatches: Mapping[str, tuple[object, object]],
) -> tuple[str, dict[str, Any]]:
    """(`detail`, `data`) của Alert ATTRIBUTE_MISMATCH: `data` ghi từng trường lệch kèm
    giá trị cũ và mới (theo thứ tự `ATTRIBUTE_FIELDS`)."""
    names = [name for name in ATTRIBUTE_FIELDS if name in mismatches]
    detail = (
        "Dữ kiện mới khác lượt đang mở ở: "
        + ", ".join(ATTRIBUTE_LABELS[name] for name in names)
        + ". Đã giữ giá trị cũ, cần kiểm lại."
    )
    data = {
        "fields": {
            name: {
                "old": _json_value(mismatches[name][0]),
                "new": _json_value(mismatches[name][1]),
            }
            for name in names
        },
    }
    return detail, data


def _format_kg(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def vgm_exceeded(vgm_kg: int | None, max_vgm_kg: int) -> bool:
    """VGM đã khai vượt mức tối đa (FR-05)."""
    return vgm_kg is not None and vgm_kg > max_vgm_kg


def vgm_alert(vgm_kg: int, max_vgm_kg: int) -> tuple[str, dict[str, Any]]:
    """(`detail`, `data`) của Alert VGM_EXCEEDED."""
    detail = f"VGM {_format_kg(vgm_kg)} kg vượt mức tối đa {_format_kg(max_vgm_kg)} kg."
    return detail, {"vgm_kg": vgm_kg, "max_vgm_kg": max_vgm_kg}


# Bằng độ dài cột `Alert.detail` (test so với model).
ALERT_DETAIL_MAX_LENGTH = 500
ELLIPSIS = "…"
# 409 khi gỡ một Alert đã gỡ (story 3.4).
ALERT_NOT_OPEN = "Cảnh báo này đã được gỡ."
# 409 khi gỡ Alert HC_VIOLATION mà claim của container vẫn vi phạm (story 3.4).
HC_STILL_VIOLATED = (
    "Vi phạm HC vẫn còn. Dời container sang ô hợp lệ rồi cảnh báo tự gỡ."
)
# Lý do tự động khi hệ thống gỡ Alert HC_VIOLATION (tác nhân SYSTEM, story 3.4).
HC_AUTO_RESOLVED = "Hệ thống tự gỡ: vi phạm HC đã hết."
HC_AUTO_REPLACED = "Hệ thống tự gỡ: mã HC vi phạm đã đổi, thay bằng cảnh báo mới."


def hc_violation_alert(
    violations: Iterable[tuple[str, str]],
) -> tuple[str, dict[str, Any]]:
    """(`detail`, `data`) của Alert HC_VIOLATION (story 3.4, `yard.services.revalidate`)
    từ các `(mã HC, câu)` theo thứ tự nhân HC trả: `detail` ghép các câu (cắt còn
    `ALERT_DETAIL_MAX_LENGTH` ký tự, kết thúc bằng "…" khi dài quá), `data` =
    `{"codes": [mã HC]}`."""
    pairs = list(violations)
    detail = " ".join(message for _, message in pairs)
    if len(detail) > ALERT_DETAIL_MAX_LENGTH:
        detail = detail[: ALERT_DETAIL_MAX_LENGTH - len(ELLIPSIS)] + ELLIPSIS
    return detail, {"codes": [code for code, _ in pairs]}


# ---------------------------------------------------------------------------
# Bảng chuyển `stage`.
# ---------------------------------------------------------------------------

# (từ, sang) -> nơi rời bắt buộc (None: không được ghi nơi rời). Chuyển "chỉ qua hoàn
# tác" thuộc các Epic sau.
TRANSITIONS: dict[tuple[Stage, Stage], ExitVia | None] = {
    (Stage.EXPECTED, Stage.IN_YARD): None,
    (Stage.EXPECTED, Stage.VOID): None,
    (Stage.IN_YARD, Stage.ON_TRUCK): None,
    (Stage.IN_YARD, Stage.DEPARTED): ExitVia.VESSEL,
    (Stage.ON_TRUCK, Stage.DEPARTED): ExitVia.GATE,
}


def check_transition(
    stage: Stage,
    new_stage: Stage,
    exit_via: ExitVia | None,
) -> str | None:
    """Câu lỗi (409 INVALID_TRANSITION) của chuyển `stage` -> `new_stage` kèm nơi rời
    `exit_via`; None là hợp lệ. Chuyển sang DEPARTED phải ghi đúng nơi rời (từ IN_YARD
    là tàu, từ ON_TRUCK là cổng); chuyển khác không ghi nơi rời."""
    key = (stage, new_stage)
    if key not in TRANSITIONS:
        return (
            f"Không chuyển được container từ {STAGE_LABELS[stage]} sang "
            f"{STAGE_LABELS[new_stage]}."
        )
    required = TRANSITIONS[key]
    if exit_via == required:
        return None
    if required is None:
        return f"Chỉ ghi nơi rời khi container rời cảng ({STAGE_LABELS[new_stage]})."
    return (
        f"Container rời cảng từ {STAGE_LABELS[stage]} phải ghi nơi rời là "
        f"{EXIT_VIA_LABELS[required]}."
    )
