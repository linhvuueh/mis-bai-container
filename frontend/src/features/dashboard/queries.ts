import { getReportsDashboard, type DashboardOut } from '@/client'
import { unwrap } from '@/lib/api'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của S1 · Dashboard vận hành (story 8.2): GET /api/reports/dashboard qua client sinh, poll mỗi
// 3 giây qua `usePolledQuery` (src/lib/polled-query.ts; dừng khi tab ẩn, lần poll gắn `X-MIS-Poll: 1`).

export const dashboardKeys = {
  all: ['reports-dashboard'] as const,
}

export function useDashboard(): PolledQuery<DashboardOut> {
  return usePolledQuery({
    queryKey: dashboardKeys.all,
    queryFn: (request) => unwrap(getReportsDashboard(request)),
  })
}
