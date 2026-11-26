import { createFileRoute } from '@tanstack/react-router'

import { TransactionsScreen } from '@/features/gate-transactions/transactions-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// K1 · Giao dịch (Khách hàng), màn đầu sau đăng nhập (cấu hình ở src/features/shell/screens.ts).
// Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API giao dịch.
export const Route = createFileRoute('/giao-dich')({
  beforeLoad: ({ location }) => guardScreen('/giao-dich', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <TransactionsScreen me={me} />
  },
})
