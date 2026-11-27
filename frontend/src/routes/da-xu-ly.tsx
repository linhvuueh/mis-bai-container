import { createFileRoute } from '@tanstack/react-router'

import { validateDecidedSearch } from '@/features/gate-transactions/decided'
import { DecidedListScreen } from '@/features/gate-transactions/decided-list-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// Đã xử lý (GATE, story 3.2 phần D; cấu hình ở src/features/shell/screens.ts): giao dịch đã duyệt hoặc
// từ chối, lọc "Của tôi" bằng `?loc=cua-toi`. Vai trò khác mở thì thấy X1 "không có quyền" và màn
// không gọi API giao dịch.
export const Route = createFileRoute('/da-xu-ly')({
  validateSearch: validateDecidedSearch,
  beforeLoad: ({ location }) => guardScreen('/da-xu-ly', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <DecidedListScreen me={me} mine={search.loc !== undefined} />
  },
})
