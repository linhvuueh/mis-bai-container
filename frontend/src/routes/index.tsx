import { createFileRoute, redirect } from '@tanstack/react-router'

import { pathAfterLogin } from '@/features/shell/screens'
import { getMe, type Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Chưa có landing (Epic 9): trang gốc chuyển tới C2; đã đăng nhập thì tới màn sau đăng
// nhập (màn đầu của vai trò, hoặc bước "Đặt mật khẩu mới" nếu còn cờ).
export const Route = createFileRoute('/')({
  beforeLoad: async ({ location }) => {
    let me: Me | null = null
    try {
      me = await getMe()
    } catch {
      // Máy chủ chưa trả lời: C2 vẫn hiện, lỗi hiện khi bấm Đăng nhập.
    }
    throw redirect(me ? pathAfterLogin(me) : loginTarget(location))
  },
})
