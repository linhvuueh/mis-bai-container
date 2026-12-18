from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from mis.common.rules.settle import settle_window_problems


def check_settle_window() -> None:
    """Story 8.6 phần A: cửa sổ ổn định / hoàn tác / timeout (thường và dài) sai thì
    dừng khởi động (`ImproperlyConfigured`, câu nêu đủ các giá trị). Story 4.11 và
    5.11: cửa sổ nút Hoàn tác của cabin và của G3 phải nhỏ hơn cửa sổ hoàn tác của
    server. Không truy vấn CSDL."""
    settle_s = settings.MIS_SETTLE_WINDOW_SECONDS
    undo_s = settings.MIS_UNDO_WINDOW_SECONDS
    timeout_ms = settings.MIS_TRANSACTION_TIMEOUT_MS
    long_ms = settings.MIS_LONG_TRANSACTION_TIMEOUT_MS
    cabin_undo_s = settings.MIS_CABIN_UNDO_SECONDS
    gate_undo_s = settings.MIS_GATE_UNDO_SECONDS
    problems = settle_window_problems(
        settle_s,
        undo_s,
        timeout_ms,
        long_ms,
        cabin_undo_s,
        gate_undo_s,
    )
    if problems:
        msg = (
            "Cấu hình cửa sổ ổn định sai (MIS_SETTLE_WINDOW_SECONDS="
            f"{settle_s!r}, MIS_UNDO_WINDOW_SECONDS={undo_s!r}, "
            f"MIS_TRANSACTION_TIMEOUT_MS={timeout_ms!r}, "
            f"MIS_LONG_TRANSACTION_TIMEOUT_MS={long_ms!r}, "
            f"MIS_CABIN_UNDO_SECONDS={cabin_undo_s!r}, "
            f"MIS_GATE_UNDO_SECONDS={gate_undo_s!r}): {' '.join(problems)}"
        )
        raise ImproperlyConfigured(msg)


class ReportingConfig(AppConfig):
    name = "mis.reporting"
    label = "reporting"
    verbose_name = "Báo cáo"

    def ready(self) -> None:
        # Việc nền xuất báo cáo Excel/PDF (story 8.3 phần B), chạy trên `worker-tasks`.
        from mis.common import tasks  # noqa: PLC0415 (nạp khi app sẵn sàng)
        from mis.reporting import export  # noqa: PLC0415 (nạp khi app sẵn sàng)
        from mis.reporting.rules.export import REPORT_EXPORT_TASK  # noqa: PLC0415

        tasks.register(REPORT_EXPORT_TASK)(export.run_report_export)
        # AD-10: SETTLE_WINDOW ≥ UNDO_WINDOW + transaction_timeout; AD-11: cửa sổ
        # hoàn tác của cabin và của G3 < UNDO_WINDOW.
        check_settle_window()
