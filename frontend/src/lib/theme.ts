import { useLayoutEffect, useSyncExternalStore } from 'react'

// Theme Sáng/Tối (UX-DR4): class `dark` trên <html>, mặc định sáng, lựa chọn nhớ theo thiết
// bị trong localStorage (mọi lần đọc/ghi bọc try/catch: bị chặn thì dùng sáng). Script inline
// trong index.html áp theme trước lần vẽ đầu; module này giữ trạng thái sau đó và đổi cả
// `color-scheme` lẫn <meta name="theme-color">. C2 (/dang-nhap…) luôn sáng.
//
// Khóa, màu và đường dẫn C2 dưới đây phải trùng script inline trong index.html (script chạy
// trước khi nạp module nên không import được).

export type Theme = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'mis-theme'

/** Màu thanh trình duyệt: token `canvas` của DESIGN.md (sáng / tối). */
const THEME_COLORS: Record<Theme, string> = { light: '#e5e5e5', dark: '#121212' }

/** C2: màn đăng nhập và bước "Đặt mật khẩu mới" luôn sáng (DESIGN.md, UX-DR4). Không phân
 *  biệt hoa thường, như router khớp đường dẫn. Landing (C1, `/`) không nằm ở đây: người đã đăng
 *  nhập mở `/` được chuyển ngay sang màn của vai trò, nên landing tự ép sáng bằng
 *  `useForceLightTheme` khi nó thật sự hiển thị. */
const ALWAYS_LIGHT_PATH = /^\/dang-nhap(\/|$)/i

/** Số bề mặt đang ép sáng (`useForceLightTheme`), tách khỏi `forceLight` của đường dẫn. */
let lightHolds = 0

function readStoredTheme(): Theme {
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'
  }
}

function storeTheme(theme: Theme) {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme)
  } catch {
    // Bị chặn (chế độ riêng tư, chính sách trình duyệt): theme chỉ giữ tới khi tải lại.
  }
}

let chosen: Theme = readStoredTheme()
let forceLight = ALWAYS_LIGHT_PATH.test(window.location.pathname)
const listeners = new Set<() => void>()

/** Áp theme đang có hiệu lực lên <html>: class, color-scheme, theme-color. */
function paint() {
  const theme: Theme = forceLight || lightHolds > 0 ? 'light' : chosen
  const root = document.documentElement
  root.classList.toggle('dark', theme === 'dark')
  root.style.colorScheme = theme
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEME_COLORS[theme])
}

function notify() {
  for (const listener of listeners) listener()
}

/** Đổi theme người dùng chọn: áp ngay (trừ khi đang ở C2) và nhớ theo thiết bị. */
export function setTheme(theme: Theme) {
  chosen = theme
  storeTheme(theme)
  paint()
  notify()
}

// Tab khác của cùng trình duyệt đổi theme: theo luôn.
window.addEventListener('storage', (event) => {
  if (event.key !== THEME_STORAGE_KEY && event.key !== null) return
  chosen = readStoredTheme()
  paint()
  notify()
})

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Theme người dùng đã chọn (không tính việc C2 ép sáng) và hàm đổi theme. */
export function useTheme(): [Theme, (theme: Theme) => void] {
  return [useSyncExternalStore(subscribe, () => chosen), setTheme]
}

/** Gọi một lần ở route gốc với đường dẫn đã hiển thị: C2 ép sáng, màn khác theo lựa chọn.
 *  Chạy trước khi trình duyệt vẽ màn mới. */
export function useThemeForPath(pathname: string) {
  useLayoutEffect(() => {
    forceLight = ALWAYS_LIGHT_PATH.test(pathname)
    paint()
  }, [pathname])
}

/** Ép theme sáng (class `dark`, `color-scheme`, theme-color) chừng nào component còn hiển thị, rồi
 *  trả về theme đã chọn khi gỡ. Dùng cho landing (C1, story 9.1): chỉ áp khi landing thật sự render,
 *  nên người đã đăng nhập mở `/` (bị chuyển hướng ngay) không thấy nháy nền sáng. */
export function useForceLightTheme() {
  useLayoutEffect(() => {
    lightHolds += 1
    paint()
    return () => {
      lightHolds -= 1
      paint()
    }
  }, [])
}
