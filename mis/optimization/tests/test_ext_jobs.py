"""Giao thức job của bộ tối ưu qua `/api/ext/v1/optimizer` (story 7.3 phần A).

Gọi API thật qua `django.test.Client` bằng key `optimizer` (chuỗi middleware, xác thực,
phạm vi thật); áp dụng job bằng đúng hàm của `worker-realtime` (`operations`).

Phủ ma trận I/O của spec: không có job, claim, claim đồng thời, nộp đạt, nộp vi phạm,
cộng dồn, chuỗi RESHUFFLE đạt và vi phạm, sai token, nộp lại, khác payload, muộn (cả sau
khi quét), báo lỗi đúng hạn và muộn, sai cấu trúc, sai phạm vi, nhật ký tác nhân
API_KEY, đánh giá bỏ qua giữ chỗ cũ (kế hoạch thay thế).
"""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connections
from django.db.models.functions import Now
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity import services as identity_services
from mis.identity.tests.factories import UserFactory
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.optimization import realtime
from mis.optimization import services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import SubjectKind
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

BASE = "/api/ext/v1/optimizer"
MIP_SLOT = "F2-5-1-1"
FALLBACK_SLOT = "F1-1-1-1"
TARGET = "F6-12-3-1"
API = Actor(kind=ActorKind.API_KEY, id=1, label="optimizer")


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 60
    settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 60
    # Không vướng giới hạn tần suất khi một test gọi nhiều lần.
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture
def yard(db):
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def dispatcher() -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def key(dispatcher) -> dict[str, str]:
    issued = identity_services.issue_api_key(dispatcher, "optimizer")
    return {"Authorization": f"Bearer {issued.key}"}


@pytest.fixture
def rtg():
    return create_equipment("RTG-07", blocks=("F5",))


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def post(headers: dict[str, str], path: str, body: dict[str, Any] | None = None):
    if body is None:
        # Không body (như `curl -X POST`), không phải multipart rỗng của Client.post.
        return Client().generic("POST", f"{BASE}{path}", b"", headers=headers)
    return Client().post(
        f"{BASE}{path}",
        data=json.dumps(body),
        content_type="application/json",
        headers=headers,
    )


def claim(headers: dict[str, str], types: list[str] | None = None) -> dict[str, Any]:
    response = post(headers, "/jobs/claim", {} if types is None else {"types": types})
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def submit(headers: dict[str, str], claimed: dict[str, Any], **body: Any):
    return post(
        headers,
        f"/jobs/{claimed['job_code']}/result",
        {"claim_token": claimed["claim_token"], **body},
    )


def fail(headers: dict[str, str], claimed: dict[str, Any], reason: str = "Vô nghiệm"):
    return post(
        headers,
        f"/jobs/{claimed['job_code']}/fail",
        {"claim_token": claimed["claim_token"], "reason": reason},
    )


def refused(response, status: HTTPStatus, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.content
    payload = response.json()
    assert payload["code"] == code, payload
    return payload


def ok(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def gate_job(serial: int = 1, **values: Any) -> tuple[int, OptimizationJob, Container]:
    """Lệnh YARD_IN `PLANNING` cho một lượt hạ hàng xuất kèm job `SINGLE` hiện hành."""
    box = create_container(container_number(serial), **{"vgm_kg": 20_000, **values})
    order = operations_services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
    ).order
    job = operations_services.create_placement_job(order.id)
    return order.id, OptimizationJob.objects.get(pk=job.id), box


def occupy(serial: int, code: str) -> Container:
    other = create_container(container_number(serial), stage="IN_YARD")
    create_claim(other, code)
    return other


def overdue(job: OptimizationJob) -> None:
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


def row(job: OptimizationJob) -> OptimizationJob:
    return OptimizationJob.objects.get(pk=job.pk)


def mip_rows(job: OptimizationJob) -> list[PlacementSuggestion]:
    return list(
        PlacementSuggestion.objects.filter(job_id=job.pk, source="MIP").order_by("pk"),
    )


def placement(box: Container, slot: str) -> dict[str, str]:
    return {"container_number": box.number, "slot": slot}


def stored_target(order_id: int) -> tuple[str | None, str | None]:
    target = view(order_id).target
    stored = WorkOrder.objects.get(pk=order_id)
    return (None if target is None else target.code, stored.target_source)


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


# ---------------------------------------------------------------------------
# Claim.
# ---------------------------------------------------------------------------


def test_io_claim_without_a_job_is_204(yard, key):
    for response in (post(key, "/jobs/claim"), post(key, "/jobs/claim", {})):
        assert response.status_code == HTTPStatus.NO_CONTENT
        assert response.content == b""


def test_io_claim_returns_the_stored_payload_and_claims_the_job(yard, key):
    _, job, box = gate_job()

    claimed = claim(key)

    assert set(claimed) == {
        "job_code",
        "kind",
        "deadline_at",
        "claim_token",
        "snapshot",
        "request",
    }
    assert claimed["job_code"] == job.code
    assert claimed["kind"] == "SINGLE"
    assert claimed["snapshot"] == job.payload["snapshot"]
    assert claimed["request"] == job.payload["request"]
    assert claimed["request"]["place"][0]["container_number"] == box.number
    stored = row(job)
    assert stored.status == "CLAIMED"
    assert str(stored.claim_token) == claimed["claim_token"]
    assert stored.lease_until == stored.deadline_at
    # `context` là dữ liệu nội bộ, không trả ra.
    assert stored.context["container_ids"] == {box.number: box.pk}
    assert "context" not in json.dumps(claimed)
    # Job đã nhận không được nhận lại.
    assert post(key, "/jobs/claim").status_code == HTTPStatus.NO_CONTENT


def test_claim_filters_by_type_and_takes_the_oldest_first(yard, key):
    _, first, _ = gate_job(1)
    _, second, _ = gate_job(2)

    assert post(key, "/jobs/claim", {"types": ["RESHUFFLE"]}).status_code == (
        HTTPStatus.NO_CONTENT
    )
    assert claim(key, ["SINGLE", "RESHUFFLE"])["job_code"] == first.code
    assert claim(key, [])["job_code"] == second.code


def test_claim_rejects_an_unknown_type(yard, key):
    refused(
        post(key, "/jobs/claim", {"types": ["MAGIC"]}),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )


def test_an_overdue_new_job_is_not_claimed(yard, key):
    _, job, _ = gate_job()
    overdue(job)

    assert post(key, "/jobs/claim").status_code == HTTPStatus.NO_CONTENT
    assert row(job).status == "NEW"


def test_io_unity_key_cannot_claim(yard, dispatcher):
    unity = identity_services.issue_api_key(dispatcher, "unity").key

    refused(
        post({"Authorization": f"Bearer {unity}"}, "/jobs/claim"),
        HTTPStatus.FORBIDDEN,
        "PERMISSION_DENIED",
    )


def test_ping_moved_to_the_optimizer_router(yard, key):
    payload = ok(Client().get(f"{BASE}/ping", headers=key))

    assert payload["scope"] == "optimizer"


@pytest.mark.django_db(transaction=True)
def test_io_a_claim_holding_the_only_job_makes_the_other_get_nothing():
    create_default_blocks()
    _, job, _ = gate_job()
    got: list[str | None] = []
    holding = threading.Event()
    release = threading.Event()

    @entrypoint
    def claim_and_hold() -> None:
        claimed = services.claim_next_job_core(API)
        got.append(None if claimed is None else claimed.code)
        holding.set()
        release.wait(timeout=10)

    def worker() -> None:
        try:
            claim_and_hold()
        finally:
            connections.close_all()

    thread = threading.Thread(target=worker)
    thread.start()
    assert holding.wait(timeout=10)
    started = time.monotonic()
    other = services.claim_next_job(API)
    elapsed = time.monotonic() - started
    release.set()
    thread.join(timeout=10)

    assert got == [job.code]
    # Dòng đang bị khóa thì bỏ qua (SKIP LOCKED), không chờ.
    assert other is None
    assert elapsed < 2  # noqa: PLR2004
    assert row(job).status == "CLAIMED"


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_claims_never_take_the_same_job():
    create_default_blocks()
    codes = {gate_job(serial)[1].code for serial in (1, 2)}
    barrier = threading.Barrier(2)
    taken: list[str | None] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            claimed = services.claim_next_job(API)
            taken.append(None if claimed is None else claimed.code)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert len(taken) == 2  # noqa: PLR2004
    assert None not in taken
    assert set(taken) == codes


# ---------------------------------------------------------------------------
# Nộp kết quả SINGLE / VESSEL_BATCH.
# ---------------------------------------------------------------------------


def test_io_single_in_time_writes_a_mip_suggestion_and_the_applier_places_it(yard, key):
    order_id, job, box = gate_job()
    claimed = claim(key)

    payload = ok(submit(key, claimed, placements=[placement(box, "f2-5-1-1")]))

    assert payload == {
        "status": "SUCCEEDED",
        "accepted": [{"container_number": box.number, "slot": MIP_SLOT}],
        "rejected": [],
    }
    stored = row(job)
    assert stored.status == "SUCCEEDED"
    assert stored.finished_at is not None
    assert stored.result == {"placements": [placement(box, MIP_SLOT)]}
    assert len(stored.result_digest) == 64  # noqa: PLR2004
    assert stored.result_late is False
    assert stored.evaluation == {"accepted": payload["accepted"], "rejected": []}
    [mip] = mip_rows(job)
    assert (mip.container_id, mip.seq) == (box.pk, None)

    result = operations_services.apply_job(job.pk, order_id)

    assert result.outcome is operations_services.ApplyOutcome.PLACED
    assert result.fallback_reason is None
    assert stored_target(order_id) == (MIP_SLOT, "SUGGESTION")
    assert "hc_codes" not in row(job).apply_result


def test_io_violating_placement_is_rejected_and_the_applier_falls_back(yard, key):
    order_id, job, box = gate_job()
    occupy(2, MIP_SLOT)
    claimed = claim(key)

    payload = ok(submit(key, claimed, placements=[placement(box, MIP_SLOT)]))

    assert payload["status"] == "SUCCEEDED"
    assert payload["accepted"] == []
    [rejected] = payload["rejected"]
    assert rejected["container_number"] == box.number
    assert rejected["slot"] == MIP_SLOT
    assert [violation["code"] for violation in rejected["hc_violations"]] == ["HC-1"]
    assert rejected["hc_violations"][0]["message"].startswith("Vi phạm HC-1")
    assert mip_rows(job) == []

    result = operations_services.apply_job(job.pk, order_id)

    assert result.outcome is operations_services.ApplyOutcome.PLACED
    assert result.fallback_reason is operations_services.FallbackReason.MIP_REJECTED
    assert stored_target(order_id) == (FALLBACK_SLOT, "FALLBACK")
    applied = row(job).apply_result
    assert applied["fallback_reason"] == "MIP_REJECTED"
    assert applied["hc_codes"] == ["HC-1"]


# Đủ 8 ràng buộc cứng trên kết quả bộ tối ưu nộp (chuẩn bị story 7.5). Nhân HC có test
# riêng (`yard/tests/test_hc.py`); ở đây kiểm rằng đường API áp cả 8 luật: mỗi luật có
# đề xuất sai, và đề xuất sát ranh giới nhưng đúng. Mỗi dòng: container, ô đề xuất, bãi
# có sẵn (ô → thuộc tính container), bố cục sửa trước khi tạo job.
GP = {"kind": "GP", "vgm_kg": 20_000}
RF = {"kind": "RF", "vgm_kg": 20_000}
DG3 = {"kind": "DG", "imdg_class": "3", "vgm_kg": 20_000}
DG8 = {"kind": "DG", "imdg_class": "8", "vgm_kg": 20_000}
TWO_TIERS = {"F2": {"tier_limit": 2}}
ONE_PLUG = {"H11": {"reefer_plugs": 1}}

HC_BAD = {
    "HC-1": (GP, "F2-5-1-1", {"F2-5-1-1": GP}, {}),
    "HC-2": (GP, "F2-5-1-2", {}, {}),
    "HC-3": (GP, "F2-5-1-3", {"F2-5-1-1": GP, "F2-5-1-2": GP}, TWO_TIERS),
    "HC-4": (GP, "F7-5-1-1", {}, {}),
    "HC-5 sai khu": (RF, "F2-5-1-1", {}, {}),
    "HC-5 hết ổ cắm": (RF, "H11-5-1-1", {"H11-1-1-1": RF}, ONE_PLUG),
    "HC-6": (DG3, "F2-5-1-1", {}, {}),
    "HC-7 cạnh nhau": (DG3, "F10-5-1-1", {"F10-5-2-1": DG8}, {}),
    "HC-7 chồng lên": (DG3, "F10-5-1-2", {"F10-5-1-1": DG8}, {}),
    "HC-8": (GP | {"vgm_kg": 30_481}, "F2-5-1-1", {}, {}),
}
# Không ô nào nhận được container này: luật dự phòng cũng không xếp được.
HC_NO_FALLBACK = {"HC-5 hết ổ cắm", "HC-8"}

HC_GOOD = {
    "HC-1 ô bên cạnh": (GP, "F2-5-2-1", {"F2-5-1-1": GP}, {}),
    "HC-2 có container đỡ": (GP, "F2-5-1-2", {"F2-5-1-1": GP}, {}),
    "HC-3 đúng giới hạn": (GP, "F2-5-1-2", {"F2-5-1-1": GP}, TWO_TIERS),
    "HC-4 đúng khu": (GP | {"direction": "IMPORT"}, "F7-5-1-1", {}, {}),
    "HC-5 ổ cắm cuối": (RF, "H11-5-1-1", {}, ONE_PLUG),
    "HC-6 đúng khu": (DG3, "F10-5-1-1", {}, {}),
    "HC-7 cùng lớp": (DG3, "F10-5-1-1", {"F10-5-2-1": DG3}, {}),
    "HC-7 chéo": (DG3, "F10-5-1-1", {"F10-6-2-1": DG8}, {}),
    "HC-8 đúng mức": (GP | {"vgm_kg": 30_480}, "F2-5-1-1", {}, {}),
}


def hc_case(case) -> tuple[int, OptimizationJob, Container, str]:
    values, slot, occupied, layouts = case
    for code, changes in layouts.items():
        Block.objects.filter(code=code).update(**changes)
    for serial, (code, other) in enumerate(occupied.items(), start=2):
        neighbor = create_container(container_number(serial), stage="IN_YARD", **other)
        create_claim(neighbor, code)
    return *gate_job(**values), slot


@pytest.mark.parametrize("name", HC_BAD)
def test_every_hard_constraint_rejects_a_bad_proposal(yard, key, name):
    order_id, job, box, slot = hc_case(HC_BAD[name])

    payload = ok(submit(key, claim(key), placements=[placement(box, slot)]))

    code = name.split(" ", maxsplit=1)[0]
    assert payload["accepted"] == []
    [rejected] = payload["rejected"]
    assert [violation["code"] for violation in rejected["hc_violations"]] == [code]
    assert mip_rows(job) == []

    result = operations_services.apply_job(job.pk, order_id)

    assert row(job).apply_result["hc_codes"] == [code]
    target, source = stored_target(order_id)
    assert target != slot
    if name in HC_NO_FALLBACK:
        assert result.outcome is operations_services.ApplyOutcome.NO_FEASIBLE_SLOT
        assert target is None
    else:
        assert result.outcome is operations_services.ApplyOutcome.PLACED
        assert source == "FALLBACK"


@pytest.mark.parametrize("name", HC_GOOD)
def test_a_proposal_at_the_edge_of_a_hard_constraint_is_used(yard, key, name):
    order_id, job, box, slot = hc_case(HC_GOOD[name])

    payload = ok(submit(key, claim(key), placements=[placement(box, slot)]))

    assert payload["rejected"] == []
    assert payload["accepted"] == [{"container_number": box.number, "slot": slot}]

    operations_services.apply_job(job.pk, order_id)

    assert stored_target(order_id) == (slot, "SUGGESTION")


def test_container_without_a_proposal_falls_back_with_no_mip_result(yard, key):
    order_id, job, _ = gate_job()

    ok(submit(key, claim(key), placements=[]))
    result = operations_services.apply_job(job.pk, order_id)

    assert result.fallback_reason is operations_services.FallbackReason.NO_MIP_RESULT
    assert "hc_codes" not in row(job).apply_result


def test_io_vessel_batch_is_evaluated_cumulatively(yard, key):
    voyage = create_vessel_visit("SONGHAU", "2611W")
    first, second = (discharge_box(serial, voyage) for serial in (1, 2))
    plan = make_plan(voyage, [first, second])
    job = plan_job(plan)
    claimed = claim(key, ["VESSEL_BATCH"])
    assert claimed["job_code"] == job.code

    payload = ok(
        submit(
            key,
            claimed,
            placements=[placement(first, "F7-5-1-1"), placement(second, "F7-5-1-1")],
        ),
    )

    assert payload["accepted"] == [
        {"container_number": first.number, "slot": "F7-5-1-1"},
    ]
    [rejected] = payload["rejected"]
    assert rejected["container_number"] == second.number
    assert [violation["code"] for violation in rejected["hc_violations"]] == ["HC-1"]
    assert [mip.container_id for mip in mip_rows(job)] == [first.pk]

    result = apply_plan(plan, row(job))

    assert result is not None
    assert result.hc_codes == ("HC-1",)
    first_order, second_order = plan_orders(plan)
    assert stored_target(first_order.pk) == ("F7-5-1-1", "SUGGESTION")
    target, source = stored_target(second_order.pk)
    assert source == "FALLBACK"
    assert target != "F7-5-1-1"
    assert row(job).apply_result["hc_codes"] == ["HC-1"]
    [fallback] = AuditEntry.objects.filter(
        action="OPTIMIZATION_JOB_FALLBACK",
        object_id=job.pk,
    )
    assert fallback.after["reason"] == "MIP_REJECTED"


def test_io_evaluation_skips_the_reservations_of_the_replaced_plan(yard, key):
    """Kế hoạch thay thế: job bỏ claim `RESERVED` của lệnh cũ chưa bắt đầu
    (`exclude_holder_order_ids`), nên đề xuất vào ô đó không vướng HC-1."""
    holder = create_container(container_number(9), direction="IMPORT")
    create_claim(holder, "F7-5-1-1", kind="RESERVED", holder_order_id=4242)
    box = create_container(container_number(1), direction="IMPORT", vgm_kg=20_000)
    excluded = run(
        lambda: services.create_job_core(
            JobKind.VESSEL_BATCH,
            SubjectKind.VESSEL_PLAN,
            1,
            [box.pk],
            exclude_holder_order_ids=[4242],
        ),
    )
    plain = services.create_job(
        JobKind.VESSEL_BATCH,
        SubjectKind.VESSEL_PLAN,
        2,
        [box.pk],
    )
    stored = OptimizationJob.objects.get(pk=excluded.id)
    assert stored.context["exclude_holder_order_ids"] == [4242]

    first = claim(key)
    second = claim(key)
    assert [first["job_code"], second["job_code"]] == [excluded.code, plain.code]
    accepted = ok(submit(key, first, placements=[placement(box, "F7-5-1-1")]))
    rejected = ok(submit(key, second, placements=[placement(box, "F7-5-1-1")]))

    assert accepted["rejected"] == []
    assert [entry["slot"] for entry in accepted["accepted"]] == ["F7-5-1-1"]
    assert accepted["accepted"] != rejected["accepted"]
    assert rejected["rejected"][0]["hc_violations"][0]["code"] == "HC-1"
    # Bỏ claim giả của test trước khi kiểm bất biến claim/lệnh.
    SlotClaim.objects.filter(holder_order_id=4242).delete()


# ---------------------------------------------------------------------------
# RESHUFFLE.
# ---------------------------------------------------------------------------


def buried_transfer(dispatcher: Actor) -> tuple[int, OptimizationJob, list[Container]]:
    """Lệnh dời container ở đáy chồng F5-31-2 (cao 3) sang `TARGET`, đã phát hành: ở
    lại `PLANNING`, bị chặn `BURIED`, có job `RESHUFFLE`."""
    boxes = [placed(310 + tier, f"F5-31-2-{tier}") for tier in (1, 2, 3)]
    order = create(dispatcher, boxes[0], TARGET).order
    outcome = operations_services.release_order(dispatcher, order.id, order.version)
    assert outcome.released is False
    job_id = WorkOrder.objects.get(pk=order.id).current_job_id
    return order.id, OptimizationJob.objects.get(pk=job_id), boxes


def move(seq: int, box: Container, source: str, target: str) -> dict[str, Any]:
    return {
        "seq": seq,
        "container_number": box.number,
        "from_slot": source,
        "to_slot": target,
    }


def chain_targets(order_id: int) -> list[tuple[int, str, str]]:
    return [
        (step.container_id, *stored_target(step.pk))
        for step in WorkOrder.objects.filter(kind="RESHUFFLE", serves_id=order_id)
        .order_by("pk")
    ]


def test_io_reshuffle_chain_follows_seq(yard, key, dispatcher, rtg):
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)
    assert job.context["avoid_slots"] == [TARGET]
    claimed = claim(key, ["RESHUFFLE"])
    moves = [
        # Gửi khác thứ tự: MIS đánh giá theo seq.
        move(2, middle, "F5-31-2-2", "F5-35-1-2"),
        move(1, top, "F5-31-2-3", "F5-35-1-1"),
    ]

    payload = ok(submit(key, claimed, moves=moves))

    assert payload == {
        "status": "SUCCEEDED",
        "accepted": [
            {"container_number": top.number, "to_slot": "F5-35-1-1", "seq": 1},
            {"container_number": middle.number, "to_slot": "F5-35-1-2", "seq": 2},
        ],
        "rejected": [],
    }
    assert [(mip.container_id, mip.seq) for mip in mip_rows(job)] == [
        (top.pk, 1),
        (middle.pk, 2),
    ]

    result = operations_services.apply_job(job.pk, order_id)

    assert result.outcome is operations_services.ApplyOutcome.CHAIN_CREATED
    assert result.source.value == "MIP"
    assert chain_targets(order_id) == [
        (top.pk, "F5-35-1-1", "SUGGESTION"),
        (middle.pk, "F5-35-1-2", "SUGGESTION"),
    ]


def test_io_reshuffle_with_one_violating_step_rejects_the_whole_chain(
    yard,
    key,
    dispatcher,
    rtg,
):
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)
    claimed = claim(key, ["RESHUFFLE"])

    payload = ok(
        submit(
            key,
            claimed,
            moves=[
                move(1, top, "F5-31-2-3", "F5-35-1-1"),
                # Lơ lửng (HC-2): ô bên dưới trống.
                move(2, middle, "F5-31-2-2", "F5-35-3-2"),
            ],
        ),
    )

    assert payload["accepted"] == []
    first, second = payload["rejected"]
    assert first == {
        "container_number": top.number,
        "to_slot": "F5-35-1-1",
        "seq": 1,
        "hc_violations": [],
        "note": "chain_rejected",
    }
    assert second["seq"] == 2  # noqa: PLR2004
    assert [violation["code"] for violation in second["hc_violations"]] == ["HC-2"]
    assert "note" not in second
    assert mip_rows(job) == []

    result = operations_services.apply_job(job.pk, order_id)

    assert result.outcome is operations_services.ApplyOutcome.CHAIN_CREATED
    assert result.fallback_reason is operations_services.FallbackReason.MIP_REJECTED
    assert chain_targets(order_id) == [
        (top.pk, "F5-31-1-1", "FALLBACK"),
        (middle.pk, "F5-31-1-2", "FALLBACK"),
    ]
    assert row(job).apply_result["hc_codes"] == ["HC-2"]


@pytest.mark.parametrize(
    ("moves", "code"),
    [
        # Ô nguồn không phải vị trí hiện tại của container.
        (
            [("top", "F5-31-2-2", "F5-35-1-1"), ("middle", "F5-31-2-3", "F5-35-1-2")],
            "MOVE_SOURCE_MISMATCH",
        ),
        # Đặt lại lên chồng của container cần lấy.
        (
            [("top", "F5-31-2-3", "F5-35-1-1"), ("middle", "F5-31-2-2", "F5-31-2-4")],
            "MOVE_INTO_RETRIEVE_STACK",
        ),
        # Ô đích của lệnh được phục vụ.
        (
            [("top", "F5-31-2-3", TARGET), ("middle", "F5-31-2-2", "F5-35-1-1")],
            "MOVE_INTO_SERVED_TARGET",
        ),
    ],
    ids=["nguon-sai", "chong-can-lay", "o-dich-lenh"],
)
def test_reshuffle_chain_rules_outside_the_hc_kernel(  # noqa: PLR0913
    yard,
    key,
    dispatcher,
    moves,
    code,
):
    _order_id, _job, (_bottom, middle, top) = buried_transfer(dispatcher)
    boxes = {"top": top, "middle": middle}
    claimed = claim(key, ["RESHUFFLE"])

    payload = ok(
        submit(
            key,
            claimed,
            moves=[
                move(seq, boxes[name], source, target)
                for seq, (name, source, target) in enumerate(moves, start=1)
            ],
        ),
    )

    assert payload["accepted"] == []
    codes = [
        violation["code"]
        for entry in payload["rejected"]
        for violation in entry["hc_violations"]
    ]
    assert codes == [code]


def test_io_reshuffle_without_moves_is_422_and_the_job_stays_claimed(
    yard,
    key,
    dispatcher,
):
    _order_id, job, (_bottom, _middle, top) = buried_transfer(dispatcher)
    claimed = claim(key, ["RESHUFFLE"])

    payload = refused(
        submit(key, claimed, placements=[placement(top, "F5-35-1-1")]),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )

    assert set(payload["fields"]) == {"placements", "moves"}
    assert row(job).status == "CLAIMED"
    assert row(job).result is None


def test_reshuffle_chain_missing_a_container_above_is_422(yard, key, dispatcher):
    _order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)
    claimed = claim(key, ["RESHUFFLE"])

    payload = refused(
        submit(key, claimed, moves=[move(1, top, "F5-31-2-3", "F5-35-1-1")]),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )

    assert payload["fields"] == {
        "moves": [f"Chuỗi phải dời đủ mọi container phía trên: thiếu {middle.number}."],
    }
    assert row(job).status == "CLAIMED"
    assert row(job).result is None


def test_reshuffle_whose_retrieve_container_left_the_yard_is_rejected(
    yard,
    key,
    dispatcher,
):
    _order_id, job, (bottom, middle, top) = buried_transfer(dispatcher)
    claimed = claim(key, ["RESHUFFLE"])
    SlotClaim.objects.filter(container_id=bottom.pk, kind="OCCUPIED").delete()

    payload = ok(
        submit(
            key,
            claimed,
            moves=[
                move(1, top, "F5-31-2-3", "F5-35-1-1"),
                move(2, middle, "F5-31-2-2", "F5-35-1-2"),
            ],
        ),
    )

    assert payload["accepted"] == []
    assert [
        [violation["code"] for violation in entry["hc_violations"]]
        for entry in payload["rejected"]
    ] == [["RETRIEVE_NOT_IN_YARD"], ["RETRIEVE_NOT_IN_YARD"]]
    assert mip_rows(job) == []


# ---------------------------------------------------------------------------
# Token, nộp lại, khác payload, sai cấu trúc.
# ---------------------------------------------------------------------------


def test_io_wrong_token_is_refused(yard, key):
    _, job, box = gate_job()
    claimed = claim(key)
    wrong = {**claimed, "claim_token": "3f1d7a52-0c5e-4f36-8d0c-6a1fbb2e0f4a"}

    refused(
        submit(key, wrong, placements=[placement(box, MIP_SLOT)]),
        HTTPStatus.CONFLICT,
        "JOB_TOKEN_INVALID",
    )
    refused(fail(key, wrong), HTTPStatus.CONFLICT, "JOB_TOKEN_INVALID")
    refused(
        submit(key, {**claimed, "claim_token": "khong-phai-uuid"}, placements=[]),
        HTTPStatus.CONFLICT,
        "JOB_TOKEN_INVALID",
    )
    # Token sai thắng muộn.
    overdue(job)
    refused(fail(key, wrong), HTTPStatus.CONFLICT, "JOB_TOKEN_INVALID")
    assert row(job).status == "CLAIMED"


def test_io_resubmitting_the_same_body_replays_and_another_body_is_a_mismatch(
    yard,
    key,
):
    _, job, box = gate_job()
    occupy(2, "F2-6-1-1")
    claimed = claim(key)
    body = {"placements": [placement(box, "F2-6-1-1")]}
    first = ok(submit(key, claimed, **body))

    again = ok(
        submit(
            key,
            claimed,
            placements=[{"container_number": box.number.lower(), "slot": " f2-6-1-1"}],
        ),
    )

    assert again == first
    refused(
        submit(key, claimed, placements=[placement(box, MIP_SLOT)]),
        HTTPStatus.CONFLICT,
        "JOB_PAYLOAD_MISMATCH",
    )
    refused(fail(key, claimed), HTTPStatus.CONFLICT, "JOB_PAYLOAD_MISMATCH")
    assert AuditEntry.objects.filter(action="OPTIMIZATION_JOB_RESULT").count() == 1
    assert row(job).evaluation == {
        "accepted": first["accepted"],
        "rejected": first["rejected"],
    }


@pytest.mark.parametrize(
    ("body", "field"),
    [
        (
            {"placements": [{"container_number": "MSCU1234565", "slot": MIP_SLOT}]},
            "placements[0].container_number",
        ),
        ({"placements": [{"container_number": "BOX", "slot": "F2-5"}]}, None),
        ({}, "placements"),
    ],
    ids=["container-la", "o-sai-dang", "thieu-placements"],
)
def test_io_bad_structure_is_422_and_the_job_stays_claimed(yard, key, body, field):
    _, job, box = gate_job()
    claimed = claim(key)
    if field is None:
        body = {"placements": [{"container_number": box.number, "slot": "F2-5"}]}
        field = "placements[0].slot"

    payload = refused(
        submit(key, claimed, **body),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )

    assert field in payload["fields"], payload
    assert row(job).status == "CLAIMED"
    assert row(job).result is None
    # Nộp lại đúng cấu trúc thì được.
    assert ok(submit(key, claimed, placements=[placement(box, MIP_SLOT)]))[
        "accepted"
    ]


def test_a_422_stores_nothing_and_the_same_token_can_submit_again(yard, key):
    _, job, box = gate_job()
    claimed = claim(key)

    refused(
        submit(key, claimed, placements=[placement(box, "F2-5")]),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )

    stored = row(job)
    assert (stored.status, stored.result, stored.result_digest, stored.evaluation) == (
        "CLAIMED",
        None,
        None,
        None,
    )
    assert stored.finished_at is None
    assert mip_rows(job) == []
    assert not AuditEntry.objects.filter(action="OPTIMIZATION_JOB_RESULT").exists()

    payload = ok(submit(key, claimed, placements=[placement(box, MIP_SLOT)]))

    assert payload["status"] == "SUCCEEDED"
    assert [entry["slot"] for entry in payload["accepted"]] == [MIP_SLOT]
    assert len(mip_rows(job)) == 1


@pytest.mark.parametrize(
    "body",
    [b"{khong-phai-json", b"[]", b'"chuoi"'],
    ids=["json-hong", "mang", "chuoi"],
)
def test_claim_with_a_malformed_body_is_422_on_the_body(yard, key, body):
    gate_job()

    response = Client().generic(
        "POST",
        f"{BASE}/jobs/claim",
        body,
        content_type="application/json",
        headers=key,
    )

    payload = refused(response, HTTPStatus.UNPROCESSABLE_ENTITY, "VALIDATION_ERROR")
    assert payload["fields"] == {"body": ["JSON không hợp lệ, cần một object."]}


def test_duplicate_and_out_of_block_proposals_are_422(yard, key):
    _, _job, box = gate_job()
    claimed = claim(key)

    payload = refused(
        submit(
            key,
            claimed,
            placements=[placement(box, MIP_SLOT), placement(box, "F2-99-1-1")],
        ),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )

    assert set(payload["fields"]) == {
        "placements[1].container_number",
        "placements[1].slot",
    }


def test_unknown_job_is_404(yard, key):
    refused(
        post(
            key,
            "/jobs/J-999999/result",
            {"claim_token": "3f1d7a52-0c5e-4f36-8d0c-6a1fbb2e0f4a", "placements": []},
        ),
        HTTPStatus.NOT_FOUND,
        "NOT_FOUND",
    )


# ---------------------------------------------------------------------------
# Muộn.
# ---------------------------------------------------------------------------


def test_io_late_result_is_stored_and_is_409(yard, key):
    order_id, job, box = gate_job()
    claimed = claim(key)
    overdue(job)

    refused(
        submit(key, claimed, placements=[placement(box, MIP_SLOT)]),
        HTTPStatus.CONFLICT,
        "JOB_EXPIRED",
    )

    stored = row(job)
    assert stored.status == "EXPIRED"
    assert stored.result_late is True
    assert stored.result == {"placements": [placement(box, MIP_SLOT)]}
    assert stored.evaluation is None
    assert stored.finished_at is not None
    assert mip_rows(job) == []
    # Nộp lại cùng body: vẫn 409 JOB_EXPIRED; khác body: JOB_PAYLOAD_MISMATCH.
    refused(
        submit(key, claimed, placements=[placement(box, MIP_SLOT)]),
        HTTPStatus.CONFLICT,
        "JOB_EXPIRED",
    )
    refused(
        submit(key, claimed, placements=[]),
        HTTPStatus.CONFLICT,
        "JOB_PAYLOAD_MISMATCH",
    )
    # Luồng dự phòng không đổi.
    result = operations_services.apply_job(job.pk, order_id)
    assert result.fallback_reason is operations_services.FallbackReason.EXPIRED
    [entry] = AuditEntry.objects.filter(action="OPTIMIZATION_JOB_RESULT")
    assert entry.after == {
        "status": "EXPIRED",
        "late": True,
    }


def test_late_result_after_the_sweep_is_stored_too(yard, key):
    _, job, box = gate_job()
    claimed = claim(key)
    overdue(job)
    [swept] = services.expire_overdue_jobs()
    assert swept.id == job.pk
    finished = row(job).finished_at
    assert finished is not None

    refused(
        submit(key, claimed, placements=[placement(box, MIP_SLOT)]),
        HTTPStatus.CONFLICT,
        "JOB_EXPIRED",
    )

    stored = row(job)
    assert (stored.status, stored.result_late) == ("EXPIRED", True)
    assert stored.result is not None
    assert stored.finished_at == finished
    [entry] = AuditEntry.objects.filter(action="OPTIMIZATION_JOB_RESULT")
    assert entry.before == {"status": "EXPIRED"}


# ---------------------------------------------------------------------------
# Báo lỗi.
# ---------------------------------------------------------------------------


def test_io_fail_in_time_falls_back_on_the_next_worker_cycle(yard, key):
    order_id, job, _ = gate_job()
    claimed = claim(key)

    assert ok(fail(key, claimed, " Mô hình vô nghiệm ")) == {"status": "FAILED"}

    stored = row(job)
    assert (stored.status, stored.fail_reason) == ("FAILED", "Mô hình vô nghiệm")
    assert stored.finished_at is not None
    assert stored.result_late is False
    # Gửi lại cùng lý do: như cũ; khác lý do hay nộp kết quả: JOB_PAYLOAD_MISMATCH.
    assert ok(fail(key, claimed, "Mô hình vô nghiệm")) == {"status": "FAILED"}
    refused(fail(key, claimed, "Khác"), HTTPStatus.CONFLICT, "JOB_PAYLOAD_MISMATCH")
    refused(
        submit(key, claimed, placements=[]),
        HTTPStatus.CONFLICT,
        "JOB_PAYLOAD_MISMATCH",
    )

    cycle = realtime.Loop("worker-realtime", "worker-realtime@test:1:abc").cycle()

    assert job.pk in cycle.applied
    assert row(job).apply_result["fallback_reason"] == "FAILED"
    assert stored_target(order_id) == (FALLBACK_SLOT, "FALLBACK")
    [entry] = AuditEntry.objects.filter(action="OPTIMIZATION_JOB_FAIL")
    assert entry.reason == "Mô hình vô nghiệm"
    assert entry.after == {"status": "FAILED", "late": False}


def test_io_late_fail_is_stored_and_is_409(yard, key):
    _, job, _ = gate_job()
    claimed = claim(key)
    overdue(job)

    refused(fail(key, claimed), HTTPStatus.CONFLICT, "JOB_EXPIRED")

    stored = row(job)
    assert (stored.status, stored.fail_reason, stored.result_late) == (
        "EXPIRED",
        "Vô nghiệm",
        True,
    )
    assert stored.finished_at is not None


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_fail_needs_a_reason(yard, key, reason):
    _, job, _ = gate_job()
    claimed = claim(key)

    payload = refused(
        fail(key, claimed, reason),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
    )
    assert "reason" in payload["fields"], payload
    assert row(job).status == "CLAIMED"


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_fail_core_rejects_a_blank_or_long_reason_on_the_reason_field(yard, reason):
    _, job, _ = gate_job()
    token = services.claim_job(job.pk).claim_token

    with pytest.raises(DomainError) as caught:
        run(lambda: services.fail_job_core(API, job.code, token, reason))

    assert caught.value.code is ErrorCode.VALIDATION_ERROR
    assert caught.value.fields == {"reason": [services.FAIL_REASON_INVALID]}
    assert row(job).status == "CLAIMED"


# ---------------------------------------------------------------------------
# Nhật ký, thời điểm kết thúc.
# ---------------------------------------------------------------------------


def test_io_result_audit_has_the_api_key_actor(yard, key):
    _, job, box = gate_job()
    claimed = claim(key)
    key_id = identity_services.list_api_keys()[0].id

    ok(submit(key, claimed, placements=[placement(box, MIP_SLOT)]))

    [entry] = AuditEntry.objects.filter(action="OPTIMIZATION_JOB_RESULT")
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "API_KEY",
        key_id,
        "optimizer",
    )
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "OptimizationJob",
        job.pk,
        job.code,
    )
    assert entry.before == {"status": "CLAIMED"}
    assert entry.after == {
        "status": "SUCCEEDED",
        "late": False,
        "accepted": 1,
        "rejected": 0,
    }


def test_every_terminal_transition_sets_finished_at(yard):
    _, swept, _ = gate_job(1)
    overdue(OptimizationJob(pk=swept.pk))
    services.expire_overdue_jobs()
    _, by_id, _ = gate_job(2)
    token = services.claim_job(by_id.pk).claim_token
    services.submit_result_by_id(by_id.pk, token)

    for job in (swept, by_id):
        assert row(job).finished_at is not None


def test_suggestions_without_seq_still_read(yard):
    """Suggestion cũ (không có `seq`) vẫn đọc được và `seq` là None."""
    box = create_container(container_number(1))
    _, job, _ = gate_job(2)
    suggestion = services.record_suggestion(
        box.pk,
        Slot.parse(MIP_SLOT),
        "MIP",
        job_id=job.pk,
    )

    assert suggestion.seq is None
    assert services.find_suggestion(job.pk, box.pk, "MIP").seq is None
