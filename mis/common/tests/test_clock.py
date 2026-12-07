"""Story 8.7 phần A: đồng hồ hệ thống dùng chung (`mis/common/clock.py`), dấu giả lập
trên hai sổ của `audit` và `common.SimulationRun`.

- Ngoài mô phỏng: `clock.now()` là giờ thật, `mis_now()` là `now()`.
- Trong `clock.simulation(t)`: giờ Python và giờ CSDL đều là `t`; bản ghi mới mang giờ
  mô phỏng và `simulated = true`; `set()` chỉ tiến; không lồng; thoát (kể cả do lỗi)
  thì trả lại đồng hồ thật.
- Mọi `db_default` thời gian của các app dùng `mis_now()` (trừ giờ chạy lệnh của
  `SimulationRun`).
- Chặn hồi quy: code ngoài `tests/`, `migrations/`, `common/clock.py` không lấy giờ
  trực tiếp.
"""

from __future__ import annotations

import re
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.apps import apps
from django.db import DatabaseError
from django.db import connection
from django.db import models
from django.utils import timezone

from mis.audit import services as audit_services
from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventSlot
from mis.catalog.tests.factories import create_equipment
from mis.common import clock
from mis.common import services
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import BackgroundTask
from mis.common.models import SimulationRun
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.gate.models import TruckVisit
from mis.gate.tests.test_models import create_row
from mis.identity.tests.factories import UserFactory
from mis.operations.tests.helpers import make_assignment

pytestmark = pytest.mark.django_db

T = datetime(2026, 11, 2, 1, 30, tzinfo=UTC)
NUMBER = "TCXU0759543"
TOLERANCE = timedelta(minutes=5)


def db_clock() -> tuple[datetime, datetime, bool, str]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT mis_now(), mis_statement_now(), mis_simulated(), "
            "coalesce(current_setting('mis.sim_now', true), '')",
        )
        return cursor.fetchone()


def real_now() -> datetime:
    return datetime.now(UTC)


@entrypoint
def write_both() -> tuple[int, int]:
    """Một lời gọi `@entrypoint` ghi một AuditEntry và một OperationEvent."""
    audit_services.record(
        SYSTEM,
        action="CLOCK_TEST",
        object_type="Test",
        object_id=1,
        object_code="T-1",
    )
    event_id = audit_services.record_event(
        SYSTEM,
        kind=EventKind.PLACE,
        cause=EventCause.SEED,
        container_id=1,
        container_number=NUMBER,
        target=EventSlot(block_id=1, slot=Slot.parse("F1-31-2-1")),
    )
    entry_id = AuditEntry.objects.filter(action="CLOCK_TEST").latest("id").pk
    return entry_id, event_id


@entrypoint
def record_run(**fields: Any) -> services.SimulationRunView:
    return services.record_simulation_run_core(
        SYSTEM,
        record_audit=audit_services.record,
        **fields,
    )


# ---------------------------------------------------------------------------
# Đồng hồ.
# ---------------------------------------------------------------------------


def test_outside_simulation_the_clock_is_real():
    assert not clock.is_simulating()
    assert abs(clock.now() - real_now()) < TOLERANCE
    assert clock.now().tzinfo is not None
    db_now, db_statement_now, simulated, setting = db_clock()
    assert simulated is False
    assert setting == ""
    with connection.cursor() as cursor:
        cursor.execute("SELECT now(), statement_timestamp()")
        now, statement_now = cursor.fetchone()
    assert db_now == now
    assert abs(db_statement_now - statement_now) < TOLERANCE


def test_simulation_sets_python_and_database_clocks():
    with clock.simulation(T) as sim:
        assert clock.is_simulating()
        assert clock.now() == T
        assert sim.now == T
        assert db_clock()[:3] == (T, T, True)

        later = T + timedelta(hours=1)
        sim.set(later)
        assert clock.now() == later
        assert db_clock()[:3] == (later, later, True)

        # Không lùi; đứng yên thì được.
        sim.set(later)
        with pytest.raises(ValueError, match="Không lùi"):
            sim.set(later - timedelta(seconds=1))
        assert clock.now() == later
        with pytest.raises(ValueError, match="múi giờ"):
            sim.set(datetime(2026, 11, 3, 0, 0))  # noqa: DTZ001
    assert not clock.is_simulating()
    assert db_clock()[2:] == (False, "")


def test_simulated_time_cannot_be_later_than_real_time():
    future = real_now() + timedelta(hours=1)
    with pytest.raises(ValueError, match="sau giờ thật"):
        clock.simulation(future).__enter__()
    assert not clock.is_simulating()
    with clock.simulation(T) as sim:
        with pytest.raises(ValueError, match="sau giờ thật"):
            sim.set(future)
        assert clock.now() == T
        assert db_clock()[0] == T


def test_handle_is_inactive_after_its_block():
    with clock.simulation(T) as old:
        pass
    with clock.simulation(T + timedelta(hours=1)):
        with pytest.raises(RuntimeError, match="đã kết thúc"):
            old.set(T + timedelta(hours=2))
        with pytest.raises(RuntimeError, match="đã kết thúc"):
            _ = old.now
        assert clock.now() == T + timedelta(hours=1)


def test_simulation_accepts_other_time_zones():
    start = T.astimezone(timezone.get_fixed_timezone(7 * 60))
    with clock.simulation(start):
        assert clock.now() == T
        assert db_clock()[0] == T


def test_simulation_rejects_naive_start_and_nesting():
    with pytest.raises(ValueError, match="múi giờ"):
        clock.simulation(datetime(2026, 11, 2, 8, 0)).__enter__()  # noqa: DTZ001
    assert not clock.is_simulating()
    with clock.simulation(T):
        with pytest.raises(RuntimeError, match="không lồng"), clock.simulation(T):
            pass
        # Lần lồng bị từ chối không làm hỏng mô phỏng đang chạy.
        assert clock.now() == T
        assert db_clock()[0] == T
    assert not clock.is_simulating()


def test_error_inside_simulation_restores_the_real_clock():
    message = "lỗi giữa chừng"
    with pytest.raises(RuntimeError, match=message), clock.simulation(T):
        raise RuntimeError(message)
    assert not clock.is_simulating()
    assert db_clock()[2:] == (False, "")


def test_database_error_inside_simulation_still_clears_the_context():
    """Lỗi CSDL làm hỏng transaction bao ngoài (transaction của test): không đặt lại
    được setting, rollback sẽ trả lại; contextvar vẫn được xóa."""
    with (
        pytest.raises(DatabaseError),
        clock.simulation(T),
        connection.cursor() as cursor,
    ):
        cursor.execute("SELECT 1 / 0")
    assert not clock.is_simulating()


# ---------------------------------------------------------------------------
# Dấu giả lập trên hai sổ.
# ---------------------------------------------------------------------------


def test_ledgers_written_during_simulation_are_marked():
    with clock.simulation(T):
        entry_id, event_id = write_both()
    entry = AuditEntry.objects.get(pk=entry_id)
    event = OperationEvent.objects.get(pk=event_id)
    assert (entry.occurred_at, entry.simulated) == (T, True)
    assert (event.occurred_at, event.simulated) == (T, True)


def test_ledgers_written_after_simulation_are_real():
    with clock.simulation(T):
        write_both()
    entry_id, event_id = write_both()
    entry = AuditEntry.objects.get(pk=entry_id)
    event = OperationEvent.objects.get(pk=event_id)
    assert entry.simulated is False
    assert event.simulated is False
    assert abs(entry.occurred_at - real_now()) < TOLERANCE
    assert abs(event.occurred_at - real_now()) < TOLERANCE


def test_simulated_flag_is_not_editable_from_python():
    for model in (AuditEntry, OperationEvent):
        field = model._meta.get_field("simulated")  # noqa: SLF001
        assert field.editable is False


@entrypoint
def write_then_fail() -> None:
    """Một lời gọi `@entrypoint` ghi nhật ký rồi bị từ chối: rollback cả bản ghi."""
    audit_services.record(
        SYSTEM,
        action="CLOCK_TEST",
        object_type="Test",
        object_id=2,
        object_code="T-2",
    )
    raise DomainError(ErrorCode.VALIDATION_ERROR)


@pytest.mark.django_db(transaction=True)
def test_session_setting_spans_committed_entrypoints():
    """Ngoài transaction của test (autocommit, như lệnh nạp): setting mức phiên được
    mọi transaction `@entrypoint` nối tiếp thấy, kể cả sau một lời gọi bị rollback.
    Hàng đã commit bị pytest-django dọn bằng TRUNCATE sau test (trigger của hai sổ
    chỉ chặn UPDATE/DELETE)."""
    assert not connection.in_atomic_block
    with clock.simulation(T):
        first = write_both()
        with pytest.raises(DomainError):
            write_then_fail()
        second = write_both()
    assert not clock.is_simulating()
    assert db_clock()[2:] == (False, "")
    after = write_both()

    for entry_id, event_id in (first, second):
        entry = AuditEntry.objects.get(pk=entry_id)
        event = OperationEvent.objects.get(pk=event_id)
        assert (entry.occurred_at, entry.simulated) == (T, True)
        assert (event.occurred_at, event.simulated) == (T, True)
    assert not AuditEntry.objects.filter(action="CLOCK_TEST", object_id=2).exists()
    entry = AuditEntry.objects.get(pk=after[0])
    event = OperationEvent.objects.get(pk=after[1])
    assert entry.simulated is False
    assert event.simulated is False
    assert abs(entry.occurred_at - real_now()) < TOLERANCE


def test_real_service_flow_takes_the_simulated_time():
    """Duyệt giao dịch cổng thật (`gate.services.approve_transaction`): giờ quyết định
    (Python), lượt xe (`db_default`) và nhật ký đều theo giờ mô phỏng."""
    row = create_row()
    gate_user = UserFactory.create(role="GATE")
    with clock.simulation(T):
        view = gate_services.approve_transaction(user_actor(gate_user), row.pk)
    row.refresh_from_db()
    assert view.id == row.pk
    assert row.status == "APPROVED"
    assert row.decided_at == T
    assert row.updated_at == T
    visit = TruckVisit.objects.get(transaction=row)
    assert visit.created_at == T
    entry = AuditEntry.objects.get(
        action=gate_services.ACTION_GATE_TRANSACTION_APPROVE,
        object_id=row.pk,
    )
    assert (entry.occurred_at, entry.simulated) == (T, True)


# ---------------------------------------------------------------------------
# `db_default` thời gian của các app.
# ---------------------------------------------------------------------------

# Cột cố ý theo giờ thật: lúc chạy lệnh nạp, không phải giờ mô phỏng.
REAL_TIME_COLUMNS = {("common", "simulationrun", "created_at")}


def _clock_db_defaults() -> list[tuple[type[models.Model], models.Field, str]]:
    """(model, field, tên hàm SQL) của mọi cột thời gian hay cột `simulated` có
    `db_default` là một hàm, trong các app `mis`."""
    found = []
    for model in apps.get_models():
        if not model.__module__.startswith("mis."):
            continue
        for field in model._meta.concrete_fields:  # noqa: SLF001
            default = field.db_default
            if not isinstance(default, models.Func):
                continue
            if isinstance(field, models.DateTimeField) or field.name == "simulated":
                function = default.extra.get("function", default.function)
                found.append((model, field, str(function)))
    return found


def test_time_db_defaults_use_the_system_clock():
    functions = _clock_db_defaults()
    # Có cột của đủ bảy app đã đổi (và `common.SimulationRun`).
    assert {model._meta.app_label for model, _, _ in functions} >= {  # noqa: SLF001
        "audit",
        "common",
        "containers",
        "gate",
        "identity",
        "operations",
        "optimization",
    }
    with connection.cursor() as cursor:
        for model, field, function in functions:
            meta = model._meta  # noqa: SLF001
            key = (meta.app_label, meta.model_name, field.name)
            if isinstance(field, models.DateTimeField):
                expected = (
                    "transaction_timestamp" if key in REAL_TIME_COLUMNS else "mis_now"
                )
            else:
                expected = "mis_simulated"
            assert function == expected, key
            cursor.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = %s AND column_name = %s",
                [meta.db_table, field.column],
            )
            (column_default,) = cursor.fetchone()
            assert column_default == f"{expected}()", key


def test_rows_of_each_app_take_the_simulated_time():
    rtg = create_equipment("RTG-07")
    driver = UserFactory.create(role="RTG_OPERATOR")
    with clock.simulation(T):
        container = create_container(container_number(2))
        transaction_row = create_row()
        assignment = make_assignment(rtg, driver, T.date())
        task = BackgroundTask.objects.create(kind="CLOCK_TEST")
    for row in (container, transaction_row, assignment, task):
        row.refresh_from_db()
    assert container.created_at == T
    assert transaction_row.created_at == T
    assert transaction_row.updated_at == T
    assert assignment.created_at == T
    assert task.created_at == T


# ---------------------------------------------------------------------------
# SimulationRun.
# ---------------------------------------------------------------------------


def test_simulation_run_is_recorded_with_audit_and_windows():
    first_end = T + timedelta(days=7)
    second = (T + timedelta(days=14), T + timedelta(days=21))
    run = record_run(
        started_at=second[0],
        ended_at=second[1],
        days=7,
        scale=0.5,
        summary={"truck_visits": 12},
    )
    record_run(started_at=T, ended_at=first_end, days=7, scale=1.0)

    stored = SimulationRun.objects.get(pk=run.id)
    assert (stored.days, stored.scale, stored.summary) == (7, 0.5, {"truck_visits": 12})
    assert abs(run.created_at - real_now()) < TOLERANCE
    assert services.simulation_windows() == [(T, first_end), second]

    entry = AuditEntry.objects.get(
        action=services.ACTION_SIMULATION_RUN_RECORD,
        object_id=run.id,
    )
    assert entry.object_type == services.AUDIT_OBJECT_SIMULATION_RUN
    assert entry.after == {
        "started_at": second[0].isoformat(),
        "ended_at": second[1].isoformat(),
        "days": 7,
        "scale": 0.5,
    }


def test_simulation_run_created_at_is_real_time_even_while_simulating():
    with clock.simulation(T):
        run = record_run(
            started_at=T - timedelta(days=1),
            ended_at=T,
            days=1,
            scale=1.0,
        )
    assert abs(run.created_at - real_now()) < TOLERANCE
    entry = AuditEntry.objects.get(object_id=run.id, object_type="SimulationRun")
    assert entry.simulated is True


@pytest.mark.parametrize(
    "fields",
    [
        {"started_at": T, "ended_at": T, "days": 1, "scale": 1.0},
        {"started_at": T, "ended_at": T - timedelta(days=1), "days": 1, "scale": 1.0},
        {
            "started_at": datetime(2026, 11, 1),  # noqa: DTZ001
            "ended_at": T,
            "days": 1,
            "scale": 1.0,
        },
        {"started_at": T, "ended_at": T + timedelta(days=1), "days": -1, "scale": 1.0},
        {"started_at": T, "ended_at": T + timedelta(days=1), "days": 1, "scale": 0.0},
        {
            "started_at": T,
            "ended_at": T + timedelta(days=1),
            "days": 1,
            "scale": float("inf"),
        },
        {
            "started_at": T,
            "ended_at": T + timedelta(days=1),
            "days": 1,
            "scale": float("nan"),
        },
    ],
)
def test_invalid_simulation_run_writes_nothing(fields):
    with pytest.raises(ValueError):  # noqa: PT011
        record_run(**fields)
    assert not SimulationRun.objects.exists()
    assert not AuditEntry.objects.filter(object_type="SimulationRun").exists()


def test_simulation_windows_is_empty_without_runs():
    assert services.simulation_windows() == []


# ---------------------------------------------------------------------------
# Chặn hồi quy: không lấy giờ trực tiếp ngoài đồng hồ hệ thống.
# ---------------------------------------------------------------------------

MIS_ROOT = Path(__file__).resolve().parents[2]
CLOCK_MODULE = MIS_ROOT / "common" / "clock.py"
# Python: `timezone.now()`, `datetime.now()`/`utcnow()`, `date.today()`,
# `localtime()`/`localdate()` không tham số (chúng tự đọc giờ thật). CSDL: `now()` trần
# (kể cả trong chuỗi SQL; `now()` trong dấu backtick của chú thích thì không tính),
# `Now()` của Django, `statement_timestamp`, `transaction_timestamp`, `clock_timestamp`,
# `CURRENT_TIMESTAMP`, `auto_now`. `time.time()` của giới hạn tần suất và khóa đăng
# nhập cố ý ở giờ thật (docstring `common/clock.py`), không quét.
FORBIDDEN = re.compile(
    r"timezone\.now\("
    r"|datetime\.(?:now|utcnow)\("
    r"|date\.today\("
    r"|local(?:time|date)\(\)"
    r"|function=[\"']now[\"']"
    r"|(?<![\w.`])now\(\)"
    r"|(?-i:\bNow\(\))"
    r"|statement_timestamp|transaction_timestamp|clock_timestamp"
    r"|current_timestamp"
    r"|auto_now",
    re.IGNORECASE,
)
EXCLUDED_DIRS = {"tests", "migrations"}
# (đường dẫn, nội dung dòng đã bỏ khoảng trắng hai đầu) được miễn: giờ chạy lệnh của
# `SimulationRun` cố ý là giờ thật.
ALLOWED_LINES = {("common/models.py", 'function="transaction_timestamp",')}


def find_direct_clock_reads(root: Path) -> list[str]:
    hits = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if EXCLUDED_DIRS & set(relative.parts[:-1]) or path == CLOCK_MODULE:
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(),
            start=1,
        ):
            if not FORBIDDEN.search(line):
                continue
            if (relative.as_posix(), line.strip()) in ALLOWED_LINES:
                continue
            hits.append(f"{relative.as_posix()}:{number}: {line.strip()}")
    return hits


def test_no_direct_clock_reads_outside_the_system_clock():
    hits = find_direct_clock_reads(MIS_ROOT)
    assert not hits, (
        "Lấy giờ qua mis.common.clock.now() (Python) hoặc mis_now() / "
        "mis_statement_now() (CSDL), không gọi trực tiếp:\n" + "\n".join(hits)
    )


def test_regression_scan_catches_a_direct_call(tmp_path):
    (tmp_path / "gate").mkdir()
    (tmp_path / "gate" / "services.py").write_text(
        "from django.utils import timezone\n"
        "AT = timezone.now()\n"
        "TODAY = date.today()\n"
        "LOCAL = timezone.localtime()\n"
        "OK = timezone.localtime(AT)\n"
        'SQL = "SELECT now()"\n'
        'RAW = "DEFAULT CURRENT_TIMESTAMP"\n'
        "EXPR = functions.Now()\n"
        "# `now()` trong chú thích không tính, clock.now() và mis_now() cũng vậy\n",
        encoding="utf-8",
    )
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "models.py").write_text(
        '        function="transaction_timestamp",\n'
        '        function="clock_timestamp",\n',
        encoding="utf-8",
    )
    (tmp_path / "gate" / "tests").mkdir()
    (tmp_path / "gate" / "tests" / "test_x.py").write_text(
        "AT = timezone.now()\n",
        encoding="utf-8",
    )
    assert find_direct_clock_reads(tmp_path) == [
        'common/models.py:2: function="clock_timestamp",',
        "gate/services.py:2: AT = timezone.now()",
        "gate/services.py:3: TODAY = date.today()",
        "gate/services.py:4: LOCAL = timezone.localtime()",
        'gate/services.py:6: SQL = "SELECT now()"',
        'gate/services.py:7: RAW = "DEFAULT CURRENT_TIMESTAMP"',
        "gate/services.py:8: EXPR = functions.Now()",
    ]
