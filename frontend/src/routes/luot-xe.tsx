import { createFileRoute } from '@tanstack/react-router'

import { TruckVisitsScreen } from '@/features/gate-transactions/truck-visits-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// K3 · Lượt xe (Khách hàng), danh sách (cấu hình ở src/features/shell/screens.ts). Vai trò khác mở
// thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/luot-xe')({
  beforeLoad: ({ location }) => guardScreen('/luot-xe', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <TruckVisitsScreen me={me} />
  },
})
