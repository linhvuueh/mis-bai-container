import { createFileRoute } from '@tanstack/react-router'

import { ContainerDetailScreen } from '@/features/containers/container-detail-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D7 · Container, trang một số (/container/<số>): mọi lượt của số đó kèm dòng thời gian. Trang con
// của màn `/container` (dấu `_`: không lồng trong route danh sách), cùng vai trò; vai trò khác thấy
// X1 "không có quyền" và màn không gọi API. Số trên URL nhận khoảng trắng, chữ thường; màn chuẩn
// hóa và kiểm chữ số kiểm tra trước khi gọi API.
export const Route = createFileRoute('/container_/$number')({
  beforeLoad: ({ location }) => guardScreen('/container', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { number } = Route.useParams()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ContainerDetailScreen me={me} number={number} />
  },
})
