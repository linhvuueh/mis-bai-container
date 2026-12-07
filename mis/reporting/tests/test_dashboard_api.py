"""I/O Matrix story 8.2: `GET /api/reports/dashboard` (`get_reports_dashboard`) và
`reporting.services.dashboard`.

Quyền và hình dạng JSON gọi qua `django.test.Client` (chuỗi middleware thật, giờ
thật). Ranh giới ngày, "khớp S2", nửa đêm gọi thẳng service với `clock.now` thay bằng
giờ cố định (không qua middleware, vì middleware phiên cũng đọc `clock.now`), trên bộ
dữ liệu có đáp số biết trước của `test_kpi_services` (ngày 10/11/2026 giờ Việt Nam).
"""

from __future__ import annotations

from datetime import date
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common import clock
from mis.common import history
from mis.common.actors import SYSTEM
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.tests.test_session import POLL
from mis.identity.tests.factories import UserFactory
from mis.reporting import services
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.periods import VIETNAM
from mis.reporting.rules.periods import day_range
from mis.reporting.schemas import KpiOut
from mis.reporting.tests.test_kpi_services import Yard
from mis.reporting.tests.test_kpi_services import vn
from mis.reporting.tests.test_kpi_services import yard  # noqa: F401 (fixture)
from mis.reporting.tests.test_overview_api import fill

pytestmark = pytest.mark.django_db

URL = "/api/reports/dashboard"
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER)
OTHERS = (Role.GATE, Role.CUSTOMER, Role.RTG_OPERATOR)
HOURS_PER_DAY = 24
BLOCK_COUNT = 24


def client_for(role: Role = Role.MANAGER) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def get(client: Client | None = None, **headers: str) -> Any:
    response = (client or client_for()).get(URL, headers=headers)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


@pytest.fixture
def frozen(monkeypatch):
    """Thay `clock.now` bằng giờ cố định; trả hàm đặt giờ."""

    def freeze(at: datetime) -> None:
        monkeypatch.setattr(clock, "now", lambda: at)

    return freeze


def kpi_json(results: list[services.KpiResult]) -> list[dict[str, Any]]:
    return [
        KpiOut.model_validate(result, from_attributes=True).model_dump(mode="json")
        for result in results
    ]


# ---------------------------------------------------------------------------
# Quyền và hình dạng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_readers_get_dashboard(role):
    create_default_blocks()

    body = get(client_for(role), **POLL)

    codes = [kpi["code"] for kpi in body["kpis_today"]]
    assert codes == [code.value for code in KpiCode]
    assert [kpi["code"] for kpi in body["kpis_yesterday"]] == codes
    assert len(body["hourly_yesterday"]) == HOURS_PER_DAY
    # Đầu khung giờ mang múi giờ địa phương (frontend đọc giờ từ chính chuỗi ISO).
    assert body["hourly_yesterday"][0]["start"].endswith("+07:00")
    assert body["hourly_yesterday"][0]["start"][11:16] == "00:00"
    assert len(body["blocks"]) == BLOCK_COUNT
    assert set(body["zones"]) == {"F", "H"}
    assert body["simulated"] is False
    # Chỉ có dữ liệu nền: KPI có mẫu là None, nâng hạ theo giờ toàn 0.
    by_code = {kpi["code"]: kpi for kpi in body["kpis_today"]}
    assert by_code["RESHUFFLE_RATE"]["value"] is None
    assert by_code["RESHUFFLE_RATE"]["sample_size"] == 0
    assert all(bucket["count"] == 0 for bucket in body["hourly_yesterday"])
    assert all(bucket["count"] == 0 for bucket in body["hourly_today"])
    # Hôm nay tới khung giờ hiện tại: số khung = giờ hiện tại (giờ VN) + 1.
    today_start = datetime.fromisoformat(body["today"]["start"])
    today_end = datetime.fromisoformat(body["today"]["end"])
    assert today_start.astimezone(VIETNAM).time().isoformat() == "00:00:00"
    assert len(body["hourly_today"]) == (
        (today_end - timedelta(microseconds=1)).astimezone(VIETNAM).hour + 1
    )
    # ISO-8601 có múi giờ.
    assert today_start.utcoffset() is not None
    assert datetime.fromisoformat(body["generated_at"]).utcoffset() is not None


@pytest.mark.parametrize("role", OTHERS)
def test_other_roles_are_403(role):
    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "PERMISSION_DENIED",
        "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
        "fields": {},
    }


def test_anonymous_is_401():
    assert Client().get(URL).status_code == HTTPStatus.UNAUTHORIZED


def test_api_kpis_today_match_all_kpis_for_same_period():
    """ "Khớp S2" qua API, giờ thật: KPI hôm nay trong JSON bằng `all_kpis` của đúng
    khoảng `today` mà endpoint trả, tuần tự hóa cùng schema."""
    data = Yard()
    now = timezone.now()
    start = day_range(now.astimezone(VIETNAM).date()).start
    container = data.container()
    data.event("PLACE", container, start, target="F1-1-1-1", rtg=data.rtg_a)

    body = get()

    today = services.KpiFilter(
        start=datetime.fromisoformat(body["today"]["start"]),
        end=datetime.fromisoformat(body["today"]["end"]),
    )
    assert body["kpis_today"] == kpi_json(services.all_kpis(today))
    assert sum(bucket["count"] for bucket in body["hourly_today"]) == 1


# ---------------------------------------------------------------------------
# Khoảng hôm nay / hôm qua, khớp S2, nửa đêm.
# ---------------------------------------------------------------------------


def test_periods_follow_vietnam_days(frozen):
    create_default_blocks()
    now = vn(11, 10, 30)
    frozen(now)

    result = services.dashboard()

    assert result.today == (vn(11, 0), now)
    assert result.yesterday == day_range(date(2026, 11, 10))
    # 00:00 giờ VN là 17:00 UTC hôm trước.
    assert result.today.start.astimezone(VIETNAM).hour == 0
    assert [bucket.start for bucket in result.hourly_today] == [
        vn(11, hour) for hour in range(11)
    ]
    assert len(result.hourly_yesterday) == HOURS_PER_DAY
    assert result.generated_at == now


def test_dashboard_kpis_match_all_kpis(yard, frozen):  # noqa: F811 (fixture)
    """Hôm nay là 10/11 00:00-16:00 (đủ các sự kiện của bộ dữ liệu), hôm qua là
    09/11."""
    frozen(vn(10, 16))

    result = services.dashboard()

    assert result.kpis_today == services.all_kpis(
        services.KpiFilter(start=vn(10, 0), end=vn(10, 16)),
    )
    assert result.kpis_yesterday == services.all_kpis(
        services.KpiFilter(start=vn(9, 0), end=vn(10, 0)),
    )
    reshuffle = result.kpis_today[0]
    assert (reshuffle.value, reshuffle.sample_size) == (22.2, 9)
    assert sum(bucket.count for bucket in result.hourly_today) == 9  # noqa: PLR2004
    # Hôm qua chỉ có lần đặt c8 theo lệnh lúc 23:00.
    assert [
        (bucket.start, bucket.count)
        for bucket in result.hourly_yesterday
        if bucket.count
    ] == [(vn(9, 23), 1)]


def test_just_after_midnight_today_is_one_second(frozen):
    create_default_blocks()
    midnight = vn(11, 0)
    frozen(midnight)

    result = services.dashboard()

    assert result.today == (midnight, midnight + timedelta(seconds=1))
    assert len(result.hourly_today) == 1
    assert result.yesterday == day_range(date(2026, 11, 10))


def test_simulated_flag_covers_yesterday_and_today(frozen):
    create_default_blocks()
    frozen(vn(11, 10))
    history.record_simulation_run(
        SYSTEM,
        started_at=vn(9, 0),
        ended_at=vn(10, 6),
        days=1,
        scale=1.0,
        summary={},
    )

    assert services.dashboard().simulated is True


def test_simulation_before_yesterday_is_not_flagged(frozen):
    create_default_blocks()
    frozen(vn(11, 10))
    history.record_simulation_run(
        SYSTEM,
        started_at=vn(8, 0),
        ended_at=vn(10, 0),
        days=2,
        scale=1.0,
        summary={},
    )

    assert services.dashboard().simulated is False


# ---------------------------------------------------------------------------
# Số câu SQL.
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_query_count_does_not_depend_on_block_or_event_count(
    django_assert_max_num_queries,
):
    """Không bọc trong transaction của test: đi đúng nhánh thật (mở snapshot bằng
    `SET TRANSACTION`). Số câu không tăng khi bãi có thêm block (6 block H7-H12 thêm
    lại sau lần đo đầu), thêm block được lấp và thêm sự kiện."""
    data = Yard()
    later = [f"H{n}" for n in range(7, 13)]
    removed = list(Block.objects.filter(code__in=later))
    Block.objects.filter(code__in=later).delete()
    client = client_for()
    start = day_range(timezone.now().astimezone(VIETNAM).date()).start
    first = data.container()
    data.event("PLACE", first, start, target="F1-1-1-1", rtg=data.rtg_a)
    with django_assert_max_num_queries(80) as small:
        get(client, **POLL)

    for layout in removed:
        layout.pk = None
    Block.objects.bulk_create(removed)

    for serial, code in enumerate(("F2", "F5", "H1", "H2", "H6")):
        container = data.container()
        data.event(
            "PLACE",
            container,
            start,
            target=f"{code}-1-{serial + 1}-1",
            rtg=data.rtg_b,
        )
    with django_assert_max_num_queries(80) as large:
        body = get(client, **POLL)

    assert len(large.captured_queries) == len(small.captured_queries)
    assert len(body["blocks"]) == BLOCK_COUNT
    assert (
        sum(query["sql"] == services.SNAPSHOT_SQL for query in large.captured_queries)
        == 1
    )


def test_yard_fill_kpi_matches_dashboard_blocks_and_zones(frozen):
    """Thẻ YARD_FILL (`yard_fill_kpi`) và danh sách block/khu (`get_yard_overview`) là
    hai đường đọc; với tồn bãi hiện tại (cuối khoảng hôm nay là `clock.now()`), số
    container, sức chứa và % theo block và theo khu phải bằng nhau."""
    create_default_blocks()
    fill("F1", 7)
    fill("F5", 30, bay=10)
    fill("H3", 12)
    fill("H3", 2, claim="RESERVED")
    frozen(timezone.now())

    result = services.dashboard()

    yard_fill = next(k for k in result.kpis_today if k.code is KpiCode.YARD_FILL)
    by_block = {
        row.key: (row.numerator, row.denominator, row.value)
        for row in yard_fill.breakdown
        if row.dimension == "BLOCK"
    }
    by_zone = {
        row.key: (row.numerator, row.denominator, row.value)
        for row in yard_fill.breakdown
        if row.dimension == "ZONE"
    }
    assert by_block == {
        block.code: (block.occupied, block.capacity, block.fill_percent)
        for block in result.blocks
    }
    assert by_zone == {
        side: (zone.occupied, zone.capacity, zone.fill_percent)
        for side, zone in result.zones.items()
    }
    assert by_block["F5"][0] == 30  # noqa: PLR2004
    assert by_block["H3"][0] == 12  # noqa: PLR2004
