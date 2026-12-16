"""Kịch bản chạy thử với bộ tối ưu thật (`tools.optimizer_trial`, story 7.5).

Kịch bản chỉ chạy tay (`scripts/optimizer_trial.sh`), nên ở đây giữ ba thứ dễ hỏng mà
không ai thấy: chốt chặn CSDL, cách kết luận SM-4, và các hàm riêng mà nó mượn của hai
luồng lịch sử.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from mis.gate import history as gate_history
from mis.operations import history as operations_history
from tools.optimizer_trial import scenario

KINDS = ("SINGLE", "RESHUFFLE", "VESSEL_BATCH")


def _job(kind: str, **values: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "status": "SUCCEEDED",
        "late": False,
        "asked": 1,
        "accepted": 1,
        "used": 1,
        "rejected": 0,
        "rejected_codes": {},
        "fallback_reason": None,
        "response_s": 0.5,
        **values,
    }


def _check(**by_kind: int) -> dict[str, Any]:
    return {"after": "bước thử", "violations_by_kind": by_kind}


@pytest.mark.parametrize("command", ["key", "run"])
def test_refuses_a_database_that_is_not_the_trial_one(command, settings):
    """CSDL của test không bắt đầu bằng `mis_sm4`; không mở kết nối nào."""
    assert not settings.DATABASES["default"]["NAME"].startswith(scenario.DB_PREFIX)

    with pytest.raises(SystemExit, match="không phải CSDL thử"):
        scenario.main([command])


def test_passes_when_every_kind_used_a_mip_slot():
    rows = scenario.summary([_job(kind) for kind in KINDS])

    assert scenario.failures(rows, [_check(), _check(RESERVED=2)]) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "EXPIRED", "used": 0},
        {"late": True, "used": 0},
        {"status": "FAILED", "used": 0},
        {"used": 0, "fallback_reason": "MIP_REJECTED"},
    ],
)
def test_fails_when_a_kind_has_no_used_mip_slot(bad):
    jobs = [_job("SINGLE"), _job("RESHUFFLE", **bad), _job("VESSEL_BATCH")]

    [reason] = scenario.failures(scenario.summary(jobs), [_check()])

    assert reason.startswith("RESHUFFLE")


def test_fails_when_a_container_sits_in_a_wrong_slot():
    rows = scenario.summary([_job(kind) for kind in KINDS])

    [reason] = scenario.failures(rows, [_check(OCCUPIED=1)])

    assert "1 container nằm sai ô" in reason


def test_p95_is_the_nearest_rank():
    assert scenario.p95([float(value) for value in range(1, 21)]) == 19.0  # noqa: PLR2004
    assert scenario.p95([3.0]) == 3.0  # noqa: PLR2004
    assert scenario.p95([]) is None


@pytest.mark.parametrize(
    ("alias", "module"),
    [("gate_history", gate_history), ("operations_history", operations_history)],
)
def test_borrowed_history_steps_still_exist(alias, module):
    source = Path(scenario.__file__).read_text(encoding="utf-8")
    names = set(re.findall(rf"\b{alias}\.(\w+)", source))

    assert names
    assert {name for name in names if not hasattr(module, name)} == set()
