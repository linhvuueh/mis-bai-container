import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { TruckVisitMonitorDetailScreen } from '@/features/truck-visit-monitor/detail-screen'
import { validateMonitorSearch } from '@/features/truck-visit-monitor/rules'

// D6 · một lượt xe (/luot-xe-cong/<mã LX>). Dấu `_` trong tên file: không lồng trong route của danh
// sách; trang con của màn `/luot-xe-cong`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi
// API. Mã đi nguyên vào API (máy chủ bỏ khoảng trắng, không phân biệt hoa thường); mã không có thì màn
// báo "Không tìm thấy lượt xe này.". `?trang-thai=` là bộ lọc của danh sách, giữ để link về danh sách
// mở lại đúng bộ lọc (giá trị lạ bị bỏ như ở danh sách).
export const Route = createFileRoute('/luot-xe-cong_/$code')({
  validateSearch: validateMonitorSearch,
  beforeLoad: ({ location }) => guardScreen('/luot-xe-cong', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <TruckVisitMonitorDetailScreen key={code} me={me} code={code} filter={search['trang-thai']} />
  },
})
