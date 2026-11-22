import { client } from '@/client/client.gen'
import { CSRF_HEADER, readCsrfToken } from '@/lib/csrf'
import { errorForStatus, fromNinjaResponse, networkError } from '@/lib/errors'

// Cấu hình chung của client sinh (src/client, AD-15) và bộ chuyển kết quả về dữ liệu hoặc
// ApiError. Màn hình gọi hàm của src/client qua `unwrap`, không gọi fetch tay.

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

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

type SdkResult<T> = (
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
