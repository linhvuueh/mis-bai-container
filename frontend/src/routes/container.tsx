import { createFileRoute } from '@tanstack/react-router'

import { ContainerListScreen } from '@/features/containers/container-list-screen'
import { validateContainerSearch } from '@/features/containers/search'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D7 · Container, chế độ danh sách (Điều độ/Quản trị, Quản lý; cấu hình ở
// src/features/shell/screens.ts). Lọc và trang nằm trong search params, giá trị sai bị bỏ ở
// `validateContainerSearch`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/container')({
  validateSearch: validateContainerSearch,
  beforeLoad: ({ location }) => guardScreen('/container', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ContainerListScreen me={me} search={search} />
  },
})
