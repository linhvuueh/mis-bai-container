"""I/O Matrix story 4.7 phần A: "Chọn ô mới" (`POST /api/work-orders/{id}/retarget`) và
bộ chọn ô cho lệnh có sẵn (`GET /api/work-orders/{id}/target-slots`, `…/check`); story
4.8 phần A mở rộng thành "Sửa ô đích" cho mọi lệnh chưa xong, kèm `target_change`.

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5. Lệnh A (F5-31-1-1 → F5-41-1-1) có lệnh B tựa lên ô giữ chỗ của nó
(F5-32-1-1 → F5-41-1-2). Giờ máy chủ đóng băng ở 10:00 ngày 30/11/2026. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import DependencyCause
from mis.operations.rules.work_order import IncidentKind
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import TargetSource
from mis.operations.rules.work_order import incident_reason
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import login
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(
        username="dieu.do",
        name="Điều độ Một",
        role=Role.DISPATCHER_ADMIN,
    )


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def admin(dispatcher) -> Client:
    return login(dispatcher)


@pytest.fixture
def operator(rtg) -> Client:
    client, _ = operator_on(rtg)
    return client


@pytest.fixture
def chain(actor, rtg) -> tuple[WorkOrderView, WorkOrderView]:
    first = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    second = transfer(actor, 2, "F5-32-1-1", "F5-41-1-2")
    return first, second


def reported(
    operator: Client,
    order: WorkOrderView,
    kind: str = "SLOT_TAKEN",
    note: str | None = None,
) -> WorkOrderView:
    ok(incident(operator, order, kind, note=note))
    return view(order.id)


def reasons_of(order_id: int) -> list[tuple[str, int | None]]:
    return [(item.code.value, item.root) for item in view(order_id).suspend_reasons]


def row_change(order_id: int) -> dict[str, Any] | None:
    """`WorkOrder.target_change` đúng như lưu."""
    return WorkOrder.objects.values_list("target_change", flat=True).get(pk=order_id)


# ---------------------------------------------------------------------------
# Chọn ô mới.
# ---------------------------------------------------------------------------


def test_io_retarget_moves_the_claim_and_resumes_the_order(admin, operator, chain):
    first, second = chain
    paused = reported(operator, first)
    key = "2f0e8c55-1d2a-4b8e-9c33-5a7d1e4f6b20"

    response = retarget(
        admin,
        paused,
        " f5-45-1-1 ",
        reason="Ô cũ có container lạ",
        key=key,
    )

    body = ok(response)
    assert body["id"] == first.id
    assert body["status"] == "RELEASED"
    assert body["target"]["code"] == "F5-45-1-1"
    assert body["target_source"] == "MANUAL"
    after = view(first.id)
    assert after.status is RELEASED
    assert after.suspended_from is None
    assert after.suspend_reasons == ()
    assert after.target_version == paused.target_version + 1
    assert body["version"] == after.version
    # Claim chuyển sang ô mới; ô cũ nhả.
    claim = reserved_at("F5-45-1-1")
    assert claim is not None
    assert claim.holder_order_id == first.id
    assert reserved_at("F5-41-1-1") is None
    assert_claims_match_orders()
    # B tựa lên ô cũ của A: mất chỗ tựa (HC-2), CASCADE{A} đã gỡ.
    assert reasons_of(second.id) == [("HC_2", second.id)]
    assert not OrderDependency.objects.filter(order_id=second.id).exists()
    entry = AuditEntry.objects.get(object_id=first.id, action="WORK_ORDER_RETARGET")
    assert entry.reason == "Ô cũ có container lạ"
    assert entry.before["target"] == "F5-41-1-1"
    assert entry.after["target"] == "F5-45-1-1"
    assert entry.after["status"] == "RELEASED"
    assert entry.after["lifted_reasons"] == ["INCIDENT_SLOT_TAKEN"]
    assert AuditEntry.objects.filter(
        object_id=first.id,
        action="WORK_ORDER_UNSUSPEND",
    ).exists()

    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    again = retarget(
        admin,
        paused,
        " f5-45-1-1 ",
        reason="Ô cũ có container lạ",
        key=key,
    )
    assert again.json() == body
    assert written() == before


def test_cascade_dependent_not_resting_on_the_slot_resumes(
    admin,
    operator,
    actor,
    chain,
):
    first, _ = chain
    other = transfer(actor, 3, "F5-33-1-1", "F5-43-1-1")
    OrderDependency.objects.create(
        order_id=other.id,
        depends_on_id=first.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    paused = reported(operator, first)
    assert reasons_of(other.id) == [("CASCADE", first.id)]

    ok(retarget(admin, paused, "F5-45-1-1"))

    assert view(other.id).status is RELEASED
    assert reasons_of(other.id) == []


def test_order_suspended_while_in_progress_goes_back_to_in_progress(
    admin,
    operator,
    chain,
):
    first, _ = chain
    guard = {"target_version": first.target_version, "rtg_id": first.rtg_id}
    ok(post(operator, f"/api/work-orders/{first.id}/start", guard))
    paused = reported(operator, view(first.id), "OTHER", note="Cẩu kẹt")

    ok(retarget(admin, paused, "F5-45-1-1"))

    assert view(first.id).status.value == "IN_PROGRESS"


def test_choosing_the_same_slot_again_resumes_without_moving(admin, operator, chain):
    first, second = chain
    paused = reported(operator, first)

    ok(retarget(admin, paused, "F5-41-1-1"))

    after = view(first.id)
    assert after.status is RELEASED
    assert after.target_version == paused.target_version
    # B vẫn tựa lên ô giữ chỗ của A: hết CASCADE thì chạy tiếp.
    assert view(second.id).status is RELEASED
    assert reasons_of(second.id) == []


def test_other_reasons_stay_and_wrong_position_is_never_lifted(admin, operator, chain):
    first, _ = chain
    reported(operator, first, "WRONG_POSITION")
    suspend([first.id], HELD_REASON)
    # Lệnh đã Tạm dừng: thêm lý do "Khác" bằng lõi tạm dừng (cabin chỉ báo khi chạy).
    suspend([first.id], incident_reason(IncidentKind.OTHER, "x"))
    paused = view(first.id)

    ok(retarget(admin, paused, "F5-45-1-1"))

    after = view(first.id)
    assert after.status is SUSPENDED
    assert reasons_of(first.id) == [
        ("INCIDENT_WRONG_POSITION", first.id),
        ("HELD", first.id),
    ]
    assert after.target is not None
    assert str(after.target) == "F5-45-1-1"


def test_io_missing_reason_is_422_reason_required(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)
    before = written()

    refused(
        retarget(admin, paused, "F5-45-1-1", reason="  "),
        ErrorCode.REASON_REQUIRED,
    )

    assert written() == before


def test_io_slot_violating_hc_is_409_and_writes_nothing(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)
    before = written()

    body = refused(retarget(admin, paused, "F5-46-1-2"), ErrorCode.HC_VIOLATION)

    assert [item["code"] for item in body["hc_violations"]] == ["HC-2"]
    assert written() == before


def test_io_slot_held_by_another_order_is_409_slot_taken(admin, operator, actor, chain):
    first, _ = chain
    transfer(actor, 3, "F5-33-1-1", "F5-47-1-1")
    paused = reported(operator, first)
    before = written()

    refused(retarget(admin, paused, "F5-47-1-1"), ErrorCode.SLOT_TAKEN)

    assert written() == before


def test_slot_resting_on_a_paused_order_is_409_order_blocked(
    admin,
    operator,
    actor,
    chain,
):
    first, _ = chain
    held = move_to(actor, transfer(actor, 3, "F5-33-1-1", "F5-47-1-1"), SUSPENDED)
    paused = reported(operator, first)
    before = written()

    body = refused(retarget(admin, paused, "F5-47-1-2"), ErrorCode.ORDER_BLOCKED)

    assert held.code in body["message"]
    assert written() == before


def test_io_order_suspended_only_for_held_changes_slot_and_stays_suspended(
    admin,
    actor,
    rtg,
):
    """Story 4.8 thay luật 4.7 ("chỉ vì HELD thì 409"): ô đổi, lệnh vẫn Tạm dừng vì
    HELD."""
    order = move_to(actor, transfer(actor, 1, "F5-31-1-1", "F5-41-1-1"), SUSPENDED)
    # Bộ chọn ô dùng cùng luật với lúc ghi.
    ok(admin.get(f"/api/work-orders/{order.id}/target-slots?block=F5&bay=45"))
    ok(admin.get(f"/api/work-orders/{order.id}/target-slots/check?slot=F5-45-1-1"))

    body = ok(retarget(admin, order, "F5-45-1-1"))

    after = view(order.id)
    assert after.status is SUSPENDED
    assert reasons_of(order.id) == [("HELD", order.id)]
    assert str(after.target) == "F5-45-1-1"
    assert reserved_at("F5-45-1-1").holder_order_id == order.id
    assert reserved_at("F5-41-1-1") is None
    assert body["status"] == "SUSPENDED"
    assert body["target_change"]["from"] == "F5-41-1-1"
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_RETARGET")
    assert entry.after["lifted_reasons"] == []


def test_wrong_position_only_order_changes_slot_and_stays_suspended(
    admin,
    operator,
    chain,
):
    first, _ = chain
    paused = reported(operator, first, "WRONG_POSITION")

    ok(admin.get(f"/api/work-orders/{paused.id}/target-slots?block=F5&bay=45"))
    ok(retarget(admin, paused, "F5-45-1-1"))

    after = view(first.id)
    assert after.status is SUSPENDED
    assert reasons_of(first.id) == [("INCIDENT_WRONG_POSITION", first.id)]
    assert str(after.target) == "F5-45-1-1"


def test_unrelated_paused_upstream_does_not_block_the_new_slot(
    admin,
    operator,
    actor,
    chain,
):
    """A phụ thuộc X qua cạnh RESHUFFLE (không phải ô tựa); X tạm dừng nên A mang
    CASCADE{X}. Chọn ô mới vẫn được: chỉ gỡ lý do sự cố, A ở lại Tạm dừng theo X."""
    first, _ = chain
    reported(operator, first)
    upstream = transfer(actor, 3, "F5-33-1-1", "F5-43-1-1")
    OrderDependency.objects.create(
        order_id=first.id,
        depends_on_id=upstream.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    move_to(actor, upstream, SUSPENDED)
    paused = view(first.id)
    assert ("CASCADE", upstream.id) in reasons_of(first.id)

    ok(retarget(admin, paused, "F5-45-1-1"))

    after = view(first.id)
    assert after.status is SUSPENDED
    assert reasons_of(first.id) == [("CASCADE", upstream.id)]
    assert str(after.target) == "F5-45-1-1"


def test_same_slot_still_violating_hc_is_409_and_writes_nothing(admin):
    """Lệnh YARD_IN giữ F1-9-1-1 bị `on_facts_changed` tạm dừng HC-5 (container thành
    reefer, F1 không phải khu reefer); chọn lại đúng ô đó vẫn vi phạm."""
    box = create_container(container_number(21), vgm_kg=20_000)
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.DISPATCHER,
        Slot.parse("F1-9-1-1"),
        TargetSource.MANUAL,
    ).order
    assert services.release_order(SYSTEM, order.id, order.version).released
    Container.objects.filter(pk=box.pk).update(kind="RF")
    run(
        lambda: (
            services.lock_container_facts(box.pk),
            services.on_facts_changed(box.pk),
        ),
    )
    paused = view(order.id)
    assert reasons_of(order.id)[0][0] == "HC_5"
    before = written()

    body = refused(retarget(admin, paused, "F1-9-1-1"), ErrorCode.HC_VIOLATION)

    assert "HC-5" in [item["code"] for item in body["hc_violations"]]
    assert written() == before


# ---------------------------------------------------------------------------
# Sửa ô đích của lệnh chạy bình thường (story 4.8 phần A).
# ---------------------------------------------------------------------------


def test_io_retarget_a_released_order(admin, actor, chain):
    first, second = chain
    key = "9a4c1f3e-7d2b-4e5a-8c6f-0b1d2e3f4a5b"

    body = ok(retarget(admin, first, "F5-45-1-1", reason="Đổi kế hoạch", key=key))

    after = view(first.id)
    assert after.status is RELEASED
    assert after.target_version == first.target_version + 1
    assert after.target_source is TargetSource.MANUAL
    assert after.version == first.version + 1
    assert body["version"] == after.version
    assert body["target"]["code"] == "F5-45-1-1"
    assert body["target_source"] == "MANUAL"
    # Claim chuyển sang ô mới; ô cũ nhả.
    assert reserved_at("F5-45-1-1").holder_order_id == first.id
    assert reserved_at("F5-41-1-1") is None
    assert_claims_match_orders()
    # `target_change`: ô Lái RTG đã biết, người đổi (tên hiển thị), lúc đổi.
    assert body["target_change"] == {
        "from": "F5-41-1-1",
        "by": "Điều độ Một",
        "at": body["target_change"]["at"],
    }
    assert after.target_change is not None
    assert after.target_change.from_slot == "F5-41-1-1"
    assert after.target_change.at == NOW
    assert row_change(first.id) == {
        "from": "F5-41-1-1",
        "by_id": actor.id,
        "by_name": "Điều độ Một",
        "at": NOW.isoformat(),
    }
    # B tựa lên ô cũ của A: mất chỗ tựa (HC-2).
    assert reasons_of(second.id) == [("HC_2", second.id)]
    entry = AuditEntry.objects.get(object_id=first.id, action="WORK_ORDER_RETARGET")
    assert entry.reason == "Đổi kế hoạch"
    assert entry.before["target"] == "F5-41-1-1"
    assert entry.before["target_change"] is None
    assert entry.after["target"] == "F5-45-1-1"
    assert entry.after["target_change"] == {
        "from": "F5-41-1-1",
        "by_id": actor.id,
        "at": NOW.isoformat(),
    }
    # Gửi lại cùng key: đúng phản hồi lần đầu (gồm `target_change.from`).
    before = written()
    again = retarget(admin, first, "F5-45-1-1", reason="Đổi kế hoạch", key=key)
    assert again.json() == body
    assert written() == before


def test_io_retarget_an_in_progress_order(admin, operator, chain):
    first, _ = chain
    guard = {"target_version": first.target_version, "rtg_id": first.rtg_id}
    ok(post(operator, f"/api/work-orders/{first.id}/start", guard))
    running = view(first.id)

    body = ok(retarget(admin, running, "F5-45-1-1"))

    after = view(first.id)
    assert after.status.value == "IN_PROGRESS"
    assert str(after.target) == "F5-45-1-1"
    assert body["target_change"]["from"] == "F5-41-1-1"
    assert reserved_at("F5-45-1-1").holder_order_id == first.id


def test_io_retarget_twice_keeps_the_first_slot_as_from(admin, chain, monkeypatch):
    first, _ = chain
    ok(retarget(admin, first, "F5-45-1-1"))
    later = NOW + timedelta(minutes=5)
    freeze(monkeypatch, later)
    other = client_of(Role.DISPATCHER_ADMIN, name="Điều độ Hai")

    body = ok(retarget(other, view(first.id), "F5-47-1-1"))

    after = view(first.id)
    assert str(after.target) == "F5-47-1-1"
    assert after.target_version == first.target_version + 2
    assert body["target_change"]["from"] == "F5-41-1-1"
    assert body["target_change"]["by"] == "Điều độ Hai"
    assert after.target_change.at == later
    assert reserved_at("F5-45-1-1") is None
    assert reserved_at("F5-47-1-1").holder_order_id == first.id


def test_retarget_back_to_the_known_slot_clears_target_change(
    admin,
    operator,
    chain,
):
    """A → B rồi về A trước khi Lái RTG bấm "Đã xem": không còn gì đổi, cabin không
    hiện "A → A" và "Hoàn thành" không bị chặn."""
    first, _ = chain
    ok(retarget(admin, first, "F5-45-1-1"))

    body = ok(retarget(admin, view(first.id), "F5-41-1-1"))

    after = view(first.id)
    assert str(after.target) == "F5-41-1-1"
    assert after.target_version == first.target_version + 2
    assert body["target_change"] is None
    assert row_change(first.id) is None
    assert reserved_at("F5-41-1-1").holder_order_id == first.id
    # Hoàn thành được ngay, không cần "Đã xem".
    guard = {"target_version": after.target_version, "rtg_id": after.rtg_id}
    ok(post(operator, f"/api/work-orders/{first.id}/start", guard))
    assert (
        ok(post(operator, f"/api/work-orders/{first.id}/complete", guard))["outcome"]
        == "DONE"
    )


def test_choosing_the_same_slot_records_no_target_change(admin, chain):
    first, _ = chain

    body = ok(retarget(admin, first, "F5-41-1-1"))

    assert body["target_change"] is None
    assert view(first.id).target_version == first.target_version


def test_retarget_an_unreleased_order_only_writes_the_slot(admin, actor):
    """Lệnh `PLANNING` chưa giữ claim: chỉ ghi ô, không `target_change`."""
    planned = services.create_order(
        actor,
        OrderKind.TRANSFER,
        placed(31, "F5-36-1-1").pk,
        OrderOrigin.DISPATCHER,
        Slot.parse("F5-41-1-1"),
        TargetSource.MANUAL,
    ).order

    body = ok(retarget(admin, planned, "F5-45-1-1"))

    after = view(planned.id)
    assert after.status.value == "PLANNING"
    assert str(after.target) == "F5-45-1-1"
    assert body["target_change"] is None
    assert reserved_at("F5-45-1-1") is None


def test_io_slot_just_held_on_a_released_order_is_409_slot_taken(admin, actor, chain):
    first, _ = chain
    transfer(actor, 3, "F5-33-1-1", "F5-47-1-1")
    before = written()

    refused(retarget(admin, first, "F5-47-1-1"), ErrorCode.SLOT_TAKEN)

    assert written() == before


def test_io_stale_version_on_a_released_order_is_409(admin, chain):
    first, _ = chain
    before = written()

    refused(
        retarget(admin, first, "F5-45-1-1", version=first.version - 1),
        ErrorCode.STALE_VERSION,
    )

    assert written() == before


@pytest.mark.parametrize("ended", ["DONE", "CANCELLED"])
def test_ended_order_is_409_on_write_and_picker(admin, actor, operator, chain, ended):
    first, _ = chain
    if ended == "DONE":
        guard = {"target_version": first.target_version, "rtg_id": first.rtg_id}
        ok(post(operator, f"/api/work-orders/{first.id}/start", guard))
        ok(post(operator, f"/api/work-orders/{first.id}/complete", guard))
    else:
        services.cancel_order(actor, first.id, first.version, "Thử")
    order = view(first.id)
    before = written()

    refused(retarget(admin, order, "F5-45-1-1"), ErrorCode.INVALID_TRANSITION)

    assert written() == before
    refused(
        admin.get(f"/api/work-orders/{order.id}/target-slots?block=F5&bay=45"),
        ErrorCode.INVALID_TRANSITION,
    )
    refused(
        admin.get(f"/api/work-orders/{order.id}/target-slots/check?slot=F5-45-1-1"),
        ErrorCode.INVALID_TRANSITION,
    )


def test_stale_version_is_409(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)

    refused(
        retarget(admin, paused, "F5-45-1-1", version=paused.version - 1),
        ErrorCode.STALE_VERSION,
    )


def test_bad_slot_code_is_422_at_target(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)

    body = refused(retarget(admin, paused, "F5-99"), ErrorCode.VALIDATION_ERROR)

    assert list(body["fields"]) == ["target"]


def test_manager_and_operator_cannot_retarget(operator, chain):
    first, _ = chain
    paused = reported(operator, first)

    refused(
        retarget(client_of(Role.MANAGER), paused, "F5-45-1-1"),
        ErrorCode.PERMISSION_DENIED,
    )
    refused(retarget(operator, paused, "F5-45-1-1"), ErrorCode.PERMISSION_DENIED)


# ---------------------------------------------------------------------------
# Bộ chọn ô cho lệnh có sẵn.
# ---------------------------------------------------------------------------


def _slot(body, code: str):
    return next(item for item in body["slots"] if item["slot"]["code"] == code)


def test_io_own_old_target_shows_empty_and_eligible(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)

    body = ok(admin.get(f"/api/work-orders/{paused.id}/target-slots?block=f5&bay=41"))

    assert body["container"]["slot"]["code"] == "F5-31-1-1"
    old = _slot(body, "F5-41-1-1")
    assert old["state"] == "EMPTY"
    assert old["eligible"] is True
    assert old["violations"] == []
    checked = ok(
        admin.get(f"/api/work-orders/{paused.id}/target-slots/check?slot=F5-41-1-1"),
    )
    assert checked["state"] == "EMPTY"
    assert checked["eligible"] is True
    source = _slot(
        ok(admin.get(f"/api/work-orders/{paused.id}/target-slots?block=F5&bay=31")),
        "F5-31-1-1",
    )
    assert source["state"] == "SOURCE"
    assert source["eligible"] is False


def test_slot_above_a_paused_order_is_flagged(admin, operator, actor, chain):
    first, _ = chain
    held = move_to(actor, transfer(actor, 3, "F5-33-1-1", "F5-47-1-1"), SUSPENDED)
    paused = reported(operator, first)

    checked = ok(
        admin.get(f"/api/work-orders/{paused.id}/target-slots/check?slot=F5-47-1-2"),
    )

    assert checked["eligible"] is False
    assert [item["code"] for item in checked["violations"]] == ["ORDER_BLOCKED"]
    assert held.code in checked["violations"][0]["message"]


def test_slot_above_a_dependent_paused_only_by_this_order_is_not_flagged(
    admin,
    operator,
    chain,
):
    """B tựa lên ô giữ chỗ của A và chỉ dừng theo A (CASCADE{A}): ô trên B không bị
    báo ORDER_BLOCKED trong bộ chọn ô của A."""
    first, second = chain
    paused = reported(operator, first)

    cell = _slot(
        ok(admin.get(f"/api/work-orders/{paused.id}/target-slots?block=F5&bay=41")),
        "F5-41-1-3",
    )
    checked = ok(
        admin.get(f"/api/work-orders/{paused.id}/target-slots/check?slot=F5-41-1-3"),
    )

    for evaluation in (cell, checked):
        assert evaluation["rests_on"] == second.id
        assert "ORDER_BLOCKED" not in [
            item["code"] for item in evaluation["violations"]
        ]


def test_target_slots_of_a_released_order_show_its_own_slot_as_empty(admin, chain):
    """Story 4.8: bộ chọn ô mở cho lệnh chạy bình thường."""
    first, _ = chain

    old = _slot(
        ok(admin.get(f"/api/work-orders/{first.id}/target-slots?block=F5&bay=41")),
        "F5-41-1-1",
    )
    checked = ok(
        admin.get(f"/api/work-orders/{first.id}/target-slots/check?slot=F5-41-1-1"),
    )

    for evaluation in (old, checked):
        assert evaluation["state"] == "EMPTY"
        assert evaluation["eligible"] is True


def test_target_slots_checks_block_and_bay(admin, operator, chain):
    first, _ = chain
    paused = reported(operator, first)

    body = refused(
        admin.get(f"/api/work-orders/{paused.id}/target-slots?block=Z9&bay=1"),
        ErrorCode.VALIDATION_ERROR,
    )
    assert list(body["fields"]) == ["block"]
    refused(
        admin.get("/api/work-orders/999999999/target-slots?block=F5&bay=41"),
        ErrorCode.NOT_FOUND,
    )
