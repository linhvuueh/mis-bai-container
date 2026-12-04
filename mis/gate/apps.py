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
        from mis.gate.services import complete_gate_in  # noqa: PLC0415
        from mis.gate.services import gate_in_lock_timeout_ms  # noqa: PLC0415
        from mis.gate.services import purge_unconfirmed_photos  # noqa: PLC0415
        from mis.operations import services as operations_services  # noqa: PLC0415

        # Story 3.5 phần A: import cờ hải quan qua pipeline import chung.
        imports.register(CUSTOMS_STATUS)
        # Story 5.3 phần A: worker-tasks xóa ảnh gate chưa xác nhận quá hạn.
        purges.register(PHOTO_PURGE)(purge_unconfirmed_photos)
        # Story 5.4 phần A: worker-realtime áp dụng job GATE_ORDER qua
        # `complete_gate_in` (`gate` không import `optimization`: đăng ký qua
        # `operations`).
        operations_services.register_gate_order_applier(complete_gate_in)
        # Setting lock_timeout sai (0, số âm) thì dừng ngay lúc khởi động.
        gate_in_lock_timeout_ms()
