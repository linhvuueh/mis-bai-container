import { client } from '@/client/client.gen'
import { CSRF_HEADER, readCsrfToken } from '@/lib/csrf'
import { ErrorCode, errorForStatus, fromNinjaResponse, networkError } from '@/lib/errors'

// Cấu hình chung của client sinh (src/client, AD-15) và bộ chuyển kết quả về dữ liệu hoặc
// ApiError. Màn hình gọi hàm của src/client qua `unwrap`, không gọi fetch tay. POST chuyển
// trạng thái (khóa, mở khóa, đặt lại...) gửi qua bộ gửi hành động src/lib/actions.ts, nơi tự
// gắn Idempotency-Key rồi cũng gọi `unwrap`.

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

/** AD-17: request tự cập nhật (poll) gửi header này; máy chủ không tính nó là hoạt động,
 *  nên không gia hạn phiên. */
export const POLL_HEADER = 'X-MIS-Poll'

/** Tùy chọn cho lời gọi poll của client sinh, ví dụ `getSession(pollOptions())`. */
export function pollOptions(): { headers: Record<string, string> } {
  return { headers: { [POLL_HEADER]: '1' } }
}

type SessionExpiredListener = () => void
const sessionExpiredListeners = new Set<SessionExpiredListener>()

/** Nghe mọi phản hồi 401 `SESSION_EXPIRED` của API Ninja, từ bất kỳ lời gọi nào. Bộ theo dõi
 *  phiên (src/lib/session.ts) đăng ký luồng hết phiên ở đây; api.ts không import session.ts
 *  để không thành vòng import. */
export function onSessionExpiredResponse(listener: SessionExpiredListener): () => void {
  sessionExpiredListeners.add(listener)
  return () => sessionExpiredListeners.delete(listener)
}

function isSessionExpiredBody(body: unknown): boolean {
  return (
    typeof body === 'object' && body !== null && 'code' in body && body.code === ErrorCode.SESSION_EXPIRED
  )
}

client.setConfig({
  // Cùng origin (Vite proxy /api), cookie phiên httpOnly đi kèm; không dùng cache HTTP
  // cho dữ liệu phiên.
  credentials: 'same-origin',
  cache: 'no-store',
})

client.interceptors.request.use((request) => {
  if (!SAFE_METHODS.has(request.method)) {
    const token = readCsrfToken()
    if (token) request.headers.set(CSRF_HEADER, token)
  }
  return request
})

// Phiên vừa hết vì không hoạt động (401 SESSION_EXPIRED): báo luồng hết phiên trước khi nơi
// gọi nhận lỗi, nên route guard thấy ngay trạng thái "vừa hết phiên" (src/lib/session.ts).
client.interceptors.response.use(async (response) => {
  if (response.status === 401) {
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => null)
    if (isSessionExpiredBody(body)) {
      for (const listener of sessionExpiredListeners) listener()
    }
  }
  return response
})

/** Kết quả một lời gọi của client sinh (chưa ném lỗi), đầu vào của `unwrap`. */
export type SdkResult<T> = (
  | { data: T; error: undefined }
  | { data: undefined; error: unknown }
) & { request?: Request; response?: Response }

/** Dữ liệu của lời gọi client sinh; lỗi thì ném ApiError dạng chung `{code, message,
 *  fields}` (mis/common/errors.py). Không tới được máy chủ thì ném lỗi mạng. */
export async function unwrap<T>(call: Promise<SdkResult<T>>): Promise<T> {
  const result = await call
  if (result.response?.ok && result.error === undefined) return result.data as T
  if (!result.response) throw networkError()
  // 2xx mà client vẫn báo lỗi (vd. body không đọc được): phản hồi lạ, coi như lỗi máy chủ.
  if (result.response.ok) throw errorForStatus(500)
  throw fromNinjaResponse(result.response.status, result.error)
}
