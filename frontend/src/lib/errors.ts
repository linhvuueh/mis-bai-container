import { readHcViolations, type HcViolation } from '@/lib/hc-violations'
import i18n from '@/lib/i18n'

// Chuyển lỗi về một dạng chung {code, message, fields} cho mọi màn (AD-27), dù lỗi đến
// từ allauth headless, từ API Ninja (`{code, message, fields}`) hay từ mạng.

export type FieldErrors = Record<string, string[]>

/** Mã lỗi phía frontend. Mã của API Ninja giữ nguyên (đủ enum `ErrorCode` của
 *  mis/common/errors.py); mã của allauth viết HOA; vài mã chỉ có ở frontend. */
export const ErrorCode = {
  // API Ninja (mis/common/errors.py), cùng thứ tự với enum ở backend.
  NOT_AUTHENTICATED: 'NOT_AUTHENTICATED',
  SESSION_EXPIRED: 'SESSION_EXPIRED',
  PASSWORD_CHANGE_REQUIRED: 'PASSWORD_CHANGE_REQUIRED',
  PERMISSION_DENIED: 'PERMISSION_DENIED',
  NOT_FOUND: 'NOT_FOUND',
  VALIDATION_ERROR: 'VALIDATION_ERROR',
  REASON_REQUIRED: 'REASON_REQUIRED',
  HC_VIOLATION: 'HC_VIOLATION',
  SLOT_TAKEN: 'SLOT_TAKEN',
  INVALID_TRANSITION: 'INVALID_TRANSITION',
  STALE_VERSION: 'STALE_VERSION',
  TARGET_CHANGED: 'TARGET_CHANGED',
  CONTAINER_HELD: 'CONTAINER_HELD',
  VISIT_CONFLICT: 'VISIT_CONFLICT',
  NO_FEASIBLE_SLOT: 'NO_FEASIBLE_SLOT',
  JOB_EXPIRED: 'JOB_EXPIRED',
  JOB_TOKEN_INVALID: 'JOB_TOKEN_INVALID',
  JOB_PAYLOAD_MISMATCH: 'JOB_PAYLOAD_MISMATCH',
  UNDO_NOT_ALLOWED: 'UNDO_NOT_ALLOWED',
  BLOCKS_BUSY: 'BLOCKS_BUSY',
  CONFLICT_RETRY: 'CONFLICT_RETRY',
  IDEMPOTENCY_MISMATCH: 'IDEMPOTENCY_MISMATCH',
  RATE_LIMITED: 'RATE_LIMITED',
  ACCOUNT_LOCKED: 'ACCOUNT_LOCKED',
  // Mã thêm sau spine (cuối enum ở backend). CSRF_FAILED: token CSRF thiếu hoặc sai, hiện
  // nguyên message của máy chủ ("tải lại trang"); PERMISSION_DENIED chỉ còn nghĩa vai trò
  // không có quyền.
  CSRF_FAILED: 'CSRF_FAILED',
  // LAST_ACTIVE_ADMIN (409): thao tác làm hệ thống không còn Điều độ/Quản trị nào hoạt động.
  LAST_ACTIVE_ADMIN: 'LAST_ACTIVE_ADMIN',
  // Việc nền (story 2.10 phần A): chỉ lưu trong `error` của task, vd. lần import thất bại.
  TASK_LEASE_EXPIRED: 'TASK_LEASE_EXPIRED',
  TASK_HANDLER_FAILED: 'TASK_HANDLER_FAILED',
  TASK_KIND_UNKNOWN: 'TASK_KIND_UNKNOWN',
  // Pipeline import (story 2.10 phần B): IMPORT_TEMPLATE_MISMATCH, IMPORT_TOO_LARGE là 422 (kèm
  // `fields.file` khi có lý do); IMPORT_NOT_READY, IMPORT_NO_VALID_ROWS là 409; IMPORT_ABORTED chỉ
  // lưu trong `error` của lần ghi ("Import dừng ở dòng r. Chưa dòng nào được ghi.").
  IMPORT_TEMPLATE_MISMATCH: 'IMPORT_TEMPLATE_MISMATCH',
  IMPORT_TOO_LARGE: 'IMPORT_TOO_LARGE',
  IMPORT_NOT_READY: 'IMPORT_NOT_READY',
  IMPORT_NO_VALID_ROWS: 'IMPORT_NO_VALID_ROWS',
  IMPORT_ABORTED: 'IMPORT_ABORTED',
  // Phân công ca (story 4.1 phần A, 409): RTG đã có người, hoặc người đã có RTG, trong cùng ca;
  // câu của máy chủ nêu ai hoặc RTG nào đang giữ ca, hiện nguyên trong khung D11.
  SHIFT_TAKEN: 'SHIFT_TAKEN',
  // Lệnh tác nghiệp (story 4.2, 4.3; 409): container đã có lệnh khác đang hoạt động (câu nêu mã
  // lệnh); lệnh dời container không phát hành được vì container còn bị đè, hoặc vì ô đích phụ
  // thuộc một lệnh đang tạm dừng (câu nêu mã lệnh đó). Không lệnh nào được tạo.
  CONTAINER_HAS_ORDER: 'CONTAINER_HAS_ORDER',
  CONTAINER_BURIED: 'CONTAINER_BURIED',
  ORDER_BLOCKED: 'ORDER_BLOCKED',
  // Cabin (story 4.5 phần A, 409): Lái RTG bấm "Bắt đầu" khi lệnh còn chờ một lệnh khác hoàn
  // thành; câu của máy chủ nêu mã lệnh đó ("Chờ lệnh L-0931 hoàn thành trước."), lệnh không đổi.
  ORDER_WAITING: 'ORDER_WAITING',
  // Cabin (story 4.8 phần A, 409): Lái RTG bấm "Hoàn thành" khi ô đích đã đổi mà chưa bấm "Đã xem";
  // câu của máy chủ: 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.', lệnh không đổi.
  TARGET_NOT_ACKED: 'TARGET_NOT_ACKED',
  // Ảnh gate (story 5.3 phần A): lượt xe không nhận ảnh ở trạng thái hiện tại, xóa ảnh đã xác
  // nhận (409); file không phải ảnh đọc được, ảnh vượt `gate_photo_max_bytes` (400).
  TRUCK_VISIT_NOT_OPEN: 'TRUCK_VISIT_NOT_OPEN',
  PHOTO_CONFIRMED: 'PHOTO_CONFIRMED',
  INVALID_IMAGE: 'INVALID_IMAGE',
  PHOTO_TOO_LARGE: 'PHOTO_TOO_LARGE',
  // Gate-in hạ hàng (story 5.4 phần A): số container hoặc seal lệch hồ sơ (`fields` nêu trường lệch),
  // GATE chưa chọn làn hướng vào, hỏi trạng thái của lượt chưa từng xác nhận (409); xác nhận không kèm
  // ảnh nào của chính lượt (422).
  GATE_IN_MISMATCH: 'GATE_IN_MISMATCH',
  PHOTO_REQUIRED: 'PHOTO_REQUIRED',
  GATE_LANE_REQUIRED: 'GATE_LANE_REQUIRED',
  GATE_IN_NOT_STARTED: 'GATE_IN_NOT_STARTED',
  // Lỗi ở làn cổng (story 5.5 phần A, 409): "Cho xe chờ" khi số container và seal đều khớp hồ sơ;
  // bỏ khỏi "Xe đang chờ" một lần thử đã đóng (đã vào cổng hoặc đã bỏ).
  NO_MISMATCH: 'NO_MISMATCH',
  LANE_ATTEMPT_CLOSED: 'LANE_ATTEMPT_CLOSED',
  // Gate-out (story 5.8 phần A, 409): biển số, số container hoặc seal lệch lượt xe (`fields` nêu trường
  // lệch); xe lấy hàng gate-out khi lệnh lấy ra chưa xong.
  GATE_OUT_MISMATCH: 'GATE_OUT_MISMATCH',
  PICKUP_NOT_DONE: 'PICKUP_NOT_DONE',
  // Xác nhận gate-in, gate-out mà không ảnh nào cho thấy biển số đã nhập, không kèm lý do cho qua (409).
  PLATE_NOT_VERIFIED: 'PLATE_NOT_VERIFIED',
  // Xuất báo cáo (story 8.3 phần B): chỉ lưu trong `error` của việc xuất khi khoảng không có dữ liệu; màn S2
  // chỉ hiện câu báo, không có "Thử lại".
  REPORT_NO_DATA: 'REPORT_NO_DATA',
  // allauth headless.
  USERNAME_PASSWORD_MISMATCH: 'USERNAME_PASSWORD_MISMATCH',
  TOO_MANY_LOGIN_ATTEMPTS: 'TOO_MANY_LOGIN_ATTEMPTS',
  // Mã riêng của MIS ở form đăng nhập allauth (mis/identity/adapters.py): mật khẩu đúng nhưng
  // tài khoản không thuộc lối đang dùng (nhân viên cảng ở lối khách hàng, khách hàng ở lối nội bộ).
  WRONG_ENTRY_STAFF: 'WRONG_ENTRY_STAFF',
  WRONG_ENTRY_CUSTOMER: 'WRONG_ENTRY_CUSTOMER',
  // Chỉ ở frontend: máy chủ không gửi mã, hoặc không tới được máy chủ.
  FORBIDDEN: 'FORBIDDEN',
  CONFLICT: 'CONFLICT',
  SERVER_ERROR: 'SERVER_ERROR',
  NETWORK_ERROR: 'NETWORK_ERROR',
  UNKNOWN_ERROR: 'UNKNOWN_ERROR',
} as const

export class ApiError extends Error {
  readonly code: string
  readonly fields: FieldErrors
  /** Mã HTTP; null khi không tới được máy chủ. */
  readonly status: number | null
  /** Vi phạm ràng buộc cứng `{code, message}` của 409 `HC_VIOLATION` (khóa `hc_violations` của
   *  body), đúng thứ tự máy chủ trả; rỗng với lỗi khác. */
  readonly hcViolations: HcViolation[]

  constructor(init: {
    code: string
    message: string
    fields?: FieldErrors
    status?: number | null
    hcViolations?: HcViolation[]
  }) {
    super(init.message)
    this.name = 'ApiError'
    this.code = init.code
    this.fields = init.fields ?? {}
    this.status = init.status ?? null
    this.hcViolations = init.hcViolations ?? []
  }
}

export function networkError(): ApiError {
  return new ApiError({ code: ErrorCode.NETWORK_ERROR, message: i18n.t('errors.network') })
}

/** Lỗi theo mã HTTP khi máy chủ không gửi kèm mã lỗi riêng. */
export function errorForStatus(status: number): ApiError {
  const [code, message] = ((): [string, string] => {
    if (status === 401) return [ErrorCode.NOT_AUTHENTICATED, i18n.t('errors.notAuthenticated')]
    if (status === 403) return [ErrorCode.FORBIDDEN, i18n.t('errors.forbidden')]
    if (status === 404) return [ErrorCode.NOT_FOUND, i18n.t('errors.notFound')]
    if (status === 409) return [ErrorCode.CONFLICT, i18n.t('errors.conflict')]
    if (status === 429) return [ErrorCode.RATE_LIMITED, i18n.t('errors.rateLimited')]
    if (status >= 500) return [ErrorCode.SERVER_ERROR, i18n.t('errors.server')]
    return [ErrorCode.UNKNOWN_ERROR, i18n.t('errors.unknown')]
  })()
  return new ApiError({ code, message, status })
}

interface AllauthErrorItem {
  message: string
  code: string
  param?: string
}

function allauthErrors(body: unknown): AllauthErrorItem[] {
  if (typeof body !== 'object' || body === null || !('errors' in body)) return []
  const { errors } = body as { errors: unknown }
  if (!Array.isArray(errors)) return []
  return errors.filter(
    (item): item is AllauthErrorItem =>
      typeof item === 'object' &&
      item !== null &&
      typeof item.message === 'string' &&
      typeof item.code === 'string',
  )
}

/** Lỗi của allauth headless: `{status, errors: [{message, code, param?}]}`. Câu tiếng Việt
 *  do máy chủ soạn (kể cả số phút khóa tạm), nên giữ nguyên `message`. */
export function fromAllauthResponse(status: number, body: unknown): ApiError {
  const errors = allauthErrors(body)
  const first = errors[0]
  if (!first) return errorForStatus(status)
  const fields: FieldErrors = {}
  for (const error of errors) {
    if (error.param) (fields[error.param] ??= []).push(error.message)
  }
  return new ApiError({ code: first.code.toUpperCase(), message: first.message, fields, status })
}

/** Lỗi của API Ninja: `{code, message, fields}`, kèm `hc_violations` khi có (mis/common/errors.py). */
export function fromNinjaResponse(status: number, body: unknown): ApiError {
  if (
    typeof body === 'object' &&
    body !== null &&
    'code' in body &&
    'message' in body &&
    typeof body.code === 'string' &&
    typeof body.message === 'string'
  ) {
    const fields = 'fields' in body && typeof body.fields === 'object' && body.fields !== null
    return new ApiError({
      code: body.code,
      message: body.message,
      fields: fields ? (body.fields as FieldErrors) : {},
      status,
      hcViolations: readHcViolations(body),
    })
  }
  return errorForStatus(status)
}

/** Mọi lỗi bắt được (kể cả lỗi lập trình) về ApiError để màn hình chỉ xử lý một dạng. */
export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error
  console.error(error)
  return new ApiError({ code: ErrorCode.UNKNOWN_ERROR, message: i18n.t('errors.unknown') })
}
