"""Job, nguồn cuối cùng và lý do qua bộ tối ưu ở D5 (hàng đợi) và D3 (chi tiết kế
hoạch tàu) (story 7.3 phần B).

Dữ liệu dựng bằng đúng đường thật của phần A (mẫu
`optimization/tests/test_ext_jobs.py`): bộ tối ưu claim/nộp/báo lỗi qua
`/api/ext/v1/optimizer` bằng key `optimizer`, rồi áp dụng job bằng hàm của
`worker-realtime`. Đọc qua API nội bộ bằng Điều độ/Quản trị.

Phủ: `job_summaries` theo lô (cả RESHUFFLE `chain_rejected`), các ca của D5/D3: MIP đạt,
MIP bị loại kèm HC-1 và câu, muộn, báo lỗi kèm lý do, hết hạn, không đề xuất, job còn
mở, lệnh không qua bộ tối ưu (null); số câu SQL không tăng theo số lệnh.
"""

from __future__ import annotations

import json
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.db.models.functions import Now
from django.test import Client
from django.test.utils import CaptureQueriesContext

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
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
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.plans import succeed_job
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SuggestionSource
from mis.optimization.rules.outcome import CHAIN_REJECTED_CODE
from mis.optimization.rules.outcome import CHAIN_REJECTED_MESSAGE
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.containers.models import Container
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

EXT = "/api/ext/v1/optimizer"
QUEUE = "/api/work-orders/queue"
MIP_SLOT = "F2-5-1-1"
TARGET = "F6-12-3-1"
FAIL_REASON = "không giải được"


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 60
    settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 60
    settings.MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS = 120
    settings.MIS_EXT_RATE_LIMITS = {
        "optimizer": (10_000, 1),
        "ai": (10_000, 1),
        "unity": (10_000, 1),
    }


@pytest.fixture
def yard(db):
    create_default_blocks()


@pytest.fixture
def user() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def dispatcher(user) -> Actor:
    return user_actor(user)


@pytest.fixture
def admin(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def key(dispatcher) -> dict[str, str]:
    issued = identity_services.issue_api_key(dispatcher, "optimizer")
    return {"Authorization": f"Bearer {issued.key}"}


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def post(headers: dict[str, str], path: str, body: dict[str, Any]):
    return Client().post(
        f"{EXT}{path}",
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


def fail(headers: dict[str, str], claimed: dict[str, Any], reason: str = FAIL_REASON):
    return post(
        headers,
        f"/jobs/{claimed['job_code']}/fail",
        {"claim_token": claimed["claim_token"], "reason": reason},
    )


def ok(response) -> None:
    assert response.status_code == HTTPStatus.OK, response.content


def placement(box: Container, slot: str) -> dict[str, str]:
    return {"container_number": box.number, "slot": slot}


def overdue(job: OptimizationJob) -> None:
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


def gate_job(serial: int = 1) -> tuple[int, OptimizationJob, Container]:
    """Lệnh YARD_IN `PLANNING` của một lượt hạ hàng xuất kèm job `SINGLE` hiện hành."""
    box = create_container(container_number(serial), vgm_kg=20_000)
    order = operations_services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
    ).order
    job = operations_services.create_placement_job(order.id)
    return order.id, OptimizationJob.objects.get(pk=job.id), box


def queue_rows(admin: Client) -> dict[str, dict[str, Any]]:
    response = admin.get(QUEUE)
    assert response.status_code == HTTPStatus.OK, response.content
    return {item["code"]: item for item in response.json()["items"]}


def queue_info(admin: Client, order_id: int) -> dict[str, Any] | None:
    code = WorkOrder.objects.get(pk=order_id).code
    return queue_rows(admin)[code]["optimizer"]


def plan_detail(admin: Client, code: str) -> dict[str, Any]:
    response = admin.get(f"/api/vessel-plans/{code}")
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def info(  # noqa: PLR0913 (khối mong đợi, gọi bằng tên)
    job: OptimizationJob,
    *,
    status: str,
    source: str | None,
    reason: str,
    violations: list[dict[str, str]] | None = None,
    fail_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "job_code": job.code,
        "job_status": status,
        "final_source": source,
        "reason_kind": reason,
        "hc_violations": violations or [],
        "fail_reason": fail_reason,
    }


# ---------------------------------------------------------------------------
# D5: hàng đợi.
# ---------------------------------------------------------------------------


def test_d5_mip_accepted(yard, key, admin):
    order_id, job, box = gate_job()
    ok(submit(key, claim(key), placements=[placement(box, MIP_SLOT)]))
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="SUCCEEDED",
        source="MIP",
        reason="MIP_ACCEPTED",
    )


def test_d5_mip_rejected_shows_hc_1_and_its_sentence(yard, key, admin):
    order_id, job, box = gate_job()
    other = create_container(container_number(2), stage="IN_YARD")
    create_claim(other, MIP_SLOT)
    ok(submit(key, claim(key), placements=[placement(box, MIP_SLOT)]))
    operations_services.apply_job(job.pk, order_id)

    shown = queue_info(admin, order_id)

    assert shown is not None
    assert (shown["final_source"], shown["reason_kind"]) == ("FALLBACK", "MIP_REJECTED")
    [violation] = shown["hc_violations"]
    assert violation["code"] == "HC-1"
    assert violation["message"].startswith("Vi phạm HC-1")
    assert violation["message"] == OptimizationJob.objects.get(pk=job.pk).evaluation[
        "rejected"
    ][0]["hc_violations"][0]["message"]


def test_d5_late_result(yard, key, admin):
    order_id, job, box = gate_job()
    claimed = claim(key)
    overdue(job)
    assert submit(key, claimed, placements=[placement(box, MIP_SLOT)]).status_code == (
        HTTPStatus.CONFLICT
    )
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="EXPIRED",
        source="FALLBACK",
        reason="LATE",
    )


def test_d5_failed_with_its_reason(yard, key, admin):
    order_id, job, _ = gate_job()
    ok(fail(key, claim(key)))
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="FAILED",
        source="FALLBACK",
        reason="FAILED",
        fail_reason=FAIL_REASON,
    )


def test_d5_expired_without_a_result(yard, admin):
    order_id, job, _ = gate_job()
    overdue(job)
    optimization_services.expire_overdue_jobs()
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="EXPIRED",
        source="FALLBACK",
        reason="EXPIRED",
    )


def test_d5_no_proposal_for_the_container(yard, key, admin):
    order_id, job, _ = gate_job()
    ok(submit(key, claim(key), placements=[]))
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="SUCCEEDED",
        source="FALLBACK",
        reason="NO_MIP_RESULT",
    )


def test_d5_open_job_is_pending(yard, key, admin):
    order_id, job, _ = gate_job()
    claim(key)

    assert queue_info(admin, order_id) == info(
        job,
        status="CLAIMED",
        source=None,
        reason="PENDING",
    )


def test_d5_manual_order_has_no_optimizer_block(yard, dispatcher, admin):
    box = placed(5, "F1-3-1-1")
    order = create(dispatcher, box, TARGET).order

    assert queue_info(admin, order.id) is None


def _queries(admin: Client) -> int:
    with CaptureQueriesContext(connection) as captured:
        response = admin.get(QUEUE)
    assert response.status_code == HTTPStatus.OK
    return len(captured.captured_queries)


def test_d5_query_count_does_not_grow_with_optimized_orders(yard, key, admin):
    def optimized(serial: int) -> None:
        order_id, job, box = gate_job(serial)
        slot = f"F2-{serial}-1-1"
        ok(submit(key, claim(key), placements=[placement(box, slot)]))
        operations_services.apply_job(job.pk, order_id)

    optimized(1)
    small = _queries(admin)
    for serial in (2, 3, 4):
        optimized(serial)

    assert len(queue_rows(admin)) == 4  # noqa: PLR2004
    assert _queries(admin) == small


# ---------------------------------------------------------------------------
# RESHUFFLE: chuỗi bị loại.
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


def test_reshuffle_chain_rejected_reads_per_step_and_for_the_served_order(
    yard,
    key,
    dispatcher,
    admin,
):
    create_equipment("RTG-07", blocks=("F5",))
    order_id, job, (_bottom, middle, top) = buried_transfer(dispatcher)
    _other_order, other_job, _ = gate_job(9)
    claimed = claim(key, ["RESHUFFLE"])
    assert submit(
        key,
        claimed,
        moves=[
            move(1, top, "F5-31-2-3", "F5-40-1-1"),
            # Lơ lửng (HC-2): ô bên dưới trống.
            move(2, middle, "F5-31-2-2", "F5-40-3-2"),
        ],
    ).status_code == HTTPStatus.OK

    summaries = optimization_services.job_summaries([job.pk, other_job.pk, 0])

    assert set(summaries) == {job.pk, other_job.pk}
    summary = summaries[job.pk]
    assert summary.status is JobStatus.SUCCEEDED
    [chained] = summary.rejections[top.pk]
    assert (chained.code, chained.message) == (
        CHAIN_REJECTED_CODE,
        CHAIN_REJECTED_MESSAGE,
    )
    assert [violation.code for violation in summary.rejections[middle.pk]] == ["HC-2"]
    assert summaries[other_job.pk].rejections == {}

    operations_services.apply_job(job.pk, order_id)
    rows = queue_rows(admin)
    served = rows[WorkOrder.objects.get(pk=order_id).code]["optimizer"]
    assert served["reason_kind"] == "MIP_REJECTED"
    assert served["final_source"] == "FALLBACK"
    assert [violation["code"] for violation in served["hc_violations"]] == ["HC-2"]
    chain = {
        step.container_id: rows[step.code]["optimizer"]
        for step in WorkOrder.objects.filter(kind="RESHUFFLE", serves_id=order_id)
    }
    assert chain[top.pk]["hc_violations"] == [
        {"code": CHAIN_REJECTED_CODE, "message": CHAIN_REJECTED_MESSAGE},
    ]
    assert chain[middle.pk]["reason_kind"] == "MIP_REJECTED"


def test_job_summaries_is_two_queries_whatever_the_number_of_jobs(yard):
    jobs = [gate_job(serial)[1].pk for serial in (1, 2, 3)]

    with CaptureQueriesContext(connection) as captured:
        summaries = optimization_services.job_summaries(jobs)

    assert len(summaries) == 3  # noqa: PLR2004
    assert len(captured.captured_queries) == 2  # noqa: PLR2004
    with CaptureQueriesContext(connection) as captured:
        assert optimization_services.job_summaries([]) == {}
    assert captured.captured_queries == []


# ---------------------------------------------------------------------------
# D3: chi tiết kế hoạch tàu.
# ---------------------------------------------------------------------------


def two_box_plan(serials: tuple[int, int] = (1, 2)):
    voyage = create_vessel_visit("SONGHAU", f"26{serials[0]:02d}W")
    first, second = (discharge_box(serial, voyage) for serial in serials)
    plan = make_plan(voyage, [first, second])
    return plan, plan_job(plan), first, second


def test_d3_job_header_and_rows_accepted_and_rejected(yard, key, admin):
    plan, job, first, second = two_box_plan()
    assert submit(
        key,
        claim(key, ["VESSEL_BATCH"]),
        placements=[placement(first, "F7-5-1-1"), placement(second, "F7-5-1-1")],
    ).status_code == HTTPStatus.OK
    apply_plan(plan, OptimizationJob.objects.get(pk=job.pk))

    detail = plan_detail(admin, plan.code)

    header = detail["job"]
    assert header["code"] == job.code
    assert header["status"] == "SUCCEEDED"
    assert header["late"] is False
    assert header["fail_reason"] is None
    assert header["finished_at"] is not None
    first_order, second_order = plan_orders(plan)
    rows = {item["id"]: item["optimizer"] for item in detail["items"]}
    assert rows[first_order.pk] == info(
        job,
        status="SUCCEEDED",
        source="MIP",
        reason="MIP_ACCEPTED",
    )
    rejected = rows[second_order.pk]
    assert (rejected["final_source"], rejected["reason_kind"]) == (
        "FALLBACK",
        "MIP_REJECTED",
    )
    assert [violation["code"] for violation in rejected["hc_violations"]] == ["HC-1"]
    assert rejected["hc_violations"][0]["message"].startswith("Vi phạm HC-1")


def test_d3_late_result(yard, key, admin):
    plan, job, first, _second = two_box_plan()
    claimed = claim(key, ["VESSEL_BATCH"])
    overdue(job)
    assert submit(
        key,
        claimed,
        placements=[placement(first, "F7-5-1-1")],
    ).status_code == HTTPStatus.CONFLICT
    apply_plan(plan, OptimizationJob.objects.get(pk=job.pk))

    detail = plan_detail(admin, plan.code)

    assert detail["job"]["late"] is True
    assert detail["job"]["status"] == "EXPIRED"
    assert {item["optimizer"]["reason_kind"] for item in detail["items"]} == {"LATE"}


def test_d3_failed_with_its_reason(yard, key, admin):
    plan, job, _first, _second = two_box_plan()
    ok(fail(key, claim(key, ["VESSEL_BATCH"])))
    apply_plan(plan, OptimizationJob.objects.get(pk=job.pk))

    detail = plan_detail(admin, plan.code)

    assert detail["job"]["fail_reason"] == FAIL_REASON
    assert detail["job"]["status"] == "FAILED"
    for item in detail["items"]:
        assert item["optimizer"]["reason_kind"] == "FAILED"
        assert item["optimizer"]["fail_reason"] == FAIL_REASON


def test_d3_query_count_does_not_grow_with_rows(yard, key, admin):
    def queries(code: str) -> int:
        with CaptureQueriesContext(connection) as captured:
            plan_detail(admin, code)
        return len(captured.captured_queries)

    small, small_job, *_ = two_box_plan((1, 2))
    ok(submit(key, claim(key, ["VESSEL_BATCH"]), placements=[]))
    apply_plan(small, OptimizationJob.objects.get(pk=small_job.pk))
    voyage = create_vessel_visit("SONGHAU", "2699W")
    big = make_plan(voyage, [discharge_box(serial, voyage) for serial in range(3, 9)])
    big_job = plan_job(big)
    ok(submit(key, claim(key, ["VESSEL_BATCH"]), placements=[]))
    apply_plan(big, OptimizationJob.objects.get(pk=big_job.pk))

    assert queries(big.code) == queries(small.code)


# ---------------------------------------------------------------------------
# Bị loại lúc áp dụng, sửa tay sau khi tối ưu (lượt review).
# ---------------------------------------------------------------------------


def test_d5_single_rejected_at_apply_time(yard, key, admin):
    """Ô MIP đạt lúc nộp nhưng bị chiếm trước khi áp dụng: bị loại lúc áp dụng, không
    có mã HC."""
    order_id, job, box = gate_job()
    ok(submit(key, claim(key), placements=[placement(box, MIP_SLOT)]))
    create_claim(create_container(container_number(2), stage="IN_YARD"), MIP_SLOT)
    operations_services.apply_job(job.pk, order_id)

    assert queue_info(admin, order_id) == info(
        job,
        status="SUCCEEDED",
        source="FALLBACK",
        reason="MIP_REJECTED",
    )


def test_d3_rejected_at_apply_time(yard, admin):
    """Như `test_vessel_plan_apply.py::test_io_mip_slot_with_hc_violation_falls_back_for
    _that_row`: ô MIP lơ lửng (HC-2) chỉ bị loại lúc áp dụng."""
    voyage = create_vessel_visit("SONGHAU", "2650W")
    box = discharge_box(1, voyage)
    plan = make_plan(voyage, [box])
    job = succeed_job(plan, {box.pk: Slot.parse("F7-2-1-2")})
    apply_plan(plan, job)

    [row] = plan_detail(admin, plan.code)["items"]

    assert row["optimizer"] == info(
        job,
        status="SUCCEEDED",
        source="FALLBACK",
        reason="MIP_REJECTED",
    )


def test_d5_manual_retarget_after_optimizing_drops_the_job(yard, key, admin):
    """Sửa ô đích tay ở D5 xóa job hiện hành của lệnh (`_set_target`): không còn khối
    tối ưu, nên không có câu "đã dùng luật dự phòng" cạnh nguồn Thủ công."""
    order_id, job, box = gate_job()
    ok(submit(key, claim(key), placements=[placement(box, MIP_SLOT)]))
    operations_services.apply_job(job.pk, order_id)
    order = WorkOrder.objects.get(pk=order_id)

    operations_services.retarget_order(
        SYSTEM,
        order_id,
        "F6-2-1-1",
        order.version,
        "Đổi ô",
    )

    code = WorkOrder.objects.get(pk=order_id).code
    row = queue_rows(admin)[code]
    assert row["target_source"] == "MANUAL"
    assert row["optimizer"] is None


def test_d3_hand_edited_row_drops_the_job(yard, key, admin, dispatcher):
    plan, job, first, second = two_box_plan()
    ok(
        submit(
            key,
            claim(key, ["VESSEL_BATCH"]),
            placements=[placement(first, "F7-5-1-1"), placement(second, "F7-6-1-1")],
        ),
    )
    apply_plan(plan, OptimizationJob.objects.get(pk=job.pk))
    first_order, second_order = plan_orders(plan)

    operations_services.retarget_vessel_plan_item(
        dispatcher,
        plan.code,
        first_order.pk,
        target="F7-9-1-1",
        version=first_order.version,
        reason="Đổi ô",
    )

    rows = {item["id"]: item for item in plan_detail(admin, plan.code)["items"]}
    assert rows[first_order.pk]["target_source"] == "MANUAL"
    assert rows[first_order.pk]["optimizer"] is None
    assert rows[second_order.pk]["optimizer"]["reason_kind"] == "MIP_ACCEPTED"


def test_explain_manual_target_with_a_live_job_is_manual_override(yard, key):
    """Lệnh còn trỏ tới job mà ô đích nguồn MANUAL: `MANUAL_OVERRIDE`, không vi phạm."""
    order_id, job, box = gate_job()
    other = create_container(container_number(2), stage="IN_YARD")
    create_claim(other, MIP_SLOT)
    ok(submit(key, claim(key), placements=[placement(box, MIP_SLOT)]))
    operations_services.apply_job(job.pk, order_id)
    summary = optimization_services.job_summaries([job.pk])[job.pk]

    shown = optimization_services.explain(
        summary,
        order_id=order_id,
        container_id=box.pk,
        target_source=SuggestionSource.MANUAL,
    )

    assert shown.reason_kind.value == "MANUAL_OVERRIDE"
    assert shown.final_source is SuggestionSource.MANUAL
    assert shown.hc_violations == ()
