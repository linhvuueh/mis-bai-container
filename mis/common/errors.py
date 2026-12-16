"""Dạng lỗi chung của API: JSON `{code, message, fields}`, message tiếng Việt.

`ErrorCode` là danh mục mã duy nhất của hệ thống (bảng "Danh mục `code`" trong spine,
cộng các mã thêm sau spine ghi ở cuối enum); mã mới thêm vào enum này, kèm message mặc
định và mã HTTP mặc định. Service từ chối một thao tác bằng `DomainError(code)` (không
ghi gì); lỗi schema và HttpError 4xx của Ninja cũng trả cùng dạng.
Handler được đăng ký qua `register_error_handlers` để test dựng được NinjaAPI tạm với
cùng handler.
"""

from __future__ import annotations

from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

from ninja.errors import AuthenticationError
from ninja.errors import HttpError
from ninja.errors import ValidationError

if TYPE_CHECKING:
    from django.http import HttpRequest
    from django.http import HttpResponse
    from ninja import NinjaAPI


class ErrorCode(StrEnum):
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    PASSWORD_CHANGE_REQUIRED = "PASSWORD_CHANGE_REQUIRED"  # noqa: S105 (mã lỗi)
    PERMISSION_DENIED = "PERMISSION_DENIED"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    REASON_REQUIRED = "REASON_REQUIRED"
    HC_VIOLATION = "HC_VIOLATION"
    SLOT_TAKEN = "SLOT_TAKEN"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    STALE_VERSION = "STALE_VERSION"
    TARGET_CHANGED = "TARGET_CHANGED"
    CONTAINER_HELD = "CONTAINER_HELD"
    VISIT_CONFLICT = "VISIT_CONFLICT"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"
    JOB_EXPIRED = "JOB_EXPIRED"
    JOB_TOKEN_INVALID = "JOB_TOKEN_INVALID"  # noqa: S105 (mã lỗi)
    JOB_PAYLOAD_MISMATCH = "JOB_PAYLOAD_MISMATCH"
    UNDO_NOT_ALLOWED = "UNDO_NOT_ALLOWED"
    BLOCKS_BUSY = "BLOCKS_BUSY"
    CONFLICT_RETRY = "CONFLICT_RETRY"
    IDEMPOTENCY_MISMATCH = "IDEMPOTENCY_MISMATCH"
    RATE_LIMITED = "RATE_LIMITED"
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    # Mã thêm sau spine (đứng sau 24 mã của spine, mỗi mã ghi story thêm vào):
    # - CSRF_FAILED (story 1.4 phần B): token CSRF thiếu hoặc sai. Tách khỏi
    #   PERMISSION_DENIED, mã này chỉ còn nghĩa "vai trò không có quyền".
    # - LAST_ACTIVE_ADMIN (story 1.7): thao tác làm hệ thống không còn Điều độ/Quản trị
    #   nào hoạt động (AD-17); 409.
    # - TASK_LEASE_EXPIRED, TASK_HANDLER_FAILED, TASK_KIND_UNKNOWN (story 2.10 phần A):
    #   lý do một BackgroundTask `FAILED`, lưu trong `error` của task (không phải phản
    #   hồi của request nào); 409 chỉ để mọi mã có mã HTTP.
    # - IMPORT_TEMPLATE_MISMATCH và IMPORT_TOO_LARGE là 422; IMPORT_NOT_READY và
    #   IMPORT_NO_VALID_ROWS là 409 (story 2.10 phần B, pipeline import chung ở
    #   `mis/common/imports/`). IMPORT_ABORTED chỉ lưu trong `error` của task ghi; mã
    #   409 của nó chỉ để mọi mã có mã HTTP.
    # - TRANSACTION_OPEN (story 3.1 phần A): container đã có giao dịch cổng cùng
    #   loại đang chờ duyệt hoặc đã duyệt trên cùng lượt; 409.
    # - SHIFT_TAKEN (story 4.1 phần A): RTG hoặc người đã có phân công trong cùng ca
    #   (ShiftAssignment unique theo ca); 409.
    # - CONTAINER_HAS_ORDER (story 4.2 phần A): container đã có một lệnh khác đang đánh
    #   dấu lấy đi (`leaving_order_id` trên claim OCCUPIED, `yard.mark_leaving`); 409.
    # - CONTAINER_BURIED, ORDER_BLOCKED (story 4.3 phần A): lệnh dời container không
    #   phát hành được lúc ghi vì container còn bị đè (`blocked_reason` BURIED), hoặc
    #   vì phụ thuộc một lệnh đang tạm dừng (`blocked_reason` CASCADE); 409, không tạo
    #   lệnh.
    # - ORDER_WAITING (story 4.5 phần A): Lái RTG bấm "Bắt đầu" khi lệnh còn phụ thuộc
    #   một lệnh chưa hoàn thành (`depends_on` chưa DONE); 409, câu nêu mã lệnh đó,
    #   không đổi gì.
    # - TARGET_NOT_ACKED (story 4.8 phần A): Lái RTG bấm "Hoàn thành" khi ô đích của
    #   lệnh đã đổi mà chưa bấm "Đã xem" (`target_change` còn); 409, không đổi gì.
    # - TRUCK_VISIT_NOT_OPEN, PHOTO_CONFIRMED (story 5.3 phần A): lượt xe không nhận
    #   ảnh ở trạng thái hiện tại (chỉ APPROVED, GATED_IN); xóa ảnh đã xác nhận làm
    #   bằng chứng gate; 409. INVALID_IMAGE, PHOTO_TOO_LARGE: file tải lên không giải mã
    #   được thành ảnh, hoặc vượt MIS_GATE_PHOTO_MAX_BYTES; 400.
    # - GATE_IN_MISMATCH, GATE_LANE_REQUIRED, GATE_IN_NOT_STARTED (story 5.4 phần A):
    #   số container hoặc seal nhập ở cổng khác hồ sơ giao dịch (`details.fields` nêu
    #   trường lệch); GATE chưa chọn làn hướng vào; hỏi trạng thái gate-in của lượt chưa
    #   từng xác nhận; 409. PHOTO_REQUIRED: xác nhận gate-in không kèm ảnh nào của chính
    #   lượt đó, hoặc kèm ảnh không thuộc lượt đó; 422.
    # - NO_MISMATCH, LANE_ATTEMPT_CLOSED (story 5.5 phần A): "Cho xe chờ" khi số
    #   container và seal nhập đều khớp hồ sơ (không có lỗi để chờ); bỏ khỏi "Xe đang
    #   chờ" một lần thử ở làn không còn OPEN; 409.
    # - GATE_OUT_MISMATCH, PICKUP_NOT_DONE (story 5.8 phần A): biển số nhập ở làn OUT
    #   khác biển số lúc gate-in, hoặc (xe lấy hàng) số container / seal khác hồ sơ
    #   (`details.fields` nêu trường lệch); gate-out xe lấy hàng khi lệnh lấy ra chưa
    #   xong (container chưa được đặt lên xe); 409. Container chưa đủ điều kiện giao lúc
    #   gate-out dùng lại CONTAINER_HELD.
    # - PLATE_NOT_VERIFIED: không ảnh nào của lần xác nhận gate-in, gate-out cho thấy
    #   biển số đã nhập (không thấy biển, hoặc đọc ra biển khác) mà không kèm lý do cho
    #   qua; 409.
    # - REPORT_NO_DATA (story 8.3 phần B): việc xuất báo cáo Excel/PDF gặp khoảng không
    #   có dữ liệu (mọi KPI trừ YARD_FILL không có mẫu, không có sự kiện); lưu trong
    #   `error` của task, không ghi file; 422.
    CSRF_FAILED = "CSRF_FAILED"
    LAST_ACTIVE_ADMIN = "LAST_ACTIVE_ADMIN"
    TASK_LEASE_EXPIRED = "TASK_LEASE_EXPIRED"
    TASK_HANDLER_FAILED = "TASK_HANDLER_FAILED"
    TASK_KIND_UNKNOWN = "TASK_KIND_UNKNOWN"
    IMPORT_TEMPLATE_MISMATCH = "IMPORT_TEMPLATE_MISMATCH"
    IMPORT_TOO_LARGE = "IMPORT_TOO_LARGE"
    IMPORT_NOT_READY = "IMPORT_NOT_READY"
    IMPORT_NO_VALID_ROWS = "IMPORT_NO_VALID_ROWS"
    IMPORT_ABORTED = "IMPORT_ABORTED"
    TRANSACTION_OPEN = "TRANSACTION_OPEN"
    SHIFT_TAKEN = "SHIFT_TAKEN"
    CONTAINER_HAS_ORDER = "CONTAINER_HAS_ORDER"
    CONTAINER_BURIED = "CONTAINER_BURIED"
    ORDER_BLOCKED = "ORDER_BLOCKED"
    ORDER_WAITING = "ORDER_WAITING"
    TARGET_NOT_ACKED = "TARGET_NOT_ACKED"
    TRUCK_VISIT_NOT_OPEN = "TRUCK_VISIT_NOT_OPEN"
    PHOTO_CONFIRMED = "PHOTO_CONFIRMED"
    INVALID_IMAGE = "INVALID_IMAGE"
    PHOTO_TOO_LARGE = "PHOTO_TOO_LARGE"
    GATE_IN_MISMATCH = "GATE_IN_MISMATCH"
    PHOTO_REQUIRED = "PHOTO_REQUIRED"
    GATE_LANE_REQUIRED = "GATE_LANE_REQUIRED"
    GATE_IN_NOT_STARTED = "GATE_IN_NOT_STARTED"
    NO_MISMATCH = "NO_MISMATCH"
    LANE_ATTEMPT_CLOSED = "LANE_ATTEMPT_CLOSED"
    GATE_OUT_MISMATCH = "GATE_OUT_MISMATCH"
    PICKUP_NOT_DONE = "PICKUP_NOT_DONE"
    PLATE_NOT_VERIFIED = "PLATE_NOT_VERIFIED"
    REPORT_NO_DATA = "REPORT_NO_DATA"


# Message mặc định; service truyền message riêng khi cần nêu chi tiết (ô nào, lý do).
ERROR_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.NOT_AUTHENTICATED: "Bạn chưa đăng nhập. Đăng nhập để tiếp tục.",
    ErrorCode.SESSION_EXPIRED: "Phiên làm việc đã hết hạn. Đăng nhập lại để tiếp tục.",
    ErrorCode.PASSWORD_CHANGE_REQUIRED: (
        "Cần đặt mật khẩu mới trước khi dùng hệ thống."
    ),
    ErrorCode.PERMISSION_DENIED: (
        "Tài khoản này không làm được thao tác này. Liên hệ Điều độ/Quản trị."
    ),
    ErrorCode.NOT_FOUND: "Không tìm thấy dữ liệu yêu cầu.",
    ErrorCode.VALIDATION_ERROR: "Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.",
    ErrorCode.REASON_REQUIRED: "Cần nhập lý do cho thao tác này.",
    ErrorCode.HC_VIOLATION: "Thao tác vi phạm ràng buộc cứng của bãi.",
    ErrorCode.SLOT_TAKEN: "Ô này vừa được gán cho lệnh khác. Chọn ô khác.",
    ErrorCode.INVALID_TRANSITION: "Trạng thái hiện tại không cho phép thao tác này.",
    ErrorCode.STALE_VERSION: "Dữ liệu vừa được người khác sửa. Tải lại rồi thử lại.",
    ErrorCode.TARGET_CHANGED: "Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.",
    ErrorCode.CONTAINER_HELD: "Container đang bị giữ, chưa thao tác được.",
    ErrorCode.VISIT_CONFLICT: "Container đang có một lượt khác chưa xong.",
    ErrorCode.NO_FEASIBLE_SLOT: "Không còn ô hợp lệ cho container này.",
    ErrorCode.JOB_EXPIRED: "Job tối ưu đã quá hạn.",
    ErrorCode.JOB_TOKEN_INVALID: "Mã nhận job không đúng hoặc đã hết hiệu lực.",
    ErrorCode.JOB_PAYLOAD_MISMATCH: "Kết quả gửi lại khác kết quả đã nộp cho job này.",
    ErrorCode.UNDO_NOT_ALLOWED: "Thao tác này không hoàn tác được nữa.",
    ErrorCode.BLOCKS_BUSY: "Block đang có lệnh chưa xong, chưa thực hiện được.",
    ErrorCode.CONFLICT_RETRY: "Dữ liệu đang được thao tác khác dùng. Thử lại.",
    ErrorCode.IDEMPOTENCY_MISMATCH: "Yêu cầu gửi lại khác yêu cầu ban đầu.",
    ErrorCode.RATE_LIMITED: "Gửi quá nhiều yêu cầu. Đợi một lát rồi thử lại.",
    ErrorCode.ACCOUNT_LOCKED: "Tài khoản đang bị khóa. Liên hệ Điều độ/Quản trị.",
    ErrorCode.CSRF_FAILED: "Phiên không hợp lệ. Tải lại trang rồi thử lại.",
    ErrorCode.LAST_ACTIVE_ADMIN: (
        "Đây là Điều độ/Quản trị cuối cùng còn hoạt động. Không đổi được vai trò."
    ),
    ErrorCode.TASK_LEASE_EXPIRED: (
        "Việc nền bị gián đoạn hai lần (worker dừng giữa chừng). Chạy lại thao tác."
    ),
    ErrorCode.TASK_HANDLER_FAILED: (
        "Việc nền gặp lỗi bất ngờ. Chạy lại thao tác; lỗi lặp lại thì báo quản trị."
    ),
    ErrorCode.TASK_KIND_UNKNOWN: (
        "Hệ thống không còn xử lý được loại việc nền này. Báo quản trị."
    ),
    ErrorCode.IMPORT_TEMPLATE_MISMATCH: "File không đúng mẫu. Tải file mẫu.",
    ErrorCode.IMPORT_TOO_LARGE: "File vượt giới hạn dung lượng hoặc số dòng.",
    ErrorCode.IMPORT_NOT_READY: (
        "Lần import này chưa kiểm xong, hoặc đang ghi, hoặc đã ghi xong."
    ),
    ErrorCode.IMPORT_NO_VALID_ROWS: "Không có dòng hợp lệ nào để ghi.",
    ErrorCode.IMPORT_ABORTED: "Import dừng giữa chừng. Chưa dòng nào được ghi.",
    ErrorCode.TRANSACTION_OPEN: (
        "Container này đã có giao dịch đang chờ duyệt hoặc đã duyệt."
    ),
    ErrorCode.SHIFT_TAKEN: "RTG hoặc người này đã có phân công trong ca đó.",
    ErrorCode.CONTAINER_HAS_ORDER: "Container này đã có lệnh khác đang hoạt động.",
    ErrorCode.CONTAINER_BURIED: "Container đang bị đè. Dời container phía trên trước.",
    ErrorCode.ORDER_BLOCKED: (
        "Lệnh phụ thuộc một lệnh đang tạm dừng, chưa phát hành được."
    ),
    ErrorCode.ORDER_WAITING: "Lệnh còn chờ một lệnh khác hoàn thành trước.",
    ErrorCode.TARGET_NOT_ACKED: 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.',
    ErrorCode.TRUCK_VISIT_NOT_OPEN: (
        "Lượt xe này không nhận ảnh ở trạng thái hiện tại."
    ),
    ErrorCode.PHOTO_CONFIRMED: "Ảnh đã được xác nhận làm bằng chứng, không xóa được.",
    ErrorCode.INVALID_IMAGE: "File không phải ảnh đọc được. Chọn ảnh khác.",
    ErrorCode.PHOTO_TOO_LARGE: "Ảnh vượt dung lượng cho phép.",
    ErrorCode.GATE_IN_MISMATCH: (
        "Số container hoặc seal không khớp hồ sơ giao dịch. Kiểm tra lại."
    ),
    ErrorCode.PHOTO_REQUIRED: (
        "Thiếu ảnh của lượt xe, hoặc có ảnh không thuộc lượt xe này."
    ),
    ErrorCode.GATE_LANE_REQUIRED: "Chọn một làn hướng vào trước khi xác nhận gate-in.",
    ErrorCode.GATE_IN_NOT_STARTED: "Lượt xe này chưa được xác nhận gate-in.",
    ErrorCode.NO_MISMATCH: "Số container và seal khớp hồ sơ, không cần cho xe chờ.",
    ErrorCode.LANE_ATTEMPT_CLOSED: "Lần thử ở làn này đã đóng.",
    ErrorCode.GATE_OUT_MISMATCH: (
        "Biển số, số container hoặc seal không khớp lượt xe. Kiểm tra lại."
    ),
    ErrorCode.PICKUP_NOT_DONE: (
        "Lệnh lấy ra chưa xong. Container chưa được đặt lên xe."
    ),
    ErrorCode.PLATE_NOT_VERIFIED: (
        "Ảnh không cho thấy biển số đã nhập. Chụp lại đầu xe, rõ biển số."
    ),
    ErrorCode.REPORT_NO_DATA: "Không có dữ liệu trong khoảng đã chọn để xuất.",
}

# Mã HTTP mặc định (spine, dòng "Dạng lỗi"): 401, 403, 404, 409 xung đột nghiệp vụ,
# 422 sai đầu vào hoặc thiếu lý do, 429.
ERROR_STATUS: dict[ErrorCode, HTTPStatus] = {
    ErrorCode.NOT_AUTHENTICATED: HTTPStatus.UNAUTHORIZED,
    ErrorCode.SESSION_EXPIRED: HTTPStatus.UNAUTHORIZED,
    ErrorCode.PASSWORD_CHANGE_REQUIRED: HTTPStatus.FORBIDDEN,
    ErrorCode.PERMISSION_DENIED: HTTPStatus.FORBIDDEN,
    ErrorCode.ACCOUNT_LOCKED: HTTPStatus.FORBIDDEN,
    ErrorCode.CSRF_FAILED: HTTPStatus.FORBIDDEN,
    ErrorCode.NOT_FOUND: HTTPStatus.NOT_FOUND,
    ErrorCode.VALIDATION_ERROR: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.REASON_REQUIRED: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.IDEMPOTENCY_MISMATCH: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.HC_VIOLATION: HTTPStatus.CONFLICT,
    ErrorCode.SLOT_TAKEN: HTTPStatus.CONFLICT,
    ErrorCode.INVALID_TRANSITION: HTTPStatus.CONFLICT,
    ErrorCode.STALE_VERSION: HTTPStatus.CONFLICT,
    ErrorCode.TARGET_CHANGED: HTTPStatus.CONFLICT,
    ErrorCode.CONTAINER_HELD: HTTPStatus.CONFLICT,
    ErrorCode.VISIT_CONFLICT: HTTPStatus.CONFLICT,
    ErrorCode.NO_FEASIBLE_SLOT: HTTPStatus.CONFLICT,
    ErrorCode.JOB_EXPIRED: HTTPStatus.CONFLICT,
    ErrorCode.JOB_TOKEN_INVALID: HTTPStatus.CONFLICT,
    ErrorCode.JOB_PAYLOAD_MISMATCH: HTTPStatus.CONFLICT,
    ErrorCode.UNDO_NOT_ALLOWED: HTTPStatus.CONFLICT,
    ErrorCode.BLOCKS_BUSY: HTTPStatus.CONFLICT,
    ErrorCode.CONFLICT_RETRY: HTTPStatus.CONFLICT,
    ErrorCode.LAST_ACTIVE_ADMIN: HTTPStatus.CONFLICT,
    ErrorCode.TASK_LEASE_EXPIRED: HTTPStatus.CONFLICT,
    ErrorCode.TASK_HANDLER_FAILED: HTTPStatus.CONFLICT,
    ErrorCode.TASK_KIND_UNKNOWN: HTTPStatus.CONFLICT,
    ErrorCode.IMPORT_TEMPLATE_MISMATCH: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.IMPORT_TOO_LARGE: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.IMPORT_NOT_READY: HTTPStatus.CONFLICT,
    ErrorCode.IMPORT_NO_VALID_ROWS: HTTPStatus.CONFLICT,
    ErrorCode.IMPORT_ABORTED: HTTPStatus.CONFLICT,
    ErrorCode.TRANSACTION_OPEN: HTTPStatus.CONFLICT,
    ErrorCode.SHIFT_TAKEN: HTTPStatus.CONFLICT,
    ErrorCode.CONTAINER_HAS_ORDER: HTTPStatus.CONFLICT,
    ErrorCode.CONTAINER_BURIED: HTTPStatus.CONFLICT,
    ErrorCode.ORDER_BLOCKED: HTTPStatus.CONFLICT,
    ErrorCode.ORDER_WAITING: HTTPStatus.CONFLICT,
    ErrorCode.TARGET_NOT_ACKED: HTTPStatus.CONFLICT,
    ErrorCode.TRUCK_VISIT_NOT_OPEN: HTTPStatus.CONFLICT,
    ErrorCode.PHOTO_CONFIRMED: HTTPStatus.CONFLICT,
    ErrorCode.INVALID_IMAGE: HTTPStatus.BAD_REQUEST,
    ErrorCode.PHOTO_TOO_LARGE: HTTPStatus.BAD_REQUEST,
    ErrorCode.GATE_IN_MISMATCH: HTTPStatus.CONFLICT,
    ErrorCode.PHOTO_REQUIRED: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.GATE_LANE_REQUIRED: HTTPStatus.CONFLICT,
    ErrorCode.GATE_IN_NOT_STARTED: HTTPStatus.CONFLICT,
    ErrorCode.NO_MISMATCH: HTTPStatus.CONFLICT,
    ErrorCode.LANE_ATTEMPT_CLOSED: HTTPStatus.CONFLICT,
    ErrorCode.GATE_OUT_MISMATCH: HTTPStatus.CONFLICT,
    ErrorCode.PICKUP_NOT_DONE: HTTPStatus.CONFLICT,
    ErrorCode.PLATE_NOT_VERIFIED: HTTPStatus.CONFLICT,
    ErrorCode.REPORT_NO_DATA: HTTPStatus.UNPROCESSABLE_ENTITY,
    ErrorCode.RATE_LIMITED: HTTPStatus.TOO_MANY_REQUESTS,
}

# Câu tiếng Việt cho lỗi schema của Ninja (pydantic), theo `type` của lỗi; loại khác
# dùng câu chung. `{...}` lấy từ `ctx` của lỗi.
FIELD_MESSAGES: dict[str, str] = {
    "missing": "Bắt buộc nhập.",
    "string_type": "Phải là chuỗi ký tự.",
    "string_too_short": "Cần ít nhất {min_length} ký tự.",
    "string_too_long": "Tối đa {max_length} ký tự.",
    "int_type": "Phải là số nguyên.",
    "int_parsing": "Phải là số nguyên.",
    "float_type": "Phải là số.",
    "float_parsing": "Phải là số.",
    "bool_type": "Phải là đúng hoặc sai.",
    "bool_parsing": "Phải là đúng hoặc sai.",
    "enum": "Giá trị không nằm trong danh sách cho phép.",
    "literal_error": "Giá trị không nằm trong danh sách cho phép.",
}
FIELD_MESSAGE_FALLBACK = "Giá trị không hợp lệ."


def error_body(
    code: ErrorCode,
    message: str | None = None,
    fields: dict[str, list[str]] | None = None,
    hc_violations: list[dict[str, str]] | None = None,
    retry_after_s: int | None = None,
) -> dict:
    """Body lỗi chung. `fields`: tên trường -> các thông điệp lỗi của trường đó.

    `hc_violations` (story 2.5): các vi phạm ràng buộc cứng `{code, message}` theo đúng
    thứ tự nhân HC trả; body chỉ có khóa `hc_violations` khi danh sách có phần tử.
    `retry_after_s` (story 7.1, 429 `RATE_LIMITED` của API ngoài): số giây nguyên phải
    chờ trước khi gửi lại; body chỉ có khóa này khi giá trị khác None.
    """
    body: dict[str, Any] = {
        "code": code.value,
        "message": message if message is not None else ERROR_MESSAGES[code],
        "fields": fields or {},
    }
    if hc_violations:
        body["hc_violations"] = [dict(violation) for violation in hc_violations]
    if retry_after_s is not None:
        body["retry_after_s"] = retry_after_s
    return body


class DomainError(Exception):
    """Service từ chối thao tác: không ghi gì, API trả 4xx theo `ERROR_STATUS[code]`.

    `hc_violations`: danh sách `{code, message}` (mã HC và câu tiếng Việt) của 409
    `HC_VIOLATION`; rỗng với lỗi khác. `retry_after_s`: số giây phải chờ của 429
    `RATE_LIMITED` (body có khóa `retry_after_s`, handler đặt header `Retry-After`);
    None với lỗi khác.
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        fields: dict[str, list[str]] | None = None,
        hc_violations: list[dict[str, str]] | None = None,
        retry_after_s: int | None = None,
    ) -> None:
        self.code = code
        self.message = message if message is not None else ERROR_MESSAGES[code]
        self.fields = fields or {}
        self.hc_violations = list(hc_violations or [])
        self.retry_after_s = retry_after_s
        super().__init__(self.message)

    @property
    def status(self) -> HTTPStatus:
        return ERROR_STATUS[self.code]

    def body(self) -> dict:
        return error_body(
            self.code,
            self.message,
            self.fields,
            self.hc_violations,
            self.retry_after_s,
        )


def _field_name(loc: tuple | list) -> str:
    """Tên trường từ `loc` của Ninja: (nguồn, tham số, trường...) hoặc (nguồn, tham số).

    Body schema `payload` có loc ("body", "payload", "new_password") -> "new_password";
    tham số query đơn ("query", "limit") -> "limit"; trường lồng nối bằng dấu chấm.
    """
    parts = [str(part) for part in loc[1:]]
    if len(parts) > 1:
        parts = parts[1:]
    return ".".join(parts)


def _field_message(error: dict[str, Any]) -> str:
    template = FIELD_MESSAGES.get(str(error.get("type", "")))
    if template is None:
        return FIELD_MESSAGE_FALLBACK
    try:
        return template.format(**error.get("ctx", {}))
    except KeyError, IndexError:
        return FIELD_MESSAGE_FALLBACK


def validation_fields(errors: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Gom lỗi schema của Ninja theo tên trường (giữ thứ tự, bỏ câu trùng)."""
    fields: dict[str, list[str]] = {}
    for error in errors:
        loc = error.get("loc")
        if not loc:
            continue
        messages = fields.setdefault(_field_name(loc), [])
        message = _field_message(error)
        if message not in messages:
            messages.append(message)
    return fields


# Thuộc tính request do SessionActivityMiddleware (mis/common/middleware.py) đặt khi vừa
# kết thúc một phiên quá hạn trong chính request này: 401 của request đó mang
# SESSION_EXPIRED thay cho NOT_AUTHENTICATED. Request sau (phiên đã hủy) là chưa đăng
# nhập.
SESSION_EXPIRED_ATTR = "_mis_session_expired"


def mark_session_expired(request: HttpRequest) -> None:
    setattr(request, SESSION_EXPIRED_ATTR, True)


def unauthenticated_code(request: HttpRequest) -> ErrorCode:
    """Mã của 401: SESSION_EXPIRED nếu phiên vừa hết ở request này, không thì
    NOT_AUTHENTICATED."""
    if getattr(request, SESSION_EXPIRED_ATTR, False):
        return ErrorCode.SESSION_EXPIRED
    return ErrorCode.NOT_AUTHENTICATED


# HttpError của Ninja (ninja/security/apikey.py) khi SessionAuth kiểm CSRF thất bại:
# trả CSRF_FAILED. Ninja 1.8 chỉ ném HttpError 403 ở chỗ này.
NINJA_CSRF_FAILED = "CSRF check Failed"

# Mã HTTP của HttpError -> mã lỗi chung; 4xx khác (vd. 400 body không đọc được) là 422.
HTTP_ERROR_CODES: dict[int, ErrorCode] = {
    HTTPStatus.UNAUTHORIZED: ErrorCode.NOT_AUTHENTICATED,
    HTTPStatus.FORBIDDEN: ErrorCode.PERMISSION_DENIED,
    HTTPStatus.NOT_FOUND: ErrorCode.NOT_FOUND,
    HTTPStatus.TOO_MANY_REQUESTS: ErrorCode.RATE_LIMITED,
}


def register_error_handlers(api: NinjaAPI) -> None:
    """Gắn handler lỗi chung vào một NinjaAPI (thay `{"detail": ...}` của Ninja)."""

    def on_not_authenticated(
        request: HttpRequest,
        exc: AuthenticationError,
    ) -> HttpResponse:
        """Chưa đăng nhập: NOT_AUTHENTICATED; phiên vừa hết vì không hoạt động (kể cả
        GET /api/session): SESSION_EXPIRED."""
        code = unauthenticated_code(request)
        return api.create_response(request, error_body(code), status=ERROR_STATUS[code])

    def on_domain_error(request: HttpRequest, exc: DomainError) -> HttpResponse:
        response = api.create_response(request, exc.body(), status=exc.status)
        if exc.retry_after_s is not None:
            # 429 RATE_LIMITED: client HTTP chuẩn đọc header, client của nhóm đọc body.
            response["Retry-After"] = str(exc.retry_after_s)
        return response

    def on_validation_error(
        request: HttpRequest,
        exc: ValidationError,
    ) -> HttpResponse:
        code = ErrorCode.VALIDATION_ERROR
        return api.create_response(
            request,
            error_body(code, fields=validation_fields(exc.errors)),
            status=ERROR_STATUS[code],
        )

    def on_http_error(request: HttpRequest, exc: HttpError) -> HttpResponse:
        """HttpError của Ninja (CSRF sai, body không đọc được...) về dạng chung."""
        if exc.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
            # Không có mã chung cho lỗi máy chủ: giữ dạng mặc định của Ninja.
            return api.create_response(
                request,
                {"detail": str(exc)},
                status=exc.status_code,
            )
        if exc.message == NINJA_CSRF_FAILED:
            code = ErrorCode.CSRF_FAILED
        elif exc.status_code == HTTPStatus.UNAUTHORIZED:
            code = unauthenticated_code(request)
        else:
            code = HTTP_ERROR_CODES.get(exc.status_code, ErrorCode.VALIDATION_ERROR)
        return api.create_response(
            request,
            error_body(code),
            status=ERROR_STATUS[code],
        )

    # Ninja tra handler theo MRO: AuthenticationError (lớp con của HttpError) vẫn dùng
    # handler riêng ở trên.
    api.add_exception_handler(AuthenticationError, on_not_authenticated)
    api.add_exception_handler(DomainError, on_domain_error)
    api.add_exception_handler(ValidationError, on_validation_error)
    api.add_exception_handler(HttpError, on_http_error)
