import { createFileRoute, lazyRouteComponent, redirect } from '@tanstack/react-router'

import { pathAfterLogin } from '@/features/shell/after-login'
import { getMe, type Me } from '@/lib/me'

// C1 · Trang gốc (story 9.1). Đã đăng nhập: chuyển tới màn sau đăng nhập (màn đầu của vai trò theo
// độ rộng cửa sổ lúc chuyển, GATE ≥ 1024px vào G6; hoặc bước "Đặt mật khẩu mới" nếu còn cờ). Chưa
// đăng nhập, hoặc máy chủ chưa trả lời: hiện landing công khai. Component landing tải lazy, nằm ở
// chunk riêng, không vào bundle của app (AD-27).
export const Route = createFileRoute('/')({
  beforeLoad: async () => {
    let me: Me | null = null
    try {
      me = await getMe()
    } catch {
      // Máy chủ chưa trả lời: landing vẫn hiện, không báo lỗi.
    }
    if (me) throw redirect(pathAfterLogin(me))
  },
  component: lazyRouteComponent(() => import('@/features/landing/landing')),
})
