import type { Role } from '@/client'
import { CSRF_HEADER, readCsrfToken } from '@/lib/csrf'
import { errorForStatus, fromAllauthResponse, networkError } from '@/lib/errors'
import { entryHeaders, rememberEntry, type EntryPoint } from '@/lib/login-entry'
import { markSessionStarted } from '@/lib/session'

// Nơi duy nhất màn hình gọi allauth headless (client `browser`, AD-15): phiên nằm trong
// cookie httpOnly; mọi lệnh ghi gửi header X-CSRFToken đọc từ cookie `csrftoken`.

const BASE_URL = '/api/_allauth/browser/v1'

/** User do allauth trả, thêm vai trò (mis/identity/adapters.py HeadlessAdapter). */
export interface SessionUser {
  id: number
  username: string
  /** Tên người dùng, chưa có tên thì tên đăng nhập. */
  display: string
  email?: string
  has_usable_password: boolean
  role: Role
  role_label: string
}

async function request(
  method: 'GET' | 'POST' | 'DELETE',
  path: string,
  payload?: unknown,
  extraHeaders: Record<string, string> = {},
) {
  const headers: Record<string, string> = { Accept: 'application/json', ...extraHeaders }
  if (payload !== undefined) headers['Content-Type'] = 'application/json'
  const csrfToken = readCsrfToken()
  if (csrfToken) headers[CSRF_HEADER] = csrfToken

  let response: Response
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      method,
      headers,
      body: payload === undefined ? undefined : JSON.stringify(payload),
      credentials: 'same-origin',
      cache: 'no-store',
    })
  } catch {
    throw networkError()
  }
  const body: unknown = await response.json().catch(() => null)
  return { status: response.status, body }
}

function userFrom(status: number, body: unknown): SessionUser {
  const user = (body as { data?: { user?: SessionUser } } | null)?.data?.user
  // 200 mà không có user: phản hồi lạ, báo lỗi chung.
  if (!user) throw errorForStatus(status)
  return user
}

/** Phiên allauth hiện tại; null khi chưa đăng nhập. Luôn hỏi máy chủ, không cache.
 *  Cũng là lời gọi đặt cookie `csrftoken` trước lần POST đầu tiên. Màn hình đọc người
 *  dùng qua getMe (src/lib/me.ts), không qua hàm này. */
async function getSession(): Promise<SessionUser | null> {
  const { status, body } = await request('GET', '/auth/session')
  if (status === 200) return userFrom(status, body)
  if (status === 401) return null
  throw fromAllauthResponse(status, body)
}

/** Đăng nhập ở lối `entry` của C2. Tài khoản không thuộc lối đó: 400 `WRONG_ENTRY_STAFF` hoặc
 *  `WRONG_ENTRY_CUSTOMER`, không có phiên. */
export async function login(
  username: string,
  password: string,
  entry: EntryPoint,
): Promise<SessionUser> {
  if (!readCsrfToken()) await getSession()
  const { status, body } = await request(
    'POST',
    '/auth/login',
    { username, password },
    entryHeaders(entry),
  )
  if (status === 200) return started(userFrom(status, body), entry)
  if (status === 409) {
    // Đã đăng nhập (ví dụ ở tab khác): dùng luôn phiên đó.
    const user = await getSession()
    if (user) return started(user, entry)
  }
  throw fromAllauthResponse(status, body)
}

/** Có phiên mới: bộ theo dõi phiên bỏ trạng thái "vừa hết phiên" của phiên trước; nhớ lối vừa
 *  dùng để lần về C2 sau (đăng xuất, hết phiên) mở đúng lối. */
function started(user: SessionUser, entry: EntryPoint): SessionUser {
  markSessionStarted()
  rememberEntry(entry)
  return user
}

export async function logout(): Promise<void> {
  const { status, body } = await request('DELETE', '/auth/session')
  // allauth trả 401 sau khi đã hủy phiên ở máy chủ: đó là thành công.
  if (status === 401 || status === 200) return
  throw fromAllauthResponse(status, body)
}
