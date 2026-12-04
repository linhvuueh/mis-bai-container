import { redirect, type ParsedLocation } from '@tanstack/react-router'

import { LANE_PICKER_PATH, laneRedirectNext, needsLane } from '@/features/gate-lane/rules'
import { canOpen, groupScreensFor, type NavGroup, type PageName, type ScreenPath } from '@/features/shell/screens'
import { isWideNow } from '@/features/shell/use-frame'
import { getMe, INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

/** `beforeLoad` dùng chung của route sau đăng nhập. Hỏi máy chủ mỗi lần vào (không cache),
 *  nên Back sau khi đăng xuất cũng về C2. Chưa đăng nhập thì về C2 (phiên vừa hết thì kèm
 *  `next` là màn đang mở và `het-phien=1`, `loginTarget`); còn cờ phải đổi mật khẩu thì về
 *  bước "Đặt mật khẩu mới"; sai vai trò thì màn hiện X1 "không có quyền"; GATE trên điện thoại chưa
 *  chọn làn mở màn mình xem được thì về trang chọn làn (story 5.1 phần B, `requireLane`). Trang con của màn
 *  (tạo, sửa) gọi với đường dẫn của màn đó; trang riêng không thuộc màn nào (`PAGES`, vd. "Chọn ô
 *  mới", "Chọn làn trực") gọi với tên trang. */
export async function guardScreen(
  path: ScreenPath | PageName,
  location: ParsedLocation,
): Promise<{ me: Me; allowed: boolean }> {
  const me = await signedInMe(location)
  const allowed = canOpen(path, me.role)
  // Màn vai trò không xem được thì hiện X1, không đòi làn; chính trang chọn làn thì không chuyển hướng
  // (không lặp vòng).
  if (allowed && path !== 'gateLane') requireLane(me, location)
  return { me, allowed }
}

/** `beforeLoad` của đường dẫn nhóm (`/quan-tri`): chuyển tới màn đầu tiên của nhóm mà vai trò
 *  xem được. Vai trò không xem được màn nào của nhóm thì trả về để màn hiện X1. */
export async function guardGroup(group: NavGroup, location: ParsedLocation): Promise<{ me: Me }> {
  const me = await signedInMe(location)
  const first = groupScreensFor(group, me.role)[0]
  // Như guardScreen: chỉ đòi làn khi vai trò xem được nhóm; không thì X1.
  if (first) {
    requireLane(me, location)
    throw redirect({ to: first, replace: true })
  }
  return { me }
}

async function signedInMe(location: ParsedLocation): Promise<Me> {
  const me = await getMe()
  if (!me) throw redirect(loginTarget(location))
  if (me.must_change_password) throw redirect({ to: INITIAL_PASSWORD_PATH, replace: true })
  return me
}

/** GATE ở cửa sổ hẹp (< 1024px, đọc lúc vào màn) chưa có làn (`me.lane` null): chuyển về trang chọn
 *  làn, kèm `next` là đường dẫn đang mở để chọn xong quay lại đúng chỗ (`laneRedirectNext`; trang chọn
 *  làn bỏ `next` khi đó là màn đầu của chiều vừa chọn, `laneNextAfterPick`). GATE trên máy tính và vai
 *  trò khác đi tiếp. */
function requireLane(me: Me, location: ParsedLocation): void {
  if (!needsLane(me, isWideNow())) return
  const next = laneRedirectNext(location.pathname, location.href)
  throw redirect({ to: LANE_PICKER_PATH, search: { next }, replace: true })
}
