import { createFileRoute } from '@tanstack/react-router'

import { ApprovalListScreen } from '@/features/gate-transactions/approval-list-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G1 · Chờ duyệt (GATE), màn đầu sau đăng nhập (cấu hình ở src/features/shell/screens.ts). Vai trò
// khác mở thì thấy X1 "không có quyền" và màn không gọi API giao dịch.
export const Route = createFileRoute('/cho-duyet')({
  beforeLoad: ({ location }) => guardScreen('/cho-duyet', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ApprovalListScreen me={me} />
  },
})
