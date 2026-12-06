"""Bộ tối ưu giả `tools.optimizer_stub` chạy trên API thật (story 7.3 phần C).

Transport là `DjangoClientTransport`: stub thật gọi `/api/ext/v1` qua
`django.test.Client` (middleware, xác thực Bearer, phạm vi key thật), bằng key
`optimizer` cấp qua `identity.services.issue_api_key`. Luồng dựng bằng service sẵn có:
gate-in hạ hàng thật (GATE xác nhận, G2 đọc `stage`), kế hoạch tàu (job
`VESSEL_BATCH`), lệnh bị đè (job `RESHUFFLE`); áp dụng bằng một vòng `worker-realtime`
thật (`realtime.Loop.cycle`).

Phủ ma trận I/O của spec: không có job; `correct` cho SINGLE (G2 `WAITING_OPTIMIZER →
PLACED` nguồn MIP), VESSEL_BATCH và RESHUFFLE; `violate` (HC-1, RESHUFFLE HC-2, dự phòng
`MIP_REJECTED`); `late` (409 `JOB_EXPIRED`, `result_late`, dự phòng; không ngủ thật:
hàm `sleep` giả đẩy hạn job về quá khứ); `fail` (FAILED, dự phòng ở chu kỳ kế); tắt bộ
tối ưu (không ai claim: job hết hạn, mọi luồng dùng dự phòng như Epic 5/6).
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.models import Lane
from mis.catalog.rules.lane import STANDARD_LANES
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.ext import ExtScope
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate.tests.test_gate_in import confirmed
from mis.gate.tests.test_gate_in import gate_order
from mis.gate.tests.test_gate_in import url
from mis.identity import services as identity_services
from mis.identity.tests.factories import UserFactory
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.optimization import realtime
from mis.optimization.models import SUGGESTION_SLOT
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.tests.test_ext_jobs import TARGET
from mis.optimization.tests.test_ext_jobs import buried_transfer
from mis.optimization.tests.test_ext_jobs import chain_targets
from mis.optimization.tests.test_ext_jobs import overdue
from mis.optimization.tests.test_ext_jobs import stored_target
from mis.yard.tests.factories import create_claim
from tools.optimizer_stub import Mode
from tools.optimizer_stub import Outcome
from tools.optimizer_stub import Stub

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping

    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.operations.models import VesselPlan
    from mis.operations.models import WorkOrder

pytestmark = pytest.mark.django_db

EXT_BASE = "/api/ext/v1"
FAIL_REASON = "Bộ tối ưu giả: chế độ báo lỗi."


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    settings.MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
    settings.MIS_GATE_PHOTO_MAX_EDGE_PX = 1600
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 24
    # Hạn rộng: test chỉ làm job quá hạn khi muốn (không phụ thuộc tốc độ máy).
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 60
    settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 60
    settings.MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS = 120
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture(autouse=True)
def yard(db):
    """24 block mặc định, một RTG phụ trách mọi block, 8 làn chuẩn (như gate-in)."""
    create_default_blocks()
    create_equipment(
        "RTG-01",
        blocks=tuple(Block.objects.values_list("code", flat=True)),
    )
    Lane.objects.bulk_create(
        Lane(code=spec.code, direction=spec.direction.value) for spec in STANDARD_LANES
    )
    yield
    assert_claims_match_orders()


@pytest.fixture
def dispatcher() -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def key(dispatcher) -> dict[str, str]:
    issued = identity_services.issue_api_key(dispatcher, ExtScope.OPTIMIZER)
    return {"Authorization": f"Bearer {issued.key}"}


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


class DjangoClientTransport:
    """Transport của stub trên `django.test.Client`: cùng đường đi như HTTP thật."""

    def __init__(self, headers: Mapping[str, str]) -> None:
        self.headers = dict(headers)
        self.calls: list[tuple[str, int]] = []

    def post(
        self,
        path: str,
        body: Mapping[str, Any],
    ) -> tuple[int, dict[str, Any] | None]:
        response = Client().post(
            f"{EXT_BASE}{path}",
            data=json.dumps(body),
            content_type="application/json",
            headers=self.headers,
        )
        self.calls.append((path, response.status_code))
        if not response.content:
            return response.status_code, None
        return response.status_code, response.json()


def stub(
    key: Mapping[str, str],
    mode: Mode,
    kinds: list[str] | None = None,
    *,
    sleep: Callable[[float], None] | None = None,
) -> Stub:
    def no_sleep(seconds: float) -> None:
        msg = f"Stub không được ngủ thật ({seconds} giây)."
        raise AssertionError(msg)

    return Stub(DjangoClientTransport(key), mode, kinds, sleep=sleep or no_sleep)


def run(
    key: Mapping[str, str],
    mode: Mode,
    kinds: list[str] | None = None,
    **values: Any,
) -> Outcome:
    outcome = stub(key, mode, kinds, **values).run_once()
    assert outcome is not None
    return outcome


def cycle() -> realtime.Cycle:
    result = realtime.Loop("worker-realtime", "worker-realtime@test:1:abc").cycle()
    assert result.step_errors == 0
    assert result.failed == []
    return result


def g2(client: Client, code: str) -> dict[str, Any]:
    response = client.get(url(code))
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def job_of(order: WorkOrder) -> OptimizationJob:
    assert order.current_job_id is not None
    return OptimizationJob.objects.get(pk=order.current_job_id)


def row(job: OptimizationJob) -> OptimizationJob:
    return OptimizationJob.objects.get(pk=job.pk)


def applied(job: OptimizationJob) -> dict[str, Any]:
    """`apply_result` của job (đã áp dụng)."""
    result = row(job).apply_result
    assert result is not None
    return result


def mip_slots(job: OptimizationJob) -> list[tuple[int, str, int | None]]:
    """(id lượt, ô, seq) của các gợi ý `MIP` của job."""
    found = []
    for mip in (
        PlacementSuggestion.objects.filter(job_id=job.pk, source="MIP")
        .select_related("block")
        .order_by("pk")
    ):
        slot = SUGGESTION_SLOT.to_slot(mip, mip.block.code)
        assert slot is not None
        found.append((mip.container_id, slot.code, mip.seq))
    return found


def occupy(serial: int, code: str, **values: Any) -> Container:
    other = create_container(container_number(serial), stage="IN_YARD", **values)
    create_claim(other, code)
    return other


def violation_codes(entry: Mapping[str, Any]) -> list[str]:
    return [violation["code"] for violation in entry["hc_violations"]]


def plan_targets(plan: VesselPlan) -> list[tuple[str | None, str | None]]:
    return [stored_target(order.pk) for order in plan_orders(plan)]


def voyage_plan(count: int) -> tuple[VesselPlan, OptimizationJob, list[Container]]:
    voyage = create_vessel_visit("SONGHAU", "2611W")
    boxes = [discharge_box(serial, voyage) for serial in range(1, count + 1)]
    plan = make_plan(voyage, boxes)
    return plan, plan_job(plan), boxes


# ---------------------------------------------------------------------------
# Không có job.
# ---------------------------------------------------------------------------


def test_io_no_job_is_none(key):
    transport = DjangoClientTransport(key)

    assert Stub(transport, Mode.CORRECT).run_once() is None
    assert transport.calls == [("/optimizer/jobs/claim", HTTPStatus.NO_CONTENT)]


# ---------------------------------------------------------------------------
# correct.
# ---------------------------------------------------------------------------


def test_io_correct_gate_in_is_placed_on_the_stub_slot_by_mip(key):
    client, code, confirmed_payload = confirmed()
    order = gate_order(code)
    job = job_of(order)
    stages = [confirmed_payload["stage"]]

    outcome = run(key, Mode.CORRECT)

    assert (outcome.job_code, outcome.kind, outcome.status) == (
        job.code,
        "SINGLE",
        HTTPStatus.OK,
    )
    assert outcome.body is not None
    assert outcome.body["rejected"] == []
    [accepted] = outcome.body["accepted"]
    slot = accepted["slot"]
    assert mip_slots(job) == [(order.container_id, slot, None)]
    stages.append(g2(client, code)["stage"])

    assert job.pk in cycle().applied

    payload = g2(client, code)
    stages.append(payload["stage"])
    assert stages == ["WAITING_OPTIMIZER", "WAITING_OPTIMIZER", "PLACED"]
    assert payload["source"] == "MIP"
    assert payload["slot"]["code"] == slot
    assert stored_target(order.pk) == (slot, "SUGGESTION")
    assert applied(job).get("fallback_reason") is None


def test_io_correct_vessel_batch_gives_every_row_a_distinct_mip_slot(key):
    plan, job, boxes = voyage_plan(3)

    outcome = run(key, Mode.CORRECT, ["VESSEL_BATCH"])

    assert (outcome.job_code, outcome.kind, outcome.status) == (
        job.code,
        "VESSEL_BATCH",
        HTTPStatus.OK,
    )
    assert outcome.body is not None
    assert outcome.body["rejected"] == []
    slots = [entry["slot"] for entry in outcome.body["accepted"]]
    assert [entry["container_number"] for entry in outcome.body["accepted"]] == [
        box.number for box in boxes
    ]
    assert len(set(slots)) == len(boxes)

    assert job.pk in cycle().applied

    assert plan_targets(plan) == [(slot, "SUGGESTION") for slot in slots]
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    assert not AuditEntry.objects.filter(
        action="OPTIMIZATION_JOB_FALLBACK",
        object_id=job.pk,
    ).exists()


def test_io_correct_reshuffle_chain_follows_the_stub_seq(key, dispatcher):
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)

    outcome = run(key, Mode.CORRECT, ["RESHUFFLE"])

    assert (outcome.job_code, outcome.kind, outcome.status) == (
        job.code,
        "RESHUFFLE",
        HTTPStatus.OK,
    )
    assert outcome.body is not None
    assert outcome.body["rejected"] == []
    accepted = outcome.body["accepted"]
    assert [(entry["container_number"], entry["seq"]) for entry in accepted] == [
        (top.number, 1),
        (middle.number, 2),
    ]
    targets = [entry["to_slot"] for entry in accepted]
    assert all(not target.startswith("F5-31-2-") for target in targets)
    assert TARGET not in targets
    assert mip_slots(job) == [
        (top.pk, targets[0], 1),
        (middle.pk, targets[1], 2),
    ]

    assert job.pk in cycle().applied

    assert chain_targets(order_id) == [
        (top.pk, targets[0], "SUGGESTION"),
        (middle.pk, targets[1], "SUGGESTION"),
    ]
    assert applied(job).get("fallback_reason") is None


# ---------------------------------------------------------------------------
# violate.
# ---------------------------------------------------------------------------


def test_io_violate_gate_in_is_rejected_hc_1_and_falls_back(key):
    occupy(2, "F1-1-1-1")
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)

    outcome = run(key, Mode.VIOLATE)

    assert outcome.status == HTTPStatus.OK
    assert outcome.body is not None
    assert outcome.body["accepted"] == []
    [rejected] = outcome.body["rejected"]
    assert rejected["slot"] == "F1-1-1-1"
    assert violation_codes(rejected) == ["HC-1"]
    assert mip_slots(job) == []

    assert job.pk in cycle().applied

    result = applied(job)
    assert result["fallback_reason"] == "MIP_REJECTED"
    assert result["hc_codes"] == ["HC-1"]
    payload = g2(client, code)
    assert (payload["stage"], payload["source"]) == ("PLACED", "FALLBACK")
    assert payload["slot"]["code"] != "F1-1-1-1"


def test_violate_vessel_batch_rejects_the_first_row_only(key):
    occupy(2, "F7-1-1-1", direction="IMPORT")
    plan, job, boxes = voyage_plan(2)

    outcome = run(key, Mode.VIOLATE, ["VESSEL_BATCH"])

    assert outcome.body is not None
    [rejected] = outcome.body["rejected"]
    assert (rejected["container_number"], violation_codes(rejected)) == (
        boxes[0].number,
        ["HC-1"],
    )
    [accepted] = outcome.body["accepted"]
    assert accepted["container_number"] == boxes[1].number

    assert job.pk in cycle().applied

    (first_target, first_source), second = plan_targets(plan)
    assert first_source == "FALLBACK"
    assert first_target != "F7-1-1-1"
    assert second == (accepted["slot"], "SUGGESTION")
    assert applied(job)["hc_codes"] == ["HC-1"]


def test_io_violate_reshuffle_floats_step_1_hc_2_and_falls_back(key, dispatcher):
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)

    outcome = run(key, Mode.VIOLATE, ["RESHUFFLE"])

    assert outcome.status == HTTPStatus.OK
    assert outcome.body is not None
    assert outcome.body["accepted"] == []
    first, second = outcome.body["rejected"]
    assert (first["seq"], violation_codes(first)) == (1, ["HC-2"])
    assert (second["seq"], second["note"]) == (2, "chain_rejected")
    assert mip_slots(job) == []

    assert job.pk in cycle().applied

    assert [source for _, _, source in chain_targets(order_id)] == [
        "FALLBACK",
        "FALLBACK",
    ]
    assert [container for container, _, _ in chain_targets(order_id)] == [
        top.pk,
        middle.pk,
    ]
    result = applied(job)
    assert result["fallback_reason"] == "MIP_REJECTED"
    assert result["hc_codes"] == ["HC-2"]


# ---------------------------------------------------------------------------
# late.
# ---------------------------------------------------------------------------


def test_io_late_result_is_409_stored_late_and_the_gate_falls_back(key):
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        # Không ngủ thật: đẩy hạn job (giờ CSDL) về quá khứ.
        slept.append(seconds)
        overdue(job)

    outcome = run(key, Mode.LATE, sleep=sleep)

    assert len(slept) == 1
    assert slept[0] > 1
    assert outcome.status == HTTPStatus.CONFLICT
    assert outcome.body is not None
    assert outcome.body["code"] == "JOB_EXPIRED"
    stored = row(job)
    assert (stored.status, stored.result_late) == ("EXPIRED", True)
    assert stored.result is not None
    assert mip_slots(job) == []

    assert job.pk in cycle().applied

    assert applied(job)["fallback_reason"] == "EXPIRED"
    payload = g2(client, code)
    assert (payload["stage"], payload["source"]) == ("PLACED", "FALLBACK")


# ---------------------------------------------------------------------------
# fail.
# ---------------------------------------------------------------------------


def test_io_fail_marks_the_job_failed_and_falls_back_on_the_next_cycle(key):
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)

    outcome = run(key, Mode.FAIL)

    assert (outcome.status, outcome.body) == (HTTPStatus.OK, {"status": "FAILED"})
    stored = row(job)
    assert (stored.status, stored.fail_reason) == ("FAILED", FAIL_REASON)
    assert g2(client, code)["stage"] == "FALLBACK"

    assert job.pk in cycle().applied

    assert applied(job)["fallback_reason"] == "FAILED"
    payload = g2(client, code)
    assert (payload["stage"], payload["source"]) == ("PLACED", "FALLBACK")


def test_fail_reshuffle_falls_back_on_the_next_cycle(key, dispatcher):
    order_id, job, _ = buried_transfer(dispatcher)

    outcome = run(key, Mode.FAIL, ["RESHUFFLE"])

    assert outcome.body == {"status": "FAILED"}
    assert job.pk in cycle().applied
    assert [source for _, _, source in chain_targets(order_id)] == [
        "FALLBACK",
        "FALLBACK",
    ]


# ---------------------------------------------------------------------------
# Tắt bộ tối ưu: không ai claim, job hết hạn, mọi luồng dùng dự phòng.
# ---------------------------------------------------------------------------


def test_io_off_gate_in_is_placed_by_fallback(key):
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    overdue(job)

    result = cycle()

    assert job.pk in result.expired
    assert job.pk in result.applied
    assert row(job).status == "EXPIRED"
    assert applied(job)["fallback_reason"] == "EXPIRED"
    payload = g2(client, code)
    assert (payload["stage"], payload["source"]) == ("PLACED", "FALLBACK")
    # Stub bật sau đó cũng không còn job nào để nhận.
    assert stub(key, Mode.CORRECT).run_once() is None


def test_io_off_vessel_plan_uses_the_fallback(key):
    plan, job, boxes = voyage_plan(3)
    overdue(job)

    result = cycle()

    assert job.pk in result.expired
    assert job.pk in result.applied
    targets = plan_targets(plan)
    assert [source for _, source in targets] == ["FALLBACK"] * len(boxes)
    assert len({target for target, _ in targets}) == len(boxes)
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


def test_io_off_reshuffle_builds_the_fallback_chain(key, dispatcher):
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)
    overdue(job)

    result = cycle()

    assert job.pk in result.expired
    assert job.pk in result.applied
    assert chain_targets(order_id) == [
        (top.pk, "F5-31-1-1", "FALLBACK"),
        (middle.pk, "F5-31-1-2", "FALLBACK"),
    ]
