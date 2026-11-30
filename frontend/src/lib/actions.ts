import { useRef, useState } from 'react'

import { unwrap, type SdkResult } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'

// Bộ gửi hành động (AD-26): mọi POST chuyển trạng thái (khóa, mở khóa, đặt lại mật khẩu, và
// các thao tác của epic sau) gửi qua đây để tự gắn header Idempotency-Key. Không dùng cho
// API không nhận key (tạo, sửa tài khoản).
//
// - Mỗi lần người dùng bấm (`run`) sinh một UUID mới làm key.
// - Mỗi lần gửi chờ tối đa ACTION_TIMEOUT_MS; quá giờ thì hủy, tính như lỗi mạng.
// - Lỗi gửi lại được (không tới được máy chủ, hoặc 5xx): giữ key và dữ liệu của lần gửi đó;
//   "Thử lại" (`retry`) gửi lại đúng request ấy. Nếu lần trước thật ra đã làm xong (chỉ mất
//   phản hồi), máy chủ trả lại phản hồi đã lưu thay vì làm lần hai.
// - Đã có phản hồi (2xx, 4xx) thì bỏ key: lần bấm sau là key mới.
// - Đang gửi thì chặn bấm lặp (kiểm đồng bộ bằng ref, không chờ state của React).
// - `locked` (màn hiện trường mất kết nối, story 4.6 phần A): `run`/`retry` không làm gì; mặc định false.
// - Gọi API qua client sinh (src/client) và `unwrap`; lỗi về một dạng ApiError.

export const IDEMPOTENCY_KEY_HEADER = 'Idempotency-Key'

/** Tùy chọn truyền cho hàm của client sinh, ví dụ `lockAccount({ path, body, ...options })`. */
export interface ActionOptions {
  headers: { 'Idempotency-Key': string }
  /** Hủy request khi quá ACTION_TIMEOUT_MS. */
  signal: AbortSignal
}

/** Giới hạn chờ một lần gửi. Quá giờ thì hủy request, thành lỗi mạng gửi lại được (cùng key):
 *  máy chủ treo không làm khối kẹt ở trạng thái chờ. */
export const ACTION_TIMEOUT_MS = 30_000

/** Một lần gửi: gọi hàm của client sinh với dữ liệu và key của lần bấm. */
export type ActionCall<Vars, Result> = (vars: Vars, options: ActionOptions) => Promise<SdkResult<Result>>

export interface ActionHandlers<Vars, Result> {
  /** Máy chủ trả lời thành công (kể cả phản hồi đã lưu của lần gửi trước cùng key). */
  onSuccess?: (result: Result, vars: Vars) => void
  onError?: (error: ApiError, vars: Vars) => void
  /** Khóa bộ gửi (màn hiện trường mất kết nối, story 4.6 phần A): `run` và `retry` không gửi, không đổi
   *  `pending`/`error`; lần gửi lỗi mạng/5xx vẫn được giữ để "Thử lại" sau khi mở khóa. Yêu cầu đang bay
   *  không bị đụng: tự xong hoặc hết giờ như cũ. Mặc định false. */
  locked?: boolean
}

export interface ActionState {
  /** Đang chờ máy chủ: nút của thao tác ở trạng thái `pending`. */
  pending: boolean
  /** Lỗi của lần gửi gần nhất; null khi chưa gửi, đang gửi hoặc đã thành công. */
  error: ApiError | null
  /** Lỗi gửi lại được bằng `retry` (cùng key): mạng hoặc 5xx. */
  retryable: boolean
}

export interface Action<Vars> extends ActionState {
  /** Lần bấm mới: key mới. Đang gửi thì bỏ qua. */
  run: (vars: Vars) => void
  /** Gửi lại lần vừa lỗi mạng hoặc 5xx: cùng key, cùng dữ liệu. Không có lần nào như vậy,
   *  hoặc đang gửi, thì bỏ qua. */
  retry: () => void
  /** Bỏ lỗi và lần gửi đang chờ thử lại (ví dụ người dùng sửa dữ liệu sau lỗi mạng: lần bấm
   *  sau là một yêu cầu mới). Đang gửi thì bỏ qua. */
  reset: () => void
}

interface Attempt<Vars> {
  vars: Vars
  key: string
}

const IDLE: ActionState = { pending: false, error: null, retryable: false }

/** Key mới cho một lần bấm. */
export function newIdempotencyKey(): string {
  // randomUUID chỉ có ở trang an toàn (HTTPS, localhost); mở bằng HTTP qua IP mạng LAN (demo
  // trên điện thoại) thì tự dựng UUID v4 từ getRandomValues (có ở mọi trang).
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40 // phiên bản 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80 // biến thể RFC 4122
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** Lỗi mà gửi lại cùng request có thể thành công: không tới được máy chủ, hoặc máy chủ lỗi
 *  (5xx). 4xx là máy chủ đã kết luận, gửi lại cũng vậy. */
export function isRetryable(error: ApiError): boolean {
  return error.code === ErrorCode.NETWORK_ERROR || (error.status !== null && error.status >= 500)
}

/** Gửi một thao tác chuyển trạng thái. `call` và `handlers` lấy theo lần render lúc bấm. */
export function useAction<Vars, Result>(
  call: ActionCall<Vars, Result>,
  handlers: ActionHandlers<Vars, Result> = {},
): Action<Vars> {
  const [state, setState] = useState<ActionState>(IDLE)
  const inFlight = useRef(false)
  /** Lần gửi lỗi mạng hoặc 5xx, giữ để "Thử lại" dùng đúng key và dữ liệu đó. */
  const failed = useRef<Attempt<Vars> | null>(null)

  async function send(attempt: Attempt<Vars>) {
    inFlight.current = true
    setState({ pending: true, error: null, retryable: false })
    let result: Result
    // Hẹn giờ bằng setTimeout (không dùng AbortSignal.timeout) để đồng hồ giả của e2e tua được.
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), ACTION_TIMEOUT_MS)
    try {
      // Request bị hủy: client sinh trả về không có phản hồi, `unwrap` ném lỗi mạng.
      result = await unwrap(
        call(attempt.vars, { headers: { [IDEMPOTENCY_KEY_HEADER]: attempt.key }, signal: controller.signal }),
      )
    } catch (caught) {
      const error = toApiError(caught)
      const retryable = isRetryable(error)
      failed.current = retryable ? attempt : null
      setState({ pending: false, error, retryable })
      handlers.onError?.(error, attempt.vars)
      return
    } finally {
      clearTimeout(timer)
      inFlight.current = false
    }
    failed.current = null
    setState(IDLE)
    handlers.onSuccess?.(result, attempt.vars)
  }

  function run(vars: Vars) {
    if (inFlight.current || handlers.locked) return
    void send({ vars, key: newIdempotencyKey() })
  }

  function retry() {
    const attempt = failed.current
    if (inFlight.current || handlers.locked || attempt === null) return
    void send(attempt)
  }

  function reset() {
    if (inFlight.current) return
    failed.current = null
    setState(IDLE)
  }

  return { ...state, run, retry, reset }
}
