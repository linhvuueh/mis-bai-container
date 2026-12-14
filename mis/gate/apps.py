from django.apps import AppConfig

# Tên việc dọn ảnh gate trong `common.purges` (log của worker-tasks ghi theo tên này).
PHOTO_PURGE = "gate_photos"
# Tên việc dọn dữ liệu cá nhân của lượt xe quá hạn (story 5.10 phần A).
PERSONAL_DATA_PURGE = "gate_personal_data"


class GateConfig(AppConfig):
    name = "mis.gate"
    label = "gate"
    verbose_name = "Cổng"

    def ready(self) -> None:
        from mis.common import imports  # noqa: PLC0415
        from mis.common import purges  # noqa: PLC0415
        from mis.gate.imports import CUSTOMS_STATUS  # noqa: PLC0415
        from mis.gate.services import complete_gate_in  # noqa: PLC0415
        from mis.gate.services import count_open_visit_transactions  # noqa: PLC0415
        from mis.gate.services import gate_in_lock_timeout_ms  # noqa: PLC0415
        from mis.gate.services import give_up_gate_in  # noqa: PLC0415
        from mis.gate.services import purge_personal_data  # noqa: PLC0415
        from mis.gate.services import purge_unconfirmed_photos  # noqa: PLC0415
        from mis.operations import services as operations_services  # noqa: PLC0415

        # Story 3.5 phần A: import cờ hải quan qua pipeline import chung.
        imports.register(CUSTOMS_STATUS)
        # Story 5.3 phần A: worker-tasks xóa ảnh gate chưa xác nhận quá hạn.
        purges.register(PHOTO_PURGE)(purge_unconfirmed_photos)
        # Story 5.10 phần A: worker-tasks dọn biển số, tên tài xế, ảnh của lượt xe quá
        # MIS_GATE_PERSONAL_DATA_RETENTION_DAYS ngày (AD-21).
        purges.register(PERSONAL_DATA_PURGE)(purge_personal_data)
        # Story 5.4 phần A: worker-realtime áp dụng job GATE_ORDER qua
        # `complete_gate_in` (`gate` không import `optimization`: đăng ký qua
        # `operations`). Áp dụng lỗi quá số lần thì bỏ cuộc qua `give_up_gate_in`
        # (retro Epic 5 A4).
        operations_services.register_gate_order_applier(
            complete_gate_in,
            give_up_gate_in,
        )
        # Story 6.6 phần B: hủy chuyến đếm giao dịch cổng đang mở của chuyến.
        operations_services.register_open_gate_counter(count_open_visit_transactions)
        # Setting lock_timeout sai (0, số âm) thì dừng ngay lúc khởi động.
        gate_in_lock_timeout_ms()
