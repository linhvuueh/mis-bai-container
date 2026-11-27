import { createFileRoute } from '@tanstack/react-router'

import { ContainerLookupScreen } from '@/features/containers/container-lookup-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G5 · Container, kết quả tra một số (/tra-cuu-container/<số>). Trang con của màn `/tra-cuu-container`
// (dấu `_`: không lồng trong route của ô tra), cùng vai trò; vai trò khác thấy X1 "không có quyền" và
// màn không gọi API. Số trên URL nhận khoảng trắng, chữ thường; màn chuẩn hóa và kiểm chữ số kiểm tra
// trước khi gọi API.
export const Route = createFileRoute('/tra-cuu-container_/$number')({
  beforeLoad: ({ location }) => guardScreen('/tra-cuu-container', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { number } = Route.useParams()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ContainerLookupScreen me={me} number={number} />
  },
})
