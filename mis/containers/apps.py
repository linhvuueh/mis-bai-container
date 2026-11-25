from django.apps import AppConfig


class ContainersConfig(AppConfig):
    name = "mis.containers"
    label = "containers"
    verbose_name = "Container"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.containers.imports import CONTAINERS  # noqa: PLC0415

        # Story 2.11 phần A: import container qua pipeline import chung.
        imports.register(CONTAINERS)
