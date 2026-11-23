import { createFileRoute } from '@tanstack/react-router'

import { guardGroup } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// /quan-tri: chuyển tới mục đầu tiên của trang Quản trị mà vai trò xem được (hiện chỉ có
// D11 · Tài khoản của Điều độ/Quản trị; cấu hình ở src/features/shell/screens.ts). Vai trò
// không có mục nào (Quản lý chưa có mục, các vai trò khác) thì thấy X1 "không có quyền" và
// không gọi API nào của Quản trị.
export const Route = createFileRoute('/quan-tri/')({
  beforeLoad: ({ location }) => guardGroup('quan-tri', location),
  component: function Page() {
    const { me } = Route.useRouteContext()
    return <X1 kind="forbidden" me={me} />
  },
})
