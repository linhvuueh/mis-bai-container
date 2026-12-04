from django.apps import AppConfig


class OperationsConfig(AppConfig):
    name = "mis.operations"
    label = "operations"
    verbose_name = "Tác nghiệp"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.operations import services  # noqa: PLC0415
        from mis.operations.imports import VESSEL_VISITS  # noqa: PLC0415
        from mis.optimization import realtime  # noqa: PLC0415
        from mis.optimization.rules.job import SubjectKind  # noqa: PLC0415

        # Story 2.10 phần B: import tàu/chuyến qua pipeline import chung.
        imports.register(VESSEL_VISITS)
        # Story 5.2 phần B: `worker-realtime` áp dụng job có chủ thể là lệnh tác nghiệp
        # qua `operations.services.apply_job`.
        realtime.register(
            SubjectKind.ORDER,
            realtime.Applier(
                containers=services.placement_containers,
                apply=services.apply_job,
            ),
        )
