import { redirect, type ParsedLocation } from '@tanstack/react-router'

import { canOpen, groupScreensFor, type NavGroup, type PageName, type ScreenPath } from '@/features/shell/screens'
import { getMe, INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

/** `beforeLoad` dùng chung của route sau đăng nhập. Hỏi máy chủ mỗi lần vào (không cache),
 *  nên Back sau khi đăng xuất cũng về C2. Chưa đăng nhập thì về C2 (phiên vừa hết thì kèm
 *  `next` là màn đang mở và `het-phien=1`, `loginTarget`); còn cờ phải đổi mật khẩu thì về
 *  bước "Đặt mật khẩu mới"; sai vai trò thì màn hiện X1 "không có quyền". Trang con của màn
 *  (tạo, sửa) gọi với đường dẫn của màn đó; trang riêng không thuộc màn nào (`PAGES`, vd. "Chọn ô
 *  mới") gọi với tên trang. */
export async function guardScreen(
  path: ScreenPath | PageName,
  location: ParsedLocation,
): Promise<{ me: Me; allowed: boolean }> {
  const me = await signedInMe(location)
  return { me, allowed: canOpen(path, me.role) }
}

/** `beforeLoad` của đường dẫn nhóm (`/quan-tri`): chuyển tới màn đầu tiên của nhóm mà vai trò
 *  xem được. Vai trò không xem được màn nào của nhóm thì trả về để màn hiện X1. */
export async function guardGroup(group: NavGroup, location: ParsedLocation): Promise<{ me: Me }> {
  const me = await signedInMe(location)
  const first = groupScreensFor(group, me.role)[0]
  if (first) throw redirect({ to: first, replace: true })
  return { me }
}

async function signedInMe(location: ParsedLocation): Promise<Me> {
  const me = await getMe()
  if (!me) throw redirect(loginTarget(location))
  if (me.must_change_password) throw redirect({ to: INITIAL_PASSWORD_PATH, replace: true })
  return me
}
