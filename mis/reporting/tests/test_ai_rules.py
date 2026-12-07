"""Phần thuần của dữ liệu lịch sử AI (`reporting.rules.ai`, story 8.5 phần A): dựng
một lượt từ sự kiện, không cần CSDL."""

from __future__ import annotations

import itertools
from datetime import UTC
from datetime import datetime

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import YardExit
from mis.operations.rules.work_order import TargetSource
from mis.reporting.rules import ai

_IDS = itertools.count(1)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 20, hour, minute, tzinfo=UTC)


def event(  # noqa: PLR0913 (các phần của một sự kiện, gọi bằng tên)
    kind: EventKind,
    when: datetime,
    *,
    slot: str | None = None,
    cause: EventCause = EventCause.ORDER,
    exit_via: YardExit | None = None,
    suggestion_source: str | None = None,
    fallback_version: str | None = None,
    reversed_: bool = False,
    simulated: bool = False,
    event_id: int | None = None,
) -> ai.VisitEvent:
    return ai.VisitEvent(
        id=event_id if event_id is not None else next(_IDS),
        occurred_at=when,
        kind=kind,
        cause=cause,
        slot=slot,
        exit_via=exit_via,
        suggestion_source=suggestion_source,
        fallback_version=fallback_version,
        reversed=reversed_,
        simulated=simulated,
    )


PLACE, MOVE, REMOVE = EventKind.PLACE, EventKind.MOVE, EventKind.REMOVE
CUT = at(23)
FOUR_AND_A_HALF = 4.5


def test_departed_visit_has_two_segments_exit_and_dwell():
    history = ai.visit_history(
        [
            event(PLACE, at(8), slot="F1-1-1-1", suggestion_source="SUGGESTION"),
            event(
                MOVE,
                at(10),
                slot="F1-2-1-1",
                suggestion_source="FALLBACK",
                fallback_version="v1",
            ),
            event(REMOVE, at(12, 30), exit_via=YardExit.TRUCK),
        ],
        CUT,
    )

    assert history.yard_in_at == at(8)
    assert (history.yard_out_at, history.exit) == (at(12, 30), YardExit.TRUCK)
    assert history.dwell_hours == FOUR_AND_A_HALF
    assert history.positions == [
        ai.Position(
            "F1-1-1-1",
            at(8),
            at(10),
            EventCause.ORDER,
            TargetSource.SUGGESTION,
            None,
        ),
        ai.Position(
            "F1-2-1-1",
            at(10),
            at(12, 30),
            EventCause.ORDER,
            TargetSource.FALLBACK,
            "v1",
        ),
    ]
    assert history.simulated is False


def test_visit_still_in_yard_has_open_last_segment():
    history = ai.visit_history(
        [event(PLACE, at(1), slot="H2-1-1-1", cause=EventCause.SEED)],
        CUT,
    )

    assert (history.yard_out_at, history.exit, history.dwell_hours) == (
        None,
        None,
        None,
    )
    assert history.positions[-1].to is None
    assert history.positions[-1].cause is EventCause.SEED


def test_undone_move_and_its_undo_are_ignored():
    history = ai.visit_history(
        [
            event(PLACE, at(8), slot="F1-1-1-1"),
            event(MOVE, at(9), slot="F1-5-1-1", reversed_=True),
            event(MOVE, at(9, 1), slot="F1-1-1-1", cause=EventCause.UNDO),
            event(MOVE, at(11), slot="F1-3-1-1"),
        ],
        CUT,
    )

    assert [(p.slot, p.from_, p.to) for p in history.positions] == [
        ("F1-1-1-1", at(8), at(11)),
        ("F1-3-1-1", at(11), None),
    ]


def test_events_at_or_after_cut_are_not_used():
    history = ai.visit_history(
        [
            event(PLACE, at(8), slot="F1-1-1-1"),
            event(REMOVE, at(12, 30), exit_via=YardExit.TRUCK, simulated=True),
        ],
        at(11),
    )

    assert history.yard_out_at is None
    assert history.positions[-1].to is None
    assert history.simulated is False


def test_events_are_merged_by_id_not_time():
    # Ghi sau (id lớn hơn) nhưng `occurred_at` sớm hơn: vẫn là đoạn sau.
    history = ai.visit_history(
        [
            event(MOVE, at(9, 59), slot="F1-2-1-1", event_id=2),
            event(PLACE, at(10), slot="F1-1-1-1", event_id=1),
        ],
        CUT,
    )

    # Đoạn đầu đóng lúc 09:59 (trước lúc mở): `to` kẹp bằng `from`.
    assert [(p.slot, p.from_, p.to) for p in history.positions] == [
        ("F1-1-1-1", at(10), at(10)),
        ("F1-2-1-1", at(9, 59), None),
    ]
    assert history.yard_in_at == at(10)


def test_dwell_is_never_negative():
    history = ai.visit_history(
        [
            event(PLACE, at(10), slot="F1-1-1-1", event_id=1),
            event(REMOVE, at(9, 59), exit_via=YardExit.VESSEL, event_id=2),
        ],
        CUT,
    )

    assert (history.dwell_hours, history.exit) == (0.0, YardExit.VESSEL)
    assert history.positions[0].to == at(10)


def test_event_without_slot_keeps_open_segment_and_sets_yard_in():
    history = ai.visit_history(
        [
            event(PLACE, at(7)),
            event(PLACE, at(8), slot="F1-1-1-1"),
            event(MOVE, at(9)),
            event(MOVE, at(10), slot="F1-2-1-1"),
        ],
        CUT,
    )

    assert history.yard_in_at == at(7)
    assert [(p.slot, p.from_, p.to) for p in history.positions] == [
        ("F1-1-1-1", at(8), at(10)),
        ("F1-2-1-1", at(10), None),
    ]


def test_simulated_when_any_event_before_cut_is_simulated():
    history = ai.visit_history(
        [
            event(PLACE, at(8), slot="F1-1-1-1"),
            event(EventKind.GATE_OUT, at(9), simulated=True),
        ],
        CUT,
    )

    assert history.simulated is True
    assert len(history.positions) == 1


def test_unknown_suggestion_source_is_none():
    assert ai.target_source("ROBOT") is None
    assert ai.target_source(None) is None
    assert ai.target_source("MANUAL") is TargetSource.MANUAL


def test_dwell_hours_rounds_half_up_to_hundredths():
    # 0,01 giờ là 36 giây: 18 giây làm tròn lên, 17 giây làm tròn xuống.
    def seconds(value: int) -> datetime:
        return datetime(2026, 11, 20, 0, 0, value, tzinfo=UTC)

    assert [
        ai.dwell_hours(at(0), seconds(18)),
        ai.dwell_hours(at(0), seconds(17)),
        ai.dwell_hours(at(0), at(1, 20)),
    ] == [0.01, 0.0, 1.33]
