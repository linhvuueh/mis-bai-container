import { useNavigate } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { LoadError } from '@/components/ui/load-error'
import { todayInVietnam } from '@/features/audit/search'
import { EventLog } from '@/features/kpi-report/event-log'
import { ExportButtons } from '@/features/kpi-report/export-buttons'
import { ReportFilters } from '@/features/kpi-report/filters'
import { KpiSection } from '@/features/kpi-report/kpi-section'
import { useKpiReport, useReportEvents } from '@/features/kpi-report/queries'
import { ReportSubnav } from '@/features/kpi-report/report-subnav'
import { exportFormats, kpisEmpty, reportEmpty } from '@/features/kpi-report/rules'
import { resolveRange, toReportQuery, withFilters, type KpiReportSearch } from '@/features/kpi-report/search'
import { YardStock } from '@/features/kpi-report/yard-stock'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { toApiError, type FieldErrors } from '@/lib/errors'
import { formatCalendarDate } from '@/lib/format'
import type { Me } from '@/lib/me'

// S2 · Báo cáo KPI (FR-20, UX-DR65; story 8.3 phần A), mục thứ hai của nhóm "Báo cáo". Bề mặt: Báo cáo ·
// Chế độ: Vận hành · Núm 2/2/7 · Theme: theo nút Sáng/Tối. Câu hỏi chính: trong khoảng, khu, block, tàu đã
// chọn, bãi vận hành thế nào và vì sao? Khối lớn nhất là sáu KPI (mỗi KPI có định nghĩa, biểu đồ cột kèm
// "Xem dạng bảng"); sau đó tồn bãi theo khu/block và nhật ký tác nghiệp.
//
// Bộ lọc và trang nhật ký nằm trong URL (search.ts); đổi lọc thì bỏ `trang`, hai API cùng tải lại theo lọc
// mới (React Query cache theo khóa lọc, không poll). KPI là của máy chủ (cùng `kpi_report` với S1). Trạng
// thái (UX-DR29): lần đầu là skeleton đúng hình; lỗi tải là thông điệp kèm "Thử lại"; lỗi 422 hiện cạnh ô
// lọc tương ứng; khoảng không có dữ liệu thì "Không có dữ liệu trong khoảng đã chọn." (cả màn, hoặc từng
// phần). Cờ `simulated` thì chip "Có dữ liệu giả lập" cạnh h1. Thao tác duy nhất là "Xuất Excel"/"Xuất PDF"
// (phần B, export-buttons.tsx): xếp việc nền theo bộ lọc lúc bấm, poll trạng thái, tự tải file. Điều độ/Quản
// trị có thêm "Xuất CSV cho AI" (story 8.5 phần B, theo quyền `start_ai_history_export`); Quản lý không thấy.

export function KpiReportScreen({ me, search }: { me: Me; search: KpiReportSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/bao-cao/kpi' })
  const today = todayInVietnam()
  const range = resolveRange(search, today)
  const query = toReportQuery(search, today)
  const report = useKpiReport(query)
  const events = useReportEvents(query, search.trang)

  const reportError = report.isError ? toApiError(report.error) : null
  const eventsError = events.isError ? toApiError(events.error) : null
  // Lỗi 422 theo trường lọc của máy chủ (cursor hỏng xử lý riêng ở nhật ký).
  const fieldErrors: FieldErrors = {}
  for (const error of [reportError, eventsError]) {
    if (error?.status !== 422) continue
    for (const [field, messages] of Object.entries(error.fields)) {
      if (field !== 'cursor' && !fieldErrors[field]) fieldErrors[field] = messages
    }
  }
  const invalid = Object.keys(fieldErrors).length > 0
  // Lỗi của trường không có ô lọc (vd. `limit`, tên lạ): hiện ngay trong thông báo, không có gợi ý dưới ô.
  const otherErrors = Object.entries(fieldErrors)
    .filter(([field]) => !FILTER_FIELDS.includes(field))
    .flatMap(([, messages]) => messages)

  // "Trang sau" / "Về trang đầu" có thể biến mất khi trang mới về: đưa focus về bảng nhật ký.
  const logRef = useRef<HTMLDivElement>(null)
  const refocusLog = useRef(false)
  const eventsSettled = !events.isFetching
  useEffect(() => {
    if (!eventsSettled || !refocusLog.current) return
    refocusLog.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    logRef.current?.focus()
  }, [eventsSettled, search.trang])
  const cursorInvalid = eventsError?.status === 422 && 'cursor' in eventsError.fields

  function changeFilters(patch: Partial<KpiReportSearch>) {
    void navigate({ to: '/bao-cao/kpi', search: (previous) => withFilters(previous, patch) })
  }

  function goToPage(cursor: string | undefined) {
    refocusLog.current = true
    void navigate({ to: '/bao-cao/kpi', search: (previous) => ({ ...previous, trang: cursor }) })
  }

  const data = report.data
  const page = events.data
  const loading = report.isPending || events.isPending
  const busy = (report.isSuccess && report.isFetching) || (events.isSuccess && events.isFetching)

  return (
    <AppShell
      me={me}
      heading={t(SCREENS['/bao-cao/kpi'].titleKey)}
      width={screenWidth('/bao-cao/kpi')}
      subnav={<ReportSubnav me={me} />}
      headingAside={data?.simulated ? <Chip variant="warning">{t('kpiReport.simulated')}</Chip> : undefined}
    >
      <ReportFilters search={search} range={range} today={today} fieldErrors={fieldErrors} onChange={changeFilters} />

      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <div className="flex flex-col gap-1">
          <p className="body-sm text-slate tabular-nums" data-slot="report-period">
            {range.tu === range.den
              ? t('kpiReport.periodDay', { day: formatCalendarDate(range.tu) })
              : t('kpiReport.period', { from: formatCalendarDate(range.tu), to: formatCalendarDate(range.den) })}
          </p>
          <p role="status" className="label text-muted-foreground">
            {loading && !invalid ? t('kpiReport.loading') : busy ? t('kpiReport.refreshing') : ''}
          </p>
        </div>
        <ExportButtons query={query} formats={exportFormats(me.permissions)} />
      </div>

      {invalid ? (
        <p role="alert" className="body flex items-start gap-2 rounded-xl bg-panel p-4 text-slate">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-destructive" />
          <span className="flex flex-col gap-1">
            <span>{otherErrors.length > 0 ? t('kpiReport.invalidOther') : t('kpiReport.invalidFilters')}</span>
            {otherErrors.map((message) => (
              <span key={message} className="body-sm">
                {message}
              </span>
            ))}
          </span>
        </p>
      ) : reportError ? (
        <LoadError
          message={t('kpiReport.error')}
          error={reportError}
          retrying={report.isFetching}
          onRetry={() => {
            // Thử lại mọi phần đang lỗi (nhật ký có thể cũng lỗi cùng lúc).
            void report.refetch()
            if (events.isError) void events.refetch()
          }}
        />
      ) : !data ? (
        <ReportSkeleton />
      ) : page &&
        !eventsError &&
        // Chỉ kết luận rỗng trên dữ liệu của chính bộ lọc đang xem, không trên dữ liệu giữ chỗ của lọc cũ.
        !report.isPlaceholderData &&
        !events.isPlaceholderData &&
        reportEmpty(data.kpis, page.items, !search.trang) ? (
        <p role="status" data-slot="report-empty" className="body rounded-xl bg-panel p-4 text-slate sm:p-6">
          {t('kpiReport.empty')}
        </p>
      ) : (
        <div aria-busy={busy || undefined} className="flex flex-col gap-8">
          {kpisEmpty(data.kpis) ? (
            <section className="flex flex-col gap-3">
              <h2 className="title">{t('kpiReport.kpis.heading')}</h2>
              <p role="status" className="body rounded-xl bg-panel p-4 text-slate">
                {t('kpiReport.kpis.empty')}
              </p>
            </section>
          ) : (
            <KpiSection kpis={data.kpis} />
          )}
          <YardStock kpis={data.kpis} at={data.period.end} />
          {cursorInvalid ? (
            <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4">
              <p className="body text-slate">{eventsError.fields.cursor?.[0]}</p>
              <Button variant="secondary" onClick={() => goToPage(undefined)}>
                {t('kpiReport.events.firstPage')}
              </Button>
            </div>
          ) : eventsError ? (
            <LoadError
              message={t('kpiReport.events.error')}
              error={eventsError}
              retrying={events.isFetching}
              onRetry={() => void events.refetch()}
            />
          ) : (
            <EventLog
              ref={logRef}
              events={page?.items ?? []}
              loading={events.isPending}
              busy={events.isSuccess && events.isFetching}
              nextCursor={page?.next_cursor ?? null}
              paged={Boolean(search.trang)}
              onPage={goToPage}
            />
          )}
        </div>
      )}
    </AppShell>
  )
}

/** Trường lọc có ô trên thanh lọc (lỗi hiện dưới ô). */
const FILTER_FIELDS: readonly string[] = ['start', 'end', 'zone', 'block_codes', 'vessel_visit_id']

/** Skeleton đúng hình lần tải đầu: sáu khối KPI (2 cột từ 1280px) có vùng biểu đồ, rồi bảng. */
function ReportSkeleton() {
  return (
    <div aria-hidden="true" data-slot="report-skeleton" className="flex flex-col gap-8">
      <div className="flex flex-col gap-3">
        <span className="h-6 w-40 rounded-sm bg-panel" />
        <div className="grid gap-4 xl:grid-cols-2">
          {Array.from({ length: 6 }, (_, index) => (
            <span key={index} className="flex h-80 flex-col gap-3 rounded-xl bg-panel p-4">
              <span className="h-5 w-1/2 rounded-sm bg-mist motion-safe:animate-pulse" />
              <span className="h-8 w-1/3 rounded-sm bg-mist motion-safe:animate-pulse" />
              <span className="mt-auto h-48 rounded-sm bg-mist motion-safe:animate-pulse" />
            </span>
          ))}
        </div>
      </div>
      <div className="flex flex-col gap-3">
        <span className="h-6 w-48 rounded-sm bg-panel" />
        <span className="flex flex-col gap-2 rounded-xl bg-panel p-4">
          {Array.from({ length: 6 }, (_, index) => (
            <span key={index} className="h-8 rounded-sm bg-mist motion-safe:animate-pulse" />
          ))}
        </span>
      </div>
    </div>
  )
}

