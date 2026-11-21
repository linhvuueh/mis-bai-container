import { errorForStatus, fromAllauthResponse, networkError } from '@/lib/errors'

// Nơi duy nhất màn hình gọi allauth headless (client `browser`, AD-15): phiên nằm trong
// cookie httpOnly; mọi lệnh ghi gửi header X-CSRFToken đọc từ cookie `csrftoken`.

const BASE_URL = '/api/_allauth/browser/v1'
const CSRF_COOKIE = 'csrftoken'

export type Role = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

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

function readCookie(name: string): string | null {
  for (const part of document.cookie.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

async function request(method: 'GET' | 'POST' | 'DELETE', path: string, payload?: unknown) {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (payload !== undefined) headers['Content-Type'] = 'application/json'
  const csrfToken = readCookie(CSRF_COOKIE)
  if (csrfToken) headers['X-CSRFToken'] = csrfToken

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

/** Phiên hiện tại; null khi chưa đăng nhập. Luôn hỏi máy chủ, không cache.
 *  Cũng là lời gọi đặt cookie `csrftoken` trước lần POST đầu tiên. */
export async function getSession(): Promise<SessionUser | null> {
  const { status, body } = await request('GET', '/auth/session')
  if (status === 200) return userFrom(status, body)
  if (status === 401) return null
  throw fromAllauthResponse(status, body)
}

export async function login(username: string, password: string): Promise<SessionUser> {
  if (!readCookie(CSRF_COOKIE)) await getSession()
  const { status, body } = await request('POST', '/auth/login', { username, password })
  if (status === 200) return userFrom(status, body)
  if (status === 409) {
    // Đã đăng nhập (ví dụ ở tab khác): dùng luôn phiên đó.
    const user = await getSession()
    if (user) return user
  }
  throw fromAllauthResponse(status, body)
}

export async function logout(): Promise<void> {
  const { status, body } = await request('DELETE', '/auth/session')
  // allauth trả 401 sau khi đã hủy phiên ở máy chủ: đó là thành công.
  if (status === 401 || status === 200) return
  throw fromAllauthResponse(status, body)
}
