"""Sửa dòng, tính lại và hủy kế hoạch tàu (story 6.3 phần A).

Phủ ma trận I/O: sửa dòng (lý do, `NO_FEASIBLE_SLOT`, sai trạng thái, `version` cũ),
bộ chọn ô của dòng dỡ (container chưa vào bãi), tính lại (dòng sửa tay giữ ô, job mới
hiện hành, áp dụng sau tính lại, job cũ áp dụng muộn, không có dòng), hủy kế hoạch
(`PENDING_APPROVAL`, `COMPUTING`, luật AD-6 của helper hủy lệnh), `cancel_count`, quyền
403 qua API và idempotency. Gọi API qua `django.test.Client` (chuỗi middleware thật);
kế hoạch dựng bằng các hàm lõi của import danh sách dỡ/xếp (`tests/plans.py`). Bất
biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.vessel_plan import ListKind
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import vn
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import DONE
from mis.operations.tests.orders import IN_PROGRESS
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import view
from mis.operations.tests.plans import REASON as IMPORT_REASON
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.optimization.models import OptimizationJob
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

URL = "/api/vessel-plans"
REASON = "Ô gợi ý sát lối đi của RTG"
OTHER_ROLES = [Role.MANAGER, Role.GATE, Role.RTG_OPERATOR, Role.CUSTOMER]
THREE = 3
NEW_SLOT = "F7-5-1-1"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage():
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def admin() -> Client:
    return client_for(Role.DISPATCHER_ADMIN)


def load_box(serial: int, voyage):
    """Một lượt hàng xuất chưa vào bãi của chuyến (dòng xếp: lệnh `LOAD` bị giữ)."""
    return create_container(container_number(serial, "MSC"), vessel_visit=voyage)


def pending_plan(voyage, *serials: int, load: int | None = None) -> VesselPlan:
    """Kế hoạch đã áp dụng job hết hạn (dự phòng): lệnh dỡ `PENDING_APPROVAL` ở
    F7-1-1-1, F7-1-2-1, F7-1-3-1… theo thứ tự; tùy chọn thêm một lệnh xếp bị giữ."""
    plan = make_plan(
        voyage,
        [discharge_box(serial, voyage) for serial in serials],
        load=[] if load is None else [load_box(load, voyage)],
    )
    apply_plan(plan, expire_job(plan))
    plan.refresh_from_db()
    return plan


def discharge_rows(plan: VesselPlan) -> list[WorkOrder]:
    return [order for order in plan_orders(plan) if order.kind == "DISCHARGE"]


def target_code(order: WorkOrder) -> str | None:
    slot = view(order.pk).target
    return None if slot is None else slot.code


def item_path(plan: VesselPlan, order: WorkOrder, suffix: str) -> str:
    return f"{URL}/{plan.code}/items/{order.pk}/{suffix}"


def retarget_item(  # noqa: PLR0913 (tham số của một lời gọi API, gọi bằng tên)
    client: Client,
    plan: VesselPlan,
    order: WorkOrder,
    target: str = NEW_SLOT,
    *,
    reason: str | None = REASON,
    version: int | None = None,
    key: str | None = None,
):
    body = {
        "target": target,
        "version": order.version if version is None else version,
        "reason": reason,
    }
    return post(client, item_path(plan, order, "retarget"), body, key)


def recompute(client: Client, plan: VesselPlan, reason: str | None = None, key=None):
    return post(client, f"{URL}/{plan.code}/recompute", {"reason": reason}, key)


def cancel(client: Client, plan: VesselPlan, reason: str | None = REASON, key=None):
    return post(client, f"{URL}/{plan.code}/cancel", {"reason": reason}, key)


def entries(action: str, object_id: int) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action=action, object_id=object_id).order_by("pk"),
    )


def tiny_import_yard(stack_height: int) -> None:
    """Bãi nhập chỉ còn một chồng `F7-1-1` cao `stack_height` tier."""
    Block.objects.filter(code__in=["F8", "F9", "H7", "H8", "H9"]).delete()
    Block.objects.filter(code="F7").update(
        rows=1,
        bays=1,
        tiers=stack_height,
        tier_limit=stack_height,
    )


# ---------------------------------------------------------------------------
# Sửa dòng.
# ---------------------------------------------------------------------------


def test_io_retarget_moves_the_claim_and_makes_the_row_manual(
    voyage,
    admin,
    monkeypatch,
):
    plan = pending_plan(voyage, 1, 2, 3)
    head = discharge_rows(plan)[0]
    assert head.target_source == "FALLBACK"
    assert head.current_job_id is not None
    old_code = target_code(head)

    later = vn(30, 10, 25)
    freeze(monkeypatch, later)

    body = ok(retarget_item(admin, plan, head))

    assert body["id"] == head.pk
    assert body["target"]["code"] == NEW_SLOT
    assert body["target_source"] == "MANUAL"
    assert body["version"] == head.version + 1
    head.refresh_from_db()
    assert head.status == "PENDING_APPROVAL"
    assert head.target_source == "MANUAL"
    # `_set_target` bỏ job hiện hành của lệnh: job sau không ghi đè dòng này.
    assert head.current_job_id is None
    assert reserved_at(old_code) is None
    assert reserved_at(NEW_SLOT).holder_order_id == head.pk
    [entry] = entries("WORK_ORDER_RETARGET", head.pk)
    assert entry.reason == REASON
    assert entry.after["plan_code"] == plan.code
    assert entry.after["target"] == NEW_SLOT
    plan.refresh_from_db()
    assert plan.updated_at == later
    # AC: chi tiết thấy dòng MANUAL, ô mới, `edited_count` tăng 1.
    detail = ok(admin.get(f"{URL}/{plan.code}"))
    assert detail["summary"]["edited_count"] == 1
    assert detail["items"][0]["target"]["code"] == NEW_SLOT
    assert detail["items"][0]["target_source"] == "MANUAL"


def test_retarget_again_of_a_manual_row_keeps_no_job(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    ok(retarget_item(admin, plan, row))
    row.refresh_from_db()
    # Dữ liệu cũ: dòng MANUAL vẫn còn trỏ job (vd. trước khi có luật này).
    WorkOrder.objects.filter(pk=row.pk).update(current_job_id=plan.current_job_id)
    row.refresh_from_db()

    ok(retarget_item(admin, plan, row, "F7-6-1-1"))

    row.refresh_from_db()
    assert row.target_source == "MANUAL"
    assert row.current_job_id is None
    assert target_code(row) == "F7-6-1-1"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_io_retarget_without_reason_writes_nothing(voyage, admin, reason):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    before = written()

    refused(retarget_item(admin, plan, row, reason=reason), ErrorCode.REASON_REQUIRED)

    assert written() == before


def test_retarget_with_a_too_long_reason_is_422_on_reason(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)

    body = refused(
        retarget_item(admin, plan, row, reason="x" * 501),
        ErrorCode.VALIDATION_ERROR,
    )

    assert "reason" in body["fields"]


def test_io_retarget_of_a_no_feasible_slot_row_clears_the_warning(voyage, admin):
    tiny_import_yard(stack_height=2)
    plan = pending_plan(voyage, 1, 2, 3)
    last = discharge_rows(plan)[-1]
    assert last.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    Block.objects.filter(code="F7").update(tiers=3, tier_limit=3)

    body = ok(retarget_item(admin, plan, last, "F7-1-1-3"))

    assert body["issue"] is None
    assert body["target"]["code"] == "F7-1-1-3"
    last.refresh_from_db()
    assert last.blocked_reason in ({}, None)
    assert reserved_at("F7-1-1-3").holder_order_id == last.pk
    [entry] = entries("WORK_ORDER_RETARGET", last.pk)
    assert entry.after["blocked_reason"] == {}
    assert ok(admin.get(f"{URL}/{plan.code}"))["summary"]["warning_count"] == 0


def test_io_retarget_of_a_computing_plan_is_refused(voyage, admin):
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    [row] = plan_orders(plan)
    before = written()

    body = refused(retarget_item(admin, plan, row), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        "Chỉ sửa được dòng của kế hoạch đang chờ duyệt hoặc đã duyệt."
    )
    assert written() == before


def test_io_retarget_of_a_cancelled_plan_is_refused(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    VesselPlan.objects.filter(pk=plan.pk).update(status="CANCELLED")

    refused(retarget_item(admin, plan, row), ErrorCode.INVALID_TRANSITION)


def test_io_retarget_of_a_load_row_is_refused(voyage, admin):
    plan = pending_plan(voyage, 1, load=9)
    load = next(order for order in plan_orders(plan) if order.kind == "LOAD")

    refused(retarget_item(admin, plan, load), ErrorCode.INVALID_TRANSITION)


def test_io_retarget_with_a_stale_version_is_refused(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    before = written()

    refused(
        retarget_item(admin, plan, row, version=row.version - 1),
        ErrorCode.STALE_VERSION,
    )

    assert written() == before


def test_retarget_keeps_the_errors_of_retarget_core(voyage, admin):
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)

    refused(
        retarget_item(admin, plan, head, target_code(tail)),
        ErrorCode.SLOT_TAKEN,
    )
    body = refused(
        retarget_item(admin, plan, head, "F7-1-1-99"),
        ErrorCode.VALIDATION_ERROR,
    )
    assert "target" in body["fields"]


def test_retarget_of_an_order_outside_the_plan_is_404(voyage, admin):
    plan = pending_plan(voyage, 1)
    other = pending_plan(voyage, 2)
    [stranger] = discharge_rows(other)

    refused(retarget_item(admin, plan, stranger), ErrorCode.NOT_FOUND)
    refused(
        post(
            admin,
            f"{URL}/KH-999999/items/{stranger.pk}/retarget",
            {"target": NEW_SLOT, "version": stranger.version, "reason": REASON},
        ),
        ErrorCode.NOT_FOUND,
    )


def test_retarget_is_idempotent(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    key = "5f0c1a7e-0000-4000-8000-000000000001"

    first = ok(retarget_item(admin, plan, row, key=key))
    second = ok(retarget_item(admin, plan, row, key=key))

    assert first == second
    assert len(entries("WORK_ORDER_RETARGET", row.pk)) == 1


# ---------------------------------------------------------------------------
# Bộ chọn ô của dòng dỡ.
# ---------------------------------------------------------------------------


def test_io_plan_item_slots_evaluate_a_container_not_in_the_yard(voyage, admin):
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)

    body = ok(admin.get(item_path(plan, head, "target-slots?block=f7&bay=1")))

    assert set(body) == {
        "container",
        "block_code",
        "bay",
        "rows",
        "tiers",
        "tier_limit",
        "slots",
    }
    label = view(head.pk)
    assert body["container"]["id"] == label.container_id
    assert set(body["container"]) == {"id", "number", "number_display"}
    assert body["block_code"] == "F7"
    slots = {slot["slot"]["code"]: slot for slot in body["slots"]}
    # Ô cũ của chính lệnh coi như trống và đạt; không có ô nguồn.
    own = slots["F7-1-1-1"]
    assert (own["state"], own["eligible"]) == ("EMPTY", True)
    taken = slots[target_code(tail)]
    assert taken["state"] == "RESERVED"
    assert not taken["eligible"]
    assert "SOURCE" not in {slot["state"] for slot in body["slots"]}


def test_plan_item_slot_check(voyage, admin):
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)

    own = ok(admin.get(item_path(plan, head, "target-slots/check?slot=f7-1-1-1")))
    taken = ok(
        admin.get(
            item_path(plan, head, f"target-slots/check?slot={target_code(tail)}"),
        ),
    )

    assert (own["state"], own["eligible"]) == ("EMPTY", True)
    assert taken["eligible"] is False
    assert taken["violations"][0]["code"] == "HC-1"
    body = refused(
        admin.get(item_path(plan, head, "target-slots/check?slot=khong-phai-o")),
        ErrorCode.VALIDATION_ERROR,
    )
    assert "slot" in body["fields"]


def test_plan_item_slots_refuse_a_wrong_block_or_bay(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)

    block = refused(
        admin.get(item_path(plan, row, "target-slots?block=Z9&bay=1")),
        ErrorCode.VALIDATION_ERROR,
    )
    bay = refused(
        admin.get(item_path(plan, row, "target-slots?block=F7&bay=99")),
        ErrorCode.VALIDATION_ERROR,
    )

    assert "block" in block["fields"]
    assert "bay" in bay["fields"]


def test_plan_item_slots_refuse_rows_that_are_not_editable(voyage, admin):
    plan = pending_plan(voyage, 1, load=9)
    load = next(order for order in plan_orders(plan) if order.kind == "LOAD")
    computing = make_plan(voyage, [discharge_box(2, voyage)])
    [planning] = plan_orders(computing)
    other = pending_plan(voyage, 3)
    [stranger] = discharge_rows(other)

    refused(
        admin.get(item_path(plan, load, "target-slots?block=F7&bay=1")),
        ErrorCode.INVALID_TRANSITION,
    )
    refused(
        admin.get(item_path(computing, planning, "target-slots/check?slot=F7-1-1-1")),
        ErrorCode.INVALID_TRANSITION,
    )
    refused(
        admin.get(item_path(plan, stranger, "target-slots?block=F7&bay=1")),
        ErrorCode.NOT_FOUND,
    )


def test_order_slot_picker_of_epic_4_still_refuses_a_container_not_in_yard(voyage):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)

    with pytest.raises(DomainError) as caught:
        yard_services.evaluate_order_slots(
            row.pk,
            row.container_id,
            "F7",
            1,
            leaving=False,
        )

    assert caught.value.code is ErrorCode.INVALID_TRANSITION


# ---------------------------------------------------------------------------
# Tính lại.
# ---------------------------------------------------------------------------


def test_io_recompute_releases_unedited_rows_and_starts_a_new_job(voyage, admin):
    plan = pending_plan(voyage, 1, 2, 3)
    head, middle, tail = discharge_rows(plan)
    old_job = plan_job(plan)
    ok(retarget_item(admin, plan, head))
    head.refresh_from_db()

    body = ok(recompute(admin, plan, "Bãi vừa trống thêm"))

    assert body["status"] == "COMPUTING"
    assert body["job_deadline"] is not None
    plan.refresh_from_db()
    assert plan.status == "COMPUTING"
    new_job = plan_job(plan)
    assert new_job.pk != old_job.pk
    assert new_job.kind == "VESSEL_BATCH"
    assert new_job.subject_kind == "VESSEL_PLAN"
    numbers = [
        entry["container_number"] for entry in new_job.payload["request"]["place"]
    ]
    assert numbers == [
        WorkOrder.objects.get(pk=order.pk).container.number for order in (middle, tail)
    ]
    for order in (middle, tail):
        version = order.version
        order.refresh_from_db()
        assert order.status == "PENDING_APPROVAL"
        assert order.target_block_id is None
        assert order.target_source is None
        assert order.current_job_id == new_job.pk
        assert order.version == version + 1
        assert not SlotClaim.objects.filter(holder_order_id=order.pk).exists()
    # Dòng sửa tay giữ ô.
    kept = WorkOrder.objects.get(pk=head.pk)
    assert target_code(kept) == NEW_SLOT
    assert kept.current_job_id is None
    assert kept.version == head.version
    [entry] = entries("VESSEL_PLAN_RECOMPUTE", plan.pk)
    assert entry.actor_kind == "USER"
    assert entry.before == {"status": "PENDING_APPROVAL"}
    assert entry.after == {
        "status": "COMPUTING",
        "job_code": new_job.code,
        "recompute_count": 2,
    }
    assert entry.reason == "Bãi vừa trống thêm"


def test_io_applying_the_new_job_places_the_unedited_rows_again(voyage, admin):
    """AC: kế hoạch vừa tính lại; worker áp dụng job mới thì kế hoạch về
    `PENDING_APPROVAL`, mọi dòng không sửa tay có ô, dòng sửa tay không đổi."""
    plan = pending_plan(voyage, 1, 2, 3)
    head = discharge_rows(plan)[0]
    ok(retarget_item(admin, plan, head))
    ok(recompute(admin, plan))
    head.refresh_from_db()
    released = {order.pk: order.version for order in discharge_rows(plan)[1:]}

    result = apply_plan(plan, expire_job(plan))

    assert result is not None
    assert result.outcome is services.ApplyOutcome.PLAN_APPLIED
    assert (result.placed_count, result.unplaced_count) == (2, 0)
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    for order in discharge_rows(plan)[1:]:
        assert order.status == "PENDING_APPROVAL"
        assert order.target_source == "FALLBACK"
        assert target_code(order) is not None
        assert order.version == released[order.pk] + 1
        assert reserved_at(target_code(order)).holder_order_id == order.pk
    kept = WorkOrder.objects.get(pk=head.pk)
    assert target_code(kept) == NEW_SLOT
    assert kept.target_source == "MANUAL"
    assert kept.version == head.version
    codes = [target_code(order) for order in discharge_rows(plan)]
    assert len(set(codes)) == THREE
    # Dòng chờ duyệt không chuyển trạng thái: không có nhật ký đổi trạng thái mới.
    for order in discharge_rows(plan)[1:]:
        assert len(entries("WORK_ORDER_STATUS", order.pk)) == 1


def test_recompute_then_no_slot_marks_the_row_without_changing_status(voyage, admin):
    tiny_import_yard(stack_height=2)
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)
    # Một lượt khác chiếm chồng duy nhất sau khi dòng nhả ô: lần tính lại không còn ô.
    ok(recompute(admin, plan))
    for serial, code in ((51, "F7-1-1-1"), (52, "F7-1-1-2")):
        intruder = create_container(
            container_number(serial),
            stage="IN_YARD",
            direction="IMPORT",
        )
        create_claim(intruder, code)

    result = apply_plan(plan, expire_job(plan))

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (0, 2)
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    for order in (head, tail):
        order.refresh_from_db()
        assert order.status == "PENDING_APPROVAL"
        assert order.target_block_id is None
        assert order.blocked_reason["code"] == "NO_FEASIBLE_SLOT"


def test_recompute_clears_no_feasible_slot_and_retries_that_row(voyage, admin):
    tiny_import_yard(stack_height=2)
    plan = pending_plan(voyage, 1, 2, 3)
    last = discharge_rows(plan)[-1]
    assert last.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    Block.objects.filter(code="F7").update(tiers=3, tier_limit=3)

    ok(recompute(admin, plan))

    last.refresh_from_db()
    assert last.blocked_reason in ({}, None)
    assert last.current_job_id == plan_job(plan).pk
    apply_plan(plan, expire_job(plan))
    assert all(target_code(order) for order in discharge_rows(plan))


def test_io_late_old_job_is_only_marked_superseded(voyage, admin):
    plan = pending_plan(voyage, 1, 2)
    old_job = plan_job(plan)
    ok(recompute(admin, plan))
    # Job cũ chưa áp dụng (vd. worker chậm): áp dụng muộn chỉ đánh dấu SUPERSEDED_JOB.
    OptimizationJob.objects.filter(pk=old_job.pk).update(
        applied_at=None,
        apply_result=None,
    )
    before = written()

    result = apply_plan(plan, old_job)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    after = written()
    assert after["orders"] == before["orders"]
    assert after["claims"] == before["claims"]
    plan.refresh_from_db()
    assert plan.status == "COMPUTING"


def test_io_recompute_without_rows_is_refused(voyage, admin):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    ok(retarget_item(admin, plan, row))
    jobs = OptimizationJob.objects.count()
    before = written()

    body = refused(recompute(admin, plan), ErrorCode.INVALID_TRANSITION)

    assert "sửa tay" in body["message"]
    assert written() == before
    assert OptimizationJob.objects.count() == jobs


def test_recompute_of_a_load_only_plan_is_refused(voyage, admin):
    plan = make_plan(voyage, [], load=[load_box(9, voyage)])
    assert plan.status == "PENDING_APPROVAL"

    refused(recompute(admin, plan), ErrorCode.INVALID_TRANSITION)

    assert OptimizationJob.objects.count() == 0


def test_recompute_of_a_computing_plan_is_refused(voyage, admin):
    plan = make_plan(voyage, [discharge_box(1, voyage)])

    refused(recompute(admin, plan), ErrorCode.INVALID_TRANSITION)
    refused(
        post(admin, f"{URL}/KH-999999/recompute", {}),
        ErrorCode.NOT_FOUND,
    )


def test_recompute_reason_is_optional_but_checked(voyage, admin):
    plan = pending_plan(voyage, 1)

    body = refused(recompute(admin, plan, "x" * 501), ErrorCode.VALIDATION_ERROR)
    assert "reason" in body["fields"]
    ok(recompute(admin, plan))

    [entry] = entries("VESSEL_PLAN_RECOMPUTE", plan.pk)
    assert entry.reason == ""


def test_recompute_is_idempotent(voyage, admin):
    plan = pending_plan(voyage, 1)
    key = "5f0c1a7e-0000-4000-8000-000000000002"

    first = ok(recompute(admin, plan, key=key))
    second = ok(recompute(admin, plan, key=key))

    assert first == second
    assert len(entries("VESSEL_PLAN_RECOMPUTE", plan.pk)) == 1


def test_manual_row_resting_on_a_released_row_is_blocked(voyage, admin):
    """Dòng sửa tay tựa lên ô của một dòng vừa nhả (tính lại): mất chỗ tựa, nhận
    `HC_2` như `retarget_core`."""
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)
    ok(retarget_item(admin, plan, tail, "F7-1-1-2"))

    ok(recompute(admin, plan))

    tail.refresh_from_db()
    assert tail.target_source == "MANUAL"
    assert tail.blocked_reason["code"] == "HC_2"
    head.refresh_from_db()
    assert head.blocked_reason in ({}, None)


# ---------------------------------------------------------------------------
# Hủy kế hoạch.
# ---------------------------------------------------------------------------


def test_io_cancel_a_pending_plan_cancels_every_order_and_frees_the_slots(
    voyage,
    admin,
):
    plan = pending_plan(voyage, 1, 2, load=9)
    orders = plan_orders(plan)
    assert ok(admin.get(f"{URL}/{plan.code}"))["cancel_count"] == THREE

    body = ok(cancel(admin, plan))

    assert body["status"] == "CANCELLED"
    assert body["cancel_count"] == 0
    assert body["items"] == []
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    for order in orders:
        order.refresh_from_db()
        assert order.status == "CANCELLED"
        [entry] = entries("WORK_ORDER_CANCEL", order.pk)
        assert entry.reason == REASON
    # AC: không còn claim RESERVED nào của lệnh thuộc kế hoạch.
    assert not SlotClaim.objects.filter(
        holder_order_id__in=[order.pk for order in orders],
    ).exists()
    [entry] = entries("VESSEL_PLAN_CANCEL", plan.pk)
    assert entry.actor_kind == "USER"
    assert entry.before == {"status": "PENDING_APPROVAL"}
    assert entry.after == {"status": "CANCELLED", "cancelled_count": THREE}
    assert entry.reason == REASON


@pytest.mark.parametrize("reason", [None, ""])
def test_io_cancel_without_reason_writes_nothing(voyage, admin, reason):
    plan = pending_plan(voyage, 1)
    before = written()

    refused(cancel(admin, plan, reason), ErrorCode.REASON_REQUIRED)

    assert written() == before
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


def test_io_cancel_a_computing_plan_supersedes_its_job(voyage, admin):
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    job = plan_job(plan)

    ok(cancel(admin, plan))

    [row] = plan_orders(plan)
    assert row.status == "CANCELLED"
    assert row.current_job_id is None
    result = apply_plan(plan, expire_job(plan))
    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    job.refresh_from_db()
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"
    row.refresh_from_db()
    assert row.status == "CANCELLED"


@pytest.mark.parametrize("status", ["APPROVED", "CANCELLED", "SUPERSEDED"])
def test_cancel_of_a_finished_plan_is_refused(voyage, admin, status):
    plan = pending_plan(voyage, 1)
    VesselPlan.objects.filter(pk=plan.pk).update(status=status)
    before = written()

    refused(cancel(admin, plan), ErrorCode.INVALID_TRANSITION)

    assert written() == before
    assert ok(admin.get(f"{URL}/{plan.code}"))["cancel_count"] == 0


def test_cancel_is_idempotent(voyage, admin):
    plan = pending_plan(voyage, 1)
    key = "5f0c1a7e-0000-4000-8000-000000000003"

    first = ok(cancel(admin, plan, key=key))
    second = ok(cancel(admin, plan, key=key))

    assert first == second
    assert len(entries("VESSEL_PLAN_CANCEL", plan.pk)) == 1
    refused(
        post(admin, f"{URL}/KH-999999/cancel", {"reason": REASON}),
        ErrorCode.NOT_FOUND,
    )


def test_io_cancel_helper_follows_ad6(voyage):
    """Luật hủy AD-6 (dùng lại ở story 6.6): lệnh `RELEASED` và `SUSPENDED` từ
    `RELEASED` bị hủy; `SUSPENDED` từ `IN_PROGRESS`, `IN_PROGRESS` và `DONE` giữ
    nguyên."""
    # Mỗi lệnh đang làm một RTG riêng (một RTG chỉ làm một lệnh một lúc).
    create_equipment("RTG-07", blocks=("F5",))
    create_equipment("RTG-03", blocks=("F4",))
    create_equipment("RTG-06", blocks=("F6",))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    done = move_to(
        actor,
        transfer(actor, 15, "F5-35-1-1", "F5-30-1-1"),
        IN_PROGRESS,
        DONE,
    )
    released = transfer(actor, 11, "F5-31-1-1", "F5-26-1-1")
    paused = move_to(actor, transfer(actor, 12, "F5-32-1-1", "F5-27-1-1"), SUSPENDED)
    busy_paused = move_to(
        actor,
        transfer(actor, 13, "F4-33-1-1", "F4-28-1-1"),
        IN_PROGRESS,
        SUSPENDED,
    )
    busy = move_to(actor, transfer(actor, 14, "F6-34-1-1", "F6-29-1-1"), IN_PROGRESS)
    assert (paused.suspended_from, busy_paused.suspended_from) == (
        RELEASED,
        IN_PROGRESS,
    )
    plan = make_plan(voyage, [], load=[load_box(9, voyage)])
    ids = [order.id for order in (released, paused, busy_paused, busy, done)]
    WorkOrder.objects.filter(pk__in=ids).update(vessel_plan=plan)
    assert services.get_vessel_plan(plan.code).cancel_count == THREE

    count = run(lambda: services._cancel_plan_orders(actor, plan, REASON))  # noqa: SLF001

    assert count == THREE
    statuses = {order_id: view(order_id).status.value for order_id in ids}
    assert statuses == {
        released.id: "CANCELLED",
        paused.id: "CANCELLED",
        busy_paused.id: "SUSPENDED",
        busy.id: "IN_PROGRESS",
        done.id: "DONE",
    }
    assert reserved_at("F5-26-1-1") is None
    assert reserved_at("F5-27-1-1") is None
    assert reserved_at("F4-28-1-1") is not None
    assert reserved_at("F6-29-1-1") is not None


# ---------------------------------------------------------------------------
# Chi tiết và quyền.
# ---------------------------------------------------------------------------


def test_detail_has_item_versions_and_cancel_count(voyage, admin):
    plan = pending_plan(voyage, 1, 2, load=9)

    body = ok(admin.get(f"{URL}/{plan.code}"))

    assert body["cancel_count"] == THREE
    for item, order in zip(body["items"], plan_orders(plan), strict=True):
        assert item["version"] == order.version


@pytest.mark.parametrize("role", OTHER_ROLES, ids=str)
def test_only_dispatcher_admin_can_use_the_plan_actions(voyage, role):
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    client = client_for(role)
    before = written()

    responses = [
        client.get(item_path(plan, row, "target-slots?block=F7&bay=1")),
        client.get(item_path(plan, row, "target-slots/check?slot=F7-1-1-1")),
        retarget_item(client, plan, row),
        recompute(client, plan),
        cancel(client, plan),
    ]

    for response in responses:
        refused(response, ErrorCode.PERMISSION_DENIED)
    assert written() == before
    assert S("F7-1-1-1") == view(row.pk).target


# ---------------------------------------------------------------------------
# Lý do ô đích cũ, nhật ký từng dòng, bộ chọn ô với lệnh tạm dừng phía dưới, hủy kế
# hoạch dở dang (review story 6.3 phần A).
# ---------------------------------------------------------------------------

HC_2_BLOCK = {
    "code": "HC_2",
    "params": {"message": "Ô giữ chỗ mất chỗ tựa do lệnh L-0001."},
    "root": None,
}


def test_stacked_rows_recompute_without_blocking_the_upper_row(voyage, admin):
    """(a) Hai dòng không sửa tay chồng nhau: tính lại nhả cả hai, dòng trên không bị
    chặn `HC_2`, `version` + 1, không nhật ký `WORK_ORDER_BLOCK`; áp dụng lại có ô."""
    tiny_import_yard(stack_height=2)
    plan = pending_plan(voyage, 1, 2)
    lower, upper = discharge_rows(plan)
    assert (target_code(lower), target_code(upper)) == ("F7-1-1-1", "F7-1-1-2")

    ok(recompute(admin, plan))

    version = upper.version
    upper.refresh_from_db()
    assert upper.blocked_reason in ({}, None)
    assert upper.version == version + 1
    assert entries("WORK_ORDER_BLOCK", upper.pk) == []
    apply_plan(plan, expire_job(plan))
    detail = ok(admin.get(f"{URL}/{plan.code}"))
    for item in detail["items"]:
        assert item["target"] is not None
        assert item["issue"] is None


def test_stale_hc_reason_is_cleared_by_recompute_and_apply(voyage, admin):
    """(b) Dòng không sửa tay mang `HC_2` cũ: tính lại rồi áp dụng thì hết vấn đề."""
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    WorkOrder.objects.filter(pk=row.pk).update(
        blocked_reason={**HC_2_BLOCK, "root": row.pk},
    )

    ok(recompute(admin, plan))

    row.refresh_from_db()
    assert row.blocked_reason in ({}, None)
    apply_plan(plan, expire_job(plan))
    [item] = ok(admin.get(f"{URL}/{plan.code}"))["items"]
    assert item["target"] is not None
    assert item["issue"] is None


def test_plan_item_retarget_clears_a_stale_hc_reason(voyage, admin):
    """(b) Sửa dòng mang `HC_2` cũ: hết vấn đề, nhật ký sửa ghi trạng thái đã gỡ."""
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    WorkOrder.objects.filter(pk=row.pk).update(
        blocked_reason={**HC_2_BLOCK, "root": row.pk},
    )
    row.refresh_from_db()

    body = ok(retarget_item(admin, plan, row))

    assert body["issue"] is None
    row.refresh_from_db()
    assert row.blocked_reason in ({}, None)
    [entry] = entries("WORK_ORDER_RETARGET", row.pk)
    assert entry.before["blocked_reason"]["code"] == "HC_2"
    assert entry.after["blocked_reason"] == {}
    assert entry.after["plan_code"] == plan.code
    assert entry.after["status"] == "PENDING_APPROVAL"


def test_plan_item_picker_flags_a_slot_above_a_paused_order(voyage, admin):
    """(c) Lệnh tạm dừng giữ chỗ ở F7-20-1-1: ô F7-20-1-2 không đạt, mã
    `ORDER_BLOCKED` nêu mã lệnh đó, cả ở bay lẫn `/check`."""
    create_equipment("RTG-09", blocks=("F7",))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    held = move_to(
        actor,
        create(actor, placed(31, "F7-10-1-1", direction="IMPORT"), "F7-20-1-1").order,
        RELEASED,
        SUSPENDED,
    )
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)

    listed = ok(admin.get(item_path(plan, row, "target-slots?block=F7&bay=20")))
    checked = ok(admin.get(item_path(plan, row, "target-slots/check?slot=F7-20-1-2")))

    cell = next(slot for slot in listed["slots"] if slot["slot"]["code"] == "F7-20-1-2")
    for evaluation in (cell, checked):
        assert evaluation["eligible"] is False
        codes = [item["code"] for item in evaluation["violations"]]
        assert "ORDER_BLOCKED" in codes
        blocked = next(
            item for item in evaluation["violations"] if item["code"] == "ORDER_BLOCKED"
        )
        assert held.code in blocked["message"]


def test_cancel_a_computing_plan_without_a_job(voyage, admin):
    """(d) Kế hoạch `COMPUTING` của lần commit bỏ dở (chưa có job): hủy được."""
    box = discharge_box(1, voyage)
    import_id = 990_001

    def build():
        ref = services.lock_import_plan_core(
            SYSTEM,
            import_id=import_id,
            vessel_visit_id=voyage.pk,
        )
        services.create_plan_order_core(
            SYSTEM,
            ref,
            ListKind.DISCHARGE,
            box.pk,
            import_id=import_id,
            reason=IMPORT_REASON,
        )
        return ref

    ref = run(build)
    plan = VesselPlan.objects.get(pk=ref.id)
    assert (plan.status, plan.current_job_id) == ("COMPUTING", None)

    body = ok(cancel(admin, plan))

    assert body["status"] == "CANCELLED"
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    [order] = plan_orders(plan)
    assert order.status == "CANCELLED"
    [entry] = entries("VESSEL_PLAN_CANCEL", plan.pk)
    assert entry.after == {"status": "CANCELLED", "cancelled_count": 1}


def test_recompute_and_apply_write_one_plan_target_entry_per_row(voyage, admin):
    """(e) Tính lại: mỗi dòng một nhật ký `WORK_ORDER_PLAN_TARGET` (người gọi, lý do);
    áp dụng: thêm một nhật ký SYSTEM mỗi dòng (có ô hay không có ô)."""
    tiny_import_yard(stack_height=1)
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    old_code = target_code(row)
    old_job = plan_job(plan)

    ok(recompute(admin, plan, "Bãi đổi"))

    new_job = plan_job(plan)
    [released] = entries("WORK_ORDER_PLAN_TARGET", row.pk)
    assert released.actor_kind == "USER"
    assert released.reason == "Bãi đổi"
    assert released.before["target"] == old_code
    assert released.after["target"] is None
    assert released.after["plan_code"] == plan.code
    assert released.after["job_code"] == new_job.code
    assert new_job.code != old_job.code
    # Lượt khác chiếm chồng duy nhất: lần áp dụng không còn ô.
    intruder = create_container(
        container_number(61),
        stage="IN_YARD",
        direction="IMPORT",
    )
    create_claim(intruder, "F7-1-1-1")

    apply_plan(plan, expire_job(plan))

    first, unplaced = entries("WORK_ORDER_PLAN_TARGET", row.pk)
    assert first.pk == released.pk
    assert unplaced.actor_kind == "SYSTEM"
    assert unplaced.after["blocked_reason"]["code"] == "NO_FEASIBLE_SLOT"
    assert unplaced.after["job_code"] == new_job.code
    assert unplaced.after["plan_code"] == plan.code
    # Không ghi thêm nhật ký đổi trạng thái.
    assert len(entries("WORK_ORDER_STATUS", row.pk)) == 1


def test_apply_after_recompute_logs_the_new_slot_per_row(voyage, admin):
    """(e) Áp dụng gắn ô mới cho dòng chờ duyệt: nhật ký SYSTEM với ô mới."""
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    ok(recompute(admin, plan))

    apply_plan(plan, expire_job(plan))

    _, placed_entry = entries("WORK_ORDER_PLAN_TARGET", row.pk)
    assert placed_entry.actor_kind == "SYSTEM"
    assert placed_entry.before["target"] is None
    assert placed_entry.after["target"] == target_code(row)
    assert placed_entry.after["target_source"] == "FALLBACK"
    assert placed_entry.after["job_code"] == plan_job(plan).code
