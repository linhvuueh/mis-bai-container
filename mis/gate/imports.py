"""Handler import cờ hải quan `CUSTOMS_STATUS` (FR-05, FR-25; story 3.5 phần A).

Đăng ký vào pipeline import chung (`mis.common.imports`) từ `GateConfig.ready()`. Khi
hải quan gửi danh sách nhiều container, GATE (hoặc Điều độ/Quản trị) đổi cờ cả danh
sách bằng một file thay vì từng container ở G5/D7. GATE chỉ dùng được loại này
(`extra_roles`, pipeline lọc theo vai trò).

- Cột: "Số container" và "Cờ hải quan", cả hai bắt buộc. Cờ nhận "Đủ" / "Chưa đủ"
  (không phân biệt hoa thường, bỏ khoảng trắng thừa) hoặc mã `CLEARED` /
  `NOT_CLEARED`. File sai mẫu: "File không đúng mẫu cờ hải quan. Tải file mẫu."
  (`template_name`). Giới hạn dòng/byte như mọi import.
- Xem trước (không ghi gì), lỗi đúng dòng, đúng ô:
  - "Số container" trống hay sai ISO 6346 (câu của `containers.rules.iso6346`);
  - container không có lượt `EXPECTED`/`IN_YARD` (không có lượt nào, hay chỉ có lượt
    `ON_TRUCK`, `DEPARTED`, `VOID`): "Container không có lượt đang mở.";
  - "Cờ hải quan" trống hay không hợp lệ: câu nêu các giá trị được nhận;
  - số trùng trong file: dòng sau báo trùng với dòng hợp lệ trước (như import
    container: chỉ dòng hợp lệ mới giữ số).
  Cờ trùng cờ hiện tại vẫn hợp lệ, `UNCHANGED`; khác thì `UPDATE`.
- Ghi theo lô (`CommitBatches`, AD-20: điểm vào chạm `yard` qua
  `operations.on_facts_changed`): dòng sắp theo số container đã chuẩn hóa; đầu mỗi lô
  khóa block của claim `OCCUPIED` rồi dòng Container của mọi container trong file
  (`operations.services.lock_containers_facts`), rồi pipeline mới đọc snapshot. Mỗi
  dòng gọi lõi `gate.services.update_container_facts_core` với `SetCustoms` mang id lần
  import và lý do tự sinh "Import cờ hải quan từ file <tên file> (lần import #<id>)"
  (`rules.facts.import_reason`): mỗi container đổi cờ có đúng một AuditEntry
  `CONTAINER_CUSTOMS_UPDATE` có `after.import_id`; cờ không đổi thì không ghi nhật ký.
  `DomainError` (vd. lượt vừa đóng giữa hai pha) thì bỏ dòng đó, có trong file lỗi.

Dòng làm container đủ điều kiện giao thì `update_container_facts_core` gọi
`complete_pickup` (story 5.7 phần A): xe lấy hàng đang chờ ở làn (`HELD`) của container
đó vào cổng, MIS tạo lệnh lấy ra; tác nhân là SYSTEM thay mặt người commit (actor của lô
đã là SYSTEM `on_behalf_of` người commit). Lỗi của một lượt không làm hỏng dòng.
`gate` không import `yard`.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import Column
from mis.common.imports import CommitBatches
from mis.common.imports import FieldError
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports import RowCheck
from mis.common.roles import Role
from mis.containers import services as containers_services
from mis.containers.rules.iso6346 import REQUIRED
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.iso6346 import normalize_number
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import Stage
from mis.gate import services
from mis.gate.rules import facts as facts_rules
from mis.gate.rules.facts import SetCustoms
from mis.operations import services as operations_services

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor
    from mis.common.imports import ImportContext
    from mis.common.imports import ImportRow

KIND = "CUSTOMS_STATUS"
LABEL = "Cờ hải quan"
TEMPLATE_NAME = "cờ hải quan"

NUMBER = "number"
CUSTOMS = "customs_status"

NO_OPEN_VISIT = "Container không có lượt đang mở."
STATUS_INVALID = "Cờ hải quan chỉ nhận Đủ, Chưa đủ, CLEARED hoặc NOT_CLEARED."
DUPLICATE_IN_FILE = "Trùng số container với dòng {row}."

COLUMNS = (
    Column(
        NUMBER,
        "Số container",
        hint=(
            "11 ký tự theo ISO 6346, đúng chữ số kiểm tra, vd. TCXU 075954 3. "
            "Container phải có lượt Dự kiến hoặc Trong bãi."
        ),
    ),
    Column(
        CUSTOMS,
        "Cờ hải quan",
        hint=(
            "Đủ hoặc Chưa đủ (hoặc mã CLEARED, NOT_CLEARED); không phân biệt hoa "
            "thường."
        ),
    ),
)

# Giá trị nhận được (NFC, chữ thường, khoảng trắng gộp một) -> mã.
STATUS_ALIASES: dict[str, CustomsStatus] = {
    **{status.value.casefold(): status for status in CustomsStatus},
    "đủ": CustomsStatus.CLEARED,
    "chưa đủ": CustomsStatus.NOT_CLEARED,
}


@dataclass(frozen=True, slots=True)
class OpenCustoms:
    """Một lượt đang mở (chưa DEPARTED/VOID): id, giai đoạn, cờ hải quan hiện tại."""

    container_id: int
    stage: Stage
    customs_status: CustomsStatus


@dataclass(frozen=True, slots=True)
class CustomsSnapshot:
    """Dữ liệu `validate` và `commit_row` cần: lần import (cho lý do và nhật ký) và các
    lượt đang mở theo số container."""

    context: ImportContext
    visits: Mapping[str, OpenCustoms]


def snapshot(context: ImportContext) -> CustomsSnapshot:
    """Lượt đang mở và cờ hải quan của chúng (hai câu SQL). Chỉ đọc."""
    visits = containers_services.open_visits()
    statuses = containers_services.customs_statuses(
        visit.id for visit in visits.values()
    )
    return CustomsSnapshot(
        context=context,
        visits={
            number: OpenCustoms(
                container_id=visit.id,
                stage=visit.stage,
                customs_status=statuses[visit.id],
            )
            for number, visit in visits.items()
            if visit.id in statuses
        },
    )


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parse_number(values: Mapping[str, Any]) -> tuple[str | None, FieldError | None]:
    """Số container đã chuẩn hóa (dạng lưu), hoặc lỗi ở "Số container" (trống, sai
    dạng, sai chữ số kiểm tra)."""
    raw = values.get(NUMBER)
    if _blank(raw):
        return None, FieldError(NUMBER, REQUIRED)
    if (problem := check_number(str(raw))) is not None:
        return None, FieldError(NUMBER, problem)
    return normalize_number(str(raw)), None


def parse_status(
    values: Mapping[str, Any],
) -> tuple[CustomsStatus | None, FieldError | None]:
    """Cờ của dòng (`STATUS_ALIASES`), hoặc lỗi ở "Cờ hải quan" (trống, không hợp lệ)
    nêu các giá trị được nhận."""
    raw = values.get(CUSTOMS)
    if isinstance(raw, str):
        key = " ".join(unicodedata.normalize("NFC", raw).split()).casefold()
        if (status := STATUS_ALIASES.get(key)) is not None:
            return status, None
    return None, FieldError(CUSTOMS, STATUS_INVALID)


def _open_visit(number: str, snap: CustomsSnapshot) -> OpenCustoms | None:
    """Lượt đổi được cờ (EXPECTED, IN_YARD) của số container; None khi không có."""
    visit = snap.visits.get(number)
    if visit is None or visit.stage not in facts_rules.CUSTOMS_EDITABLE_STAGES:
        return None
    return visit


def _action(visit: OpenCustoms, status: CustomsStatus) -> RowAction:
    return RowAction.UNCHANGED if visit.customs_status == status else RowAction.UPDATE


def validate(rows: Sequence[ImportRow], snap: CustomsSnapshot) -> list[RowCheck]:
    """Kiểm từng dòng theo thứ tự file (docstring module). Không ghi gì."""
    first_row: dict[str, int] = {}
    checks = []
    for row in rows:
        errors: list[FieldError] = []
        number, number_error = parse_number(row.values)
        if number_error is not None:
            errors.append(number_error)
        status, status_error = parse_status(row.values)
        if status_error is not None:
            errors.append(status_error)
        visit = None
        if number is not None:
            if number in first_row:
                message = DUPLICATE_IN_FILE.format(row=first_row[number])
                errors.append(FieldError(NUMBER, message))
            elif (visit := _open_visit(number, snap)) is None:
                errors.append(FieldError(NUMBER, NO_OPEN_VISIT))
        if errors or number is None or visit is None or status is None:
            checks.append(RowCheck(row=row.row, action=None, errors=tuple(errors)))
            continue
        # Chỉ dòng hợp lệ mới giữ số (như import container).
        first_row[number] = row.row
        checks.append(RowCheck(row=row.row, action=_action(visit, status)))
    return checks


def commit_order(row: ImportRow) -> str:
    """Thứ tự ghi: số container đã chuẩn hóa (dòng hợp lệ luôn có số đúng)."""
    raw = row.values.get(NUMBER)
    return "" if _blank(raw) else normalize_number(str(raw))


def lock(rows: Sequence[ImportRow]) -> None:
    """Đầu mỗi lô, trước snapshot: khóa block của claim `OCCUPIED` rồi dòng Container
    của mọi container (có lượt đang mở) trong file, theo thứ tự khóa toàn cục
    (`operations.services.lock_containers_facts`)."""
    numbers = {
        number for row in rows if (number := parse_number(row.values)[0]) is not None
    }
    visits = containers_services.open_visits(numbers) if numbers else {}
    operations_services.lock_containers_facts(visit.id for visit in visits.values())


def _on_number(error: DomainError) -> DomainError:
    """Lỗi của điểm vào gắn về "Số container" (cùng mã, cùng câu), vd. 409
    `INVALID_TRANSITION` khi lượt vừa đóng; lỗi đã có trường thì giữ nguyên."""
    if error.fields:
        return error
    return DomainError(error.code, error.message, fields={NUMBER: [error.message]})


def commit_row(actor: Actor, row: ImportRow, snap: CustomsSnapshot) -> RowAction:
    """Ghi một dòng hợp lệ (trong transaction của lô và savepoint của dòng, sau khi
    pipeline đã kiểm lại trên snapshot của lô): lõi `update_container_facts_core` với
    `SetCustoms(status, import_id)` và lý do tự sinh. Trả `UNCHANGED` khi cờ đã đúng
    (điểm vào không ghi gì), không thì `UPDATE`."""
    number, _ = parse_number(row.values)
    status, _ = parse_status(row.values)
    visit = None if number is None else _open_visit(number, snap)
    if visit is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields={NUMBER: [NO_OPEN_VISIT]})
    if status is None:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={CUSTOMS: [STATUS_INVALID]},
        )
    context = snap.context
    try:
        services.update_container_facts_core(
            actor,
            visit.container_id,
            SetCustoms(status=status, import_id=context.import_id),
            reason=facts_rules.import_reason(context.file_name, context.import_id),
        )
    except DomainError as error:
        raise _on_number(error) from error
    return _action(visit, status)


CUSTOMS_STATUS = ImportHandler(
    kind=KIND,
    label=LABEL,
    columns=COLUMNS,
    snapshot=snapshot,
    validate=validate,
    commit_row=commit_row,
    batches=CommitBatches(order=commit_order, lock=lock),
    template_name=TEMPLATE_NAME,
    wants_context=True,
    extra_roles=frozenset({Role.GATE}),
)
