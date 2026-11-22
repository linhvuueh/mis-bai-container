import { redirect, type ParsedLocation } from '@tanstack/react-router'

import { canView, type ScreenPath } from '@/features/shell/screens'
import { getMe, INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

/** `beforeLoad` dùng chung của route sau đăng nhập. Hỏi máy chủ mỗi lần vào (không cache),
 *  nên Back sau khi đăng xuất cũng về C2. Chưa đăng nhập thì về C2 (phiên vừa hết thì kèm
 *  `next` là màn đang mở và `het-phien=1`, `loginTarget`); còn cờ phải đổi mật khẩu thì về
 *  bước "Đặt mật khẩu mới"; sai vai trò thì màn hiện X1 "không có quyền". */
export async function guardScreen(
  path: ScreenPath,
  location: ParsedLocation,
): Promise<{ me: Me; allowed: boolean }> {
  const me = await getMe()
  if (!me) throw redirect(loginTarget(location))
  if (me.must_change_password) throw redirect({ to: INITIAL_PASSWORD_PATH, replace: true })
  return { me, allowed: canView(path, me.role) }
}
