import { createFileRoute } from '@tanstack/react-router'

import { guardGroup } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// /quan-tri: chuyển tới mục đầu tiên của trang Quản trị mà vai trò xem được (hiện là D9 · Cấu
// hình bãi cho cả Điều độ/Quản trị và Quản lý; cấu hình ở src/features/shell/screens.ts). Vai
// trò không có mục nào (Cổng, Lái RTG, Khách hàng) thì thấy X1 "không có quyền" và không gọi
// API nào của Quản trị.
export const Route = createFileRoute('/quan-tri/')({
  beforeLoad: ({ location }) => guardGroup('quan-tri', location),
  component: function Page() {
    const { me } = Route.useRouteContext()
    return <X1 kind="forbidden" me={me} />
  },
})
