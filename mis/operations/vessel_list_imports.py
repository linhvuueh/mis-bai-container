"""Handler import danh sách dỡ `DISCHARGE_LIST` và danh sách xếp `LOAD_LIST` của một
chuyến (FR-14, FR-25; AD-9, AD-13, AD-20, AD-28; story 6.1 phần A).

Đăng ký vào pipeline import chung (`mis.common.imports`) từ `OperationsConfig.ready()`.
Chỉ Điều độ/Quản trị dùng được (không `extra_roles`).

- Cột: dùng lại các cột của import container (`containers.imports.COLUMNS`: số
  container, hướng, loại, IMDG, VGM, nhiệt độ, seal, Tên tàu, Số chuyến, POD, hãng) và
  phần đọc dòng (`check_row`, `number_key`, `visit_action`); riêng "Tên tàu" và "Số
  chuyến" bắt buộc (mọi dòng thuộc một chuyến). File mẫu, câu lỗi đổi kiểu ô như
  import container.
- Một file, một chuyến, một kế hoạch: chuyến của file lấy theo dòng hợp lệ đầu tiên
  (ở pha ghi: chuyến của kế hoạch đã tạo); dòng khác chuyến lỗi "Mọi dòng của file phải
  cùng một chuyến (…)." ở "Tên tàu".
- Lỗi dòng khi kiểm file (đúng dòng, đúng cột):
  - sai chữ số kiểm tra, DG thiếu lớp IMDG, ... (luật của `check_visit_data`);
  - thiếu cặp chuyến, chuyến không có ở Tàu/chuyến, chuyến đã hủy ("Chuyến … đã
    hủy.": `containers.imports.check_row` và
    `operations.services.unusable_vessel_visits`, story 6.6);
  - trùng số container trong file (chỉ dòng hợp lệ giữ số);
  - container đã có trong danh sách của cùng chuyến (VesselListItem của chuyến mà lệnh
    chưa `CANCELLED`): "Container … đã có trong danh sách của chuyến …";
  - `VISIT_CONFLICT` theo bảng tương thích (`ARRIVAL` cho dỡ: lượt phải `EXPECTED`;
    `VESSEL_LOAD` cho xếp: `EXPECTED` hoặc `IN_YARD`, cùng hướng);
  - container đang có lệnh khác chưa xong (`CONTAINER_HAS_ORDER`).
  Dòng hợp lệ luôn là `CREATE` (sinh một lệnh và một dòng danh sách).
- Ghi theo lô (`CommitBatches`, `MIS_IMPORT_COMMIT_BATCH` dòng mỗi lô, mỗi lô một
  transaction; theo thứ tự file). Đầu mỗi lô, theo thứ tự khóa AD-28: dòng task kiểm
  (pipeline) → kế hoạch của lần import (`begin`: lô đầu tạo `KH-…` `COMPUTING`, các lô
  sau và lần chạy lại dùng lại; `operations.services.lock_import_plan_core`; chuyến của
  file đã hủy thì không tạo hay khóa kế hoạch, mọi dòng của lô báo lỗi) → block
  của claim rồi dòng Container của mọi container có lượt mở trong file (`lock`:
  `lock_containers_facts`). Snapshot đọc kế hoạch qua `ImportContext` (`wants_context`).
  Mỗi dòng: lượt qua `containers.services.import_visit` (purpose như trên, gắn chuyến;
  nhật ký lượt như import container), rồi `create_plan_order_core` (lệnh `DISCHARGE` ở
  `PLANNING`, hay `LOAD` ở `PENDING_APPROVAL` kèm `mark_leaving`/`HELD`; nhật ký tạo
  lệnh có `import_id`, mã kế hoạch và lý do tự sinh). `DomainError` thì bỏ dòng.
- Kết thúc (`finish`, sau lô cuối, cả khi chạy lại một lần import đã ghi hết lô):
  `finish_import_plan_core` tạo job `VESSEL_BATCH` cho các lệnh dỡ (hoặc chuyển kế
  hoạch chỉ có lệnh xếp sang `PENDING_APPROVAL`, kế hoạch không còn lệnh nào sang
  `CANCELLED`) và ghi một nhật ký `VESSEL_PLAN_CREATE`. Idempotent.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mis.catalog import services as catalog_services
from mis.catalog.rules import vessel_visit as vessel_rules
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CommitBatches
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.containers import imports as container_imports
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import VisitPurpose
from mis.operations import services
from mis.operations.rules import vessel_plan as plan_rules
from mis.operations.rules import visit_cancel as visit_cancel_rules
from mis.operations.rules.vessel_plan import ListKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor
    from mis.common.imports import ImportContext
    from mis.common.imports import ImportRow

DISCHARGE_KIND = "DISCHARGE_LIST"
DISCHARGE_LABEL = "Danh sách dỡ"
LOAD_KIND = "LOAD_LIST"
LOAD_LABEL = "Danh sách xếp"

NUMBER = visit_rules.NUMBER
VESSEL_NAME = container_imports.VESSEL_NAME
VOYAGE_NO = container_imports.VOYAGE_NO

_VOYAGE_HINTS = {
    VESSEL_NAME: (
        "Bắt buộc, đi cùng Số chuyến; chuyến phải có ở Tàu/chuyến. Mọi dòng của file "
        "cùng một chuyến. Vd. MSC ANNA."
    ),
    VOYAGE_NO: "Bắt buộc, đi cùng Tên tàu. Vd. 245N.",
}

COLUMNS = tuple(
    dataclasses.replace(column, required=True, hint=_VOYAGE_HINTS[column.field])
    if column.field in _VOYAGE_HINTS
    else column
    for column in container_imports.COLUMNS
)

# Mục đích của `ensure_visit` theo loại danh sách.
PURPOSES: dict[ListKind, VisitPurpose] = {
    ListKind.DISCHARGE: VisitPurpose.ARRIVAL,
    ListKind.LOAD: VisitPurpose.VESSEL_LOAD,
}


@dataclass(frozen=True, slots=True)
class VesselListSnapshot:
    """Dữ liệu `validate` và `commit_row` cần: lần import, lượt mở và chuyến (như import
    container), dòng danh sách và lệnh đang có (`VesselListFacts`), kế hoạch của lần
    import (None ở pha kiểm), và mã chuyến cho người đọc theo id."""

    context: ImportContext
    containers: container_imports.ContainerSnapshot
    facts: services.VesselListFacts
    plan: services.PlanRef | None
    voyage_codes: Mapping[int, str]


def snapshot(context: ImportContext) -> VesselListSnapshot:
    """Lượt mở, chuyến, dòng danh sách, lệnh đang hoạt động, kế hoạch của lần import.
    Chỉ đọc."""
    containers = container_imports.snapshot()
    return VesselListSnapshot(
        context=context,
        containers=containers,
        facts=services.vessel_list_facts(),
        plan=services.import_plan(context.import_id),
        voyage_codes={
            visit_id: vessel_rules.visit_code(name, voyage)
            for (name, voyage), visit_id in containers.vessel_visits.items()
        },
    )


def _voyage_code(visit_id: int, snap: VesselListSnapshot) -> str:
    return snap.voyage_codes.get(visit_id, f"#{visit_id}")


def _row_voyage(
    data: Mapping[str, object],
    errors: list[FieldError],
    voyage: int | None,
    snap: VesselListSnapshot,
) -> int | None:
    """Chuyến của một dòng đã qua `check_row` (thêm lỗi vào `errors`): thiếu cặp chuyến,
    chuyến không dùng được, khác chuyến của file (`voyage`, khi đã biết)."""
    visit_id = data.get(visit_rules.VESSEL_VISIT_ID)
    if not isinstance(visit_id, int):
        if not any(error.field in {VESSEL_NAME, VOYAGE_NO} for error in errors):
            errors.append(FieldError(VESSEL_NAME, plan_rules.VOYAGE_REQUIRED))
        return None
    if (problem := snap.facts.unusable_voyages.get(visit_id)) is not None:
        errors.append(FieldError(VESSEL_NAME, problem))
        return None
    if voyage is not None and visit_id != voyage:
        message = plan_rules.ONE_VOYAGE_PER_FILE.format(
            voyage=_voyage_code(voyage, snap),
        )
        errors.append(FieldError(VESSEL_NAME, message))
        return None
    return visit_id


def _container_error(
    visit_data: visit_rules.VisitData,
    visit_id: int,
    kind: ListKind,
    snap: VesselListSnapshot,
) -> FieldError | None:
    """Lỗi theo lượt đang mở cùng số, theo thứ tự: đã có trong danh sách của chuyến,
    `VISIT_CONFLICT`, đang có lệnh khác (`CONTAINER_HAS_ORDER`)."""
    current = snap.containers.open_visits.get(visit_data.number)
    if current is not None and (visit_id, current.id) in snap.facts.listed:
        return FieldError(
            NUMBER,
            plan_rules.ALREADY_LISTED.format(
                number=format_number_display(visit_data.number),
                voyage=_voyage_code(visit_id, snap),
            ),
        )
    _, conflict = container_imports.visit_action(
        visit_data,
        snap.containers,
        PURPOSES[kind],
    )
    if conflict is not None:
        return conflict
    if current is not None and (code := snap.facts.active_orders.get(current.id)):
        return FieldError(
            NUMBER,
            services.CONTAINER_HAS_ORDER_MESSAGE.format(
                number=format_number_display(visit_data.number),
                code=code,
            ),
            ErrorCode.CONTAINER_HAS_ORDER.value,
        )
    return None


def _validate(
    kind: ListKind,
    rows: Sequence[ImportRow],
    snap: VesselListSnapshot,
) -> list[RowCheck]:
    """Kiểm từng dòng theo thứ tự file (docstring module). Không ghi gì."""
    voyage = None if snap.plan is None else snap.plan.vessel_visit_id
    first_row: dict[str, int] = {}
    checks = []
    for row in rows:
        visit_data, data, errors = container_imports.check_row(
            row.values,
            snap.containers,
        )
        visit_id = _row_voyage(data, errors, voyage, snap)
        number = container_imports.number_key(row.values)
        if number is not None and number in first_row:
            errors.append(
                FieldError(
                    NUMBER,
                    container_imports.DUPLICATE_IN_FILE.format(row=first_row[number]),
                ),
            )
        if not errors and visit_data is not None and visit_id is not None:
            problem = _container_error(visit_data, visit_id, kind, snap)
            if problem is not None:
                errors.append(problem)
        if errors or visit_data is None or visit_id is None:
            checks.append(RowCheck(row=row.row, action=None, errors=tuple(errors)))
            continue
        # Dòng hợp lệ đầu tiên chốt chuyến của file; chỉ dòng hợp lệ mới giữ số.
        voyage = visit_id
        first_row[visit_data.number] = row.row
        checks.append(RowCheck(row=row.row, action=RowAction.CREATE))
    return checks


def commit_order(row: ImportRow) -> int:
    """Thứ tự ghi: theo dòng của file."""
    return row.row


def lock(rows: Sequence[ImportRow]) -> None:
    """Đầu mỗi lô, sau kế hoạch (`begin`) và trước snapshot: khóa block của mọi claim
    rồi dòng Container của mọi container có lượt mở trong file
    (`operations.services.lock_containers_facts`, thứ tự ở `common/locks.py`). Lượt
    sắp tạo (dòng dỡ của container mới) chưa ai thấy nên không cần khóa."""
    numbers = {
        number
        for row in rows
        if (number := container_imports.number_key(row.values)) is not None
    }
    visits = containers_services.open_visits(numbers) if numbers else {}
    services.lock_containers_facts(visit.id for visit in visits.values())


def _file_voyage(rows: Sequence[ImportRow]) -> int | None:
    """Chuyến của dòng hợp lệ đầu tiên có cặp chuyến tìm được (các dòng hợp lệ của pha
    kiểm cùng một chuyến)."""
    for row in sorted(rows, key=commit_order):
        name, voyage = row.values.get(VESSEL_NAME), row.values.get(VOYAGE_NO)
        if not isinstance(name, str) or not isinstance(voyage, str):
            continue
        visit_id = catalog_services.find_vessel_visit_id(
            vessel_rules.clean_vessel_name(name),
            vessel_rules.clean_voyage_no(voyage),
        )
        if visit_id is not None:
            return visit_id
    return None


def begin(actor: Actor, rows: Sequence[ImportRow], context: ImportContext) -> None:
    """Đầu mỗi lô (sau khóa dòng task kiểm, trước `lock`): tạo hoặc khóa kế hoạch của
    lần import (`lock_import_plan_core`). Chuyến của file đã hủy (story 6.6, đọc mới)
    thì không làm gì: không tạo kế hoạch; `_commit_row` báo lỗi từng dòng."""
    visit_id = _file_voyage(rows)
    if (
        visit_id is not None
        and catalog_services.vessel_visit_cancelled_at(visit_id) is not None
    ):
        return
    services.lock_import_plan_core(
        actor,
        import_id=context.import_id,
        vessel_visit_id=visit_id,
    )


def _on_number(error: DomainError) -> DomainError:
    """Lỗi của tạo lệnh gắn về "Số container" (cùng mã, cùng câu); lỗi đã có trường thì
    giữ nguyên."""
    if error.fields:
        return error
    return DomainError(error.code, error.message, fields={NUMBER: [error.message]})


def _commit_row(
    kind: ListKind,
    label: str,
    actor: Actor,
    row: ImportRow,
    snap: VesselListSnapshot,
) -> RowAction:
    """Ghi một dòng hợp lệ (trong transaction của lô và savepoint của dòng, sau khi
    pipeline đã kiểm lại trên snapshot của lô): lượt qua `import_visit`, rồi lệnh và
    dòng danh sách qua `create_plan_order_core`. Chuyến của dòng đã hủy (story 6.6; đọc
    mới `cancelled_at`, không dựa vào snapshot) thì lỗi ở "Tên tàu". Bị từ chối thì
    savepoint rollback cả lượt vừa tạo."""
    plan = snap.plan
    visit_data, data, errors = container_imports.check_row(row.values, snap.containers)
    visit_id = _row_voyage(
        data,
        errors,
        None if plan is None else plan.vessel_visit_id,
        snap,
    )
    if visit_id is not None and (
        catalog_services.vessel_visit_cancelled_at(visit_id) is not None
    ):
        message = visit_cancel_rules.VISIT_CANCELLED.format(
            code=_voyage_code(visit_id, snap),
        )
        errors.append(FieldError(VESSEL_NAME, message))
    if visit_data is None or errors:
        fields: dict[str, list[str]] = {}
        for error in errors:
            fields.setdefault(error.field or NUMBER, []).append(error.message)
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=fields)
    if plan is None:
        msg = "Lô ghi danh sách dỡ/xếp phải có kế hoạch (hook begin)."
        raise AssertionError(msg)
    try:
        visit = containers_services.import_visit(actor, data, purpose=PURPOSES[kind])
    except DomainError as error:
        raise container_imports.on_columns(error) from error
    context = snap.context
    try:
        services.create_plan_order_core(
            actor,
            plan,
            kind,
            visit.container_id,
            import_id=context.import_id,
            reason=plan_rules.import_reason(
                label,
                context.file_name,
                context.import_id,
            ),
        )
    except DomainError as error:
        raise _on_number(error) from error
    return RowAction.CREATE


def _finisher(label: str) -> Callable[[Actor, ImportContext], None]:
    def finish(actor: Actor, context: ImportContext) -> None:
        """Sau lô cuối: job `VESSEL_BATCH` hoặc trạng thái kế hoạch, nhật ký
        `VESSEL_PLAN_CREATE` (`finish_import_plan_core`)."""
        services.finish_import_plan_core(
            actor,
            import_id=context.import_id,
            reason=plan_rules.import_reason(
                label,
                context.file_name,
                context.import_id,
            ),
        )

    return finish


def _handler(kind: ListKind, code: str, label: str) -> ImportHandler:
    def validate(rows: Sequence[ImportRow], snap: VesselListSnapshot) -> list[RowCheck]:
        return _validate(kind, rows, snap)

    def commit_row(actor: Actor, row: ImportRow, snap: VesselListSnapshot) -> RowAction:
        return _commit_row(kind, label, actor, row, snap)

    return ImportHandler(
        kind=code,
        label=label,
        columns=COLUMNS,
        snapshot=snapshot,
        validate=validate,
        commit_row=commit_row,
        batches=CommitBatches(
            order=commit_order,
            lock=lock,
            begin=begin,
            finish=_finisher(label),
        ),
        wants_context=True,
    )


DISCHARGE_LIST = _handler(ListKind.DISCHARGE, DISCHARGE_KIND, DISCHARGE_LABEL)
LOAD_LIST = _handler(ListKind.LOAD, LOAD_KIND, LOAD_LABEL)
