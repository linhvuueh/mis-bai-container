from django.apps import AppConfig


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
