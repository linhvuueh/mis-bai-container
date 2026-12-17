"""I/O Matrix story 4.4 phần A: hàng đợi tác nghiệp (`GET /api/work-orders/queue`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định ghi
thẳng bằng ORM (F5, F6 khu xuất thường); RTG-07 phụ trách F5, RTG-03 phụ trách F4,
F6 chưa có RTG. Container đặt vào ô qua `yard.services.place`; lệnh tạo qua
`operations.services`. Giờ máy chủ đóng băng ở 10:00 ngày 29/11/2026 (giờ Việt Nam);
`created_at` của lệnh (CSDL ghi) đặt lại bằng ORM để kiểm thứ tự.
"""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import ErrorCode
from mis.common.pagination import MAX_LIMIT
from mis.common.permissions import PERMISSIONS
from mis.common.roles import Role
from mis.containers.rules.eligibility import NOT_CLEARED
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import TargetSource
from mis.operations.schemas import MAX_OFFSET
from mis.operations.schemas import RTG_FILTER_MAX_LENGTH
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import suspend

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

QUEUE = "/api/work-orders/queue"
NOW = vn(29, 10, 0)
ALLOWED = (Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR)
# Số lệnh đang hoạt động của fixture `three`; số lệnh của một cụm `_fill`.
ACTIVE_IN_THREE = 3
PER_BAY = 3


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtgs() -> dict[str, Equipment]:
    return {
        "RTG-07": create_equipment("RTG-07", blocks=("F5",)),
        "RTG-03": create_equipment("RTG-03", blocks=("F4",)),
    }


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def client_for(role: Role) -> tuple[Client, User]:
    user = UserFactory.create(role=role)
    client = Client()
    client.force_login(user)
    return client, user


def created_at(order_id: int, moment: datetime) -> None:
    WorkOrder.objects.filter(pk=order_id).update(created_at=moment)


def transfer(actor: Actor, serial: int, source: str, target: str, moment: datetime):
    """Một lệnh dời container đã phát hành, tạo lúc `moment`."""
    order = move_to(
        actor,
        create(actor, placed(serial, source), target).order,
        RELEASED,
    )
    created_at(order.id, moment)
    return order


def load(actor: Actor, serial: int, source: str, cut_off: datetime, moment: datetime):
    """Một lệnh xếp tàu (chưa phát hành) của container thuộc chuyến có cut-off
    `cut_off`, tạo lúc `moment`."""
    visit = create_vessel_visit(
        voyage_no=f"V{serial}",
        **schedule_with_cutoff(cut_off),
    )
    box = placed(serial, source, vessel_visit=visit)
    order = create(actor, box, None, kind=OrderKind.LOAD).order
    created_at(order.id, moment)
    return order


def codes(response) -> list[str]:
    assert response.status_code == HTTPStatus.OK, response.content
    return [item["code"] for item in response.json()["items"]]


@pytest.fixture
def three(actor, rtgs) -> dict[str, Any]:
    """Ba lệnh đang hoạt động, một lệnh đã xong và một lệnh đã hủy:
    - `late`: dời F5 → F5 (RTG-07), tạo 09:00;
    - `early`: dời F6 → F6 (chưa có RTG), tạo 08:00;
    - `load`: xếp tàu từ F6, cut-off sau 4 giờ 20 phút, tạo 09:30;
    - `done`: dời F5 → F5, đã xong;
    - `cancelled`: dời F5 → F5, đã hủy."""
    late = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 9))
    early = transfer(actor, 2, "F6-12-1-1", "F6-14-1-1", vn(29, 8))
    loading = load(
        actor,
        3,
        "F6-20-1-1",
        NOW + timedelta(hours=4, minutes=20),
        vn(29, 9, 30),
    )
    done = move_to(
        actor,
        create(actor, placed(4, "F5-40-1-1"), "F5-42-1-1").order,
        RELEASED,
        OrderStatus.IN_PROGRESS,
        OrderStatus.DONE,
    )
    to_cancel = transfer(actor, 5, "F5-44-1-1", "F5-46-1-1", vn(29, 7))
    cancelled = services.cancel_order(
        actor,
        to_cancel.id,
        to_cancel.version,
        "Nhầm",
    ).order
    assert cancelled.status is OrderStatus.CANCELLED
    return {
        "late": late,
        "early": early,
        "load": loading,
        "done": done,
        "cancelled": cancelled,
    }


# ---------------------------------------------------------------------------
# Thứ tự và nội dung dòng.
# ---------------------------------------------------------------------------


def test_dispatcher_reads_active_orders_in_queue_order(admin, three):
    response = admin.get(QUEUE)

    assert codes(response) == [
        three["load"].code,
        three["early"].code,
        three["late"].code,
    ]
    body = response.json()
    assert body["count"] == ACTIVE_IN_THREE
    assert three["done"].code not in codes(response)
    assert three["cancelled"].code not in codes(response)
    loading, early, late = body["items"]
    assert loading["priority_reason"] == "Cut-off còn 4 giờ 20 phút"
    assert loading["kind"] == "LOAD"
    assert loading["kind_label"] == "Xếp tàu"
    assert loading["status"] == "PLANNING"
    assert loading["status_label"] == "Đang lập"
    assert loading["source"]["code"] == "F6-20-1-1"
    assert loading["target"] is None
    assert loading["target_source"] is None
    assert loading["rtg_code"] is None
    assert early["priority_reason"] == "Tạo lúc 08:00"
    assert early["rtg_code"] is None
    assert late == {
        "id": three["late"].id,
        "code": three["late"].code,
        "kind": "TRANSFER",
        "kind_label": "Dời container",
        "status": "RELEASED",
        "status_label": "Đã phát hành",
        "container": late["container"],
        "source": {
            "code": "F5-31-1-1",
            "block_code": "F5",
            "bay": 31,
            "row": 1,
            "tier": 1,
        },
        "target": {
            "code": "F5-33-1-1",
            "block_code": "F5",
            "bay": 33,
            "row": 1,
            "tier": 1,
        },
        "rtg_code": "RTG-07",
        "rtg_pinned": False,
        "reassign": "ALLOWED",
        "target_source": "MANUAL",
        "priority_reason": "Tạo lúc 09:00",
        "issue": None,
        "resumable": False,
        "held": False,
        "created_at": late["created_at"],
        "version": three["late"].version,
        "target_change": None,
        # Lệnh gán tay không qua bộ tối ưu (story 7.3 phần B).
        "optimizer": None,
    }
    assert late["container"]["number_display"].startswith("TCXU 000001")


def test_queue_item_carries_the_unacknowledged_target_change(admin, actor, three):
    """Story 4.8 phần B: D5 báo lệnh có ô đích đổi mà Lái RTG chưa bấm Đã xem: `from`
    là ô Lái RTG đã biết, `by` là tên người đổi (khóa `from`, không phải `from_`)."""
    late = three["late"]
    services.retarget_order(actor, late.id, "F5-35-1-1", late.version, "Đổi ô")
    stored = WorkOrder.objects.get(pk=late.id).target_change

    response = admin.get(QUEUE)

    assert response.status_code == HTTPStatus.OK
    items = {item["code"]: item for item in response.json()["items"]}
    changed = items[late.code]
    assert changed["target"]["code"] == "F5-35-1-1"
    assert set(changed["target_change"]) == {"from", "by", "at"}
    assert changed["target_change"]["from"] == "F5-33-1-1"
    assert changed["target_change"]["by"] == stored["by_name"]
    assert changed["target_change"]["by"]
    # `at` là lúc đổi đã lưu (giờ đã đóng băng).
    at = datetime.fromisoformat(changed["target_change"]["at"])
    assert at == datetime.fromisoformat(stored["at"]) == NOW
    assert items[three["early"].code]["target_change"] is None


def test_load_far_from_cut_off_ranks_by_created_time(admin, actor, rtgs):
    first = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 9))
    far = load(actor, 2, "F6-20-1-1", NOW + timedelta(hours=6, minutes=1), vn(29, 8))
    passed = load(actor, 3, "F6-22-1-1", NOW - timedelta(minutes=65), vn(29, 9, 30))

    response = admin.get(QUEUE)

    assert codes(response) == [passed.code, far.code, first.code]
    reasons = [item["priority_reason"] for item in response.json()["items"]]
    assert reasons == ["Đã quá cut-off 1 giờ 5 phút", "Tạo lúc 08:00", "Tạo lúc 09:00"]


def test_suspended_order_shows_the_hc_sentence(admin, actor, rtgs):
    order = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 9))
    message = "Ô phía dưới của F5-33-1-1 không còn container."
    suspend([order.id], Reason(code=ReasonCode.HC_2, params={"message": message}))

    (item,) = admin.get(QUEUE).json()["items"]

    assert item["status"] == "SUSPENDED"
    assert item["status_label"] == "Tạm dừng"
    assert item["issue"] == message
    # Tạm dừng vì vi phạm HC: không "Bị giữ".
    assert item["held"] is False


def test_held_order_shows_held_reasons(admin, actor, rtgs):
    order = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 9))
    suspend(
        [order.id],
        Reason(
            code=ReasonCode.HELD,
            params={
                "held_reasons": [{"code": "VGM_MISSING", "message": "Chưa có VGM."}],
            },
        ),
    )

    (item,) = admin.get(QUEUE).json()["items"]

    assert item["issue"] == "Chưa có VGM."
    # Lệnh đã phát hành rồi tạm dừng vì container bị giữ cũng là "Bị giữ".
    assert item["status"] == "SUSPENDED"
    assert item["held"] is True


def test_reshuffle_goes_before_the_order_it_serves(admin, actor, rtgs):
    served = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 9))
    other = transfer(actor, 2, "F5-50-1-1", "F5-52-1-1", vn(29, 8))
    reshuffle = create(actor, placed(3, "F5-60-1-1"), "F5-62-1-1", OrderKind.RESHUFFLE)
    WorkOrder.objects.filter(pk=reshuffle.order.id).update(
        serves_id=served.id,
        created_at=vn(29, 9, 30),
    )

    response = admin.get(QUEUE)

    assert codes(response) == [other.code, reshuffle.order.code, served.code]
    assert response.json()["items"][1]["priority_reason"] == (
        f"Đảo chuyển cho lệnh {served.code}"
    )


def test_release_blocked_load_shows_the_blocked_sentence(admin, actor, rtgs):
    # Lượt mặc định chưa đủ điều kiện qua khu vực giám sát: phát hành bị chặn HELD.
    order = load(actor, 1, "F6-20-1-1", NOW + timedelta(hours=2), vn(29, 9))
    outcome = services.release_order(actor, order.id, order.version)
    assert outcome.released is False

    (item,) = admin.get(QUEUE).json()["items"]

    assert item["status"] == "PLANNING"
    assert item["issue"] == NOT_CLEARED
    assert item["held"] is True


def test_order_blocked_by_another_code_is_not_held(admin, actor, rtgs):
    """Story 6.5 phần B: `held` chỉ đúng với `blocked_reason` mã HELD; lệnh bị chặn vì
    vi phạm HC hiện câu lý do mà không "Bị giữ"."""
    order = load(actor, 1, "F6-20-1-1", NOW + timedelta(hours=2), vn(29, 9))
    message = "Ô phía dưới không còn container."
    blocked = Reason(code=ReasonCode.HC_2, params={"message": message})
    WorkOrder.objects.filter(pk=order.id).update(blocked_reason=blocked.to_json())

    (item,) = admin.get(QUEUE).json()["items"]

    assert item["issue"] == message
    assert item["held"] is False


def test_load_without_a_vessel_visit_ranks_by_created_time(admin, actor, rtgs):
    first = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 8))
    box = placed(2, "F6-20-1-1")
    loading = create(actor, box, None, kind=OrderKind.LOAD).order
    created_at(loading.id, vn(29, 9, 15))

    response = admin.get(QUEUE)

    assert codes(response) == [first.code, loading.code]
    assert response.json()["items"][1]["priority_reason"] == "Tạo lúc 09:15"


@entrypoint
def _gated_in(order_id: int, at: datetime) -> None:
    services.mark_gated_in_core(order_id, at)


def test_gate_order_with_a_gated_in_truck_ranks_before_an_older_transfer(
    admin,
    actor,
    rtgs,
):
    """Hạng 2 (story 5.4 phần A) qua đường thật: lệnh hạ bãi `origin = GATE` đã phát
    hành, `gated_in_at` ghi qua `operations.mark_gated_in_core`, đứng trước lệnh dời
    tạo sớm hơn, kèm câu "Xe đã gate-in HH:MM" (giờ Việt Nam)."""
    older = transfer(actor, 1, "F5-31-1-1", "F5-33-1-1", vn(29, 7))
    box = create_container(container_number(2), vgm_kg=20_000)
    gate = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
        S("F5-41-1-1"),
        TargetSource.MANUAL,
    ).order
    assert services.release_order(SYSTEM, gate.id, gate.version).released
    _gated_in(gate.id, vn(29, 9, 40))

    response = admin.get(QUEUE)

    assert codes(response) == [gate.code, older.code]
    first, second = response.json()["items"]
    assert first["kind"] == "YARD_IN"
    assert first["priority_reason"] == "Xe đã gate-in 09:40"
    assert second["priority_reason"] == "Tạo lúc 07:00"


def test_reshuffle_keeps_its_group_when_the_served_order_is_filtered_out(
    admin,
    actor,
    rtgs,
):
    # Lệnh được phục vụ thuộc RTG-03 (F4), lệnh đảo chuyển thuộc RTG-07 (F5).
    served = transfer(actor, 1, "F4-31-1-1", "F4-33-1-1", vn(29, 9))
    other = transfer(actor, 2, "F5-50-1-1", "F5-52-1-1", vn(29, 8))
    reshuffle = move_to(
        actor,
        create(actor, placed(3, "F5-60-1-1"), "F5-62-1-1", OrderKind.RESHUFFLE).order,
        RELEASED,
    )
    WorkOrder.objects.filter(pk=reshuffle.id).update(
        serves_id=served.id,
        created_at=vn(29, 7),
    )

    everything = admin.get(QUEUE)
    filtered = admin.get(QUEUE, {"rtg": "RTG-07"})

    assert codes(everything) == [other.code, reshuffle.code, served.code]
    assert codes(filtered) == [other.code, reshuffle.code]
    assert filtered.json()["items"][1]["priority_reason"] == (
        f"Đảo chuyển cho lệnh {served.code}"
    )


def test_empty_queue(admin):
    assert admin.get(QUEUE).json() == {"count": 0, "items": []}


# ---------------------------------------------------------------------------
# Lọc RTG, phân trang.
# ---------------------------------------------------------------------------


def test_filter_by_rtg_code(admin, three):
    assert codes(admin.get(QUEUE, {"rtg": "RTG-07"})) == [three["late"].code]
    assert codes(admin.get(QUEUE, {"rtg": "rtg-07"})) == [three["late"].code]


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_rtg_is_no_filter(admin, three, value):
    response = admin.get(QUEUE, {"rtg": value})

    assert response.json()["count"] == ACTIVE_IN_THREE


def test_filter_orders_without_rtg(admin, three):
    response = admin.get(QUEUE, {"rtg": "none"})

    assert codes(response) == [three["load"].code, three["early"].code]
    assert response.json()["count"] == len(codes(response))


@pytest.mark.parametrize("value", ["RTG-99", "RTG-03", "STS-01", "x"])
def test_unknown_or_idle_rtg_is_empty(admin, three, value):
    assert admin.get(QUEUE, {"rtg": value}).json() == {"count": 0, "items": []}


def test_sorted_before_paging(admin, three):
    response = admin.get(QUEUE, {"limit": 1, "offset": 1})

    assert codes(response) == [three["early"].code]
    assert response.json()["count"] == ACTIVE_IN_THREE
    assert codes(admin.get(QUEUE, {"limit": 2, "offset": 2})) == [three["late"].code]
    assert codes(admin.get(QUEUE, {"offset": 5})) == []


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": MAX_LIMIT + 1}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": MAX_OFFSET + 1}, "offset"),
        ({"rtg": "x" * (RTG_FILTER_MAX_LENGTH + 1)}, "rtg"),
    ],
)
def test_bad_query_is_422(admin, params, field):
    response = admin.get(QUEUE, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == ErrorCode.VALIDATION_ERROR.value
    assert field in body["fields"]


# ---------------------------------------------------------------------------
# Quyền và phạm vi của Lái RTG.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.MANAGER, Role.GATE])
def test_manager_and_gate_see_everything(three, role):
    client, _ = client_for(role)

    assert len(codes(client.get(QUEUE))) == ACTIVE_IN_THREE


def test_rtg_operator_sees_only_own_rtg(three, rtgs):
    client, user = client_for(Role.RTG_OPERATOR)
    make_assignment(rtgs["RTG-07"], user, NOW.date())

    assert codes(client.get(QUEUE)) == [three["late"].code]
    assert codes(client.get(QUEUE, {"rtg": "RTG-07"})) == [three["late"].code]
    assert codes(client.get(QUEUE, {"rtg": "RTG-03"})) == []
    assert codes(client.get(QUEUE, {"rtg": "none"})) == []


def test_rtg_operator_of_another_shift_sees_nothing(three, rtgs):
    client, user = client_for(Role.RTG_OPERATOR)
    make_assignment(rtgs["RTG-07"], user, NOW.date(), shift="NIGHT")

    assert client.get(QUEUE).json() == {"count": 0, "items": []}


def test_rtg_operator_without_assignment_sees_nothing(three):
    client, _ = client_for(Role.RTG_OPERATOR)

    assert client.get(QUEUE).json() == {"count": 0, "items": []}


def test_customer_is_denied(three):
    client, _ = client_for(Role.CUSTOMER)

    response = client.get(QUEUE)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == ErrorCode.PERMISSION_DENIED.value


def test_allowed_roles_match_the_matrix():
    assert PERMISSIONS["list_work_order_queue"] == frozenset(ALLOWED)


# ---------------------------------------------------------------------------
# Số câu SQL không tăng theo số lệnh.
# ---------------------------------------------------------------------------


def _fill(actor: Actor, bays: range) -> None:
    """Mỗi bay một cụm lệnh: dời có RTG, dời chưa có RTG, xếp tàu có cut-off."""
    for bay in bays:
        serial = bay * 3
        transfer(actor, serial, f"F5-{bay}-1-1", f"F5-{bay}-2-1", vn(29, 9))
        transfer(actor, serial + 1, f"F6-{bay}-1-1", f"F6-{bay}-2-1", vn(29, 8))
        load(actor, serial + 2, f"F4-{bay}-1-1", NOW + timedelta(hours=2), vn(29, 7))


def _queries(client: Client) -> int:
    with CaptureQueriesContext(connection) as captured:
        response = client.get(QUEUE)
    assert response.status_code == HTTPStatus.OK
    return len(captured.captured_queries)


def test_query_count_does_not_grow_with_orders(admin, actor, rtgs):
    _fill(actor, range(1, 3, 2))
    small = _queries(admin)
    more = range(3, 13, 2)
    _fill(actor, more)
    assert len(codes(admin.get(QUEUE))) == PER_BAY * (1 + len(more))

    assert _queries(admin) == small


def test_service_returns_a_page_with_dataclass_rows(actor, three):
    queue = services.list_work_order_queue(actor, limit=2)

    assert queue.count == ACTIVE_IN_THREE
    assert [row.code for row in queue.items] == [
        three["load"].code,
        three["early"].code,
    ]
    assert queue.items[0].kind is OrderKind.LOAD
