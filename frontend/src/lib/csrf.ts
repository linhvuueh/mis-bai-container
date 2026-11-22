// Cookie `csrftoken` của Django (AD-17: JS đọc được, tên cố định ở mọi môi trường). Mọi
// lệnh ghi gửi kèm header X-CSRFToken, cả lời gọi allauth (src/lib/auth.ts) lẫn client
// sinh (src/lib/api.ts).

export const CSRF_COOKIE = 'csrftoken'
export const CSRF_HEADER = 'X-CSRFToken'

export function readCookie(name: string): string | null {
  for (const part of document.cookie.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

export function readCsrfToken(): string | null {
  return readCookie(CSRF_COOKIE)
}
