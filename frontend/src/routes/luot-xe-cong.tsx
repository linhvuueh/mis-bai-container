import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { TruckVisitMonitorListScreen } from '@/features/truck-visit-monitor/list-screen'
import { validateMonitorSearch } from '@/features/truck-visit-monitor/rules'

// D6 · Lượt xe (Điều độ/Quản trị, Quản lý), danh sách (cấu hình ở src/features/shell/screens.ts). Lọc
// trạng thái nằm trong search param `?trang-thai=`, giá trị lạ bị bỏ ở `validateMonitorSearch`. Vai trò
// khác (Khách hàng, GATE, Lái RTG) mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/luot-xe-cong')({
  validateSearch: validateMonitorSearch,
  beforeLoad: ({ location }) => guardScreen('/luot-xe-cong', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <TruckVisitMonitorListScreen me={me} search={search} />
  },
})
