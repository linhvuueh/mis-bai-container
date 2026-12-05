import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { VesselPlanDetailScreen } from '@/features/vessel-plans/detail-screen'
import { parsePlanCode, validateVesselPlanSearch } from '@/features/vessel-plans/rules'

// D3 · một kế hoạch tàu (/ke-hoach-tau/<mã KH>). Dấu `_` trong tên file: không lồng trong route của danh
// sách; trang con của màn `/ke-hoach-tau`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi
// API. Mã được chuẩn hóa như `?ke-hoach=` của D2 (bỏ khoảng trắng, chữ hoa; `parsePlanCode`) để h1 và
// khóa cache không tách theo cách gõ; sai dạng thì đi nguyên vào API. Mã không có thì màn báo "Không tìm
// thấy kế hoạch này.". `?trang-thai=` là bộ lọc của danh sách, giữ để link về danh sách mở lại đúng bộ
// lọc.
export const Route = createFileRoute('/ke-hoach-tau_/$code')({
  validateSearch: validateVesselPlanSearch,
  beforeLoad: ({ location }) => guardScreen('/ke-hoach-tau', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code: raw } = Route.useParams()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    const code = parsePlanCode(raw) ?? raw
    return <VesselPlanDetailScreen key={code} me={me} code={code} filter={search['trang-thai']} />
  },
})
