"""Lệnh dev `reset_e2e_gate_transactions` (story 3.1 phần B, 3.2 phần A): xóa giao dịch
cổng của doanh nghiệp e2e, lượt xe của chúng và lượt EXPECTED/VOID do các giao dịch đó
tạo, chỉ khi DEBUG=True. Story 5.4 phần A: dọn cả ảnh gate, lần thử ở làn và lệnh cổng
(mọi trạng thái) của các lượt đó."""

from __future__ import annotations

from datetime import date
from datetime import timedelta
from io import StringIO
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models.functions import Now
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.models import Block
from mis.catalog.models import Lane
from mis.catalog.rules.lane import STANDARD_LANES
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.gate.models import GatePhoto
from mis.gate.models import GateTransaction
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules import plates
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.identity.models import Company
from mis.identity.tests.factories import CompanyFactory
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from pathlib import Path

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
    """Sau khi dọn giao dịch, lệnh đặt lại tài khoản e2e chạy được ngay sau."""
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", "E2e-mat-khau-test-1")
    e2e_customer.username = "e2e-khach-hang"
    e2e_customer.save()
    _transaction(e2e_customer, _empty(EZG_1))

    _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    # Tài khoản e2e được đặt lại tại chỗ: giữ doanh nghiệp, ghi lại thông tin giả lập.
    assert Company.objects.get(pk=e2e_customer.company_id).name == "Doanh nghiệp giả lập e2e-khach-hang"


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
    # Tài khoản e2e được đặt lại tại chỗ: giữ doanh nghiệp, ghi lại thông tin giả lập.
    assert Company.objects.get(pk=e2e_customer.company_id).name == "Doanh nghiệp giả lập e2e-khach-hang"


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


def _photo(visit: TruckVisit, uploader: User, root: Path, name: str) -> GatePhoto:
    """Một ảnh gate ghi thẳng bằng ORM, kèm file trong kho riêng."""
    path = root / "gate-photos" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"jpeg")
    return GatePhoto.objects.create(
        truck_visit=visit,
        storage_name=f"gate-photos/{name}",
        source="CAMERA",
        captured_at=timezone.now(),
        uploaded_by=uploader,
        width=1,
        height=1,
        size_bytes=4,
    )


def _confirmed_visit(
    customer: User,
    gate_user: User,
    root: Path,
) -> tuple[TruckVisit, GatePhoto, GatePhoto]:
    """Lượt e2e hạ rỗng `EZG_1` đã duyệt, có hai ảnh (kèm file), xác nhận gate-in ở
    IN-1 qua service thật với ảnh đầu; lệnh cổng đang chờ ô. Trả (lượt, ảnh đã xác
    nhận, ảnh nháp)."""
    Lane.objects.bulk_create(
        Lane(code=spec.code, direction=spec.direction.value) for spec in STANDARD_LANES
    )
    gate = user_actor(gate_user)
    transaction_id = _register_empty_drop(customer, EZG_1)
    gate_services.approve_transaction(gate, transaction_id)
    visit = TruckVisit.objects.get(transaction_id=transaction_id)
    confirmed_photo = _photo(visit, gate_user, root, "a.jpg")
    draft = _photo(visit, gate_user, root, "b.jpg")
    gate_services.confirm_gate_in(
        gate,
        visit.code,
        gate_services.select_lane({}, "IN-1"),
        gate_services.GateInConfirmation(
            container_number=EZG_1,
            seal_no=None,
            plate_no="51C-12345",
            driver_name="Dũng",
            photo_ids=[confirmed_photo.pk],
        ),
        plates.UNAVAILABLE,
    )
    visit.refresh_from_db()
    assert visit.gate_order_id is not None
    return visit, confirmed_photo, draft


def _e2e_users(monkeypatch, e2e_customer: User) -> User:
    """Khách hàng e2e cố định và GATE e2e (`e2e-vao-thang`); trả GATE."""
    monkeypatch.setenv("MIS_E2E_PASSWORD", "E2e-mat-khau-test-1")
    e2e_customer.username = "e2e-khach-hang"
    e2e_customer.save()
    return UserFactory.create(role="GATE", username="e2e-vao-thang")


def test_clears_photos_lane_attempts_and_the_pending_gate_order(
    settings,
    monkeypatch,
    e2e_customer,
    private_files_root,
    django_capture_on_commit_callbacks,
):
    """Lượt e2e đã xác nhận gate-in (story 5.4): ảnh (PROTECT tới lượt và GATE e2e),
    lần thử ở làn, lệnh cổng đang chờ ô (`PLANNING`). Lệnh xóa ảnh (cả file), lần thử,
    lượt; hủy rồi xóa lệnh cổng như `reset_e2e_work_orders`, nên lượt container (chưa
    vào bãi) cũng xóa được; rồi `reset_e2e_accounts` chạy được."""
    settings.DEBUG = True
    gate_user = _e2e_users(monkeypatch, e2e_customer)
    visit, confirmed_photo, draft = _confirmed_visit(
        e2e_customer,
        gate_user,
        private_files_root,
    )
    order_id = visit.gate_order_id
    # Lệnh cổng cũ đã hủy (không còn ô) của lần xác nhận trước.
    earlier = WorkOrder.objects.create(
        code="L-9002",
        kind="YARD_IN",
        container=Container.objects.get(number=EZG_1),
        status="CANCELLED",
        origin="GATE",
    )
    LaneAttempt.objects.create(
        truck_visit=visit,
        lane="IN-1",
        kind="NO_FEASIBLE_SLOT",
        status="OPEN",
    )

    with django_capture_on_commit_callbacks(execute=True):
        output = _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    assert not TruckVisit.objects.exists()
    assert not GatePhoto.objects.filter(pk__in=[confirmed_photo.pk, draft.pk]).exists()
    assert not LaneAttempt.objects.exists()
    assert not list((private_files_root / "gate-photos").iterdir())
    assert not WorkOrder.objects.filter(pk__in=[order_id, earlier.pk]).exists()
    cancel = AuditEntry.objects.get(action="WORK_ORDER_CANCEL", object_id=order_id)
    assert (cancel.actor_kind, cancel.reason) == ("SYSTEM", "Dọn dữ liệu e2e")
    assert not SlotClaim.objects.exists()
    assert not Container.objects.filter(number=EZG_1).exists()
    assert f"Đã xóa 1 giao dịch e2e và 1 lượt container ({EZG_1})." in output
    # Tài khoản e2e được đặt lại tại chỗ: giữ doanh nghiệp, ghi lại thông tin giả lập.
    assert Company.objects.get(pk=e2e_customer.company_id).name == "Doanh nghiệp giả lập e2e-khach-hang"


@pytest.mark.parametrize("status", ["RELEASED", "IN_PROGRESS", "DONE"])
def test_clears_a_gated_in_visit_whatever_its_gate_order_became(
    settings,
    monkeypatch,
    e2e_customer,
    private_files_root,
    status,
):
    """Lượt e2e đã `GATED_IN` (lệnh cổng đã giữ ô): lệnh cổng `RELEASED`,
    `IN_PROGRESS` hay `DONE` đều không làm lệnh dọn lỗi. Lệnh còn hoạt động bị hủy
    (nhả claim giữ chỗ), mọi lệnh cổng bị xóa như `reset_e2e_work_orders`; lượt
    container đã có OperationEvent (GATE_IN, PLACE) thì giữ lại kèm lý do."""
    settings.DEBUG = True
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 5
    create_default_blocks()
    create_equipment(
        "RTG-01",
        blocks=tuple(Block.objects.values_list("code", flat=True)),
    )
    gate_user = _e2e_users(monkeypatch, e2e_customer)
    visit, _, _ = _confirmed_visit(e2e_customer, gate_user, private_files_root)
    order = WorkOrder.objects.get(pk=visit.gate_order_id)
    OptimizationJob.objects.filter(pk=order.current_job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()
    gate_services.complete_gate_in(order.current_job_id, order.pk)
    assert TruckVisit.objects.get(pk=visit.pk).status == "GATED_IN"
    if status in {"IN_PROGRESS", "DONE"}:
        started = start(view(order.pk))
        if status == "DONE":
            complete(started)
    assert WorkOrder.objects.get(pk=order.pk).status == status

    output = _run()

    assert not TruckVisit.objects.exists()
    assert not GateTransaction.objects.exists()
    assert not WorkOrder.objects.filter(pk=order.pk).exists()
    cancels = AuditEntry.objects.filter(
        action="WORK_ORDER_CANCEL",
        object_id=order.pk,
        reason="Dọn dữ liệu e2e",
    )
    assert cancels.count() == (0 if status == "DONE" else 1)
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()
    assert Container.objects.filter(number=EZG_1).exists()
    assert f"Giữ lại 1 lượt container do giao dịch e2e tạo: {EZG_1} (" in output
    assert "đã có OperationEvent" in output
    assert "Đã xóa 1 giao dịch e2e." in output


def test_clears_lane_alerts_of_e2e_visits_on_a_kept_container(
    settings,
    monkeypatch,
    e2e_customer,
    other_customer,
    private_files_root,
):
    """Story 5.5: "Cho xe chờ" mở Alert trên container (`data.source = "LANE"`), gỡ
    sai seal lúc xác nhận để lại Alert đã gỡ có `resolved_by` (PROTECT tới GATE e2e).
    Container được giữ lại (còn giao dịch khác) thì lệnh vẫn xóa các Alert ở làn của
    lượt e2e, giữ Alert khác; rồi `reset_e2e_accounts` chạy được."""
    settings.DEBUG = True
    gate_user = _e2e_users(monkeypatch, e2e_customer)
    Lane.objects.bulk_create(
        Lane(code=spec.code, direction=spec.direction.value) for spec in STANDARD_LANES
    )
    gate = user_actor(gate_user)
    lane = gate_services.select_lane({}, "IN-1")
    transaction_id = _register_empty_drop(e2e_customer, EZG_1)
    gate_services.approve_transaction(gate, transaction_id)
    visit = TruckVisit.objects.get(transaction_id=transaction_id)
    container = Container.objects.get(number=EZG_1)
    gate_services.hold_at_lane(
        gate,
        visit.code,
        lane,
        gate_services.LaneComparison(container_number=EZG_1, seal_no="X-1"),
    )
    gate_services.confirm_gate_in(
        gate,
        visit.code,
        lane,
        gate_services.GateInConfirmation(
            container_number=EZG_1,
            seal_no="X-1",
            plate_no="51C-12345",
            driver_name="Dũng",
            photo_ids=[_photo(visit, gate_user, private_files_root, "a.jpg").pk],
            seal_override_reason="Đã kiểm seal",
        ),
        plates.UNAVAILABLE,
    )
    resolved = Alert.objects.get(container=container, data__source="LANE")
    assert (resolved.status, resolved.resolved_by_id) == ("RESOLVED", gate_user.pk)
    other = create_alert(container, "VGM_EXCEEDED")
    _transaction(other_customer, container, kind="EMPTY_PICKUP")

    _run()
    call_command("reset_e2e_accounts", stdout=StringIO())

    assert not TruckVisit.objects.exists()
    assert list(Alert.objects.values_list("pk", flat=True)) == [other.pk]
    assert Container.objects.filter(pk=container.pk).exists()
