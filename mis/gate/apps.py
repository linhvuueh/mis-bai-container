from django.apps import AppConfig


class GateConfig(AppConfig):
    name = "mis.gate"
    label = "gate"
    verbose_name = "Cổng"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.gate.imports import CUSTOMS_STATUS  # noqa: PLC0415

        # Story 3.5 phần A: import cờ hải quan qua pipeline import chung.
        imports.register(CUSTOMS_STATUS)
