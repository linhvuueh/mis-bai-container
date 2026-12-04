from django.apps import AppConfig

# Tên việc dọn ảnh gate trong `common.purges` (log của worker-tasks ghi theo tên này).
PHOTO_PURGE = "gate_photos"


class GateConfig(AppConfig):
    name = "mis.gate"
    label = "gate"
    verbose_name = "Cổng"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.common import purges  # noqa: PLC0415
        from mis.gate.imports import CUSTOMS_STATUS  # noqa: PLC0415
        from mis.gate.services import purge_unconfirmed_photos  # noqa: PLC0415

        # Story 3.5 phần A: import cờ hải quan qua pipeline import chung.
        imports.register(CUSTOMS_STATUS)
        # Story 5.3 phần A: worker-tasks xóa ảnh gate chưa xác nhận quá hạn.
        purges.register(PHOTO_PURGE)(purge_unconfirmed_photos)
