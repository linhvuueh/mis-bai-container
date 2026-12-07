import { createFileRoute } from '@tanstack/react-router'

import { DashboardScreen } from '@/features/dashboard/dashboard-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// S1 · Dashboard vận hành (story 8.2): màn đầu của Quản lý, mục "Báo cáo" của Điều độ/Quản trị (cấu hình
// ở src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/bao-cao')({
  beforeLoad: ({ location }) => guardScreen('/bao-cao', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <DashboardScreen me={me} />
  },
})
