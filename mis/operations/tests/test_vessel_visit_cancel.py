"""Hủy chuyến (story 6.6 phần B): `POST /api/vessel-visits/{id}/cancel`
(`cancel_vessel_visit`) và xem trước `GET /api/vessel-visits/{id}/cancel-impact`
(`get_vessel_visit_cancel_impact`).

Phủ ma trận I/O: hủy chuyến có kế hoạch chờ duyệt (lệnh hủy, claim nhả, lượt `EXPECTED`
sang `VOID`, nhật ký), kế hoạch đã duyệt (lệnh đã phát hành hủy, lệnh đang làm và đã
xong giữ, lượt có lệnh đang làm giữ), cặp kế hoạch cũ/thay thế (thay thế hủy trước),
kế hoạch `COMPUTING` (job tới sau không áp), thiếu lý do, đã hủy, `version` lệch, giao
dịch cổng mở, 404, idempotency, xem trước khớp số thật, D3 vẫn không hủy kế hoạch đã
duyệt, quyền. K2/D4, sửa chuyến, import và giao dịch cổng của chuyến đã hủy có test ở
`test_vessel_visits.py`, `test_vessel_list_import.py`,
`mis/containers/tests/test_container_import.py`, `mis/gate/tests/test_api.py`. Gọi API
qua `django.test.Client`; kế hoạch dựng bằng các hàm lõi của import danh sách dỡ/xếp
(`tests/plans.py`). Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import UTC
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import transaction

from mis.audit.models import AuditEntry
from mis.catalog.models import VesselVisit
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules import visit_cancel as rules
from mis.operations.rules.vessel_plan import PlanStatus
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import login
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.test_cabin_api import act
from mis.operations.tests.test_cabin_api import started
from mis.operations.tests.test_vessel_plan_actions import pending_plan
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.operations.tests.test_vessel_plan_replacement import SIDE_BY_SIDE
from mis.operations.tests.test_vessel_plan_replacement import change_schedule
from mis.operations.tests.test_vessel_plan_replacement import later_cutoff
from mis.operations.tests.test_vessel_plan_replacement import proposed_replacement
from mis.operations.tests.test_vessel_plan_replacement import replacement_of
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/vessel-visits"
REASON = "Hãng tàu hủy chuyến ghé cảng"
CODE = "SONGHAU / 2611W"
CANCELLED = f"Chuyến {CODE} đã hủy."
OTHER_ROLES = [Role.MANAGER, Role.GATE, Role.RTG_OPERATOR, Role.CUSTOMER]
TWO = 2
THREE = 3
FOUR = 4


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage() -> VesselVisit:
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def admin() -> Client:
    return client_for(Role.DISPATCHER_ADMIN)


@pytest.fixture
def rtg() -> Equipment:
    """RTG-07 phụ trách F7, block nhập mà luật dự phòng xếp các dòng dỡ vào."""
    return create_equipment("RTG-07", blocks=("F7",))


@pytest.fixture
def operator(rtg) -> Client:
    """Lái RTG được gán RTG-07 trong ca hiện tại, đã đăng nhập."""
    user: User = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())
    return login(user)


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def cancel_visit(
    client: Client,
    visit: VesselVisit,
    reason: str | None = REASON,
    *,
    version: int | None = None,
    key: str | None = None,
):
    if version is None:
        visit.refresh_from_db()
        version = visit.version
    return post(
        client,
        f"{URL}/{visit.pk}/cancel",
        {"version": version, "reason": reason},
        key,
    )


def impact(client: Client, visit: VesselVisit) -> dict[str, Any]:
    return ok(client.get(f"{URL}/{visit.pk}/cancel-impact"))


def entries(action: str, object_id: int | None = None) -> list[AuditEntry]:
    found = AuditEntry.objects.filter(action=action)
    if object_id is not None:
        found = found.filter(object_id=object_id)
    return list(found.order_by("pk"))


def stage(container_id: int) -> str:
    return Container.objects.get(pk=container_id).stage


def snapshot() -> dict[str, Any]:
    """Mọi thứ hủy chuyến có thể ghi (để so "không đổi gì")."""
    return {
        "visits": list(VesselVisit.objects.order_by("pk").values()),
        "plans": list(VesselPlan.objects.order_by("pk").values()),
        "orders": list(WorkOrder.objects.order_by("pk").values()),
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "containers": list(Container.objects.order_by("pk").values()),
        "audit": AuditEntry.objects.count(),
    }


def numbers(body: dict[str, Any]) -> dict[str, int]:
    return {
        name: body[name]
        for name in (
            "plan_count",
            "cancel_order_count",
            "kept_order_count",
            "container_count",
            "kept_container_count",
            "open_gate_count",
        )
    }


ZERO_IMPACT = {
    "plan_count": 0,
    "cancel_order_count": 0,
    "kept_order_count": 0,
    "container_count": 0,
    "kept_container_count": 0,
    "open_gate_count": 0,
}


# ---------------------------------------------------------------------------
# Ma trận I/O.
# ---------------------------------------------------------------------------


def test_io_cancel_a_visit_with_a_pending_plan(voyage, admin):
    """Kế hoạch chờ duyệt (2 lệnh có claim) + 3 lượt `EXPECTED` (2 của kế hoạch, 1
    ngoài): kế hoạch, lệnh hủy, claim nhả, 3 lượt `VOID`, `cancelled_at`, đủ nhật ký."""
    plan = pending_plan(voyage, 1, 2)
    orders = plan_orders(plan)
    extra = discharge_box(3, voyage)
    containers = [order.container_id for order in orders] + [extra.pk]
    assert SlotClaim.objects.filter(
        holder_order_id__in=[order.pk for order in orders],
        kind="RESERVED",
    ).count() == TWO
    voyage.refresh_from_db()
    version = voyage.version
    preview = impact(admin, voyage)
    assert preview["version"] == version
    assert preview["cancelled_at"] is None
    assert numbers(preview) == {
        "plan_count": 1,
        "cancel_order_count": TWO,
        "kept_order_count": 0,
        "container_count": THREE,
        "kept_container_count": 0,
        "open_gate_count": 0,
    }

    body = ok(cancel_visit(admin, voyage))

    assert body["id"] == voyage.pk
    assert body["version"] == version + 1
    assert body["order_count"] == 0
    assert body["cancelled_at"] is not None
    voyage.refresh_from_db()
    assert voyage.cancelled_at == NOW
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    for order in orders:
        order.refresh_from_db()
        assert order.status == "CANCELLED"
        [entry] = entries("WORK_ORDER_CANCEL", order.pk)
        assert entry.reason == REASON
    assert not SlotClaim.objects.filter(
        holder_order_id__in=[order.pk for order in orders],
    ).exists()
    assert [stage(container_id) for container_id in containers] == ["VOID"] * THREE
    [visit_entry] = entries("VESSEL_VISIT_CANCEL", voyage.pk)
    assert visit_entry.actor_kind == "USER"
    assert visit_entry.object_type == "VesselVisit"
    assert visit_entry.object_code == CODE
    assert visit_entry.reason == REASON
    assert visit_entry.before == {"cancelled_at": None}
    assert visit_entry.after == {
        "cancelled_at": NOW.astimezone(UTC).isoformat(),
        "plan_count": 1,
        "cancelled_count": TWO,
        "voided_count": THREE,
        "kept_container_count": 0,
    }
    [plan_entry] = entries("VESSEL_PLAN_CANCEL", plan.pk)
    assert plan_entry.reason == REASON
    assert plan_entry.before == {"status": "PENDING_APPROVAL"}
    assert plan_entry.after == {"status": "CANCELLED", "cancelled_count": TWO}
    voids = entries("CONTAINER_VISIT_VOID")
    assert [entry.object_id for entry in voids] == sorted(containers)
    for entry in voids:
        assert entry.object_type == "Container"
        assert entry.reason == REASON
        assert entry.before["stage"] == "EXPECTED"
        assert entry.after["stage"] == "VOID"
        assert entry.after["vessel_visit"] == voyage.pk
    # Xem trước sau khi hủy vẫn trả, kèm `cancelled_at`; mọi số bằng 0.
    after = impact(admin, voyage)
    assert after["cancelled_at"] is not None
    assert after["version"] == version + 1
    assert numbers(after) == ZERO_IMPACT


def test_io_approved_plan_cancels_released_keeps_started_and_done(
    voyage,
    admin,
    operator,
):
    """Kế hoạch đã duyệt: lệnh `RELEASED` hủy; `IN_PROGRESS` và `DONE` giữ. Lượt của
    lệnh đang làm giữ `EXPECTED` (`kept_container_count` 1). D3 vẫn không hủy được kế
    hoạch đã duyệt."""
    plan = pending_plan(voyage, 1, 2, 3)
    head, middle, tail = plan_orders(plan)
    ok(approve(admin, plan))
    ok(act(operator, started(operator, view(head.pk)), "complete"))
    started(operator, view(middle.pk))
    statuses = {row.pk: view(row.pk).status.value for row in (head, middle, tail)}
    assert statuses == {
        head.pk: "DONE",
        middle.pk: "IN_PROGRESS",
        tail.pk: "RELEASED",
    }
    plan.refresh_from_db()
    assert plan.status == "APPROVED"
    # D3 "Hủy kế hoạch" vẫn 409 với kế hoạch đã duyệt.
    refused(
        post(admin, f"/api/vessel-plans/{plan.code}/cancel", {"reason": REASON}),
        ErrorCode.INVALID_TRANSITION,
    )
    middle_claim = SlotClaim.objects.get(holder_order_id=middle.pk)
    assert numbers(impact(admin, voyage)) == {
        "plan_count": 1,
        "cancel_order_count": 1,
        "kept_order_count": 1,
        "container_count": 1,
        "kept_container_count": 1,
        "open_gate_count": 0,
    }

    body = ok(cancel_visit(admin, voyage))

    assert body["order_count"] == TWO
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    statuses = {row.pk: view(row.pk).status.value for row in (head, middle, tail)}
    assert statuses == {
        head.pk: "DONE",
        middle.pk: "IN_PROGRESS",
        tail.pk: "CANCELLED",
    }
    assert not SlotClaim.objects.filter(holder_order_id=tail.pk).exists()
    assert SlotClaim.objects.get(holder_order_id=middle.pk) == middle_claim
    assert (stage(head.container_id), stage(middle.container_id)) == (
        "IN_YARD",
        "EXPECTED",
    )
    assert stage(tail.container_id) == "VOID"
    [entry] = entries("VESSEL_VISIT_CANCEL", voyage.pk)
    assert entry.after["cancelled_count"] == 1
    assert entry.after["voided_count"] == 1
    assert entry.after["kept_container_count"] == 1
    [plan_entry] = entries("VESSEL_PLAN_CANCEL", plan.pk)
    assert plan_entry.before == {"status": "APPROVED"}


def test_io_replacement_is_cancelled_before_the_plan_it_replaces(voyage, admin, rtg):
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)
    plan.refresh_from_db()
    assert (plan.status, replacement.status) == ("APPROVED", "PENDING_APPROVAL")
    assert replacement_of(plan) == replacement
    assert numbers(impact(admin, voyage))["plan_count"] == TWO

    ok(cancel_visit(admin, voyage))

    plan.refresh_from_db()
    replacement.refresh_from_db()
    assert (plan.status, replacement.status) == ("CANCELLED", "CANCELLED")
    assert all(row.status == "CANCELLED" for row in plan_orders(plan))
    assert all(row.status == "CANCELLED" for row in plan_orders(replacement))
    cancels = entries("VESSEL_PLAN_CANCEL")
    assert [entry.object_id for entry in cancels] == [replacement.pk, plan.pk]
    assert all(entry.reason == REASON for entry in cancels)
    [entry] = entries("VESSEL_VISIT_CANCEL", voyage.pk)
    assert entry.after["plan_count"] == TWO
    assert entry.after["cancelled_count"] == FOUR
    assert entry.after["voided_count"] == TWO


def test_io_computing_plan_is_cancelled_and_its_late_job_is_superseded(voyage, admin):
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    assert plan.status == "COMPUTING"
    job = plan_job(plan)

    ok(cancel_visit(admin, voyage))

    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    [row] = plan_orders(plan)
    assert row.status == "CANCELLED"
    assert stage(row.container_id) == "VOID"
    result = apply_plan(plan, expire_job(plan))
    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    job.refresh_from_db()
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"


def test_expected_visit_with_an_order_outside_the_plans_is_kept(voyage, admin):
    box = discharge_box(1, voyage)
    WorkOrder.objects.create(
        code="L-900001",
        kind="YARD_IN",
        container=box,
        status="PLANNING",
        origin="GATE",
    )
    preview = numbers(impact(admin, voyage))
    assert (preview["container_count"], preview["kept_container_count"]) == (0, 1)

    ok(cancel_visit(admin, voyage))

    assert stage(box.pk) == "EXPECTED"
    [entry] = entries("VESSEL_VISIT_CANCEL", voyage.pk)
    assert (entry.after["voided_count"], entry.after["kept_container_count"]) == (0, 1)


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_io_cancel_without_reason_writes_nothing(voyage, admin, reason):
    pending_plan(voyage, 1)
    before = snapshot()

    refused(cancel_visit(admin, voyage, reason), ErrorCode.REASON_REQUIRED)

    assert snapshot() == before


def test_io_cancelling_twice_is_409_already_cancelled(voyage, admin):
    voyage.refresh_from_db()
    old_version = voyage.version
    ok(cancel_visit(admin, voyage))
    before = snapshot()

    for version in (None, old_version):
        body = refused(
            cancel_visit(admin, voyage, version=version),
            ErrorCode.INVALID_TRANSITION,
        )
        assert body["message"] == CANCELLED

    assert snapshot() == before


def test_io_stale_version_is_409_and_writes_nothing(voyage, admin):
    pending_plan(voyage, 1)
    voyage.refresh_from_db()
    before = snapshot()

    refused(
        cancel_visit(admin, voyage, version=voyage.version + 1),
        ErrorCode.STALE_VERSION,
    )

    assert snapshot() == before


def test_io_open_gate_transaction_blocks_the_cancel(admin):
    """Còn giao dịch hạ hàng xuất đang chờ duyệt với container chờ vào: 409, không ghi
    gì; xem trước nêu số giao dịch."""
    visit = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(days=1)),
    )
    customer = client_for(Role.CUSTOMER)
    response = post(
        customer,
        "/api/gate-transactions",
        {
            "kind": "EXPORT_DROP",
            "container_number": "TCXU0759543",
            "cargo_kind": "GP",
            "vessel_visit_id": visit.pk,
            "booking_no": "BK-001",
            "declaration_no": "TK-123",
            "vgm_kg": 24_000,
            "seal_no": "SL-01",
            "expected_date": NOW.date().isoformat(),
        },
    )
    assert ok(response)["status"] == "PENDING"
    assert numbers(impact(admin, visit)) == {
        "plan_count": 0,
        "cancel_order_count": 0,
        "kept_order_count": 0,
        "container_count": 1,
        "kept_container_count": 0,
        "open_gate_count": 1,
    }
    before = snapshot()

    body = refused(cancel_visit(admin, visit), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        f"Chuyến {CODE} còn 1 giao dịch cổng chưa xong; từ chối hoặc chờ xe vào "
        "trước khi hủy chuyến."
    )
    assert snapshot() == before


def _cancel_core(visit: VesselVisit) -> DomainError:
    """Gọi thẳng hàm lõi (trong transaction) và trả lỗi nó ném."""
    visit.refresh_from_db()
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    with pytest.raises(DomainError) as caught, transaction.atomic():
        services.cancel_vessel_visit_core(actor, visit.pk, visit.version, REASON)
    return caught.value


def test_new_expected_visit_after_prelock_is_conflict_retry(voyage, monkeypatch):
    """Lượt `EXPECTED` mới xuất hiện sau lần đọc không khóa (bước 2): 409
    `CONFLICT_RETRY`, không ghi gì."""
    box = discharge_box(1, voyage)
    real = services.containers_services.expected_visit_ids
    calls: list[int] = []

    def first_read_misses_the_box(visit_id: int) -> list[int]:
        calls.append(visit_id)
        found = real(visit_id)
        return [pk for pk in found if pk != box.pk] if len(calls) == 1 else found

    monkeypatch.setattr(
        services.containers_services,
        "expected_visit_ids",
        first_read_misses_the_box,
    )
    before = snapshot()

    error = _cancel_core(voyage)

    assert error.code == ErrorCode.CONFLICT_RETRY
    assert len(calls) == TWO
    assert snapshot() == before
    assert stage(box.pk) == "EXPECTED"


def test_new_live_plan_after_prelock_is_conflict_retry(voyage, monkeypatch):
    """Kế hoạch còn sống mới xuất hiện sau khi khóa tập kế hoạch: 409
    `CONFLICT_RETRY`, không ghi gì."""
    plan = pending_plan(voyage, 1)
    real = services.lock_vessel_visit_plans

    def lock_without_the_plan(visit_id: int, **kwargs: Any) -> set[int]:
        return set(real(visit_id, **kwargs)) - {plan.pk}

    monkeypatch.setattr(services, "lock_vessel_visit_plans", lock_without_the_plan)
    before = snapshot()

    error = _cancel_core(voyage)

    assert error.code == ErrorCode.CONFLICT_RETRY
    assert snapshot() == before
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


def test_io_unknown_visit_is_404(admin):
    refused(
        post(admin, f"{URL}/999999999/cancel", {"version": 1, "reason": REASON}),
        ErrorCode.NOT_FOUND,
    )
    refused(admin.get(f"{URL}/999999999/cancel-impact"), ErrorCode.NOT_FOUND)


def test_io_cancel_is_idempotent(voyage, admin):
    pending_plan(voyage, 1)
    key = str(uuid4())

    first = ok(cancel_visit(admin, voyage, key=key))
    voyage.refresh_from_db()
    second = ok(cancel_visit(admin, voyage, version=voyage.version - 1, key=key))

    assert first == second
    assert len(entries("VESSEL_VISIT_CANCEL", voyage.pk)) == 1


@pytest.mark.parametrize("role", OTHER_ROLES, ids=str)
def test_io_only_dispatcher_admin_can_preview_or_cancel(voyage, role):
    client = client_for(role)
    before = snapshot()

    preview = client.get(f"{URL}/{voyage.pk}/cancel-impact")
    response = cancel_visit(client, voyage)

    assert preview.status_code == HTTPStatus.FORBIDDEN
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert snapshot() == before


# ---------------------------------------------------------------------------
# Luật thuần.
# ---------------------------------------------------------------------------


def test_visit_cancel_allows_every_live_plan_but_not_finished_ones():
    assert {status for status in PlanStatus if rules.visit_cancel_allows(status)} == {
        PlanStatus.COMPUTING,
        PlanStatus.PENDING_APPROVAL,
        PlanStatus.APPROVED,
    }


def test_plan_cancel_sequence_puts_replacements_first():
    plans = [
        rules.PlanToCancel(id=5, supersedes_id=None),
        rules.PlanToCancel(id=9, supersedes_id=5),
        rules.PlanToCancel(id=3, supersedes_id=None),
        rules.PlanToCancel(id=7, supersedes_id=3),
    ]

    assert rules.plan_cancel_sequence(plans) == [7, 9, 3, 5]


def test_visit_cancel_error_messages():
    assert rules.visit_cancel_error(CODE, cancelled=False, open_gate_count=0) is None
    assert (
        rules.visit_cancel_error(CODE, cancelled=True, open_gate_count=2) == CANCELLED
    )
    assert rules.visit_cancel_error(CODE, cancelled=False, open_gate_count=2) == (
        f"Chuyến {CODE} còn 2 giao dịch cổng chưa xong; từ chối hoặc chờ xe vào "
        "trước khi hủy chuyến."
    )
