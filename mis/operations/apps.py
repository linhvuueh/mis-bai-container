from django.apps import AppConfig


class OperationsConfig(AppConfig):
    name = "mis.operations"
    label = "operations"
    verbose_name = "Tác nghiệp"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.operations.imports import VESSEL_VISITS  # noqa: PLC0415

        # Story 2.10 phần B: import tàu/chuyến qua pipeline import chung.
        imports.register(VESSEL_VISITS)
