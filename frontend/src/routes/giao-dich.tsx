import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { HomeScreen } from '@/features/shell/home-screen'

// K1 · Giao dịch (Khách hàng).
// Màn đầu sau đăng nhập: khung của vai trò với trạng thái trống (cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền".
export const Route = createFileRoute('/giao-dich')({
  beforeLoad: ({ location }) => guardScreen('/giao-dich', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    return <HomeScreen path="/giao-dich" me={me} allowed={allowed} />
  },
})
