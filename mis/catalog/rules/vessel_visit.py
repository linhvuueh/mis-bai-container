"""Luật tàu/chuyến (FR-01, AD-3; story 2.3). Story 2.10 dùng lại cho import.

Một chuyến (VesselVisit) gồm tên tàu, số chuyến, hãng tàu, bến và bốn thời điểm ETA,
ETB, ETD, cut-off. Chuyến nhận diện bằng cặp (tên tàu, số chuyến), duy nhất kể cả khác
hoa thường (lưu chữ hoa).

- Làm sạch (sau khi chuẩn hóa Unicode NFC): `clean_vessel_name`, `clean_voyage_no` (bỏ
  khoảng trắng đầu/cuối, gộp khoảng trắng giữa, viết hoa), `clean_line` (bỏ khoảng
  trắng đầu/cuối, giữ nguyên chữ).
- Đủ trường, đúng định dạng: `check_vessel_name`, `check_voyage_no`, `check_line`,
  `check_berth`, `parse_moment` (ISO-8601 có múi giờ, đổi về UTC, cắt về mili-giây).
- Thứ tự thời gian: `check_schedule` (ETA ≤ ETB ≤ ETD, cut-off trước ETB
  `[GIẢ ĐỊNH]`); lỗi gắn vào trường đứng sau trong cặp so sánh.
- Ghép lại: `new_visit` (thêm), `apply_changes` (sửa: luật kiểm trên bản sau khi sửa).
- Nhật ký: `visit_code` (`object_code` dạng `MSC ANNA / 245N`), `creation_audit`,
  `update_audit` (thời điểm ghi ISO-8601 UTC).

Tên trường là tên của API; lỗi trả theo dạng `{tên trường: [câu tiếng Việt]}`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import Any

type FieldErrors = dict[str, list[str]]
type VisitResult = tuple[VesselVisitData | None, FieldErrors]

# Tên trường của API, theo thứ tự hiển thị.
VESSEL_NAME = "vessel_name"
VOYAGE_NO = "voyage_no"
LINE = "line"
BERTH = "berth"
ETA = "eta"
ETB = "etb"
ETD = "etd"
CUTOFF = "cutoff"
MOMENT_FIELDS = (ETA, ETB, ETD, CUTOFF)
VISIT_FIELDS = (VESSEL_NAME, VOYAGE_NO, LINE, BERTH, *MOMENT_FIELDS)

# Độ dài, khớp cột của model (`catalog/models.py`).
VESSEL_NAME_MAX_LENGTH = 60
VOYAGE_NO_MAX_LENGTH = 20
LINE_MAX_LENGTH = 60
# Số chuyến (đã viết hoa): chữ không dấu, số, `-`, `/` (vd. 245N, 2611-S, 12/A), có ít
# nhất một chữ hoặc số (`-`, `--//` sai).
VOYAGE_NO_PATTERN = re.compile(
    rf"(?=.*[A-Z0-9])[A-Z0-9/-]{{1,{VOYAGE_NO_MAX_LENGTH}}}",
)
# Bến của cảng: bến 1 (QC15-QC17, phía F) và bến 2 (QC18-QC21, phía H).
BERTHS = (1, 2)

REQUIRED = "Bắt buộc nhập."
NOT_TEXT = "Phải là chuỗi ký tự."
TOO_LONG = "Tối đa {max_length} ký tự."
INVALID_CHARACTER = "Có ký tự không hợp lệ."
VOYAGE_NO_INVALID = (
    f"Số chuyến dài 1 đến {VOYAGE_NO_MAX_LENGTH} ký tự, chỉ gồm chữ không dấu, số, "
    "dấu gạch ngang và dấu gạch chéo, có ít nhất một chữ hoặc số (vd. 245N, 2611-S)."
)
BERTH_INVALID = "Bến là 1 hoặc 2."
MOMENT_INVALID = (
    "Nhập ngày giờ dạng ISO-8601 có múi giờ (vd. 2026-11-15T14:00:00+07:00)."
)
MOMENT_WITHOUT_TIMEZONE = (
    "Thiếu múi giờ. Ghi kèm múi giờ (vd. 2026-11-15T14:00:00+07:00)."
)
ETB_BEFORE_ETA = "ETB phải bằng hoặc sau ETA."
ETD_BEFORE_ETB = "ETD phải bằng hoặc sau ETB."
CUTOFF_NOT_BEFORE_ETB = "Cut-off phải trước ETB."
VISIT_TAKEN = "Tàu này đã có chuyến cùng số chuyến. Nhập số chuyến khác."


@dataclass(frozen=True, slots=True)
class VesselSchedule:
    """Lịch của một chuyến: bốn thời điểm UTC."""

    eta: datetime
    etb: datetime
    etd: datetime
    cutoff: datetime


@dataclass(frozen=True, slots=True)
class VesselVisitData:
    """Một chuyến đã làm sạch và qua luật (chưa kiểm trùng): tên tàu, số chuyến chữ
    hoa; thời điểm UTC."""

    vessel_name: str
    voyage_no: str
    line: str
    berth: int
    eta: datetime
    etb: datetime
    etd: datetime
    cutoff: datetime

    @property
    def schedule(self) -> VesselSchedule:
        return VesselSchedule(
            eta=self.eta,
            etb=self.etb,
            etd=self.etd,
            cutoff=self.cutoff,
        )


@dataclass(frozen=True, slots=True)
class NewVesselVisit:
    """Dữ liệu thêm một chuyến, chưa làm sạch: thời điểm là chuỗi ISO-8601."""

    vessel_name: str
    voyage_no: str
    line: str
    berth: int
    eta: str
    etb: str
    etd: str
    cutoff: str


@dataclass(frozen=True, slots=True)
class VesselVisitChanges:
    """Dữ liệu sửa một chuyến (kèm `version`), chưa làm sạch; trường None là giữ
    nguyên."""

    version: int
    vessel_name: str | None = None
    voyage_no: str | None = None
    line: str | None = None
    berth: int | None = None
    eta: str | None = None
    etb: str | None = None
    etd: str | None = None
    cutoff: str | None = None


def _nfc(raw: str) -> str:
    """Chuẩn hóa Unicode NFC: chữ có dấu gõ dạng tổ hợp (NFD, vd. "A" + dấu mũ) và dạng
    dựng sẵn ("Â") thành cùng một chuỗi, để kiểm trùng, unique và cận độ dài đúng."""
    return unicodedata.normalize("NFC", raw)


def _collapse(raw: str) -> str:
    """Bỏ khoảng trắng đầu/cuối, gộp mọi chuỗi khoảng trắng giữa thành một dấu cách."""
    return " ".join(raw.split())


def clean_vessel_name(raw: str) -> str:
    """Tên tàu như sẽ lưu: chuẩn hóa NFC, gộp khoảng trắng, viết hoa."""
    return _collapse(_nfc(raw)).upper()


def clean_voyage_no(raw: str) -> str:
    """Số chuyến như sẽ lưu: chuẩn hóa NFC, gộp khoảng trắng, viết hoa.

    Chỉ viết hoa khi chuỗi toàn ký tự ASCII: `upper()` của Unicode có thể đổi ký tự lạ
    thành chữ ASCII (vd. "ß" thành "SS"), làm một số chuyến sai lọt qua
    `check_voyage_no`.
    """
    collapsed = _collapse(_nfc(raw))
    return collapsed.upper() if collapsed.isascii() else collapsed


def clean_line(raw: str) -> str:
    """Hãng tàu như sẽ lưu: chuẩn hóa NFC, bỏ khoảng trắng đầu/cuối, giữ nguyên chữ và
    khoảng trắng giữa."""
    return _nfc(raw).strip()


def _check_text(value: str, *, max_length: int) -> list[str]:
    """Chuỗi bắt buộc (đã làm sạch), tối đa `max_length` ký tự, không có ký tự điều
    khiển (vd. NUL, PostgreSQL không lưu được; tab hay xuống dòng giữa hãng tàu)."""
    if not value:
        return [REQUIRED]
    if not value.isprintable():
        return [INVALID_CHARACTER]
    if len(value) > max_length:
        return [TOO_LONG.format(max_length=max_length)]
    return []


def check_vessel_name(name: str) -> list[str]:
    """Lỗi của tên tàu đã qua `clean_vessel_name`; rỗng là hợp lệ."""
    return _check_text(name, max_length=VESSEL_NAME_MAX_LENGTH)


def check_line(line: str) -> list[str]:
    """Lỗi của hãng tàu đã qua `clean_line`; rỗng là hợp lệ."""
    return _check_text(line, max_length=LINE_MAX_LENGTH)


def check_voyage_no(voyage_no: str) -> list[str]:
    """Lỗi của số chuyến đã qua `clean_voyage_no`; rỗng là hợp lệ."""
    if not voyage_no:
        return [REQUIRED]
    if not VOYAGE_NO_PATTERN.fullmatch(voyage_no):
        return [VOYAGE_NO_INVALID]
    return []


def check_berth(berth: object) -> list[str]:
    """Lỗi của bến (số nguyên 1 hoặc 2); rỗng là hợp lệ. `True`, `1.0`, `"1"` sai."""
    if type(berth) is not int or berth not in BERTHS:
        return [BERTH_INVALID]
    return []


def parse_moment(raw: str) -> tuple[datetime | None, list[str]]:
    """Thời điểm UTC từ chuỗi ISO-8601 có múi giờ, và lỗi; có lỗi thì thời điểm là None.

    Bỏ khoảng trắng đầu/cuối. Rỗng: "Bắt buộc nhập."; không đọc được (kể cả ngày ngoài
    lịch, hay giờ vượt khoảng của `datetime` khi đổi về UTC): câu định dạng; đọc được
    mà không có múi giờ: câu thiếu múi giờ.

    Phần lẻ dưới mili-giây bị cắt bỏ: API trả thời điểm tới mili-giây, nên gửi lại đúng
    giá trị vừa đọc thì không tính là đổi.
    """
    text = raw.strip()
    if not text:
        return None, [REQUIRED]
    # `fromisoformat` của CPython bỏ qua phần sau ký tự NUL: chặn ký tự điều khiển.
    if not text.isprintable():
        return None, [MOMENT_INVALID]
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None, [MOMENT_INVALID]
    if moment.utcoffset() is None:
        return None, [MOMENT_WITHOUT_TIMEZONE]
    try:
        utc = moment.astimezone(UTC)
    except OverflowError:
        return None, [MOMENT_INVALID]
    return utc.replace(microsecond=utc.microsecond // 1000 * 1000), []


def check_schedule(
    *,
    eta: datetime | None,
    etb: datetime | None,
    etd: datetime | None,
    cutoff: datetime | None,
) -> FieldErrors:
    """Lỗi thứ tự của lịch; rỗng là hợp lệ. Thời điểm None (sai định dạng) thì bỏ qua
    các cặp có nó.

    - ETA ≤ ETB, sai thì lỗi ở `etb`;
    - ETB ≤ ETD, sai thì lỗi ở `etd`;
    - cut-off trước ETB (bằng ETB cũng sai) `[GIẢ ĐỊNH]`, sai thì lỗi ở `cutoff`.
    """
    errors: FieldErrors = {}
    if eta is not None and etb is not None and etb < eta:
        errors[ETB] = [ETB_BEFORE_ETA]
    if etb is not None and etd is not None and etd < etb:
        errors[ETD] = [ETD_BEFORE_ETB]
    if cutoff is not None and etb is not None and cutoff >= etb:
        errors[CUTOFF] = [CUTOFF_NOT_BEFORE_ETB]
    return errors


def _clean_field(name: str, raw: object) -> tuple[Any, list[str]]:
    """Giá trị như sẽ lưu của một trường và lỗi định dạng của nó (có lỗi thì giá trị
    là None)."""
    if raw is None:
        return None, [REQUIRED]
    if name == BERTH:
        problems = check_berth(raw)
        return (None if problems else raw), problems
    if not isinstance(raw, str):
        return None, [NOT_TEXT]
    if name in MOMENT_FIELDS:
        return parse_moment(raw)
    if name == VESSEL_NAME:
        value = clean_vessel_name(raw)
        problems = check_vessel_name(value)
    elif name == VOYAGE_NO:
        value = clean_voyage_no(raw)
        problems = check_voyage_no(value)
    else:
        value = clean_line(raw)
        problems = check_line(value)
    return (None if problems else value), problems


def _finish(values: dict[str, Any], errors: FieldErrors) -> VisitResult:
    """Chuyến từ giá trị của mọi trường (None là trường sai định dạng, lỗi đã ở
    `errors`), sau khi kiểm thứ tự của lịch."""
    errors = {
        **errors,
        **check_schedule(
            eta=values[ETA],
            etb=values[ETB],
            etd=values[ETD],
            cutoff=values[CUTOFF],
        ),
    }
    if errors:
        return None, errors
    return VesselVisitData(**values), {}


def new_visit(raw: NewVesselVisit) -> VisitResult:
    """Chuyến như sẽ lưu và lỗi theo trường (đủ trường, đúng định dạng, thứ tự thời
    gian); có lỗi thì chuyến là None. Chưa kiểm trùng (services kiểm)."""
    values: dict[str, Any] = {}
    errors: FieldErrors = {}
    for name in VISIT_FIELDS:
        values[name], problems = _clean_field(name, getattr(raw, name))
        if problems:
            errors[name] = problems
    return _finish(values, errors)


def apply_changes(current: VesselVisitData, changes: VesselVisitChanges) -> VisitResult:
    """Chuyến sau khi sửa (trường None của `changes` giữ giá trị hiện tại) và lỗi theo
    trường; có lỗi thì chuyến là None. Luật kiểm trên bản sau khi sửa: đổi ETA sang
    sau ETB hiện tại thì lỗi ở `etb`, dù `etb` không gửi."""
    values: dict[str, Any] = {}
    errors: FieldErrors = {}
    for name in VISIT_FIELDS:
        raw = getattr(changes, name)
        if raw is None:
            values[name] = getattr(current, name)
            continue
        values[name], problems = _clean_field(name, raw)
        if problems:
            errors[name] = problems
    return _finish(values, errors)


def visit_code(vessel_name: str, voyage_no: str) -> str:
    """Mã chuyến cho người đọc (`object_code` của nhật ký): `MSC ANNA / 245N`."""
    return f"{vessel_name} / {voyage_no}"


def _audit_value(value: object) -> object:
    """Thời điểm ghi ISO-8601 UTC (vd. `2026-11-15T07:00:00+00:00`); giá trị khác giữ
    nguyên."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def creation_audit(visit: VesselVisitData) -> dict[str, Any]:
    """`after` của nhật ký `VESSEL_VISIT_CREATE`: mọi trường."""
    return {name: _audit_value(getattr(visit, name)) for name in VISIT_FIELDS}


def update_audit(
    before: VesselVisitData,
    after: VesselVisitData,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `VESSEL_VISIT_UPDATE`: chỉ các khóa đã đổi."""
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    for name in VISIT_FIELDS:
        old_value, new_value = getattr(before, name), getattr(after, name)
        if old_value != new_value:
            old[name] = _audit_value(old_value)
            new[name] = _audit_value(new_value)
    return old, new
