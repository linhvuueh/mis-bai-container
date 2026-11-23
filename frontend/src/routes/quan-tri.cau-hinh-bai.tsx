import { createFileRoute } from '@tanstack/react-router'

import { BlocksScreen } from '@/features/blocks/blocks-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D9 · Cấu hình bãi, trang Quản trị (Điều độ/Quản trị; Quản lý chỉ xem; cấu hình ở
// src/features/shell/screens.ts). Vai trò khác mở thì thấy X1 "không có quyền" và màn không
// gọi API block.
export const Route = createFileRoute('/quan-tri/cau-hinh-bai')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/cau-hinh-bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <BlocksScreen me={me} />
  },
})
