import { createFileRoute } from '@tanstack/react-router'

import { GateOutScreen } from '@/features/gate-out/gate-out-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G4 · Ra cổng (GATE, story 5.8 phần B), màn đầu của GATE trên điện thoại khi trực làn OUT (cấu hình ở
// src/features/shell/screens.ts và src/features/gate-lane/rules.ts). Dải "Đã gate-out" (kèm thời gian trong
// cảng) là trạng thái cuối của chính màn này, không phải route riêng. Vai trò khác mở thì thấy X1 "không có
// quyền".
export const Route = createFileRoute('/ra-cong')({
  beforeLoad: ({ location }) => guardScreen('/ra-cong', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <GateOutScreen me={me} />
  },
})
