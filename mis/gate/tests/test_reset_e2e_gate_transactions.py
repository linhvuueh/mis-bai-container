"""Lệnh dev `reset_e2e_gate_transactions` (story 3.1 phần B, 3.2 phần A): xóa giao dịch
cổng của doanh nghiệp e2e, lượt xe của chúng và lượt EXPECTED/VOID do các giao dịch đó
tạo, chỉ khi DEBUG=True."""

from __future__ import annotations

from datetime import date
from io import StringIO
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import user_actor
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.identity.models import Company
from mis.identity.tests.factories import CompanyFactory
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

EZG_1 = container_number(1, "EZG")
EZG_2 = container_number(2, "EZG")
EZG_3 = container_number(3, "EZG")
EZG_4 = container_number(4, "EZG")
TCX_1 = container_number(1, "TCX")


def _customer(tax_code: str) -> User:
    return UserFactory.create(
        role="CUSTOMER",
        company=CompanyFactory.create(tax_code=tax_code),
    )


@pytest.fixture
def e2e_customer() -> User:
    return _customer("9999999999-002")


@pytest.fixture
def other_customer() -> User:
    return _customer("0312345678")


def _transaction(
    customer: User,
    container: Container,
    *,
    visit_created: bool = True,
    **values: Any,
) -> GateTransaction:
    """Một giao dịch hạ rỗng ghi thẳng bằng ORM (không qua `gate.services`)."""
    fields: dict[str, Any] = {
        "company": customer.company,
        "created_by": customer,
        "container": container,
        "kind": "EMPTY_DROP",
        "cargo_kind": "GP",
        "document_no": "LTR-1",
        "expected_date": date(2026, 11, 26),
        "visit_created": visit_created,
        **values,
    }
    return GateTransaction.objects.create(**fields)


def _empty(number: str, **values: Any) -> Container:
    return create_container(number, direction="EMPTY", **values)


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_gate_transactions", stdout=out)
    return out.getvalue()


def test_deletes_e2e_transactions_and_the_visits_they_created(
    settings,
    e2e_customer,
    other_customer,
):
    settings.DEBUG = True
    created = _empty(EZG_1)
    create_alert(created, "SEAL_MISMATCH")
    reused = _empty(EZG_2)
    _transaction(e2e_customer, created)
    _transaction(e2e_customer, reused, visit_created=False)
    other = _transaction(other_customer, _empty(TCX_1))
    audit_before = AuditEntry.objects.count()

    output = _run()

    assert list(GateTransaction.objects.values_list("pk", flat=True)) == [other.pk]
    # Lượt do giao dịch e2e tạo bị xóa (kèm Alert); lượt dùng lại được giữ.
    assert set(Container.objects.values_list("number", flat=True)) == {EZG_2, TCX_1}
    assert not Alert.objects.exists()
    # Lệnh dev không ghi nhật ký.
    assert AuditEntry.objects.count() == audit_before
    assert f"Đã xóa 2 giao dịch e2e và 1 lượt container ({EZG_1})." in output


def test_e2e_accounts_can_be_recreated_afterwards(settings, monkeypatch, e2e_customer):
    """Không còn giao dịch giữ doanh nghiệp, người đăng ký (PROTECT): lệnh tạo lại tài
    khoản e2e chạy được ngay sau."""
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", "E2e-mat-khau-test-1")
    e2e_customer.username = "e2e-khach-hang"
    e2e_customer.save()
    _transaction(e2e_customer, _empty(EZG_1))

    _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    assert not Company.objects.filter(pk=e2e_customer.company_id).exists()


def _register_empty_drop(customer: User, number: str) -> int:
    """Giao dịch hạ rỗng qua service thật (tạo lượt EXPECTED); trả id."""
    new = NewTransaction(
        kind=TransactionKind.EMPTY_DROP,
        container_number=number,
        cargo_kind="GP",
        document_no="LTR-1",
        expected_date=rules.vietnam_date(timezone.now()),
    )
    return gate_services.create_transaction(user_actor(customer), new).id


def test_removes_truck_visits_and_voided_visits_of_decided_e2e_transactions(
    settings,
    monkeypatch,
    e2e_customer,
):
    """Giao dịch e2e đã duyệt (có TruckVisit) và đã từ chối (lượt VOID): lệnh xóa hết,
    rồi `reset_e2e_accounts` chạy được ngay sau."""
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", "E2e-mat-khau-test-1")
    e2e_customer.username = "e2e-khach-hang"
    e2e_customer.save()
    gate = user_actor(UserFactory.create(role="GATE"))
    approved = _register_empty_drop(e2e_customer, EZG_1)
    rejected = _register_empty_drop(e2e_customer, EZG_2)
    gate_services.approve_transaction(gate, approved)
    gate_services.reject_transaction(gate, rejected, "Sai chứng từ")
    assert Container.objects.get(number=EZG_2).stage == "VOID"

    output = _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    assert not TruckVisit.objects.exists()
    assert not GateTransaction.objects.exists()
    assert not Container.objects.exists()
    assert f"Đã xóa 2 giao dịch e2e và 2 lượt container ({EZG_1}, {EZG_2})." in output
    assert not Company.objects.filter(pk=e2e_customer.company_id).exists()


def test_removes_other_companies_transactions_decided_by_the_e2e_gate(
    settings,
    monkeypatch,
    other_customer,
):
    """GATE e2e (`e2e-vao-thang`) duyệt và từ chối giao dịch không phải e2e (vd. hàng
    chờ seed của Milu): `decided_by` PROTECT sẽ chặn `reset_e2e_accounts`, nên lệnh xóa
    các giao dịch đó (cùng lượt xe, lượt do chúng tạo). Giao dịch chưa quyết thì giữ."""
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", "E2e-mat-khau-test-1")
    e2e_gate = user_actor(UserFactory.create(role="GATE", username="e2e-vao-thang"))
    approved = _register_empty_drop(other_customer, TCX_1)
    rejected = _register_empty_drop(other_customer, container_number(2, "TCX"))
    pending = _register_empty_drop(other_customer, container_number(3, "TCX"))
    gate_services.approve_transaction(e2e_gate, approved)
    gate_services.reject_transaction(e2e_gate, rejected, "Sai chứng từ")

    output = _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    assert list(GateTransaction.objects.values_list("pk", flat=True)) == [pending]
    assert not TruckVisit.objects.exists()
    assert list(Container.objects.values_list("number", flat=True)) == [
        container_number(3, "TCX"),
    ]
    assert "Đã xóa 2 giao dịch e2e và 2 lượt container" in output
    assert GateTransaction.objects.get(pk=pending).company_id == (
        other_customer.company_id
    )


def test_keeps_visits_that_moved_on_or_are_still_in_use(
    settings,
    e2e_customer,
    other_customer,
):
    settings.DEBUG = True
    create_default_blocks()
    gated_in = _empty(EZG_1, stage="IN_YARD")
    with_event = _empty(EZG_2)
    OperationEvent.objects.create(
        kind="PLACE",
        cause="SEED",
        container_id=with_event.pk,
        container_number=with_event.number,
        actor_kind="SYSTEM",
        correlation_id=uuid4(),
        dst_block_id=1,
        dst_block_code="F1",
        dst_bay=31,
        dst_row=2,
        dst_tier=1,
    )
    with_claim = _empty(EZG_3)
    create_claim(with_claim, "H9-75-1-1")
    shared = _empty(EZG_4)
    for container in (gated_in, with_event, with_claim, shared):
        _transaction(e2e_customer, container)
    _transaction(other_customer, shared, kind="EMPTY_PICKUP")

    output = _run()

    assert not GateTransaction.objects.filter(company=e2e_customer.company).exists()
    assert set(Container.objects.values_list("number", flat=True)) == {
        EZG_1,
        EZG_2,
        EZG_3,
        EZG_4,
    }
    assert (
        f"Giữ lại 4 lượt container do giao dịch e2e tạo: {EZG_1} (không còn "
        f"EXPECTED), {EZG_2} (đã có OperationEvent), {EZG_3} (đang có SlotClaim), "
        f"{EZG_4} (còn giao dịch khác)." in output
    )
    assert "Đã xóa 4 giao dịch e2e." in output


def test_keeps_a_visit_that_has_a_work_order(settings, e2e_customer):
    """WorkOrder trỏ tới lượt bằng PROTECT (story 4.3): lượt có lệnh (kể cả đã hủy) giữ
    lại kèm lý do, giao dịch vẫn bị xóa."""
    settings.DEBUG = True
    with_order = _empty(EZG_1)
    WorkOrder.objects.create(
        code="L-9001",
        kind="TRANSFER",
        container=with_order,
        status="CANCELLED",
        origin="DISPATCHER",
    )
    _transaction(e2e_customer, with_order)

    output = _run()

    assert not GateTransaction.objects.exists()
    assert Container.objects.filter(pk=with_order.pk).exists()
    assert (
        f"Giữ lại 1 lượt container do giao dịch e2e tạo: {EZG_1} (đã có lệnh tác "
        "nghiệp)." in output
    )
    assert "Đã xóa 1 giao dịch e2e." in output


def test_nothing_to_delete(settings, other_customer):
    settings.DEBUG = True
    _transaction(other_customer, _empty(TCX_1))

    output = _run()

    assert GateTransaction.objects.count() == 1
    assert "Không có giao dịch e2e nào để xóa." in output


def test_refuses_when_debug_is_off(settings, e2e_customer):
    settings.DEBUG = False
    _transaction(e2e_customer, _empty(EZG_1))

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert GateTransaction.objects.count() == 1
    assert Container.objects.count() == 1
