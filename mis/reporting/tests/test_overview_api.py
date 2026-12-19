"""I/O Matrix story 2.7 phần A: `GET /api/yard/overview` (`get_yard_overview`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định ghi
thẳng bằng ORM; lượt container và claim ghi thẳng bằng factory (không qua `place`,
không kiểm HC: test chỉ đếm). Ca "seed 2.6" chạy phần bãi mẫu thật ở quy mô nhỏ.
"""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.tests.test_session import POLL
from mis.common.tests.test_session import Clock
from mis.common.tests.test_session import activity
from mis.common.tests.test_session import sets_session_cookie
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.identity.tests.factories import UserFactory
from mis.operations import seed
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.catalog.models import VesselVisit

pytestmark = pytest.mark.django_db

URL = "/api/yard/overview"
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR)
POSITIONS = [*(f"F{n}" for n in range(1, 13)), *(f"H{n}" for n in range(1, 13))]
BLOCK_CAPACITY = 6 * 38 * 4
ZONE_CAPACITY = 12 * BLOCK_CAPACITY
# Số câu SQL tối đa của một lần poll có lọc (`X-MIS-Poll: 1`, không lưu phiên), không
# phụ thuộc số container: phiên, người dùng; BEGIN, `SET TRANSACTION` mở snapshot; bố
# cục; mỗi lần đếm (không lọc, có lọc) là 2 GROUP BY + 1 đọc mã block; lựa chọn lọc 2
# câu; COMMIT. Tổng 14.
MAX_QUERIES = 14
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
_serials = iter(range(100_000, 999_999))


def client_for(role: Role = Role.DISPATCHER_ADMIN) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def get(client: Client | None = None, query: str = "", **headers: str) -> Any:
    response = (client or client_for()).get(f"{URL}{query}", headers=headers)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def by_code(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {block["code"]: block for block in body["blocks"]}


def fill(  # noqa: PLR0913 (dữ liệu test, gọi bằng tên)
    block: str,
    count: int,
    *,
    bay: int | None = None,
    stage: str = "IN_YARD",
    kind: str = "GP",
    pod: str = "",
    vessel_visit: VesselVisit | None = None,
    claim: str = "OCCUPIED",
) -> list[Container]:
    """`count` lượt (cùng thuộc tính) có claim trong `block`, lần lượt từng ô theo
    row, tier, bay (bắt đầu từ `bay`, mặc định bay 1). Ô đã có claim thì bỏ qua."""
    containers = Container.objects.bulk_create(
        Container(
            number=container_number(next(_serials)),
            stage=stage,
            direction="EXPORT",
            kind=kind,
            imdg_class="3" if kind == "DG" else "",
            pod=pod,
            vessel_visit=vessel_visit,
        )
        for _ in range(count)
    )
    slots = _free_slots(block, bay or 1)
    for container in containers:
        values = {"seq": 1, "holder_order_id": 1} if claim == "RESERVED" else {}
        create_claim(container, next(slots), claim, **values)
    return containers


def _free_slots(block: str, first_bay: int):
    """Ô trống của block theo bố cục thật (row, bay, giới hạn tier của block)."""
    layout = Block.objects.get(code=block)
    taken = set(
        SlotClaim.objects.filter(block=layout).values_list("bay", "row", "tier"),
    )
    for bay in range(first_bay, layout.bays + 1):
        for row in range(1, layout.rows + 1):
            for tier in range(1, layout.tier_limit + 1):
                if (bay, row, tier) not in taken:
                    yield f"{block}-{bay}-{row}-{tier}"


def empty_block(code: str) -> dict[str, Any]:
    return {
        "capacity": BLOCK_CAPACITY,
        "occupied": 0,
        "fill_percent": 0.0,
        "max_bay": None,
        "max_bay_occupied": 0,
        "max_bay_percent": 0.0,
        "matching": None,
        "code": code,
    }


# ------------------------------------------------------------------------------------
# Bãi trống, chưa có block.
# ------------------------------------------------------------------------------------


def test_empty_yard_has_24_blocks_in_map_order_all_zero():
    create_default_blocks()

    body = get()

    assert set(body) == {"blocks", "zones", "filters", "options", "generated_at"}
    assert [block["code"] for block in body["blocks"]] == POSITIONS
    blocks = by_code(body)
    for code, block in blocks.items():
        assert {key: block[key] for key in empty_block(code)} == empty_block(code)
    assert blocks["F1"]["side"] == "F"
    assert blocks["H12"]["side"] == "H"
    assert blocks["F10"]["special_zone"] == "DG"
    assert blocks["H11"]["direction"] == "EXPORT"
    assert blocks["H11"]["special_zone"] == "REEFER"
    assert blocks["F11"]["direction"] == "EMPTY"
    zone = {"capacity": ZONE_CAPACITY, "occupied": 0, "fill_percent": 0.0}
    assert body["zones"] == {"F": zone, "H": zone}
    assert body["filters"] == {"vessel_visit_ids": [], "pods": [], "kinds": []}
    assert body["options"] == {
        "vessel_visits": [],
        "pods": [],
        "kinds": ["GP", "RF", "DG"],
    }


def test_no_blocks_yet():
    body = get()

    zone = {"capacity": 0, "occupied": 0, "fill_percent": 0.0}
    assert body["blocks"] == []
    assert body["zones"] == {"F": zone, "H": zone}


def test_generated_at_is_server_time():
    create_default_blocks()
    before = timezone.now()

    generated_at = get()["generated_at"]

    assert before <= datetime.fromisoformat(generated_at) <= timezone.now()


# ------------------------------------------------------------------------------------
# Lấp đầy, bay cao nhất, làm tròn, tổng khu.
# ------------------------------------------------------------------------------------


def test_block_fill_and_zone_totals():
    create_default_blocks()
    fill("F5", 128)
    fill("H3", 6)

    body = get()
    blocks = by_code(body)

    assert blocks["F5"]["capacity"] == BLOCK_CAPACITY
    assert blocks["F5"]["occupied"] == 128  # noqa: PLR2004
    assert blocks["F5"]["fill_percent"] == 14.0  # noqa: PLR2004
    # 6/912 (khoảng 0,66%) làm tròn xuống 0,6, không lên 0,7.
    assert blocks["H3"]["occupied"] == 6  # noqa: PLR2004
    assert blocks["H3"]["fill_percent"] == 0.6  # noqa: PLR2004
    assert body["zones"] == {
        "F": {"capacity": ZONE_CAPACITY, "occupied": 128, "fill_percent": 1.1},
        "H": {"capacity": ZONE_CAPACITY, "occupied": 6, "fill_percent": 0.0},
    }


def test_peak_bay_tie_takes_the_smaller_bay():
    create_default_blocks()
    fill("F1", 21, bay=30)
    fill("F1", 21, bay=12)
    fill("F1", 3, bay=35)

    block = by_code(get())["F1"]

    assert block["occupied"] == 45  # noqa: PLR2004
    assert block["max_bay"] == 12  # noqa: PLR2004
    assert block["max_bay_occupied"] == 21  # noqa: PLR2004
    assert block["max_bay_percent"] == 87.5  # noqa: PLR2004


def test_reserved_claims_are_not_counted():
    create_default_blocks()
    fill("F2", 2, kind="RF")
    fill("F2", 5, bay=25, kind="RF", stage="EXPECTED", claim="RESERVED")

    block = by_code(get(query="?kind=RF"))["F2"]

    assert block["occupied"] == 2  # noqa: PLR2004
    assert block["max_bay"] == 1
    assert block["max_bay_occupied"] == 2  # noqa: PLR2004
    assert block["matching"] == 2  # noqa: PLR2004


def test_tier_limit_lowers_the_capacity():
    create_default_blocks()
    Block.objects.filter(code="F3").update(tier_limit=3)
    fill("F3", 18)

    block = by_code(get())["F3"]

    assert block["capacity"] == 6 * 38 * 3
    assert block["max_bay_occupied"] == 18  # noqa: PLR2004
    assert block["max_bay_percent"] == 100.0  # noqa: PLR2004


# ------------------------------------------------------------------------------------
# Lọc.
# ------------------------------------------------------------------------------------


def test_filter_one_kind():
    create_default_blocks()
    fill("H11", 4, kind="RF")
    fill("H11", 3)
    fill("F1", 6)

    body = get(query="?kind=RF")
    blocks = by_code(body)

    assert blocks["H11"]["matching"] == 4  # noqa: PLR2004
    assert blocks["H11"]["occupied"] == 7  # noqa: PLR2004
    assert blocks["F1"]["matching"] == 0
    assert {code for code, block in blocks.items() if block["matching"]} == {"H11"}
    assert body["filters"] == {"vessel_visit_ids": [], "pods": [], "kinds": ["RF"]}


def test_filter_combined_or_within_and_across():
    create_default_blocks()
    fill("F1", 2, kind="GP", pod="SGSIN")
    fill("F1", 3, kind="GP", pod="HKHKG")
    fill("F10", 4, kind="DG", pod="SGSIN")
    fill("H11", 5, kind="RF", pod="SGSIN")
    # Lượt Dự kiến chỉ có claim giữ chỗ (RESERVED): không tính, không khớp.
    fill("F1", 1, kind="GP", pod="SGSIN", stage="EXPECTED", claim="RESERVED")

    body = get(query="?kind=GP&kind=DG&pod=sgsin")
    blocks = by_code(body)

    assert body["filters"] == {
        "vessel_visit_ids": [],
        "pods": ["SGSIN"],
        "kinds": ["GP", "DG"],
    }
    assert blocks["F1"]["matching"] == 2  # noqa: PLR2004
    assert blocks["F10"]["matching"] == 4  # noqa: PLR2004
    assert blocks["H11"]["matching"] == 0


def test_filter_vessel_visit_and_unknown_visit_matches_nothing():
    create_default_blocks()
    anna = create_vessel_visit("MSC ANNA", "245N")
    other = create_vessel_visit("EVER GIVEN", "012S")
    fill("F4", 3, vessel_visit=anna)
    fill("F4", 2, vessel_visit=other)

    assert by_code(get(query=f"?vessel_visit_id={anna.pk}"))["F4"]["matching"] == 3  # noqa: PLR2004
    both = get(query=f"?vessel_visit_id={other.pk}&vessel_visit_id={anna.pk}")
    assert by_code(both)["F4"]["matching"] == 5  # noqa: PLR2004
    assert both["filters"]["vessel_visit_ids"] == sorted([anna.pk, other.pk])
    unknown = get(query="?vessel_visit_id=999999")
    assert by_code(unknown)["F4"]["matching"] == 0
    assert unknown["filters"]["vessel_visit_ids"] == [999999]


@pytest.mark.parametrize(
    "query",
    ["?pod=TOOLONGPOD", "?pod=SG%00IN"],
    ids=["pod-dai", "pod-nul"],
)
def test_values_that_cannot_exist_match_nothing(query):
    create_default_blocks()
    fill("F4", 3, pod="SGSIN")

    assert by_code(get(query=query))["F4"]["matching"] == 0


def test_mixed_pods_keep_the_usable_values():
    create_default_blocks()
    fill("F4", 3, pod="SGSIN")
    fill("F4", 2, pod="HKHKG")

    body = get(query="?pod=SGSIN&pod=TOOLONG")

    assert by_code(body)["F4"]["matching"] == 3  # noqa: PLR2004
    assert body["filters"]["pods"] == ["SGSIN", "TOOLONG"]


def test_container_with_a_reservation_elsewhere_is_counted_once():
    """Lượt IN_YARD có claim OCCUPIED và thêm một claim RESERVED ở ô khác: chỉ claim
    OCCUPIED được đếm, cả ở `occupied` lẫn ở `matching` (nhánh có lọc)."""
    create_default_blocks()
    [container] = fill("F6", 1)
    create_claim(container, "F6-2-1-1", "RESERVED", seq=1, holder_order_id=1)

    block = by_code(get(query="?kind=GP"))["F6"]

    assert block["occupied"] == 1
    assert block["matching"] == 1
    assert block["max_bay"] == 1


def test_blank_filters_are_no_filter():
    create_default_blocks()
    fill("F4", 3)

    body = get(query="?pod=%20%20")

    assert by_code(body)["F4"]["matching"] is None
    assert body["filters"]["pods"] == []


@pytest.mark.parametrize(
    ("query", "field", "message"),
    [
        ("?kind=GP&kind=XX", "kind", "Giá trị không nằm trong danh sách cho phép."),
        (
            "?vessel_visit_id=1&vessel_visit_id=abc",
            "vessel_visit_id",
            "Phải là số nguyên.",
        ),
        ("?vessel_visit_id=0", "vessel_visit_id", "Giá trị không hợp lệ."),
        ("?vessel_visit_id=-3", "vessel_visit_id", "Giá trị không hợp lệ."),
        (f"?vessel_visit_id={2**53}", "vessel_visit_id", "Giá trị không hợp lệ."),
        (f"?vessel_visit_id={2**63}", "vessel_visit_id", "Giá trị không hợp lệ."),
        (f"?pod={'A' * 21}", "pod", "Tối đa 20 ký tự."),
        ("?" + "&".join(["pod=SGSIN"] * 51), "pod", "Giá trị không hợp lệ."),
        ("?" + "&".join(["kind=GP"] * 51), "kind", "Giá trị không hợp lệ."),
        (
            "?" + "&".join(f"vessel_visit_id={n}" for n in range(1, 52)),
            "vessel_visit_id",
            "Giá trị không hợp lệ.",
        ),
    ],
    ids=[
        "kind",
        "vessel-visit-id",
        "id-0",
        "id-am",
        "id-qua-2-mu-53",
        "id-qua-2-mu-63",
        "pod-qua-20-ky-tu",
        "qua-50-pod",
        "qua-50-kind",
        "qua-50-id",
    ],
)
def test_invalid_filter_is_422_on_the_field(query, field, message):
    create_default_blocks()

    response = client_for().get(f"{URL}{query}")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": ErrorCode.VALIDATION_ERROR.value,
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {field: [message]},
    }


def test_filter_options_from_containers_in_yard():
    create_default_blocks()
    anna = create_vessel_visit("MSC ANNA", "245N")
    ever = create_vessel_visit("EVER GIVEN", "012S")
    gone = create_vessel_visit("ZIM ASIA", "001E")
    fill("F1", 2, vessel_visit=anna, pod="SGSIN")
    fill("F2", 1, vessel_visit=ever, pod="HKHKG")
    fill("F3", 1, vessel_visit=ever)
    # Không ở bãi: không vào lựa chọn.
    fill("F4", 1, vessel_visit=gone, pod="CNSHA", stage="EXPECTED", claim="RESERVED")

    options = get()["options"]

    assert options == {
        "vessel_visits": [
            {"id": ever.pk, "label": "EVER GIVEN / 012S"},
            {"id": anna.pk, "label": "MSC ANNA / 245N"},
        ],
        "pods": ["HKHKG", "SGSIN"],
        "kinds": ["GP", "RF", "DG"],
    }


# ------------------------------------------------------------------------------------
# Quyền, số câu SQL, poll.
# ------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS, ids=str)
def test_readers_get_200(role):
    create_default_blocks()

    assert len(get(client_for(role))["blocks"]) == 24  # noqa: PLR2004


def test_customer_is_403():
    response = client_for(Role.CUSTOMER).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "PERMISSION_DENIED",
        "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
        "fields": {},
    }


def test_anonymous_is_401():
    response = Client().get(URL)

    assert response.status_code == HTTPStatus.UNAUTHORIZED


@pytest.mark.django_db(transaction=True)
def test_query_count_does_not_depend_on_container_count(
    django_assert_max_num_queries,
):
    """Không bọc trong transaction của test: đi đúng nhánh thật (mở snapshot bằng
    `SET TRANSACTION`)."""
    create_default_blocks()
    anna = create_vessel_visit()
    client = client_for()
    query = f"?kind=GP&pod=SGSIN&vessel_visit_id={anna.pk}"
    fill("F1", 1, vessel_visit=anna, pod="SGSIN")
    with django_assert_max_num_queries(MAX_QUERIES) as small:
        get(client, query, **POLL)

    for code in ("F2", "F5", "H1", "H7"):
        fill(code, 60, vessel_visit=anna, pod="SGSIN")
        fill(code, 20, bay=30, pod="HKHKG")
    with django_assert_max_num_queries(MAX_QUERIES) as large:
        body = get(client, query, **POLL)

    assert len(large.captured_queries) == len(small.captured_queries)
    assert sum(query["sql"] == SNAPSHOT_SQL for query in large.captured_queries) == 1
    assert sum(block["matching"] for block in body["blocks"]) == 241  # noqa: PLR2004


@pytest.mark.django_db(transaction=True)
def test_overview_reads_in_one_read_only_repeatable_read_snapshot(monkeypatch):
    """Mọi câu đếm chạy trong một transaction REPEATABLE READ READ ONLY: một lần đặt
    hay nhấc container chen giữa không làm các số lệch nhau, và không câu nào ghi."""
    create_default_blocks()
    fill("F1", 2)
    client = client_for()
    seen: list[tuple[str, str, bool]] = []
    original = yard_services.occupancy_by_block

    def spy(*args, **kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SHOW transaction_isolation")
            isolation = cursor.fetchone()[0]
            cursor.execute("SHOW transaction_read_only")
            read_only = cursor.fetchone()[0]
        seen.append((isolation, read_only, connection.in_atomic_block))
        return original(*args, **kwargs)

    monkeypatch.setattr(yard_services, "occupancy_by_block", spy)

    get(client, "?kind=GP")

    assert seen == [("repeatable read", "on", True)] * 2


def test_poll_does_not_extend_the_session(settings, monkeypatch):
    settings.SESSION_IDLE_TIMEOUT_SECONDS = 60
    clock = Clock()
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    create_default_blocks()
    client = client_for()

    clock.advance(30)
    response = client.get(URL, headers=POLL)

    assert response.status_code == HTTPStatus.OK
    assert not sets_session_cookie(response)
    assert activity(client) == clock.start.timestamp()

    clock.advance(30)
    expired = client.get(URL, headers=POLL)

    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json()["code"] == ErrorCode.SESSION_EXPIRED.value


def test_operation_id_is_get_yard_overview():
    from config.api import api  # noqa: PLC0415

    schema = api.get_openapi_schema()

    operation = schema["paths"][URL]["get"]
    assert operation["operationId"] == "get_yard_overview"


# ------------------------------------------------------------------------------------
# Tiêu chí chấp nhận: seed 2.6 (quy mô nhỏ).
# ------------------------------------------------------------------------------------


def test_seed_totals_match_visits_in_yard(settings):
    settings.MIS_SEED_YARD_SCALE = 0.05
    common_services.seed_demo(
        SYSTEM,
        (seed.DEMO_YARD,),
        common_services.SeedOptions(demo_password="Demo-mat-khau-test-1"),  # noqa: S106
    )

    body = get()

    in_yard = Container.objects.filter(stage="IN_YARD").count()
    occupied = sum(block["occupied"] for block in body["blocks"])
    assert len(body["blocks"]) == 24  # noqa: PLR2004
    assert in_yard > 0
    assert occupied == in_yard
    zones = body["zones"]
    assert zones["F"]["occupied"] + zones["H"]["occupied"] == occupied
    assert zones["F"]["capacity"] + zones["H"]["capacity"] == sum(
        block["capacity"] for block in body["blocks"]
    )
    # Seed dồn vài block để có bay 80-95%.
    assert max(block["max_bay_percent"] for block in body["blocks"]) >= 80  # noqa: PLR2004
    assert len(body["options"]["vessel_visits"]) > 0
