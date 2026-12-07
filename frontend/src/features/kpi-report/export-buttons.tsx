import { CircleCheck, FileDown, Info, OctagonX } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { ExportFormat, ReportExportOut } from '@/client'
import { Button } from '@/components/ui/button'
import { downloadExport, startExportCall, useReportExport, type ExportVars } from '@/features/kpi-report/queries'
import { exportDoneKey, exportNotice, exportSettled } from '@/features/kpi-report/rules'
import type { ReportQuery } from '@/features/kpi-report/search'
import { useAction } from '@/lib/actions'
import { toApiError } from '@/lib/errors'

// Nút "Xuất Excel" và "Xuất PDF" của S2 (story 8.3 phần B; FR-20). Bấm thì xếp việc nền với bộ lọc lúc bấm
// (đổi lọc sau đó không hủy việc, file vẫn theo lọc cũ), nút bấm hiện "Đang xuất…" (aria-busy), màn poll
// trạng thái tới khi DONE hoặc FAILED rồi tự tải file. Câu báo hiện ngay cạnh nút: lỗi kèm "Thử lại";
// khoảng không có dữ liệu thì chỉ có câu báo. Cả Điều độ/Quản trị và Quản lý đều xuất được Excel/PDF.
//
// Nút thứ ba "Xuất CSV cho AI" (story 8.5 phần B; FR-21, UX-DR65) chỉ có khi màn truyền `formats` gồm `AI_CSV`
// (quyền `start_ai_history_export`, xem `exportFormats`): xếp cùng việc nền qua endpoint riêng, rồi "Đang
// xuất…", câu báo, "Thử lại" và tự tải đi chung đường với Excel/PDF.

export function ExportButtons({ query, formats }: { query: ReportQuery; formats: readonly ExportFormat[] }) {
  const { t } = useTranslation()
  const [taskId, setTaskId] = useState<number | null>(null)
  /** Lần bấm gần nhất: định dạng và bộ lọc lúc bấm ("Thử lại" sau lỗi của việc gửi lại đúng nó). */
  const [last, setLast] = useState<ExportVars | null>(null)
  const [downloading, setDownloading] = useState(false)
  /** Lỗi tải file gần nhất: `missing` là 404 (file đã bị dọn sau lần đọc DONE), `failed` là lỗi khác. */
  const [downloadError, setDownloadError] = useState<'missing' | 'failed' | null>(null)
  /** Việc đã tải file (mỗi việc tự tải một lần). */
  const downloaded = useRef<number | null>(null)

  const start = useAction(startExportCall, { onSuccess: (result) => setTaskId(result.task_id) })
  const task = useReportExport(taskId)
  const data = task.data
  const { refresh } = task

  const download = useCallback(
    async (done: ReportExportOut) => {
      setDownloading(true)
      setDownloadError(null)
      try {
        await downloadExport(done)
      } catch (caught) {
        const missing = toApiError(caught).status === 404
        setDownloadError(missing ? 'missing' : 'failed')
        // File đã bị dọn: đọc lại trạng thái để hiện "đã hết hạn" thay vì tải lại file không còn.
        if (missing) refresh()
      } finally {
        setDownloading(false)
      }
    },
    [refresh],
  )

  // Việc xong và còn file: tự tải một lần.
  useEffect(() => {
    if (!data || data.status !== 'DONE' || !data.ready || downloaded.current === data.id) return
    downloaded.current = data.id
    void download(data)
  }, [data, download])

  function begin(vars: ExportVars) {
    setLast(vars)
    setTaskId(null)
    setDownloadError(null)
    start.run(vars)
  }

  const settled = data !== undefined && exportSettled(data.status)
  // Không đọc được trạng thái: lần đọc đầu lỗi, hoặc poll lỗi liên tục (`stale`) khi việc chưa xong. Nút
  // thôi "Đang xuất…" và hiện câu báo kèm "Thử lại" (đọc lại trạng thái).
  const statusError = taskId !== null && !settled && (data === undefined ? Boolean(task.error) : task.stale)
  const running = taskId !== null && !settled && !statusError
  const busy = start.pending || running || downloading

  // Đổi bộ lọc khi không có việc đang chạy: bỏ câu báo của lần xuất trước (đang chạy thì giữ, file theo lọc
  // lúc bấm). Đặt ngay trong lúc vẽ (mẫu "state theo prop" của React).
  const queryKey = JSON.stringify(query)
  const [seenQuery, setSeenQuery] = useState(queryKey)
  if (seenQuery !== queryKey) {
    setSeenQuery(queryKey)
    if (!busy) {
      setTaskId(null)
      setDownloadError(null)
      start.reset()
    }
  }

  const startError = start.error
  const notice = exportNotice({
    startError: startError && {
      code: startError.code,
      status: startError.status,
      // Lỗi 422: câu của trường lọc đầu tiên (thanh lọc không hiện lỗi của POST này).
      message: Object.values(startError.fields).flat()[0] ?? startError.message,
    },
    statusError,
    task: data,
    downloadError: downloadError !== null,
  })
  const doneWithFile = data?.status === 'DONE' && data.ready && !downloading && !downloadError

  function retry() {
    if (!notice) return
    if (startError) {
      // Lỗi mạng/5xx: gửi lại đúng request (cùng key). 422: gửi theo bộ lọc hiện tại (người dùng có thể đã sửa).
      if (start.retryable) start.retry()
      else if (last) begin({ ...last, query })
      return
    }
    if (statusError) {
      refresh()
      return
    }
    if (data?.status === 'DONE' && data.ready) {
      // Lần trước 404 (file đã bị dọn): đọc lại trạng thái, không tải lại file không còn.
      if (downloadError === 'missing') refresh()
      else void download(data)
      return
    }
    if (last) begin(last)
  }

  const formatLabel = (format: ExportFormat) => t(`kpiReport.export.formats.${format}`)

  return (
    <div className="flex flex-col items-end gap-2" data-slot="report-export">
      <div className="flex flex-wrap justify-end gap-2" role="group" aria-label={t('kpiReport.export.group')}>
        {formats.map((format) => {
          const active = busy && last?.format === format
          return (
            <Button
              key={format}
              variant="secondary"
              pending={active}
              aria-disabled={busy && !active ? true : undefined}
              onClick={() => {
                if (!busy) begin({ format, query })
              }}
            >
              <FileDown aria-hidden="true" />
              {active ? t('kpiReport.export.running') : t('kpiReport.export.button', { format: formatLabel(format) })}
            </Button>
          )
        })}
      </div>
      <div role="status" aria-live="polite" className="flex max-w-md flex-col items-end gap-2 text-right">
        {busy ? (
          <p className="label text-muted-foreground">
            {downloading
              ? t('kpiReport.export.downloading')
              : t('kpiReport.export.progress', { format: last ? formatLabel(last.format) : '' })}
          </p>
        ) : notice ? (
          <>
            <p
              data-slot="report-export-notice"
              className="body-sm flex items-start gap-2 text-left text-slate"
            >
              {notice.retry ? (
                <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-destructive" />
              ) : (
                <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              )}
              <span className="flex flex-col gap-0.5">
                <span>{t(notice.key)}</span>
                {notice.detail ? <span className="text-muted-foreground">{notice.detail}</span> : null}
                {notice.key === 'kpiReport.export.notices.startFailed' && startError ? (
                  <span className="text-muted-foreground">{startError.message}</span>
                ) : null}
              </span>
            </p>
            {notice.retry ? (
              <Button variant="secondary" size="row" onClick={retry}>
                {t('loadError.retry')}
              </Button>
            ) : null}
          </>
        ) : doneWithFile ? (
          <p className="body-sm flex items-start gap-2 text-slate">
            <CircleCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-status-success-text" />
            <span>
              {t(exportDoneKey(data), { name: data.file_name, rows: data.rows })}
            </span>
          </p>
        ) : null}
      </div>
    </div>
  )
}
