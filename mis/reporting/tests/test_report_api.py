"""I/O Matrix story 8.3 phần A: `GET /api/reports/kpi` (`get_reports_kpi`) và
`GET /api/reports/events` (`list_report_events`), `reporting.services.kpi_report_page`
và `reporting.services.report_events`.

Bộ dữ liệu có đáp số biết trước của `test_kpi_services` (ngày 10/11/2026 giờ Việt Nam;
14 sự kiện vị trí trong khoảng, hai sự kiện đã bị bù). Gọi qua `django.test.Client`
(chuỗi middleware thật); "khớp S1" gọi thẳng service với `clock.now` cố định.
"""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client

from mis.audit.models import OperationEvent
from mis.common import clock
from mis.common import history
from mis.common.actors import SYSTEM
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import INVALID_CURSOR
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder
from mis.reporting import services
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.schemas import KpiOut
from mis.reporting.tests.test_kpi_services import DAY
from mis.reporting.tests.test_kpi_services import Yard
from mis.reporting.tests.test_kpi_services import vn
from mis.reporting.tests.test_kpi_services import yard  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

KPI_URL = "/api/reports/kpi"
EVENTS_URL = "/api/reports/events"
URLS = (KPI_URL, EVENTS_URL)
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER)
OTHERS = (Role.GATE, Role.CUSTOMER, Role.RTG_OPERATOR)
DAY_PARAMS = {"start": DAY.start.isoformat(), "end": DAY.end.isoformat()}
EVENTS_IN_DAY = 14


def client_for(role: Role = Role.MANAGER) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def get(url: str, params: dict[str, Any], client: Client | None = None) -> Any:
    response = (client or client_for()).get(url, params)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def kpi_json(results: list[services.KpiResult]) -> list[dict[str, Any]]:
    return [
        KpiOut.model_validate(result, from_attributes=True).model_dump(mode="json")
        for result in results
    ]


def all_events(params: dict[str, Any], client: Client | None = None) -> list[Any]:
    """Mọi dòng nhật ký của bộ lọc, đi hết các trang."""
    client = client or client_for()
    items: list[Any] = []
    cursor = None
    while True:
        body = get(
            EVENTS_URL,
            params | ({"cursor": cursor} if cursor else {}),
            client,
        )
        items.extend(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return items


@pytest.fixture
def frozen(monkeypatch):
    def freeze(at: datetime) -> None:
        monkeypatch.setattr(clock, "now", lambda: at)

    return freeze


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
@pytest.mark.parametrize("url", URLS)
def test_readers_get_reports(url, role):
    assert get(url, DAY_PARAMS, client_for(role))


@pytest.mark.parametrize("role", OTHERS)
@pytest.mark.parametrize("url", URLS)
def test_other_roles_are_403(url, role):
    response = client_for(role).get(url, DAY_PARAMS)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "PERMISSION_DENIED",
        "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
        "fields": {},
    }


@pytest.mark.parametrize("url", URLS)
def test_anonymous_is_401(url):
    assert Client().get(url, DAY_PARAMS).status_code == HTTPStatus.UNAUTHORIZED


# ---------------------------------------------------------------------------
# KPI: một lời gọi `kpi_report`, khớp S1.
# ---------------------------------------------------------------------------


def test_kpis_equal_kpi_report_for_same_filter(yard):  # noqa: F811 (fixture)
    params = DAY_PARAMS | {"zone": "H"}

    body = get(KPI_URL, params)

    expected = services.kpi_report(services.KpiFilter(DAY.start, DAY.end, zone="H"))
    assert body["kpis"] == kpi_json(expected.kpis)
    assert [kpi["code"] for kpi in body["kpis"]] == [code.value for code in KpiCode]
    assert body["simulated"] is False
    assert datetime.fromisoformat(body["period"]["start"]) == DAY.start
    assert datetime.fromisoformat(body["period"]["end"]) == DAY.end
    assert datetime.fromisoformat(body["generated_at"]).utcoffset() is not None
    # Tồn bãi theo block/khu là breakdown YARD_FILL, chỉ block khu H.
    yard_fill = next(kpi for kpi in body["kpis"] if kpi["code"] == "YARD_FILL")
    blocks = [
        row["key"] for row in yard_fill["breakdown"] if row["dimension"] == "BLOCK"
    ]
    assert blocks
    assert all(code.startswith("H") for code in blocks)


def test_vessel_filter_lists_ignored_filters(yard):  # noqa: F811 (fixture)
    body = get(KPI_URL, DAY_PARAMS | {"vessel_visit_id": yard.visit.pk})

    by_code = {kpi["code"]: kpi for kpi in body["kpis"]}
    assert by_code["YARD_FILL"]["ignored_filters"] == [
        kpi_rules.FILTER_START,
        kpi_rules.FILTER_VESSEL,
    ]
    assert body["kpis"] == kpi_json(
        services.kpi_report(
            services.KpiFilter(DAY.start, DAY.end, vessel_visit_id=yard.visit.pk),
        ).kpis,
    )


def test_s2_matches_s1_today(yard, frozen):  # noqa: F811 (fixture)
    """Cùng khoảng hôm nay của S1 thì S2 ra cùng KPI (cùng `all_kpis`)."""
    frozen(vn(10, 16))

    dashboard = services.dashboard()
    report = services.kpi_report_page(
        services.KpiFilter(dashboard.today.start, dashboard.today.end),
    )

    assert report.kpis == dashboard.kpis_today
    assert report.period == dashboard.today
    assert report.generated_at == vn(10, 16)


def test_s2_default_today_range_matches_s1(yard, frozen):  # noqa: F811 (fixture)
    """Mặc định "Hôm nay" của S2 gửi cả ngày `[00:00, 00:00 hôm sau)`; KPI cắt ở `now`
    nên bằng KPI hôm nay của S1, `period` trả khoảng đã cắt."""
    frozen(vn(10, 16))

    report = services.kpi_report_page(services.KpiFilter(vn(10, 0), vn(11, 0)))

    assert report.kpis == services.dashboard().kpis_today
    assert report.period == (vn(10, 0), vn(10, 16))


def test_future_start_is_422_on_start(yard, frozen):  # noqa: F811 (fixture)
    frozen(vn(10, 16))

    with pytest.raises(DomainError) as caught:
        services.kpi_report_page(services.KpiFilter(vn(11, 0), vn(12, 0)))

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert list(caught.value.fields) == ["start"]


@pytest.mark.parametrize("url", URLS)
def test_span_over_366_days_is_422_on_end(url):
    too_long = {
        "start": "2025-01-01T00:00:00+07:00",
        "end": "2026-01-03T00:00:00+07:00",
    }
    longest = {"start": "2025-01-01T00:00:00+07:00", "end": "2026-01-02T00:00:00+07:00"}

    response = client_for().get(url, too_long)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"end": [kpi_rules.SPAN_ERROR]}
    assert client_for().get(url, longest).status_code == HTTPStatus.OK


def test_simulated_flag(yard):  # noqa: F811 (fixture)
    history.record_simulation_run(
        SYSTEM,
        started_at=vn(10, 6),
        ended_at=vn(10, 7),
        days=1,
        scale=1.0,
        summary={},
    )

    assert get(KPI_URL, DAY_PARAMS)["simulated"] is True
    assert (
        get(
            KPI_URL,
            {
                "start": vn(11, 0).isoformat(),
                "end": vn(12, 0).isoformat(),
            },
        )["simulated"]
        is False
    )


# ---------------------------------------------------------------------------
# Bộ lọc sai: 422 theo trường.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize(
    ("params", "field"),
    [
        pytest.param(
            {"start": DAY.end.isoformat(), "end": DAY.start.isoformat()},
            "end",
            id="nguoc",
        ),
        pytest.param({"end": DAY.start.isoformat()}, "end", id="bang-nhau"),
        pytest.param({"start": "2026-11-10T00:00:00"}, "start", id="khong-mui-gio"),
        pytest.param({"start": "hom-qua"}, "start", id="khong-phai-gio"),
        pytest.param({"zone": "X"}, "zone", id="khu-la"),
        pytest.param({"block_codes": ["F1", "Z9"]}, "block_codes", id="block-la"),
        pytest.param(
            {"vessel_visit_id": 999_999},
            "vessel_visit_id",
            id="tau-khong-co",
        ),
        pytest.param({"vessel_visit_id": "abc"}, "vessel_visit_id", id="tau-khong-so"),
    ],
)
def test_bad_filter_is_422_on_field(yard, url, params, field):  # noqa: F811 (fixture)
    response = client_for().get(url, DAY_PARAMS | params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert list(body["fields"]) == [field]
    assert len(body["fields"][field]) == 1


@pytest.mark.parametrize("url", URLS)
def test_missing_period_is_422(url):
    response = client_for().get(url)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"start", "end"}


def test_bad_cursor_is_422(yard):  # noqa: F811 (fixture)
    response = client_for().get(EVENTS_URL, DAY_PARAMS | {"cursor": "hỏng"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"cursor": [INVALID_CURSOR]}


def test_blank_optional_params_are_absent(yard):  # noqa: F811 (fixture)
    body = get(
        EVENTS_URL,
        DAY_PARAMS | {"zone": "", "vessel_visit_id": "", "cursor": ""},
    )

    assert len(body["items"]) == EVENTS_IN_DAY


# ---------------------------------------------------------------------------
# Nhật ký: lọc, trang, cờ.
# ---------------------------------------------------------------------------


def _places(item: dict[str, Any]) -> set[str]:
    return {
        item["src"][:2] if item["src"] else "",
        item["dst"][:2] if item["dst"] else "",
    }


def test_events_all_in_day_newest_first(yard):  # noqa: F811 (fixture)
    items = all_events(DAY_PARAMS)

    assert len(items) == EVENTS_IN_DAY
    keys = [(item["occurred_at"], item["id"]) for item in items]
    moments = [(datetime.fromisoformat(moment), row) for moment, row in keys]
    assert moments == sorted(moments, reverse=True)
    assert all(DAY.start <= moment < DAY.end for moment, _ in moments)


def test_events_filter_by_zone_and_block(yard):  # noqa: F811 (fixture)
    zone_h = all_events(DAY_PARAMS | {"zone": "H"})
    block_f2 = all_events(DAY_PARAMS | {"block_codes": ["F2"]})
    both = all_events(DAY_PARAMS | {"block_codes": ["F1", "H1"], "zone": "H"})

    assert len(zone_h) == 6  # noqa: PLR2004
    assert all(any(code.startswith("H") for code in _places(item)) for item in zone_h)
    assert len(block_f2) == 4  # noqa: PLR2004
    assert all("F2" in _places(item) for item in block_f2)
    # Giao của block và khu: chỉ H1 (hai lần đặt, một lần dời của c4).
    assert len(both) == 3  # noqa: PLR2004
    assert all("H1" in _places(item) for item in both)


def test_events_filter_by_vessel(yard):  # noqa: F811 (fixture)
    items = all_events(DAY_PARAMS | {"vessel_visit_id": yard.visit.pk})

    # c4 đặt, c5 đặt, c4 dời, c11 nhấc.
    assert sorted((item["kind"], item["cause"]) for item in items) == [
        ("MOVE", "ORDER"),
        ("PLACE", "ORDER"),
        ("PLACE", "ORDER"),
        ("REMOVE", "CORRECTION"),
    ]


def test_events_without_order_have_null_order_fields(yard):  # noqa: F811 (fixture)
    items = all_events(DAY_PARAMS)

    correction = [item for item in items if item["cause"] == "CORRECTION"]
    assert correction
    for item in correction:
        assert (item["order_code"], item["order_kind"], item["rtg_code"]) == (
            None,
            None,
            None,
        )
        assert item["suggestion_source"] is None


def test_events_vessel_and_zone_combined_and_paged(yard):  # noqa: F811 (fixture)
    params = DAY_PARAMS | {"vessel_visit_id": yard.visit.pk, "zone": "H"}
    client = client_for()
    first = get(EVENTS_URL, params | {"limit": 3}, client)
    second = get(
        EVENTS_URL,
        params | {"limit": 3, "cursor": first["next_cursor"]},
        client,
    )

    # Chuyến chỉ có c4, c5 (H1) và c11 (H2): cả bốn sự kiện đều ở khu H.
    assert len(first["items"]) == 3  # noqa: PLR2004
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None
    ids = [item["id"] for item in first["items"] + second["items"]]
    assert ids == [item["id"] for item in all_events(params)]
    assert len(set(ids)) == 4  # noqa: PLR2004


def test_events_vessel_without_containers_is_empty():
    data = Yard()

    body = get(EVENTS_URL, DAY_PARAMS | {"vessel_visit_id": data.visit.pk})

    assert body == {"items": [], "next_cursor": None}


def test_keyset_two_pages_no_gap_no_duplicate(yard):  # noqa: F811 (fixture)
    client = client_for()
    first = get(EVENTS_URL, DAY_PARAMS | {"limit": 8}, client)
    second = get(
        EVENTS_URL,
        DAY_PARAMS | {"limit": 8, "cursor": first["next_cursor"]},
        client,
    )

    assert len(first["items"]) == 8  # noqa: PLR2004
    assert first["next_cursor"] is not None
    assert len(second["items"]) == EVENTS_IN_DAY - 8
    assert second["next_cursor"] is None
    paged = [item["id"] for item in first["items"] + second["items"]]
    assert paged == [item["id"] for item in get(EVENTS_URL, DAY_PARAMS)["items"]]
    assert len(set(paged)) == EVENTS_IN_DAY


def test_reversed_flag_and_row_shape(yard):  # noqa: F811 (fixture)
    items = all_events(DAY_PARAMS)

    reversed_rows = [item for item in items if item["reversed"]]
    assert sorted((row["kind"], row["cause"]) for row in reversed_rows) == [
        ("PLACE", "ORDER"),
        ("REMOVE", "CORRECTION"),
    ]
    reshuffle = next(item for item in items if item["dst"] == "H1-2-1-1")
    assert reshuffle | {"id": 0, "occurred_at": ""} == {
        "id": 0,
        "occurred_at": "",
        "kind": "MOVE",
        "cause": "ORDER",
        # Sự kiện của bộ dữ liệu trỏ tới id lệnh không có thật.
        "order_code": None,
        "order_kind": "RESHUFFLE",
        "container_number": "TCXU0759543",
        "src": "H1-1-1-1",
        "dst": "H1-2-1-1",
        "rtg_code": "RTG02",
        "suggestion_source": None,
        "reversed": False,
        "simulated": False,
    }
    assert datetime.fromisoformat(reshuffle["occurred_at"]) == vn(10, 9, 40)


def _order_event(  # noqa: PLR0913 (các phần của một sự kiện, gọi bằng tên)
    data: Yard,
    at: datetime,
    *,
    target: str,
    rtg: int,
    source: str = "SUGGESTION",
    order_kind: str = "YARD_IN",
    simulated: bool = False,
) -> OperationEvent:
    container_id = data.container()
    order = WorkOrder.objects.create(
        code=f"L-{900_000 + container_id}",
        kind="YARD_IN",
        status="DONE",
        origin="DISPATCHER",
        container_id=container_id,
    )
    block, bay, row, tier = target.split("-")
    return OperationEvent.objects.create(
        occurred_at=at,
        kind="PLACE",
        cause="ORDER",
        container_id=container_id,
        container_number="TCXU0759543",
        dst_block_id=data.blocks[block],
        dst_block_code=block,
        dst_bay=int(bay),
        dst_row=int(row),
        dst_tier=int(tier),
        order_id=order.pk,
        order_kind=order_kind,
        equipment_id=rtg,
        suggestion_source=source,
        actor_kind="SYSTEM",
        correlation_id=uuid4(),
        simulated=simulated,
    )


def test_order_code_rtg_source_and_simulated():
    data = Yard()
    placed = _order_event(
        data,
        vn(10, 8),
        target="F3-1-1-1",
        rtg=data.rtg_a,
        source="FALLBACK",
        simulated=True,
    )
    strange = _order_event(
        data,
        vn(10, 9),
        target="F3-1-2-1",
        rtg=data.rtg_b,
        source="OPTIMIZER",
        order_kind="WEIRD_KIND",
    )

    items = {item["id"]: item for item in get(EVENTS_URL, DAY_PARAMS)["items"]}

    order = WorkOrder.objects.get(pk=placed.order_id or 0)
    assert items[placed.pk]["order_code"] == order.code
    assert items[placed.pk]["rtg_code"] == "RTG01"
    assert items[placed.pk]["suggestion_source"] == "FALLBACK"
    assert items[placed.pk]["simulated"] is True
    # Mã nguồn lạ trong sổ thì null.
    assert items[strange.pk]["suggestion_source"] is None
    assert items[strange.pk]["simulated"] is False
    assert items[strange.pk]["rtg_code"] == "RTG02"
    # Loại lệnh lạ trong sổ thì null.
    assert items[strange.pk]["order_kind"] is None


# ---------------------------------------------------------------------------
# Số câu SQL mỗi trang cố định.
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_events_query_count_does_not_depend_on_row_count(
    django_assert_max_num_queries,
):
    data = Yard()
    client = client_for()
    _order_event(data, vn(10, 8), target="F1-1-1-1", rtg=data.rtg_a)
    with django_assert_max_num_queries(40) as small:
        assert len(get(EVENTS_URL, DAY_PARAMS, client)["items"]) == 1

    for serial, code in enumerate(("F2", "F5", "H1", "H2", "H6")):
        _order_event(
            data,
            vn(10, 9 + serial),
            target=f"{code}-1-1-1",
            rtg=data.rtg_b if serial % 2 else data.rtg_a,
        )
    with django_assert_max_num_queries(40) as large:
        body = get(EVENTS_URL, DAY_PARAMS, client)

    assert len(body["items"]) == 6  # noqa: PLR2004
    assert len(large.captured_queries) == len(small.captured_queries)
    assert all(item["order_code"] for item in body["items"])
    assert all(item["rtg_code"] for item in body["items"])
