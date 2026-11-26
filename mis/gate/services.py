"""Lớp services của `gate` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

Giao dịch cổng (story 3.1 phần A):
- `create_transaction` (`@entrypoint`, lõi `create_transaction_core`): Khách hàng đăng
  ký một giao dịch cho doanh nghiệp của mình; kiểm hình thức, kiểm tự động, tạo hoặc
  dùng lại lượt container (hạ hàng), ghi GateTransaction PENDING và nhật ký.
- `list_transactions`, `get_transaction`: đọc, có phạm vi "(r)": Khách hàng chỉ thấy
  giao dịch của doanh nghiệp mình (lọc ở đây, không ở api hay frontend); nhân viên thấy
  mọi doanh nghiệp. Giao dịch của doanh nghiệp khác là 404, như id không tồn tại.

Doanh nghiệp của tác nhân đọc qua `identity.services.company_id_of` (`Actor` không
mang doanh nghiệp). Lượt container chỉ tạo qua `containers.services.ensure_visit()`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import IntegrityError
from django.db import transaction
from django.utils import timezone

from mis.audit import services as audit_services
from mis.catalog import services as catalog_services
from mis.catalog.rules.vessel_visit import visit_code
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers import services as containers_services
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import VisitPurpose
from mis.gate.models import OPEN_TRANSACTION_UNIQUE
from mis.gate.models import GateTransaction
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionStatus
from mis.identity import services as identity_services

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date
    from datetime import datetime
    from decimal import Decimal

    from django.db.models import QuerySet

    from mis.common.actors import Actor

ACTION_GATE_TRANSACTION_CREATE = "GATE_TRANSACTION_CREATE"
AUDIT_OBJECT_GATE_TRANSACTION = "GateTransaction"
# SQLSTATE unique_violation của PostgreSQL.
UNIQUE_VIOLATION = "23505"
# Thứ tự của danh sách: mới nhất trước; `id` để thứ tự không đổi giữa các trang (nhiều
# giao dịch có thể cùng `created_at`).
LIST_ORDER = ("-created_at", "-id")
OPEN_STATUS_VALUES = tuple(sorted(status.value for status in rules.OPEN_STATUSES))


@dataclass(frozen=True, slots=True)
class CompanyRef:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class VesselVisitRef:
    """Chuyến của giao dịch: id và nhãn `TÊN TÀU / SỐ CHUYẾN`."""

    id: int
    label: str


@dataclass(frozen=True, slots=True)
class TransactionView:
    """Một giao dịch cho API. Chuỗi trống của CSDL là None. `truck_visit_code` luôn
    None ở story 3.1 (mã lượt xe `LX-` cấp khi duyệt, story 3.2)."""

    id: int
    kind: TransactionKind
    status: TransactionStatus
    company: CompanyRef
    container_number: str
    container_number_display: str
    cargo_kind: CargoKind
    vessel_visit: VesselVisitRef | None
    booking_no: str | None
    declaration_no: str | None
    document_no: str | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: Decimal | None
    seal_no: str | None
    line: str | None
    expected_date: date
    truck_visit_code: str | None
    reject_reason: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TransactionPage:
    items: list[TransactionView]
    # Tổng số giao dịch khớp lọc trong phạm vi của tác nhân (mọi trang).
    count: int


def _none_if_blank(value: str) -> str | None:
    return value or None


def _view(row: GateTransaction) -> TransactionView:
    """`row` đã nạp `company`, `container`, `vessel_visit` (select_related)."""
    visit = row.vessel_visit
    return TransactionView(
        id=row.pk,
        kind=TransactionKind(row.kind),
        status=TransactionStatus(row.status),
        company=CompanyRef(id=row.company.pk, name=row.company.name),
        container_number=row.container.number,
        container_number_display=format_number_display(row.container.number),
        cargo_kind=CargoKind(row.cargo_kind),
        vessel_visit=(
            VesselVisitRef(
                id=visit.pk,
                label=visit_code(visit.vessel_name, visit.voyage_no),
            )
            if visit is not None
            else None
        ),
        booking_no=_none_if_blank(row.booking_no),
        declaration_no=_none_if_blank(row.declaration_no),
        document_no=_none_if_blank(row.document_no),
        vgm_kg=row.vgm_kg,
        imdg_class=_none_if_blank(row.imdg_class),
        set_temperature_c=row.set_temperature_c,
        seal_no=_none_if_blank(row.seal_no),
        line=_none_if_blank(row.line),
        expected_date=row.expected_date,
        truck_visit_code=None,
        reject_reason=_none_if_blank(row.reject_reason),
        created_at=row.created_at,
    )


def _scoped(actor: Actor) -> QuerySet[GateTransaction]:
    """Giao dịch tác nhân được thấy (phạm vi "(r)"): Khách hàng chỉ của doanh nghiệp
    mình, nhân viên thấy mọi doanh nghiệp. Ma trận quyền đã chặn vai trò không được
    đọc; CSDL giữ "Khách hàng khi và chỉ khi có doanh nghiệp"."""
    queryset = GateTransaction.objects.select_related(
        "company",
        "container",
        "vessel_visit",
    )
    company_id = identity_services.company_id_of(actor.id)
    if company_id is not None:
        queryset = queryset.filter(company_id=company_id)
    return queryset


def list_transactions(
    actor: Actor,
    *,
    statuses: Iterable[TransactionStatus] = (),
    limit: int,
    offset: int = 0,
) -> TransactionPage:
    """Một trang giao dịch trong phạm vi của tác nhân, mới nhất trước (`created_at`
    rồi `id` giảm); `statuses` rỗng thì không lọc trạng thái. Hai câu SQL (đếm, trang)
    cộng một câu đọc doanh nghiệp của tác nhân. Chỉ đọc.

    `limit` (>= 1) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng là lỗi
    lập trình.
    """
    if limit < 1 or offset < 0:
        msg = f"limit phải >= 1 và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    queryset = _scoped(actor)
    wanted = sorted({TransactionStatus(status).value for status in statuses})
    if wanted:
        queryset = queryset.filter(status__in=wanted)
    rows = queryset.order_by(*LIST_ORDER)[offset : offset + limit]
    return TransactionPage(items=[_view(row) for row in rows], count=queryset.count())


def get_transaction(actor: Actor, transaction_id: int) -> TransactionView:
    """Một giao dịch trong phạm vi của tác nhân; không có, hoặc của doanh nghiệp khác
    (Khách hàng), là 404 `NOT_FOUND` như nhau. Chỉ đọc."""
    row = _scoped(actor).filter(pk=transaction_id).first()
    if row is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _view(row)


# ---------------------------------------------------------------------------
# Đăng ký giao dịch.
# ---------------------------------------------------------------------------


def _automatic_problem(message: str) -> DomainError:
    """Kiểm tự động không đạt: 422 chỉ có `message` (K2 đặt ở đầu form)."""
    return DomainError(ErrorCode.VALIDATION_ERROR, message)


def _check_export_visit(data: rules.TransactionData, now: datetime) -> None:
    """Hạ hàng xuất: chuyến tồn tại, còn trước cut-off, ngày dự kiến không sau ngày
    cut-off. Đọc chuyến, không khóa."""
    assert data.vessel_visit_id is not None  # Luật bắt buộc với hạ hàng xuất.
    try:
        visit = catalog_services.get_vessel_visit(data.vessel_visit_id)
    except DomainError as error:
        if error.code != ErrorCode.NOT_FOUND:
            raise
        raise _automatic_problem(rules.VESSEL_VISIT_NOT_FOUND) from None
    label = visit_code(visit.vessel_name, visit.voyage_no)
    if (problem := rules.cutoff_problem(label, visit.cutoff, now)) is not None:
        raise _automatic_problem(problem)
    if errors := rules.expected_after_cutoff(data.expected_date, visit.cutoff):
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)


def _drop_visit(data: rules.TransactionData) -> tuple[int, CargoKind, bool]:
    """Hạ hàng: lượt EXPECTED dùng lại hoặc vừa tạo (`ensure_visit`, khóa dòng). Trả
    (id lượt, loại hàng đã khai, có vừa tạo lượt không). `VISIT_CONFLICT` (409) đi qua
    nguyên mã và câu."""
    result = containers_services.ensure_visit(
        purpose=VisitPurpose.ARRIVAL,
        data=data.visit_data(),
    )
    assert data.cargo_kind is not None  # Luật bắt buộc với hạ hàng.
    return result.container.pk, data.cargo_kind, result.created


def _pickup_visit(data: rules.TransactionData) -> tuple[int, CargoKind, bool]:
    """Lấy hàng: lượt đang mở của số container, khóa `FOR UPDATE`, phải IN_YARD đúng
    hướng; không đạt thì 422 chỉ có `message`. Loại hàng chép từ lượt."""
    visit = containers_services.lock_open_visit(data.number)
    problem = rules.pickup_problem(
        data.kind,
        data.number,
        visit.stage if visit is not None else None,
        visit.direction if visit is not None else None,
    )
    if problem is not None:
        raise _automatic_problem(problem)
    assert visit is not None  # Không có lượt mở thì đã báo lỗi.
    return visit.id, visit.attributes.kind, False


def _refuse_open_transaction(container_id: int, kind: TransactionKind) -> None:
    """Lượt (đã khóa) đã có giao dịch cùng loại PENDING hoặc APPROVED, của bất kỳ doanh
    nghiệp nào: 409 `TRANSACTION_OPEN` (câu không nêu doanh nghiệp)."""
    open_transactions = GateTransaction.objects.filter(
        container_id=container_id,
        kind=kind.value,
        status__in=OPEN_STATUS_VALUES,
    )
    if open_transactions.exists():
        raise DomainError(ErrorCode.TRANSACTION_OPEN)


def _violates_open_unique(error: IntegrityError) -> bool:
    if sqlstate(error) != UNIQUE_VIOLATION:
        return False
    diag = getattr(error.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == OPEN_TRANSACTION_UNIQUE


def _insert(  # noqa: PLR0913 (các phần của một giao dịch, gọi bằng tên)
    data: rules.TransactionData,
    *,
    company_id: int,
    created_by_id: int,
    container_id: int,
    cargo_kind: CargoKind,
    visit_created: bool,
) -> GateTransaction:
    """Ghi GateTransaction PENDING trong một savepoint; chạm unique một phần (giao dịch
    cùng loại vừa ghi đồng thời trên cùng lượt) thì 409 `TRANSACTION_OPEN`, không
    500."""
    try:
        with transaction.atomic():
            return GateTransaction.objects.create(
                company_id=company_id,
                container_id=container_id,
                vessel_visit_id=data.vessel_visit_id,
                created_by_id=created_by_id,
                kind=data.kind.value,
                status=TransactionStatus.PENDING.value,
                booking_no=data.booking_no or "",
                declaration_no=data.declaration_no or "",
                document_no=data.document_no or "",
                cargo_kind=cargo_kind.value,
                vgm_kg=data.vgm_kg,
                imdg_class=data.imdg_class or "",
                set_temperature_c=data.set_temperature_c,
                seal_no=data.seal_no or "",
                line=data.line or "",
                expected_date=data.expected_date,
                visit_created=visit_created,
            )
    except IntegrityError as error:
        if not _violates_open_unique(error):
            raise
        raise DomainError(ErrorCode.TRANSACTION_OPEN) from error


def create_transaction_core(
    actor: Actor,
    new: rules.NewTransaction,
) -> TransactionView:
    """Đăng ký một giao dịch cho doanh nghiệp của tác nhân (FR-04, FR-05): PENDING.

    Thứ tự:
    1. tác nhân không có doanh nghiệp (không phải Khách hàng) thì 403
       `PERMISSION_DENIED` (ma trận quyền đã chặn trước; đây là chốt chặn cuối);
    2. kiểm hình thức (`rules.check_new_transaction`, hôm nay theo giờ Việt Nam của máy
       chủ): sai thì 422 `VALIDATION_ERROR` kèm `fields`;
    3. kiểm tự động: hạ hàng xuất thì chuyến tồn tại và còn trước cut-off (sai: 422 chỉ
       `message`), ngày dự kiến không sau ngày cut-off (sai: 422 ở `expected_date`);
    4. lượt container (khóa dòng `FOR UPDATE`): hạ hàng qua `ensure_visit(ARRIVAL)`
       (409 `VISIT_CONFLICT` đi qua nguyên vẹn); lấy hàng thì lượt mở phải IN_YARD đúng
       hướng (sai: 422 chỉ `message`);
    5. lượt đã có giao dịch cùng loại PENDING/APPROVED (sau khi khóa lượt) thì 409
       `TRANSACTION_OPEN`; unique một phần của CSDL là chốt chặn cuối;
    6. ghi giao dịch và nhật ký `GATE_TRANSACTION_CREATE`.

    Bị từ chối thì không ghi gì: lượt EXPECTED vừa tạo rollback cùng transaction.
    """
    require_transaction()
    company_id = identity_services.company_id_of(actor.id)
    if company_id is None or actor.id is None:
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    now = timezone.now()
    data, errors = rules.check_new_transaction(
        new,
        today=rules.vietnam_date(now),
        max_days_ahead=settings.MIS_TRANSACTION_MAX_DAYS_AHEAD,
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
    )
    if data is None:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    if data.kind == TransactionKind.EXPORT_DROP:
        _check_export_visit(data, now)
    if data.kind in rules.DROP_KINDS:
        container_id, cargo_kind, visit_created = _drop_visit(data)
    else:
        container_id, cargo_kind, visit_created = _pickup_visit(data)
    _refuse_open_transaction(container_id, data.kind)
    row = _insert(
        data,
        company_id=company_id,
        created_by_id=actor.id,
        container_id=container_id,
        cargo_kind=cargo_kind,
        visit_created=visit_created,
    )
    audit_services.record(
        actor,
        action=ACTION_GATE_TRANSACTION_CREATE,
        object_type=AUDIT_OBJECT_GATE_TRANSACTION,
        object_id=row.pk,
        object_code=data.number,
        after=rules.creation_audit(
            data,
            company_id=company_id,
            container_id=container_id,
            cargo_kind=cargo_kind,
            visit_created=visit_created,
        ),
    )
    return get_transaction(actor, row.pk)


@entrypoint
def create_transaction(
    actor: Actor,
    new: rules.NewTransaction,
) -> TransactionView:
    """Vỏ `@entrypoint` của `create_transaction_core` (POST /api/gate-transactions)."""
    return create_transaction_core(actor, new)
