"""Vòng `worker-realtime` (story 5.2 phần B, `mis/optimization/realtime.py`), bảng điều
phối theo `subject_kind` và lệnh `manage.py worker_realtime`.

Phủ: một vòng `--once` làm đủ bốn việc (đánh dấu `EXPIRED`, ghi gợi ý tính sẵn, áp dụng,
heartbeat có trên `/api/health`); bước lỗi hay job lỗi không chặn bước sau và vòng sau;
mỗi tiến trình chỉ tính sẵn mỗi job một lần; heartbeat theo nhịp; bước quét lỗi; setting
không dương; SIGTERM; không nhận BackgroundTask.

Ca dùng bảng điều phối thật dùng `operations.services.apply_job` (chủ thể `ORDER`, đăng
ký ở `operations/apps.py`). Ca kiểm cơ chế của vòng thay bảng điều phối bằng `Applier`
giả (`fake_registry`).
"""

from __future__ import annotations

import logging
import os
import signal
from datetime import timedelta
from http import HTTPStatus
from io import StringIO
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError
from django.core.management import call_command
from django.db import connection
from django.db.models.functions import Now

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.models import BackgroundTask
from mis.common.models import WorkerHeartbeat
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.identity.tests.factories import UserFactory
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.optimization import realtime
from mis.optimization import services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import SubjectKind
from mis.optimization.rules.job import SuggestionSource

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

ORDER = SubjectKind.ORDER
LOGGER = "mis.optimization.realtime"


@pytest.fixture
def blocks(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    return create_default_blocks()


def _overdue(job_id: int) -> None:
    OptimizationJob.objects.filter(pk=job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


def _far_deadline(job_id: int) -> None:
    OptimizationJob.objects.filter(pk=job_id).update(
        deadline_at=Now() + timedelta(minutes=10),
    )


def _job(job_id: int) -> OptimizationJob:
    return OptimizationJob.objects.get(pk=job_id)


def yard_in_with_job(serial: int, **values: object) -> tuple[int, int]:
    """Lệnh YARD_IN `PLANNING` chưa có ô đích và job đặt chỗ của nó: (lệnh, job)."""
    box = create_container(container_number(serial), **{"vgm_kg": 20_000, **values})
    order = operations_services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
    ).order
    job = operations_services.create_placement_job(order.id)
    return order.id, job.id


# ---------------------------------------------------------------------------
# Bảng điều phối.
# ---------------------------------------------------------------------------


def test_operations_registers_the_order_applier():
    applier = realtime.applier_for(ORDER)

    assert applier is not None
    assert applier.apply is operations_services.apply_job
    assert applier.give_up is operations_services.give_up_job
    assert applier.containers is operations_services.placement_containers
    assert realtime.registered_kinds() == (
        SubjectKind.GATE_ORDER,
        ORDER,
        SubjectKind.VESSEL_PLAN,
    )


def test_operations_registers_the_vessel_plan_applier():
    """Story 6.2 phần A: job `VESSEL_BATCH` của kế hoạch tàu áp dụng qua
    `operations.services.apply_vessel_plan_job`."""
    applier = realtime.applier_for(SubjectKind.VESSEL_PLAN)

    assert applier is not None
    assert applier.apply is operations_services.apply_vessel_plan_job
    assert applier.give_up is operations_services.give_up_vessel_plan_job
    assert applier.containers is operations_services.vessel_plan_containers


def test_gate_registers_the_gate_order_applier_through_operations():
    """Story 5.4 phần A: `gate.apps.ready()` gọi
    `operations.register_gate_order_applier(complete_gate_in, give_up_gate_in)`."""
    applier = realtime.applier_for(SubjectKind.GATE_ORDER)

    assert applier is not None
    assert applier.apply is gate_services.complete_gate_in
    assert applier.give_up is gate_services.give_up_gate_in
    assert applier.containers is operations_services.placement_containers
    # Gọi lại (Django có thể gọi `ready()` hai lần) thì bỏ qua.
    operations_services.register_gate_order_applier(
        gate_services.complete_gate_in,
        gate_services.give_up_gate_in,
    )
    assert realtime.applier_for(SubjectKind.GATE_ORDER) == applier


def test_registering_another_applier_for_a_subject_kind_is_refused():
    applier = realtime.Applier(
        containers=lambda _: [],
        apply=lambda *_: None,
        give_up=lambda *_: None,
    )

    with pytest.raises(ValueError, match="ORDER"):
        realtime.register(ORDER, applier)
    assert realtime.applier_for(ORDER) is not applier


def test_registering_the_same_applier_again_is_accepted():
    """`AppConfig.ready()` chạy lần nữa đăng ký lại đúng cách cũ: không lỗi."""
    existing = realtime.applier_for(ORDER)
    same = realtime.Applier(
        containers=operations_services.placement_containers,
        apply=operations_services.apply_job,
        give_up=operations_services.give_up_job,
    )

    realtime.register(ORDER, same)

    assert realtime.applier_for(ORDER) is existing


@pytest.fixture
def fake_registry(monkeypatch):
    """Bảng điều phối chỉ có `ORDER` với `Applier` giả: `containers` trả container ghi
    trong `subjects`, `apply` ghi lời gọi vào `calls` rồi chạy `on_apply` (nếu có);
    `give_up` ghi lời gọi vào `gave_up` rồi trả kết quả của `on_give_up` (nếu có), không
    thì `_fake_give_up` (đánh dấu job `APPLY_FAILED`)."""

    class Fake:
        def __init__(self) -> None:
            self.subjects: dict[int, list[int]] = {}
            self.calls: list[tuple[int, int]] = []
            self.on_apply = None
            self.gave_up: list[tuple[int, int]] = []
            self.on_give_up = None

        def containers(self, subject_id: int) -> list[int]:
            return self.subjects.get(subject_id, [])

        def apply(self, job_id: int, subject_id: int) -> None:
            self.calls.append((job_id, subject_id))
            if self.on_apply is not None:
                self.on_apply(job_id, subject_id)

        def give_up(self, job_id: int, subject_id: int) -> object:
            self.gave_up.append((job_id, subject_id))
            if self.on_give_up is not None:
                return self.on_give_up(job_id, subject_id)
            return _fake_give_up(job_id, subject_id)

    fake = Fake()
    monkeypatch.setattr(realtime, "_APPLIERS", {})
    realtime.register(
        ORDER,
        realtime.Applier(
            containers=fake.containers,
            apply=fake.apply,
            give_up=fake.give_up,
        ),
    )
    return fake


@entrypoint
def _fake_give_up(job_id: int, subject_id: int) -> object:
    """Bỏ cuộc giả (chủ thể không có thật): khóa job, đã áp dụng thì None, không thì
    đánh dấu `APPLY_FAILED`."""
    if services.lock_for_apply(job_id) is None:
        return None
    services.mark_applied(job_id, {"outcome": "APPLY_FAILED", "order_id": subject_id})
    return SimpleNamespace(outcome="APPLY_FAILED")


def _finished_job(container_id: int, subject_id: int) -> int:
    job = services.create_job(JobKind.SINGLE, ORDER, subject_id, [container_id])
    _overdue(job.id)
    services.expire_overdue_jobs()
    return job.id


def _loop() -> realtime.Loop:
    return realtime.Loop("worker-realtime", "worker-realtime@test:1:abc")


# ---------------------------------------------------------------------------
# Một vòng đủ bốn việc (tiêu chí nghiệm thu 1), qua lệnh `--once` và bảng thật.
# ---------------------------------------------------------------------------


def test_command_once_runs_one_cycle_with_all_four_steps(blocks, client: Client):
    overdue_order, overdue_job = yard_in_with_job(1)
    _overdue(overdue_job)
    new_order, new_job = yard_in_with_job(2)
    _far_deadline(new_job)
    done_order, done_job = yard_in_with_job(3)
    services.fail_job_by_id(done_job, services.claim_job(done_job).claim_token)
    out = StringIO()

    call_command("worker_realtime", "--once", stdout=out)

    # 1. Job quá hạn thành EXPIRED (rồi được áp dụng ở bước 3-4).
    assert _job(overdue_job).status == "EXPIRED"
    # 2. Job mới có gợi ý dự phòng tính sẵn, chưa áp dụng; lệnh chưa đổi.
    new = _job(new_job)
    assert new.status == "NEW"
    assert new.applied_at is None
    assert PlacementSuggestion.objects.filter(job=new_job, source="FALLBACK").exists()
    assert WorkOrder.objects.get(pk=new_order).status == "PLANNING"
    # 3-4. Job quá hạn và job đã xong được áp dụng: lệnh phát hành theo dự phòng.
    for order_id, job_id, reason in (
        (overdue_order, overdue_job, "EXPIRED"),
        (done_order, done_job, "FAILED"),
    ):
        job = _job(job_id)
        assert job.applied_at is not None
        assert job.apply_result["outcome"] == "PLACED"
        assert job.apply_result["fallback_reason"] == reason
        order = WorkOrder.objects.get(pk=order_id)
        assert order.status == "RELEASED"
        assert order.target_source == "FALLBACK"
    assert (
        AuditEntry.objects.filter(
            action="OPTIMIZATION_JOB_FALLBACK",
            actor_kind="SYSTEM",
        ).count()
        == 2  # noqa: PLR2004
    )
    # 5. Heartbeat `worker-realtime`, có trên /api/health.
    heartbeat = WorkerHeartbeat.objects.get(name="worker-realtime")
    assert heartbeat.instance.startswith("worker-realtime@")
    response = client.get("/api/health")
    entries = {entry["name"]: entry for entry in response.json()["workers"]}
    assert entries["worker-realtime"]["stale"] is False
    assert "chạy một vòng" in out.getvalue()
    assert "đã chạy 1 vòng, áp dụng 2 job" in out.getvalue()


def test_reshuffle_job_is_leased_and_applied_without_error(blocks):
    """Story 5.6: job `RESHUFFLE` của lệnh bị đè không được tính sẵn dự phòng
    (`jobs_needing_fallback` chỉ cho `SINGLE`); hết hạn thì vòng nhận và áp dụng nó
    qua bảng điều phối thật: chuỗi lệnh `RESHUFFLE` được tạo."""
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    bottom = placed(1, "F5-31-2-1")
    placed(2, "F5-31-2-2")
    order = create(actor, bottom, "F6-12-3-1").order
    assert not operations_services.release_order(
        actor,
        order.id,
        order.version,
    ).released
    job_id = WorkOrder.objects.get(pk=order.id).current_job_id
    assert _job(job_id).kind == "RESHUFFLE"
    _far_deadline(job_id)

    call_command("worker_realtime", "--once", stdout=StringIO())

    assert not PlacementSuggestion.objects.filter(job=job_id).exists()
    assert _job(job_id).applied_at is None

    _overdue(job_id)
    out = StringIO()
    call_command("worker_realtime", "--once", stdout=out)

    job = _job(job_id)
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "CHAIN_CREATED"
    assert job.apply_result["fallback_reason"] == "EXPIRED"
    assert WorkOrder.objects.filter(kind="RESHUFFLE", serves_id=order.id).count() == 1
    assert WorkOrder.objects.get(pk=order.id).status == "RELEASED"
    assert "áp dụng 1 job" in out.getvalue()


def test_health_is_ok_once_both_workers_beat(blocks, client: Client):
    call_command("worker_tasks", "--once", stdout=StringIO())
    call_command("worker_realtime", "--once", stdout=StringIO())

    response = client.get("/api/health")

    assert response.status_code == HTTPStatus.OK
    assert [entry["name"] for entry in response.json()["workers"]] == [
        "worker-tasks",
        "worker-realtime",
    ]


def test_worker_realtime_never_claims_background_tasks(blocks):
    task = BackgroundTask.objects.create(kind="TEST_KHONG_CO", payload={})

    call_command("worker_realtime", "--once", stdout=StringIO())

    task.refresh_from_db()
    assert task.status == "QUEUED"
    assert task.worker_id == ""


# ---------------------------------------------------------------------------
# Lỗi không làm chết vòng (tiêu chí nghiệm thu 3).
# ---------------------------------------------------------------------------


def test_a_failing_step_does_not_stop_later_steps_or_the_next_cycle(
    blocks,
    fake_registry,
    monkeypatch,
    caplog,
):
    box = create_container(container_number(4))
    job_id = _finished_job(box.pk, 41)

    def broken() -> list:
        msg = "CSDL tạm mất kết nối"
        raise RuntimeError(msg)

    monkeypatch.setattr(services, "expire_overdue_jobs", broken)
    loop = _loop()

    with caplog.at_level(logging.ERROR, logger=LOGGER):
        first = loop.cycle()
        second = loop.cycle()

    assert first.step_errors == 1
    assert first.applied == [job_id]
    assert first.beat is True
    assert fake_registry.calls == [(job_id, 41)]
    # Vòng sau vẫn chạy (job đang giữ quyền áp dụng nên không áp dụng lại).
    assert second.step_errors == 1
    assert second.applied == []
    assert "đánh dấu job quá hạn" in caplog.text
    assert "CSDL tạm mất kết nối" in caplog.text


@pytest.mark.django_db(transaction=True)
def test_a_step_that_kills_the_db_session_does_not_break_later_steps(
    fake_registry,
    monkeypatch,
):
    """Bước lỗi làm hỏng phiên CSDL (kết nối bị đóng dưới chân Django): vòng bỏ kết
    nối đó, các bước sau mở kết nối mới (cần transaction thật: trong atomic của test,
    vòng giữ kết nối)."""

    def kill_session() -> list:
        connection.ensure_connection()
        connection.connection.close()
        msg = "phiên CSDL bị ngắt"
        raise RuntimeError(msg)

    monkeypatch.setattr(services, "expire_overdue_jobs", kill_session)

    cycle = _loop().cycle()

    assert cycle.step_errors == 1
    assert cycle.beat is True
    assert WorkerHeartbeat.objects.filter(name="worker-realtime").exists()


def test_a_failing_job_is_logged_and_retried_after_its_lease(
    blocks,
    fake_registry,
    caplog,
):
    box = create_container(container_number(5))
    failing = _finished_job(box.pk, 51)
    working = _finished_job(box.pk, 52)

    def apply(job_id: int, subject_id: int) -> None:
        if job_id == failing:
            msg = "áp dụng hỏng"
            raise RuntimeError(msg)

    fake_registry.on_apply = apply
    loop = _loop()

    with caplog.at_level(logging.ERROR, logger=LOGGER):
        first = loop.cycle()

    assert first.failed == [failing]
    assert first.applied == [working]
    assert first.step_errors == 0
    assert _job(failing).applied_at is None
    assert _job(failing).code in caplog.text
    # Còn quyền áp dụng: vòng sau không thử lại.
    assert loop.cycle().failed == []
    # Hết hạn quyền áp dụng: thử lại.
    OptimizationJob.objects.filter(pk__in=[failing, working]).update(
        apply_lease_until=Now() - timedelta(seconds=1),
    )
    retried = loop.cycle()
    assert retried.failed == [failing]
    assert {call[0] for call in fake_registry.calls} == {failing, working}


def _lease_runs_out(*job_ids: int) -> None:
    OptimizationJob.objects.filter(pk__in=job_ids).update(
        apply_lease_until=Now() - timedelta(seconds=1),
    )


def test_a_job_failing_max_attempts_times_is_given_up(
    blocks,
    fake_registry,
    settings,
    caplog,
):
    """Retro Epic 5 A4 (tiêu chí nghiệm thu 1): applier luôn lỗi, N = 3. Lần 1-2 chỉ
    lỗi; lần 3 lỗi thì bỏ cuộc: job có `applied_at`, `outcome = APPLY_FAILED`, vòng sau
    không nhận lại."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 3
    box = create_container(container_number(15))
    job_id = _finished_job(box.pk, 151)

    def broken(job_id: int, subject_id: int) -> None:
        msg = "áp dụng hỏng"
        raise RuntimeError(msg)

    fake_registry.on_apply = broken
    loop = _loop()

    for attempt in (1, 2):
        cycle = loop.cycle()
        assert cycle.failed == [job_id]
        assert cycle.gave_up == []
        assert _job(job_id).applied_at is None
        assert _job(job_id).apply_attempts == attempt
        _lease_runs_out(job_id)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        third = loop.cycle()

    assert third.failed == [job_id]
    assert third.gave_up == [job_id]
    row = _job(job_id)
    assert row.applied_at is not None
    assert row.apply_attempts == 3  # noqa: PLR2004
    assert row.apply_result == {"outcome": "APPLY_FAILED", "order_id": 151}
    assert row.apply_lease_until is None
    assert "APPLY_FAILED" in caplog.text
    assert row.code in caplog.text
    _lease_runs_out(job_id)
    after = loop.cycle()
    assert after.failed == []
    assert after.gave_up == []
    assert len(fake_registry.calls) == 3  # noqa: PLR2004


def test_a_failing_give_up_is_retried_without_applying_again(
    blocks,
    fake_registry,
    settings,
    caplog,
):
    """Bỏ cuộc cũng lỗi: rollback, ghi log; vòng sau (attempts > N) chỉ chạy bỏ cuộc,
    không gọi `apply` nữa."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 1
    box = create_container(container_number(16))
    job_id = _finished_job(box.pk, 161)

    def broken(job_id: int, subject_id: int) -> None:
        msg = "hỏng"
        raise RuntimeError(msg)

    fake_registry.on_apply = broken
    fake_registry.on_give_up = broken
    loop = _loop()

    with caplog.at_level(logging.ERROR, logger=LOGGER):
        first = loop.cycle()

    assert first.failed == [job_id]
    assert first.gave_up == []
    assert first.step_errors == 0
    assert "bỏ cuộc với job" in caplog.text
    assert _job(job_id).applied_at is None
    fake_registry.on_give_up = None
    _lease_runs_out(job_id)
    second = loop.cycle()

    assert second.failed == []
    assert second.applied == []
    assert second.gave_up == [job_id]
    assert fake_registry.calls == [(job_id, 161)]
    assert fake_registry.gave_up == [(job_id, 161), (job_id, 161)]
    row = _job(job_id)
    assert row.apply_result["outcome"] == "APPLY_FAILED"
    assert row.apply_attempts == 2  # noqa: PLR2004


def test_a_give_up_failing_forever_ends_in_abandoning_the_job(
    blocks,
    fake_registry,
    settings,
    caplog,
):
    """Retro Epic 5 A4 (mục hoãn): `apply` và `give_up` luôn lỗi, N = 2, R =
    `GIVE_UP_RETRIES`. Lần 1 chỉ `apply` lỗi; lần 2 `apply` lỗi rồi `give_up` lỗi; lần
    3 … N+R-1 chỉ `give_up`; lần N+R bỏ hẳn: `APPLY_ABANDONED`, log ERROR, vòng sau
    không nhận lại."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 2
    retries = realtime.GIVE_UP_RETRIES
    box = create_container(container_number(19))
    job_id = _finished_job(box.pk, 191)

    def broken(job_id: int, subject_id: int) -> None:
        msg = "hỏng"
        raise RuntimeError(msg)

    fake_registry.on_apply = broken
    fake_registry.on_give_up = broken
    loop = _loop()

    for attempt in range(1, 2 + retries):
        cycle = loop.cycle()
        assert cycle.abandoned == []
        assert cycle.gave_up == []
        assert cycle.step_errors == 0
        assert _job(job_id).applied_at is None
        assert _job(job_id).apply_attempts == attempt
        _lease_runs_out(job_id)
    assert len(fake_registry.gave_up) == retries
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        last = loop.cycle()

    assert last.abandoned == [job_id]
    assert last.gave_up == []
    assert last.failed == []
    assert last.step_errors == 0
    assert fake_registry.calls == [(job_id, 191), (job_id, 191)]
    assert len(fake_registry.gave_up) == retries
    row = _job(job_id)
    assert row.applied_at is not None
    assert row.apply_result == {"outcome": "APPLY_ABANDONED"}
    assert row.apply_lease_until is None
    assert row.apply_attempts == 2 + retries
    assert "APPLY_ABANDONED" in caplog.text
    assert row.code in caplog.text
    assert any(
        record.levelno == logging.ERROR and "bỏ hẳn" in record.getMessage()
        for record in caplog.records
    )
    _lease_runs_out(job_id)
    after = loop.cycle()
    assert after.abandoned == []
    assert after.failed == []
    assert len(fake_registry.gave_up) == retries
    assert _job(job_id).apply_attempts == 2 + retries


def _lease_until_abandon(
    loop: realtime.Loop,
    fake_registry,
    job_id: int,
    max_attempts: int,
) -> None:
    """`apply` và `give_up` luôn lỗi: chạy các vòng 1 … N+R-1 (job chưa áp dụng), mỗi
    vòng xong thì cho hết quyền áp dụng; vòng kế tiếp là lần nhận bỏ hẳn."""

    def broken(job_id: int, subject_id: int) -> None:
        msg = "hỏng"
        raise RuntimeError(msg)

    fake_registry.on_apply = broken
    fake_registry.on_give_up = broken
    for _ in range(max_attempts + realtime.GIVE_UP_RETRIES - 1):
        loop.cycle()
        _lease_runs_out(job_id)
    assert _job(job_id).applied_at is None


def test_a_failing_abandon_is_retried_on_the_next_lease(
    blocks,
    fake_registry,
    settings,
    caplog,
    monkeypatch,
):
    """Bước bỏ hẳn cũng lỗi: ghi log, vòng không lỗi, job chưa áp dụng; lần nhận sau
    (hết quyền áp dụng) bỏ hẳn lại và lần này xong."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 1
    box = create_container(container_number(21))
    job_id = _finished_job(box.pk, 211)
    loop = _loop()
    _lease_until_abandon(loop, fake_registry, job_id, 1)

    def raising(job_id: int) -> bool:
        msg = "bỏ hẳn hỏng"
        raise RuntimeError(msg)

    with monkeypatch.context() as patch:
        patch.setattr(services, "abandon_apply", raising)
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            failed = loop.cycle()

    assert failed.step_errors == 0
    assert failed.abandoned == []
    assert "bỏ hẳn job" in caplog.text
    assert "lỗi, thử lại" in caplog.text
    assert _job(job_id).applied_at is None
    gave_up = len(fake_registry.gave_up)
    _lease_runs_out(job_id)
    retried = loop.cycle()

    assert retried.abandoned == [job_id]
    assert retried.step_errors == 0
    assert len(fake_registry.gave_up) == gave_up
    assert _job(job_id).apply_result == {"outcome": "APPLY_ABANDONED"}


def test_an_abandon_that_finds_the_job_applied_is_not_counted(
    blocks,
    fake_registry,
    settings,
    caplog,
    monkeypatch,
):
    """`abandon_apply` trả False (job đã áp dụng ở nơi khác): không vào
    `cycle.abandoned`, không log ERROR "đã bỏ hẳn"."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 1
    box = create_container(container_number(22))
    job_id = _finished_job(box.pk, 221)
    loop = _loop()
    _lease_until_abandon(loop, fake_registry, job_id, 1)
    monkeypatch.setattr(services, "abandon_apply", lambda job_id: False)
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=LOGGER):
        cycle = loop.cycle()

    assert cycle.abandoned == []
    assert cycle.step_errors == 0
    assert "không bỏ hẳn" in caplog.text
    assert not any(
        record.levelno == logging.ERROR and "đã bỏ hẳn" in record.getMessage()
        for record in caplog.records
    )


def test_abandoning_an_already_applied_job_writes_nothing(blocks):
    """Job đã áp dụng ở nơi khác lúc bỏ hẳn: không ghi gì, trả False."""
    box = create_container(container_number(20))
    job_id = _finished_job(box.pk, 201)
    OptimizationJob.objects.filter(pk=job_id).update(
        applied_at=Now(),
        apply_result={"outcome": "PLACED"},
        apply_attempts=4,
        apply_lease_until=Now() + timedelta(seconds=30),
    )
    before = _job(job_id)

    assert services.abandon_apply(job_id) is False

    row = _job(job_id)
    assert row.applied_at == before.applied_at
    assert row.apply_result == {"outcome": "PLACED"}
    assert row.apply_attempts == 4  # noqa: PLR2004
    assert row.apply_lease_until == before.apply_lease_until
    assert row.apply_lease_until is not None


@pytest.mark.parametrize("outcome", [None, "SUPERSEDED_JOB"])
def test_a_give_up_that_gives_nothing_up_is_not_counted(
    blocks,
    fake_registry,
    settings,
    caplog,
    outcome,
):
    """`give_up` trả None (job đã áp dụng ở nơi khác) hay `SUPERSEDED_JOB`: log info,
    không log ERROR "đã bỏ cuộc", không vào `cycle.gave_up`."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 1
    box = create_container(container_number(18))
    job_id = _finished_job(box.pk, 181)

    def broken(job_id: int, subject_id: int) -> None:
        msg = "hỏng"
        raise RuntimeError(msg)

    fake_registry.on_apply = broken
    fake_registry.on_give_up = lambda *_: (
        None if outcome is None else SimpleNamespace(outcome=outcome)
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        cycle = _loop().cycle()

    assert cycle.failed == [job_id]
    assert cycle.gave_up == []
    assert fake_registry.gave_up == [(job_id, 181)]
    assert "không bỏ cuộc" in caplog.text
    assert "đã bỏ cuộc" not in caplog.text


def test_a_job_succeeding_before_max_attempts_is_not_given_up(
    blocks,
    fake_registry,
    settings,
):
    """Lỗi lần 1, thành công lần 2 (N = 3): áp dụng như cũ, `apply_attempts` = 2."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 3
    box = create_container(container_number(17))
    job_id = _finished_job(box.pk, 171)
    attempts: list[int] = []

    def flaky(job_id: int, subject_id: int) -> None:
        attempts.append(job_id)
        if len(attempts) == 1:
            msg = "lỗi tạm"
            raise RuntimeError(msg)

    fake_registry.on_apply = flaky
    loop = _loop()

    assert loop.cycle().failed == [job_id]
    _lease_runs_out(job_id)
    second = loop.cycle()

    assert second.applied == [job_id]
    assert second.gave_up == []
    assert fake_registry.gave_up == []
    assert _job(job_id).apply_attempts == 2  # noqa: PLR2004


def test_a_failing_precompute_is_logged_and_the_cycle_goes_on(
    blocks,
    fake_registry,
    caplog,
):
    open_job = services.create_job(
        JobKind.SINGLE,
        ORDER,
        61,
        [create_container(container_number(6)).pk],
    )
    _far_deadline(open_job.id)
    fake_registry.subjects[61] = [999_999]
    box = create_container(container_number(7))
    finished = _finished_job(box.pk, 62)

    with caplog.at_level(logging.ERROR, logger=LOGGER):
        cycle = _loop().cycle()

    assert cycle.precomputed == []
    assert cycle.applied == [finished]
    assert open_job.code in caplog.text


# ---------------------------------------------------------------------------
# Tính sẵn gợi ý dự phòng.
# ---------------------------------------------------------------------------


def test_precompute_writes_a_fallback_suggestion_for_each_open_job(
    blocks,
    fake_registry,
):
    boxes = [create_container(container_number(serial)) for serial in (8, 9)]
    jobs = []
    for subject_id, box in enumerate(boxes, start=81):
        job = services.create_job(JobKind.SINGLE, ORDER, subject_id, [box.pk])
        _far_deadline(job.id)
        fake_registry.subjects[subject_id] = [box.pk]
        jobs.append(job.id)

    cycle = _loop().cycle()

    assert cycle.precomputed == jobs
    for job_id, box in zip(jobs, boxes, strict=True):
        suggestion = services.find_suggestion(job_id, box.pk, SuggestionSource.FALLBACK)
        assert suggestion is not None
    assert fake_registry.calls == []


def test_each_process_tries_a_job_without_a_slot_only_once(
    blocks,
    fake_registry,
    monkeypatch,
):
    # VGM vượt HC-8: không còn ô, không ghi gì.
    box = create_container(container_number(10), vgm_kg=40_000)
    job = services.create_job(JobKind.SINGLE, ORDER, 101, [box.pk])
    _far_deadline(job.id)
    fake_registry.subjects[101] = [box.pk]
    calls: list[int] = []
    original = services.suggest_fallback

    def counted(container_id: int, *, job_id: int | None = None):
        calls.append(container_id)
        return original(container_id, job_id=job_id)

    monkeypatch.setattr(services, "suggest_fallback", counted)
    loop = _loop()

    assert loop.cycle().precomputed == []
    assert loop.cycle().precomputed == []
    assert calls == [box.pk]
    assert loop.attempted == {job.id}
    # Tiến trình mới (khởi động lại) thử lại một lần.
    _loop().cycle()
    assert calls == [box.pk, box.pk]
    # Job không còn mở thì bỏ khỏi tập đã thử.
    _overdue(job.id)
    loop.cycle()
    assert loop.attempted == set()


def test_precompute_skips_already_tried_jobs_before_taking_the_batch(
    blocks,
    fake_registry,
    monkeypatch,
):
    """Lô một job: job không còn ô (tạo trước) đã thử ở vòng 1 không chiếm chỗ của job
    sau ở vòng 2."""
    monkeypatch.setattr(realtime, "BATCH_SIZE", 1)
    jobs = []
    for subject_id, (serial, vgm_kg) in enumerate(
        ((13, 40_000), (14, 20_000)),
        start=131,
    ):
        box = create_container(container_number(serial), vgm_kg=vgm_kg)
        job = services.create_job(JobKind.SINGLE, ORDER, subject_id, [box.pk])
        _far_deadline(job.id)
        fake_registry.subjects[subject_id] = [box.pk]
        jobs.append(job.id)
    loop = _loop()

    assert loop.cycle().precomputed == []
    assert loop.cycle().precomputed == [jobs[1]]


def test_nothing_is_precomputed_or_applied_without_a_registered_subject(
    blocks,
    monkeypatch,
):
    monkeypatch.setattr(realtime, "_APPLIERS", {})
    box = create_container(container_number(11))
    open_job = services.create_job(JobKind.SINGLE, ORDER, 111, [box.pk])
    _far_deadline(open_job.id)
    overdue = services.create_job(JobKind.SINGLE, ORDER, 112, [box.pk])
    _overdue(overdue.id)

    cycle = _loop().cycle()

    assert cycle.expired == [overdue.id]
    assert cycle.precomputed == []
    assert cycle.applied == []
    assert _job(overdue.id).apply_lease_until is None
    assert not PlacementSuggestion.objects.exists()


# ---------------------------------------------------------------------------
# Heartbeat, setting, tín hiệu dừng.
# ---------------------------------------------------------------------------


def test_heartbeat_is_written_in_the_loop_every_heartbeat_interval(
    blocks,
    fake_registry,
    settings,
):
    settings.MIS_WORKER_HEARTBEAT_SECONDS = 10
    loop = _loop()

    assert loop.cycle().beat is True
    assert loop.cycle().beat is False
    assert WorkerHeartbeat.objects.filter(name="worker-realtime").count() == 1
    assert loop.last_beat is not None
    loop.last_beat -= 10
    assert loop.cycle().beat is True


def test_a_failing_sweep_is_recorded_and_the_loop_goes_on(
    blocks,
    fake_registry,
    monkeypatch,
    settings,
    caplog,
):
    """Story 6.5 phần A: bước quét lỗi được ghi vào `sweep_failed`, heartbeat vẫn
    ghi (chạy trước bước quét), vòng sau vẫn chạy; tới hạn lại thì quét lại."""
    calls: list[str] = []

    def broken() -> int:
        calls.append("broken")
        msg = "quét hỏng"
        raise RuntimeError(msg)

    settings.MIS_TEST_SWEEP_SECONDS = 60
    monkeypatch.setattr(realtime, "_SWEEPS", {})
    realtime.register_sweep("broken", broken, "MIS_TEST_SWEEP_SECONDS")
    loop = _loop()

    with caplog.at_level(logging.ERROR, logger=LOGGER):
        first = loop.cycle()
        second = loop.cycle()

    assert first.sweep_failed == ["broken"]
    assert first.swept == {}
    assert first.beat is True
    assert first.step_errors == 0
    # Chưa tới hạn: vòng sau không quét lại, nhưng vẫn chạy.
    assert second.sweep_failed == []
    assert calls == ["broken"]
    assert "bước quét broken lỗi" in caplog.text
    loop.next_sweep["broken"] -= settings.MIS_TEST_SWEEP_SECONDS
    assert loop.cycle().sweep_failed == ["broken"]
    assert calls == ["broken", "broken"]


def test_run_refuses_non_positive_settings(settings):
    settings.MIS_REALTIME_POLL_SECONDS = 0
    settings.MIS_JOB_APPLY_LEASE_SECONDS = -1
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 0
    # Setting chu kỳ của bước quét đã đăng ký (`operations`, story 6.5 phần A).
    settings.MIS_HELD_RELEASE_SWEEP_SECONDS = 0

    with pytest.raises(ImproperlyConfigured) as caught:
        realtime.run(once=True)

    assert "MIS_REALTIME_POLL_SECONDS" in str(caught.value)
    assert "MIS_JOB_APPLY_LEASE_SECONDS" in str(caught.value)
    assert "MIS_JOB_APPLY_MAX_ATTEMPTS" in str(caught.value)
    assert "MIS_HELD_RELEASE_SWEEP_SECONDS" in str(caught.value)
    assert not WorkerHeartbeat.objects.exists()


def test_command_reports_non_positive_settings(settings):
    settings.MIS_REALTIME_POLL_SECONDS = 0

    with pytest.raises(CommandError, match="MIS_REALTIME_POLL_SECONDS"):
        call_command("worker_realtime", "--once")


def test_command_rejects_blank_name():
    with pytest.raises(CommandError, match="--name"):
        call_command("worker_realtime", "--once", "--name", " ")


def test_command_name_is_the_heartbeat_name(blocks):
    out = StringIO()

    call_command("worker_realtime", "--once", "--name", "worker-thu", stdout=out)

    assert WorkerHeartbeat.objects.get().name == "worker-thu"
    assert out.getvalue().startswith("worker-thu dừng")


def test_sigterm_finishes_the_running_cycle_then_stops(
    blocks,
    fake_registry,
    settings,
):
    """SIGTERM giữa vòng (lúc áp dụng job đầu): vòng chạy xong (cả job sau và
    heartbeat), không có vòng sau, lệnh trả về bình thường (mã thoát 0)."""
    settings.MIS_REALTIME_POLL_SECONDS = 0.05
    box = create_container(container_number(12))
    first = _finished_job(box.pk, 121)
    second = _finished_job(box.pk, 122)

    def apply(job_id: int, subject_id: int) -> None:
        if job_id == first:
            os.kill(os.getpid(), signal.SIGTERM)

    fake_registry.on_apply = apply
    out = StringIO()
    before = signal.getsignal(signal.SIGTERM)

    call_command("worker_realtime", stdout=out)

    assert [call[0] for call in fake_registry.calls] == [first, second]
    assert WorkerHeartbeat.objects.filter(name="worker-realtime").exists()
    assert "nhận tín hiệu dừng" in out.getvalue()
    assert "đã chạy 1 vòng, áp dụng 2 job" in out.getvalue()
    assert signal.getsignal(signal.SIGTERM) == before
