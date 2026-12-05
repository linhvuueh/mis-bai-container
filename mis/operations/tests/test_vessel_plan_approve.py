"""Duyệt kế hoạch tàu (story 6.4 phần A).

Phủ ma trận I/O: duyệt đủ (RTG từng dòng, claim `RESERVED` giữ nguyên, nhật ký), một
dòng vi phạm HC ở lại, dòng không có ô, xếp chồng (dòng dưới phát hành trước), lệnh xếp
chưa vào bãi / trong bãi đủ điều kiện, duyệt lại sau khi sửa dòng của kế hoạch đã
duyệt, duyệt lại khi hết dòng, sai trạng thái, idempotency, quyền 403; NFR-08 trước và
sau khi duyệt; Lái RTG hoàn thành lệnh dỡ ở cabin. Gọi API qua `django.test.Client`;
kế hoạch dựng bằng các hàm lõi của import danh sách dỡ/xếp (`tests/plans.py`). Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import view
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.test_cabin_api import act
from mis.operations.tests.test_cabin_api import login
from mis.operations.tests.test_cabin_api import started
from mis.operations.tests.test_held_load_release import expected
from mis.operations.tests.test_held_load_release import held_codes
from mis.operations.tests.test_held_load_release import yard_in_done
from mis.operations.tests.test_vessel_plan_actions import NEW_SLOT
from mis.operations.tests.test_vessel_plan_actions import cancel
from mis.operations.tests.test_vessel_plan_actions import discharge_rows
from mis.operations.tests.test_vessel_plan_actions import entries
from mis.operations.tests.test_vessel_plan_actions import item_path
from mis.operations.tests.test_vessel_plan_actions import pending_plan
from mis.operations.tests.test_vessel_plan_actions import retarget_item
from mis.operations.tests.test_vessel_plan_actions import target_code
from mis.operations.tests.test_vessel_plan_actions import tiny_import_yard
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/vessel-plans"
OTHER_ROLES = [Role.MANAGER, Role.GATE, Role.RTG_OPERATOR, Role.CUSTOMER]
THREE = 3
EMPTY = "Không còn lệnh nào chờ phát hành."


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


@pytest.fixture
def rtg() -> Equipment:
    """RTG-07 phụ trách F7, block nhập mà luật dự phòng xếp các dòng dỡ vào."""
    return create_equipment("RTG-07", blocks=("F7",))


@pytest.fixture
def operator(rtg) -> tuple[Client, User]:
    """Lái RTG được gán RTG-07 trong ca ngày hiện tại, đã đăng nhập."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())
    return login(user), user


def approve(client: Client, plan: VesselPlan, key: str | None = None):
    return client.post(
        f"{URL}/{plan.code}/approve",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def cabin_codes(user: User) -> tuple[set[str], int]:
    """Mã các lệnh ở cabin của Lái RTG (lệnh hiện tại và kế tiếp) và tổng số lệnh."""
    cabin = services.list_cabin_orders(user_actor(user))
    shown = [*([] if cabin.current is None else [cabin.current]), *cabin.next]
    return {order.code for order in shown}, cabin.count


def detail(client: Client, plan: VesselPlan) -> dict:
    return ok(client.get(f"{URL}/{plan.code}"))


# ---------------------------------------------------------------------------
# Ma trận I/O.
# ---------------------------------------------------------------------------


def test_io_approve_releases_every_row_to_the_cabin(voyage, admin, rtg, operator):
    """Duyệt đủ, kèm NFR-08: trước khi duyệt cabin của RTG-07 trống; sau khi duyệt có
    cả ba lệnh dỡ."""
    _, user = operator
    plan = pending_plan(voyage, 1, 2, 3)
    rows = discharge_rows(plan)
    slots = [target_code(row) for row in rows]
    before = detail(admin, plan)
    assert before["approve_count"] == THREE
    assert [item["rtg_code"] for item in before["items"]] == [None] * THREE
    assert cabin_codes(user) == (set(), 0)

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (THREE, 0)
    assert body["plan"]["status"] == "APPROVED"
    assert body["plan"]["approve_count"] == 0
    for item in body["plan"]["items"]:
        assert item["status"] == "RELEASED"
        assert item["rtg_code"] == "RTG-07"
        assert item["issue"] is None
    for row, slot in zip(rows, slots, strict=True):
        row.refresh_from_db()
        assert row.status == "RELEASED"
        assert row.rtg_id == rtg.pk
        assert reserved_at(slot).holder_order_id == row.pk
    plan.refresh_from_db()
    assert plan.status == "APPROVED"
    assert plan.updated_at == NOW
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.actor_kind == "USER"
    assert entry.before == {"status": "PENDING_APPROVAL"}
    assert entry.after == {
        "status": "APPROVED",
        "released_count": THREE,
        "kept_count": 0,
        "kept": [],
    }
    assert entry.reason == ""
    # NFR-08 sau khi duyệt: lệnh đã phát hành tới cabin của RTG phụ trách block.
    assert cabin_codes(user) == ({row.code for row in rows}, THREE)


def test_io_a_row_violating_hc_stays_and_the_others_are_released(voyage, admin, rtg):
    """Dòng giữa vượt VGM tối đa (HC-8) sau khi lập kế hoạch: ở lại chờ duyệt kèm lý
    do, giữ ô; hai dòng còn lại phát hành; kế hoạch vẫn sang Đã duyệt."""
    plan = pending_plan(voyage, 1, 2, 3)
    head, middle, tail = discharge_rows(plan)
    middle_slot = target_code(middle)
    Container.objects.filter(pk=middle.container_id).update(vgm_kg=40_000)

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (2, 1)
    assert body["plan"]["status"] == "APPROVED"
    assert body["plan"]["approve_count"] == 1
    for order in (head, tail):
        order.refresh_from_db()
        assert order.status == "RELEASED"
        assert order.rtg_id == rtg.pk
    middle.refresh_from_db()
    assert middle.status == "PENDING_APPROVAL"
    assert middle.blocked_reason["code"] == "HC_8"
    assert middle.rtg_id is None
    assert reserved_at(middle_slot).holder_order_id == middle.pk
    item = next(item for item in body["plan"]["items"] if item["id"] == middle.pk)
    assert item["issue"]["reason_code"] == "HC_8"
    assert item["rtg_code"] is None
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.after["kept"] == [{"order_code": middle.code, "reason_code": "HC_8"}]
    assert entries("WORK_ORDER_BLOCK", middle.pk)[-1].after["status"] == (
        "PENDING_APPROVAL"
    )


def test_io_a_row_without_a_slot_stays_with_its_warning(voyage, admin, rtg):
    """Dòng `NO_FEASIBLE_SLOT` (bãi chỉ còn một chồng cao 2): ở lại, giữ cảnh báo, không
    422 và không ghi thêm nhật ký chặn; hai dòng kia (xếp chồng) phát hành."""
    tiny_import_yard(stack_height=2)
    plan = pending_plan(voyage, 1, 2, 3)
    lower, upper, last = discharge_rows(plan)
    assert last.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    version = last.version

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (2, 1)
    last.refresh_from_db()
    assert last.status == "PENDING_APPROVAL"
    assert last.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert last.version == version
    assert entries("WORK_ORDER_BLOCK", last.pk) == []
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.after["kept"] == [
        {"order_code": last.code, "reason_code": "NO_FEASIBLE_SLOT"},
    ]
    for order in (lower, upper):
        order.refresh_from_db()
        assert order.status == "RELEASED"


def test_io_a_row_without_a_slot_or_warning_gets_the_warning(voyage, admin, rtg):
    """Dòng dỡ không có ô mà mất cảnh báo (dữ liệu cũ): lần duyệt ghi lại
    `NO_FEASIBLE_SLOT`, `version` + 1, một nhật ký chặn."""
    tiny_import_yard(stack_height=1)
    plan = pending_plan(voyage, 1, 2)
    _, last = discharge_rows(plan)
    WorkOrder.objects.filter(pk=last.pk).update(blocked_reason={})
    last.refresh_from_db()
    version = last.version

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (1, 1)
    last.refresh_from_db()
    assert last.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert last.version == version + 1
    [entry] = entries("WORK_ORDER_BLOCK", last.pk)
    assert entry.after["blocked_reason"]["code"] == "NO_FEASIBLE_SLOT"


def test_io_the_lower_row_is_released_before_the_row_resting_on_it(
    voyage,
    admin,
    rtg,
):
    """Dòng đầu file được sửa lên tier 2, tựa trên dòng sau (tier 1): dòng tier 1 phát
    hành trước; cả hai `RELEASED`."""
    plan = pending_plan(voyage, 1, 2)
    upper, lower = discharge_rows(plan)
    ok(retarget_item(admin, plan, upper, "F7-1-2-2"))
    assert target_code(lower) == "F7-1-2-1"

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (2, 0)
    [lower_release] = entries("WORK_ORDER_RELEASE", lower.pk)
    [upper_release] = entries("WORK_ORDER_RELEASE", upper.pk)
    assert lower_release.pk < upper_release.pk
    for order in (lower, upper):
        order.refresh_from_db()
        assert order.status == "RELEASED"


def test_io_load_rows_need_the_container_in_the_yard(voyage, admin):
    """Lệnh xếp của container chưa vào bãi (đã thông quan) ở lại `HELD`/`NOT_IN_YARD`;
    lệnh xếp của container trong bãi, đủ điều kiện, phát hành cho RTG của block
    nguồn."""
    source_rtg = create_equipment("RTG-05", blocks=("F5",))
    outside = create_container(
        container_number(21, "MSC"),
        vessel_visit=voyage,
        vgm_kg=20_000,
        customs_status="CLEARED",
    )
    inside = placed(22, "F5-31-1-1", vessel_visit=voyage, customs_status="CLEARED")
    plan = make_plan(voyage, [], load=[outside, inside])
    out_order, in_order = plan_orders(plan)
    assert plan.status == "PENDING_APPROVAL"
    # Bỏ lý do lúc tạo: lần duyệt phải tự kiểm lại container đã vào bãi chưa.
    WorkOrder.objects.filter(pk=out_order.pk).update(blocked_reason={})

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (1, 1)
    out_order.refresh_from_db()
    assert out_order.status == "PENDING_APPROVAL"
    assert out_order.blocked_reason["code"] == "HELD"
    assert [
        item["code"] for item in out_order.blocked_reason["params"]["held_reasons"]
    ] == ["NOT_IN_YARD"]
    in_order.refresh_from_db()
    assert in_order.status == "RELEASED"
    assert in_order.rtg_id == source_rtg.pk
    items = {item["id"]: item for item in body["plan"]["items"]}
    assert items[in_order.pk]["rtg_code"] == "RTG-05"
    assert items[out_order.pk]["issue"]["reason_code"] == "HELD"


def test_io_reapprove_releases_a_row_fixed_after_approval(voyage, admin, rtg):
    """Dòng sau bị container khác chiếm ô (HC-1) nên ở lại; sửa dòng trên kế hoạch đã
    duyệt (không tự phát hành), duyệt lại thì phát hành; hết dòng thì 409."""
    plan = pending_plan(voyage, 1, 2)
    head, tail = discharge_rows(plan)
    tail_slot = target_code(tail)
    SlotClaim.objects.filter(holder_order_id=tail.pk, kind="RESERVED").delete()
    intruder = create_container(
        container_number(61),
        stage="IN_YARD",
        direction="IMPORT",
    )
    create_claim(intruder, tail_slot)

    first = ok(approve(admin, plan))

    assert (first["released_count"], first["kept_count"]) == (1, 1)
    tail.refresh_from_db()
    assert tail.status == "PENDING_APPROVAL"
    assert tail.blocked_reason["code"] == "HC_1"
    # Bộ chọn ô và sửa dòng mở cho dòng chưa phát hành của kế hoạch đã duyệt; dòng đã
    # phát hành thì không.
    ok(admin.get(item_path(plan, tail, f"target-slots/check?slot={NEW_SLOT}")))
    head.refresh_from_db()
    released = refused(retarget_item(admin, plan, head), ErrorCode.INVALID_TRANSITION)
    assert released["message"] == "Lệnh đã phát hành; sửa ô đích ở Hàng đợi lệnh."
    fixed = ok(retarget_item(admin, plan, tail))
    assert fixed["status"] == "PENDING_APPROVAL"
    assert fixed["issue"] is None
    assert detail(admin, plan)["approve_count"] == 1

    second = ok(approve(admin, plan))

    assert (second["released_count"], second["kept_count"]) == (1, 0)
    assert second["plan"]["status"] == "APPROVED"
    tail.refresh_from_db()
    assert tail.status == "RELEASED"
    assert tail.rtg_id == rtg.pk
    assert reserved_at(NEW_SLOT).holder_order_id == tail.pk
    _, again = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert again.before == {"status": "APPROVED"}
    assert again.after["released_count"] == 1
    # Hết dòng chờ phát hành: 409, không ghi gì.
    before = written()
    body = refused(approve(admin, plan), ErrorCode.INVALID_TRANSITION)
    assert body["message"] == EMPTY
    assert written() == before


def test_io_a_row_resting_on_a_kept_row_is_kept_with_cascade(
    voyage,
    admin,
    operator,
):
    """Dòng dưới ở lại vì HC-8; dòng sửa tay tựa lên nó ở lại với `CASCADE` gốc ở dòng
    dưới (không phát hành để rồi kẹt ở cabin); không lệnh nào tới cabin; không lệnh nào
    phát hành nên kế hoạch vẫn chờ duyệt."""
    _, user = operator
    plan = pending_plan(voyage, 1, 2)
    lower, upper = discharge_rows(plan)
    ok(retarget_item(admin, plan, upper, "F7-1-1-2"))
    upper.refresh_from_db()
    version = upper.version
    Container.objects.filter(pk=lower.container_id).update(vgm_kg=40_000)

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (0, 2)
    lower.refresh_from_db()
    upper.refresh_from_db()
    assert (lower.status, upper.status) == ("PENDING_APPROVAL", "PENDING_APPROVAL")
    assert lower.blocked_reason["code"] == "HC_8"
    assert upper.blocked_reason == {
        "code": "CASCADE",
        "params": {"root_code": lower.code},
        "root": lower.pk,
    }
    assert upper.version == version + 1
    [block] = entries("WORK_ORDER_BLOCK", upper.pk)
    assert block.after["blocked_reason"]["code"] == "CASCADE"
    assert entries("WORK_ORDER_RELEASE", upper.pk) == []
    assert cabin_codes(user) == (set(), 0)
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.after["kept"] == [
        {"order_code": lower.code, "reason_code": "HC_8"},
        {"order_code": upper.code, "reason_code": "CASCADE"},
    ]


def test_io_a_manual_row_whose_support_was_freed_is_kept_with_hc_2(voyage, admin, rtg):
    """Bàn giao từ 6.3: dòng sửa tay lên tier 2 mà ô dưới bị nhả (lệnh dưới bị hủy), kể
    cả khi cảnh báo cũ đã mất: lần duyệt kiểm lại HC và giữ dòng với `HC_2`."""
    plan = pending_plan(voyage, 1, 2)
    upper, lower = discharge_rows(plan)
    ok(retarget_item(admin, plan, upper, "F7-1-2-2"))
    lower.refresh_from_db()
    services.cancel_order(SYSTEM, lower.pk, lower.version, "Bỏ khỏi danh sách.")
    WorkOrder.objects.filter(pk=upper.pk).update(blocked_reason={})

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (0, 1)
    upper.refresh_from_db()
    assert upper.status == "PENDING_APPROVAL"
    assert upper.blocked_reason["code"] == "HC_2"
    assert reserved_at("F7-1-2-2").holder_order_id == upper.pk


def test_io_a_plan_with_no_row_released_stays_pending(voyage, admin, rtg):
    """Duyệt mà không lệnh nào phát hành và không dòng ở lại nào bị giữ (ở đây vi phạm
    HC-8): kế hoạch vẫn chờ duyệt (còn hủy được), vẫn ghi lý do của dòng và nhật ký
    duyệt với trạng thái không đổi."""
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    Container.objects.filter(pk=row.container_id).update(vgm_kg=40_000)

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (0, 1)
    assert body["plan"]["status"] == "PENDING_APPROVAL"
    assert body["plan"]["approve_count"] == 1
    row.refresh_from_db()
    assert row.blocked_reason["code"] == "HC_8"
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.before == {"status": "PENDING_APPROVAL"}
    assert entry.after["status"] == "PENDING_APPROVAL"
    assert entry.after["released_count"] == 0
    # Còn hủy được, nên claim giữ chỗ không bị kẹt.
    assert ok(cancel(admin, plan))["status"] == "CANCELLED"


def test_io_an_all_load_plan_of_containers_not_in_yard_is_approved_and_auto_released(
    voyage,
    admin,
):
    """Story 6.5: danh sách xếp import trước khi container tới. Không dòng nào phát
    hành được, nhưng mọi dòng ở lại vì bị giữ (`HELD`/`NOT_IN_YARD`): kế hoạch vẫn sang
    `APPROVED`, để khi container hạ bãi xong lệnh xếp tự phát hành."""
    source_rtg = create_equipment("RTG-05", blocks=("F5",))
    first = expected(31, voyage, customs_status="CLEARED")
    second = expected(32, voyage, customs_status="CLEARED")
    plan = make_plan(voyage, [], load=[first, second])
    assert plan.status == "PENDING_APPROVAL"

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (0, 2)
    assert body["plan"]["status"] == "APPROVED"
    for order in plan_orders(plan):
        assert order.status == "PENDING_APPROVAL"
        assert held_codes(order) == ["NOT_IN_YARD"]
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.after["status"] == "APPROVED"
    assert entry.after["released_count"] == 0

    # Gate-in, RTG hạ bãi: lệnh xếp của container đó tự phát hành (kế hoạch đã duyệt).
    yard_in_done(first)

    load = WorkOrder.objects.get(container=first, kind="LOAD")
    assert load.status == "RELEASED"
    assert load.rtg_id == source_rtg.pk
    other = WorkOrder.objects.get(container=second, kind="LOAD")
    assert other.status == "PENDING_APPROVAL"
    assert held_codes(other) == ["NOT_IN_YARD"]


def test_io_a_row_whose_release_raises_is_kept_unchanged(
    voyage,
    admin,
    rtg,
    monkeypatch,
):
    """`release_core` ghi rồi ném `DomainError` cho dòng giữa: savepoint rollback (lệnh,
    `version`, nhật ký không đổi), hai dòng kia phát hành, dòng giữa ở lại; nhật ký
    duyệt ghi mã lỗi thay cho lý do cũ."""
    plan = pending_plan(voyage, 1, 2, 3)
    head, middle, tail = discharge_rows(plan)
    slot = target_code(middle)
    audits = AuditEntry.objects.filter(object_type="WorkOrder", object_id=middle.pk)
    audit_count = audits.count()
    original = services.release_core

    def flaky(actor, order_id, version):
        outcome = original(actor, order_id, version)
        if order_id == middle.pk:
            raise DomainError(ErrorCode.SLOT_TAKEN)
        return outcome

    monkeypatch.setattr(services, "release_core", flaky)

    body = ok(approve(admin, plan))

    assert (body["released_count"], body["kept_count"]) == (2, 1)
    items = {item["id"]: item for item in body["plan"]["items"]}
    assert items[middle.pk]["status"] == "PENDING_APPROVAL"
    assert items[middle.pk]["rtg_code"] is None
    before = middle.version
    middle.refresh_from_db()
    assert middle.status == "PENDING_APPROVAL"
    assert middle.version == before
    assert middle.rtg_id is None
    assert audits.count() == audit_count
    assert reserved_at(slot).holder_order_id == middle.pk
    for order in (head, tail):
        order.refresh_from_db()
        assert order.status == "RELEASED"
    [entry] = entries("VESSEL_PLAN_APPROVE", plan.pk)
    assert entry.after["kept"] == [
        {"order_code": middle.code, "error_code": "SLOT_TAKEN"},
    ]


@pytest.mark.parametrize("status", ["COMPUTING", "CANCELLED", "SUPERSEDED"])
def test_io_approve_of_a_plan_in_another_status_is_refused(voyage, admin, status):
    if status == "COMPUTING":
        plan = make_plan(voyage, [discharge_box(1, voyage)])
    else:
        plan = pending_plan(voyage, 1)
        VesselPlan.objects.filter(pk=plan.pk).update(status=status)
    before = written()

    refused(approve(admin, plan), ErrorCode.INVALID_TRANSITION)

    assert written() == before
    assert detail(admin, plan)["approve_count"] == 0


def test_approve_is_idempotent(voyage, admin, rtg):
    plan = pending_plan(voyage, 1, 2)
    key = "5f0c1a7e-0000-4000-8000-000000000064"

    first = ok(approve(admin, plan, key))
    second = ok(approve(admin, plan, key))

    assert first == second
    assert len(entries("VESSEL_PLAN_APPROVE", plan.pk)) == 1
    for row in discharge_rows(plan):
        assert len(entries("WORK_ORDER_RELEASE", row.pk)) == 1
    refused(approve(admin, plan), ErrorCode.INVALID_TRANSITION)
    missing = admin.post(
        f"{URL}/KH-999999/approve",
        headers={"Idempotency-Key": str(uuid4())},
    )
    refused(missing, ErrorCode.NOT_FOUND)


def test_approve_requires_an_idempotency_key(voyage, admin):
    plan = pending_plan(voyage, 1)
    before = written()

    response = admin.post(f"{URL}/{plan.code}/approve")

    assert response.status_code == 422  # noqa: PLR2004
    assert written() == before


@pytest.mark.parametrize("role", OTHER_ROLES, ids=str)
def test_only_dispatcher_admin_can_approve(voyage, role):
    plan = pending_plan(voyage, 1)
    before = written()

    refused(approve(client_for(role), plan), ErrorCode.PERMISSION_DENIED)

    assert written() == before


# ---------------------------------------------------------------------------
# Cabin hoàn thành lệnh dỡ (AC).
# ---------------------------------------------------------------------------


def test_io_the_cabin_completes_an_approved_discharge(voyage, admin, operator):
    """AC: kế hoạch vừa duyệt, Lái RTG của block thấy lệnh dỡ ở cabin; bắt đầu rồi hoàn
    thành thì container `IN_YARD` ở đúng ô đích, claim `OCCUPIED`, một sự kiện `PLACE`
    (`cause = ORDER`), lệnh `DONE`."""
    client, _ = operator
    plan = pending_plan(voyage, 1)
    [row] = discharge_rows(plan)
    slot = target_code(row)
    ok(approve(admin, plan))

    cabin = ok(client.get("/api/cabin/orders"))
    assert cabin["current"]["code"] == row.code
    assert cabin["current"]["kind"] == "DISCHARGE"
    order = started(client, view(row.pk))
    assert order.status.value == "IN_PROGRESS"

    payload = ok(act(client, order, "complete"))

    assert payload["outcome"] == "DONE"
    assert WorkOrder.objects.get(pk=row.pk).status == "DONE"
    container = Container.objects.get(pk=row.container_id)
    assert container.stage == "IN_YARD"
    claim = SlotClaim.objects.get(container_id=container.pk)
    assert claim.kind == "OCCUPIED"
    assert claim.holder_order_id == row.pk
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()
    [event] = OperationEvent.objects.filter(container_id=container.pk)
    assert (event.kind, event.cause) == ("PLACE", "ORDER")
    assert (event.order_id, event.order_kind, event.equipment_id) == (
        row.pk,
        "DISCHARGE",
        order.rtg_id,
    )
    assert event.suggestion_source == "FALLBACK"
    dst = (event.dst_block_code, event.dst_bay, event.dst_row, event.dst_tier)
    assert "-".join(map(str, dst)) == slot
    assert AuditEntry.objects.filter(
        action="WORK_ORDER_COMPLETE",
        object_id=row.pk,
    ).exists()
