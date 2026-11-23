import { createFileRoute } from '@tanstack/react-router'

import { EquipmentScreen } from '@/features/equipment/equipment-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D10 · Thiết bị, trang Quản trị (Điều độ/Quản trị; Quản lý chỉ xem; cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền" và màn không
// gọi API thiết bị.
export const Route = createFileRoute('/quan-tri/thiet-bi')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/thiet-bi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <EquipmentScreen me={me} />
  },
})
