import { createFileRoute } from '@tanstack/react-router'

import { CreateAccountScreen } from '@/features/accounts/account-form-screens'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D11 · trang tạo tài khoản (/quan-tri/tai-khoan/tao). Dấu `_` trong tên file: không lồng
// trong route của bảng; cùng vai trò với bảng (trang con của màn `/quan-tri/tai-khoan`).
export const Route = createFileRoute('/quan-tri/tai-khoan_/tao')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tai-khoan', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <CreateAccountScreen me={me} />
  },
})
