"""I/O Matrix story 2.9 phần A: `GET /api/containers` (`list_containers`) và
`GET /api/containers/{number}` (`get_container`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định ghi
thẳng bằng ORM; lượt container, claim, Alert ghi thẳng bằng factory, trừ ca vòng đời
(đặt, dời, nhấc qua `yard.services` để có OperationEvent). Ca "seed 2.6" chạy phần bãi
mẫu thật ở quy mô nhỏ.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.core.serializers.json import DjangoJSONEncoder
from django.test import Client
from django.utils import timezone

from mis.audit import services as audit_services
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.audit.rules.events import YardExit
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.common.tests.test_session import POLL
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.rules.eligibility import NOT_CLEARED
from mis.containers.rules.iso6346 import CHECK_DIGIT_WRONG
from mis.containers.rules.iso6346 import NUMBER_INVALID
from mis.containers.rules.iso6346 import SEARCH_INVALID
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import seed
from mis.reporting.schemas import MAX_OFFSET
from mis.yard import services as yard_services
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

URL = "/api/containers"
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE)
DENIED = (Role.CUSTOMER, Role.RTG_OPERATOR)
NUMBER = container_number(75954)  # TCXU0759543
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
# Số câu SQL tối đa của một lần poll (`X-MIS-Poll: 1`, không lưu phiên), không phụ
# thuộc số lượt hay số sự kiện. Danh sách: phiên, người dùng; BEGIN, `SET TRANSACTION`;
# đếm, trang (kèm chuyến, số Alert mở); claim OCCUPIED, mã block; COMMIT. Chi tiết:
# lượt (kèm chuyến), Alert mở, claim, mã block, sự kiện, lệnh xếp tàu (story 6.5) thay
# cho đếm và trang.
MAX_LIST_QUERIES = 9
MAX_DETAIL_QUERIES = 11
ROW_KEYS = {
    "id",
    "number",
    "number_display",
    "stage",
    "kind",
    "direction",
    "vessel_visit",
    "pod",
    "customs_status",
    "slot",
    "load_eligible",
    "deliver_eligible",
    "held",
    "open_alert_count",
    "created_at",
}
VISIT_KEYS = (ROW_KEYS - {"open_alert_count"}) | {
    "exit_via",
    "vgm_kg",
    "imdg_class",
    "set_temperature_c",
    "held_reasons",
    "open_alerts",
    "events",
    "load_order",
}
EVENT_KEYS = {
    "id",
    "kind",
    "cause",
    "src",
    "dst",
    "exit_via",
    "suggestion_source",
    "reverses_id",
    "occurred_at",
}
_serials = iter(range(600_000, 999_999))


@pytest.fixture(autouse=True)
def _max_vgm(settings):
    settings.MIS_MAX_VGM_KG = 30_480


def client_for(role: Role = Role.DISPATCHER_ADMIN) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def get(path: str = "", client: Client | None = None, **headers: str) -> Any:
    response = (client or client_for()).get(f"{URL}{path}", headers=headers)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def visit(number: str | None = None, **values: Any) -> Container:
    """Một lượt (mặc định hàng xuất GP EXPECTED, số mới)."""
    return create_container(number or container_number(next(_serials)), **values)


def in_yard(slot: str, number: str | None = None, **values: Any) -> Container:
    """Một lượt IN_YARD có claim OCCUPIED ở `slot`."""
    container = visit(number, stage="IN_YARD", **values)
    create_claim(container, slot)
    return container


def ids(body: dict[str, Any]) -> list[int]:
    return [row["id"] for row in body["items"]]


def json_time(value) -> str:
    """Cùng cách định dạng giờ với phản hồi của Ninja (tới mili giây, `Z`)."""
    return DjangoJSONEncoder().default(value)


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def assert_422(response, field: str, message: str) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    assert response.json() == {
        "code": ErrorCode.VALIDATION_ERROR.value,
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {field: [message]},
    }


# ------------------------------------------------------------------------------------
# Chi tiết theo số.
# ------------------------------------------------------------------------------------


def test_one_number_with_two_visits_newest_first():
    create_default_blocks()
    old = visit(
        NUMBER,
        stage="DEPARTED",
        exit_via="VESSEL",
        created_at=timezone.now() - timedelta(days=3),
    )
    new = in_yard("F5-31-1-1", NUMBER, vgm_kg=21_000)

    body = get(f"/{NUMBER}")

    assert body["number"] == NUMBER
    assert body["number_display"] == "TCXU 075954 3"
    assert [item["id"] for item in body["visits"]] == [new.pk, old.pk]
    current, previous = body["visits"]
    assert set(current) == VISIT_KEYS
    assert current["stage"] == "IN_YARD"
    assert current["slot"] == {
        "code": "F5-31-1-1",
        "block_code": "F5",
        "bay": 31,
        "row": 1,
        "tier": 1,
    }
    assert current["exit_via"] is None
    assert previous["stage"] == "DEPARTED"
    assert previous["slot"] is None
    assert previous["exit_via"] == "VESSEL"
    assert previous["created_at"] == json_time(
        Container.objects.get(pk=old.pk).created_at,
    )


def test_visit_fields_without_seal_or_personal_data():
    create_default_blocks()
    vessel = create_vessel_visit("MSC ANNA", "245N")
    container = in_yard(
        "H11-5-1-1",
        NUMBER,
        kind="RF",
        set_temperature_c=Decimal("-18.0"),
        vgm_kg=24_000,
        pod="SGSIN",
        vessel_visit=vessel,
        customs_status="CLEARED",
        seal_no="SEAL0001",
    )

    [item] = get(f"/{NUMBER}")["visits"]

    assert item == {
        "id": container.pk,
        "number": NUMBER,
        "number_display": "TCXU 075954 3",
        "stage": "IN_YARD",
        "kind": "RF",
        "direction": "EXPORT",
        "vessel_visit": {"id": vessel.pk, "label": "MSC ANNA / 245N"},
        "pod": "SGSIN",
        "customs_status": "CLEARED",
        "slot": {
            "code": "H11-5-1-1",
            "block_code": "H11",
            "bay": 5,
            "row": 1,
            "tier": 1,
        },
        "load_eligible": True,
        "deliver_eligible": True,
        "held": False,
        "created_at": json_time(Container.objects.get(pk=container.pk).created_at),
        "exit_via": None,
        "vgm_kg": 24_000,
        "imdg_class": None,
        "set_temperature_c": -18.0,
        "held_reasons": [],
        "open_alerts": [],
        "events": [],
        "load_order": None,
    }
    assert "SEAL0001" not in str(item)


@pytest.mark.parametrize(
    "raw",
    ["tcxu%20075954%203", "TCXU%20075954%203", "tcxu0759543", "%20TCXU0759543%20"],
    ids=["thuong-co-cach", "hoa-co-cach", "thuong-lien", "cach-hai-dau"],
)
def test_number_is_normalized(raw):
    create_default_blocks()
    in_yard("F5-31-1-1", NUMBER)

    assert get(f"/{raw}") == get(f"/{NUMBER}")


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("TCXU0759544", CHECK_DIGIT_WRONG),
        ("TCXA0759543", NUMBER_INVALID),
        ("TCXU075954", NUMBER_INVALID),
        ("%C3%9F", NUMBER_INVALID),
    ],
    ids=["sai-chu-so-kiem-tra", "sai-chu-loai", "thieu-so", "unicode"],
)
def test_invalid_number_is_422(raw, message):
    assert_422(client_for().get(f"{URL}/{raw}"), "number", message)


def test_unknown_number_is_404():
    create_default_blocks()
    in_yard("F5-31-1-1", container_number(1))

    response = client_for().get(f"{URL}/{NUMBER}")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json() == {
        "code": ErrorCode.NOT_FOUND.value,
        "message": ERROR_MESSAGES[ErrorCode.NOT_FOUND],
        "fields": {},
    }


def test_lifecycle_place_move_remove_to_vessel():
    create_default_blocks()
    container = visit(NUMBER, vgm_kg=20_000)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=container.pk,
            slot=Slot.parse("F5-31-1-1"),
            cause=EventCause.SEED,
        ),
    )
    run(
        lambda: yard_services.move(
            SYSTEM,
            container_id=container.pk,
            target=Slot.parse("F5-31-2-1"),
            cause=EventCause.SEED,
        ),
    )
    run(
        lambda: yard_services.remove(
            SYSTEM,
            container_id=container.pk,
            exit_via=YardExit.VESSEL,
            cause=EventCause.SEED,
        ),
    )
    recorded = list(
        OperationEvent.objects.filter(container_id=container.pk).order_by("id"),
    )

    [item] = get(f"/{NUMBER}")["visits"]

    assert item["stage"] == "DEPARTED"
    assert item["exit_via"] == "VESSEL"
    assert item["slot"] is None
    events = item["events"]
    assert all(set(event) == EVENT_KEYS for event in events)
    assert [event["kind"] for event in events] == ["PLACE", "MOVE", "REMOVE"]
    assert [event["id"] for event in events] == [event.pk for event in recorded]
    place, move, remove = events
    assert place["src"] is None
    assert place["dst"]["code"] == "F5-31-1-1"
    assert move["src"]["code"] == "F5-31-1-1"
    assert move["dst"] == {
        "code": "F5-31-2-1",
        "block_code": "F5",
        "bay": 31,
        "row": 2,
        "tier": 1,
    }
    assert move["exit_via"] is None
    assert remove["src"]["code"] == "F5-31-2-1"
    assert remove["dst"] is None
    assert remove["exit_via"] == "VESSEL"
    assert {event["cause"] for event in events} == {"SEED"}
    assert remove["suggestion_source"] is None
    assert remove["reverses_id"] is None
    assert remove["occurred_at"] == json_time(recorded[2].occurred_at)
    # Sổ không trả tác nhân hay mã lời gọi.
    assert "actor" not in str(item)
    assert "correlation" not in str(item)


def test_gate_in_then_place_lists_the_gate_milestone_without_slots():
    """Story 5.4 phần A: xe vào cổng (GATE_IN, mốc không ô) rồi lệnh hạ bãi đặt
    container (PLACE); sổ trả đúng thứ tự, GATE_IN không có ô nguồn, ô đích."""
    create_default_blocks()
    container = visit(NUMBER, vgm_kg=20_000)
    run(
        lambda: audit_services.record_event(
            SYSTEM,
            kind=EventKind.GATE_IN,
            cause=EventCause.ORDER,
            container_id=container.pk,
            container_number=container.number,
            order=EventOrder(
                order_id=1,
                order_kind="YARD_IN",
                equipment_id=None,
                suggestion_source="FALLBACK",
            ),
        ),
    )
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=container.pk,
            slot=Slot.parse("F5-31-1-1"),
            cause=EventCause.SEED,
        ),
    )

    [item] = get(f"/{NUMBER}")["visits"]

    events = item["events"]
    assert all(set(event) == EVENT_KEYS for event in events)
    assert [event["kind"] for event in events] == ["GATE_IN", "PLACE"]
    gate_in, place = events
    assert (gate_in["src"], gate_in["dst"], gate_in["exit_via"]) == (None, None, None)
    assert gate_in["cause"] == "ORDER"
    assert gate_in["suggestion_source"] == "FALLBACK"
    assert place["dst"]["code"] == "F5-31-1-1"
    assert item["slot"]["code"] == "F5-31-1-1"


def test_events_belong_to_their_own_visit():
    """Hai lượt cùng số: mỗi lượt chỉ có sự kiện của chính nó."""
    create_default_blocks()
    first = visit(NUMBER, vgm_kg=20_000)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=first.pk,
            slot=Slot.parse("F5-31-1-1"),
            cause=EventCause.SEED,
        ),
    )
    run(
        lambda: yard_services.remove(
            SYSTEM,
            container_id=first.pk,
            exit_via=YardExit.VESSEL,
            cause=EventCause.SEED,
        ),
    )
    second = in_yard("F6-1-1-1", NUMBER)

    current, previous = get(f"/{NUMBER}")["visits"]

    assert current["id"] == second.pk
    assert current["events"] == []
    assert previous["id"] == first.pk
    assert [event["kind"] for event in previous["events"]] == ["PLACE", "REMOVE"]


def test_held_export_with_open_seal_alert():
    create_default_blocks()
    container = in_yard("F5-31-1-1", NUMBER, vgm_kg=20_000)
    seal = create_alert(
        container,
        "SEAL_MISMATCH",
        detail="Seal khai lệch seal thực tế.",
    )
    create_alert(container, "VGM_EXCEEDED", detail="Đã gỡ.", status="RESOLVED")

    [item] = get(f"/{NUMBER}")["visits"]
    [row] = get()["items"]

    assert item["held"] is True
    assert item["load_eligible"] is False
    assert {"code": "NOT_CLEARED", "message": NOT_CLEARED} in item["held_reasons"]
    assert [reason["code"] for reason in item["held_reasons"]] == [
        "NOT_CLEARED",
        "OPEN_ALERT",
    ]
    # `id` để gỡ cảnh báo từ D7 (story 3.4).
    assert item["open_alerts"] == [
        {
            "id": seal.pk,
            "kind": "SEAL_MISMATCH",
            "detail": "Seal khai lệch seal thực tế.",
        },
    ]
    eligibility = containers_services.container_eligibility(container)
    assert [reason.message for reason in eligibility.held_reasons] == [
        reason["message"] for reason in item["held_reasons"]
    ]
    assert row["held"] is True
    assert row["open_alert_count"] == 1


# ------------------------------------------------------------------------------------
# Danh sách.
# ------------------------------------------------------------------------------------


def test_list_row_fields():
    create_default_blocks()
    vessel = create_vessel_visit("MSC ANNA", "245N")
    container = in_yard(
        "F5-31-1-1",
        NUMBER,
        vgm_kg=20_000,
        pod="SGSIN",
        vessel_visit=vessel,
        customs_status="CLEARED",
        seal_no="SEAL0001",
    )

    body = get()

    assert body["count"] == 1
    [row] = body["items"]
    assert set(row) == ROW_KEYS
    assert row == {
        "id": container.pk,
        "number": NUMBER,
        "number_display": "TCXU 075954 3",
        "stage": "IN_YARD",
        "kind": "GP",
        "direction": "EXPORT",
        "vessel_visit": {"id": vessel.pk, "label": "MSC ANNA / 245N"},
        "pod": "SGSIN",
        "customs_status": "CLEARED",
        "slot": {
            "code": "F5-31-1-1",
            "block_code": "F5",
            "bay": 31,
            "row": 1,
            "tier": 1,
        },
        "load_eligible": True,
        "deliver_eligible": True,
        "held": False,
        "open_alert_count": 0,
        "created_at": json_time(Container.objects.get(pk=container.pk).created_at),
    }
    assert "SEAL0001" not in str(body)


def test_reserved_claim_is_not_the_slot():
    create_default_blocks()
    container = visit()
    create_claim(container, "F5-31-1-1", "RESERVED")

    [row] = get()["items"]

    assert row["stage"] == "EXPECTED"
    assert row["slot"] is None


def test_default_lists_only_open_visits():
    create_default_blocks()
    yard = in_yard("F5-31-1-1")
    expected = visit()
    visit(stage="DEPARTED", exit_via="GATE")
    visit(stage="VOID")
    truck = visit(stage="ON_TRUCK")

    body = get()

    assert sorted(ids(body)) == sorted([yard.pk, expected.pk, truck.pk])
    assert body["count"] == 3  # noqa: PLR2004


def test_stage_filter_includes_closed_visits():
    create_default_blocks()
    in_yard("F5-31-1-1")
    departed = visit(stage="DEPARTED", exit_via="GATE")
    void = visit(stage="VOID")

    body = get("?stage=DEPARTED&stage=VOID")

    assert sorted(ids(body)) == sorted([departed.pk, void.pk])


def test_stage_and_vessel_visit_filters_are_and_and_count_is_before_paging():
    create_default_blocks()
    anna = create_vessel_visit("MSC ANNA", "245N")
    bella = create_vessel_visit("MSC BELLA", "1W")
    match = [in_yard(f"F5-31-{row}-1", vessel_visit=anna) for row in range(1, 4)]
    visit(vessel_visit=anna)  # EXPECTED
    in_yard("F5-32-1-1", vessel_visit=bella)
    in_yard("F5-33-1-1")

    body = get(f"?stage=IN_YARD&vessel_visit_id={anna.pk}&limit=2")
    both = get(f"?vessel_visit_id={anna.pk}&vessel_visit_id={bella.pk}")

    assert body["count"] == 3  # noqa: PLR2004
    assert ids(body) == [match[2].pk, match[1].pk]
    assert both["count"] == 5  # noqa: PLR2004


@pytest.mark.parametrize("q", ["0759", "tcxu%2007", "TCXU0759543", "543"])
def test_q_matches_any_part_of_the_number_of_open_visits(q):
    create_default_blocks()
    hit = in_yard("F5-31-1-1", NUMBER)
    other_owner = visit(container_number(75954, owner="MIN"))
    visit(NUMBER, stage="DEPARTED", exit_via="GATE")
    visit(container_number(123456))

    body = get(f"?q={q}")

    fragment = q.replace("%20", "").upper()
    wanted = {
        container.pk for container in (hit, other_owner) if fragment in container.number
    }
    assert hit.pk in wanted
    assert set(ids(body)) == wanted
    assert body["count"] == len(wanted)


def test_q_with_stage_finds_closed_visits():
    create_default_blocks()
    departed = visit(NUMBER, stage="DEPARTED", exit_via="GATE")

    assert ids(get("?q=0759&stage=DEPARTED")) == [departed.pk]


def test_held_filter_matches_evaluate():
    create_default_blocks()
    cleared = {"customs_status": "CLEARED", "vgm_kg": 20_000}
    visits = [
        # Hàng xuất đủ điều kiện xếp: không bị giữ.
        in_yard("F5-31-1-1", **cleared),
        # Hàng xuất chưa thông quan; thiếu VGM; VGM vượt mức.
        in_yard("F5-31-2-1", vgm_kg=20_000),
        in_yard("F5-31-3-1", customs_status="CLEARED"),
        in_yard("F5-31-4-1", customs_status="CLEARED", vgm_kg=40_000),
        # Hàng nhập thông quan, không Alert: không bị giữ; có Alert mở: bị giữ.
        in_yard("F7-1-1-1", direction="IMPORT", customs_status="CLEARED"),
        in_yard("F7-1-2-1", direction="IMPORT", customs_status="CLEARED"),
        # Rỗng chưa thông quan.
        in_yard("F11-1-1-1", direction="EMPTY"),
        visit(**cleared),
    ]
    create_alert(visits[5], "ATTRIBUTE_MISMATCH", data={"fields": {"pod": {}}})
    expected = {
        container.pk: containers_services.container_eligibility(container).held
        for container in visits
    }

    held = get("?held=true")
    free = get("?held=false")
    rows = {row["id"]: row for row in get()["items"]}

    assert set(ids(held)) == {pk for pk, value in expected.items() if value}
    assert set(ids(free)) == {pk for pk, value in expected.items() if not value}
    assert held["count"] + free["count"] == len(visits)
    for container in visits:
        eligibility = containers_services.container_eligibility(container)
        row = rows[container.pk]
        assert (row["held"], row["load_eligible"], row["deliver_eligible"]) == (
            eligibility.held,
            eligibility.load_ok,
            eligibility.deliver_ok,
        )


@pytest.mark.parametrize(
    "offset",
    ["99999999999999999999", str(MAX_OFFSET + 1)],
    ids=["20-chu-so", "qua-max-offset"],
)
def test_offset_beyond_bigint_is_422(offset):
    response = client_for().get(f"{URL}?offset={offset}")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR.value
    assert list(response.json()["fields"]) == ["offset"]


def test_largest_offset_is_an_empty_page():
    create_default_blocks()
    visit()

    body = get(f"?limit=200&offset={MAX_OFFSET}")

    assert body["items"] == []
    assert body["count"] == 1


def test_paging_limit_and_offset():
    create_default_blocks()
    created = [visit() for _ in range(5)]
    newest_first = [container.pk for container in reversed(created)]

    body = get("?limit=2&offset=2")

    assert body["count"] == 5  # noqa: PLR2004
    assert ids(body) == newest_first[2:4]
    assert ids(get("?offset=10")) == []


def test_ordering():
    create_default_blocks()
    now = timezone.now()
    middle = visit(container_number(500), created_at=now - timedelta(hours=1))
    first = visit(container_number(100), created_at=now)
    last = visit(container_number(900), created_at=now - timedelta(hours=2))

    assert ids(get()) == [first.pk, middle.pk, last.pk]
    assert ids(get("?ordering=-created_at")) == [first.pk, middle.pk, last.pk]
    assert ids(get("?ordering=created_at")) == [last.pk, middle.pk, first.pk]
    assert ids(get("?ordering=number")) == [first.pk, middle.pk, last.pk]
    assert ids(get("?ordering=-number")) == [last.pk, middle.pk, first.pk]


def test_number_ordering_puts_the_newest_visit_of_a_number_first():
    """Cùng số container: lượt tạo sau (`-created_at`) đứng trước, ở cả hai chiều."""
    create_default_blocks()
    now = timezone.now()
    old = visit(
        NUMBER,
        stage="DEPARTED",
        exit_via="VESSEL",
        created_at=now - timedelta(days=2),
    )
    new = in_yard("F5-31-1-1", NUMBER, created_at=now - timedelta(days=1))
    other = in_yard("F5-31-2-1", container_number(900_000), created_at=now)
    stages = "stage=DEPARTED&stage=IN_YARD"

    assert ids(get(f"?{stages}&ordering=number")) == [new.pk, old.pk, other.pk]
    assert ids(get(f"?{stages}&ordering=-number")) == [other.pk, new.pk, old.pk]


@pytest.mark.parametrize(
    ("query", "field", "message"),
    [
        ("?stage=FOO", "stage", "Giá trị không nằm trong danh sách cho phép."),
        (
            "?stage=IN_YARD&stage=FOO",
            "stage",
            "Giá trị không nằm trong danh sách cho phép.",
        ),
        ("?ordering=vgm", "ordering", "Giá trị không nằm trong danh sách cho phép."),
        ("?q=TC-X", "q", SEARCH_INVALID),
        ("?q=", "q", SEARCH_INVALID),
        ("?q=%20%20", "q", SEARCH_INVALID),
        ("?q=TCXU07595431", "q", SEARCH_INVALID),
        ("?q=%C4%90", "q", SEARCH_INVALID),
        ("?held=maybe", "held", "Phải là đúng hoặc sai."),
        ("?vessel_visit_id=0", "vessel_visit_id", "Giá trị không hợp lệ."),
        ("?vessel_visit_id=abc", "vessel_visit_id", "Phải là số nguyên."),
        ("?limit=0", "limit", "Giá trị không hợp lệ."),
        ("?limit=201", "limit", "Giá trị không hợp lệ."),
        ("?offset=-1", "offset", "Giá trị không hợp lệ."),
        ("?" + "&".join(["stage=IN_YARD"] * 51), "stage", "Giá trị không hợp lệ."),
    ],
    ids=[
        "stage",
        "stage-lap",
        "ordering",
        "q-gach-noi",
        "q-rong",
        "q-khoang-trang",
        "q-qua-11",
        "q-unicode",
        "held",
        "id-0",
        "id-chu",
        "limit-0",
        "limit-qua-200",
        "offset-am",
        "qua-50-stage",
    ],
)
def test_invalid_filter_is_422_on_the_field(query, field, message):
    assert_422(client_for().get(f"{URL}{query}"), field, message)


# ------------------------------------------------------------------------------------
# Quyền, số câu SQL.
# ------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS, ids=str)
def test_readers_get_200(role):
    create_default_blocks()
    in_yard("F5-31-1-1", NUMBER)
    client = client_for(role)

    assert get("", client)["count"] == 1
    assert len(get(f"/{NUMBER}", client)["visits"]) == 1


@pytest.mark.parametrize("role", DENIED, ids=str)
@pytest.mark.parametrize("path", ["", f"/{NUMBER}"])
def test_customer_and_rtg_operator_are_403(role, path):
    response = client_for(role).get(f"{URL}{path}")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == ErrorCode.PERMISSION_DENIED.value


def test_operation_ids():
    from config.api import api  # noqa: PLC0415

    paths = api.get_openapi_schema()["paths"]

    assert paths["/api/containers"]["get"]["operationId"] == "list_containers"
    assert paths["/api/containers/{number}"]["get"]["operationId"] == "get_container"


@pytest.mark.django_db(transaction=True)
def test_query_count_does_not_depend_on_visit_or_event_count(
    django_assert_max_num_queries,
):
    """Không bọc trong transaction của test: đi đúng nhánh thật (mở snapshot bằng
    `SET TRANSACTION`). Không ghi gì."""
    create_default_blocks()
    client = client_for()
    vessel = create_vessel_visit()
    first = in_yard("F5-31-1-1", NUMBER, vessel_visit=vessel)
    create_alert(first, "SEAL_MISMATCH")
    with django_assert_max_num_queries(MAX_LIST_QUERIES) as small_list:
        get("", client, **POLL)
    with django_assert_max_num_queries(MAX_DETAIL_QUERIES) as small_detail:
        get(f"/{NUMBER}", client, **POLL)

    # Nhiều lượt cùng số (đã đóng), nhiều sự kiện, nhiều dòng trên trang.
    run(
        lambda: yard_services.move(
            SYSTEM,
            container_id=first.pk,
            target=Slot.parse("F5-31-2-1"),
            cause=EventCause.SEED,
        ),
    )
    for bay in range(32, 38):
        run(
            lambda bay=bay: yard_services.move(
                SYSTEM,
                container_id=first.pk,
                target=Slot.parse(f"F5-{bay}-1-1"),
                cause=EventCause.SEED,
            ),
        )
    for _ in range(4):
        visit(NUMBER, stage="DEPARTED", exit_via="GATE", vessel_visit=vessel)
    for row in range(1, 7):
        for tier in range(1, 5):
            container = in_yard(f"F6-1-{row}-{tier}", vessel_visit=vessel)
            create_alert(container, "VGM_EXCEEDED")
    with django_assert_max_num_queries(MAX_LIST_QUERIES) as large_list:
        listed = get("?limit=200", client, **POLL)
    with django_assert_max_num_queries(MAX_DETAIL_QUERIES) as large_detail:
        detail = get(f"/{NUMBER}", client, **POLL)

    assert len(large_list.captured_queries) == len(small_list.captured_queries)
    assert len(large_detail.captured_queries) == len(small_detail.captured_queries)
    for captured in (large_list, large_detail):
        sqls = [query["sql"] for query in captured.captured_queries]
        assert sum(sql == SNAPSHOT_SQL for sql in sqls) == 1
        assert not any(
            sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
            for sql in sqls
        )
    assert listed["count"] == 25  # noqa: PLR2004
    assert len(detail["visits"]) == 5  # noqa: PLR2004
    # Lượt đã đóng tạo sau nên đứng trước; lượt đang ở bãi là lượt cũ nhất.
    assert detail["visits"][-1]["id"] == first.pk
    assert len(detail["visits"][-1]["events"]) == 7  # noqa: PLR2004


# ------------------------------------------------------------------------------------
# Tiêu chí chấp nhận trên seed 2.6 (quy mô nhỏ).
# ------------------------------------------------------------------------------------


def test_seed_in_yard_count_matches_overview_and_lookup(settings):
    settings.MIS_SEED_YARD_SCALE = 0.05
    common_services.seed_demo(
        SYSTEM,
        (seed.DEMO_YARD,),
        common_services.SeedOptions(demo_password="Demo-mat-khau-test-1"),  # noqa: S106
    )
    client = client_for()
    overview = client.get("/api/yard/overview").json()
    occupied = sum(block["occupied"] for block in overview["blocks"])

    in_yard_page = get("?stage=IN_YARD&limit=200", client)
    held = get("?stage=IN_YARD&held=true&limit=1", client)["count"]
    free = get("?stage=IN_YARD&held=false&limit=1", client)["count"]

    assert in_yard_page["count"] == occupied > 0
    assert held + free == occupied
    assert all(row["slot"] is not None for row in in_yard_page["items"])

    # Một số có nhiều lượt: lượt đã rời cảng không còn ô, vòng đời kết thúc bằng
    # REMOVE; lượt đang ở bãi có ô bằng đích của sự kiện cuối.
    departed = get("?stage=DEPARTED&limit=200", client)["items"]
    assert departed
    repeated = next(
        (
            row["number"]
            for row in departed
            if sum(other["number"] == row["number"] for other in departed) > 1
        ),
        departed[0]["number"],
    )
    for item in get(f"/{repeated}", client)["visits"]:
        assert item["events"]
        last = item["events"][-1]
        if item["stage"] == "DEPARTED":
            assert item["slot"] is None
            assert last["kind"] == "REMOVE"
        elif item["stage"] == "IN_YARD":
            assert item["slot"] == last["dst"]
