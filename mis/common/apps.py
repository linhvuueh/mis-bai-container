from django.apps import AppConfig


class CommonConfig(AppConfig):
    name = "mis.common"
    label = "common"
    verbose_name = "Dùng chung"

    def ready(self) -> None:
        from django.contrib.auth.signals import user_logged_in  # noqa: PLC0415

        from mis.common import purges  # noqa: PLC0415
        from mis.common import worker  # noqa: PLC0415
        from mis.common.imports import pipeline  # noqa: PLC0415

        # Story 2.10 phần B: hai pha của pipeline import chạy như hai việc nền.
        pipeline.register_tasks()
        # Story 5.10 phần A: worker-tasks xóa file kết quả của việc nền quá hạn.
        purges.register(worker.TASK_FILE_PURGE)(worker.purge_task_files)

        # AD-17: phiên mới có mốc hoạt động ngay lúc đăng nhập (allauth, admin, cả
        # Client.force_login trong test), để phiên chỉ nhận request poll vẫn hết hạn.
        user_logged_in.connect(
            record_login_activity,
            dispatch_uid="mis.common.record_login_activity",
        )


def record_login_activity(sender, request, user, **kwargs) -> None:
    from mis.common.services import record_activity  # noqa: PLC0415

    session = getattr(request, "session", None)
    if session is not None:
        record_activity(session)
