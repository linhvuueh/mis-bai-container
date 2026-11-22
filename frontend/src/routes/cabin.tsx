import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { HomeScreen } from '@/features/shell/home-screen'

// R1 · Cabin RTG (Lái RTG, điện thoại).
// Màn đầu sau đăng nhập: khung của vai trò với trạng thái trống (cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền".
export const Route = createFileRoute('/cabin')({
  beforeLoad: ({ location }) => guardScreen('/cabin', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    return <HomeScreen path="/cabin" me={me} allowed={allowed} />
  },
})
