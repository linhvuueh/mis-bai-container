"""Service của `containers` (story 2.5): `ensure_visit`, `open_alert`, `set_stage`,
`annotate_eligibility`.

Hàm lõi gọi `require_transaction()`, nên test bọc lời gọi trong `transaction.atomic()`
(trong test thường đó là một savepoint). Ca đồng thời chạy thật trên PostgreSQL:
`django_db(transaction=True)`, hai luồng, mỗi luồng một kết nối.
"""

from __future__ import annotations

import itertools
import threading
from decimal import Decimal
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import DatabaseError
from django.db import connections
from django.db import transaction
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mis.catalog.rules.layout import BlockDirection
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import sqlstate
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers import services
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules import iso6346
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitPurpose
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

NUMBER = "TCXU0759543"
ARRIVAL = VisitPurpose.ARRIVAL
VESSEL_LOAD = VisitPurpose.VESSEL_LOAD
MAX_VGM = 30_480


@pytest.fixture(autouse=True)
def _max_vgm(settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM


def in_transaction[R](call: Callable[[], R]) -> R:
    with transaction.atomic():
        return call()


def ensure(purpose: VisitPurpose = ARRIVAL, **data: Any) -> services.VisitResult:
    values: dict[str, Any] = {"number": NUMBER, "direction": "EXPORT", "kind": "GP"}
    values.update(data)
    return in_transaction(lambda: services.ensure_visit(purpose=purpose, data=values))


def rejected(purpose: VisitPurpose = ARRIVAL, **data: Any) -> DomainError:
    with pytest.raises(DomainError) as caught:
        ensure(purpose, **data)
    return caught.value


def nothing_written() -> bool:
    return not Container.objects.exists() and not Alert.objects.exists()


# ---------------------------------------------------------------------------
# ensure_visit: kiểm dữ kiện.
# ---------------------------------------------------------------------------


def test_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.ensure_visit(
            purpose=ARRIVAL,
            data={"number": NUMBER, "direction": "EXPORT", "kind": "GP"},
        )


def test_number_is_stored_normalized():
    result = ensure(number=" tcxu 075954 3 ")

    assert result.container.number == "TCXU0759543"
    assert iso6346.format_number_display(result.container.number) == "TCXU 075954 3"


def test_wrong_check_digit_is_422_on_number():
    error = rejected(number="TCXU0759544")

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert error.status == 422  # noqa: PLR2004
    assert error.fields == {"number": [iso6346.CHECK_DIGIT_WRONG]}
    assert nothing_written()


@pytest.mark.parametrize(
    ("imdg", "message"),
    [(None, visit_rules.IMDG_REQUIRED), ("3.0", visit_rules.IMDG_INVALID)],
)
def test_dg_without_a_standard_imdg_class_is_422(imdg, message):
    error = rejected(kind="DG", imdg_class=imdg)

    assert error.fields == {"imdg_class": [message]}
    assert nothing_written()


def test_empty_dg_is_422_on_kind_and_empty_reefer_is_saved():
    error = rejected(direction="EMPTY", kind="DG", imdg_class="3")

    assert error.fields == {"kind": ["Container rỗng không khai loại DG."]}
    assert nothing_written()
    assert ensure(direction="EMPTY", kind="RF").container.kind == "RF"


def test_unknown_vessel_visit_is_422():
    error = rejected(vessel_visit_id=999_999)

    assert error.fields == {"vessel_visit_id": [visit_rules.VESSEL_VISIT_NOT_FOUND]}
    assert nothing_written()


def test_cancelled_vessel_visit_is_422():
    """Story 6.6: chuyến đã hủy không nhận lượt mới."""
    visit = create_vessel_visit()
    type(visit).objects.filter(pk=visit.pk).update(cancelled_at=timezone.now())

    error = rejected(vessel_visit_id=visit.pk)

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert error.fields == {"vessel_visit_id": ["Chuyến này đã hủy."]}
    assert nothing_written()


def test_all_fields_are_saved():
    visit = create_vessel_visit()

    container = ensure(
        kind="RF",
        vgm_kg=24_000,
        set_temperature_c="-18.5",
        seal_no="ab-1",
        vessel_visit_id=visit.pk,
        pod="sgsin",
        line="MSC",
    ).container
    container.refresh_from_db()

    assert (container.stage, container.direction, container.kind) == (
        "EXPECTED",
        "EXPORT",
        "RF",
    )
    assert container.vgm_kg == 24_000  # noqa: PLR2004
    assert container.set_temperature_c == Decimal("-18.5")
    assert (container.seal_no, container.pod, container.line) == (
        "AB-1",
        "SGSIN",
        "MSC",
    )
    assert container.vessel_visit is not None
    assert container.vessel_visit.pk == visit.pk
    assert container.vessel_visit.cutoff == visit.cutoff
    assert container.customs_status == "NOT_CLEARED"


# ---------------------------------------------------------------------------
# ensure_visit: tạo, dùng lại, xung đột.
# ---------------------------------------------------------------------------


def test_creates_an_expected_visit_when_none_is_open():
    result = ensure()

    assert result.created is True
    assert result.container.stage == "EXPECTED"
    assert result.alerts == []
    assert Container.objects.count() == 1


def test_result_unpacks_as_a_tuple():
    container, created, alerts = ensure()

    assert (container.number, created, alerts) == (NUMBER, True, [])


def test_arrival_reuses_an_expected_visit_with_the_same_direction():
    first = ensure().container

    result = ensure()

    assert result.created is False
    assert result.container.pk == first.pk
    assert Container.objects.count() == 1


@pytest.mark.parametrize(
    ("stage", "direction"),
    [
        ("IN_YARD", "EXPORT"),
        ("ON_TRUCK", "EXPORT"),
        ("EXPECTED", "IMPORT"),
    ],
)
def test_arrival_conflicts_with_another_open_visit(stage, direction):
    existing = create_container(NUMBER, stage=stage, direction=direction, seal_no="A1")

    error = rejected(seal_no="B2", vgm_kg=40_000)

    assert error.code == ErrorCode.VISIT_CONFLICT
    assert error.status == 409  # noqa: PLR2004
    assert "TCXU 075954 3" in error.message
    assert visit_rules.STAGE_LABELS[Stage(stage)] in error.message
    existing.refresh_from_db()
    assert (existing.seal_no, existing.vgm_kg) == ("A1", None)
    assert Container.objects.count() == 1
    assert not Alert.objects.exists()


@pytest.mark.parametrize("stage", ["EXPECTED", "IN_YARD"])
def test_vessel_load_reuses_an_expected_or_in_yard_export(stage):
    existing = create_container(NUMBER, stage=stage)

    result = ensure(VESSEL_LOAD)

    assert result.created is False
    assert result.container.pk == existing.pk


@pytest.mark.parametrize(
    ("stage", "direction"),
    [("ON_TRUCK", "EXPORT"), ("IN_YARD", "IMPORT")],
)
def test_vessel_load_conflicts_otherwise(stage, direction):
    create_container(NUMBER, stage=stage, direction=direction)

    assert rejected(VESSEL_LOAD).code == ErrorCode.VISIT_CONFLICT


@pytest.mark.parametrize(
    "closed",
    [{"stage": "DEPARTED", "exit_via": "VESSEL"}, {"stage": "VOID"}],
)
def test_a_finished_visit_is_not_reused(closed):
    old = create_container(NUMBER, direction="IMPORT", **closed)

    result = ensure()

    assert result.created is True
    assert result.container.pk != old.pk
    assert Container.objects.filter(number=NUMBER).count() == 2  # noqa: PLR2004


def test_reuse_fills_blank_fields_and_flags_different_ones():
    existing = create_container(NUMBER, seal_no="A1")

    result = ensure(vgm_kg=20_000, seal_no="B2")

    existing.refresh_from_db()
    assert (existing.vgm_kg, existing.seal_no) == (20_000, "A1")
    assert len(result.alerts) == 1
    alert = result.alerts[0]
    assert (alert.kind, alert.status) == ("ATTRIBUTE_MISMATCH", "OPEN")
    assert alert.data == {"fields": {"seal_no": {"old": "A1", "new": "B2"}}}
    assert "số seal" in alert.detail
    assert Alert.objects.count() == 1


def test_running_the_same_source_again_does_not_duplicate_the_mismatch():
    create_container(NUMBER, seal_no="A1")
    ensure(seal_no="B2")

    again = ensure(seal_no="B2")

    assert again.alerts == []
    assert Alert.objects.count() == 1


def test_one_mismatch_alert_lists_every_different_field():
    visit = create_vessel_visit()
    other = create_vessel_visit(voyage_no="246S")
    create_container(
        NUMBER,
        seal_no="A1",
        vessel_visit=visit,
        line="MSC",
        vgm_kg=20_000,
    )

    result = ensure(seal_no="B2", vessel_visit_id=other.pk, line="CMA", vgm_kg=20_000)

    assert len(result.alerts) == 1
    assert result.alerts[0].data == {
        "fields": {
            "seal_no": {"old": "A1", "new": "B2"},
            "vessel_visit": {"old": visit.pk, "new": other.pk},
            "line": {"old": "MSC", "new": "CMA"},
        },
    }


def test_another_kind_keeps_the_old_kind():
    existing = create_container(NUMBER)

    result = ensure(kind="DG", imdg_class="3")

    existing.refresh_from_db()
    assert (existing.kind, existing.imdg_class) == ("GP", "")
    assert result.alerts[0].data == {
        "fields": {
            "kind": {"old": "GP", "new": "DG"},
            "imdg_class": {"old": None, "new": "3"},
        },
    }


def test_vgm_above_the_max_is_saved_with_an_alert_and_blocks_load():
    result = ensure(vgm_kg=31_000)

    assert result.container.vgm_kg == 31_000  # noqa: PLR2004
    assert [alert.kind for alert in result.alerts] == ["VGM_EXCEEDED"]
    assert result.alerts[0].data == {"vgm_kg": 31_000, "max_vgm_kg": MAX_VGM}
    eligibility = services.container_eligibility(result.container)
    assert not eligibility.load_ok


def test_vgm_alert_is_opened_once():
    ensure(vgm_kg=31_000)

    again = ensure(vgm_kg=31_000)

    assert again.alerts == []
    assert Alert.objects.filter(kind="VGM_EXCEEDED").count() == 1


def test_vgm_alert_is_not_reopened_when_only_its_data_changes(settings):
    """Không mở trùng VGM_EXCEEDED xét theo loại, không theo `data`: đổi mức tối đa
    (vẫn dưới VGM) làm `data` khác nhưng vẫn chỉ một Alert đang mở."""
    ensure(vgm_kg=31_000)
    settings.MIS_MAX_VGM_KG = 30_000

    again = ensure(vgm_kg=31_000)

    assert again.alerts == []
    assert Alert.objects.filter(kind="VGM_EXCEEDED", status="OPEN").count() == 1


def test_a_different_declared_vgm_blocks_load_until_resolved():
    """Lượt giữ VGM 20.000, nguồn mới khai 31.000: giữ 20.000, mở ATTRIBUTE_MISMATCH,
    container không đủ điều kiện xếp vì thông tin an toàn khai lệch."""
    existing = create_container(NUMBER, customs_status="CLEARED", vgm_kg=20_000)

    result = ensure(vgm_kg=31_000)

    existing.refresh_from_db()
    assert existing.vgm_kg == 20_000  # noqa: PLR2004
    assert [alert.kind for alert in result.alerts] == ["ATTRIBUTE_MISMATCH"]
    eligibility = services.container_eligibility(existing)
    assert not eligibility.load_ok
    assert [reason.message for reason in eligibility.load_reasons] == [
        "Thông tin khai lệch: VGM.",
    ]
    assert annotated(existing)["load_eligible"] is False


def test_vgm_filled_on_reuse_above_the_max_opens_the_alert():
    create_container(NUMBER)

    result = ensure(vgm_kg=31_000)

    assert [alert.kind for alert in result.alerts] == ["VGM_EXCEEDED"]


def test_a_rejected_call_leaves_the_callers_transaction_usable():
    create_container(NUMBER, stage="IN_YARD", seal_no="A1")

    with transaction.atomic():
        for data in (
            {"number": NUMBER, "direction": "EXPORT", "kind": "GP", "seal_no": "B2"},
            {"number": "TCXU0759544", "direction": "EXPORT", "kind": "GP"},
        ):
            with pytest.raises(DomainError):
                services.ensure_visit(purpose=ARRIVAL, data=data)
        # Transaction vẫn dùng được: ghi tiếp một lượt khác.
        other = services.ensure_visit(
            purpose=ARRIVAL,
            data={"number": container_number(1), "direction": "IMPORT", "kind": "GP"},
        )

    assert Container.objects.count() == 2  # noqa: PLR2004
    assert other.container.pk is not None
    assert Container.objects.get(number=NUMBER).seal_no == "A1"
    assert not Alert.objects.exists()


# ---------------------------------------------------------------------------
# ensure_visit: hai lần tạo đồng thời.
# ---------------------------------------------------------------------------


@pytest.fixture
def meet_after_lookup(monkeypatch):
    """Hai lời gọi cùng tìm lượt đang mở (cả hai thấy "chưa có") rồi mới tạo: lần tạo
    sau chạm unique một phần của CSDL. Chỉ hai lần tìm đầu chờ nhau; lần đọc lại sau khi
    thua cuộc đua đi thẳng."""
    barrier = threading.Barrier(2)
    calls = itertools.count()
    original = services._lock_open_visit  # noqa: SLF001

    def lookup(number: str) -> Container | None:
        found = original(number)
        if next(calls) < 2:  # noqa: PLR2004
            barrier.wait(timeout=10)
        return found

    monkeypatch.setattr(services, "_lock_open_visit", lookup)
    # Ghi lại các lần chạm unique một phần, để chắc lần thua đi qua nhánh đó.
    hits: list[bool] = []
    violates = services._violates_unique  # noqa: SLF001

    def spy(error, constraint):
        result = violates(error, constraint)
        hits.append(result)
        return result

    monkeypatch.setattr(services, "_violates_unique", spy)
    return hits


def ensure_call(direction: str) -> Callable[[], services.VisitResult]:
    @entrypoint
    def call() -> services.VisitResult:
        return services.ensure_visit(
            purpose=ARRIVAL,
            data={"number": NUMBER, "direction": direction, "kind": "GP"},
        )

    return call


@pytest.mark.django_db(transaction=True)
def test_concurrent_creates_of_one_number_share_one_visit(meet_after_lookup):
    results = run_together(ensure_call("EXPORT"), ensure_call("EXPORT"))

    successes, errors = split_outcomes(results)
    assert errors == []
    assert meet_after_lookup == [True]
    assert sorted(result.created for result in successes) == [False, True]
    assert len({result.container.pk for result in successes}) == 1
    assert Container.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_create_with_another_direction_is_409_not_500(meet_after_lookup):
    results = run_together(ensure_call("EXPORT"), ensure_call("IMPORT"))

    successes, errors = split_outcomes(results)
    assert meet_after_lookup == [True]
    assert len(successes) == 1
    assert successes[0].created is True
    assert [error.code for error in errors] == [ErrorCode.VISIT_CONFLICT]
    assert Container.objects.count() == 1


# ---------------------------------------------------------------------------
# open_alert.
# ---------------------------------------------------------------------------


def test_open_alert_skips_an_open_alert_with_the_same_kind_and_data():
    container = create_container(NUMBER)

    def open_seal(data: dict[str, Any]) -> Alert | None:
        return in_transaction(
            lambda: services.open_alert(
                container.pk,
                AlertKind.SEAL_MISMATCH,
                detail="Sai seal.",
                data=data,
            ),
        )

    first = open_seal({"seal_no": "B2"})
    duplicate = open_seal({"seal_no": "B2"})
    other = open_seal({"seal_no": "C3"})

    assert first is not None
    assert first.status == "OPEN"
    assert duplicate is None
    assert other is not None
    assert Alert.objects.count() == 2  # noqa: PLR2004


def test_open_alert_reopens_after_the_old_one_was_resolved():
    container = create_container(NUMBER)
    create_alert(container, data={"seal_no": "B2"}, status="RESOLVED")

    alert = in_transaction(
        lambda: services.open_alert(
            container.pk,
            AlertKind.SEAL_MISMATCH,
            detail="Sai seal.",
            data={"seal_no": "B2"},
        ),
    )

    assert alert is not None
    assert Alert.objects.filter(status="OPEN").count() == 1


def test_open_alert_for_a_missing_container_is_404():
    with pytest.raises(DomainError) as caught:
        in_transaction(
            lambda: services.open_alert(
                999_999,
                AlertKind.HC_VIOLATION,
                detail="x",
                data={},
            ),
        )

    assert caught.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------------------
# set_stage.
# ---------------------------------------------------------------------------


def set_stage(container: Container, stage: Stage, exit_via: ExitVia | None = None):
    return in_transaction(
        lambda: services.set_stage(container.pk, stage, exit_via=exit_via),
    )


def test_set_stage_follows_the_lifecycle_to_the_gate():
    container = create_container(NUMBER)

    set_stage(container, Stage.IN_YARD)
    set_stage(container, Stage.ON_TRUCK)
    set_stage(container, Stage.DEPARTED, ExitVia.GATE)

    container.refresh_from_db()
    assert (container.stage, container.exit_via) == ("DEPARTED", "GATE")


def test_set_stage_departs_by_vessel_from_the_yard():
    container = create_container(NUMBER, stage="IN_YARD")

    result = set_stage(container, Stage.DEPARTED, ExitVia.VESSEL)

    assert (result.stage, result.exit_via) == ("DEPARTED", "VESSEL")


@pytest.mark.parametrize(
    ("stage", "new_stage", "exit_via"),
    [
        ("IN_YARD", Stage.DEPARTED, None),
        ("EXPECTED", Stage.ON_TRUCK, None),
        ("ON_TRUCK", Stage.DEPARTED, ExitVia.VESSEL),
        ("VOID", Stage.EXPECTED, None),
    ],
)
def test_invalid_transition_is_409(stage, new_stage, exit_via):
    container = create_container(NUMBER, stage=stage)

    with pytest.raises(DomainError) as caught:
        set_stage(container, new_stage, exit_via)

    assert caught.value.code == ErrorCode.INVALID_TRANSITION
    assert caught.value.status == 409  # noqa: PLR2004
    container.refresh_from_db()
    assert container.stage == stage


def test_set_stage_of_a_missing_container_is_404():
    with pytest.raises(DomainError) as caught:
        in_transaction(lambda: services.set_stage(999_999, Stage.IN_YARD))

    assert caught.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------------------
# set_customs_status (story 2.6).
# ---------------------------------------------------------------------------


def set_customs(container: Container, status: CustomsStatus) -> Container:
    return in_transaction(lambda: services.set_customs_status(container.pk, status))


def test_new_visit_is_not_cleared_until_the_flag_is_set():
    container = ensure().container
    assert container.customs_status == "NOT_CLEARED"

    result = set_customs(container, CustomsStatus.CLEARED)

    container.refresh_from_db()
    assert result.customs_status == container.customs_status == "CLEARED"


def test_set_customs_status_changes_only_that_column():
    container = create_container(
        NUMBER,
        stage="IN_YARD",
        vgm_kg=20_000,
        seal_no="A1",
        customs_status="CLEARED",
    )
    before = Container.objects.filter(pk=container.pk).values().get()

    set_customs(container, CustomsStatus.NOT_CLEARED)

    after = Container.objects.filter(pk=container.pk).values().get()
    assert after == {**before, "customs_status": "NOT_CLEARED"}
    assert not Alert.objects.exists()


def test_setting_the_same_status_writes_nothing():
    container = create_container(NUMBER, customs_status="CLEARED")

    with CaptureQueriesContext(connections["default"]) as queries:
        set_customs(container, CustomsStatus.CLEARED)

    statements = [query["sql"].lstrip().upper() for query in queries]
    assert any("FOR UPDATE" in sql for sql in statements)
    assert not any(sql.startswith("UPDATE") for sql in statements)


def test_set_customs_status_of_a_missing_container_is_404():
    with pytest.raises(DomainError) as caught:
        in_transaction(
            lambda: services.set_customs_status(999_999, CustomsStatus.CLEARED),
        )

    assert caught.value.code == ErrorCode.NOT_FOUND


@pytest.mark.django_db(transaction=True)
def test_set_customs_status_locks_the_row_until_the_transaction_ends():
    container = create_container(NUMBER)
    seen: list[bool] = []

    @entrypoint
    def clear() -> None:
        services.set_customs_status(container.pk, CustomsStatus.CLEARED)
        seen.append(other_connection_can_lock(container.pk))

    clear()

    assert seen == [False]
    assert other_connection_can_lock(container.pk)


def test_count_visits_counts_every_stage():
    assert services.count_visits() == 0
    create_container(NUMBER, stage="DEPARTED", exit_via="VESSEL")
    create_container(NUMBER)

    assert services.count_visits() == 2  # noqa: PLR2004


def other_connection_can_lock(container_id: int) -> bool:
    """Một kết nối khác khóa được dòng Container không (`FOR UPDATE NOWAIT`)."""
    result: list[bool] = []

    def run() -> None:
        try:
            with transaction.atomic():
                Container.objects.select_for_update(nowait=True).filter(
                    pk=container_id,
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
def test_set_stage_locks_the_row_until_the_transaction_ends():
    container = create_container(NUMBER)
    seen: list[bool] = []

    @entrypoint
    def move() -> None:
        services.set_stage(container.pk, Stage.IN_YARD)
        seen.append(other_connection_can_lock(container.pk))

    move()

    assert seen == [False]
    assert other_connection_can_lock(container.pk)


@pytest.mark.django_db(transaction=True)
def test_reusing_a_visit_locks_its_row_until_the_transaction_ends():
    container = create_container(NUMBER)
    seen: list[bool] = []

    @entrypoint
    def reuse() -> None:
        result = services.ensure_visit(
            purpose=ARRIVAL,
            data={"number": NUMBER, "direction": "EXPORT", "kind": "GP"},
        )
        assert result.created is False
        seen.append(other_connection_can_lock(container.pk))

    reuse()

    assert seen == [False]
    assert other_connection_can_lock(container.pk)


@pytest.mark.django_db(transaction=True)
def test_open_alert_locks_the_container_row_until_the_transaction_ends():
    container = create_container(NUMBER)
    seen: list[bool] = []

    @entrypoint
    def alert() -> None:
        services.open_alert(
            container.pk,
            AlertKind.SEAL_MISMATCH,
            detail="Sai seal.",
            data={"seal_no": "B2"},
        )
        seen.append(other_connection_can_lock(container.pk))

    alert()

    assert seen == [False]
    assert other_connection_can_lock(container.pk)


@pytest.mark.django_db(transaction=True)
def test_concurrent_set_stage_checks_after_the_lock():
    """Hai lần IN_YARD -> ON_TRUCK cùng lúc: lần sau chờ khóa, thấy ON_TRUCK, 409."""
    container = create_container(NUMBER, stage="IN_YARD")

    @entrypoint
    def to_truck() -> Container:
        return services.set_stage(container.pk, Stage.ON_TRUCK)

    successes, errors = split_outcomes(run_together(to_truck, to_truck))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.INVALID_TRANSITION]


# ---------------------------------------------------------------------------
# annotate_eligibility khớp evaluate().
# ---------------------------------------------------------------------------


FLAGS = ("load_eligible", "deliver_eligible", "is_held")


def annotated(container: Container, **kwargs: Any) -> dict[str, Any]:
    """Ba cờ do `annotate_eligibility` tính cho một lượt."""
    return (
        services.annotate_eligibility(
            Container.objects.filter(pk=container.pk),
            **kwargs,
        )
        .values(*FLAGS)
        .get()
    )


def test_eligibility_rows_of_the_io_matrix():
    not_cleared = create_container(container_number(1), vgm_kg=20_000)
    no_vgm = create_container(container_number(2), customs_status="CLEARED")
    seal = create_container(
        container_number(3),
        customs_status="CLEARED",
        vgm_kg=20_000,
    )
    create_alert(seal, "SEAL_MISMATCH")
    import_no_vgm = create_container(
        container_number(4),
        customs_status="CLEARED",
        direction="IMPORT",
    )

    held = services.container_eligibility(not_cleared)
    assert held.held
    assert [r.message for r in held.held_reasons] == [
        "Chưa đủ điều kiện qua khu vực giám sát.",
    ]
    assert annotated(not_cleared)["is_held"] is True

    missing = services.container_eligibility(no_vgm)
    assert not missing.load_ok
    assert [r.message for r in missing.load_reasons] == ["Chưa có VGM."]
    assert [r.message for r in missing.held_reasons] == ["Chưa có VGM."]
    assert annotated(no_vgm)["load_eligible"] is False

    sealed = services.container_eligibility(seal)
    assert not sealed.load_ok
    assert not sealed.deliver_ok
    row = annotated(seal)
    assert (row["load_eligible"], row["deliver_eligible"]) == (False, False)

    free = services.container_eligibility(import_no_vgm)
    assert free.deliver_ok
    assert not free.held
    assert annotated(import_no_vgm)["is_held"] is False


def test_annotate_eligibility_uses_the_given_max():
    container = create_container(NUMBER, customs_status="CLEARED", vgm_kg=31_000)

    assert annotated(container)["load_eligible"] is False
    assert annotated(container, max_vgm_kg=32_000)["load_eligible"] is True


def mismatch(*names: str) -> dict[str, Any]:
    """`data` của Alert ATTRIBUTE_MISMATCH ghi lệch ở các trường `names`
    (cùng dạng `rules.visit.mismatch_alert`)."""
    return {"fields": {name: {"old": "a", "new": "b"} for name in names}}


# Mỗi bộ là các Alert đang mở (loại, `data`) của một lượt.
ALERT_SETS: tuple[tuple[tuple[str, dict[str, Any]], ...], ...] = (
    (),
    (("SEAL_MISMATCH", {}),),
    (("ATTRIBUTE_MISMATCH", {}),),
    (("SEAL_MISMATCH", {}), ("VGM_EXCEEDED", {})),
    # Lệch ở trường an toàn chặn xếp; lệch ở trường khác chỉ cảnh báo.
    (("ATTRIBUTE_MISMATCH", mismatch("kind")),),
    (("ATTRIBUTE_MISMATCH", mismatch("imdg_class")),),
    (("ATTRIBUTE_MISMATCH", mismatch("vgm_kg", "seal_no")),),
    (("ATTRIBUTE_MISMATCH", mismatch("seal_no", "line")),),
    (("ATTRIBUTE_MISMATCH", mismatch("pod")), ("SEAL_MISMATCH", {})),
)


def build_matrix() -> list[Container]:
    """Mọi tổ hợp hải quan x hướng hàng x loại hàng x VGM x Alert đang mở (trừ rỗng
    DG, CSDL không cho), thêm vài lượt có Alert đã gỡ (không tính)."""
    containers = []
    serial = itertools.count(100)
    for customs, direction, kind, vgm, alert_kinds in itertools.product(
        ("CLEARED", "NOT_CLEARED"),
        ("EXPORT", "IMPORT", "EMPTY"),
        ("GP", "DG", "RF"),
        (None, 24_000, MAX_VGM, MAX_VGM + 1),
        ALERT_SETS,
    ):
        if direction == "EMPTY" and kind == "DG":
            continue
        container = create_container(
            container_number(next(serial)),
            customs_status=customs,
            direction=direction,
            kind=kind,
            imdg_class="3" if kind == "DG" else "",
            vgm_kg=vgm,
        )
        for alert_kind, data in alert_kinds:
            create_alert(container, alert_kind, data=data)
        containers.append(container)
    for direction in ("EXPORT", "IMPORT"):
        resolved = create_container(
            container_number(next(serial)),
            customs_status="CLEARED",
            direction=direction,
            vgm_kg=20_000,
        )
        create_alert(resolved, "SEAL_MISMATCH", status="RESOLVED")
        create_alert(
            resolved,
            "ATTRIBUTE_MISMATCH",
            data=mismatch("vgm_kg"),
            status="RESOLVED",
        )
        containers.append(resolved)
    return containers


def test_annotate_eligibility_matches_evaluate_on_a_matrix():
    containers = build_matrix()
    rows = {
        row["pk"]: row
        for row in services.annotate_eligibility(Container.objects.all()).values(
            "pk",
            *FLAGS,
        )
    }

    assert len(rows) == len(containers)
    conclusions = set()
    for container in containers:
        expected = services.container_eligibility(container)
        row = rows[container.pk]
        assert tuple(row[flag] for flag in FLAGS) == (
            expected.load_ok,
            expected.deliver_ok,
            expected.held,
        ), container
        conclusions.add((expected.load_ok, expected.deliver_ok, expected.held))
    # Ma trận phủ cả lượt đủ và không đủ ở mỗi kết luận.
    assert {load for load, _, _ in conclusions} == {True, False}
    assert {deliver for _, deliver, _ in conclusions} == {True, False}
    assert {held for _, _, held in conclusions} == {True, False}


def test_annotated_flags_filter_in_the_database():
    containers = build_matrix()
    held_ids = {
        container.pk
        for container in containers
        if services.container_eligibility(container).held
    }

    filtered = services.annotate_eligibility(Container.objects.all()).filter(
        Q(is_held=True),
    )

    assert set(filtered.values_list("pk", flat=True)) == held_ids


# ---------------------------------------------------------------------------
# Dữ kiện cho nhân HC (story 2.5 phần B).
# ---------------------------------------------------------------------------


def test_hc_facts_of_one_and_many_visits():

    dg = create_container(container_number(1), kind="DG", imdg_class="2.1", vgm_kg=9)
    gp = create_container(container_number(2), direction="IMPORT")

    facts = services.hc_facts_for([dg.pk, gp.pk, 999_999])

    assert facts == {
        dg.pk: ContainerFacts(dg.pk, CargoKind.DG, BlockDirection.EXPORT, 9, "2.1"),
        gp.pk: ContainerFacts(gp.pk, CargoKind.GP, BlockDirection.IMPORT, None, None),
    }
    assert services.hc_facts(gp) == facts[gp.pk]


def test_lock_container_of_a_missing_visit_is_404():
    with pytest.raises(DomainError) as caught:
        in_transaction(lambda: services.lock_container(999_999))

    assert caught.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------------------
# `lock_open_visit` (story 3.1 phần A): lượt mở theo số, khóa dòng.
# ---------------------------------------------------------------------------


def test_lock_open_visit_returns_the_open_visit_only():
    create_container(NUMBER, stage="DEPARTED", exit_via="GATE", direction="IMPORT")
    open_visit = create_container(
        NUMBER,
        stage="IN_YARD",
        direction="IMPORT",
        kind="RF",
        set_temperature_c=Decimal("-18.0"),
    )

    visit = in_transaction(lambda: services.lock_open_visit(NUMBER))

    assert visit is not None
    assert visit.id == open_visit.pk
    assert visit.number == NUMBER
    assert visit.stage is Stage.IN_YARD
    assert visit.direction is BlockDirection.IMPORT
    assert visit.attributes.kind is CargoKind.RF
    assert visit.attributes.set_temperature_c == Decimal("-18.0")


def test_lock_open_visit_without_an_open_visit_is_none():
    create_container(NUMBER, stage="VOID")

    assert in_transaction(lambda: services.lock_open_visit(NUMBER)) is None
    assert in_transaction(lambda: services.lock_open_visit(container_number(1))) is None


def test_lock_open_visit_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="transaction"):
        services.lock_open_visit(NUMBER)


@pytest.mark.django_db(transaction=True)
def test_lock_open_visit_locks_the_row_until_the_transaction_ends():
    container = create_container(NUMBER, stage="IN_YARD", direction="IMPORT")
    seen: list[bool] = []

    @entrypoint
    def lock() -> None:
        assert services.lock_open_visit(NUMBER) is not None
        seen.append(other_connection_can_lock(container.pk))

    lock()

    assert seen == [False]
    assert other_connection_can_lock(container.pk)
