import { createFileRoute } from '@tanstack/react-router'

import { ApiKeysScreen } from '@/features/api-keys/api-keys-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D12 · API key, trang Quản trị (Điều độ/Quản trị; cấu hình ở src/features/shell/screens.ts). Vai trò
// khác mở thì thấy X1 "không có quyền" và màn không gọi API key.
export const Route = createFileRoute('/quan-tri/api-key')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/api-key', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ApiKeysScreen me={me} />
  },
})
