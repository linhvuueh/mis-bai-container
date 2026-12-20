"""I/O Matrix story 4.10: RTG bảo trì và tính lại RTG (`after_rtg_status_change`,
`after_rtg_blocks_change` trong `operations.services`).

Gọi đổi trạng thái và gán block qua `django.test.Client` (chuỗi middleware thật). Bãi
có 24 block mặc định; RTG-07 phụ trách F5, RTG-08 phụ trách F6, RTG-09 không phụ trách
block nào, F4 và F7 chưa có RTG. Lệnh dời container tạo và phát hành qua
`operations.services` (RTG theo block nguồn). Giờ máy chủ đóng băng ở 10:00 ngày
30/11/2026. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.catalog.models import Equipment
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import send
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import login
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import IN_PROGRESS
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.common.actors import Actor
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

RECOMPUTE = "WORK_ORDER_RTG_RECOMPUTE"
CABIN = "/api/cabin/orders"
ATTENTION = "/api/work-orders/attention"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg07() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def rtg08() -> Equipment:
    return create_equipment("RTG-08", blocks=("F6",))


@pytest.fixture
def rtg09() -> Equipment:
    return create_equipment("RTG-09")


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def admin(dispatcher) -> Client:
    return login(dispatcher)


def set_status(client: Client, code: str, status: str):
    return send(
        client,
        "post",
        f"/{code}/status",
        {"status": status},
        **{"Idempotency-Key": str(uuid4())},
    )


def assign(client: Client, code: str, blocks: list[str], version: int | None = None):
    current = Equipment.objects.get(code=code).version
    return send(
        client,
        "put",
        f"/{code}/blocks",
        {"version": current if version is None else version, "blocks": blocks},
    )


def pin(actor: Actor, order: WorkOrderView, rtg: Equipment) -> WorkOrderView:
    """Điều độ chuyển lệnh sang `rtg` (gán tay, `rtg_pinned`)."""
    services.reassign_order(actor, order.id, rtg.pk, order.version, "Gán tay")
    return view(order.id)


def recomputes(order: WorkOrderView | None = None) -> list[AuditEntry]:
    entries = AuditEntry.objects.filter(action=RECOMPUTE).order_by("pk")
    if order is not None:
        entries = entries.filter(object_id=order.id)
    return list(entries)


def cabin_codes(client: Client) -> list[str]:
    body = ok(client.get(CABIN))
    current = [] if body["current"] is None else [body["current"]["code"]]
    return current + [item["code"] for item in body["next"]]


def attention(client: Client) -> list[tuple[str, str]]:
    body = ok(client.get(ATTENTION))
    return [(item["order"]["code"], item["kind"]) for item in body["items"]]


# ---------------------------------------------------------------------------
# RTG chuyển bảo trì.
# ---------------------------------------------------------------------------


def test_io_maintenance_returns_unstarted_orders_to_the_queue(
    admin,
    actor,
    dispatcher,
    rtg07,
    rtg08,
):
    """L1 `RELEASED` ở F5 mất RTG (version + 1, nhật ký, "Cần xử lý" `NO_RTG`, cabin
    RTG-07 không còn thấy); L2 `IN_PROGRESS` giữ RTG-07 và vẫn ở cabin."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    l2 = move_to(actor, transfer(actor, 2, "F5-32-1-1", "F5-26-1-1"), IN_PROGRESS)
    on_07, _ = operator_on(rtg07)
    assert sorted(cabin_codes(on_07)) == sorted([l1.code, l2.code])

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    after = view(l1.id)
    assert after.rtg_id is None
    assert after.rtg_pinned is False
    assert after.status is OrderStatus.RELEASED
    assert after.version == l1.version + 1
    assert after.target == l1.target
    assert after.target_version == l1.target_version
    kept = view(l2.id)
    assert (kept.rtg_id, kept.version, kept.status) == (
        rtg07.pk,
        l2.version,
        OrderStatus.IN_PROGRESS,
    )
    (entry,) = recomputes()
    assert entry.object_id == l1.id
    assert entry.object_code == l1.code
    assert entry.actor_id == dispatcher.pk
    assert not entry.reason
    assert (entry.before["rtg_id"], entry.after["rtg_id"]) == (rtg07.pk, None)
    assert entry.after["version"] == l1.version + 1
    # Thiết bị vẫn có nhật ký đổi trạng thái như cũ.
    assert AuditEntry.objects.filter(action="EQUIPMENT_STATUS").count() == 1
    assert attention(admin) == [(l1.code, "NO_RTG")]
    assert cabin_codes(on_07) == [l2.code]


def test_io_suspended_orders_follow_where_they_were_suspended(actor, admin, rtg07):
    """Lệnh tạm dừng khi chưa làm được tính lại; tạm dừng khi đang làm giữ RTG."""
    waiting = move_to(actor, transfer(actor, 1, "F5-31-1-1", "F5-25-1-1"), SUSPENDED)
    started = move_to(
        actor,
        transfer(actor, 2, "F5-32-1-1", "F5-26-1-1"),
        IN_PROGRESS,
        SUSPENDED,
    )
    assert started.suspended_from is OrderStatus.IN_PROGRESS

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    assert view(waiting.id).rtg_id is None
    assert view(waiting.id).status is OrderStatus.SUSPENDED
    assert view(started.id).rtg_id == rtg07.pk
    assert [entry.object_id for entry in recomputes()] == [waiting.id]


def test_io_pinned_order_of_the_rtg_is_unpinned_and_recomputed(
    actor,
    admin,
    rtg07,
    rtg08,
):
    """L3 `RELEASED`, gán tay RTG-07, block làm việc F6 của RTG-08 `ACTIVE`: bỏ pin và
    sang RTG-08."""
    l3 = pin(actor, transfer(actor, 3, "F6-31-1-1", "F6-25-1-1"), rtg07)
    assert (l3.rtg_id, l3.rtg_pinned) == (rtg07.pk, True)

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    after = view(l3.id)
    assert (after.rtg_id, after.rtg_pinned) == (rtg08.pk, False)
    assert after.version == l3.version + 1
    (entry,) = recomputes(l3)
    assert (entry.before["rtg_pinned"], entry.after["rtg_pinned"]) == (True, False)
    assert (entry.before["rtg_id"], entry.after["rtg_id"]) == (rtg07.pk, rtg08.pk)


def test_io_pinned_unreleased_order_loses_its_rtg_until_release(
    actor,
    admin,
    rtg07,
    rtg08,
):
    """L4 `PLANNING`, gán tay RTG-07: bỏ pin, không có RTG (dù block làm việc F6 có
    RTG-08); lúc phát hành mới chọn RTG."""
    l4 = pin(actor, create(actor, placed(4, "F6-34-1-1"), "F6-28-1-1").order, rtg07)
    assert (l4.status, l4.rtg_id, l4.rtg_pinned) == (
        OrderStatus.PLANNING,
        rtg07.pk,
        True,
    )

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    after = view(l4.id)
    assert (after.status, after.rtg_id, after.rtg_pinned) == (
        OrderStatus.PLANNING,
        None,
        False,
    )
    assert after.version == l4.version + 1
    assert len(recomputes(l4)) == 1
    released = move_to(actor, after, RELEASED)
    assert released.rtg_id == rtg08.pk


def test_io_maintenance_clears_the_unseen_target_change(actor, admin, rtg07, rtg08):
    """Đổi RTG thì xóa lần đổi ô đích chưa xem (Lái RTG mới chưa từng biết ô cũ)."""
    l3 = pin(actor, transfer(actor, 3, "F6-31-1-1", "F6-25-1-1"), rtg07)
    ok(retarget(admin, l3, "F6-25-2-1"))
    assert view(l3.id).target_change is not None

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    after = view(l3.id)
    assert after.rtg_id == rtg08.pk
    assert after.target_change is None


def test_io_maintenance_rtg_takes_no_new_orders(actor, admin, rtg07):
    """RTG bảo trì không nhận lệnh mới: tạo `TRANSFER` hay phát hành lệnh trong block
    của nó cho `rtg_id` rỗng (lệnh hiện ở "Cần xử lý")."""
    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    created = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    planned = create(actor, placed(2, "F5-32-1-1"), "F5-26-1-1").order
    released = move_to(actor, planned, RELEASED)

    assert created.rtg_id is None
    assert released.rtg_id is None
    assert sorted(attention(admin)) == sorted(
        [(created.code, "NO_RTG"), (released.code, "NO_RTG")],
    )
    assert recomputes() == []


# ---------------------------------------------------------------------------
# RTG về hoạt động.
# ---------------------------------------------------------------------------


def test_io_back_to_active_takes_waiting_orders_of_its_blocks(
    actor,
    admin,
    rtg07,
    rtg08,
):
    """L1 chưa có RTG ở F5 nhận lại RTG-07, cả lệnh tạm dừng khi chưa làm ở F5 (vẫn tạm
    dừng); lệnh chưa có RTG ở F4 (không ai phụ trách), lệnh của RTG-08 ở F6 và lệnh chưa
    phát hành ở F5 không đổi."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    held = move_to(actor, transfer(actor, 5, "F5-35-1-1", "F5-29-1-1"), SUSPENDED)
    ok(set_status(admin, "RTG-07", "MAINTENANCE"))
    held = view(held.id)
    assert held.rtg_id is None
    elsewhere = transfer(actor, 2, "F4-31-1-1", "F4-25-1-1")
    other = transfer(actor, 3, "F6-31-1-1", "F6-25-1-1")
    planned = create(actor, placed(4, "F5-34-1-1"), "F5-28-1-1").order
    before = {order.id: view(order.id) for order in (elsewhere, other, planned)}
    waiting = view(l1.id)
    assert waiting.rtg_id is None

    ok(set_status(admin, "RTG-07", "ACTIVE"))

    after = view(l1.id)
    assert after.rtg_id == rtg07.pk
    assert after.version == waiting.version + 1
    assert {order_id: view(order_id) for order_id in before} == before
    entries = recomputes(l1)
    assert [(entry.before["rtg_id"], entry.after["rtg_id"]) for entry in entries] == [
        (rtg07.pk, None),
        (None, rtg07.pk),
    ]
    held_after = view(held.id)
    assert held_after.rtg_id == rtg07.pk
    assert (held_after.status, held_after.suspended_from) == (SUSPENDED, RELEASED)
    assert held_after.version == held.version + 1
    held_entries = recomputes(held)
    assert [
        (entry.before["rtg_id"], entry.after["rtg_id"]) for entry in held_entries
    ] == [(rtg07.pk, None), (None, rtg07.pk)]
    on_07, _ = operator_on(rtg07)
    assert sorted(cabin_codes(on_07)) == sorted([l1.code, held.code])
    assert [item for item in attention(admin) if item[1] == "NO_RTG"] == [
        (elsewhere.code, "NO_RTG"),
    ]


# ---------------------------------------------------------------------------
# Đổi RTG phụ trách block.
# ---------------------------------------------------------------------------


def test_io_moving_a_block_moves_its_released_orders(
    actor,
    admin,
    dispatcher,
    rtg07,
    rtg08,
):
    """F5 chuyển RTG-07 → RTG-08: L1 sang RTG-08 (lần đổi ô đích chưa xem bị xóa), lệnh
    tạm dừng khi chưa làm ở F5 cũng sang RTG-08 và vẫn tạm dừng; L5 gán tay RTG-07 ở F5
    và lệnh `IN_PROGRESS` ở F5 giữ RTG-07."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    ok(retarget(admin, l1, "F5-25-2-1"))
    l1 = view(l1.id)
    assert l1.target_change is not None
    l5 = move_to(
        actor,
        pin(actor, create(actor, placed(5, "F5-35-1-1"), "F5-29-1-1").order, rtg07),
        RELEASED,
    )
    assert (l5.rtg_id, l5.rtg_pinned) == (rtg07.pk, True)
    busy = move_to(actor, transfer(actor, 2, "F5-32-1-1", "F5-26-1-1"), IN_PROGRESS)
    held = move_to(actor, transfer(actor, 3, "F5-33-1-1", "F5-27-1-1"), SUSPENDED)

    ok(assign(admin, "RTG-08", ["F5", "F6"]))

    after = view(l1.id)
    assert after.rtg_id == rtg08.pk
    assert after.target_change is None
    assert after.version == l1.version + 1
    assert view(l5.id) == l5
    assert view(busy.id) == busy
    held_after = view(held.id)
    assert held_after.rtg_id == rtg08.pk
    assert (held_after.status, held_after.suspended_from) == (SUSPENDED, RELEASED)
    assert held_after.version == held.version + 1
    assert [entry.object_id for entry in recomputes()] == [l1.id, held.id]
    (entry,) = recomputes(l1)
    assert entry.actor_id == dispatcher.pk
    assert (entry.before["rtg_id"], entry.after["rtg_id"]) == (rtg07.pk, rtg08.pk)
    (held_entry,) = recomputes(held)
    assert (held_entry.before["rtg_id"], held_entry.after["rtg_id"]) == (
        rtg07.pk,
        rtg08.pk,
    )
    assert AuditEntry.objects.filter(action="EQUIPMENT_BLOCKS").count() == 2  # noqa: PLR2004


def test_io_cross_block_transfer_follows_its_source_block(actor, admin, rtg07, rtg09):
    """Lệnh dời từ F5 sang F6 làm việc ở block nguồn F5: đổi RTG của F6 không đụng tới
    nó, đổi RTG của F5 thì tính lại."""
    cross = transfer(actor, 6, "F5-36-1-1", "F6-30-1-1")
    assert cross.rtg_id == rtg07.pk

    ok(assign(admin, "RTG-09", ["F6"]))

    assert view(cross.id) == cross
    assert recomputes() == []

    ok(assign(admin, "RTG-09", ["F5", "F6"]))

    assert view(cross.id).rtg_id == rtg09.pk
    assert len(recomputes(cross)) == 1


def test_io_block_without_rtg_leaves_orders_without_rtg(actor, admin, rtg07):
    """Bỏ F5 khỏi RTG-07, không ai nhận: L1 không còn RTG, hiện "Cần xử lý" `NO_RTG`."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")

    ok(assign(admin, "RTG-07", []))

    assert view(l1.id).rtg_id is None
    assert attention(admin) == [(l1.code, "NO_RTG")]
    assert len(recomputes(l1)) == 1


def test_io_block_given_to_a_maintenance_rtg_leaves_orders_without_rtg(
    actor,
    admin,
    rtg07,
    rtg09,
):
    """F5 chuyển sang RTG-09 đang bảo trì: lệnh ở F5 không có RTG."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    ok(set_status(admin, "RTG-09", "MAINTENANCE"))

    ok(assign(admin, "RTG-09", ["F5"]))

    assert view(l1.id).rtg_id is None


def test_io_block_given_to_a_block_without_orders_changes_no_order(actor, admin, rtg07):
    """Gán F7 (không có lệnh) cho RTG-07: lệnh ở F5 giữ nguyên, không nhật ký lệnh."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")

    ok(assign(admin, "RTG-07", ["F5", "F7"]))

    assert view(l1.id) == l1
    assert recomputes() == []


# ---------------------------------------------------------------------------
# Bị từ chối, STS.
# ---------------------------------------------------------------------------


def test_io_same_status_is_409_and_changes_no_order(actor, admin, rtg07):
    """RTG-07 đang hoạt động, L1 ở F5 chưa có RTG (dữ liệu test): đổi trùng trạng thái
    thì 409 `INVALID_TRANSITION`, không lệnh nào đổi, không nhật ký."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    WorkOrder.objects.filter(pk=l1.id).update(rtg=None)
    before = written()

    refused(set_status(admin, "RTG-07", "ACTIVE"), ErrorCode.INVALID_TRANSITION)

    assert written() == before
    assert recomputes() == []


def test_io_maintenance_twice_is_409_and_changes_no_order(actor, admin, rtg07):
    transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    ok(set_status(admin, "RTG-07", "MAINTENANCE"))
    before = written()

    refused(set_status(admin, "RTG-07", "MAINTENANCE"), ErrorCode.INVALID_TRANSITION)

    assert written() == before
    assert len(recomputes()) == 1


def test_io_refused_assignment_changes_no_order(actor, admin, rtg07, rtg08):
    """Gán block với `version` cũ: 409 `STALE_VERSION`, không lệnh nào đổi."""
    transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    before = written()

    refused(assign(admin, "RTG-08", ["F5"], version=99), ErrorCode.STALE_VERSION)

    assert written() == before
    assert recomputes() == []


def test_io_sts_status_change_recomputes_nothing(actor, admin, rtg07):
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    create_equipment("QC15", "STS")

    ok(set_status(admin, "QC15", "MAINTENANCE"))

    assert view(l1.id) == l1
    assert recomputes() == []


def test_io_order_cancelled_or_done_is_not_recomputed(actor, admin, rtg07):
    done = move_to(
        actor,
        transfer(actor, 1, "F5-31-1-1", "F5-25-1-1"),
        IN_PROGRESS,
        OrderStatus.DONE,
    )
    pending = transfer(actor, 2, "F5-32-1-1", "F5-26-1-1")
    cancelled = services.cancel_work_order(actor, pending.id, pending.version, "Hủy")

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    assert view(done.id) == done
    assert view(cancelled.id).rtg_id == rtg07.pk
    assert recomputes() == []


# ---------------------------------------------------------------------------
# Khóa (AD-28).
# ---------------------------------------------------------------------------


def _first(sql: list[str], *parts: str) -> int:
    return next(
        index for index, text in enumerate(sql) if all(part in text for part in parts)
    )


def test_status_change_locks_orders_before_the_equipment(actor, admin, rtg07):
    """Advisory `(RTG_ASSIGNMENT, 0)`, rồi `SELECT … operations_workorder … ORDER BY id
    … FOR UPDATE`, rồi `SELECT … catalog_equipment … FOR UPDATE`."""
    transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    transfer(actor, 2, "F5-32-1-1", "F5-26-1-1")

    with CaptureQueriesContext(connection) as queries:
        ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    sql = [query["sql"] for query in queries.captured_queries]
    advisory = _first(sql, "pg_advisory_xact_lock(3::int4, 0::int4)")
    orders = _first(sql, 'FROM "operations_workorder"', "FOR UPDATE")
    equipment = _first(sql, 'FROM "catalog_equipment"', "FOR UPDATE")
    assert advisory < orders < equipment
    assert 'ORDER BY "operations_workorder"."id" ASC' in sql[orders]
    assert "NOWAIT" not in sql[orders]


def test_block_assignment_locks_orders_before_the_equipment(actor, admin, rtg07, rtg08):
    transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")

    with CaptureQueriesContext(connection) as queries:
        ok(assign(admin, "RTG-08", ["F5", "F6"]))

    sql = [query["sql"] for query in queries.captured_queries]
    advisory = _first(sql, "pg_advisory_xact_lock(3::int4, 0::int4)")
    orders = _first(sql, 'FROM "operations_workorder"', "FOR UPDATE")
    equipment = _first(sql, 'FROM "catalog_equipment"', "FOR UPDATE")
    blocks = _first(sql, 'FROM "catalog_block"', "FOR UPDATE")
    assert advisory < orders < equipment < blocks


def test_order_appearing_after_the_first_pass_is_locked_and_recomputed(
    actor,
    admin,
    monkeypatch,
    rtg07,
    rtg08,
):
    """Lệnh nhận RTG-07 sau lượt khóa một (như một lần phát hành vừa commit) được đọc
    lại sau khi ghi `catalog`, khóa NOWAIT và tính lại."""
    early = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    late = transfer(actor, 2, "F6-31-1-1", "F6-25-1-1")
    original = services._lock_recompute_orders  # noqa: SLF001
    first_pass: list[set[int]] = []

    def lock_then_release_late(scope: Any):
        locked = original(scope)
        first_pass.append(set(locked))
        WorkOrder.objects.filter(pk=late.id).update(rtg=rtg07)
        return locked

    monkeypatch.setattr(services, "_lock_recompute_orders", lock_then_release_late)
    nowait: list[set[int]] = []
    original_nowait = services._lock_orders_nowait  # noqa: SLF001

    def spy_nowait(order_ids: Any):
        ids = set(order_ids)
        nowait.append(ids)
        return original_nowait(ids)

    monkeypatch.setattr(services, "_lock_orders_nowait", spy_nowait)

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    assert first_pass == [{early.id}]
    assert nowait == [{late.id}]
    assert view(early.id).rtg_id is None
    # Block làm việc của `late` là F6 (RTG-08): tính lại thì sang RTG-08.
    assert view(late.id).rtg_id == rtg08.pk
    assert sorted(entry.object_id for entry in recomputes()) == sorted(
        [early.id, late.id],
    )


def test_order_started_before_the_lock_is_skipped(actor, admin, monkeypatch, rtg07):
    """Lệnh đọc được ở lượt một nhưng đã `IN_PROGRESS` khi khóa xong: hook lọc lại theo
    dữ liệu trong khóa, giữ RTG."""
    l1 = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    original = services._recompute_candidates  # noqa: SLF001
    calls: list[int] = []

    def candidates_then_start(scope: Any):
        found = original(scope)
        if not calls:
            WorkOrder.objects.filter(pk=l1.id).update(
                status=OrderStatus.IN_PROGRESS.value,
            )
        calls.append(len(found))
        return found

    monkeypatch.setattr(services, "_recompute_candidates", candidates_then_start)

    ok(set_status(admin, "RTG-07", "MAINTENANCE"))

    assert calls[0] == 1
    assert view(l1.id).rtg_id == rtg07.pk
    assert recomputes() == []


def test_block_assignment_locks_orders_appearing_after_the_first_pass(
    actor,
    admin,
    monkeypatch,
    rtg07,
    rtg08,
):
    """Gán block: lệnh ở F5 được phát hành cho RTG-07 sau lượt khóa một (như một lần
    phát hành vừa commit) được đọc lại sau khi ghi `catalog`, khóa NOWAIT và sang
    RTG-08."""
    early = transfer(actor, 1, "F5-31-1-1", "F5-25-1-1")
    late = create(actor, placed(2, "F5-32-1-1"), "F5-26-1-1").order
    original = services._lock_recompute_orders  # noqa: SLF001
    first_pass: list[set[int]] = []

    def lock_then_release_late(scope: Any):
        locked = original(scope)
        first_pass.append(set(locked))
        released = services.release_core(actor, late.id, late.version)
        assert released.order.rtg_id == rtg07.pk
        return locked

    monkeypatch.setattr(services, "_lock_recompute_orders", lock_then_release_late)
    nowait: list[set[int]] = []
    original_nowait = services._lock_orders_nowait  # noqa: SLF001

    def spy_nowait(order_ids: Any):
        ids = set(order_ids)
        nowait.append(ids)
        return original_nowait(ids)

    monkeypatch.setattr(services, "_lock_orders_nowait", spy_nowait)

    ok(assign(admin, "RTG-08", ["F5", "F6"]))

    assert first_pass == [{early.id}]
    # Bỏ lời gọi rỗng của chính lần phát hành (`_suspend_orphaned` không có lệnh nào).
    assert [ids for ids in nowait if ids] == [{late.id}]
    assert view(early.id).rtg_id == rtg08.pk
    after = view(late.id)
    assert (after.status, after.rtg_id) == (RELEASED, rtg08.pk)
    (entry,) = recomputes(after)
    assert (entry.before["rtg_id"], entry.after["rtg_id"]) == (rtg07.pk, rtg08.pk)
