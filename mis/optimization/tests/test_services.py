"""Services của job tối ưu và gợi ý dự phòng (`optimization/services.py`, story 5.2
phần A).

Phủ ma trận I/O của spec: tạo job, nhận đúng hạn, nộp đúng hạn, nộp muộn, hết hạn,
trạng thái cuối, sai token, dự phòng, không còn ô. Kiểm thêm: "muộn" theo giờ CSDL đọc
trong khóa dòng job (không theo đồng hồ Python), khóa dòng giữ tới hết transaction.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock
from uuid import uuid4

import pytest
from django.db import DatabaseError
from django.db import connection
from django.db import connections
from django.db import transaction
from django.db.models.functions import Now

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.optimization import services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SubjectKind
from mis.optimization.rules.job import SuggestionSource
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

SINGLE = JobKind.SINGLE
GATE_ORDER = SubjectKind.GATE_ORDER
FAR_FUTURE = datetime(2099, 1, 1, tzinfo=UTC)
FAR_PAST = datetime(2000, 1, 1, tzinfo=UTC)


def _db_now() -> datetime:
    with connection.cursor() as cursor:
        cursor.execute("SELECT statement_timestamp()")
        return cursor.fetchone()[0]


@pytest.fixture
def blocks():
    return create_default_blocks()


@pytest.fixture
def drop(blocks):
    """Container hạ hàng xuất GP, chưa vào bãi, có chuyến tàu."""
    visit = create_vessel_visit("SONGHAU", "2611W")
    return create_container(container_number(1), vessel_visit=visit, pod="SGSIN")


def _create(container, kind=SINGLE, subject=GATE_ORDER, subject_id=7):
    return services.create_job(kind, subject, subject_id, [container.pk])


def _overdue(job_id: int) -> None:
    """Đưa hạn của job về trước giờ CSDL (giờ Python không liên quan)."""
    OptimizationJob.objects.filter(pk=job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


def _status(job_id: int) -> str:
    return OptimizationJob.objects.values_list("status", flat=True).get(pk=job_id)


def _refused(code: ErrorCode, call, *args) -> None:
    with pytest.raises(DomainError) as caught:
        call(*args)
    assert caught.value.code == code


# ---------------------------------------------------------------------------
# Tạo job.
# ---------------------------------------------------------------------------


def test_create_single_job_for_a_gate_order(drop):
    neighbour = create_container(
        container_number(2),
        stage="IN_YARD",
        vessel_visit=create_vessel_visit("MSC ANNA", "245N"),
        pod="SGSIN",
        vgm_kg=24_600,
    )
    create_claim(neighbour, "F1-1-1-1")
    # Pod trống, chưa gắn chuyến: hai trường là null.
    bare = create_container(container_number(4), stage="IN_YARD")
    create_claim(bare, "F2-1-1-1")
    elsewhere = create_container(
        container_number(3),
        stage="IN_YARD",
        direction="IMPORT",
    )
    create_claim(elsewhere, "F7-1-1-1")

    job = _create(drop)

    assert job.code.startswith("J-")
    assert job.status is JobStatus.NEW
    assert job.kind is SINGLE
    assert job.subject_kind is GATE_ORDER
    assert job.subject_id == 7  # noqa: PLR2004
    assert job.deadline_at - job.created_at == timedelta(seconds=5)
    assert job.claim_token is None
    row = OptimizationJob.objects.get(pk=job.id)
    assert row.code == job.code
    assert row.created_at == job.created_at
    payload = row.payload
    snapshot = payload["snapshot"]
    assert snapshot["taken_at"].endswith("Z")
    assert "F1" in {block["code"] for block in snapshot["blocks"]}
    assert "F7" not in {block["code"] for block in snapshot["blocks"]}
    assert [claim["slot"]["code"] for claim in snapshot["claims"]] == [
        "F1-1-1-1",
        "F2-1-1-1",
    ]
    common = {
        "category": "GP",
        "direction": "EXPORT",
        "imdg_class": None,
        "reefer": False,
    }
    assert snapshot["containers"] == sorted(
        [
            {
                "container_number": neighbour.number,
                **common,
                "vgm_kg": 24_600,
                "vessel_visit": "MSC ANNA-245N",
                "pod": "SGSIN",
            },
            {
                "container_number": bare.number,
                **common,
                "vgm_kg": None,
                "vessel_visit": None,
                "pod": None,
            },
        ],
        key=lambda entry: entry["container_number"],
    )
    assert payload["request"] == {
        "place": [
            {
                "container_number": drop.number,
                "category": "GP",
                "direction": "EXPORT",
                "vgm_kg": None,
                "imdg_class": None,
                "reefer": False,
                "vessel_visit": "SONGHAU-2611W",
            },
        ],
    }


def test_codes_increase(drop):
    first = _create(drop)
    second = _create(drop)

    assert int(second.code[2:]) == int(first.code[2:]) + 1


def test_deadline_follows_the_kind_setting(drop, settings):
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 8
    settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 9

    single = _create(drop)
    reshuffle = _create(drop, JobKind.RESHUFFLE, SubjectKind.ORDER)
    batch = _create(drop, JobKind.VESSEL_BATCH, SubjectKind.VESSEL_PLAN)

    assert single.deadline_at - single.created_at == timedelta(seconds=8)
    assert reshuffle.deadline_at - reshuffle.created_at == timedelta(seconds=9)
    assert batch.deadline_at - batch.created_at == timedelta(seconds=120)


def test_created_at_is_the_database_clock(drop):
    with mock.patch("django.utils.timezone.now", return_value=FAR_PAST):
        job = _create(drop)

    assert abs(job.created_at - _db_now()) < timedelta(minutes=1)


def test_kind_and_subject_must_go_together(drop):
    with pytest.raises(ValueError, match="GATE_ORDER"):
        _create(drop, JobKind.VESSEL_BATCH, GATE_ORDER)
    with pytest.raises(ValueError, match="RESHUFFLE"):
        _create(drop, JobKind.RESHUFFLE, SubjectKind.VESSEL_PLAN)
    assert not OptimizationJob.objects.exists()


def test_create_for_a_missing_container_is_404(blocks):
    with pytest.raises(DomainError) as caught:
        services.create_job(SINGLE, GATE_ORDER, 1, [999_999])

    assert caught.value.code == ErrorCode.NOT_FOUND
    assert not OptimizationJob.objects.exists()


def test_core_requires_a_transaction(drop):
    with pytest.raises(AssertionError, match="transaction"):
        services.create_job_core(SINGLE, GATE_ORDER, 1, [drop.pk])


# ---------------------------------------------------------------------------
# Vòng đời.
# ---------------------------------------------------------------------------


def test_claim_in_time(drop):
    job = _create(drop)

    claimed = services.claim_job(job.id)

    assert claimed.status is JobStatus.CLAIMED
    assert claimed.late is False
    assert claimed.claim_token is not None
    assert claimed.lease_until == job.deadline_at
    row = OptimizationJob.objects.get(pk=job.id)
    assert row.status == "CLAIMED"
    assert row.claim_token == claimed.claim_token
    assert row.claimed_at is not None


def test_claim_twice_is_refused(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token

    _refused(ErrorCode.INVALID_TRANSITION, services.claim_job, job.id)
    assert OptimizationJob.objects.get(pk=job.id).claim_token == token


def test_claim_after_the_deadline_expires_the_job(drop):
    job = _create(drop)
    _overdue(job.id)

    result = services.claim_job(job.id)

    assert result.status is JobStatus.EXPIRED
    assert result.late is True
    assert result.claim_token is None
    assert _status(job.id) == "EXPIRED"


def test_submit_in_time_succeeds(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token

    result = services.submit_result(job.id, token)

    assert result.status is JobStatus.SUCCEEDED
    assert result.late is False
    assert _status(job.id) == "SUCCEEDED"


def test_submit_with_the_token_as_text(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token

    assert services.submit_result(job.id, str(token)).status is JobStatus.SUCCEEDED


def test_late_submit_expires_the_job_and_reports_it(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token
    _overdue(job.id)

    result = services.submit_result(job.id, token)

    assert result.status is JobStatus.EXPIRED
    assert result.late is True
    # Ghi thành công (không rollback): trạng thái EXPIRED được lưu.
    assert _status(job.id) == "EXPIRED"


def test_lateness_uses_the_database_clock_not_python(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token
    # Đồng hồ Python ở năm 2099: job vẫn đúng hạn theo giờ CSDL.
    with mock.patch("django.utils.timezone.now", return_value=FAR_FUTURE):
        assert services.submit_result(job.id, token).status is JobStatus.SUCCEEDED

    late = _create(drop)
    late_token = services.claim_job(late.id).claim_token
    _overdue(late.id)
    # Đồng hồ Python ở năm 2000: job vẫn muộn theo giờ CSDL.
    with mock.patch("django.utils.timezone.now", return_value=FAR_PAST):
        result = services.submit_result(late.id, late_token)
    assert result.status is JobStatus.EXPIRED


def test_wrong_token_is_refused_and_changes_nothing(drop):
    job = _create(drop)
    services.claim_job(job.id)

    _refused(ErrorCode.JOB_TOKEN_INVALID, services.submit_result, job.id, uuid4())
    _refused(ErrorCode.JOB_TOKEN_INVALID, services.submit_result, job.id, "not-a-uuid")
    _refused(ErrorCode.JOB_TOKEN_INVALID, services.fail_job, job.id, uuid4())
    _overdue(job.id)
    _refused(ErrorCode.JOB_TOKEN_INVALID, services.submit_result, job.id, uuid4())
    assert _status(job.id) == "CLAIMED"


def test_submit_before_claim_is_refused(drop):
    job = _create(drop)

    _refused(ErrorCode.INVALID_TRANSITION, services.submit_result, job.id, uuid4())
    assert _status(job.id) == "NEW"


def test_fail_in_time_and_late(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token

    assert services.fail_job(job.id, token).status is JobStatus.FAILED

    late = _create(drop)
    late_token = services.claim_job(late.id).claim_token
    _overdue(late.id)
    result = services.fail_job(late.id, late_token)
    assert result.status is JobStatus.EXPIRED
    assert result.late is True


@pytest.mark.parametrize("claimed", [False, True])
def test_expire_an_overdue_open_job(drop, claimed):
    job = _create(drop)
    if claimed:
        services.claim_job(job.id)
    _overdue(job.id)

    result = services.expire_job(job.id)

    assert result.status is JobStatus.EXPIRED
    assert _status(job.id) == "EXPIRED"


def test_expire_before_the_deadline_is_refused(drop):
    job = _create(drop)

    _refused(ErrorCode.INVALID_TRANSITION, services.expire_job, job.id)
    assert _status(job.id) == "NEW"


def test_expire_overdue_jobs_takes_only_overdue_open_jobs(drop):
    overdue_new = _create(drop)
    overdue_claimed = _create(drop)
    services.claim_job(overdue_claimed.id)
    in_time = _create(drop)
    finished = _create(drop)
    services.submit_result(finished.id, services.claim_job(finished.id).claim_token)
    for job in (overdue_new, overdue_claimed, finished):
        _overdue(job.id)

    expired = services.expire_overdue_jobs()

    assert [job.id for job in expired] == [overdue_new.id, overdue_claimed.id]
    assert _status(in_time.id) == "NEW"
    assert _status(finished.id) == "SUCCEEDED"
    assert services.expire_overdue_jobs() == []


def test_terminal_statuses_never_change(drop):
    succeeded = _create(drop)
    token = services.claim_job(succeeded.id).claim_token
    services.submit_result(succeeded.id, token)
    expired = _create(drop)
    _overdue(expired.id)
    services.expire_job(expired.id)

    for call, args in [
        (services.claim_job, ()),
        (services.submit_result, (token,)),
        (services.fail_job, (token,)),
    ]:
        _refused(ErrorCode.INVALID_TRANSITION, call, succeeded.id, *args)
    _refused(ErrorCode.INVALID_TRANSITION, services.expire_job, succeeded.id)
    _refused(ErrorCode.JOB_EXPIRED, services.claim_job, expired.id)
    _refused(ErrorCode.JOB_EXPIRED, services.expire_job, expired.id)
    assert _status(succeeded.id) == "SUCCEEDED"
    assert _status(expired.id) == "EXPIRED"


def test_missing_job_is_404(blocks):
    for call, args in [
        (services.claim_job, ()),
        (services.submit_result, (uuid4(),)),
        (services.fail_job, (uuid4(),)),
        (services.expire_job, ()),
    ]:
        _refused(ErrorCode.NOT_FOUND, call, 999_999, *args)
    _refused(ErrorCode.NOT_FOUND, services.get_job, 999_999)


def other_connection_can_lock(job_id: int) -> bool:
    """Một kết nối khác khóa được dòng job không (`FOR UPDATE NOWAIT`)."""
    result: list[bool] = []

    def run() -> None:
        try:
            with transaction.atomic():
                OptimizationJob.objects.select_for_update(nowait=True).filter(
                    pk=job_id,
                ).first()
            result.append(True)
        except DatabaseError as error:
            result.append(sqlstate(error) != "55P03")
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=10)
    assert result, "Luồng kiểm khóa không chạy xong."
    return result[0]


@pytest.mark.django_db(transaction=True)
def test_submit_locks_the_job_row_until_the_transaction_ends(drop):
    job = _create(drop)
    token = services.claim_job(job.id).claim_token
    seen: list[bool] = []

    @entrypoint
    def submit() -> None:
        services.submit_result_core(job.id, token)
        seen.append(other_connection_can_lock(job.id))

    submit()

    assert seen == [False]
    assert other_connection_can_lock(job.id)


def hold_job_lock(job_id: int, *, seconds: float) -> threading.Thread:
    """Một kết nối khác khóa dòng job `FOR UPDATE` trong `seconds` giây; trả khi đã
    có khóa (luồng đang giữ khóa, bên gọi `join`)."""
    locked = threading.Event()

    def hold_lock() -> None:
        try:
            with transaction.atomic():
                OptimizationJob.objects.select_for_update().filter(pk=job_id).first()
                locked.set()
                time.sleep(seconds)
        finally:
            connections.close_all()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert locked.wait(timeout=10)
    return holder


@pytest.mark.django_db(transaction=True)
def test_expire_overdue_jobs_skips_a_job_locked_elsewhere(drop):
    locked = _create(drop)
    free = _create(drop)
    for job in (locked, free):
        _overdue(job.id)
    holder = hold_job_lock(locked.id, seconds=3)

    started = time.monotonic()
    expired = services.expire_overdue_jobs()
    elapsed = time.monotonic() - started
    holder.join(timeout=10)

    # Không chờ khóa (SKIP LOCKED): xong trước khi luồng kia nhả khóa.
    assert elapsed < 2  # noqa: PLR2004
    assert [job.id for job in expired] == [free.id]
    assert _status(free.id) == "EXPIRED"
    assert _status(locked.id) == "NEW"


@pytest.mark.django_db(transaction=True)
def test_lateness_is_read_after_the_lock_is_taken(drop):
    """Nộp đúng hạn nhưng phải chờ khóa dòng job tới sau hạn: giờ CSDL đọc trong khóa
    nên job thành EXPIRED, không SUCCEEDED."""
    job = _create(drop)
    token = services.claim_job(job.id).claim_token
    OptimizationJob.objects.filter(pk=job.id).update(
        deadline_at=Now() + timedelta(seconds=1),
    )
    holder = hold_job_lock(job.id, seconds=1.5)

    result = services.submit_result(job.id, token)
    holder.join(timeout=10)

    assert result.status is JobStatus.EXPIRED
    assert result.late is True


# ---------------------------------------------------------------------------
# Gợi ý vị trí.
# ---------------------------------------------------------------------------


def test_fallback_suggestion_prefers_the_same_voyage_bay(drop):
    mate = create_container(
        container_number(2),
        stage="IN_YARD",
        vessel_visit=drop.vessel_visit,
    )
    create_claim(mate, "F3-10-1-1")
    job = _create(drop)

    suggestion = services.suggest_fallback(drop.pk, job_id=job.id)

    assert suggestion is not None
    assert suggestion.slot == Slot.parse("F3-10-2-1")
    assert suggestion.source is SuggestionSource.FALLBACK
    assert suggestion.fallback_version == 1
    row = PlacementSuggestion.objects.get(pk=suggestion.id)
    assert (row.block.code, row.bay, row.row, row.tier) == ("F3", 10, 2, 1)
    assert row.source == "FALLBACK"
    assert row.fallback_version == 1
    assert row.job_id == job.id
    assert row.container_id == drop.pk


def test_fallback_without_a_job_or_voyage(blocks):
    container = create_container(container_number(5))

    suggestion = services.suggest_fallback(container.pk)

    assert suggestion is not None
    assert suggestion.slot == Slot.parse("F1-1-1-1")
    assert suggestion.job_id is None


def test_fallback_is_deterministic(drop):
    first = services.fallback_slot(drop.pk)
    second = services.fallback_slot(drop.pk)

    assert first == second == Slot.parse("F1-1-1-1")
    assert not PlacementSuggestion.objects.exists()


def test_no_feasible_slot_writes_nothing(blocks):
    # VGM vượt mức tối đa (HC-8): không ô nào đạt.
    container = create_container(container_number(6), vgm_kg=40_000)

    assert services.suggest_fallback(container.pk) is None
    assert not PlacementSuggestion.objects.exists()


def test_fallback_for_a_missing_container_is_404(blocks):
    _refused(ErrorCode.NOT_FOUND, services.suggest_fallback, 999_999)


def test_record_suggestion_rules(drop):
    job = _create(drop)
    slot = Slot.parse("F2-3-1-1")

    mip = services.record_suggestion(drop.pk, slot, SuggestionSource.MIP, job_id=job.id)
    manual = services.record_suggestion(drop.pk, slot, SuggestionSource.MANUAL)

    assert mip.fallback_version is None
    assert manual.job_id is None
    with pytest.raises(ValueError, match="MIP"):
        services.record_suggestion(drop.pk, slot, SuggestionSource.MIP)
    with pytest.raises(ValueError, match="gán tay"):
        services.record_suggestion(
            drop.pk,
            slot,
            SuggestionSource.MANUAL,
            job_id=job.id,
        )
    assert PlacementSuggestion.objects.count() == 2  # noqa: PLR2004
