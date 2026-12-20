"""I/O Matrix story 4.3 phần A: bộ chọn ô (`GET /api/work-orders/transfer-slots`,
`…/check`) và tạo lệnh dời container (`POST /api/work-orders/transfers`).

Gọi qua `django.test.Client` (chuỗi middleware thật), phiên Điều độ/Quản trị. Bãi có 24
block mặc định ghi thẳng bằng ORM (F5, F6 khu xuất thường; H11 khu reefer xuất);
container đặt vào ô qua `yard.services.place`; lệnh khác tạo qua `operations.services`.
Bất biến claim của story 4.2 kiểm sau mọi test.
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connections
from django.db import transaction
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.correlation import correlation_scope
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import suspend
from mis.optimization.models import OptimizationJob
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

SLOTS = "/api/work-orders/transfer-slots"
CHECK = f"{SLOTS}/check"
TRANSFERS = "/api/work-orders/transfers"
DENIED = (Role.MANAGER, Role.GATE, Role.RTG_OPERATOR, Role.CUSTOMER)


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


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


def client_for(role: Role) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def list_slots(client: Client, container: Container | int, block: str, bay: Any):
    container_id = container if isinstance(container, int) else container.pk
    return client.get(SLOTS, {"container_id": container_id, "block": block, "bay": bay})


def check_slot(client: Client, container: Container | int, slot: str):
    container_id = container if isinstance(container, int) else container.pk
    return client.get(CHECK, {"container_id": container_id, "slot": slot})


def post_transfer(
    client: Client,
    container: Container | int,
    target: str,
    key: str | None = None,
):
    container_id = container if isinstance(container, int) else container.pk
    return client.post(
        TRANSFERS,
        data={"container_id": container_id, "target": target},
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def cells(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {cell["slot"]["code"]: cell for cell in body["slots"]}


def written() -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Lệnh, claim và số dòng nhật ký (để so "không ghi gì")."""
    return (
        list(WorkOrder.objects.order_by("pk").values()),
        list(SlotClaim.objects.order_by("pk").values()),
        AuditEntry.objects.count(),
    )


def assert_refused(response, code: ErrorCode, status: int = HTTPStatus.CONFLICT):
    assert response.status_code == status, response.content
    body = response.json()
    assert body["code"] == code.value
    return body


# ---------------------------------------------------------------------------
# Bộ chọn ô: một bay.
# ---------------------------------------------------------------------------


def test_io_bay_of_another_block(admin):
    moving = placed(1, "F5-31-2-1")
    placed(2, "F6-12-1-1")

    response = list_slots(admin, moving, "F6", 12)

    assert response.status_code == HTTPStatus.OK, response.content
    body = response.json()
    assert body["container"] == {
        "id": moving.pk,
        "number": moving.number,
        "number_display": format_number_display(moving.number),
        "slot": {
            "code": "F5-31-2-1",
            "block_code": "F5",
            "bay": 31,
            "row": 2,
            "tier": 1,
        },
    }
    assert (body["block_code"], body["bay"], body["rows"], body["tiers"]) == (
        "F6",
        12,
        6,
        4,
    )
    assert body["tier_limit"] == 4  # noqa: PLR2004
    assert len(body["slots"]) == 24  # noqa: PLR2004
    by_code = cells(body)
    assert by_code["F6-12-3-1"] == {
        "slot": {
            "code": "F6-12-3-1",
            "block_code": "F6",
            "bay": 12,
            "row": 3,
            "tier": 1,
        },
        "state": "EMPTY",
        "eligible": True,
        "violations": [],
        "rests_on": None,
        "warning": None,
    }
    taken = by_code["F6-12-1-1"]
    assert taken["state"] == "OCCUPIED"
    assert taken["eligible"] is False
    assert taken["violations"] == [
        {"code": "HC-1", "message": "Vi phạm HC-1: ô F6-12-1-1 đã có container."},
    ]


def test_io_slot_above_the_source_is_hc2(admin):
    moving = placed(1, "F5-31-2-1")

    by_code = cells(list_slots(admin, moving, "F5", 31).json())

    assert [issue["code"] for issue in by_code["F5-31-2-2"]["violations"]] == ["HC-2"]
    assert by_code["F5-31-2-1"]["state"] == "SOURCE"
    assert by_code["F5-31-2-1"]["violations"] == [
        {"code": "SOURCE", "message": "Container đang ở ô này."},
    ]


def test_io_resting_on_a_suspended_order_is_not_eligible(admin, actor):
    below = create(actor, placed(1, "F5-34-1-1"), "F6-12-1-1").order
    below = move_to(actor, below, RELEASED)
    moving = placed(2, "F5-31-2-1")

    eligible_before = cells(list_slots(admin, moving, "F6", 12).json())["F6-12-1-2"]
    suspend([below.id], HELD_REASON)
    after = cells(list_slots(admin, moving, "F6", 12).json())["F6-12-1-2"]

    assert eligible_before["eligible"] is True
    assert eligible_before["rests_on"] == below.id
    assert after["eligible"] is False
    assert after["rests_on"] == below.id
    assert after["violations"] == [
        {
            "code": "ORDER_BLOCKED",
            "message": f"Ô này phụ thuộc lệnh {below.code} đang tạm dừng.",
        },
    ]
    # Mã ô gõ tay: cùng kết luận.
    assert check_slot(admin, moving, "F6-12-1-2").json() == after


@pytest.mark.parametrize(
    ("block", "bay", "field"),
    [
        ("X9", 12, "block"),
        ("", 12, "block"),
        ("  ", 12, "block"),
        ("F6", 39, "bay"),
        ("F6", 0, "bay"),
        ("F6", "a", "bay"),
    ],
)
def test_wrong_block_or_bay_is_422_at_the_field(admin, block, bay, field):
    moving = placed(1, "F5-31-2-1")

    body = assert_refused(
        list_slots(admin, moving, block, bay),
        ErrorCode.VALIDATION_ERROR,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    )

    assert list(body["fields"]) == [field]


def test_missing_container_is_404_and_outside_the_yard_is_409(admin):
    outside = create_container(container_number(9))

    assert_refused(
        list_slots(admin, 999_999, "F6", 12),
        ErrorCode.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
    )
    body = assert_refused(
        list_slots(admin, outside, "F6", 12),
        ErrorCode.INVALID_TRANSITION,
    )
    assert outside.number in body["message"]
    assert_refused(
        check_slot(admin, outside, "F6-12-1-1"),
        ErrorCode.INVALID_TRANSITION,
    )


# ---------------------------------------------------------------------------
# Bộ chọn ô: mã ô gõ tay.
# ---------------------------------------------------------------------------


def test_check_one_slot_is_the_same_as_its_cell_of_the_bay(admin):
    moving = placed(1, "F5-31-2-1")
    placed(2, "F6-12-1-1")
    by_code = cells(list_slots(admin, moving, "F6", 12).json())

    for code in ("F6-12-1-1", "F6-12-1-2", "F6-12-3-1", "F6-12-3-2"):
        response = check_slot(admin, moving, code)
        assert response.status_code == HTTPStatus.OK, response.content
        assert response.json() == by_code[code]
    # Chữ thường, khoảng trắng hai đầu: cùng ô.
    assert check_slot(admin, moving, " f6-12-3-1 ").json() == by_code["F6-12-3-1"]


@pytest.mark.parametrize(
    ("slot", "message"),
    [
        ("F6-12", "Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3."),
        ("F6-012-1-1", "Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3."),
        ("X9-1-1-1", "Block X9 không có trong bãi."),
        ("F6-39-1-1", "Ô F6-39-1-1 nằm ngoài block F6 (block có 38 bay, 6 row)."),
        ("F6-12-1-5", "Ô F6-12-1-5 nằm ngoài block F6 (block có 4 tier)."),
    ],
)
def test_io_wrong_slot_code_is_422_at_slot(admin, slot, message):
    moving = placed(1, "F5-31-2-1")

    body = assert_refused(
        check_slot(admin, moving, slot),
        ErrorCode.VALIDATION_ERROR,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    )

    assert body["fields"] == {"slot": [message]}


# ---------------------------------------------------------------------------
# Tạo lệnh dời container.
# ---------------------------------------------------------------------------


def test_io_create_releases_a_manual_transfer(admin, dispatcher):
    rtg = create_equipment("RTG-07", blocks=("F5",))
    create_equipment("RTG-08", blocks=("F6",))
    moving = placed(1, "F5-31-2-1")
    key = str(uuid4())

    response = post_transfer(admin, moving, "F6-12-3-1", key)

    assert response.status_code == HTTPStatus.CREATED, response.content
    order = WorkOrder.objects.get()
    assert response.json() == {
        "id": order.pk,
        "code": order.code,
        "kind": "TRANSFER",
        "status": "RELEASED",
        "container": {
            "id": moving.pk,
            "number": moving.number,
            "number_display": format_number_display(moving.number),
        },
        "target": {
            "code": "F6-12-3-1",
            "block_code": "F6",
            "bay": 12,
            "row": 3,
            "tier": 1,
        },
        "target_source": "MANUAL",
        "rtg_code": "RTG-07",
        "version": order.version,
        "target_change": None,
    }
    assert (order.kind, order.status, order.origin, order.target_source) == (
        "TRANSFER",
        "RELEASED",
        "DISPATCHER",
        "MANUAL",
    )
    assert order.rtg_id == rtg.pk
    assert order.created_by_id == dispatcher.pk
    assert reserved_at("F6-12-3-1").holder_order_id == order.pk
    assert leaving_of(moving) == order.pk
    entries = AuditEntry.objects.filter(object_type="WorkOrder", object_id=order.pk)
    assert list(entries.order_by("pk").values_list("action", "actor_id")) == [
        ("WORK_ORDER_CREATE", dispatcher.pk),
        ("WORK_ORDER_RELEASE", dispatcher.pk),
    ]

    # Gửi lại cùng key: cùng phản hồi, không tạo lần hai.
    again = post_transfer(admin, moving, "F6-12-3-1", key)

    assert again.status_code == HTTPStatus.CREATED
    assert again.json() == response.json()
    assert WorkOrder.objects.count() == 1


def test_create_without_an_rtg_for_the_source_block(admin):
    moving = placed(1, "F5-31-2-1")

    response = post_transfer(admin, moving, "F6-12-3-1")

    assert response.status_code == HTTPStatus.CREATED, response.content
    assert response.json()["rtg_code"] is None
    assert response.json()["status"] == "RELEASED"


def test_io_slot_just_taken_is_slot_taken_and_writes_nothing(admin, actor):
    holder = create(actor, placed(1, "F5-34-1-1"), "F6-12-3-1").order
    move_to(actor, holder, RELEASED)
    moving = placed(2, "F5-31-2-1")
    before = written()

    body = assert_refused(
        post_transfer(admin, moving, "F6-12-3-1"),
        ErrorCode.SLOT_TAKEN,
    )

    assert body["message"] == "Ô F6-12-3-1 vừa được gán cho lệnh khác. Chọn ô khác."
    assert written() == before
    assert leaving_of(moving) is None


def test_target_holding_a_container_is_hc_violation_not_slot_taken(admin):
    """HC-1 vì ô có container (không phải ô vừa được lệnh khác giữ): 409 HC_VIOLATION
    kèm đủ `hc_violations`, không dùng câu "vừa được gán"."""
    placed(1, "F6-12-3-1")
    moving = placed(2, "F5-31-2-1")
    before = written()

    body = assert_refused(
        post_transfer(admin, moving, "F6-12-3-1"),
        ErrorCode.HC_VIOLATION,
    )

    assert body["hc_violations"] == [
        {"code": "HC-1", "message": "Vi phạm HC-1: ô F6-12-3-1 đã có container."},
    ]
    assert written() == before


def test_io_hc_violation_lists_every_violation_and_writes_nothing(admin):
    reefer = placed(1, "H11-5-1-1", kind="RF", set_temperature_c=-18)
    before = written()

    body = assert_refused(
        post_transfer(admin, reefer, "F6-12-3-1"),
        ErrorCode.HC_VIOLATION,
    )

    assert body["hc_violations"] == [
        {"code": "HC-5", "message": "Vi phạm HC-5: block F6 không phải khu reefer."},
    ]
    assert body["message"] == "Vi phạm HC-5: block F6 không phải khu reefer."
    assert written() == before


def test_io_buried_container_is_created_planning_with_a_reshuffle_job(admin):
    """Story 5.6: "Dời container" không còn từ chối container bị đè. Lệnh được tạo ở
    `PLANNING` (chưa giữ ô đích), bị chặn `BURIED`, và MIS đã yêu cầu job
    `RESHUFFLE`."""
    bottom = placed(1, "F5-31-2-1")
    top = placed(2, "F5-31-2-2")

    response = post_transfer(admin, bottom, "F6-12-3-1")

    assert response.status_code == HTTPStatus.CREATED, response.content
    body = response.json()
    assert body["status"] == "PLANNING"
    assert body["target"]["code"] == "F6-12-3-1"
    order = WorkOrder.objects.get(pk=body["id"])
    assert order.blocked_reason["code"] == "BURIED"
    assert leaving_of(bottom) == order.pk
    assert reserved_at("F6-12-3-1") is None
    job = OptimizationJob.objects.get(pk=order.current_job_id)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.pk,
    )
    assert [entry["container_number"] for entry in job.payload["request"]["place"]] == [
        top.number,
    ]
    assert job.payload["request"]["retrieve"]["container_number"] == bottom.number


def test_buried_container_with_another_refusal_is_still_refused(admin):
    """Lý do chặn khác (ô đích vi phạm HC, xét trước bị đè) vẫn 409 như cũ, không ghi
    gì, không có job."""
    bottom = placed(1, "H11-5-1-1", kind="RF", set_temperature_c=-18)
    placed(2, "H11-5-1-2")
    before = written()

    assert_refused(post_transfer(admin, bottom, "F6-12-3-1"), ErrorCode.HC_VIOLATION)

    assert written() == before
    assert not OptimizationJob.objects.exists()


def test_resting_on_a_suspended_order_is_order_blocked_and_writes_nothing(
    admin,
    actor,
):
    below = create(actor, placed(1, "F5-34-1-1"), "F6-12-1-1").order
    below = move_to(actor, below, RELEASED)
    suspend([below.id], HELD_REASON)
    moving = placed(2, "F5-31-2-1")
    before = written()

    body = assert_refused(
        post_transfer(admin, moving, "F6-12-1-2"),
        ErrorCode.ORDER_BLOCKED,
    )

    assert below.code in body["message"]
    assert written() == before


def test_resting_on_an_order_blocked_by_cascade_names_the_root(admin, actor):
    """Ô dưới giữ chỗ cho lệnh PENDING_APPROVAL bị chặn CASCADE từ lệnh R đang tạm
    dừng: bộ chọn ô và lúc ghi cùng nêu mã R."""
    root = create(actor, placed(1, "F5-34-1-1"), "F6-12-1-1").order
    root = move_to(actor, root, RELEASED)
    pending = create(actor, placed(2, "F5-35-1-1"), "F6-12-1-2").order
    pending = move_to(actor, pending, OrderStatus.PENDING_APPROVAL)
    suspend([root.id], HELD_REASON)
    blocked = WorkOrder.objects.get(pk=pending.id)
    assert blocked.status == "PENDING_APPROVAL"
    assert blocked.blocked_reason["code"] == "CASCADE"
    moving = placed(3, "F5-31-2-1")

    cell = cells(list_slots(admin, moving, "F6", 12).json())["F6-12-1-3"]
    before = written()
    body = assert_refused(
        post_transfer(admin, moving, "F6-12-1-3"),
        ErrorCode.ORDER_BLOCKED,
    )

    assert cell["eligible"] is False
    assert cell["rests_on"] == pending.id
    assert cell["violations"] == [
        {
            "code": "ORDER_BLOCKED",
            "message": f"Ô này phụ thuộc lệnh {root.code} đang tạm dừng.",
        },
    ]
    assert root.code in body["message"]
    assert pending.code not in body["message"]
    assert written() == before


def test_io_container_with_an_active_order_is_container_has_order(admin):
    moving = placed(1, "F5-31-2-1")
    first = post_transfer(admin, moving, "F6-12-3-1").json()

    body = assert_refused(
        post_transfer(admin, moving, "F6-12-4-1"),
        ErrorCode.CONTAINER_HAS_ORDER,
    )

    assert first["code"] in body["message"]
    assert WorkOrder.objects.count() == 1


def test_container_outside_the_yard_or_missing(admin):
    outside = create_container(container_number(9))

    assert_refused(
        post_transfer(admin, outside, "F6-12-3-1"),
        ErrorCode.INVALID_TRANSITION,
    )
    assert_refused(
        post_transfer(admin, 999_999, "F6-12-3-1"),
        ErrorCode.NOT_FOUND,
        HTTPStatus.NOT_FOUND,
    )
    assert WorkOrder.objects.count() == 0


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("F6-12", "Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3."),
        ("X9-1-1-1", "Block X9 không có trong bãi."),
        ("F6-39-1-1", "Ô F6-39-1-1 nằm ngoài block F6 (block có 38 bay, 6 row)."),
        ("F6-12-7-1", "Ô F6-12-7-1 nằm ngoài block F6 (block có 38 bay, 6 row)."),
        # Tier vượt số tier của block: 422 như bộ chọn ô, không phải 409 HC-3.
        ("F6-12-1-5", "Ô F6-12-1-5 nằm ngoài block F6 (block có 4 tier)."),
    ],
)
def test_wrong_target_is_422_at_target(admin, target, message):
    moving = placed(1, "F5-31-2-1")
    before = written()

    body = assert_refused(
        post_transfer(admin, moving, target),
        ErrorCode.VALIDATION_ERROR,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    )

    assert body["fields"] == {"target": [message]}
    assert written() == before
    # Bộ chọn ô cho cùng câu ở `slot`.
    assert check_slot(admin, moving, target).json()["fields"] == {"slot": [message]}


def test_missing_idempotency_key_is_422(admin):
    moving = placed(1, "F5-31-2-1")

    response = admin.post(
        TRANSFERS,
        data={"container_id": moving.pk, "target": "F6-12-3-1"},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert WorkOrder.objects.count() == 0


# ---------------------------------------------------------------------------
# Bộ chọn ô và lúc ghi cho cùng kết luận.
# ---------------------------------------------------------------------------


class _Rollback(Exception):  # noqa: N818 (tín hiệu rollback của test, không phải lỗi)
    pass


def _create_then_roll_back(actor: Actor, container: Container, slot: str) -> None:
    services.create_transfer_core(actor, container.pk, slot)
    raise _Rollback


def _writes_ok(actor: Actor, container: Container, slot: str) -> bool:
    """Tạo lệnh tới `slot` rồi rollback (savepoint, như `@entrypoint` nhưng không
    commit): lúc ghi có nhận không."""
    try:
        with correlation_scope(uuid4()), transaction.atomic():
            _create_then_roll_back(actor, container, slot)
    except _Rollback:
        return True
    except DomainError:
        return False
    return False


def test_every_slot_judged_eligible_is_accepted_at_write_time(actor):
    """Bãi có đủ loại ô: trống, có container (kể cả đè lên nguồn), giữ chỗ của lệnh
    đang chạy, giữ chỗ của lệnh tạm dừng, ô lơ lửng, ô ngay trên nguồn. Mỗi ô của hai
    bay: `evaluate` cho là đạt khi và chỉ khi POST vào ô đó thành công."""
    moving = placed(1, "F5-31-2-1")
    placed(2, "F5-31-1-1")
    placed(3, "F5-31-1-2")
    running = create(actor, placed(4, "F5-34-1-1"), "F5-31-3-1").order
    move_to(actor, running, RELEASED)
    paused = create(actor, placed(5, "F5-35-1-1"), "F5-31-4-1").order
    paused = move_to(actor, paused, RELEASED)
    suspend([paused.id], HELD_REASON)
    placed(6, "F6-12-1-1")
    placed(7, "F6-12-2-1")

    checked = 0
    for block, bay in (("F5", 31), ("F6", 12)):
        evaluation = services.list_transfer_slots(moving.pk, block, bay)
        for slot in evaluation.slots:
            assert _writes_ok(actor, moving, str(slot.slot)) is slot.eligible, (
                slot.slot,
                slot.violations,
            )
            checked += 1
        assert any(slot.eligible for slot in evaluation.slots)
        assert any(not slot.eligible for slot in evaluation.slots)
    assert checked == 48  # noqa: PLR2004
    assert WorkOrder.objects.filter(container=moving).count() == 0


def _with_order(actor: Actor) -> Container:
    box = placed(11, "F5-31-2-1")
    move_to(actor, create(actor, box, "F6-13-1-1").order, RELEASED)
    return box


@pytest.mark.parametrize(
    ("setup", "code"),
    [(_with_order, ErrorCode.CONTAINER_HAS_ORDER)],
    ids=["has-order"],
)
def test_unmovable_container_is_refused_by_the_picker_as_at_write_time(
    admin,
    actor,
    setup,
    code,
):
    """Container đã có lệnh đang hoạt động: mọi POST đều 409, nên bộ chọn ô cũng từ
    chối (cùng mã, cùng câu) thay vì cho ô nào là đạt. Container bị đè thì không còn bị
    từ chối (story 5.6, `test_picker_evaluates_a_buried_container`)."""
    moving = setup(actor)
    before = written()

    write = assert_refused(post_transfer(admin, moving, "F6-12-3-1"), code)
    bay = assert_refused(list_slots(admin, moving, "F6", 12), code)
    one = assert_refused(check_slot(admin, moving, "F6-12-3-1"), code)

    assert bay["message"] == one["message"] == write["message"]
    assert written() == before
    refused = [_writes_ok(actor, moving, f"F6-12-{row}-1") for row in range(1, 7)]
    assert refused == [False] * 6


def test_picker_evaluates_a_buried_container(admin):
    """Story 5.6: bộ chọn ô không còn từ chối container bị đè (409 CONTAINER_BURIED)."""
    bottom = placed(11, "F5-31-2-1")
    placed(12, "F5-31-2-2")

    bay = list_slots(admin, bottom, "F6", 12)
    one = check_slot(admin, bottom, "F6-12-3-1")

    assert bay.status_code == HTTPStatus.OK, bay.content
    assert cells(bay.json())["F6-12-3-1"]["eligible"] is True
    assert one.status_code == HTTPStatus.OK, one.content
    assert one.json()["eligible"] is True


# ---------------------------------------------------------------------------
# Đồng thời (NFR-05) và quyền.
# ---------------------------------------------------------------------------


def _race(calls: list[Callable[[], object]]) -> list[object]:
    """Chạy các lời gọi cùng lúc, mỗi lời gọi một luồng (một kết nối CSDL)."""
    barrier = threading.Barrier(len(calls))
    results: list[object] = [None] * len(calls)

    def worker(index: int, call: Callable[[], object]) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except DomainError as error:
            results[index] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(index, call))
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "Luồng bị treo."
    return results


@pytest.mark.django_db(transaction=True)
def test_io_two_requests_for_one_slot_exactly_one_wins(actor):
    first = placed(1, "F5-31-2-1")
    second = placed(2, "F5-32-2-1")

    results = _race(
        [
            lambda: services.create_transfer(actor, first.pk, "F6-12-3-1"),
            lambda: services.create_transfer(actor, second.pk, "F6-12-3-1"),
        ],
    )

    won = [
        result for result in results if isinstance(result, services.WorkOrderSummary)
    ]
    lost = [result for result in results if isinstance(result, DomainError)]
    assert len(won) == 1
    assert len(lost) == 1
    assert lost[0].code is ErrorCode.SLOT_TAKEN
    assert WorkOrder.objects.count() == 1
    assert reserved_at("F6-12-3-1").holder_order_id == won[0].id
    assert {leaving_of(first), leaving_of(second)} == {won[0].id, None}


@pytest.mark.parametrize("role", DENIED, ids=str)
def test_io_other_roles_are_403(role):
    client = client_for(role)
    moving = placed(1, "F5-31-2-1")

    for response in (
        list_slots(client, moving, "F6", 12),
        check_slot(client, moving, "F6-12-3-1"),
        post_transfer(client, moving, "F6-12-3-1"),
    ):
        assert_refused(response, ErrorCode.PERMISSION_DENIED, HTTPStatus.FORBIDDEN)
    assert WorkOrder.objects.count() == 0


def test_operation_ids_and_tag():
    from config.api import api  # noqa: PLC0415

    paths = api.get_openapi_schema()["paths"]

    assert paths[SLOTS]["get"]["operationId"] == "list_transfer_slots"
    assert paths[CHECK]["get"]["operationId"] == "check_transfer_slot"
    assert paths[TRANSFERS]["post"]["operationId"] == "create_transfer"
    for path, method in ((SLOTS, "get"), (CHECK, "get"), (TRANSFERS, "post")):
        assert paths[path][method]["tags"] == ["work-orders"]
