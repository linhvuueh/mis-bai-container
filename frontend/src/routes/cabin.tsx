import { createFileRoute } from '@tanstack/react-router'

import { CabinScreen } from '@/features/cabin/cabin-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// R1 · Cabin RTG (Lái RTG, điện thoại), màn đầu sau đăng nhập (cấu hình ở
// src/features/shell/screens.ts; story 4.1 phần B). Vai trò khác mở thì thấy X1 "không có quyền" và
// màn không gọi API ca.
export const Route = createFileRoute('/cabin')({
  beforeLoad: ({ location }) => guardScreen('/cabin', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <CabinScreen me={me} />
  },
})
