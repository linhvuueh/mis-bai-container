import { createFileRoute } from '@tanstack/react-router'

import { TruckVisitScreen } from '@/features/gate-transactions/truck-visit-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// K3 · một lượt xe (/luot-xe/<mã LX>). Dấu `_` trong tên file: không lồng trong route của danh sách;
// trang con của màn `/luot-xe`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API.
// Mã đi nguyên vào API (máy chủ bỏ khoảng trắng, không phân biệt hoa thường); mã không có hoặc của
// doanh nghiệp khác thì màn báo "Không tìm thấy lượt xe này.".
export const Route = createFileRoute('/luot-xe_/$code')({
  beforeLoad: ({ location }) => guardScreen('/luot-xe', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <TruckVisitScreen key={code} me={me} code={code} />
  },
})
