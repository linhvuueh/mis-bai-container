import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { VesselVisitsScreen } from '@/features/vessel-visits/vessel-visits-screen'

// D4 · Tàu/chuyến, mục đầu của trang Quản trị (Điều độ/Quản trị; Quản lý chỉ xem; cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi
// API chuyến.
export const Route = createFileRoute('/quan-tri/tau-chuyen')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tau-chuyen', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <VesselVisitsScreen me={me} />
  },
})
