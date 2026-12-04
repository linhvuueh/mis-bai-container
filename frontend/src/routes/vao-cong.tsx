import { createFileRoute } from '@tanstack/react-router'

import { GateInScreen } from '@/features/gate-in/gate-in-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G2 · Vào cổng (GATE, story 5.4 phần B), màn đầu của GATE trên điện thoại khi trực làn IN (cấu hình ở
// src/features/shell/screens.ts và src/features/gate-lane/rules.ts). G3 (gate-in thành công) là trạng
// thái cuối của chính màn này, không phải route riêng. Vai trò khác mở thì thấy X1 "không có quyền".
export const Route = createFileRoute('/vao-cong')({
  beforeLoad: ({ location }) => guardScreen('/vao-cong', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <GateInScreen me={me} />
  },
})
