import type { Role } from '@/client'
import { LANE_PICKER_PATH, laneRedirectNext } from '@/features/gate-lane/rules'
import {
  canView,
  groupOfPath,
  groupScreensFor,
  homePathFor,
  screenForPath,
  type ScreenPath,
} from '@/features/shell/screens'
import { isWideNow } from '@/features/shell/use-frame'
import { INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { internalNextPath } from '@/lib/session'

// Màn sau đăng nhập (story 1.4, 1.5): dùng ở C2, bước "Đặt mật khẩu mới" và trang gốc `/`. Tách khỏi
// screens.ts để file đó thuần (test đơn vị import được); file này cần `internalNextPath` (đọc
// `window.location`) và độ rộng cửa sổ lúc chuyển.

/** Nơi đến sau đăng nhập, dùng được cho cả `navigate()` lẫn `redirect()`. Về `next`: router
 *  đi theo `href` (giữ cả query), `to` là màn của nó (kiểu của router đòi có `to`). GATE trên điện
 *  thoại chưa có làn thì về trang chọn làn, mang theo `next` (story 5.1 phần B). */
export type LoginDestination =
  | { to: typeof INITIAL_PASSWORD_PATH; search: { next?: string }; replace: true }
  | { to: typeof LANE_PICKER_PATH; search: { next?: string }; replace: true }
  | { to: ScreenPath; href?: string; replace: true }

/** `next` (story 1.5, quay lại đúng chỗ sau khi hết phiên) dùng được cho vai trò này: đường
 *  dẫn nội bộ (`internalNextPath`) của một màn đã có (kể cả trang con của màn `nested`) mà
 *  vai trò xem được. Đường dẫn của nhóm (`/quan-tri`) là màn đầu tiên của nhóm mà vai trò
 *  xem được. Không thì null. */
export function nextScreenFor(next: unknown, role: Role): { to: ScreenPath; href: string } | null {
  const href = internalNextPath(next)
  if (!href) return null
  const pathname = href.split(/[?#]/, 1)[0]
  const group = groupOfPath(pathname)
  if (group) {
    const first = groupScreensFor(group, role)[0]
    return first ? { to: first, href: first } : null
  }
  const screen = screenForPath(pathname)
  return screen && canView(screen, role) ? { to: screen, href } : null
}

/** Màn sau đăng nhập: còn cờ thì bước "Đặt mật khẩu mới" (mang theo `next` để lưu xong thì
 *  về đó); GATE ở cửa sổ hẹp chưa có làn thì trang chọn làn (mang theo `next` nếu vai trò xem được;
 *  trang chọn làn bỏ nó khi đó là màn đầu của chiều vừa chọn); không thì `next` nếu vai trò xem được (`nextScreenFor`), còn
 *  lại là màn đầu của người dùng ở độ rộng cửa sổ (`wide`, mặc định đọc ngay lúc gọi: GATE
 *  đang trực làn vào màn của làn, chưa có làn mà ≥ 1024px thì vào G6). Gọi đúng lúc chuyển
 *  màn, không lưu kết quả từ trước. */
export function pathAfterLogin(me: Me, next?: unknown, wide: boolean = isWideNow()): LoginDestination {
  if (me.must_change_password) {
    return { to: INITIAL_PASSWORD_PATH, search: { next: internalNextPath(next) ?? undefined }, replace: true }
  }
  const screen = nextScreenFor(next, me.role)
  // Màn đầu là trang chọn làn đúng khi GATE ở cửa sổ hẹp chưa có làn (`needsLane`).
  const home = homePathFor(me, wide)
  if (home === LANE_PICKER_PATH) {
    const kept = screen ? laneRedirectNext(screen.href.split(/[?#]/, 1)[0], screen.href) : undefined
    return { to: LANE_PICKER_PATH, search: { next: kept }, replace: true }
  }
  return screen ? { ...screen, replace: true } : { to: home, replace: true }
}
