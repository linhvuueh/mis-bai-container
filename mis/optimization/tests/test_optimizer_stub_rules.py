"""Bộ tối ưu giả `tools.optimizer_stub` (story 7.3 phần C), test thuần không CSDL.

Thuật toán chọn ô trên snapshot dựng tay (tier, khu, reefer và ổ cắm, DG và DG khác lớp
sát mặt, ô có container hay giữ chỗ, cộng dồn, chuỗi đảo chuyển); các chế độ của `Stub`
trên transport giả; `HttpTransport` (429, lỗi mạng) trên opener giả; CLI thiếu key.
Đối chiếu với nhân HC thật (`hc.check`) ở các ca chính để chắc ô stub chọn là hợp lệ.
"""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import Self

import pytest

from mis.common.rules.slot import Slot
from mis.optimization.tests.helpers import LAYOUTS
from mis.optimization.tests.helpers import MAX_VGM_KG
from mis.optimization.tests.helpers import gp
from mis.yard.rules import hc
from tools.optimizer_stub import HttpTransport
from tools.optimizer_stub import Mode
from tools.optimizer_stub import Stub
from tools.optimizer_stub import StubError
from tools.optimizer_stub import TransportError
from tools.optimizer_stub import choose_moves
from tools.optimizer_stub import choose_placements
from tools.optimizer_stub import stub as stub_module
from tools.optimizer_stub import violate_moves
from tools.optimizer_stub import violate_placements
from tools.optimizer_stub.__main__ import EXIT_MISSING_KEY
from tools.optimizer_stub.__main__ import main

# ---------------------------------------------------------------------------
# Dựng snapshot.
# ---------------------------------------------------------------------------


def block(  # noqa: PLR0913 (dựng test, gọi bằng tên)
    code: str,
    *,
    zone: str = "EXPORT",
    special: str = "NONE",
    plugs: int = 0,
    bays: int = 2,
    rows: int = 2,
    tiers: int = 4,
    tier_limit: int = 4,
) -> dict[str, Any]:
    return {
        "code": code,
        "rows": rows,
        "bays": bays,
        "tiers": tiers,
        "tier_limit": tier_limit,
        "zone": zone,
        "special_zone": special,
        "reefer_plugs": plugs,
    }


def box(  # noqa: PLR0913
    number: str,
    *,
    direction: str = "EXPORT",
    category: str = "GP",
    reefer: bool = False,
    imdg: str | None = None,
    vgm: int = 20_000,
) -> dict[str, Any]:
    return {
        "container_number": number,
        "category": category,
        "direction": direction,
        "vgm_kg": vgm,
        "imdg_class": imdg,
        "reefer": reefer,
        "vessel_visit": None,
    }


def claim(
    code: str,
    number: str,
    kind: str = "OCCUPIED",
    *,
    leaving: bool = False,
    seq: int | None = None,
) -> dict[str, Any]:
    slot = Slot.parse(code)
    return {
        "slot": {
            "code": slot.code,
            "block_code": slot.block_code,
            "bay": slot.bay,
            "row": slot.row,
            "tier": slot.tier,
        },
        "kind": kind,
        "container_number": number,
        "seq": seq,
        "leaving": leaving,
    }


def snapshot(
    blocks: list[dict[str, Any]],
    claims: list[dict[str, Any]] | None = None,
    containers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "taken_at": "2026-12-07T00:00:00Z",
        "blocks": blocks,
        "claims": list(claims or []),
        "containers": list(containers or []),
    }


def slots(placements: list[dict[str, str]]) -> list[str]:
    return [entry["slot"] for entry in placements]


# ---------------------------------------------------------------------------
# Chọn ô SINGLE / VESSEL_BATCH.
# ---------------------------------------------------------------------------


def test_empty_block_takes_the_first_stack_at_tier_1():
    request = {"place": [box("A")]}

    assert choose_placements(snapshot([block("F1")]), request) == [
        {"container_number": "A", "slot": "F1-1-1-1"},
    ]


def test_slot_goes_right_above_the_container_in_the_stack():
    snap = snapshot(
        [block("F1")],
        [claim("F1-1-1-1", "X"), claim("F1-1-1-2", "Y")],
        [box("X"), box("Y")],
    )

    assert slots(choose_placements(snap, {"place": [box("A")]})) == ["F1-1-1-3"]


def test_full_stack_at_the_tier_limit_moves_to_the_next_stack():
    snap = snapshot(
        [block("F1", tier_limit=2)],
        [claim("F1-1-1-1", "X"), claim("F1-1-1-2", "Y")],
        [box("X"), box("Y")],
    )

    assert slots(choose_placements(snap, {"place": [box("A")]})) == ["F1-1-2-1"]


def test_tier_limit_lower_than_tiers_is_respected():
    full = block("F1", bays=1, rows=1, tiers=4, tier_limit=1)
    snap = snapshot([full], [claim("F1-1-1-1", "X")], [box("X")])

    assert choose_placements(snap, {"place": [box("A")]}) == []


def test_a_leaving_container_does_not_carry_the_next_one():
    snap = snapshot(
        [block("F1")],
        [claim("F1-1-1-1", "X", leaving=True)],
        [box("X")],
    )

    assert slots(choose_placements(snap, {"place": [box("A")]})) == ["F1-1-2-1"]


def test_placement_may_go_above_a_reservation():
    snap = snapshot(
        [block("F1")],
        [claim("F1-1-1-1", "X", "RESERVED", seq=3)],
        [box("X")],
    )

    assert slots(choose_placements(snap, {"place": [box("A")]})) == ["F1-1-1-2"]


def test_zone_import_container_skips_export_blocks():
    snap = snapshot([block("F1"), block("F7", zone="IMPORT")])

    assert slots(
        choose_placements(snap, {"place": [box("A", direction="IMPORT")]}),
    ) == [
        "F7-1-1-1",
    ]


def test_reefer_needs_a_reefer_block_with_a_free_plug():
    snap = snapshot(
        [
            block("F1"),
            block("H11", special="REEFER", plugs=1),
            block("H12", special="REEFER", plugs=2),
        ],
        [claim("H11-1-1-1", "R0")],
        [box("R0", category="RF", reefer=True)],
    )
    request = {
        "place": [
            box("R1", category="RF", reefer=True),
            box("R2", category="RF", reefer=True),
            box("R3", category="RF", reefer=True),
        ],
    }

    # H11 hết ổ; H12 có 2 ổ: R1, R2 vào H12 (cộng dồn), R3 không còn chỗ.
    assert choose_placements(snap, request) == [
        {"container_number": "R1", "slot": "H12-1-1-1"},
        {"container_number": "R2", "slot": "H12-1-1-2"},
    ]


def test_dg_needs_a_dg_block_and_avoids_a_dg_of_another_class_next_to_it():
    snap = snapshot(
        [block("F1"), block("F10", special="DG")],
        [claim("F10-1-1-1", "D0")],
        [box("D0", category="DG", imdg="3")],
    )

    # Trên D0 (sát mặt, khác lớp) không được; F10-1-2-1 sát mặt D0 theo row cũng không;
    # F10-2-1-1 sát theo bay cũng không; F10-2-2-1 thì được.
    assert slots(
        choose_placements(snap, {"place": [box("D1", category="DG", imdg="8")]}),
    ) == ["F10-2-2-1"]
    # Cùng lớp thì đặt ngay trên.
    assert slots(
        choose_placements(snap, {"place": [box("D2", category="DG", imdg="3")]}),
    ) == ["F10-1-1-2"]


def test_gp_never_lands_in_a_block_of_another_direction_even_if_earlier():
    snap = snapshot([block("F7", zone="IMPORT"), block("F1")])

    assert slots(choose_placements(snap, {"place": [box("A")]})) == ["F1-1-1-1"]


def test_cumulative_placements_get_distinct_slots_and_count_for_the_next_one():
    snap = snapshot([block("F1", bays=1, rows=1, tier_limit=2), block("F2")])

    assert slots(
        choose_placements(snap, {"place": [box("A"), box("B"), box("C")]}),
    ) == ["F1-1-1-1", "F1-1-1-2", "F2-1-1-1"]


def test_container_without_a_slot_is_left_out_and_the_rest_still_placed():
    snap = snapshot([block("F7", zone="IMPORT")])
    request = {"place": [box("A"), box("B", direction="IMPORT")]}

    assert choose_placements(snap, request) == [
        {"container_number": "B", "slot": "F7-1-1-1"},
    ]


def _hc_projection(snap: dict[str, Any]) -> hc.Projection:
    """Bãi dự kiến của nhân HC thật từ một snapshot dựng trên bố cục mặc định (mọi
    container là GP hàng xuất)."""
    claims = [
        hc.Claim(
            slot=Slot.parse(entry["slot"]["code"]),
            container=gp(index),
            kind=hc.ClaimKind(entry["kind"]),
            seq=entry["seq"],
        )
        for index, entry in enumerate(snap["claims"], start=1)
    ]
    return hc.project(LAYOUTS, claims)


def test_chosen_slots_pass_the_real_hc_kernel_cumulatively():
    """Đối chiếu với nhân HC thật trên bố cục mặc định (F1 khu xuất)."""
    layout = LAYOUTS["F1"]
    f1 = block(
        "F1",
        bays=layout.bays,
        rows=layout.rows,
        tiers=layout.tiers,
        tier_limit=layout.tier_limit,
    )
    snap = snapshot([f1], [claim("F1-1-1-1", "X")], [box("X")])
    projection = _hc_projection(snap)
    numbers = ["A", "B", "C", "D"]

    placements = choose_placements(snap, {"place": [box(n) for n in numbers]})

    assert slots(placements) == ["F1-1-1-2", "F1-1-1-3", "F1-1-1-4", "F1-1-2-1"]
    current = projection
    for seq, entry in enumerate(placements, start=100):
        change = hc.Place(
            target=Slot.parse(entry["slot"]),
            container=gp(seq),
            kind=hc.ClaimKind.RESERVED,
            seq=seq,
        )
        assert hc.check(current, change, max_vgm_kg=MAX_VGM_KG).ok, entry
        current = hc.apply(current, change)


def test_violate_puts_the_first_container_on_an_occupied_slot():
    snap = snapshot(
        [block("F1")],
        [claim("F1-2-2-1", "R", "RESERVED", seq=1), claim("F1-1-1-1", "X")],
        [box("X"), box("R")],
    )

    assert violate_placements(snap, {"place": [box("A"), box("B")]}) == [
        {"container_number": "A", "slot": "F1-1-1-1"},
        # B chọn ô như khi A không được đặt (đề xuất của A bị loại).
        {"container_number": "B", "slot": "F1-1-1-2"},
    ]


def test_violate_without_any_claim_floats_the_first_container():
    assert violate_placements(snapshot([block("F1")]), {"place": [box("A")]}) == [
        {"container_number": "A", "slot": "F1-1-1-2"},
    ]


# ---------------------------------------------------------------------------
# Chuỗi đảo chuyển RESHUFFLE.
# ---------------------------------------------------------------------------


def reshuffle_snapshot() -> tuple[dict[str, Any], dict[str, Any]]:
    """Block F5 2x2: chồng F5-1-1 cao 3 (B đáy, cần lấy; M giữa; T trên)."""
    snap = snapshot(
        [block("F5")],
        [
            claim("F5-1-1-1", "B", leaving=True),
            claim("F5-1-1-2", "M"),
            claim("F5-1-1-3", "T"),
        ],
        [box("B"), box("M"), box("T")],
    )
    request = {"place": [box("T"), box("M")], "retrieve": box("B")}
    return snap, request


def test_moves_go_top_down_to_other_stacks_with_seq_from_1():
    snap, request = reshuffle_snapshot()

    assert choose_moves(snap, request) == [
        {
            "seq": 1,
            "container_number": "T",
            "from_slot": "F5-1-1-3",
            "to_slot": "F5-1-2-1",
        },
        {
            "seq": 2,
            "container_number": "M",
            "from_slot": "F5-1-1-2",
            "to_slot": "F5-1-2-2",
        },
    ]


def test_moves_never_land_on_a_reservation():
    snap, request = reshuffle_snapshot()
    snap["claims"].append(claim("F5-1-2-1", "R", "RESERVED", seq=1))
    snap["containers"].append(box("R"))

    moves = choose_moves(snap, request)

    assert moves is not None
    assert [move["to_slot"] for move in moves] == ["F5-2-1-1", "F5-2-1-2"]


def test_moves_without_room_is_none():
    snap, request = reshuffle_snapshot()
    snap["blocks"] = [block("F5", bays=1, rows=1)]

    assert choose_moves(snap, request) is None


def test_violate_moves_floats_step_1():
    snap, request = reshuffle_snapshot()

    moves = violate_moves(snap, request)

    assert moves is not None
    assert moves[0] == {
        "seq": 1,
        "container_number": "T",
        "from_slot": "F5-1-1-3",
        "to_slot": "F5-2-1-2",
    }
    assert moves[1]["seq"] == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Stub trên transport giả.
# ---------------------------------------------------------------------------

DEADLINE = "2026-12-07T00:00:10Z"
DEADLINE_TS = datetime.fromisoformat(DEADLINE).timestamp()


class FakeTransport:
    def __init__(self, *responses: tuple[int, dict[str, Any] | None]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, path: str, body: Any) -> tuple[int, dict[str, Any] | None]:
        self.calls.append((path, dict(body)))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def claimed(kind: str = "SINGLE") -> dict[str, Any]:
    return {
        "job_code": "J-000001",
        "kind": kind,
        "deadline_at": DEADLINE,
        "claim_token": "tok",
        "snapshot": snapshot([block("F1")]),
        "request": {"place": [box("A")]},
    }


def test_no_job_is_none():
    transport = FakeTransport((204, None))

    assert Stub(transport, Mode.CORRECT, ["SINGLE"]).run_once() is None
    assert transport.calls == [("/optimizer/jobs/claim", {"types": ["SINGLE"]})]


def test_correct_submits_the_placements_and_returns_the_outcome():
    response = {"status": "SUCCEEDED", "accepted": [], "rejected": []}
    transport = FakeTransport((200, claimed()), (200, response))

    outcome = Stub(transport, "correct").run_once()

    assert outcome is not None
    assert (outcome.job_code, outcome.kind, outcome.mode, outcome.status) == (
        "J-000001",
        "SINGLE",
        Mode.CORRECT,
        200,
    )
    assert outcome.body == response
    assert transport.calls[0] == ("/optimizer/jobs/claim", {})
    assert transport.calls[1] == (
        "/optimizer/jobs/J-000001/result",
        {
            "claim_token": "tok",
            "placements": [{"container_number": "A", "slot": "F1-1-1-1"}],
        },
    )


def test_fail_mode_reports_the_fixed_reason():
    transport = FakeTransport((200, claimed()), (200, {"status": "FAILED"}))

    outcome = Stub(transport, Mode.FAIL).run_once()

    assert outcome is not None
    assert transport.calls[1] == (
        "/optimizer/jobs/J-000001/fail",
        {"claim_token": "tok", "reason": "Bộ tối ưu giả: chế độ báo lỗi."},
    )


def test_late_mode_sleeps_past_the_deadline_before_submitting():
    slept: list[float] = []
    transport = FakeTransport((200, claimed()), (409, {"code": "JOB_EXPIRED"}))

    outcome = Stub(
        transport,
        Mode.LATE,
        sleep=slept.append,
        clock=lambda: DEADLINE_TS - 4,
    ).run_once()

    assert slept == [5.0]
    assert outcome is not None
    assert outcome.status == 409  # noqa: PLR2004
    assert transport.calls[1][0] == "/optimizer/jobs/J-000001/result"


def test_reshuffle_without_a_chain_fails_the_job():
    job = claimed("RESHUFFLE")
    job["snapshot"] = snapshot(
        [block("F5", bays=1, rows=1)],
        [claim("F5-1-1-1", "B"), claim("F5-1-1-2", "T")],
        [box("B"), box("T")],
    )
    job["request"] = {"place": [box("T")], "retrieve": box("B")}
    transport = FakeTransport((200, job), (200, {"status": "FAILED"}))

    Stub(transport).run_once()

    assert transport.calls[1][0] == "/optimizer/jobs/J-000001/fail"


def test_a_claim_outside_the_protocol_is_a_stub_error():
    with pytest.raises(StubError):
        Stub(FakeTransport((401, {"code": "NOT_AUTHENTICATED"}))).run_once()


def test_run_forever_survives_network_errors_and_sleeps_between_rounds():
    slept: list[float] = []
    transport = FakeTransport(
        TransportError("mất mạng"),  # type: ignore[arg-type]
        (204, None),
        (401, {"code": "NOT_AUTHENTICATED"}),
    )

    Stub(transport, sleep=slept.append).run_forever(0.5, max_rounds=3)

    assert slept == [0.5, 0.5, 0.5]
    assert len(transport.calls) == 3  # noqa: PLR2004


def test_run_forever_survives_a_malformed_claim():
    slept: list[float] = []
    broken = claimed()
    del broken["snapshot"]
    transport = FakeTransport((200, broken), (204, None))

    Stub(transport, sleep=slept.append).run_forever(0.5, max_rounds=2)

    assert slept == [0.5, 0.5]
    assert len(transport.calls) == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# HttpTransport.
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def http_error(status: int, body: dict[str, Any]) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "http://django:8000/api/ext/v1/optimizer/jobs/claim",
        status,
        "error",
        {},  # type: ignore[arg-type]
        io.BytesIO(json.dumps(body).encode()),
    )


def test_http_transport_waits_retry_after_on_429_then_calls_again():
    requests: list[Any] = []
    slept: list[float] = []
    answers: list[Any] = [
        http_error(429, {"code": "RATE_LIMITED", "retry_after_s": 2}),
        FakeResponse(204, b""),
    ]

    def opener(request: Any, timeout: float) -> Any:
        requests.append((request, timeout))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = HttpTransport(
        "http://django:8000/api/ext/v1/",
        "k-123",
        timeout_s=3,
        opener=opener,
        sleep=slept.append,
    )

    assert transport.post("/optimizer/jobs/claim", {}) == (204, None)
    assert slept == [2.0]
    assert len(requests) == 2  # noqa: PLR2004
    request, timeout = requests[0]
    assert request.full_url == "http://django:8000/api/ext/v1/optimizer/jobs/claim"
    assert request.get_header("Authorization") == "Bearer k-123"
    assert request.get_method() == "POST"
    assert timeout == 3  # noqa: PLR2004


def test_http_transport_returns_error_bodies():
    def opener(request: Any, timeout: float) -> Any:
        raise http_error(409, {"code": "JOB_EXPIRED"})

    transport = HttpTransport("http://x/api/ext/v1", "k", opener=opener)

    assert transport.post("/optimizer/jobs/J-1/result", {}) == (
        409,
        {"code": "JOB_EXPIRED"},
    )


def test_http_transport_network_error_is_a_transport_error():
    def opener(request: Any, timeout: float) -> Any:
        reason = "Connection refused"
        raise urllib.error.URLError(reason)

    with pytest.raises(TransportError):
        HttpTransport("http://x/api/ext/v1", "k", opener=opener).post("/p", {})


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def test_cli_without_a_key_exits_with_instructions(monkeypatch, capsys):
    monkeypatch.delenv("MIS_OPTIMIZER_KEY", raising=False)

    assert main(["--mode", "correct"]) == EXIT_MISSING_KEY
    assert "Quản trị › API key" in capsys.readouterr().err  # noqa: RUF001


def test_stub_package_imports_nothing_from_the_app():
    """AD-16: bộ tối ưu giả chỉ dùng thư viện chuẩn, không import `mis`, `config` hay
    Django."""
    files = sorted(Path(stub_module.__file__).parent.glob("*.py"))
    assert {path.name for path in files} >= {"__init__.py", "__main__.py", "stub.py"}
    for path in files:
        source = path.read_text(encoding="utf-8")
        for name in ("mis", "config", "django", "ninja"):
            assert f"import {name}" not in source, path
            assert f"from {name}" not in source, path


@pytest.fixture
def captured(monkeypatch) -> list[Stub]:
    """Thay `Stub.run_forever` để CLI không chạy vòng thật; trả các stub đã dựng."""
    stubs: list[Stub] = []

    def fake_run_forever(self: Stub, interval_s: float = 0.5, **_: Any) -> None:
        stubs.append(self)

    monkeypatch.setattr(Stub, "run_forever", fake_run_forever)
    monkeypatch.setenv("MIS_OPTIMIZER_KEY", "mis_test")
    monkeypatch.delenv("OPTIMIZER_STUB_MODE", raising=False)
    monkeypatch.delenv("MIS_EXT_BASE_URL", raising=False)
    return stubs


def test_cli_reads_mode_and_base_url_from_env_and_parses_kinds(monkeypatch, captured):
    monkeypatch.setenv("OPTIMIZER_STUB_MODE", "violate")
    monkeypatch.setenv("MIS_EXT_BASE_URL", "http://mis.test:8000/api/ext/v1")

    assert main(["--kinds", "single,reshuffle"]) == 0

    [built] = captured
    assert built.mode is Mode.VIOLATE
    assert isinstance(built.transport, HttpTransport)
    assert built.transport.base_url == "http://mis.test:8000/api/ext/v1"
    assert built.kinds == ["SINGLE", "RESHUFFLE"]


@pytest.mark.parametrize(
    "argv",
    [["--kinds", "BOGUS"], ["--interval", "0"], ["--interval", "-1"]],
    ids=["kinds-la", "interval-0", "interval-am"],
)
def test_cli_rejects_bad_arguments(captured, argv):
    with pytest.raises(SystemExit):
        main(argv)
    assert captured == []


def test_cli_rejects_a_bad_mode_from_env_without_a_traceback(
    monkeypatch,
    captured,
    capsys,
):
    monkeypatch.setenv("OPTIMIZER_STUB_MODE", "violet")

    with pytest.raises(SystemExit) as caught:
        main([])

    assert caught.value.code == 2  # noqa: PLR2004
    assert "violet" in capsys.readouterr().err
    assert captured == []


def test_cli_accepts_an_upper_case_mode(monkeypatch, captured):
    monkeypatch.setenv("OPTIMIZER_STUB_MODE", "VIOLATE")

    assert main([]) == 0
    assert captured[0].mode is Mode.VIOLATE
