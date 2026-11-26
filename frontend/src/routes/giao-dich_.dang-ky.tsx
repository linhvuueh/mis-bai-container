import { createFileRoute } from '@tanstack/react-router'

import { CREATE_GATE_TRANSACTION } from '@/features/gate-transactions/rules'
import { TransactionFormScreen } from '@/features/gate-transactions/transaction-form-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// K2 · trang đăng ký giao dịch (/giao-dich/dang-ky). Dấu `_` trong tên file: không lồng trong route
// của K1; trang con của màn `/giao-dich`. Chỉ tài khoản được gọi `create_gate_transaction` (theo
// `me.permissions`, tức Khách hàng); vai trò khác mở trang này thì thấy X1 "không có quyền".
export const Route = createFileRoute('/giao-dich_/dang-ky')({
  beforeLoad: ({ location }) => guardScreen('/giao-dich', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed || !me.permissions.includes(CREATE_GATE_TRANSACTION)) return <X1 kind="forbidden" me={me} />
    return <TransactionFormScreen me={me} />
  },
})
