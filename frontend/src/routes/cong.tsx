import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { HomeScreen } from '@/features/shell/home-screen'

// Màn đầu GATE · Cổng (điện thoại).
// Màn đầu sau đăng nhập: khung của vai trò với trạng thái trống (cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền".
export const Route = createFileRoute('/cong')({
  beforeLoad: ({ location }) => guardScreen('/cong', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    return <HomeScreen path="/cong" me={me} allowed={allowed} />
  },
})
