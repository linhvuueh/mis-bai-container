from django.apps import AppConfig


class YardConfig(AppConfig):
    name = "mis.yard"
    label = "yard"
    verbose_name = "Bãi"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.yard.imports import YARD_INVENTORY  # noqa: PLC0415

        # Story 2.11 phần B: import tồn bãi ban đầu qua pipeline import chung.
        imports.register(YARD_INVENTORY)
