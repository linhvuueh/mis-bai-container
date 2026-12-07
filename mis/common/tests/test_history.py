"""I/O Matrix story 8.7 phần B: lệnh `seed_demo --history N` nạp lịch sử giả lập.

Chạy lệnh thật bằng `call_command` ở quy mô nhỏ (bãi mẫu `MIS_SEED_YARD_SCALE` của
settings test, `--history-scale` nhỏ), trong transaction của test: setting phiên của
đồng hồ mô phỏng tự mất khi test rollback, nhưng lệnh vẫn phải tự xóa nó (kiểm
`clock.is_simulating()` và `mis_simulated()` sau lệnh).
"""

from __future__ import annotations

import math
from datetime import datetime
from datetime import timedelta
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.common import clock
from mis.common import history
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.management.commands.seed_demo import Command
from mis.common.models import SimulationRun
from mis.common.services import shift_clock
from mis.gate.models import TruckVisit
from mis.identity.models import User
from mis.operations.tests.test_seed import db_projection
from mis.operations.tests.test_seed import logged_events
from mis.optimization import realtime
from mis.optimization.models import OptimizationJob
from mis.reporting import services as reporting_services
from mis.yard.models import SlotClaim
from mis.yard.rules import hc
from mis.yard.rules.replay import occupancy

pytestmark = pytest.mark.django_db

PASSWORD = "Demo-mat-khau-test-1"  # noqa: S105 (mật khẩu test)
MAX_VGM_KG = 30_480
DAYS = 3
SCALE = 0.2
# Ngưỡng ở quy mô 1 với 28 ngày (spec); test kiểm bản thu nhỏ theo quy mô và số ngày.
FULL_DAYS = 28
FULL_ORDER_EVENTS = 1_000
FULL_GATED_OUT = 500
YARD_BALANCE = 0.15
PARTIAL = "CSDL đã có một phần lịch sử giả lập; tạo lại CSDL rồi chạy lại."


def _fail_with_domain_error(ctx: history.HistoryContext, at: datetime) -> None:
    raise DomainError(
        ErrorCode.VALIDATION_ERROR,
        fields={"container_no": ["Số container sai chữ số kiểm tra"]},
    )


def _fail_with_ctrl_c(ctx: history.HistoryContext, at: datetime) -> None:
    raise KeyboardInterrupt


# Luồng thử (nạp qua MIS_HISTORY_FLOWS như luồng thật): lỗi ở bước giờ đầu tiên.
DOMAIN_ERROR_FLOW = history.HistoryFlow(label="Luồng thử", step=_fail_with_domain_error)
CTRL_C_FLOW = history.HistoryFlow(label="Luồng thử", step=_fail_with_ctrl_c)
NOT_A_FLOW = object()


@pytest.fixture(autouse=True)
def _env(settings, monkeypatch):
    """Lệnh chỉ chạy khi DEBUG=True; seed tạo tài khoản gốc từ biến môi trường."""
    settings.DEBUG = True
    settings.MIS_MAX_VGM_KG = MAX_VGM_KG
    monkeypatch.setenv("MIS_DEMO_PASSWORD", PASSWORD)
    monkeypatch.setenv("MIS_ROOT_USERNAME", "quantri")
    monkeypatch.setenv("MIS_ROOT_PASSWORD", "Goc-mat-khau-test-1")


def run(*args: str) -> str:
    out = StringIO()
    call_command("seed_demo", *args, stdout=out)
    return out.getvalue()


def database_simulating() -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT mis_simulated()")
        (value,) = cursor.fetchone()
    return value


def scaled_threshold(full: int) -> int:
    return math.floor(full * SCALE * DAYS / FULL_DAYS)


def nothing_written() -> bool:
    return not (
        User.objects.exists()
        or AuditEntry.objects.exists()
        or OperationEvent.objects.exists()
        or SimulationRun.objects.exists()
    )


# ---------------------------------------------------------------------------
# Chạy chuẩn.
# ---------------------------------------------------------------------------


def test_standard_run_builds_marked_history_through_real_flows():
    started = timezone.now()
    output = run("--history", str(DAYS), "--history-scale", str(SCALE))

    # Đồng hồ: không còn mô phỏng, không tiến quá giờ thật - 1 giờ.
    assert not clock.is_simulating()
    assert not database_simulating()
    sim_run = SimulationRun.objects.get()
    start = history.history_start(started, DAYS)
    assert sim_run.started_at == start
    assert sim_run.days == DAYS
    assert sim_run.scale == SCALE
    assert sim_run.ended_at <= started - history.REAL_TIME_MARGIN + timedelta(seconds=1)
    assert sim_run.summary["dao_chuyen"] >= 1
    assert sim_run.summary["chuyen_tau_cap_cang"] >= 1

    # Dấu giả lập: mọi bản ghi của hai sổ, trong khoảng giả lập.
    events = list(OperationEvent.objects.order_by("id"))
    assert events
    assert all(event.simulated for event in events)
    assert not AuditEntry.objects.filter(simulated=False).exists()
    assert min(event.occurred_at for event in events) >= start
    assert max(event.occurred_at for event in events) < sim_run.ended_at
    assert (
        AuditEntry.objects.filter(
            action="SIMULATION_RUN_RECORD",
            simulated=True,
        ).count()
        == 1
    )

    # Luồng: sự kiện ORDER trên ≥ DAYS ngày Việt Nam, xe ra cổng, đảo chuyển, tàu.
    orders = [event for event in events if event.cause == EventCause.ORDER.value]
    tz = shift_clock().tz
    assert len({event.occurred_at.astimezone(tz).date() for event in orders}) >= DAYS
    assert len(orders) >= scaled_threshold(FULL_ORDER_EVENTS)
    gated_out = TruckVisit.objects.filter(gated_out_at__isnull=False)
    assert gated_out.count() >= scaled_threshold(FULL_GATED_OUT)
    assert not TruckVisit.objects.filter(
        status__in=["GATE_IN_PENDING", "GATED_IN"],
    ).exists()
    assert any(event.order_kind == "RESHUFFLE" for event in orders)
    assert any(event.order_kind == "DISCHARGE" for event in orders)
    assert any(event.order_kind == "LOAD" for event in orders)

    # Không còn job mở hay chưa áp dụng.
    assert not OptimizationJob.objects.filter(status__in=["NEW", "CLAIMED"]).exists()
    assert not OptimizationJob.objects.filter(applied_at__isnull=True).exists()

    # 0 vi phạm HC, cùng hàm kiểm của test bãi mẫu.
    assert hc.existing_violations(db_projection(), max_vgm_kg=MAX_VGM_KG) == {}

    # Gộp theo thời gian cho cùng vị trí cuối như gộp theo id, và khớp bãi hiện tại.
    logged = logged_events()
    by_time = sorted(logged, key=lambda event: (event.occurred_at, event.id))
    assert [event.id for event in by_time] == sorted(event.id for event in logged)
    final = occupancy(logged)
    assert len(final) == SlotClaim.objects.filter(kind="OCCUPIED").count()

    # Cân bằng bãi: số trong bãi cuối lần chạy trong ±15% số sau dữ liệu mẫu.
    seeded = occupancy(event for event in logged if event.occurred_at <= start)
    assert abs(len(final) - len(seeded)) <= YARD_BALANCE * len(seeded)

    # KPI của 8.1 trên khoảng giả lập có mẫu.
    window = reporting_services.KpiFilter(
        start=sim_run.started_at,
        end=sim_run.ended_at,
    )
    assert reporting_services.reshuffle_rate_kpi(window).sample_size > 0
    assert reporting_services.truck_turnaround_kpi(window).sample_size > 0
    assert reporting_services.rtg_productivity_kpi(window).sample_size > 0
    assert reporting_services.kpi_report(window).simulated is True

    # Lái RTG giả lập: không đăng nhập được, liệt kê trong kết quả.
    operators = User.objects.filter(username__startswith="gialap-rtg-")
    assert operators.exists()
    assert not any(user.has_usable_password() for user in operators)
    assert all(user.username in output for user in operators)
    assert "Đã nạp 3 ngày lịch sử giả lập" in output


# ---------------------------------------------------------------------------
# Các hàng còn lại của bảng I/O.
# ---------------------------------------------------------------------------


def test_without_history_the_seed_is_unchanged():
    run()

    assert not SimulationRun.objects.exists()
    assert OperationEvent.objects.exists()
    assert not OperationEvent.objects.filter(simulated=True).exists()
    assert not AuditEntry.objects.filter(simulated=True).exists()
    assert not User.objects.filter(username__startswith="gialap-rtg-").exists()


def test_a_seeded_database_is_refused_and_nothing_is_written():
    run()
    events = OperationEvent.objects.count()
    entries = AuditEntry.objects.count()

    with pytest.raises(CommandError, match="CSDL đã có dữ liệu nên không ghi gì"):
        run("--history", "1")

    assert not SimulationRun.objects.exists()
    assert OperationEvent.objects.count() == events
    assert AuditEntry.objects.count() == entries
    assert not clock.is_simulating()


def test_an_existing_simulation_run_is_refused():
    now = timezone.now()
    history.record_simulation_run(
        SYSTEM,
        started_at=now - timedelta(days=2),
        ended_at=now - timedelta(days=1),
        days=1,
        scale=1.0,
        summary={},
    )
    entries = AuditEntry.objects.count()

    with pytest.raises(CommandError, match="đã có một lần nạp lịch sử giả lập"):
        run("--history", "1")

    assert SimulationRun.objects.count() == 1
    assert AuditEntry.objects.count() == entries
    assert not User.objects.exists()


@pytest.mark.parametrize(
    "args",
    [
        ("--history", "0"),
        ("--history", "91"),
        ("--history", "abc"),
        ("--history", "2", "--history-scale", "0"),
        ("--history", "2", "--history-scale", "-1"),
        ("--history", "2", "--history-scale", "abc"),
        ("--history", "2", "--history-scale", "inf"),
        ("--history", "2", "--history-scale", "5.5"),
        ("--history-scale", "2"),
    ],
)
def test_bad_days_or_scale_are_refused_and_nothing_is_written(args):
    with pytest.raises(CommandError, match="Không ghi gì"):
        run(*args)

    assert nothing_written()


def test_a_worker_step_error_stops_with_the_recreate_message(monkeypatch):
    def failing_cycle(self):
        return realtime.Cycle(step_errors=1)

    monkeypatch.setattr(realtime.Loop, "cycle", failing_cycle)

    with pytest.raises(CommandError) as caught:
        run("--history", "1", "--history-scale", str(SCALE))

    assert PARTIAL in str(caught.value)
    assert "worker-realtime" in str(caught.value)
    assert not SimulationRun.objects.exists()
    assert not clock.is_simulating()
    assert not database_simulating()


def test_default_days_constant_and_container_start_do_not_run_the_loader():
    """Mặc định 28 ngày; không file nào trong compose/ gọi lệnh (không tự chạy khi
    container khởi động)."""
    assert history.DEFAULT_DAYS == FULL_DAYS
    compose = django_settings.BASE_DIR / "compose"
    assert compose.is_dir()
    for path in compose.rglob("*"):
        if path.is_file():
            assert "seed_demo" not in path.read_text(errors="ignore"), path


def test_bare_history_means_the_default_28_days():
    options = (
        Command().create_parser("manage.py", "seed_demo").parse_args(["--history"])
    )
    assert options.history == str(history.DEFAULT_DAYS)

    now = timezone.now()
    history.record_simulation_run(
        SYSTEM,
        started_at=now - timedelta(days=2),
        ended_at=now - timedelta(days=1),
        days=1,
        scale=1.0,
        summary={},
    )
    with pytest.raises(CommandError, match="đã có một lần nạp lịch sử giả lập"):
        run("--history")


@pytest.mark.parametrize(
    ("flow", "detail"),
    [
        (
            "DOMAIN_ERROR_FLOW",
            "container_no: Số container sai chữ số kiểm tra.",
        ),
        ("CTRL_C_FLOW", "Người chạy lệnh đã dừng (Ctrl+C)."),
    ],
)
def test_a_flow_error_mid_run_names_the_flow_and_the_simulated_time(
    settings,
    flow,
    detail,
):
    settings.MIS_HISTORY_FLOWS = (f"mis.common.tests.test_history.{flow}",)

    with pytest.raises(CommandError) as caught:
        run("--history", "1")

    message = str(caught.value)
    assert detail in message
    assert PARTIAL in message
    assert "kho file riêng" in message
    assert "luồng 'Luồng thử', giờ mô phỏng " in message
    assert "Không ghi gì" not in message
    assert not SimulationRun.objects.exists()
    assert not clock.is_simulating()


@pytest.mark.parametrize(
    "path",
    ["mis.khong_co_module.FLOW", "mis.common.tests.test_history.NOT_A_FLOW"],
)
def test_a_bad_history_flow_setting_is_refused_and_nothing_is_written(settings, path):
    settings.MIS_HISTORY_FLOWS = (path,)

    with pytest.raises(CommandError, match=r"MIS_HISTORY_FLOWS sai.*Không ghi gì"):
        run("--history", "1")

    assert nothing_written()


def test_a_start_seconds_after_a_whole_hour_still_finishes(monkeypatch):
    """Giờ thật vài giây sau giờ chẵn: bước giờ cuối và bước kết thúc vẫn còn dự trữ
    trước mốc dừng (giờ thật - 1 giờ), lần nạp không hỏng ở cuối."""
    now = timezone.now()
    started = now.replace(minute=0, second=5, microsecond=0)
    if started > now:
        started -= timedelta(hours=1)
    monkeypatch.setattr(history, "real_now", lambda: started)

    output = run("--history", "1", "--history-scale", str(SCALE))

    sim_run = SimulationRun.objects.get()
    limit = started - history.REAL_TIME_MARGIN
    assert sim_run.ended_at <= limit + timedelta(seconds=1)
    assert "Xong ngày mô phỏng" in output
    assert not clock.is_simulating()
