import { createFileRoute } from '@tanstack/react-router'

import { ContainerLookupScreen } from '@/features/containers/container-lookup-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G5 · Container của GATE (story 3.4 phần B; cấu hình ở src/features/shell/screens.ts): ô số container,
// chưa tra số nào. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/tra-cuu-container')({
  beforeLoad: ({ location }) => guardScreen('/tra-cuu-container', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ContainerLookupScreen me={me} />
  },
})
