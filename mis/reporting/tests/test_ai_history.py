"""Hàm truy vấn dữ liệu lịch sử AI (`reporting.services.ai_container_visits`, story 8.5
phần A) trên bộ dữ liệu có đáp số biết trước (`ai_data`)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.common import clock
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import encode_cursor
from mis.containers.models import Container
from mis.operations.rules.work_order import TargetSource
from mis.reporting import services
from mis.reporting.tests import ai_data
from mis.reporting.tests.ai_data import END
from mis.reporting.tests.ai_data import START
from mis.reporting.tests.ai_data import at

pytestmark = pytest.mark.django_db


@pytest.fixture
def data() -> ai_data.AiYard:
    return ai_data.build()


def window(**values) -> services.KpiFilter:
    return services.KpiFilter(start=START, end=END, **values)


def visits(
    kpi_filter: services.KpiFilter,
    **kwargs,
) -> dict[int, services.AiContainerVisit]:
    page = services.ai_container_visits(kpi_filter, **kwargs)
    return {item.visit_id: item for item in page.items}


def test_selects_visits_overlapping_the_window(data):
    page = services.ai_container_visits(window())

    assert [item.visit_id for item in page.items] == sorted(
        [data.out, data.still, data.undone, data.moved],
    )
    assert page.next_cursor is None


def test_departed_visit(data):
    item = visits(window())[data.out]

    assert (item.yard_in_at, item.yard_out_at) == (at(20, 8), at(20, 12, 30))
    assert (item.exit, item.dwell_hours, item.vgm_kg) == (YardExit.TRUCK, 4.5, 24_100)
    assert [
        (p.slot, p.from_, p.to, p.cause, p.suggestion_source, p.fallback_version)
        for p in item.positions
    ] == [
        (
            "F1-1-1-1",
            at(20, 8),
            at(20, 10),
            EventCause.ORDER,
            TargetSource.SUGGESTION,
            None,
        ),
        (
            "F1-2-1-1",
            at(20, 10),
            at(20, 12, 30),
            EventCause.ORDER,
            TargetSource.FALLBACK,
            "FB-1",
        ),
    ]
    assert (item.vessel_visit, item.pod, item.simulated) == (None, None, False)


def test_visit_still_in_yard(data):
    item = visits(window())[data.still]

    assert item.yard_in_at == at(19, 10)
    assert (item.yard_out_at, item.exit, item.dwell_hours) == (None, None, None)
    assert [(p.slot, p.to, p.cause) for p in item.positions] == [
        ("H2-1-1-1", None, EventCause.SEED),
    ]
    assert (item.vessel_visit, item.pod) == ("MSC ANNA / 245N", "SGSIN")
    assert (item.category.value, item.direction.value) == ("RF", "IMPORT")


def test_undone_pair_is_hidden(data):
    item = visits(window())[data.undone]

    assert [(p.slot, p.from_, p.to, p.cause) for p in item.positions] == [
        ("F2-1-1-1", at(20, 7), at(20, 11), EventCause.ORDER),
        ("F2-4-1-1", at(20, 11), None, EventCause.CORRECTION),
    ]
    assert item.positions[0].suggestion_source is TargetSource.MANUAL


def test_remove_after_cut_is_not_visible(data):
    item = visits(services.KpiFilter(start=START, end=at(20, 11)))[data.out]

    assert (item.yard_out_at, item.exit, item.dwell_hours) == (None, None, None)
    assert [(p.slot, p.to) for p in item.positions] == [
        ("F1-1-1-1", at(20, 10)),
        ("F1-2-1-1", None),
    ]


def test_future_end_is_cut_at_now(data):
    now = clock.now()
    data.event(
        "MOVE",
        data.still,
        now + timedelta(hours=1),
        source="H2-1-1-1",
        target="H2-2-1-1",
    )

    # Khoảng tính từ giờ thật (không cố định), để không vượt 366 ngày về sau.
    page = services.ai_container_visits(
        services.KpiFilter(
            start=now - timedelta(days=1),
            end=now + timedelta(days=1),
        ),
    )

    moments = [
        moment
        for item in page.items
        for position in item.positions
        for moment in (position.from_, position.to)
        if moment is not None
    ]
    assert moments
    assert all(moment < now for moment in moments)
    still = next(item for item in page.items if item.visit_id == data.still)
    assert still.positions[-1].slot == "H2-1-1-1"
    assert still.positions[-1].to is None


def test_block_filter_uses_segments_inside_the_window(data):
    assert set(visits(window(block_codes={"F1"}))) == {data.out}
    assert set(visits(window(block_codes={"H3"}))) == {data.moved}
    assert set(visits(window(zone="H"))) == {data.still, data.moved}
    assert set(visits(window(zone="F", block_codes={"H3"}))) == set()


def test_vessel_filter(data):
    assert set(visits(window(vessel_visit_id=data.vessel_id))) == {data.still}


def test_simulated_flag(data):
    data.event("GATE_OUT", data.out, at(20, 12, 40), simulated=True)

    result = visits(window())

    assert result[data.out].simulated is True
    assert result[data.still].simulated is False


def test_pages_chain_without_duplicates(data):
    extra = data.container()
    data.event("PLACE", extra, at(20, 9), target="F4-1-1-1")
    expected = sorted([data.out, data.still, data.undone, data.moved, extra])

    seen: list[int] = []
    cursor = None
    pages = 0
    while True:
        page = services.ai_container_visits(window(), cursor=cursor, limit=2)
        pages += 1
        seen.extend(item.visit_id for item in page.items)
        cursor = page.next_cursor
        if cursor is None:
            break

    assert (pages, seen) == (3, expected)


def _vessel_visit_in_f6(data: ai_data.AiYard, hour: int) -> None:
    visit = data.container(vessel_visit_id=data.vessel_id)
    data.event("PLACE", visit, at(20, hour), target=f"F6-{hour}-1-1")
    data.event(
        "MOVE",
        visit,
        at(20, hour, 30),
        source=f"F6-{hour}-1-1",
        target=f"F6-{hour}-2-1",
    )


@pytest.mark.parametrize(
    "extra",
    [{}, {"zone": "F"}, {"block_codes": {"F6"}}],
    ids=["vessel", "vessel+zone", "vessel+block"],
)
def test_query_count_does_not_grow_with_visits(data, extra):
    kpi_filter = window(vessel_visit_id=data.vessel_id, **extra)
    _vessel_visit_in_f6(data, 8)
    with CaptureQueriesContext(connection) as few:
        before = services.ai_container_visits(kpi_filter)
    for hour in range(9, 14):
        _vessel_visit_in_f6(data, hour)

    with CaptureQueriesContext(connection) as many:
        after = services.ai_container_visits(kpi_filter)

    assert len(after.items) == len(before.items) + 5
    assert len(many) == len(few)


def test_container_number_and_vessel_id_come_from_the_visit(data):
    numbers = Container.objects.in_bulk(field_name="pk")
    for item in services.ai_container_visits(window()).items:
        assert item.container_number == numbers[item.visit_id].number
        assert item.vessel_visit_id == numbers[item.visit_id].vessel_visit_id
    assert visits(window())[data.still].vessel_visit_id == data.vessel_id


def test_vessel_exit(data):
    visit = data.container()
    data.event("PLACE", visit, at(20, 8), target="F9-1-1-1")
    data.event("REMOVE", visit, at(20, 9), source="F9-1-1-1", exit_via="VESSEL")

    item = visits(window())[visit]

    assert (item.exit, item.yard_out_at, item.dwell_hours) == (
        YardExit.VESSEL,
        at(20, 9),
        1.0,
    )


def test_remove_exactly_at_start_is_not_selected(data):
    visit = data.container()
    data.event("PLACE", visit, at(19, 8), target="F9-1-1-1")
    data.event("REMOVE", visit, START, source="F9-1-1-1")

    assert visit not in visits(window())


def test_undone_events_do_not_count_for_selection(data):
    never = data.container()
    placed = data.event("PLACE", never, at(20, 8), target="F9-1-1-1")
    data.event(
        "REMOVE",
        never,
        at(20, 8, 1),
        source="F9-1-1-1",
        cause="UNDO",
        reverses=placed,
    )
    back = data.container()
    data.event("PLACE", back, at(19, 8), target="F9-2-1-1")
    removed = data.event("REMOVE", back, at(19, 9), source="F9-2-1-1")
    data.event(
        "PLACE",
        back,
        at(19, 9, 1),
        target="F9-2-1-1",
        cause="UNDO",
        reverses=removed,
    )

    result = visits(window())

    assert never not in result
    assert [(p.slot, p.to) for p in result[back].positions] == [("F9-2-1-1", None)]
    assert result[back].yard_out_at is None


def test_block_filter_ignores_moves_after_the_cut(data):
    visit = data.container()
    data.event("PLACE", visit, at(20, 8), target="F5-1-1-1")
    data.event("MOVE", visit, at(20, 12), source="F5-1-1-1", target="F7-1-1-1")
    past_end = services.KpiFilter(start=START, end=at(20, 11), block_codes={"F7"})

    assert visit not in visits(past_end)
    assert visit in visits(replace(past_end, block_codes={"F5"}))


def test_later_pages_reuse_the_first_page_cut(data, monkeypatch):
    t1, t2 = at(20, 13), at(20, 15)
    future_end = services.KpiFilter(start=START, end=at(25, 0))
    monkeypatch.setattr(clock, "now", lambda: t1)
    first = services.ai_container_visits(future_end, limit=2)
    assert [item.visit_id for item in first.items] == [data.out, data.still]
    # Giữa T1 và T2: lượt `moved` dời tiếp, có lượt mới vào bãi.
    data.event("MOVE", data.moved, at(20, 14), source="H3-1-1-1", target="H4-1-1-1")
    newcomer = data.container()
    data.event("PLACE", newcomer, at(20, 14), target="F9-1-1-1")
    monkeypatch.setattr(clock, "now", lambda: t2)

    second = services.ai_container_visits(
        future_end,
        cursor=first.next_cursor,
        limit=2,
    )

    assert [item.visit_id for item in second.items] == [data.undone, data.moved]
    assert second.next_cursor is None
    moved = second.items[1]
    assert [(p.slot, p.to) for p in moved.positions] == [
        ("F1-5-1-1", at(19, 12)),
        ("H3-1-1-1", None),
    ]
    assert moved.yard_out_at is None


@pytest.mark.parametrize(
    ("kpi_filter", "field"),
    [
        (services.KpiFilter(start=at(20, 10), end=at(20, 9)), "end"),
        (services.KpiFilter(start=at(20, 10), end=at(20, 10)), "end"),
        (
            services.KpiFilter(start=at(20, 10), end=at(20, 10) + timedelta(days=367)),
            "end",
        ),
        (window(block_codes={"Z9"}), "block_codes"),
        (window(zone="X"), "zone"),
    ],
)
def test_invalid_filter_is_422(data, kpi_filter, field):
    with pytest.raises(DomainError) as caught:
        services.ai_container_visits(kpi_filter)

    assert caught.value.code is ErrorCode.VALIDATION_ERROR
    assert field in caught.value.fields


def test_start_not_before_now_is_422():
    now = clock.now()
    with pytest.raises(DomainError) as caught:
        services.ai_container_visits(
            services.KpiFilter(
                start=now + timedelta(hours=1),
                end=now + timedelta(hours=2),
            ),
        )

    assert "start" in caught.value.fields


@pytest.mark.parametrize(
    "cursor",
    [
        "không-hợp-lệ",
        # Đúng dạng nhưng mốc cắt trước `start`.
        encode_cursor(at(19, 0), 5),
    ],
)
def test_bad_cursor_is_422(data, cursor):
    with pytest.raises(DomainError) as caught:
        services.ai_container_visits(window(), cursor=cursor)

    assert list(caught.value.fields) == ["cursor"]
