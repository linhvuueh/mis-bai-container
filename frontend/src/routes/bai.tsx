import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { validateYardSearch } from '@/features/yard-overview/search'
import { YardOverviewScreen } from '@/features/yard-overview/yard-overview-screen'

// D1 · Tổng quan bãi (Điều độ/Quản trị, Quản lý; cấu hình ở src/features/shell/screens.ts), màn đầu
// của Điều độ/Quản trị (Quản lý vào S1 · Dashboard vận hành, story 8.2). Bộ lọc và cách xem nằm trong search params, giá trị sai bị bỏ ở
// `validateYardSearch`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/bai')({
  validateSearch: validateYardSearch,
  beforeLoad: ({ location }) => guardScreen('/bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <YardOverviewScreen me={me} search={search} />
  },
})
