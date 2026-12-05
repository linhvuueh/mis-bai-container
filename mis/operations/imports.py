"""Handler import tàu/chuyến `VESSEL_VISITS` (FR-25, FR-01; story 2.10 phần B).

Đăng ký vào pipeline import chung (`mis.common.imports`) từ `OperationsConfig.ready()`.
Cả lần ghi chạy trong một transaction (mỗi dòng một savepoint). Story 6.6: dòng đổi ETA
hay cut-off của chuyến có kế hoạch tàu sinh kế hoạch thay thế, nên dòng sửa đổi ETA hay
cut-off khóa trước kế hoạch, lệnh, block và Container của chuyến
(`prelock_visit_plans`) rồi mới khóa dòng chuyến; dòng chỉ đổi trường khác không khóa
thêm gì. Nhiều dòng như vậy trong cùng transaction có thể khóa block sau Container của
dòng trước (deadlock thì `@entrypoint` chạy lại cả lần ghi).

- Cột: Tên tàu, Số chuyến, Hãng tàu, Bến, ETA, ETB, ETD, Cut-off (đều bắt buộc).
- Kiểm bằng `visit_rules.new_visit` (cùng luật, cùng câu với form của story 2.3); ghi
  bằng `create_vessel_visit_core` / `update_vessel_visit_core` (nhật ký và
  `after_vessel_schedule_change` đi theo hai hàm lõi này).
- Cặp (tên tàu, số chuyến) sau khi chuẩn hóa trùng:
  - chuyến đã có: cập nhật mọi trường của dòng (`UPDATE`); không đổi gì: `UNCHANGED`;
  - chuyến đã hủy (story 6.6): dòng giống hệt vẫn `UNCHANGED` (không gọi hàm sửa);
    dòng đổi gì đó là dòng lỗi "Chuyến {code} đã hủy, không sửa được." ở `vessel_name`,
    ở cả pha kiểm lẫn pha ghi (đọc lại dưới khóa dòng);
  - một dòng hợp lệ trước đó trong file: dòng sau lỗi "Trùng chuyến với dòng {n}." ở
    `voyage_no` (dòng lỗi phía trên không giữ cặp).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog import services as catalog_services
from mis.catalog.rules import vessel_visit as visit_rules
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CellType
from mis.common.imports import Column
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.pagination import MAX_LIMIT
from mis.operations import services
from mis.operations.rules import visit_cancel as visit_cancel_rules

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mis.common.actors import Actor
    from mis.common.imports import ImportRow

KIND = "VESSEL_VISITS"
LABEL = "Tàu/chuyến"
DUPLICATE_IN_FILE = "Trùng chuyến với dòng {row}."

type VisitKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class KnownVisit:
    """Một chuyến đã lưu: dữ liệu hiện tại và chuyến đã hủy chưa (story 6.6)."""

    data: visit_rules.VesselVisitData
    cancelled: bool


# Cặp (tên tàu, số chuyến) đã lưu -> chuyến hiện tại.
type VisitSnapshot = dict[VisitKey, KnownVisit]

COLUMNS = (
    Column(visit_rules.VESSEL_NAME, "Tên tàu", hint="Vd. MSC ANNA."),
    Column(visit_rules.VOYAGE_NO, "Số chuyến", hint="Vd. 245N."),
    Column(visit_rules.LINE, "Hãng tàu", hint="Vd. MSC."),
    Column(
        visit_rules.BERTH,
        "Bến",
        CellType.INTEGER,
        hint="1 (QC15-QC17, phía F) hoặc 2 (QC18-QC21, phía H).",
    ),
    Column(visit_rules.ETA, "ETA", CellType.MOMENT),
    Column(visit_rules.ETB, "ETB", CellType.MOMENT, hint="Bằng hoặc sau ETA."),
    Column(visit_rules.ETD, "ETD", CellType.MOMENT, hint="Bằng hoặc sau ETB."),
    Column(visit_rules.CUTOFF, "Cut-off", CellType.MOMENT, hint="Trước ETB."),
)


def _new_visit(values: Any) -> visit_rules.NewVesselVisit:
    """Dữ liệu thêm chuyến từ một dòng. Ô trống là None: luật báo "Bắt buộc nhập."."""
    return visit_rules.NewVesselVisit(
        **{name: values.get(name) for name in visit_rules.VISIT_FIELDS},
    )


def _key(values: Any) -> VisitKey | None:
    """Cặp (tên tàu, số chuyến) đã chuẩn hóa như lúc lưu; None khi một trong hai sai."""
    raw_name = values.get(visit_rules.VESSEL_NAME)
    raw_voyage = values.get(visit_rules.VOYAGE_NO)
    if not isinstance(raw_name, str) or not isinstance(raw_voyage, str):
        return None
    name = visit_rules.clean_vessel_name(raw_name)
    voyage = visit_rules.clean_voyage_no(raw_voyage)
    if visit_rules.check_vessel_name(name) or visit_rules.check_voyage_no(voyage):
        return None
    return name, voyage


def _cancelled_error(data: visit_rules.VesselVisitData) -> FieldError:
    """Lỗi của dòng đổi một chuyến đã hủy, ở `vessel_name`."""
    code = visit_rules.visit_code(data.vessel_name, data.voyage_no)
    return FieldError(
        visit_rules.VESSEL_NAME,
        visit_cancel_rules.VISIT_CANCELLED_NOT_EDITABLE.format(code=code),
    )


def snapshot() -> VisitSnapshot:
    """Mọi chuyến hiện có, theo cặp (tên tàu, số chuyến). Chỉ đọc."""
    visits: VisitSnapshot = {}
    offset = 0
    while True:
        page = services.list_vessel_visits(limit=MAX_LIMIT, offset=offset)
        for view in page.items:
            visits[view.vessel_name, view.voyage_no] = KnownVisit(
                data=visit_rules.VesselVisitData(
                    **{name: getattr(view, name) for name in visit_rules.VISIT_FIELDS},
                ),
                cancelled=view.cancelled_at is not None,
            )
        offset += len(page.items)
        if not page.items or offset >= page.count:
            return visits


def validate(rows: Sequence[ImportRow], visits: VisitSnapshot) -> list[RowCheck]:
    """Kiểm từng dòng (docstring module). Không ghi gì."""
    first_row: dict[VisitKey, int] = {}
    checks = []
    for row in rows:
        data, field_errors = visit_rules.new_visit(_new_visit(row.values))
        errors = [
            FieldError(field, message)
            for field, messages in field_errors.items()
            for message in messages
        ]
        key = _key(row.values)
        if key is not None and key in first_row:
            errors.append(
                FieldError(
                    visit_rules.VOYAGE_NO,
                    DUPLICATE_IN_FILE.format(row=first_row[key]),
                ),
            )
        elif key is not None and not errors and data is not None:
            # Chỉ dòng hợp lệ mới giữ cặp: bản sửa của một dòng lỗi phía trên (cùng
            # chuyến) vẫn nhập được.
            first_row[key] = row.row
        if errors or data is None:
            checks.append(RowCheck(row=row.row, action=None, errors=tuple(errors)))
            continue
        current = visits.get((data.vessel_name, data.voyage_no))
        if current is None:
            action = RowAction.CREATE
        elif current.data == data:
            action = RowAction.UNCHANGED
        elif current.cancelled:
            # Dòng lỗi không giữ cặp (như các dòng lỗi khác).
            if key is not None and first_row.get(key) == row.row:
                del first_row[key]
            error = _cancelled_error(data)
            checks.append(RowCheck(row=row.row, action=None, errors=(error,)))
            continue
        else:
            action = RowAction.UPDATE
        checks.append(RowCheck(row=row.row, action=action))
    return checks


def commit_row(actor: Actor, row: ImportRow, visits: VisitSnapshot) -> RowAction:
    """Ghi một dòng hợp lệ (trong transaction và savepoint của pipeline). Chuyến đã có
    thì sửa qua đúng điểm vào sửa của story 2.3, với `version` đọc bằng khóa dòng trong
    cùng transaction."""
    new = _new_visit(row.values)
    data, errors = visit_rules.new_visit(new)
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    visit_id = catalog_services.find_vessel_visit_id(data.vessel_name, data.voyage_no)
    if visit_id is None:
        services.create_vessel_visit_core(actor, new)
        return RowAction.CREATE
    fields = {name: getattr(new, name) for name in visit_rules.VISIT_FIELDS}
    # Thứ tự khóa (`common/locks.py`, story 6.6): dòng đổi ETA hay cut-off khóa kế hoạch
    # tàu, lệnh, block, Container của chuyến trước dòng VesselVisit (`version` chưa
    # dùng ở bước này); `update_vessel_visit_core` dùng đúng tập đã khóa.
    prelock = services.prelock_visit_plans(
        visit_id,
        visit_rules.VesselVisitChanges(version=0, **fields),
    )
    locked = catalog_services.lock_vessel_visit_row(visit_id)
    if locked is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if locked.cancelled_at is not None:
        # Chuyến đã hủy (đọc dưới khóa): giống hệt thì giữ nguyên, không gọi hàm sửa.
        if locked.data == data:
            return RowAction.UNCHANGED
        error = _cancelled_error(data)
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={visit_rules.VESSEL_NAME: [error.message]},
        )
    changes = visit_rules.VesselVisitChanges(version=locked.version, **fields)
    view = services.update_vessel_visit_core(
        actor,
        visit_id,
        changes,
        prelocked=prelock,
    )
    return RowAction.UNCHANGED if view.version == locked.version else RowAction.UPDATE


VESSEL_VISITS = ImportHandler(
    kind=KIND,
    label=LABEL,
    columns=COLUMNS,
    snapshot=snapshot,
    validate=validate,
    commit_row=commit_row,
)
