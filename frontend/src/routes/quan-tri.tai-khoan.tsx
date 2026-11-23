import { createFileRoute } from '@tanstack/react-router'

import { AccountsScreen } from '@/features/accounts/accounts-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D11 · Tài khoản, trang Quản trị (Điều độ/Quản trị; cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền" và màn không
// gọi API tài khoản.
export const Route = createFileRoute('/quan-tri/tai-khoan')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tai-khoan', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <AccountsScreen me={me} />
  },
})
