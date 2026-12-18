"""Story 8.6 phần A: cửa sổ ổn định và giới hạn thời lượng transaction
(`mis/common/settle.py`, luật thuần `mis/common/rules/settle.py`, kiểm cấu hình ở
`ReportingConfig.ready()`).

- `settle_window_problems`: mọi nhánh (hợp lệ, giá trị không dương / sai kiểu / quá
  trần, cửa sổ ổn định nhỏ hơn hoàn tác + timeout làm tròn lên giây + dự trữ, giới hạn
  dài nhỏ hơn giới hạn thường); `merge_pg_options`.
- Kiểm lúc khởi động: `ImproperlyConfigured`, câu nêu đủ các giá trị, không truy vấn.
- Kết nối mang `transaction_timeout` đúng cấu hình; transaction vượt giới hạn bị
  PostgreSQL ngắt, trừ khi nằm trong `long_transaction_timeout()`; sau khối thì giá trị
  cũ được trả lại; trong transaction thật thì `RuntimeError`.
- Các đường dài thật sự chạy dưới giới hạn dài: xuất báo cáo, `seed_demo` (hai
  nhánh), `run_history`, `migrate`.
- `settled_until`.
"""

from __future__ import annotations

import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management import get_commands
from django.core.management import load_command_class
from django.core.management.commands.migrate import Command as DjangoMigrate
from django.db import DatabaseError
from django.db import connection
from django.db import connections
from django.db import transaction
from django.test import override_settings

from mis.common import history
from mis.common import services
from mis.common import settle
from mis.common.management.commands import migrate as mis_migrate
from mis.common.rules.settle import MAX_WINDOW_SECONDS
from mis.common.rules.settle import PG_INT_MAX
from mis.common.rules.settle import SETTLE_MARGIN_SECONDS
from mis.common.rules.settle import merge_pg_options
from mis.common.rules.settle import settle_window_problems
from mis.common.settle import long_transaction_timeout
from mis.common.settle import settled_until
from mis.reporting import export
from mis.reporting.apps import check_settle_window

T = datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
# Giá trị mặc định của các setting (config/settings/base.py).
SETTLE_S = 600
UNDO_S = 300
TIMEOUT_MS = 60000
LONG_MS = 3_600_000
# Giới hạn nhỏ đặt trên phiên trong test, và thời gian ngủ vượt giới hạn đó.
SHORT_TIMEOUT = "200ms"
SLEEP_SECONDS = 0.5
DEMO_PASSWORD = "Mat-khau-demo-1"  # noqa: S105 (mật khẩu test)


class StopHereError(Exception):
    """Dừng đường dài ngay sau khi đã ghi lại giới hạn đang áp."""


def _show() -> str:
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_timeout")
        return cursor.fetchone()[0]


def _set_session(value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('transaction_timeout', %s, false)", [value])


def _sleep_in_transaction() -> None:
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_sleep(%s)", [SLEEP_SECONDS])


def _session_ms() -> int:
    """`transaction_timeout` của phiên, theo mili giây (`pg_settings` trả số và đơn vị
    gốc; `SHOW` trả dạng rút gọn như `1min`)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT setting, unit FROM pg_settings WHERE name = 'transaction_timeout'",
        )
        value, unit = cursor.fetchone()
    assert unit == "ms"
    return int(value)


# ------------------------------------------------------------------------------------
# Luật thuần.
# ------------------------------------------------------------------------------------


def test_default_settings_are_valid() -> None:
    assert settings.MIS_SETTLE_WINDOW_SECONDS == SETTLE_S
    assert settings.MIS_UNDO_WINDOW_SECONDS == UNDO_S
    assert settings.MIS_TRANSACTION_TIMEOUT_MS == TIMEOUT_MS
    assert settings.MIS_LONG_TRANSACTION_TIMEOUT_MS == LONG_MS
    assert settle_window_problems(SETTLE_S, UNDO_S, TIMEOUT_MS, LONG_MS) == []
    check_settle_window()


def test_settle_too_small_names_the_values_and_the_margin() -> None:
    problems = settle_window_problems(300, 300, 60000)
    assert len(problems) == 1
    assert "300 giây" in problems[0]
    assert "60000 mili giây" in problems[0]
    assert f"dự trữ {SETTLE_MARGIN_SECONDS} giây" in problems[0]
    assert "ít nhất 420 giây" in problems[0]


def test_timeout_is_rounded_up_and_the_margin_is_added() -> None:
    assert settle_window_problems(421, 300, 60001) == []
    assert settle_window_problems(420, 300, 60001) != []
    assert settle_window_problems(420, 300, 60000) == []
    assert settle_window_problems(419, 300, 60000) != []


@pytest.mark.parametrize(
    ("values", "name"),
    [
        ((600, 300, 0), "MIS_TRANSACTION_TIMEOUT_MS"),
        ((600, 0, 60000), "MIS_UNDO_WINDOW_SECONDS"),
        ((0, 300, 60000), "MIS_SETTLE_WINDOW_SECONDS"),
        ((600, -1, 60000), "MIS_UNDO_WINDOW_SECONDS"),
        ((600, 300, True), "MIS_TRANSACTION_TIMEOUT_MS"),
        ((600.0, 300, 60000), "MIS_SETTLE_WINDOW_SECONDS"),
        ((600, "300", 60000), "MIS_UNDO_WINDOW_SECONDS"),
        ((600, 300, PG_INT_MAX + 1), "MIS_TRANSACTION_TIMEOUT_MS"),
        ((MAX_WINDOW_SECONDS + 1, 300, 60000), "MIS_SETTLE_WINDOW_SECONDS"),
        ((600, MAX_WINDOW_SECONDS + 1, 60000), "MIS_UNDO_WINDOW_SECONDS"),
        ((600, 300, 60000, 0), "MIS_LONG_TRANSACTION_TIMEOUT_MS"),
        ((600, 300, 60000, PG_INT_MAX + 1), "MIS_LONG_TRANSACTION_TIMEOUT_MS"),
    ],
)
def test_bad_values_are_rejected(values: tuple[object, ...], name: str) -> None:
    problems = settle_window_problems(*values)  # type: ignore[arg-type]
    assert len(problems) == 1
    assert problems[0].startswith(name)


def test_upper_bounds_are_inclusive() -> None:
    assert settle_window_problems(MAX_WINDOW_SECONDS, 300, 60000, PG_INT_MAX) == []
    assert settle_window_problems(MAX_WINDOW_SECONDS, 300, PG_INT_MAX, PG_INT_MAX) == []


def test_long_timeout_shorter_than_the_normal_one_is_rejected() -> None:
    problems = settle_window_problems(600, 300, 60000, 59999)
    assert len(problems) == 1
    assert problems[0].startswith("MIS_LONG_TRANSACTION_TIMEOUT_MS (59999")
    assert settle_window_problems(600, 300, 60000, 60000) == []


def test_several_bad_values_are_all_reported() -> None:
    problems = settle_window_problems(0, 0, 0, 0)
    assert [problem.split(" ", 1)[0] for problem in problems] == [
        "MIS_SETTLE_WINDOW_SECONDS",
        "MIS_UNDO_WINDOW_SECONDS",
        "MIS_TRANSACTION_TIMEOUT_MS",
        "MIS_LONG_TRANSACTION_TIMEOUT_MS",
    ]


def test_cabin_undo_window_must_be_shorter_than_the_server_window() -> None:
    """Story 4.11: nút Hoàn tác của cabin hiện ngắn hơn cửa sổ hoàn tác của server."""
    assert settle_window_problems(600, 300, 60000, LONG_MS, 5) == []
    assert settle_window_problems(600, 300, 60000, LONG_MS, 299) == []
    problems = settle_window_problems(600, 300, 60000, LONG_MS, 300)
    assert problems == [
        (
            "MIS_CABIN_UNDO_SECONDS (300 giây) phải nhỏ hơn MIS_UNDO_WINDOW_SECONDS "
            "(300 giây)."
        ),
    ]
    bad = settle_window_problems(600, 300, 60000, LONG_MS, 0)
    assert len(bad) == 1
    assert bad[0].startswith("MIS_CABIN_UNDO_SECONDS")


def test_startup_check_refuses_a_cabin_undo_window_too_long() -> None:
    with (
        override_settings(MIS_CABIN_UNDO_SECONDS=UNDO_S),
        pytest.raises(ImproperlyConfigured) as raised,
    ):
        check_settle_window()
    assert f"MIS_CABIN_UNDO_SECONDS={UNDO_S}" in str(raised.value)
    assert settings.MIS_CABIN_UNDO_SECONDS == 5  # noqa: PLR2004


def test_gate_undo_window_must_be_shorter_than_the_server_window() -> None:
    """Story 5.11: nút Hoàn tác ở G3 hiện ngắn hơn cửa sổ hoàn tác của server."""
    assert settle_window_problems(600, 300, 60000, LONG_MS, 5, 5) == []
    assert settle_window_problems(600, 300, 60000, LONG_MS, 5, 299) == []
    problems = settle_window_problems(600, 300, 60000, LONG_MS, 5, 300)
    assert problems == [
        (
            "MIS_GATE_UNDO_SECONDS (300 giây) phải nhỏ hơn MIS_UNDO_WINDOW_SECONDS "
            "(300 giây)."
        ),
    ]
    bad = settle_window_problems(600, 300, 60000, LONG_MS, 5, 0)
    assert len(bad) == 1
    assert bad[0].startswith("MIS_GATE_UNDO_SECONDS")


def test_startup_check_refuses_a_gate_undo_window_too_long() -> None:
    with (
        override_settings(MIS_GATE_UNDO_SECONDS=UNDO_S),
        pytest.raises(ImproperlyConfigured) as raised,
    ):
        check_settle_window()
    assert f"MIS_GATE_UNDO_SECONDS={UNDO_S}" in str(raised.value)
    assert settings.MIS_GATE_UNDO_SECONDS == 5  # noqa: PLR2004


def test_merge_pg_options_keeps_existing_options() -> None:
    assert (
        merge_pg_options("-c statement_timeout=5000", 60000)
        == "-c statement_timeout=5000 -c transaction_timeout=60000"
    )


@pytest.mark.parametrize("existing", ["", "   "])
def test_merge_pg_options_without_existing_options_gives_only_the_flag(
    existing: str,
) -> None:
    assert merge_pg_options(existing, 60000) == "-c transaction_timeout=60000"


# ------------------------------------------------------------------------------------
# Kiểm lúc khởi động.
# ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settle_s", "undo_s", "timeout_ms", "long_ms"),
    [(300, 300, 60000, LONG_MS), (600, 300, 0, LONG_MS), (600, 300, 60000, 1000)],
)
@pytest.mark.django_db
def test_startup_check_names_every_value_without_querying(
    settle_s: int,
    undo_s: int,
    timeout_ms: int,
    long_ms: int,
    django_assert_num_queries,
) -> None:
    with (
        override_settings(
            MIS_SETTLE_WINDOW_SECONDS=settle_s,
            MIS_UNDO_WINDOW_SECONDS=undo_s,
            MIS_TRANSACTION_TIMEOUT_MS=timeout_ms,
            MIS_LONG_TRANSACTION_TIMEOUT_MS=long_ms,
        ),
        django_assert_num_queries(0),
        pytest.raises(ImproperlyConfigured) as raised,
    ):
        check_settle_window()
    message = str(raised.value)
    assert f"MIS_SETTLE_WINDOW_SECONDS={settle_s}" in message
    assert f"MIS_UNDO_WINDOW_SECONDS={undo_s}" in message
    assert f"MIS_TRANSACTION_TIMEOUT_MS={timeout_ms}" in message
    assert f"MIS_LONG_TRANSACTION_TIMEOUT_MS={long_ms}" in message


def test_reporting_ready_runs_the_startup_check() -> None:
    from mis.reporting import apps as reporting_apps  # noqa: PLC0415

    config = reporting_apps.ReportingConfig.__new__(reporting_apps.ReportingConfig)
    with (
        mock.patch.object(reporting_apps, "check_settle_window") as check,
        mock.patch("mis.common.tasks.register", return_value=lambda handler: handler),
    ):
        config.ready()
    check.assert_called_once_with()


# ------------------------------------------------------------------------------------
# settled_until.
# ------------------------------------------------------------------------------------


def test_settled_until_subtracts_settle_window() -> None:
    assert settled_until(T) == T - timedelta(seconds=SETTLE_S)
    with override_settings(MIS_SETTLE_WINDOW_SECONDS=900):
        assert settled_until(T) == T - timedelta(seconds=900)


def test_settled_until_defaults_to_system_clock() -> None:
    with mock.patch.object(settle.clock, "now", return_value=T):
        assert settled_until() == T - timedelta(seconds=SETTLE_S)


# ------------------------------------------------------------------------------------
# transaction_timeout trên kết nối và long_transaction_timeout.
# ------------------------------------------------------------------------------------


def test_database_options_carry_the_configured_timeout() -> None:
    options = settings.DATABASES["default"]["OPTIONS"]["options"]
    assert options.endswith(
        f"-c transaction_timeout={settings.MIS_TRANSACTION_TIMEOUT_MS}",
    )


@pytest.mark.django_db
def test_test_connection_has_the_configured_timeout() -> None:
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_postgres_ends_a_transaction_that_runs_too_long() -> None:
    _set_session(SHORT_TIMEOUT)
    try:
        with pytest.raises(DatabaseError):
            _sleep_in_transaction()
    finally:
        # PostgreSQL ngắt cả phiên: kết nối mới mang lại giá trị cấu hình.
        connection.close()
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_long_timeout_lets_it_finish_then_restores() -> None:
    _set_session(SHORT_TIMEOUT)
    try:
        with long_transaction_timeout():
            assert _session_ms() == settings.MIS_LONG_TRANSACTION_TIMEOUT_MS
            _sleep_in_transaction()
        assert _show() == SHORT_TIMEOUT
    finally:
        connection.close()


@pytest.mark.django_db(transaction=True)
def test_long_timeout_is_still_finite() -> None:
    with override_settings(MIS_LONG_TRANSACTION_TIMEOUT_MS=200):
        try:
            with long_transaction_timeout(), pytest.raises(DatabaseError):
                _sleep_in_transaction()
        finally:
            connection.close()
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_inside_a_real_transaction_is_refused_without_changing_anything() -> None:
    with transaction.atomic():
        with (
            pytest.raises(RuntimeError, match="ngoài transaction"),
            long_transaction_timeout(),
        ):
            pytest.fail("không được chạy khối")
        assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_an_interrupt_in_the_block_still_restores() -> None:
    with pytest.raises(KeyboardInterrupt), long_transaction_timeout():
        raise KeyboardInterrupt
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_connection_closed_inside_the_block_reconnects_with_configured_value() -> None:
    with long_transaction_timeout():
        connection.close()
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db(transaction=True)
def test_session_killed_inside_the_block_is_dropped_without_raising(caplog) -> None:
    """Phiên bị ngắt từ bên ngoài (Django chưa biết): trả lại lỗi, khối không ném lỗi
    mà bỏ kết nối; kết nối mới mang giá trị cấu hình."""
    other = connections.create_connection("default")
    try:
        with (
            caplog.at_level(logging.WARNING, logger=settle.__name__),
            long_transaction_timeout(),
        ):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                (pid,) = cursor.fetchone()
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_terminate_backend(%s, 5000)", [pid])
                assert cursor.fetchone()[0] is True
    finally:
        other.close()
    assert "Không trả lại được transaction_timeout" in caplog.text
    assert connection.connection is None
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


# ------------------------------------------------------------------------------------
# Các đường dài chạy dưới giới hạn dài (xóa lớp bọc thì các test này hỏng).
# ------------------------------------------------------------------------------------


def _record_then(seen: list[int], result: object = None):
    def step(*_args: object, **_kwargs: object) -> object:
        seen.append(_session_ms())
        if isinstance(result, type) and issubclass(result, BaseException):
            raise result
        return result

    return step


@pytest.mark.django_db
def test_report_export_runs_under_the_long_timeout() -> None:
    seen: list[int] = []
    with mock.patch.object(export, "_run_report_export", _record_then(seen, {})):
        assert export.run_report_export(mock.sentinel.ctx) == {}
    assert seen == [settings.MIS_LONG_TRANSACTION_TIMEOUT_MS]
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db
def test_seed_demo_command_runs_under_the_long_timeout(settings, monkeypatch) -> None:
    settings.DEBUG = True
    monkeypatch.setenv("MIS_DEMO_PASSWORD", DEMO_PASSWORD)
    seen: list[int] = []
    with mock.patch.object(services, "seed_demo", _record_then(seen, [])):
        call_command("seed_demo", stdout=StringIO())
    assert seen == [settings.MIS_LONG_TRANSACTION_TIMEOUT_MS]
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db
def test_seed_demo_history_runs_under_the_long_timeout(settings, monkeypatch) -> None:
    """Nhánh `--history` của lệnh đi qua `run_history`, nơi đặt giới hạn dài."""
    settings.DEBUG = True
    monkeypatch.setenv("MIS_DEMO_PASSWORD", DEMO_PASSWORD)
    seen: list[int] = []
    with (
        mock.patch.object(services, "seed_demo", _record_then(seen, StopHereError)),
        pytest.raises(StopHereError),
    ):
        call_command("seed_demo", "--history", "1", stdout=StringIO())
    assert seen == [settings.MIS_LONG_TRANSACTION_TIMEOUT_MS]
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db
def test_run_history_runs_under_the_long_timeout() -> None:
    seen: list[int] = []
    with (
        mock.patch.object(services, "seed_demo", _record_then(seen, StopHereError)),
        pytest.raises(StopHereError),
    ):
        history.run_history(
            days=1,
            scale=0.2,
            parts=(),
            options=services.SeedOptions(demo_password=DEMO_PASSWORD),
            history_flows=(),
        )
    assert seen == [settings.MIS_LONG_TRANSACTION_TIMEOUT_MS]
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS


@pytest.mark.django_db
def test_migrate_resolves_to_the_mis_command_and_runs_under_the_long_timeout() -> None:
    assert get_commands()["migrate"] == "mis.common"
    assert isinstance(load_command_class("mis.common", "migrate"), mis_migrate.Command)
    seen: list[int] = []
    with mock.patch.object(DjangoMigrate, "handle", _record_then(seen)):
        call_command("migrate", verbosity=0)
    assert seen == [settings.MIS_LONG_TRANSACTION_TIMEOUT_MS]
    assert _session_ms() == settings.MIS_TRANSACTION_TIMEOUT_MS
