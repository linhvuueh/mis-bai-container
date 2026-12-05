import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { VesselPlanListScreen } from '@/features/vessel-plans/list-screen'
import { validateVesselPlanSearch } from '@/features/vessel-plans/rules'

// D3 · Kế hoạch tàu (chỉ Điều độ/Quản trị), danh sách (cấu hình ở src/features/shell/screens.ts). Lọc
// trạng thái nằm trong search param `?trang-thai=`, giá trị lạ bị bỏ ở `validateVesselPlanSearch`. Vai
// trò khác (Quản lý, Khách hàng, GATE, Lái RTG) mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/ke-hoach-tau')({
  validateSearch: validateVesselPlanSearch,
  beforeLoad: ({ location }) => guardScreen('/ke-hoach-tau', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <VesselPlanListScreen me={me} search={search} />
  },
})
