import { Link, useNavigate } from '@tanstack/react-router'
import { Check, Pause, Play } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { listTruckVisitsMonitor, type TruckVisitMonitorItemOut, type TruckVisitMonitorPageOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { truckVisitMonitorKeys } from '@/features/truck-visit-monitor/queries'
import {
  canShowMore,
  dwellFor,
  FILTER_OPTIONS,
  filterStatus,
  MONITOR_PAGE_SIZE,
  nextLimit,
  statusChip,
  WAITING_CHIP,
  type MonitorSearch,
  type StatusFilter,
} from '@/features/truck-visit-monitor/rules'
import { unwrap } from '@/lib/api'
import { formatInteger, formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'

// D6 · Lượt xe, danh sách (/luot-xe-cong; FR-07, UX-DR57; story 5.10 phần B). Bề mặt: bảng dày của Điều
// độ/Quản trị và Quản lý, máy tính · Chế độ: Vận hành · Theme: theo nút Sáng/Tối. Câu hỏi chính: xe nào
// đang trong cảng, đã bao lâu, xe nào đang kẹt ở làn? Chỉ xem.
//
// - Đọc GET /api/truck-visits/monitor (mới nhất trước) qua `usePolledQuery` (3 giây) kèm dòng độ mới và
//   nút "Tạm dừng cập nhật"/"Tiếp tục" (`aria-pressed`, như D5).
// - Lọc trạng thái là nhóm nút `aria-pressed` (Tất cả · Đang trong cảng · Đã ra cổng · Chờ xe), giữ trong
//   URL `?trang-thai=` (rules.ts `validateMonitorSearch`; giá trị lạ là "Tất cả").
// - Nạp 50 dòng; "Xem thêm" nạp thêm 50 tới trần 200 của API; tổng lớn hơn số dòng thì "Đang hiện n/tổng".
//   Đổi lọc thì về 50 dòng. Lọc mà không có dòng nào thì câu riêng kèm "Xem tất cả lượt xe".
// - Link mã lượt mang theo bộ lọc (`?trang-thai=`) để trang chi tiết về lại đúng bộ lọc.
// - Cột: mã lượt (`mono-id`, link tới chi tiết), loại, container, doanh nghiệp, làn vào/ra, giờ gate-in,
//   thời gian trong cảng (đang trong cảng thì tới giờ máy chủ, cập nhật theo phút), trạng thái (chip, kèm
//   chip "Đang chờ ở làn" khi có lần thử đang mở).
// - Dòng không có biển số, tài xế hay ảnh (máy chủ không trả), nên giống nhau ở mọi vai trò.
// - Trạng thái: lần đầu là skeleton bảng; lỗi lần đầu là câu lỗi kèm "Thử lại"; poll lỗi thì giữ bảng cũ;
//   trống thì "Chưa có lượt xe nào.".

const NO_VALUE = '—'

export function TruckVisitMonitorListScreen({ me, search }: { me: Me; search: MonitorSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/luot-xe-cong' })
  const [paused, setPaused] = useState(false)
  const filter = search['trang-thai']
  const status = filterStatus(filter)
  // Số dòng nạp theo lọc: đổi lọc thì về một trang.
  const [more, setMore] = useState<{ filter: StatusFilter | undefined; limit: number }>({ filter, limit: MONITOR_PAGE_SIZE })
  const limit = more.filter === filter ? more.limit : MONITOR_PAGE_SIZE

  const visits = usePolledQuery<TruckVisitMonitorPageOut>({
    queryKey: truckVisitMonitorKeys.list(status, limit),
    queryFn: (request) => unwrap(listTruckVisitsMonitor({ query: { status, limit }, ...request })),
    paused,
  })

  const page = visits.data
  const switching = visits.switching
  const shown = page?.items.length ?? 0
  const waiting = page === undefined || (switching && shown === 0)

  function changeFilter(next: StatusFilter | undefined) {
    if (next === filter) return
    void navigate({ to: '/luot-xe-cong', search: { 'trang-thai': next }, replace: true })
  }

  return (
    <AppShell me={me} heading={t(SCREENS['/luot-xe-cong'].titleKey)} width={screenWidth('/luot-xe-cong')}>
      <p role="status" className="sr-only">
        {visits.loading ? t('truckVisitMonitor.loading') : switching ? t('truckVisitMonitor.switching') : ''}
      </p>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div role="group" aria-label={t('truckVisitMonitor.filter.label')} className="flex flex-wrap gap-2">
          {FILTER_OPTIONS.map((option) => (
            <FilterButton key={option.key} pressed={option.value === filter} onClick={() => changeFilter(option.value)}>
              {t(option.key)}
            </FilterButton>
          ))}
        </div>
        {page && (
          <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-2">
            <Freshness
              updatedAt={visits.updatedAt}
              stale={visits.stale}
              refreshing={visits.refreshing}
              onRefresh={visits.refresh}
              paused={paused}
            />
            <Button
              variant="secondary"
              size="row"
              aria-pressed={paused}
              className="aria-pressed:border-ink aria-pressed:text-ink"
              onClick={() => setPaused((value) => !value)}
            >
              {paused ? <Play aria-hidden="true" className="size-4" /> : <Pause aria-hidden="true" className="size-4" />}
              {paused ? t('truckVisitMonitor.resume') : t('truckVisitMonitor.pause')}
            </Button>
          </div>
        )}
      </div>

      {visits.error ? (
        <LoadError message={t('truckVisitMonitor.error')} error={visits.error} retrying={visits.refreshing} onRetry={visits.refresh} />
      ) : !waiting && shown === 0 ? (
        <div role="status" data-slot="monitor-empty" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-slate">
            {filter === undefined ? t('truckVisitMonitor.empty') : t('truckVisitMonitor.emptyFiltered')}
          </p>
          {filter !== undefined && (
            <Button variant="secondary" size="row" onClick={() => changeFilter(undefined)}>
              {t('truckVisitMonitor.showAll')}
            </Button>
          )}
        </div>
      ) : (
        <div className="flex min-w-0 flex-col gap-3">
          <VisitsTable items={waiting ? [] : page.items} loading={waiting} busy={switching} filter={filter} />
          {page && !switching && page.count > shown && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <p data-slot="monitor-partial" className="body-sm text-slate tabular-nums">
                {t('truckVisitMonitor.partial', { shown: formatInteger(shown), count: formatInteger(page.count) })}
              </p>
              {canShowMore(limit, shown, page.count) && (
                <Button variant="secondary" size="row" onClick={() => setMore({ filter, limit: nextLimit(limit) })}>
                  {t('truckVisitMonitor.showMore')}
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </AppShell>
  )
}

/** Một lựa chọn của bộ lọc (cùng hình nút lọc của "Đã xử lý"): đang chọn thì nền mực kèm icon check,
 *  có `aria-pressed` (không chỉ đổi màu). */
function FilterButton({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'body-sm inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full border border-input bg-panel py-1 pr-3 pl-3',
        'text-left leading-[1.25] text-slate',
        'transition-[background-color,color,border-color] duration-(--m-out) ease-control motion-reduce:transition-none',
        'not-aria-pressed:hover:bg-mist not-aria-pressed:hover:text-ink hover:duration-(--m-in)',
        'aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:pl-2 aria-pressed:font-medium aria-pressed:text-primary-foreground',
      )}
    >
      {pressed && <Check aria-hidden="true" className="size-4 shrink-0" />}
      {children}
    </button>
  )
}

interface VisitsTableProps {
  items: readonly TruckVisitMonitorItemOut[]
  loading: boolean
  busy: boolean
  /** Bộ lọc đang chọn: đi theo link mã lượt để trang chi tiết về lại đúng bộ lọc. */
  filter: StatusFilter | undefined
}

function VisitsTable({ items, loading, busy, filter }: VisitsTableProps) {
  const { t } = useTranslation()
  // Thời gian trong cảng của xe đang trong cảng tính tới giờ máy chủ (đồng hồ theo phút dùng chung).
  const now = useServerNow()

  const columns: DataTableColumn<TruckVisitMonitorItemOut>[] = [
    {
      id: 'code',
      header: t('truckVisitMonitor.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <Link
          to="/luot-xe-cong/$code"
          params={{ code: row.code }}
          search={{ 'trang-thai': filter }}
          data-slot="monitor-code"
          className="mono-id rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {row.code}
        </Link>
      ),
    },
    { id: 'kind', header: t('truckVisitMonitor.columns.kind'), className: 'max-xl:min-w-28', cell: (row) => t(KIND_KEYS[row.kind]) },
    {
      id: 'container',
      header: t('truckVisitMonitor.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="container-number" className="mono-id text-ink">
          {row.container_number_display}
        </span>
      ),
    },
    { id: 'company', header: t('truckVisitMonitor.columns.company'), className: 'max-xl:min-w-36', cell: (row) => row.company_name },
    {
      id: 'lanes',
      header: t('truckVisitMonitor.columns.lanes'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="monitor-lanes">
          {row.lane_in?.label ?? NO_VALUE} / {row.lane_out?.label ?? NO_VALUE}
        </span>
      ),
    },
    {
      id: 'gated-in-at',
      header: t('truckVisitMonitor.columns.gatedInAt'),
      className: 'whitespace-nowrap',
      cell: (row) => <ShortTime value={row.gated_in_at} />,
    },
    {
      id: 'dwell',
      header: t('truckVisitMonitor.columns.dwell'),
      className: 'whitespace-nowrap',
      cell: (row) => {
        const dwell = dwellFor(row, now)
        return <span data-slot="monitor-dwell" className="tabular-nums">{dwell ? t(dwell.key, dwell.values) : NO_VALUE}</span>
      },
    },
    {
      id: 'status',
      header: t('truckVisitMonitor.columns.status'),
      className: 'max-xl:min-w-40',
      cell: (row) => {
        const chip = statusChip(row.status)
        return (
          <span data-slot="monitor-status" data-status={row.status} className="flex flex-wrap items-center gap-1.5">
            <Chip variant={chip.variant}>{t(chip.key)}</Chip>
            {row.waiting && (
              <Chip variant={WAITING_CHIP.variant} data-slot="monitor-waiting">
                {t(WAITING_CHIP.key)}
              </Chip>
            )}
          </span>
        )
      },
    },
  ]

  return (
    <DataTable
      label={t('truckVisitMonitor.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.code}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-240"
    />
  )
}

/** Giờ ngắn "09:38 26/11" (giờ Việt Nam), hoặc "—" khi chưa có hay không đọc được. */
function ShortTime({ value }: { value: string | null }) {
  if (!value || !Number.isFinite(Date.parse(value))) return <span>{NO_VALUE}</span>
  return (
    <time dateTime={value} className="tabular-nums">
      {formatShortDateTime(value)}
    </time>
  )
}
