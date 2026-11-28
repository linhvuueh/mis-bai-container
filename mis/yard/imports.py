"""Handler import tồn bãi ban đầu `YARD_INVENTORY` (FR-25, UX-DR33; story 2.11 phần B).

Đăng ký vào pipeline import chung (`mis.common.imports`) từ `YardConfig.ready()`. Mỗi
dòng là dữ kiện một container (như import container của 2.11A) cộng một ô: container
đó đang nằm ở ô nào khi MIS bắt đầu chạy.

- Cột (theo thứ tự): Số container, Ô (bắt buộc, dạng `F5-31-2-3`, chỉ đọc qua
  `common.Slot.parse`), rồi 10 cột còn lại của import container. Phần đọc dòng (nhãn có
  dấu hay không dấu, cặp Tên tàu/Số chuyến, trùng số trong file) dùng lại
  `mis/containers/imports.py`, không chép.
- Xem trước (không ghi gì): bãi dự kiến của cả bãi (`yard.services.projected_yard`,
  dựng bằng `rules.hc.project` từ claim hiện có). Các dòng duyệt theo thứ tự (block,
  bay, row, tier), đúng thứ tự lúc ghi; mỗi dòng hợp lệ gọi `hc.check` rồi `hc.apply`,
  nên dòng sau thấy dòng trước (HC-1, HC-2, HC-7 trong cùng file). Vi phạm báo ở cột
  "Ô", mỗi HC một lỗi, `code` là mã HC, câu của rules. Ô ngoài block hay block không
  có: câu của `hc.slot_error`; sai dạng: câu của `Slot`.
- Lượt của container:
  - chưa có lượt mở: `CREATE` (tạo lượt qua `import_arrival_visit`, rồi đặt);
  - lượt `EXPECTED` tương thích: `UPDATE` (dùng lại lượt, không ghi đè thuộc tính, rồi
    đặt);
  - đã `IN_YARD` đúng ô ghi trong file: `UNCHANGED`, không ghi gì;
  - đã `IN_YARD` ở ô khác: lỗi ở "Ô" `IN_YARD_ELSEWHERE` (không dời container đang
    trong bãi);
  - lượt mở khác không tương thích: lỗi `VISIT_CONFLICT` ở "Số container", như 2.11A.
- Ghi theo lô (`CommitBatches`): dòng sắp theo ô, mỗi lô khóa trước mọi block của file
  (`lock_blocks`), rồi mỗi dòng `import_arrival_visit` + `place(cause=IMPORT)` trong
  savepoint của pipeline (OperationEvent PLACE, tác nhân SYSTEM thay mặt người import).
  `DomainError` thì bỏ dòng đó; vi phạm HC lúc ghi giữ đủ mã và câu từng HC ở "Ô".
- Block bận (story 4.2 phần B, AD-20): block trong file có claim `RESERVED` hoặc claim
  `OCCUPIED` có `leaving_order_id` (`yard.services.busy_blocks`, tức có lệnh chưa xong)
  thì từ chối 409 `BLOCKS_BUSY` nêu mã block, ở hai chỗ: lúc bấm ghi (`refuse_commit`,
  không xếp task ghi) và đầu mỗi lô sau khi khóa block (`lock`; task ghi `FAILED` với
  mã này, lô đó không ghi gì).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings

from mis.audit.rules.events import EventCause
from mis.catalog import services as catalog_services
from mis.catalog.rules.layout import block_position
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import Column
from mis.common.imports import CommitBatches
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.rules.slot import Slot
from mis.containers import imports as container_imports
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import ContainerFacts
from mis.containers.rules.visit import Stage
from mis.yard import services
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor
    from mis.common.imports import ImportRow

KIND = "YARD_INVENTORY"
LABEL = "Tồn bãi ban đầu"

SLOT = "slot"
NUMBER = visit_rules.NUMBER
IN_YARD_ELSEWHERE = "Container đang ở ô {slot}. Đổi vị trí dùng Sửa tồn bãi."

COLUMNS = (
    container_imports.COLUMNS[0],
    Column(
        SLOT,
        "Ô",
        hint=(
            "block-bay-row-tier, đánh số từ 1, vd. F5-31-2-3. Ô phải trống và qua đủ 8 "
            "ràng buộc cứng; chồng nhiều tầng thì có đủ tier bên dưới."
        ),
    ),
    *container_imports.COLUMNS[1:],
)


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    """Dữ liệu hiện có mà `validate` cần: lượt mở và chuyến (như import container), bãi
    dự kiến của cả bãi, và ô `OCCUPIED` hiện tại theo id lượt."""

    containers: container_imports.ContainerSnapshot
    yard: hc.Projection
    slots: Mapping[int, Slot]


def snapshot() -> InventorySnapshot:
    """Bãi dự kiến, lượt mở, chuyến. Chỉ đọc."""
    yard = services.projected_yard()
    return InventorySnapshot(
        containers=container_imports.snapshot(),
        yard=yard,
        slots={
            claim.container.container_id: slot
            for slot, claim in yard.claims.items()
            if claim.kind == hc.ClaimKind.OCCUPIED
        },
    )


def parse_slot(values: Mapping[str, Any]) -> tuple[Slot | None, FieldError | None]:
    """Ô của dòng qua `Slot.parse`, hoặc lỗi ở "Ô" (trống, sai dạng)."""
    raw = values.get(SLOT)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, FieldError(SLOT, visit_rules.REQUIRED)
    try:
        return Slot.parse(str(raw)), None
    except ValueError as error:
        return None, FieldError(SLOT, str(error))


def commit_order(row: ImportRow) -> tuple[Any, ...]:
    """Thứ tự ghi (và thứ tự kiểm của xem trước): theo (block, bay, row, tier), tier
    thấp trước tier cao cùng chồng; dòng ô sai dạng ở cuối; cùng ô thì theo số dòng."""
    slot, _ = parse_slot(row.values)
    if slot is None:
        return (1, "", 0, 0, 0, row.row)
    return (0, slot.block_code, slot.bay, slot.row, slot.tier, row.row)


BLOCKS_BUSY_MESSAGE = (
    "Block {codes} đang có lệnh chưa xong, chưa import tồn bãi được. Chờ lệnh xong "
    "hoặc hủy lệnh rồi thử lại."
)


def _file_blocks(rows: Sequence[ImportRow]) -> dict[int, str]:
    """Block (id → mã) mà file nhắc tới; mã không có trong bãi thì bỏ qua."""
    codes = {
        slot.block_code
        for row in rows
        if (slot := parse_slot(row.values)[0]) is not None
    }
    found = {code: catalog_services.find_block_id(code) for code in codes}
    return {block_id: code for code, block_id in found.items() if block_id is not None}


def refuse_busy(rows: Sequence[ImportRow]) -> None:
    """409 `BLOCKS_BUSY` nêu mã các block bận (theo vị trí F1…H12) mà file nhắc tới
    (`yard.services.busy_blocks`); không có thì không làm gì."""
    blocks = _file_blocks(rows)
    busy = services.busy_blocks(blocks)
    if busy:
        codes = sorted((blocks[block_id] for block_id in busy), key=block_position)
        raise DomainError(
            ErrorCode.BLOCKS_BUSY,
            BLOCKS_BUSY_MESSAGE.format(codes=", ".join(codes)),
        )


def lock(rows: Sequence[ImportRow]) -> None:
    """Đầu mỗi lô: khóa mọi block mà file nhắc tới (`lock_blocks`, id tăng dần), trước
    khi pipeline đọc snapshot; rồi block bận thì 409 `BLOCKS_BUSY` (`refuse_busy`,
    task ghi `FAILED`)."""
    blocks = _file_blocks(rows)
    services.lock_blocks(blocks)
    refuse_busy(rows)


@dataclass(frozen=True, slots=True)
class _Plan:
    """Việc của một dòng: hành động, và dữ kiện nhân HC của container sẽ đặt (None khi
    container đã ở đúng ô, không đặt gì)."""

    action: RowAction
    facts: ContainerFacts | None


def _plan(
    visit_data: visit_rules.VisitData,
    slot: Slot,
    row_number: int,
    snap: InventorySnapshot,
) -> tuple[_Plan | None, FieldError | None]:
    """Việc của một dòng theo lượt đang mở cùng số (docstring module), hoặc lỗi."""
    current = snap.containers.open_visits.get(visit_data.number)
    if (
        current is not None
        and current.stage == Stage.IN_YARD
        and current.direction == visit_data.direction
        and (at := snap.slots.get(current.id)) is not None
    ):
        if at == slot:
            return _Plan(RowAction.UNCHANGED, None), None
        return None, FieldError(SLOT, IN_YARD_ELSEWHERE.format(slot=at))
    _, conflict = container_imports.visit_action(visit_data, snap.containers)
    if conflict is not None:
        return None, conflict
    if current is None:
        # Lượt chưa có: id giả (âm, không trùng id thật) cho nhân HC.
        attributes, container_id = visit_data.attributes, -row_number
        action = RowAction.CREATE
    else:
        # Lượt EXPECTED dùng lại: thuộc tính đang có thắng (không ghi đè), dòng chỉ
        # điền trường trống; đặt vào bãi là thay đổi nên luôn UPDATE.
        attributes, _ = visit_rules.merge_attributes(
            current.attributes,
            visit_data.attributes,
        )
        container_id, action = current.id, RowAction.UPDATE
    facts = ContainerFacts(
        container_id=container_id,
        kind=attributes.kind,
        direction=visit_data.direction,
        vgm_kg=attributes.vgm_kg,
        imdg_class=attributes.imdg_class,
    )
    return _Plan(action, facts), None


def _place_errors(
    projection: hc.Projection,
    change: hc.Place,
    max_vgm_kg: int,
) -> list[FieldError]:
    """Lỗi ở "Ô" khi đặt `change` lên bãi dự kiến: ô ngoài block / block không có
    (`slot_error`), hoặc mỗi HC vi phạm một lỗi mang mã HC."""
    if (message := hc.slot_error(projection, change.target)) is not None:
        return [FieldError(SLOT, message)]
    result = hc.check(projection, change, max_vgm_kg=max_vgm_kg)
    return [
        FieldError(SLOT, violation.message, violation.code.value)
        for violation in result.violations
    ]


def validate(rows: Sequence[ImportRow], snap: InventorySnapshot) -> list[RowCheck]:
    """Kiểm từng dòng theo thứ tự ghi trên bãi dự kiến (docstring module); trả kết quả
    theo thứ tự `rows`. Không ghi gì."""
    max_vgm_kg = settings.MIS_MAX_VGM_KG
    projection = snap.yard
    first_row: dict[str, int] = {}
    checks: dict[int, RowCheck] = {}
    for row in sorted(rows, key=commit_order):
        visit_data, _, errors = container_imports.check_row(row.values, snap.containers)
        slot, slot_error = parse_slot(row.values)
        if slot_error is not None:
            errors.append(slot_error)
        number = container_imports.number_key(row.values)
        if number is not None and number in first_row:
            errors.append(
                FieldError(
                    NUMBER,
                    container_imports.DUPLICATE_IN_FILE.format(row=first_row[number]),
                ),
            )
        plan = None
        if not errors and visit_data is not None and slot is not None:
            plan, conflict = _plan(visit_data, slot, row.row, snap)
            if conflict is not None:
                errors.append(conflict)
        if (
            not errors
            and plan is not None
            and plan.facts is not None
            and slot is not None
        ):
            change = hc.Place(
                target=slot,
                container=plan.facts,
                kind=hc.ClaimKind.OCCUPIED,
            )
            errors.extend(_place_errors(projection, change, max_vgm_kg))
            if not errors:
                projection = hc.apply(projection, change)
        if errors or plan is None or visit_data is None:
            checks[row.row] = RowCheck(row=row.row, action=None, errors=tuple(errors))
            continue
        # Chỉ dòng hợp lệ mới giữ số (như import container).
        first_row[visit_data.number] = row.row
        checks[row.row] = RowCheck(row=row.row, action=plan.action)
    return [checks[row.row] for row in rows]


def _on_slot(error: DomainError) -> DomainError:
    """Lỗi của `place` gắn về cột của mẫu (cùng mã, cùng câu): vi phạm HC (kèm
    `hc_violations`, pipeline tách mỗi HC một lỗi), `SLOT_TAKEN` và ô sai về "Ô"; lỗi
    khác (vd. 409 `INVALID_TRANSITION` khi lượt vừa đổi giai đoạn) về "Số container"."""
    if error.code in {ErrorCode.HC_VIOLATION, ErrorCode.SLOT_TAKEN}:
        field = SLOT
    elif error.fields:
        return container_imports.on_columns(error)
    else:
        field = NUMBER
    return DomainError(
        error.code,
        error.message,
        fields={field: [error.message]},
        hc_violations=error.hc_violations,
    )


def commit_row(actor: Actor, row: ImportRow, snap: InventorySnapshot) -> RowAction:
    """Ghi một dòng hợp lệ (trong transaction của lô và savepoint của dòng): lượt qua
    `import_arrival_visit`, rồi `place(cause=IMPORT)`. Container đã ở đúng ô thì không
    ghi gì. Bị từ chối thì savepoint rollback cả lượt vừa tạo."""
    visit_data, data, errors = container_imports.check_row(row.values, snap.containers)
    slot, slot_error = parse_slot(row.values)
    if slot_error is not None:
        errors.append(slot_error)
    if visit_data is None or slot is None or errors:
        fields: dict[str, list[str]] = {}
        for error in errors:
            fields.setdefault(error.field or NUMBER, []).append(error.message)
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=fields)
    current = containers_services.open_visits([visit_data.number]).get(
        visit_data.number,
    )
    if (
        current is not None
        and current.stage == Stage.IN_YARD
        and current.direction == visit_data.direction
        and (at := services.occupied_slots([current.id]).get(current.id)) is not None
    ):
        if at == slot:
            return RowAction.UNCHANGED
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={SLOT: [IN_YARD_ELSEWHERE.format(slot=at)]},
        )
    try:
        visit = containers_services.import_arrival_visit(actor, data)
    except DomainError as error:
        raise container_imports.on_columns(error) from error
    try:
        services.place(
            actor,
            container_id=visit.container_id,
            slot=slot,
            cause=EventCause.IMPORT,
        )
    except DomainError as error:
        raise _on_slot(error) from error
    return RowAction.CREATE if visit.created else RowAction.UPDATE


YARD_INVENTORY = ImportHandler(
    kind=KIND,
    label=LABEL,
    columns=COLUMNS,
    snapshot=snapshot,
    validate=validate,
    commit_row=commit_row,
    batches=CommitBatches(order=commit_order, lock=lock),
    refuse_commit=refuse_busy,
)
