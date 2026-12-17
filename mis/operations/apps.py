from django.apps import AppConfig


class OperationsConfig(AppConfig):
    name = "mis.operations"
    label = "operations"
    verbose_name = "Tác nghiệp"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.operations import services  # noqa: PLC0415
        from mis.operations.imports import VESSEL_VISITS  # noqa: PLC0415
        from mis.operations.vessel_list_imports import DISCHARGE_LIST  # noqa: PLC0415
        from mis.operations.vessel_list_imports import LOAD_LIST  # noqa: PLC0415
        from mis.optimization import realtime  # noqa: PLC0415
        from mis.optimization.rules.job import SubjectKind  # noqa: PLC0415

        # Story 2.10 phần B: import tàu/chuyến qua pipeline import chung.
        imports.register(VESSEL_VISITS)
        # Story 6.1 phần A: import danh sách dỡ/xếp, lập kế hoạch tàu.
        imports.register(DISCHARGE_LIST)
        imports.register(LOAD_LIST)
        # Story 5.2 phần B: `worker-realtime` áp dụng job có chủ thể là lệnh tác nghiệp
        # qua `operations.services.apply_job`; áp dụng lỗi quá số lần thì bỏ cuộc qua
        # `give_up_job` (retro Epic 5 A4).
        realtime.register(
            SubjectKind.ORDER,
            realtime.Applier(
                containers=services.placement_containers,
                apply=services.apply_job,
                give_up=services.give_up_job,
            ),
        )
        # Story 6.2 phần A: job `VESSEL_BATCH` của kế hoạch tàu, qua
        # `operations.services.apply_vessel_plan_job`.
        realtime.register(
            SubjectKind.VESSEL_PLAN,
            realtime.Applier(
                containers=services.vessel_plan_containers,
                apply=services.apply_vessel_plan_job,
                give_up=services.give_up_vessel_plan_job,
            ),
        )
        # Story 6.5 phần A: quét định kỳ lệnh xếp tàu và lệnh lấy ra (`YARD_OUT`, retro
        # Epic 5 F3(a)) bị giữ hay bị đè đã hết vướng, cả khi đã tạm dừng (retro Epic 6
        # B3, B4); lệnh bị đè (cả lệnh dời) mà lần đảo trước thất bại thì thử lại.
        realtime.register_sweep(
            services.HELD_LOADS_SWEEP,
            services.sweep_held_loads,
            "MIS_HELD_RELEASE_SWEEP_SECONDS",
        )
