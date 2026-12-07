import { createFileRoute } from '@tanstack/react-router'

import { KpiReportScreen } from '@/features/kpi-report/kpi-report-screen'
import { validateKpiReportSearch } from '@/features/kpi-report/search'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// S2 · Báo cáo KPI (story 8.3 phần A): mục thứ hai của nhóm "Báo cáo" (Điều độ/Quản trị, Quản lý; cấu hình ở
// src/features/shell/screens.ts). Bộ lọc và trang nhật ký nằm trong search params, giá trị sai bị bỏ ở
// `validateKpiReportSearch`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API báo cáo.
export const Route = createFileRoute('/bao-cao_/kpi')({
  validateSearch: validateKpiReportSearch,
  beforeLoad: ({ location }) => guardScreen('/bao-cao/kpi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <KpiReportScreen me={me} search={search} />
  },
})
