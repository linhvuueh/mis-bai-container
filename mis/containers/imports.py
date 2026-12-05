"""Handler import container `CONTAINERS` (FR-25, FR-05; story 2.11 phần A).

Đăng ký vào pipeline import chung (`mis.common.imports`) từ `ContainersConfig.ready()`.
Không chạm `yard` (không đặt container vào ô: đó là "Tồn bãi ban đầu" của 2.11B), nên
cả lần ghi chạy trong một transaction, mỗi dòng một savepoint.

- Cột (theo thứ tự): Số container, Hướng hàng, Loại hàng (bắt buộc); Lớp IMDG, VGM
  (kg), Nhiệt độ cài đặt (°C), Số seal, Tên tàu, Số chuyến, Cảng đích (POD), Hãng tàu.
- Hướng hàng nhận mã hoặc nhãn tiếng Việt, không phân biệt hoa thường: `EXPORT`/"Xuất",
  `IMPORT`/"Nhập", `EMPTY`/"Rỗng" (cả không dấu: "xuat", "nhap", "rong"); loại hàng
  `GP`/`RF`/`DG`. Handler chuẩn hóa về mã
  rồi mới đưa cho `containers.rules.visit.check_visit_data` (cùng luật, cùng câu với
  mọi nguồn tạo lượt khác).
- Chuyến: "Tên tàu" và "Số chuyến" đi cùng nhau; cặp đã làm sạch tìm trong snapshot
  (map cặp -> id chuyến). Không có, hoặc chuyến đã hủy (story 6.6), thì lỗi ở "Tên
  tàu".
- Hai dòng cùng số container: dòng sau lỗi "Trùng số container với dòng {r}." (chỉ dòng
  hợp lệ mới giữ số).
- Kết quả theo lượt đang mở cùng số (snapshot `containers.services.open_visits`):
  - không có: `CREATE` (lượt `EXPECTED`);
  - có và tương thích (`visit_compatibility`, ARRIVAL): `UPDATE` khi dòng điền thêm
    trường đang trống hay lệch thuộc tính (`merge_attributes`; lệch thì Alert
    ATTRIBUTE_MISMATCH lúc ghi, giữ giá trị cũ), không thì `UNCHANGED`;
  - có mà không tương thích: lỗi `VISIT_CONFLICT` ở "Số container" ngay ở xem trước.
- Ghi bằng `containers.services.import_arrival_visit` (`ensure_visit` ARRIVAL là chốt
  chặn cuối, rồi AuditEntry `CONTAINER_VISIT_CREATE`/`CONTAINER_VISIT_UPDATE`).
  VGM vượt `MIS_MAX_VGM_KG` vẫn nhập; `ensure_visit` mở Alert VGM_EXCEEDED. Lỗi của
  lần ghi gắn về cột của mẫu (`on_columns`).

Import tồn bãi ban đầu (`mis/yard/imports.py`, story 2.11 phần B) dùng lại phần đọc dòng
ở đây, không chép: `COLUMNS`, `snapshot`/`ContainerSnapshot`, `check_row`, `number_key`,
`visit_action`, `on_columns`, `DUPLICATE_IN_FILE`.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog import services as catalog_services
from mis.catalog.rules import vessel_visit as vessel_rules
from mis.catalog.rules.layout import BlockDirection
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CellType
from mis.common.imports import Column
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.pagination import MAX_LIMIT
from mis.containers import services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.iso6346 import normalize_number
from mis.containers.rules.visit import VisitPurpose

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor
    from mis.common.imports import ImportRow

KIND = "CONTAINERS"
LABEL = "Container"

# Trường của file mẫu ngoài dữ kiện lượt: cặp chuyến thay cho id chuyến.
VESSEL_NAME = "vessel_name"
VOYAGE_NO = "voyage_no"

DUPLICATE_IN_FILE = "Trùng số container với dòng {row}."
VESSEL_PAIR_INCOMPLETE = "Nhập cả Tên tàu và Số chuyến, hoặc để trống cả hai."
VESSEL_VISIT_NOT_FOUND = "Không có chuyến {name} / {voyage} ở Tàu/chuyến."
VESSEL_VISIT_CANCELLED = "Chuyến {name} / {voyage} đã hủy."

COLUMNS = (
    Column(
        visit_rules.NUMBER,
        "Số container",
        hint="11 ký tự theo ISO 6346, đúng chữ số kiểm tra, vd. TCXU 075954 3.",
    ),
    Column(
        visit_rules.DIRECTION,
        "Hướng hàng",
        hint=(
            "EXPORT (Xuất), IMPORT (Nhập) hoặc EMPTY (Rỗng); nhận mã hoặc nhãn, có "
            "dấu hay không dấu."
        ),
    ),
    Column(visit_rules.KIND, "Loại hàng", hint="GP, RF hoặc DG."),
    Column(
        visit_rules.IMDG_CLASS,
        "Lớp IMDG",
        required=False,
        hint=(
            "Bắt buộc với hàng DG, để trống với loại khác: 1.1-1.6, 2.1-2.3, 3, "
            "4.1-4.3, 5.1, 5.2, 6.1, 6.2, 7, 8 hoặc 9."
        ),
    ),
    Column(
        visit_rules.VGM_KG,
        "VGM (kg)",
        CellType.INTEGER,
        required=False,
        hint=(
            "Số nguyên 1 đến 99.999. Vượt VGM tối đa vẫn nhập, kèm cảnh báo VGM vượt "
            "mức."
        ),
    ),
    Column(
        visit_rules.SET_TEMPERATURE_C,
        "Nhiệt độ cài đặt (°C)",
        required=False,
        hint=(
            "Chỉ container RF: -40,0 đến 30,0, tối đa một chữ số thập phân, vd. -18,5."
        ),
    ),
    Column(
        visit_rules.SEAL_NO,
        "Số seal",
        required=False,
        hint="1 đến 20 ký tự: chữ không dấu, số, dấu gạch ngang.",
    ),
    Column(
        VESSEL_NAME,
        "Tên tàu",
        required=False,
        hint="Đi cùng Số chuyến; chuyến phải có ở Tàu/chuyến. Vd. MSC ANNA.",
    ),
    Column(
        VOYAGE_NO,
        "Số chuyến",
        required=False,
        hint="Đi cùng Tên tàu. Vd. 245N.",
    ),
    Column(
        visit_rules.POD,
        "Cảng đích (POD)",
        required=False,
        hint="Mã UN/LOCODE 5 ký tự, vd. SGSIN.",
    ),
    Column(visit_rules.LINE, "Hãng tàu", required=False, hint="Tối đa 60 ký tự."),
)

# Nhãn nhận được (đã chuẩn hóa NFC, chữ thường) -> mã.
DIRECTION_ALIASES: dict[str, BlockDirection] = {
    **{direction.value.casefold(): direction for direction in BlockDirection},
    "xuất": BlockDirection.EXPORT,
    "nhập": BlockDirection.IMPORT,
    "rỗng": BlockDirection.EMPTY,
    # Gõ không dấu (thường gặp trong Excel).
    "xuat": BlockDirection.EXPORT,
    "nhap": BlockDirection.IMPORT,
    "rong": BlockDirection.EMPTY,
}
KIND_ALIASES: dict[str, CargoKind] = {kind.value.casefold(): kind for kind in CargoKind}

type VesselKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ContainerSnapshot:
    """Dữ liệu hiện có mà `validate` cần: lượt đang mở theo số, chuyến theo cặp (tên
    tàu, số chuyến) đã làm sạch, id các chuyến đã hủy (story 6.6)."""

    open_visits: dict[str, services.OpenVisit]
    vessel_visits: dict[VesselKey, int]
    cancelled_visits: frozenset[int]


def _vessel_visits() -> tuple[dict[VesselKey, int], frozenset[int]]:
    visits: dict[VesselKey, int] = {}
    cancelled: set[int] = set()
    offset = 0
    while True:
        page = catalog_services.list_vessel_visits(limit=MAX_LIMIT, offset=offset)
        for view in page.items:
            visits[view.vessel_name, view.voyage_no] = view.id
            if view.cancelled_at is not None:
                cancelled.add(view.id)
        offset += len(page.items)
        if not page.items or offset >= page.count:
            return visits, frozenset(cancelled)


def snapshot() -> ContainerSnapshot:
    """Mọi lượt đang mở và mọi chuyến (kể cả chuyến đã hủy, để báo đúng lỗi). Chỉ
    đọc."""
    visits, cancelled = _vessel_visits()
    return ContainerSnapshot(
        open_visits=services.open_visits(),
        vessel_visits=visits,
        cancelled_visits=cancelled,
    )


def _alias[E](aliases: Mapping[str, E], raw: object) -> E | object:
    """Mã của một nhãn (không phân biệt hoa thường, bỏ khoảng trắng hai đầu); không
    khớp thì trả lại giá trị thô để luật báo "không nằm trong danh sách"."""
    if not isinstance(raw, str):
        return raw
    key = unicodedata.normalize("NFC", raw.strip()).casefold()
    return aliases.get(key, raw)


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _vessel_visit(
    values: Mapping[str, Any],
    snap: ContainerSnapshot,
) -> tuple[int | None, list[FieldError]]:
    """Id chuyến của cặp (Tên tàu, Số chuyến), hoặc lỗi (không có chuyến, chuyến đã
    hủy); cả hai trống thì không có."""
    raw_name, raw_voyage = values.get(VESSEL_NAME), values.get(VOYAGE_NO)
    if _blank(raw_name) and _blank(raw_voyage):
        return None, []
    if _blank(raw_name):
        return None, [FieldError(VESSEL_NAME, VESSEL_PAIR_INCOMPLETE)]
    if _blank(raw_voyage):
        return None, [FieldError(VOYAGE_NO, VESSEL_PAIR_INCOMPLETE)]
    name = vessel_rules.clean_vessel_name(str(raw_name))
    voyage = vessel_rules.clean_voyage_no(str(raw_voyage))
    visit_id = snap.vessel_visits.get((name, voyage))
    if visit_id is None:
        message = VESSEL_VISIT_NOT_FOUND.format(name=name, voyage=voyage)
        return None, [FieldError(VESSEL_NAME, message)]
    if visit_id in snap.cancelled_visits:
        message = VESSEL_VISIT_CANCELLED.format(name=name, voyage=voyage)
        return None, [FieldError(VESSEL_NAME, message)]
    return visit_id, []


def _visit_input(
    values: Mapping[str, Any],
    vessel_visit_id: int | None,
) -> dict[str, object]:
    """Dữ liệu vào `check_visit_data`/`ensure_visit` từ một dòng (hướng, loại đã đổi
    về mã)."""
    data: dict[str, object] = {
        name: values.get(name)
        for name in visit_rules.VISIT_FIELDS
        if name != visit_rules.VESSEL_VISIT_ID
    }
    data[visit_rules.DIRECTION] = _alias(DIRECTION_ALIASES, data[visit_rules.DIRECTION])
    data[visit_rules.KIND] = _alias(KIND_ALIASES, data[visit_rules.KIND])
    data[visit_rules.VESSEL_VISIT_ID] = vessel_visit_id
    return data


def check_row(
    values: Mapping[str, Any],
    snap: ContainerSnapshot,
) -> tuple[visit_rules.VisitData | None, dict[str, object], list[FieldError]]:
    """(dữ kiện đã qua luật hoặc None, dữ liệu vào `ensure_visit`, lỗi theo trường)."""
    vessel_visit_id, errors = _vessel_visit(values, snap)
    data = _visit_input(values, vessel_visit_id)
    visit_data, field_errors = visit_rules.check_visit_data(data)
    errors += [
        FieldError(
            VESSEL_NAME if field == visit_rules.VESSEL_VISIT_ID else field,
            message,
        )
        for field, messages in field_errors.items()
        for message in messages
    ]
    return visit_data, data, errors


def number_key(values: Mapping[str, Any]) -> str | None:
    """Số container như sẽ lưu, khi số đúng ISO 6346; không thì None."""
    raw = values.get(visit_rules.NUMBER)
    if not isinstance(raw, str) or _blank(raw) or check_number(raw) is not None:
        return None
    return normalize_number(raw)


def visit_action(
    visit_data: visit_rules.VisitData,
    snap: ContainerSnapshot,
    purpose: VisitPurpose = VisitPurpose.ARRIVAL,
) -> tuple[RowAction | None, FieldError | None]:
    """Kết quả của một dòng hợp lệ theo lượt đang mở cùng số, hoặc lỗi
    VISIT_CONFLICT theo bảng tương thích của `purpose` (mặc định `ARRIVAL`; danh sách
    xếp của story 6.1 dùng `VESSEL_LOAD`)."""
    current = snap.open_visits.get(visit_data.number)
    if current is None:
        return RowAction.CREATE, None
    if not visit_rules.visit_compatibility(
        purpose,
        current.stage,
        current.direction,
        visit_data.direction,
    ):
        message = visit_rules.visit_conflict_message(
            current.number,
            current.stage,
            current.direction,
        )
        return None, FieldError(
            visit_rules.NUMBER,
            message,
            ErrorCode.VISIT_CONFLICT.value,
        )
    merged, mismatches = visit_rules.merge_attributes(
        current.attributes,
        visit_data.attributes,
    )
    if mismatches or merged != current.attributes:
        return RowAction.UPDATE, None
    return RowAction.UNCHANGED, None


def validate(rows: Sequence[ImportRow], snap: ContainerSnapshot) -> list[RowCheck]:
    """Kiểm từng dòng (docstring module). Không ghi gì."""
    first_row: dict[str, int] = {}
    checks = []
    for row in rows:
        visit_data, _, errors = check_row(row.values, snap)
        number = number_key(row.values)
        if number is not None and number in first_row:
            errors.append(
                FieldError(
                    visit_rules.NUMBER,
                    DUPLICATE_IN_FILE.format(row=first_row[number]),
                ),
            )
        action = None
        if not errors and visit_data is not None:
            action, conflict = visit_action(visit_data, snap)
            if conflict is not None:
                errors.append(conflict)
        if errors or action is None or visit_data is None:
            checks.append(RowCheck(row=row.row, action=None, errors=tuple(errors)))
            continue
        # Chỉ dòng hợp lệ mới giữ số: bản sửa của một dòng lỗi phía trên vẫn nhập được.
        first_row[visit_data.number] = row.row
        checks.append(RowCheck(row=row.row, action=action))
    return checks


def on_columns(error: DomainError) -> DomainError:
    """Lỗi của services gắn về cột của file mẫu (cùng mã, cùng câu): lỗi không theo
    trường (vd. 409 VISIT_CONFLICT) về "Số container"; `vessel_visit_id` về "Tên
    tàu"."""
    if not error.fields:
        return DomainError(
            error.code,
            error.message,
            fields={visit_rules.NUMBER: [error.message]},
        )
    fields: dict[str, list[str]] = {}
    for field, messages in error.fields.items():
        column = VESSEL_NAME if field == visit_rules.VESSEL_VISIT_ID else field
        fields.setdefault(column, []).extend(messages)
    return DomainError(error.code, error.message, fields=fields)


def commit_row(actor: Actor, row: ImportRow, snap: ContainerSnapshot) -> RowAction:
    """Ghi một dòng hợp lệ (trong transaction và savepoint của pipeline) qua
    `import_arrival_visit`; `ensure_visit` là chốt chặn cuối (lượt đổi giữa lúc kiểm
    lại và lúc ghi thì 409 `VISIT_CONFLICT`, dòng bị bỏ)."""
    visit_data, data, errors = check_row(row.values, snap)
    if visit_data is None or errors:
        fields: dict[str, list[str]] = {}
        for error in errors:
            fields.setdefault(error.field or visit_rules.NUMBER, []).append(
                error.message,
            )
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=fields)
    try:
        result = services.import_arrival_visit(actor, data)
    except DomainError as error:
        raise on_columns(error) from error
    if result.created:
        return RowAction.CREATE
    return RowAction.UPDATE if result.changed else RowAction.UNCHANGED


CONTAINERS = ImportHandler(
    kind=KIND,
    label=LABEL,
    columns=COLUMNS,
    snapshot=snapshot,
    validate=validate,
    commit_row=commit_row,
)
