import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import {
  downloadReportExport,
  getReportExport,
  getReportsKpi,
  listReportEvents,
  startAiHistoryExport,
  startReportExport,
  type ExportFormat,
  type ReportExportOut,
} from '@/client'
import { exportFallbackName, exportSettled } from '@/features/kpi-report/rules'
import type { ReportQuery } from '@/features/kpi-report/search'
import type { ActionOptions } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { saveDownload } from '@/lib/download'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của S2 · Báo cáo KPI (story 8.3 phần A): GET /api/reports/kpi (sáu KPI, tồn bãi theo block/khu
// là breakdown YARD_FILL) và GET /api/reports/events (nhật ký tác nghiệp, keyset) qua client sinh. Báo cáo
// theo lọc nên không poll: React Query cache theo khóa lọc (đổi lọc rồi quay lại thì dùng cache), giữ dữ
// liệu cũ trong lúc tải khóa mới, lỗi thì hiện ngay kèm "Thử lại" (không tự thử lại, không tải lại khi về
// tab).
//
// Xuất Excel/PDF (story 8.3 phần B): POST /api/reports/exports xếp việc nền (gửi qua `useAction`, có
// Idempotency-Key), GET /api/reports/exports/{id} poll trạng thái qua `usePolledQuery` tới khi DONE hoặc
// FAILED (rồi tắt poll, như `useImportRun`), GET .../file tải file (Blob, tên theo Content-Disposition).

export const kpiReportKeys = {
  all: ['reports-kpi'] as const,
  kpis: (query: ReportQuery) => ['reports-kpi', 'kpis', query] as const,
  events: (query: ReportQuery, cursor: string | undefined) => ['reports-kpi', 'events', query, cursor ?? null] as const,
  export: (taskId: number | null) => ['reports-kpi', 'export', taskId] as const,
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

export interface ExportVars {
  format: ExportFormat
  /** Bộ lọc lúc bấm: đổi lọc sau đó không đổi file. */
  query: ReportQuery
}

/** Một lần gửi "Xuất" cho `useAction`. "CSV cho AI" (story 8.5 phần B) có endpoint riêng, chỉ Điều độ/Quản
 *  trị (POST /api/reports/ai-exports, body là bộ lọc); trạng thái và file đi chung đường với Excel/PDF. */
export function startExportCall(vars: ExportVars, options: ActionOptions) {
  if (vars.format === 'AI_CSV') return startAiHistoryExport({ body: { ...vars.query }, ...options })
  return startReportExport({ body: { ...vars.query, format: vars.format }, ...options })
}

/** Việc xuất `taskId`: lần tải đầu, rồi poll tới khi DONE hoặc FAILED. null thì không đọc gì. */
export function useReportExport(taskId: number | null): PolledQuery<ReportExportOut> {
  // Việc đã xong ở lần đọc gần nhất: tắt poll. Đặt ngay trong lúc vẽ khi dữ liệu mới về (mẫu "state theo
  // prop" của React, như `useImportRun`), nên không có lần poll nào chen giữa.
  const [settledId, setSettledId] = useState<number | null>(null)
  const task = usePolledQuery<ReportExportOut>({
    queryKey: kpiReportKeys.export(taskId),
    queryFn: (request) => unwrap(getReportExport({ path: { task_id: taskId ?? 0 }, ...request })),
    enabled: taskId !== null && settledId !== taskId,
  })
  // Đổi việc: dữ liệu của việc trước còn ở đó trong lúc việc mới tải, không tính.
  const current = task.data?.id === taskId ? task.data : undefined
  if (current && exportSettled(current.status) && settledId !== taskId) setSettledId(taskId)
  return { ...task, data: current }
}

/** Tải file của việc xuất đã xong; lỗi (mạng, 404 khi file đã dọn) ném ApiError. */
export function downloadExport(task: Pick<ReportExportOut, 'id' | 'file_name' | 'format'>): Promise<void> {
  return saveDownload(
    downloadReportExport({ path: { task_id: task.id }, parseAs: 'blob' }),
    task.file_name ?? exportFallbackName(task),
  )
}
