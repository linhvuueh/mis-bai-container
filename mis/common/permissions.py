"""Ma trận quyền của API nội bộ (AD-18, NFR-07): chép PRD §6, tra theo operation_id.

MỖI API MỚI của NinjaAPI nội bộ (`config/api.py`) PHẢI thêm đúng một dòng vào
`PERMISSIONS`, lấy theo cột vai trò của FR tương ứng trong bảng "Ma trận quyền"
ở PRD §6. Giá trị của dòng là một trong hai:
- `PUBLIC`: gọi được khi chưa đăng nhập;
- một tập `Role`: chỉ các vai trò này được gọi, vai trò khác nhận 403
  `PERMISSION_DENIED`.

Operation không có dòng bị từ chối (403) với mọi vai trò, và test
`mis/common/tests/test_permissions.py` fail, nêu tên operation thiếu dòng hoặc
dòng thừa. Phạm vi "(r)" (chỉ dữ liệu của doanh nghiệp mình / RTG mình) không nằm
ở đây: services lọc theo tác nhân.

Python thuần, không import django, để `rules/` cũng dùng được. `common` không
import `identity`: nơi gọi đọc vai trò của user bằng `getattr(user, "role", None)`.
Kiểm quyền lúc chạy nằm ở `mis/common/auth.py`; `GET /api/me` trả
`permissions_for(role)`.
"""

from __future__ import annotations

from enum import Enum
from typing import Final

from mis.common.roles import Role


class Public(Enum):
    """Dòng công khai: không cần đăng nhập."""

    PUBLIC = "PUBLIC"


PUBLIC: Final = Public.PUBLIC
ALL_ROLES: Final = frozenset(Role)

type Rule = Public | frozenset[Role]

# operation_id -> PUBLIC hoặc tập vai trò được gọi. Dict literal: ruff (F601, chạy trong
# pre-commit và CI) báo khi một operation_id được khai hai lần.
PERMISSIONS: dict[str, Rule] = {
    # Cấu hình runtime SPA đọc trước khi đăng nhập (ngưỡng phiên, luật mật khẩu).
    "get_meta": PUBLIC,
    # AD-12 (NFR-14): tuổi heartbeat của worker cho công cụ giám sát, không cần đăng
    # nhập; chỉ đọc, không có dữ liệu nghiệp vụ.
    "get_health": PUBLIC,
    # FR-22 (áp dụng cho mọi vai trò): người dùng đang đăng nhập, vai trò, quyền.
    "get_me": ALL_ROLES,
    # FR-22, FR-23: đặt mật khẩu mới ở lần đăng nhập đầu.
    "set_initial_password": ALL_ROLES,
    # NFR-07, AD-17 (mọi vai trò): hạn phiên cho bộ theo dõi phiên; gia hạn phiên (nút
    # "Gia hạn", heartbeat màn hiện trường).
    "get_session": ALL_ROLES,
    "extend_session": ALL_ROLES,
    # FR-24 (PRD §6, NFR-09): xem nhật ký kiểm toán, chỉ đọc.
    "list_audit_entries": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    # FR-22, FR-23 (PRD §6): xem, tạo, sửa tài khoản; chỉ Điều độ/Quản trị.
    "list_accounts": frozenset({Role.DISPATCHER_ADMIN}),
    "get_account": frozenset({Role.DISPATCHER_ADMIN}),
    "create_account": frozenset({Role.DISPATCHER_ADMIN}),
    "update_account": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-23 (PRD §6): khóa, mở khóa, đặt lại mật khẩu tài khoản; chỉ Điều độ/Quản trị.
    "lock_account": frozenset({Role.DISPATCHER_ADMIN}),
    "unlock_account": frozenset({Role.DISPATCHER_ADMIN}),
    "reset_account_password": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-28 (PRD §6; story 7.1 phần A): xem, cấp, thu hồi API key cho hệ thống ngoài
    # (màn D12); chỉ Điều độ/Quản trị.
    "list_api_keys": frozenset({Role.DISPATCHER_ADMIN}),
    "issue_api_key": frozenset({Role.DISPATCHER_ADMIN}),
    "revoke_api_key": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-02 (PRD §6): xem cấu hình bãi (Điều độ/Quản trị, Quản lý); nạp cấu hình mặc
    # định và sửa bố cục block chỉ Điều độ/Quản trị.
    "list_blocks": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "load_default_blocks": frozenset({Role.DISPATCHER_ADMIN}),
    "update_block_layout": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-03 (PRD §6): xem thiết bị (Điều độ/Quản trị, Quản lý, Lái RTG (r)); thêm, sửa
    # mã, đổi trạng thái, gán block cho RTG chỉ Điều độ/Quản trị. Lái RTG chỉ đọc RTG
    # của mình, tức RTG trong phân công của ca hiện tại (story 4.1;
    # `operations.services` lọc, RTG khác là 404).
    "list_equipment": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
    ),
    "get_equipment": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
    ),
    "create_equipment": frozenset({Role.DISPATCHER_ADMIN}),
    "update_equipment": frozenset({Role.DISPATCHER_ADMIN}),
    "set_equipment_status": frozenset({Role.DISPATCHER_ADMIN}),
    "assign_rtg_blocks": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-01 (PRD §6): xem tàu/chuyến (Khách hàng, GATE, Điều độ/Quản trị, Quản lý);
    # thêm, sửa chỉ Điều độ/Quản trị. Lái RTG không có quyền.
    "list_vessel_visits": frozenset(
        {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
    ),
    "create_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
    "update_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-09 (PRD §6): đọc sơ đồ bãi (tổng quan D1, story 2.7): Điều độ/Quản trị, Quản
    # lý, GATE, Lái RTG. Chỉ đọc.
    "get_yard_overview": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
    ),
    # FR-09 (PRD §6): đọc sơ đồ bãi (dải bay và mặt cắt D2, story 2.8): cùng bốn vai
    # trò. Chỉ đọc.
    "get_yard_block": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
    ),
    "get_yard_bay": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
    ),
    # FR-18 (PRD §6): tra cứu container và vòng đời (danh sách có lọc, chi tiết theo
    # số; màn D7, story 2.9): Điều độ/Quản trị, Quản lý, GATE. Chỉ đọc.
    "list_containers": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE}),
    "get_container": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE}),
    # FR-25 (PRD §6): import dữ liệu nền (màn D8, story 2.10) và import cờ hải quan
    # (màn G6, story 3.5): Điều độ/Quản trị và GATE. Liệt kê loại import, tải file mẫu,
    # tải file lên (pha kiểm), xem một lần import, ghi các dòng hợp lệ, tải file dòng
    # lỗi. Điều độ/Quản trị dùng mọi loại; GATE chỉ loại CUSTOMS_STATUS: pipeline import
    # lọc theo vai trò (`ImportHandler.extra_roles`), loại khác 403 hoặc 404.
    "list_import_kinds": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    "download_import_template": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    "start_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    "get_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    "commit_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    "download_import_errors": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
    # FR-04, FR-05 (PRD §6): đăng ký giao dịch cổng, Khách hàng ghi (r): doanh nghiệp
    # lấy từ tài khoản đang đăng nhập (story 3.1). Xem giao dịch: Khách hàng (r, chỉ
    # doanh nghiệp mình; `gate.services` lọc), GATE, Điều độ/Quản trị, Quản lý. Lái
    # RTG không có quyền.
    "create_gate_transaction": frozenset({Role.CUSTOMER}),
    "list_gate_transactions": frozenset(
        {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
    ),
    "get_gate_transaction": frozenset(
        {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
    ),
    # FR-04 (PRD §6): duyệt hoặc từ chối (kèm lý do) giao dịch cổng (story 3.2): chỉ
    # GATE. Điều độ/Quản trị và Quản lý chỉ đọc giao dịch.
    "approve_gate_transaction": frozenset({Role.GATE}),
    "reject_gate_transaction": frozenset({Role.GATE}),
    # FR-08 (PRD §6): xem lượt xe theo mã `LX-` (màn K3, story 3.3): như xem giao dịch.
    # Khách hàng (r, chỉ lượt của doanh nghiệp mình; `gate.services` lọc), GATE, Điều
    # độ/Quản trị, Quản lý. Lái RTG không có quyền.
    "get_truck_visit": frozenset(
        {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
    ),
    # FR-05, FR-06 (PRD §6): đổi cờ hải quan và gỡ cảnh báo của container, kèm lý do
    # (story 3.4): GATE và Điều độ/Quản trị ghi. Quản lý chỉ xem (qua tra cứu
    # container); Khách hàng chỉ xem cờ qua giao dịch của doanh nghiệp mình; Lái RTG
    # không có quyền.
    "set_customs_status": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    "resolve_container_alert": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    # FR-23 (PRD §6; story 4.1 phần A): gán RTG theo ca và bỏ gán (kèm lý do) chỉ Điều
    # độ/Quản trị. Xem phân công: Điều độ/Quản trị, Quản lý, Lái RTG (r, chỉ phân công
    # của mình; `operations.services` lọc).
    "list_shift_assignments": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
    ),
    "assign_shift": frozenset({Role.DISPATCHER_ADMIN}),
    "remove_shift_assignment": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-10, FR-11 (PRD §6; story 4.3 phần A): bộ chọn ô (đánh giá một bay, một mã ô gõ
    # tay) và tạo lệnh dời container chỉ Điều độ/Quản trị.
    "list_transfer_slots": frozenset({Role.DISPATCHER_ADMIN}),
    "check_transfer_slot": frozenset({Role.DISPATCHER_ADMIN}),
    "create_transfer": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-11 (PRD §6; story 4.4 phần A): hàng đợi tác nghiệp. Điều độ/Quản trị, Quản lý,
    # GATE xem toàn bộ; Lái RTG (r, chỉ lệnh của RTG mình trong ca hiện tại;
    # `operations.services` lọc).
    "list_work_order_queue": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
    ),
    # FR-13, FR-14 (PRD §6; story 4.5 phần A): cabin RTG, chỉ Lái RTG (r: lệnh của RTG
    # trong phân công ca hiện tại; hoàn thành thêm người đã bấm Bắt đầu;
    # `operations.services` kiểm).
    "list_cabin_orders": frozenset({Role.RTG_OPERATOR}),
    "start_work_order": frozenset({Role.RTG_OPERATOR}),
    "complete_work_order": frozenset({Role.RTG_OPERATOR}),
    # Story 4.11 phần A (AD-11, UX-DR36): hoàn tác "Hoàn thành" ở cabin, chỉ Lái RTG (r:
    # chỉ người đã hoàn thành lệnh, trong cửa sổ hoàn tác; `operations.services` kiểm).
    "undo_work_order": frozenset({Role.RTG_OPERATOR}),
    # FR-15 (PRD §6; story 4.7 phần A): báo sự cố ở cabin chỉ Lái RTG (r: phân công ca
    # hiện tại trên RTG của lệnh, hoặc người đã bấm Bắt đầu; `operations.services`
    # kiểm). "Cần xử lý" (D1): Điều độ/Quản trị, Quản lý xem. Bộ chọn ô và "Chọn ô
    # mới" cho lệnh tạm dừng chỉ Điều độ/Quản trị.
    "report_incident": frozenset({Role.RTG_OPERATOR}),
    "list_attention": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "list_target_slots": frozenset({Role.DISPATCHER_ADMIN}),
    "check_target_slot": frozenset({Role.DISPATCHER_ADMIN}),
    "retarget_work_order": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-12c (PRD §6; story 4.8 phần A): chuyển RTG và hủy lệnh chỉ Điều độ/Quản trị;
    # "Đã xem" ô đích đổi chỉ Lái RTG (r: phân công ca hiện tại trên RTG của lệnh, hoặc
    # người đã bấm Bắt đầu; `operations.services` kiểm).
    "reassign_work_order": frozenset({Role.DISPATCHER_ADMIN}),
    "cancel_work_order": frozenset({Role.DISPATCHER_ADMIN}),
    "resume_work_order": frozenset({Role.DISPATCHER_ADMIN}),
    "ack_target_change": frozenset({Role.RTG_OPERATOR}),
    # FR-15 (PRD §6; story 4.9 phần A): sửa tồn bãi chỉ Điều độ/Quản trị.
    "correct_inventory": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-07 (PRD §6; story 5.1 phần A): chọn làn cổng đầu ca, lưu trong phiên; chỉ
    # GATE. Làn đang chọn đọc qua `get_me`.
    "select_gate_lane": frozenset({Role.GATE}),
    # Danh sách làn cho trang chọn làn (story 5.1 phần A); chỉ GATE.
    "list_gate_lanes": frozenset({Role.GATE}),
    # FR-07, NFR-17 (PRD §6; story 5.3 phần A): ảnh gate. Tải lên và xóa ảnh nháp chỉ
    # GATE; liệt kê ảnh của lượt và tải file ảnh: GATE, Điều độ/Quản trị (tải file ghi
    # nhật ký "xem đầy đủ"). Quản lý không thấy ảnh [GIẢ ĐỊNH]; Khách hàng, Lái RTG
    # không có quyền.
    "upload_gate_photo": frozenset({Role.GATE}),
    "delete_gate_photo": frozenset({Role.GATE}),
    "list_gate_photos": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    "download_gate_photo": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    # So biển số trên ảnh với biển số đã nhập ở bước Ảnh: kết quả có biển số đọc được
    # (dữ liệu cá nhân, NFR-17), chỉ GATE.
    "check_gate_plate": frozenset({Role.GATE}),
    # FR-07, FR-09 (PRD §6; story 5.4 phần A): xác nhận gate-in xe hạ hàng chỉ GATE;
    # xem trạng thái gate-in (G2 hỏi lặp tới khi có ô): GATE, Điều độ/Quản trị. Quản
    # lý, Khách hàng, Lái RTG không có quyền.
    "confirm_gate_in": frozenset({Role.GATE}),
    "get_gate_in_status": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    # FR-07 (PRD §6; story 5.5 phần A): lỗi ở làn cổng. "Cho xe chờ" và danh sách "Xe
    # đang chờ" của làn đang chọn chỉ GATE. "Bỏ" một lần thử: GATE, và Điều độ/Quản trị
    # trên thẻ "Ở làn cổng" của D1 (retro Epic 5 A1: dọn dòng của ca trước), Quản lý
    # không. Mục lần thử ở làn và cảnh báo mở của "Cần xử lý" (D1): Điều độ/Quản trị,
    # Quản lý, như `list_attention`.
    "hold_at_lane": frozenset({Role.GATE}),
    "list_waiting_lane_attempts": frozenset({Role.GATE}),
    "dismiss_lane_attempt": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
    "list_lane_and_alert_attention": frozenset(
        {Role.DISPATCHER_ADMIN, Role.MANAGER},
    ),
    # FR-07, FR-08 (PRD §6; story 5.8 phần A): gate-out chỉ GATE. Màn G4 đọc biển số
    # lúc gate-in (dữ liệu cá nhân, NFR-17), xác nhận gate-out và "Cho xe chờ" ở làn
    # OUT. Điều độ/Quản trị, Quản lý xem lượt xe ở D6 (hai dòng `..._monitor` bên dưới,
    # story 5.10), không qua đây.
    "get_gate_out_status": frozenset({Role.GATE}),
    "confirm_gate_out": frozenset({Role.GATE}),
    "hold_at_gate_out": frozenset({Role.GATE}),
    # FR-07, NFR-17 (PRD §6; story 5.10 phần A): lượt xe D6, Điều độ/Quản trị và Quản
    # lý. Danh sách không có dữ liệu cá nhân; chi tiết che biển số, ẩn tên tài xế và
    # ảnh với Quản lý (services che theo vai trò), Điều độ/Quản trị nhận đầy đủ và lần
    # mở ghi nhật ký "xem đầy đủ".
    "list_truck_visits_monitor": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "get_truck_visit_monitor": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    # Retro Epic 5 A5: đóng lượt xe kẹt kèm lý do trên D6, chỉ Điều độ/Quản trị.
    "close_truck_visit": frozenset({Role.DISPATCHER_ADMIN}),
    # Story 5.11 phần A: GATE hoàn tác lần "Xác nhận gate-in" vừa bấm (chỉ người đã xác
    # nhận, services kiểm). Điều độ/Quản trị dùng "Đóng lượt xe", không hoàn tác.
    "undo_gate_in": frozenset({Role.GATE}),
    # FR-14 (PRD §6; story 6.2 phần A): kế hoạch tàu D3, danh sách và chi tiết, chỉ Điều
    # độ/Quản trị. Quản lý không có D3.
    "list_vessel_plans": frozenset({Role.DISPATCHER_ADMIN}),
    "get_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-14 (story 6.3 phần A): bộ chọn ô và sửa ô đích của dòng dỡ, tính lại, hủy kế
    # hoạch tàu, chỉ Điều độ/Quản trị.
    "list_plan_item_slots": frozenset({Role.DISPATCHER_ADMIN}),
    "check_plan_item_slot": frozenset({Role.DISPATCHER_ADMIN}),
    "retarget_vessel_plan_item": frozenset({Role.DISPATCHER_ADMIN}),
    "recompute_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
    "cancel_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-14 (story 6.4 phần A): duyệt kế hoạch tàu (phát hành từng lệnh), chỉ Điều
    # độ/Quản trị.
    "approve_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-17 (story 6.6 phần B): xem trước ảnh hưởng và hủy chuyến (D4), chỉ Điều
    # độ/Quản trị.
    "get_vessel_visit_cancel_impact": frozenset({Role.DISPATCHER_ADMIN}),
    "cancel_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
    # FR-19 (PRD §6; story 8.2): dashboard vận hành S1, Điều độ/Quản trị và Quản lý,
    # chỉ đọc.
    "get_reports_dashboard": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    # FR-20 (PRD §6; story 8.3 phần A): báo cáo KPI S2 và nhật ký tác nghiệp của báo
    # cáo, Điều độ/Quản trị và Quản lý, chỉ đọc.
    "get_reports_kpi": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "list_report_events": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    # FR-20 (PRD §6; story 8.3 phần B): xuất báo cáo Excel/PDF qua việc nền, đọc trạng
    # thái và tải file đã xuất; Điều độ/Quản trị và Quản lý (Quản lý được xuất). Chỉ
    # người đã xếp việc đọc được việc và file của mình.
    "start_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "get_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    "download_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
    # FR-21 (PRD §6; story 8.5 phần B): "Xuất CSV cho AI" qua cùng việc nền, chỉ Điều
    # độ/Quản trị (Quản lý không thấy nút, gọi thẳng là 403). Đọc trạng thái và tải file
    # qua hai operation ở trên (chỉ chủ việc).
    "start_ai_history_export": frozenset({Role.DISPATCHER_ADMIN}),
}


def _as_role(value: object) -> Role | None:
    """Vai trò đọc từ user (chuỗi chữ HOA hoặc `Role`); giá trị lạ thì None."""
    try:
        return Role(value)
    except ValueError:
        return None


def is_public(operation_id: str) -> bool:
    return PERMISSIONS.get(operation_id) is PUBLIC


def allowed(operation_id: str, role: object) -> bool:
    """Người dùng có vai trò `role` có được gọi operation này không.

    Operation không có dòng thì False. Dòng công khai thì True với mọi vai trò.
    """
    rule = PERMISSIONS.get(operation_id)
    if rule is None:
        return False
    if rule is PUBLIC:
        return True
    return _as_role(role) in rule


def permissions_for(role: object) -> list[str]:
    """Các `operation_id` (sắp xếp) mà vai trò được gọi, không gồm dòng công khai.

    Cho `permissions` của `GET /api/me`: frontend ẩn hành động và chặn route chỉ
    theo danh sách này, không chép ma trận.
    """
    current = _as_role(role)
    if current is None:
        return []
    return sorted(
        operation_id
        for operation_id, rule in PERMISSIONS.items()
        if rule is not PUBLIC and current in rule
    )
