"""Lớp services của `containers` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Container theo lượt và Alert (story 2.5). Các hàm ghi là hàm lõi: gọi
`require_transaction()` ở đầu, chạy trong transaction của điểm vào gọi nó (cổng,
import, seed, `yard.services`), không tự ghi AuditEntry (điểm vào tự ghi). Ngoại lệ:
`import_arrival_visit`/`import_visit` tự ghi AuditEntry của lượt nó tạo hay sửa, và
`void_expected_visit` (hủy chuyến, story 6.6) tự ghi nhật ký lượt bị hủy.
- `ensure_visit`: nơi duy nhất tạo lượt; dùng lại lượt đang mở khi tương thích.
- `open_alert`: mở một Alert, bỏ qua nếu đã có Alert OPEN cùng loại, cùng `data`.
- `lock_open_alert`, `resolve_alert`: khóa, gỡ một Alert OPEN kèm lý do (story 3.4);
  `open_alert_data`: `data` các Alert OPEN một loại của lượt.
- `set_stage`: đổi giai đoạn theo bảng chuyển (khóa dòng trước khi kiểm).
- `set_customs_status`: đặt cờ hải quan (story 2.6; Epic 3 dùng lại).
- `lock_container`: khóa dòng một lượt (`yard.services` gọi sau khóa block);
  `lock_containers`: khóa dòng nhiều lượt theo id tăng (import cờ hải quan, story 3.5).
- `lock_open_visit`: khóa dòng lượt đang mở theo số container, trả `OpenVisit`
  (`gate.services` kiểm lấy hàng, story 3.1).
- `import_arrival_visit`: ghi một dòng import container (story 2.11 phần A):
  `ensure_visit` (ARRIVAL) rồi tự ghi AuditEntry `CONTAINER_VISIT_CREATE` hoặc
  `CONTAINER_VISIT_UPDATE`.
- `void_expected_visit`: lượt `EXPECTED` sang `VOID` kèm nhật ký `CONTAINER_VISIT_VOID`
  (hủy chuyến, story 6.6).
Đọc (không cần transaction):
- `expected_visit_ids`: các lượt `EXPECTED` của một chuyến (hủy chuyến, story 6.6).
- `hc_facts`, `hc_facts_for`: dữ kiện nhân HC (`rules.facts.ContainerFacts`) của một
  hay nhiều lượt, cho `yard.services`.
- `history_attributes`: thuộc tính hiện tại của nhiều lượt cho dữ liệu lịch sử AI
  (story 8.5 phần A, `reporting`).
- `shipping_facts_for`: số container, chuyến tàu, cảng đích của nhiều lượt
  (`rules.facts.ShippingFacts`), cho payload job của `optimization` (story 5.2 phần A).
- `annotate_eligibility`: thêm `load_eligible`, `deliver_eligible`, `is_held` bằng SQL,
  cùng kết luận với `rules.eligibility.evaluate()`.
- `eligibility_facts`, `container_eligibility`: dữ kiện và kết luận của một lượt.
- `count_visits`: số lượt (lệnh `seed_demo` kiểm CSDL rỗng).
- `open_visits`: các lượt đang mở theo số container (giai đoạn, hướng, thuộc tính), cho
  xem trước của import container (story 2.11 phần A).
- `customs_statuses`: cờ hải quan của nhiều lượt theo id, cho xem trước của import cờ
  hải quan (story 3.5).
- `matching_container_ids`, `in_yard_filter_options`: bộ lọc tàu/POD/loại hàng của
  tổng quan bãi (story 2.7, `reporting`).
- `panel_facts`: dữ kiện, điều kiện xếp/giao và Alert đang mở của nhiều lượt cho
  panel ô của mặt cắt bay (story 2.8, `reporting`).
- `list_visits`, `visits_of_number`: một trang lượt đã lọc và sắp (có "bị giữ" bằng
  SQL), và mọi lượt của một số container, cho tra cứu container (story 2.9,
  `reporting`).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import NamedTuple

from django.conf import settings
from django.db import IntegrityError
from django.db import transaction
from django.db.models import BooleanField
from django.db.models import Count
from django.db.models import Exists
from django.db.models import ExpressionWrapper
from django.db.models import IntegerField
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Subquery
from django.db.models.functions import Coalesce

from mis.audit import services as audit_services
from mis.catalog import services as catalog_services
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.vessel_visit import visit_code
from mis.common import clock
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers.models import OPEN_NUMBER_UNIQUE
from mis.containers.models import POD_LENGTH
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules import eligibility as eligibility_rules
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.containers.rules.facts import ShippingFacts
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.iso6346 import serial_number
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import AlertStatus
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitOrdering
from mis.containers.rules.visit import VisitPurpose

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping
    from datetime import datetime

    from django.db.models import QuerySet
    from django.db.models.expressions import Combinable

    from mis.common.actors import Actor

# SQLSTATE unique_violation của PostgreSQL.
UNIQUE_VIOLATION = "23505"
# Số lần thử tìm-hoặc-tạo khi đua: lần thua cuộc đua đọc lại lượt vừa thắng; lượt đó
# vừa kịp đóng thì thử lại thêm một lần.
CREATE_ATTEMPTS = 3
CLOSED_STAGE_VALUES = tuple(stage.value for stage in visit_rules.CLOSED_STAGES)
# Các cột thuộc tính của Container (khóa của `_attribute_columns`).
_ATTRIBUTE_COLUMN_NAMES = (
    "kind",
    "imdg_class",
    "vgm_kg",
    "set_temperature_c",
    "seal_no",
    "vessel_visit_id",
    "pod",
    "line",
)


class VisitResult(NamedTuple):
    """Kết quả `ensure_visit`: lượt, lượt vừa tạo hay dùng lại, các Alert vừa mở."""

    container: Container
    created: bool
    alerts: list[Alert]


def _max_vgm_kg(max_vgm_kg: int | None) -> int:
    return settings.MIS_MAX_VGM_KG if max_vgm_kg is None else max_vgm_kg


def _violates_unique(error: IntegrityError, constraint: str) -> bool:
    """Lỗi CSDL là vi phạm ràng buộc duy nhất mang tên `constraint`."""
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == constraint


def _none_if_blank(value: str) -> str | None:
    return value or None


def _attributes_of(columns: Mapping[str, Any]) -> visit_rules.VisitAttributes:
    """Thuộc tính từ giá trị các cột của Container (`_ATTRIBUTE_COLUMN_NAMES`)."""
    return visit_rules.VisitAttributes(
        kind=CargoKind(columns["kind"]),
        imdg_class=_none_if_blank(columns["imdg_class"]),
        vgm_kg=columns["vgm_kg"],
        set_temperature_c=columns["set_temperature_c"],
        seal_no=_none_if_blank(columns["seal_no"]),
        vessel_visit=columns["vessel_visit_id"],
        pod=_none_if_blank(columns["pod"]),
        line=_none_if_blank(columns["line"]),
    )


def _attributes(container: Container) -> visit_rules.VisitAttributes:
    return _attributes_of(
        {name: getattr(container, name) for name in _ATTRIBUTE_COLUMN_NAMES},
    )


def _attribute_columns(attributes: visit_rules.VisitAttributes) -> dict[str, Any]:
    """Giá trị cột của các thuộc tính (None của chuỗi lưu là "")."""
    return {
        "kind": attributes.kind.value,
        "imdg_class": attributes.imdg_class or "",
        "vgm_kg": attributes.vgm_kg,
        "set_temperature_c": attributes.set_temperature_c,
        "seal_no": attributes.seal_no or "",
        "vessel_visit_id": attributes.vessel_visit,
        "pod": attributes.pod or "",
        "line": attributes.line or "",
    }


def _check_data(data: Mapping[str, object]) -> visit_rules.VisitData:
    """Dữ kiện lượt đã qua luật, và chuyến (nếu có) tồn tại và chưa hủy (story 6.6);
    không thì 422 (lỗi chuyến ở trường `vessel_visit_id`)."""
    visit_data, errors = visit_rules.check_visit_data(data)
    if visit_data is not None and visit_data.vessel_visit_id is not None:
        try:
            vessel = catalog_services.get_vessel_visit(visit_data.vessel_visit_id)
        except DomainError as error:
            if error.code != ErrorCode.NOT_FOUND:
                raise
            errors = {visit_rules.VESSEL_VISIT_ID: [visit_rules.VESSEL_VISIT_NOT_FOUND]}
        else:
            if vessel.cancelled_at is not None:
                errors = {
                    visit_rules.VESSEL_VISIT_ID: [visit_rules.VESSEL_VISIT_CANCELLED],
                }
    if visit_data is None or errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    return visit_data


def _lock_open_visit(number: str) -> Container | None:
    """Lượt đang mở của số container, khóa dòng `FOR UPDATE`."""
    return (
        Container.objects.select_for_update()
        .filter(number=number)
        .exclude(stage__in=CLOSED_STAGE_VALUES)
        .first()
    )


def _find_or_create(visit_data: visit_rules.VisitData) -> tuple[Container, bool]:
    """Lượt đang mở (đã khóa) của số container, hoặc lượt EXPECTED vừa tạo.

    Hai lần tạo đồng thời cùng số chạm unique một phần: lần thua (tạo trong savepoint
    nên transaction ngoài còn dùng được) đọc lại lượt vừa thắng.
    """
    for _attempt in range(CREATE_ATTEMPTS):
        open_visit = _lock_open_visit(visit_data.number)
        if open_visit is not None:
            return open_visit, False
        try:
            with transaction.atomic():
                container = Container.objects.create(
                    number=visit_data.number,
                    stage=Stage.EXPECTED.value,
                    direction=visit_data.direction.value,
                    **_attribute_columns(visit_data.attributes),
                )
        except IntegrityError as error:
            if not _violates_unique(error, OPEN_NUMBER_UNIQUE):
                raise
            continue
        return container, True
    raise DomainError(ErrorCode.CONFLICT_RETRY)


def _reuse(
    container: Container,
    visit_data: visit_rules.VisitData,
) -> dict[str, tuple[object, object]]:
    """Điền thuộc tính trống của lượt dùng lại; trả các trường lệch (giữ giá trị cũ)."""
    merged, mismatches = visit_rules.merge_attributes(
        _attributes(container),
        visit_data.attributes,
    )
    columns = _attribute_columns(merged)
    changed = [
        name for name, value in columns.items() if getattr(container, name) != value
    ]
    if changed:
        for name in changed:
            setattr(container, name, columns[name])
        container.save(update_fields=changed)
    return mismatches


def ensure_visit(*, purpose: VisitPurpose, data: Mapping[str, object]) -> VisitResult:
    """Lượt vào cảng của một container: dùng lại lượt đang mở tương thích, hoặc tạo
    lượt EXPECTED. Nơi duy nhất tạo lượt (AD-8).

    1. Kiểm dữ kiện (`rules.visit.check_visit_data`, chuyến có tồn tại): sai thì 422
       `VALIDATION_ERROR` kèm `fields`.
    2. Tìm lượt đang mở cùng số (khóa `FOR UPDATE`). Có thì đối chiếu bảng tương
       thích (`visit_compatibility`): không dùng lại được thì 409 `VISIT_CONFLICT`
       nêu lượt đang mở. Không có thì tạo lượt EXPECTED.
    3. Dùng lại lượt có thuộc tính khác: trường trống thì điền, trường lệch thì giữ
       giá trị cũ và mở một Alert ATTRIBUTE_MISMATCH.
    4. VGM vượt `MIS_MAX_VGM_KG` mà chưa có Alert VGM_EXCEEDED đang mở thì mở một cái.

    Bị từ chối thì không ghi gì (lần tạo thua cuộc đua chạy trong savepoint). Không
    ghi AuditEntry: điểm vào gọi hàm này tự ghi.
    """
    require_transaction()
    visit_data = _check_data(data)
    container, created = _find_or_create(visit_data)
    alerts: list[Alert] = []
    if not created:
        stage, direction = Stage(container.stage), BlockDirection(container.direction)
        if not visit_rules.visit_compatibility(
            purpose,
            stage,
            direction,
            visit_data.direction,
        ):
            raise DomainError(
                ErrorCode.VISIT_CONFLICT,
                visit_rules.visit_conflict_message(container.number, stage, direction),
            )
        if mismatches := _reuse(container, visit_data):
            detail, alert_data = visit_rules.mismatch_alert(mismatches)
            alert = open_alert(
                container.pk,
                AlertKind.ATTRIBUTE_MISMATCH,
                detail=detail,
                data=alert_data,
            )
            if alert is not None:
                alerts.append(alert)
    if (vgm_alert := _open_vgm_alert(container)) is not None:
        alerts.append(vgm_alert)
    return VisitResult(container=container, created=created, alerts=alerts)


def _open_vgm_alert(container: Container) -> Alert | None:
    """Mở Alert VGM_EXCEEDED khi VGM vượt `MIS_MAX_VGM_KG` và chưa có cái nào đang mở
    (xét theo loại, không theo `data`). Dòng Container đã khóa hoặc vừa tạo."""
    max_vgm_kg = _max_vgm_kg(None)
    vgm_kg = container.vgm_kg
    if vgm_kg is None or not visit_rules.vgm_exceeded(vgm_kg, max_vgm_kg):
        return None
    open_vgm = container.alerts.filter(
        kind=AlertKind.VGM_EXCEEDED.value,
        status=AlertStatus.OPEN.value,
    )
    if open_vgm.exists():
        return None
    detail, data = visit_rules.vgm_alert(vgm_kg, max_vgm_kg)
    return Alert.objects.create(
        container=container,
        kind=AlertKind.VGM_EXCEEDED.value,
        detail=detail,
        data=data,
    )


def open_alert(
    container_id: int,
    kind: AlertKind,
    *,
    detail: str,
    data: dict[str, Any],
) -> Alert | None:
    """Mở một Alert OPEN cho lượt `container_id`; trả Alert vừa mở.

    Đã có Alert OPEN cùng `kind` và cùng `data` thì bỏ qua (trả None), nên chạy lại
    import không mở trùng. Khóa dòng Container trước khi kiểm để hai lần mở đồng thời
    không cùng thấy "chưa có". Lượt không tồn tại là 404 `NOT_FOUND`.
    """
    require_transaction()
    if not Container.objects.select_for_update().filter(pk=container_id).exists():
        raise DomainError(ErrorCode.NOT_FOUND)
    open_alerts = Alert.objects.filter(
        container_id=container_id,
        kind=kind.value,
        status=AlertStatus.OPEN.value,
        data=data,
    )
    if open_alerts.exists():
        return None
    return Alert.objects.create(
        container_id=container_id,
        kind=kind.value,
        detail=detail,
        data=data,
    )


def find_open_alert(
    container_id: int,
    kind: AlertKind,
    *,
    data_contains: dict[str, Any],
) -> int | None:
    """Id của Alert OPEN loại `kind` của lượt mà `data` chứa mọi cặp khóa-giá trị của
    `data_contains` (cũ nhất trước); None khi không có. Chỉ đọc, không khóa: bên gọi
    giữ khóa làm cho kết quả không đổi (story 5.5: `gate` giữ khóa dòng lượt xe)."""
    return (
        Alert.objects.filter(
            container_id=container_id,
            kind=AlertKind(kind).value,
            status=AlertStatus.OPEN.value,
            data__contains=data_contains,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
        .first()
    )


@dataclass(frozen=True, slots=True)
class OpenAlertItem:
    """Một Alert đang mở cho mục "Cần xử lý" của D1 (story 5.5 phần A)."""

    id: int
    container_id: int
    container_number: str
    container_number_display: str
    kind: AlertKind
    detail: str
    opened_at: datetime


def list_open_alerts() -> list[OpenAlertItem]:
    """Mọi Alert OPEN (mọi lượt), cũ nhất trước (`opened_at`, rồi id). Một câu SQL.
    Chỉ đọc; `reporting` gộp vào mục "Cần xử lý" của D1."""
    alerts = (
        Alert.objects.filter(status=AlertStatus.OPEN.value)
        .select_related("container")
        .order_by("opened_at", "pk")
    )
    return [
        OpenAlertItem(
            id=alert.pk,
            container_id=alert.container_id,
            container_number=alert.container.number,
            container_number_display=format_number_display(alert.container.number),
            kind=AlertKind(alert.kind),
            detail=alert.detail,
            opened_at=alert.opened_at,
        )
        for alert in alerts
    ]


def lock_open_alert(alert_id: int, container_id: int) -> Alert:
    """Alert OPEN `alert_id` của lượt `container_id` (hàm lõi, story 3.4): khóa dòng
    Container rồi dòng Alert (`FOR UPDATE`) rồi mới kiểm. Lượt không tồn tại, hay Alert
    không có hoặc thuộc lượt khác: 404 `NOT_FOUND`; Alert không còn OPEN: 409
    `INVALID_TRANSITION`. Không ghi gì; bên gọi đọc `kind` để quyết có gỡ không."""
    require_transaction()
    lock_container(container_id)
    alert = (
        Alert.objects.select_for_update()
        .filter(pk=alert_id, container_id=container_id)
        .first()
    )
    if alert is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if alert.status != AlertStatus.OPEN.value:
        raise DomainError(ErrorCode.INVALID_TRANSITION, visit_rules.ALERT_NOT_OPEN)
    return alert


def open_alert_data(container_id: int, kind: AlertKind) -> dict[int, Any]:
    """`data` của các Alert OPEN loại `kind` của lượt, theo id (id tăng); một câu SQL.
    Chỉ đọc; `yard.services.revalidate` dùng để gỡ hay thay Alert HC_VIOLATION cũ."""
    rows = (
        Alert.objects.filter(
            container_id=container_id,
            kind=AlertKind(kind).value,
            status=AlertStatus.OPEN.value,
        )
        .order_by("pk")
        .values_list("pk", "data")
    )
    return dict(rows)


def resolve_alert(
    alert_id: int,
    container_id: int,
    *,
    by: int | None,
    reason: str,
) -> Alert:
    """Gỡ một Alert OPEN của lượt `container_id` (hàm lõi; story 3.4, FR-06): đặt
    RESOLVED, thời điểm gỡ, người gỡ (`by`, id tài khoản; None với tác nhân SYSTEM) và
    lý do (bên gọi đã chuẩn hóa và kiểm). Trả Alert đã gỡ.

    Khóa dòng Container rồi dòng Alert (`FOR UPDATE`) trước khi kiểm, nên hai lần gỡ
    đồng thời cùng một Alert chạy lần lượt: lần sau thấy RESOLVED. Lượt không tồn tại,
    hay Alert không có hoặc thuộc lượt khác: 404 `NOT_FOUND`; Alert không còn OPEN: 409
    `INVALID_TRANSITION`. Không ghi AuditEntry: điểm vào gọi hàm này tự ghi.
    """
    alert = lock_open_alert(alert_id, container_id)
    alert.status = AlertStatus.RESOLVED.value
    alert.resolved_at = clock.now()
    alert.resolved_by_id = by
    alert.resolve_reason = reason
    alert.save(
        update_fields=["status", "resolved_at", "resolved_by", "resolve_reason"],
    )
    return alert


# ---------------------------------------------------------------------------
# Import container (FR-25, FR-05; story 2.11 phần A).
# ---------------------------------------------------------------------------

AUDIT_OBJECT_CONTAINER = "Container"
ACTION_CONTAINER_VISIT_CREATE = "CONTAINER_VISIT_CREATE"
ACTION_CONTAINER_VISIT_UPDATE = "CONTAINER_VISIT_UPDATE"
# Khóa của nhật ký: các Alert vừa mở (theo loại) khi ghi lượt.
AUDIT_ALERTS_OPENED = "alerts_opened"
# Khóa của nhật ký: các Alert hệ thống vừa tự gỡ (theo loại; story 3.4, HC_VIOLATION).
AUDIT_ALERTS_RESOLVED = "alerts_resolved"
# Cột của Container đọc cho `open_visits`.
_OPEN_VISIT_COLUMNS = ("pk", "number", "stage", "direction", *_ATTRIBUTE_COLUMN_NAMES)


@dataclass(frozen=True, slots=True)
class OpenVisit:
    """Một lượt đang mở (chưa DEPARTED/VOID): giai đoạn, hướng hàng, thuộc tính."""

    id: int
    number: str
    stage: Stage
    direction: BlockDirection
    attributes: visit_rules.VisitAttributes


def open_visits(numbers: Iterable[str] | None = None) -> dict[str, OpenVisit]:
    """Các lượt đang mở theo số container (mỗi số tối đa một lượt mở, unique một phần
    của CSDL); `numbers` khác None thì chỉ các số đó. Một câu SQL `values_list`, không
    nạp model. Chỉ đọc; xem trước của import container dùng để báo `VISIT_CONFLICT`
    và phân biệt UPDATE/UNCHANGED."""
    rows = Container.objects.exclude(stage__in=CLOSED_STAGE_VALUES).order_by()
    if numbers is not None:
        rows = rows.filter(number__in=sorted(set(numbers)))
    visits: dict[str, OpenVisit] = {}
    for values in rows.values(*_OPEN_VISIT_COLUMNS):
        visits[values["number"]] = OpenVisit(
            id=values["pk"],
            number=values["number"],
            stage=Stage(values["stage"]),
            direction=BlockDirection(values["direction"]),
            attributes=_attributes_of(values),
        )
    return visits


def lock_open_visit(number: str) -> OpenVisit | None:
    """Lượt đang mở của số container `number` (dạng lưu: liền, chữ hoa; bên gọi đã chuẩn
    hóa và kiểm), khóa dòng `FOR UPDATE` tới hết transaction; None nếu số này không có
    lượt mở. Hàm lõi: `gate.services` gọi khi đăng ký lấy hàng (story 3.1) để giai
    đoạn và hướng hàng của lượt không đổi giữa lúc kiểm và lúc ghi giao dịch."""
    require_transaction()
    container = _lock_open_visit(number)
    if container is None:
        return None
    return OpenVisit(
        id=container.pk,
        number=container.number,
        stage=Stage(container.stage),
        direction=BlockDirection(container.direction),
        attributes=_attributes(container),
    )


class ArrivalImport(NamedTuple):
    """Kết quả `import_arrival_visit`: lượt, vừa tạo hay không, có đổi gì không (điền
    trường trống, hay mở Alert)."""

    container_id: int
    created: bool
    changed: bool


def _audit_value(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    return value


def _visit_audit(container: Container) -> dict[str, Any]:
    """Trạng thái của lượt cho nhật ký: giai đoạn, hướng hàng và mọi thuộc tính (tên
    theo `VisitAttributes`, `vessel_visit` là id chuyến)."""
    attributes = _attributes(container)
    return {
        "stage": container.stage,
        "direction": container.direction,
        **{
            name: _audit_value(getattr(attributes, name))
            for name in visit_rules.ATTRIBUTE_FIELDS
        },
    }


def import_arrival_visit(actor: Actor, data: Mapping[str, object]) -> ArrivalImport:
    """Ghi một dòng import container: `ensure_visit(purpose=ARRIVAL)` rồi nhật ký
    (`import_visit` với `purpose = ARRIVAL`)."""
    return import_visit(actor, data, purpose=VisitPurpose.ARRIVAL)


def import_visit(
    actor: Actor,
    data: Mapping[str, object],
    *,
    purpose: VisitPurpose,
) -> ArrivalImport:
    """Ghi lượt của một dòng import: `ensure_visit(purpose)` rồi nhật ký. `ARRIVAL`:
    import container, tồn bãi, danh sách dỡ; `VESSEL_LOAD` (story 6.1 phần A): danh
    sách xếp, dùng lại cả lượt `IN_YARD` cùng hướng (dòng gắn chuyến thì lượt kế thừa
    cut-off của chuyến qua `vessel_visit`).

    - Lượt mới: `CONTAINER_VISIT_CREATE`, `after` là trạng thái của lượt (kèm
      `alerts_opened` khi vừa mở Alert, vd. VGM_EXCEEDED).
    - Dùng lại lượt đang mở mà có đổi (điền trường trống, hay mở Alert như
      ATTRIBUTE_MISMATCH): `CONTAINER_VISIT_UPDATE`, `before`/`after` chỉ các khóa đã
      đổi, `after` kèm `alerts_opened`.
    - Dùng lại mà không đổi gì: không ghi nhật ký (`changed` False).

    Lỗi như `ensure_visit` (422 `VALIDATION_ERROR`, 409 `VISIT_CONFLICT`); bị từ chối
    thì không ghi gì. Chạy trong transaction của điểm vào (pipeline import, savepoint
    của từng dòng); khóa dòng lượt đang mở trước khi đọc trạng thái cũ.
    """
    require_transaction()
    visit_data = _check_data(data)
    current = _lock_open_visit(visit_data.number)
    before = _visit_audit(current) if current is not None else {}
    result = ensure_visit(purpose=purpose, data=data)
    container = result.container
    after = _visit_audit(container)
    opened = [alert.kind for alert in result.alerts]
    extra = {AUDIT_ALERTS_OPENED: opened} if opened else {}
    if result.created:
        audit_services.record(
            actor,
            action=ACTION_CONTAINER_VISIT_CREATE,
            object_type=AUDIT_OBJECT_CONTAINER,
            object_id=container.pk,
            object_code=container.number,
            after={**after, **extra},
        )
        return ArrivalImport(container_id=container.pk, created=True, changed=True)
    changed = [name for name, value in after.items() if before.get(name) != value]
    if not changed and not opened:
        return ArrivalImport(container_id=container.pk, created=False, changed=False)
    audit_services.record(
        actor,
        action=ACTION_CONTAINER_VISIT_UPDATE,
        object_type=AUDIT_OBJECT_CONTAINER,
        object_id=container.pk,
        object_code=container.number,
        before={name: before.get(name) for name in changed},
        after={**{name: after[name] for name in changed}, **extra},
    )
    return ArrivalImport(container_id=container.pk, created=False, changed=True)


def set_stage(
    container_id: int,
    stage: Stage,
    *,
    exit_via: ExitVia | None = None,
) -> Container:
    """Đổi giai đoạn của lượt theo bảng chuyển (`rules.visit.check_transition`).

    Khóa dòng `FOR UPDATE` rồi mới kiểm. Chuyển không hợp lệ (kể cả thiếu hoặc sai nơi
    rời khi DEPARTED) là 409 `INVALID_TRANSITION`; lượt không tồn tại là 404.
    """
    require_transaction()
    container = Container.objects.select_for_update().filter(pk=container_id).first()
    if container is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if problem := visit_rules.check_transition(Stage(container.stage), stage, exit_via):
        raise DomainError(ErrorCode.INVALID_TRANSITION, problem)
    container.stage = stage.value
    container.exit_via = exit_via.value if exit_via is not None else ""
    container.save(update_fields=["stage", "exit_via"])
    return container


# Hủy chuyến (story 6.6): lượt `EXPECTED` của chuyến sang `VOID`.
ACTION_CONTAINER_VISIT_VOID = "CONTAINER_VISIT_VOID"


def void_expected_visit(actor: Actor, container_id: int, reason: str) -> None:
    """Hủy một lượt còn `EXPECTED` (hàm lõi; hủy chuyến của `operations`, story 6.6):
    khóa dòng, lượt phải còn `EXPECTED` (khác: 409 `INVALID_TRANSITION`; không có: 404),
    `set_stage(VOID)`, nhật ký `CONTAINER_VISIT_VOID` (đối tượng `Container`,
    trước/sau theo `_visit_audit`) kèm lý do. Bên gọi đã khóa dòng (thứ tự khóa) và đã
    kiểm lượt không còn lệnh chưa kết thúc."""
    require_transaction()
    container = Container.objects.select_for_update().filter(pk=container_id).first()
    if container is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    before = _visit_audit(container)
    # Bảng chuyển chỉ cho `EXPECTED → VOID`: giai đoạn khác thì 409 ở đây.
    container = set_stage(container_id, Stage.VOID)
    audit_services.record(
        actor,
        action=ACTION_CONTAINER_VISIT_VOID,
        object_type=AUDIT_OBJECT_CONTAINER,
        object_id=container.pk,
        object_code=container.number,
        before=before,
        after=_visit_audit(container),
        reason=reason,
    )


def set_customs_status(container_id: int, status: CustomsStatus) -> Container:
    """Đặt cờ hải quan của lượt (hàm lõi; seed của story 2.6, nút cờ hải quan Epic 3).

    Khóa dòng `FOR UPDATE` rồi chỉ ghi cột `customs_status` (đã đúng giá trị thì không
    ghi). Không ghi AuditEntry: điểm vào gọi hàm này tự ghi. Không xét giai đoạn của
    lượt (luật nào được đổi cờ khi nào là việc của Epic 3). Lượt không tồn tại là 404
    `NOT_FOUND`. Lượt mới vẫn mặc định NOT_CLEARED (`ensure_visit` không đổi).
    """
    require_transaction()
    container = Container.objects.select_for_update().filter(pk=container_id).first()
    if container is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if container.customs_status != status.value:
        container.customs_status = status.value
        container.save(update_fields=["customs_status"])
    return container


def count_visits() -> int:
    """Số lượt container (mọi giai đoạn). Chỉ đọc; `seed_demo` dùng để biết CSDL đã có
    container chưa."""
    return Container.objects.count()


# ---------------------------------------------------------------------------
# Bộ lọc của tổng quan bãi (FR-09, màn D1; story 2.7). Chỉ đọc.
# ---------------------------------------------------------------------------

# Cận trên của id (bigint): id ngoài khoảng không thể tồn tại, không gửi tới CSDL.
MAX_ID = 2**63 - 1
NUL = "\x00"


@dataclass(frozen=True, slots=True)
class VesselVisitOption:
    """Một chuyến có container đang ở bãi: id và nhãn `TÊN TÀU / SỐ CHUYẾN`."""

    id: int
    label: str


@dataclass(frozen=True, slots=True)
class FilterOptions:
    """Lựa chọn của bộ lọc tổng quan bãi, theo các lượt IN_YARD."""

    vessel_visits: list[VesselVisitOption]
    pods: list[str]
    kinds: list[CargoKind]


def _in_yard() -> QuerySet[Container]:
    return Container.objects.filter(stage=Stage.IN_YARD.value)


def matching_container_ids(
    vessel_visit_ids: Iterable[int],
    pods: Iterable[str],
    kinds: Iterable[CargoKind],
) -> QuerySet[Container, Any]:
    """Subquery id (`values("pk")`) các lượt IN_YARD khớp bộ lọc, để `yard` dùng làm
    `container_id__in` (không chạy truy vấn riêng).

    Trong cùng một loại lọc thì OR, giữa các loại thì AND; loại để trống thì không lọc
    theo loại đó. POD so khớp đúng như truyền vào (bên gọi đã chuẩn hóa). Id chuyến
    không tồn tại, hay giá trị không thể lưu (id ngoài khoảng bigint, POD dài quá
    hoặc có ký tự NUL) thì đơn giản là không khớp.
    """
    wanted_visits = set(vessel_visit_ids)
    wanted_pods = set(pods)
    wanted_kinds = {CargoKind(kind).value for kind in kinds}
    visits = {value for value in wanted_visits if 1 <= value <= MAX_ID}
    storable = {pod for pod in wanted_pods if len(pod) <= POD_LENGTH and NUL not in pod}
    if (wanted_visits and not visits) or (wanted_pods and not storable):
        return Container.objects.none().values("pk")
    queryset = _in_yard()
    if visits:
        queryset = queryset.filter(vessel_visit_id__in=sorted(visits))
    if storable:
        queryset = queryset.filter(pod__in=sorted(storable))
    if wanted_kinds:
        queryset = queryset.filter(kind__in=sorted(wanted_kinds))
    return queryset.values("pk")


def vessel_visit_container_ids(vessel_visit_id: int) -> list[int]:
    """Id mọi lượt container (mọi `stage`) của chuyến `vessel_visit_id`, tăng dần, cho
    bộ lọc tàu của KPI (story 8.1). Chuyến không có hoặc id không lưu được thì rỗng.
    Một câu SQL. Chỉ đọc."""
    if not 1 <= vessel_visit_id <= MAX_ID:
        return []
    return list(
        Container.objects.filter(vessel_visit_id=vessel_visit_id)
        .order_by("pk")
        .values_list("pk", flat=True),
    )


def in_yard_filter_options() -> FilterOptions:
    """Lựa chọn lọc từ các lượt IN_YARD (hai câu SQL, không nạp từng lượt):
    - `vessel_visits`: các chuyến có container đang ở bãi, sắp theo nhãn (tên tàu, số
      chuyến đọc qua khóa ngoại của Container);
    - `pods`: các POD khác rỗng đang có ở bãi, sắp theo chữ cái;
    - `kinds`: GP, RF, DG.
    """
    visits = (
        _in_yard()
        .filter(vessel_visit__isnull=False)
        .order_by()
        .values_list(
            "vessel_visit_id",
            "vessel_visit__vessel_name",
            "vessel_visit__voyage_no",
        )
        .distinct()
    )
    options = [
        VesselVisitOption(id=visit_id, label=visit_code(name, voyage))
        for visit_id, name, voyage in visits
    ]
    pods = _in_yard().exclude(pod="").order_by().values_list("pod", flat=True)
    return FilterOptions(
        vessel_visits=sorted(options, key=lambda option: (option.label, option.id)),
        pods=sorted(pods.distinct()),
        kinds=list(CargoKind),
    )


# ---------------------------------------------------------------------------
# Dữ kiện cho nhân HC (`yard.services`).
# ---------------------------------------------------------------------------


def lock_container(container_id: int) -> Container:
    """Lượt `container_id`, khóa dòng `FOR UPDATE` tới hết transaction; không có thì
    404 `NOT_FOUND`. `yard.services` gọi sau khóa block (thứ tự ở `common/locks.py`)."""
    require_transaction()
    container = Container.objects.select_for_update().filter(pk=container_id).first()
    if container is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return container


def lock_containers(container_ids: Iterable[int]) -> None:
    """Khóa dòng `FOR UPDATE` các lượt `container_ids` theo id tăng dần (thứ tự khóa ở
    `common/locks.py`), tới hết transaction. Id không có thì bỏ qua (bên gọi tự báo 404
    khi cần). Một câu SQL. `yard.services` gọi sau khóa block."""
    require_transaction()
    ids = sorted(set(container_ids))
    if ids:
        list(
            Container.objects.select_for_update()
            .filter(pk__in=ids)
            .order_by("pk")
            .values_list("pk", flat=True),
        )


def customs_statuses(container_ids: Iterable[int]) -> dict[int, CustomsStatus]:
    """Cờ hải quan theo id lượt (id không có thì không có khóa). Một câu SQL
    `values_list`, không có id nào thì không truy vấn. Chỉ đọc."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    return {
        pk: CustomsStatus(status)
        for pk, status in Container.objects.filter(pk__in=ids)
        .order_by()
        .values_list("pk", "customs_status")
    }


@dataclass(frozen=True, slots=True)
class VisitLabel:
    """Số và giai đoạn của một lượt, cho câu trả lời và câu lỗi của bên gọi."""

    id: int
    number: str
    # `TCXU 075954 3` (`rules.iso6346`).
    number_display: str
    stage: Stage


def visit_labels(container_ids: Iterable[int]) -> dict[int, VisitLabel]:
    """Số và giai đoạn theo id lượt (id không có thì không có khóa). Một câu SQL
    `values_list`, không có id nào thì không truy vấn. Chỉ đọc, không khóa (story 4.3:
    bộ chọn ô của lệnh dời container)."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    return {
        pk: VisitLabel(
            id=pk,
            number=number,
            number_display=format_number_display(number),
            stage=Stage(stage),
        )
        for pk, number, stage in Container.objects.filter(pk__in=ids)
        .order_by()
        .values_list("pk", "number", "stage")
    }


def expected_visit_ids(vessel_visit_id: int) -> list[int]:
    """Id các lượt còn `EXPECTED` gắn chuyến `vessel_visit_id`, id tăng. Một câu SQL
    `values_list`. Chỉ đọc, không khóa (hủy chuyến, story 6.6: đọc trước khi khóa rồi
    đọc lại dưới khóa)."""
    return list(
        Container.objects.filter(
            vessel_visit_id=vessel_visit_id,
            stage=Stage.EXPECTED.value,
        )
        .order_by("pk")
        .values_list("pk", flat=True),
    )


def vessel_visit_ids(container_ids: Iterable[int]) -> dict[int, int]:
    """Id chuyến tàu theo id lượt (lượt không có, hoặc chưa gắn chuyến, thì không có
    khóa). Một câu SQL `values_list`, không có id nào thì không truy vấn. Chỉ đọc, không
    khóa (story 4.4: cut-off của lệnh xếp tàu trong hàng đợi)."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    return dict(
        Container.objects.filter(pk__in=ids, vessel_visit__isnull=False)
        .order_by()
        .values_list("pk", "vessel_visit_id"),
    )


@dataclass(frozen=True, slots=True)
class HistoryAttributes:
    """Thuộc tính hiện tại của một lượt cho dữ liệu lịch sử AI (story 8.5 phần A).
    Không có seal hay dữ liệu cá nhân. `vgm_kg`, `pod`, `vessel_visit_id`: None khi
    trống."""

    number: str
    kind: CargoKind
    direction: BlockDirection
    vgm_kg: int | None
    pod: str | None
    vessel_visit_id: int | None


def history_attributes(container_ids: Iterable[int]) -> dict[int, HistoryAttributes]:
    """Số container, loại hàng, hướng, VGM, cảng đích và id chuyến theo id lượt (id
    không có thì không có khóa). Giá trị hiện tại, không phải lúc lịch sử. Một câu SQL
    `values_list`, không có id nào thì không truy vấn. Chỉ đọc, không khóa."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        Container.objects.filter(pk__in=ids)
        .order_by()
        .values_list(
            "pk",
            "number",
            "kind",
            "direction",
            "vgm_kg",
            "pod",
            "vessel_visit_id",
        )
    )
    return {
        pk: HistoryAttributes(
            number=number,
            kind=CargoKind(kind),
            direction=BlockDirection(direction),
            vgm_kg=vgm_kg,
            pod=_none_if_blank(pod),
            vessel_visit_id=visit_id,
        )
        for pk, number, kind, direction, vgm_kg, pod, visit_id in rows
    }


def shipping_facts_for(
    container_ids: Iterable[int],
) -> dict[int, ShippingFacts]:
    """Số container, chuyến tàu (id, tên tàu, số chuyến) và cảng đích theo id lượt (id
    không có thì không có khóa). Một câu SQL `values_list` (JOIN chuyến), không có id
    nào thì không truy vấn. Chỉ đọc, không khóa (story 5.2 phần A: payload của job tối
    ưu)."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        Container.objects.filter(pk__in=ids)
        .order_by()
        .values_list(
            "pk",
            "number",
            "vessel_visit_id",
            "vessel_visit__vessel_name",
            "vessel_visit__voyage_no",
            "pod",
        )
    )
    return {
        pk: ShippingFacts(
            number=number,
            vessel_visit_id=visit_id,
            vessel_name=vessel_name,
            voyage_no=voyage_no,
            pod=_none_if_blank(pod),
        )
        for pk, number, visit_id, vessel_name, voyage_no, pod in rows
    }


def hc_facts(container: Container) -> ContainerFacts:
    """Dữ kiện nhân HC của một lượt (`rules.facts.ContainerFacts`): loại hàng, hướng
    hàng, VGM, lớp IMDG (None khi trống)."""
    return ContainerFacts(
        container_id=container.pk,
        kind=CargoKind(container.kind),
        direction=BlockDirection(container.direction),
        vgm_kg=container.vgm_kg,
        imdg_class=_none_if_blank(container.imdg_class),
    )


def hc_facts_for(container_ids: Iterable[int]) -> dict[int, ContainerFacts]:
    """Dữ kiện nhân HC của nhiều lượt theo id (id không có thì bỏ qua), một truy vấn.
    Chỉ đọc; `yard.services` dựng claim của bãi dự kiến từ đây."""
    rows = Container.objects.filter(pk__in=list(container_ids)).only(
        "pk",
        "kind",
        "direction",
        "vgm_kg",
        "imdg_class",
    )
    return {row.pk: hc_facts(row) for row in rows}


# ---------------------------------------------------------------------------
# Điều kiện xếp/giao.
# ---------------------------------------------------------------------------


def _boolean(condition: Q | Combinable) -> ExpressionWrapper:
    return ExpressionWrapper(condition, output_field=BooleanField())


def annotate_eligibility(
    queryset: QuerySet[Container],
    *,
    max_vgm_kg: int | None = None,
) -> QuerySet[Container]:
    """Thêm `load_eligible`, `deliver_eligible`, `is_held` (bool) bằng SQL, cùng kết
    luận với `rules.eligibility.evaluate()` (để lọc, đếm, phân trang trong CSDL).
    `max_vgm_kg` mặc định là setting `MIS_MAX_VGM_KG`."""
    limit = _max_vgm_kg(max_vgm_kg)
    open_alerts = Alert.objects.filter(
        container=OuterRef("pk"),
        status=AlertStatus.OPEN.value,
    )
    cleared = Q(customs_status=CustomsStatus.CLEARED.value)
    load = (
        cleared
        & Q(vgm_kg__isnull=False, vgm_kg__lte=limit)
        & ~Exists(open_alerts.filter(kind=AlertKind.SEAL_MISMATCH.value))
        & (~Q(kind=CargoKind.DG.value) | ~Q(imdg_class=""))
        # Thông tin an toàn khai lệch: khóa của `data["fields"]` (`mismatch_alert`).
        & ~Exists(
            open_alerts.filter(
                kind=AlertKind.ATTRIBUTE_MISMATCH.value,
                data__fields__has_any_keys=list(visit_rules.SAFETY_FIELDS),
            ),
        )
    )
    deliver = cleared & ~Exists(open_alerts)
    export = Q(direction=BlockDirection.EXPORT.value)
    return queryset.annotate(
        load_eligible=_boolean(load),
        deliver_eligible=_boolean(deliver),
        is_held=_boolean((export & ~load) | (~export & ~deliver)),
    )


def _mismatched_fields(data: object) -> set[str]:
    """Các trường lệch ghi trong `data` của Alert ATTRIBUTE_MISMATCH
    (`{"fields": {trường: {"old", "new"}}}`, `rules.visit.mismatch_alert`)."""
    fields = data.get("fields") if isinstance(data, dict) else None
    return set(fields) if isinstance(fields, dict) else set()


def eligibility_facts(container: Container) -> eligibility_rules.EligibilityFacts:
    """Dữ kiện điều kiện của một lượt (đọc các Alert đang mở: loại, và trường an toàn
    bị ghi lệch trong Alert ATTRIBUTE_MISMATCH)."""
    open_alerts = list(
        container.alerts.filter(status=AlertStatus.OPEN.value).values_list(
            "kind",
            "data",
        ),
    )
    return _eligibility_facts(container, open_alerts)


def _eligibility_facts(
    container: Container,
    open_alerts: Iterable[tuple[str, object]],
) -> eligibility_rules.EligibilityFacts:
    """Dữ kiện điều kiện từ dòng Container và `(loại, data)` các Alert đang mở của nó
    (dùng chung cho một lượt và nhiều lượt)."""
    open_alerts = list(open_alerts)
    mismatched: set[str] = set()
    for kind, data in open_alerts:
        if kind == AlertKind.ATTRIBUTE_MISMATCH.value:
            mismatched |= _mismatched_fields(data)
    return eligibility_rules.EligibilityFacts(
        customs_status=CustomsStatus(container.customs_status),
        direction=BlockDirection(container.direction),
        kind=CargoKind(container.kind),
        vgm_kg=container.vgm_kg,
        imdg_class=_none_if_blank(container.imdg_class),
        open_alert_kinds=frozenset(AlertKind(kind) for kind, _ in open_alerts),
        mismatched_safety_fields=frozenset(mismatched & set(visit_rules.SAFETY_FIELDS)),
    )


def container_eligibility(
    container: Container,
    *,
    max_vgm_kg: int | None = None,
) -> eligibility_rules.Eligibility:
    """Kết luận điều kiện xếp, giao, bị giữ (kèm lý do) của một lượt."""
    return eligibility_rules.evaluate(
        eligibility_facts(container),
        max_vgm_kg=_max_vgm_kg(max_vgm_kg),
    )


# ---------------------------------------------------------------------------
# Panel ô của mặt cắt bay (FR-09, màn D2; story 2.8). Chỉ đọc.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OpenAlert:
    """Một Alert đang mở: id (để gỡ, story 3.4), loại và câu tiếng Việt cho người
    đọc."""

    id: int
    kind: AlertKind
    detail: str


@dataclass(frozen=True, slots=True)
class PanelFacts:
    """Dữ kiện và điều kiện xếp/giao của một lượt cho panel ô (màn D2).

    Không có dữ liệu cá nhân, không có số seal. Chuỗi trống của CSDL là None.
    `load_eligible`, `deliver_eligible`, `held`, `held_reasons` đúng như
    `rules.eligibility.evaluate()`.
    """

    id: int
    number: str
    # `TCXU 075954 3` và `075954` (`rules.iso6346`).
    number_display: str
    serial: str | None
    kind: CargoKind
    direction: BlockDirection
    vessel_visit: VesselVisitOption | None
    pod: str | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: Decimal | None
    customs_status: CustomsStatus
    load_eligible: bool
    deliver_eligible: bool
    held: bool
    held_reasons: tuple[eligibility_rules.HoldReason, ...]
    # Theo thứ tự mở (id tăng).
    open_alerts: tuple[OpenAlert, ...]


def panel_facts(
    container_ids: Iterable[int],
    *,
    max_vgm_kg: int | None = None,
) -> dict[int, PanelFacts]:
    """Dữ kiện, điều kiện xếp/giao và Alert đang mở của nhiều lượt theo id (id không
    có thì bỏ qua). Hai câu SQL dù bao nhiêu lượt: một cho Container (kèm chuyến qua
    khóa ngoại), một cho mọi Alert OPEN của các lượt đó; không có id nào thì không
    truy vấn. `max_vgm_kg` mặc định là setting `MIS_MAX_VGM_KG`."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    limit = _max_vgm_kg(max_vgm_kg)
    containers = Container.objects.filter(pk__in=ids).select_related("vessel_visit")
    alerts = _open_alerts_by_container(ids)
    result: dict[int, PanelFacts] = {}
    for container in containers:
        own = alerts.get(container.pk, [])
        eligibility = _evaluate_with(container, own, limit)
        result[container.pk] = PanelFacts(
            id=container.pk,
            number=container.number,
            number_display=format_number_display(container.number),
            serial=serial_number(container.number),
            kind=CargoKind(container.kind),
            direction=BlockDirection(container.direction),
            vessel_visit=_visit_option(container),
            pod=_none_if_blank(container.pod),
            vgm_kg=container.vgm_kg,
            imdg_class=_none_if_blank(container.imdg_class),
            set_temperature_c=container.set_temperature_c,
            customs_status=CustomsStatus(container.customs_status),
            load_eligible=eligibility.load_ok,
            deliver_eligible=eligibility.deliver_ok,
            held=eligibility.held,
            held_reasons=eligibility.held_reasons,
            open_alerts=_open_alert_views(own),
        )
    return result


type _OwnAlerts = list[tuple[int, str, str, object]]


def _open_alerts_by_container(ids: list[int]) -> dict[int, _OwnAlerts]:
    """`(id, loại, câu, data)` các Alert OPEN theo lượt, theo thứ tự mở; một câu
    SQL."""
    alerts: dict[int, _OwnAlerts] = {}
    open_alerts = (
        Alert.objects.filter(container_id__in=ids, status=AlertStatus.OPEN.value)
        .order_by("container_id", "pk")
        .values_list("container_id", "pk", "kind", "detail", "data")
    )
    for container_id, alert_id, kind, detail, data in open_alerts:
        alerts.setdefault(container_id, []).append((alert_id, kind, detail, data))
    return alerts


def _evaluate_with(
    container: Container,
    own: _OwnAlerts,
    limit: int,
) -> eligibility_rules.Eligibility:
    return eligibility_rules.evaluate(
        _eligibility_facts(container, [(kind, data) for _, kind, _, data in own]),
        max_vgm_kg=limit,
    )


def _open_alert_views(own: _OwnAlerts) -> tuple[OpenAlert, ...]:
    return tuple(
        OpenAlert(id=alert_id, kind=AlertKind(kind), detail=detail)
        for alert_id, kind, detail, _ in own
    )


def _visit_option(container: Container) -> VesselVisitOption | None:
    """Chuyến của lượt (đã nạp qua `select_related("vessel_visit")`), hoặc None."""
    visit = container.vessel_visit
    if visit is None:
        return None
    return VesselVisitOption(
        id=visit.pk,
        label=visit_code(visit.vessel_name, visit.voyage_no),
    )


# ---------------------------------------------------------------------------
# Tra cứu container (FR-18, màn D7; story 2.9). Chỉ đọc.
# ---------------------------------------------------------------------------

# Thứ tự của danh sách lượt; `id` cuối cùng để thứ tự không đổi giữa các trang (nhiều
# lượt có thể cùng `created_at`, vd. seed ghi trong một transaction).
VISIT_ORDER_BY: dict[VisitOrdering, tuple[str, ...]] = {
    VisitOrdering.NUMBER: ("number", "-created_at", "-id"),
    VisitOrdering.NUMBER_DESC: ("-number", "-created_at", "-id"),
    VisitOrdering.CREATED_AT: ("created_at", "id"),
    VisitOrdering.CREATED_AT_DESC: ("-created_at", "-id"),
}


@dataclass(frozen=True, slots=True)
class VisitRow:
    """Một dòng của danh sách lượt. `load_eligible`, `deliver_eligible`, `held` tính
    bằng SQL (`annotate_eligibility`), cùng kết luận với `rules.eligibility.evaluate()`.
    Không có dữ liệu cá nhân, không có số seal."""

    id: int
    number: str
    number_display: str
    stage: Stage
    kind: CargoKind
    direction: BlockDirection
    vessel_visit: VesselVisitOption | None
    pod: str | None
    customs_status: CustomsStatus
    load_eligible: bool
    deliver_eligible: bool
    held: bool
    open_alert_count: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class VisitPage:
    items: list[VisitRow]
    # Tổng số lượt khớp lọc (mọi trang).
    count: int


@dataclass(frozen=True, slots=True)
class VisitDetail:
    """Một lượt của một số container cho tra cứu: dữ kiện, giai đoạn, nơi rời, điều kiện
    xếp/giao và lý do bị giữ (đúng `rules.eligibility.evaluate()`), Alert đang mở.
    Không có dữ liệu cá nhân, không có số seal."""

    id: int
    number: str
    number_display: str
    stage: Stage
    kind: CargoKind
    direction: BlockDirection
    vessel_visit: VesselVisitOption | None
    pod: str | None
    customs_status: CustomsStatus
    load_eligible: bool
    deliver_eligible: bool
    held: bool
    created_at: datetime
    exit_via: ExitVia | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: Decimal | None
    held_reasons: tuple[eligibility_rules.HoldReason, ...]
    # Theo thứ tự mở (id tăng).
    open_alerts: tuple[OpenAlert, ...]


def list_visits(  # noqa: PLR0913 (bộ lọc của danh sách, gọi bằng tên)
    *,
    stages: Iterable[Stage] = (),
    vessel_visit_ids: Iterable[int] = (),
    held: bool | None = None,
    fragment: str | None = None,
    ordering: VisitOrdering = VisitOrdering.CREATED_AT_DESC,
    limit: int,
    offset: int = 0,
    max_vgm_kg: int | None = None,
) -> VisitPage:
    """Một trang lượt đã lọc, sắp và đếm trong CSDL (AD-8); hai câu SQL (đếm, trang) dù
    bao nhiêu lượt. Chỉ đọc.

    - `stages` rỗng: chỉ lượt đang mở (không DEPARTED/VOID); có thì đúng các giai đoạn
      đó, kể cả lượt đã đóng.
    - `vessel_visit_ids`: lượt của các chuyến đó (OR); rỗng thì không lọc. Id ngoài
      khoảng bigint thì không khớp.
    - `held`: lọc theo "bị giữ" (`annotate_eligibility`); None thì không lọc.
    - `fragment`: đoạn đã chuẩn hóa (`rules.iso6346.check_search`), khớp bất kỳ vị trí
      nào của số container.
    Giữa các loại lọc là AND. `limit` (>= 1) và `offset` (>= 0) đã được schema kiểm;
    giá trị ngoài khoảng là lỗi lập trình.
    """
    if limit < 1 or offset < 0:
        msg = f"limit phải >= 1 và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    wanted_stages = {Stage(stage).value for stage in stages}
    wanted_visits = set(vessel_visit_ids)
    queryset = Container.objects.all()
    if wanted_stages:
        queryset = queryset.filter(stage__in=sorted(wanted_stages))
    else:
        queryset = queryset.exclude(stage__in=CLOSED_STAGE_VALUES)
    if wanted_visits:
        visits = sorted(value for value in wanted_visits if 1 <= value <= MAX_ID)
        queryset = queryset.filter(vessel_visit_id__in=visits)
    if fragment is not None:
        queryset = queryset.filter(number__contains=fragment)
    queryset = annotate_eligibility(queryset, max_vgm_kg=max_vgm_kg)
    if held is not None:
        queryset = queryset.filter(is_held=held)
    count = queryset.count()
    open_count = (
        Alert.objects.filter(container=OuterRef("pk"), status=AlertStatus.OPEN.value)
        .order_by()
        .values("container")
        .annotate(count=Count("pk"))
        .values("count")
    )
    rows = (
        queryset.select_related("vessel_visit")
        .annotate(
            open_alert_count=Coalesce(
                Subquery(open_count, output_field=IntegerField()),
                0,
            ),
        )
        .order_by(*VISIT_ORDER_BY[VisitOrdering(ordering)])[offset : offset + limit]
    )
    return VisitPage(
        items=[
            VisitRow(
                id=row.pk,
                number=row.number,
                number_display=format_number_display(row.number),
                stage=Stage(row.stage),
                kind=CargoKind(row.kind),
                direction=BlockDirection(row.direction),
                vessel_visit=_visit_option(row),
                pod=_none_if_blank(row.pod),
                customs_status=CustomsStatus(row.customs_status),
                load_eligible=row.load_eligible,
                deliver_eligible=row.deliver_eligible,
                held=row.is_held,
                open_alert_count=row.open_alert_count,
                created_at=row.created_at,
            )
            for row in rows
        ],
        count=count,
    )


def visits_of_number(
    number: str,
    *,
    max_vgm_kg: int | None = None,
) -> list[VisitDetail]:
    """Mọi lượt (mọi giai đoạn) của số container `number` (dạng lưu: liền, chữ hoa; bên
    gọi đã chuẩn hóa và kiểm), lượt mới nhất trước (`created_at` rồi `id` giảm). Hai
    câu SQL dù bao nhiêu lượt: Container (kèm chuyến qua khóa ngoại), Alert OPEN; không
    có lượt nào thì chỉ một câu. Chỉ đọc."""
    limit = _max_vgm_kg(max_vgm_kg)
    containers = list(
        Container.objects.filter(number=number)
        .select_related("vessel_visit")
        .order_by("-created_at", "-id"),
    )
    if not containers:
        return []
    alerts = _open_alerts_by_container([container.pk for container in containers])
    result = []
    for container in containers:
        own = alerts.get(container.pk, [])
        eligibility = _evaluate_with(container, own, limit)
        result.append(
            VisitDetail(
                id=container.pk,
                number=container.number,
                number_display=format_number_display(container.number),
                stage=Stage(container.stage),
                kind=CargoKind(container.kind),
                direction=BlockDirection(container.direction),
                vessel_visit=_visit_option(container),
                pod=_none_if_blank(container.pod),
                customs_status=CustomsStatus(container.customs_status),
                load_eligible=eligibility.load_ok,
                deliver_eligible=eligibility.deliver_ok,
                held=eligibility.held,
                created_at=container.created_at,
                exit_via=ExitVia(container.exit_via) if container.exit_via else None,
                vgm_kg=container.vgm_kg,
                imdg_class=_none_if_blank(container.imdg_class),
                set_temperature_c=container.set_temperature_c,
                held_reasons=eligibility.held_reasons,
                open_alerts=_open_alert_views(own),
            ),
        )
    return result
