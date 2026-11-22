import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { HomeScreen } from '@/features/shell/home-screen'

// D1 · Tổng quan bãi (Điều độ/Quản trị).
// Màn đầu sau đăng nhập: khung của vai trò với trạng thái trống (cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền".
export const Route = createFileRoute('/bai')({
  beforeLoad: ({ location }) => guardScreen('/bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    return <HomeScreen path="/bai" me={me} allowed={allowed} />
  },
})
