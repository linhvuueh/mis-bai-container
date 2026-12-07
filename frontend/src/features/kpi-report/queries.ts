import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { getReportsKpi, listReportEvents } from '@/client'
import type { ReportQuery } from '@/features/kpi-report/search'
import { unwrap } from '@/lib/api'

// Dữ liệu của S2 · Báo cáo KPI (story 8.3 phần A): GET /api/reports/kpi (sáu KPI, tồn bãi theo block/khu
// là breakdown YARD_FILL) và GET /api/reports/events (nhật ký tác nghiệp, keyset) qua client sinh. Báo cáo
// theo lọc nên không poll: React Query cache theo khóa lọc (đổi lọc rồi quay lại thì dùng cache), giữ dữ
// liệu cũ trong lúc tải khóa mới, lỗi thì hiện ngay kèm "Thử lại" (không tự thử lại, không tải lại khi về
// tab).

export const kpiReportKeys = {
  all: ['reports-kpi'] as const,
  kpis: (query: ReportQuery) => ['reports-kpi', 'kpis', query] as const,
  events: (query: ReportQuery, cursor: string | undefined) => ['reports-kpi', 'events', query, cursor ?? null] as const,
}

const QUERY_OPTIONS = {
  placeholderData: keepPreviousData,
  retry: false,
  refetchOnWindowFocus: false,
} as const

export function useKpiReport(query: ReportQuery) {
  return useQuery({
    queryKey: kpiReportKeys.kpis(query),
    queryFn: () => unwrap(getReportsKpi({ query })),
    ...QUERY_OPTIONS,
  })
}

export function useReportEvents(query: ReportQuery, cursor: string | undefined) {
  return useQuery({
    queryKey: kpiReportKeys.events(query, cursor),
    queryFn: () => unwrap(listReportEvents({ query: { ...query, cursor } })),
    ...QUERY_OPTIONS,
  })
}
