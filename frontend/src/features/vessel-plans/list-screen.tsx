import { Link, useNavigate } from '@tanstack/react-router'
import { Check, Pause, Play } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { listVesselPlans, type VesselPlanPageOut, type VesselPlanRowOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { vesselPlanKeys } from '@/features/vessel-plans/queries'
import {
  canShowMore,
  FILTER_OPTIONS,
  filterStatus,
  nextLimit,
  PLAN_PAGE_SIZE,
  planStatusChip,
  type PlanStatusFilter,
  type VesselPlanSearch,
} from '@/features/vessel-plans/rules'
import { unwrap } from '@/lib/api'
import { formatInteger, formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { cn } from '@/lib/utils'

// D3 · Kế hoạch tàu, danh sách (/ke-hoach-tau; FR-12(a), UX-DR52; story 6.2 phần B). Bề mặt: kế hoạch
// tàu, bảng dày của Điều độ/Quản trị, máy tính · Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối.
// Câu hỏi chính: kế hoạch nào đang chờ mình duyệt, kế hoạch nào còn đang tạo gợi ý? Chỉ xem (sửa dòng,
// tính lại, hủy, duyệt ở story 6.3/6.4).
//
// - Đọc GET /api/vessel-plans (mới nhất trước) qua `usePolledQuery` (3 giây) kèm dòng độ mới và nút
//   "Tạm dừng cập nhật"/"Tiếp tục" (`aria-pressed`), như D6.
// - Lọc trạng thái là nhóm nút `aria-pressed` (Tất cả · Đang tạo gợi ý · Chờ duyệt · Đã duyệt · Đã hủy),
//   giữ trong URL `?trang-thai=` (rules.ts `validateVesselPlanSearch`; giá trị lạ là "Tất cả").
// - Nạp 50 dòng; "Xem thêm" nạp thêm 50 tới trần 200 của API. Đổi lọc thì về 50 dòng.
// - Cột: mã (`mono-id`, link tới chi tiết, mang theo bộ lọc), chuyến, trạng thái (chip theo trạng thái,
//   chữ là `status_label`), số lệnh, dỡ/xếp, giờ tạo.
// - Trạng thái: lần đầu là skeleton bảng; lỗi lần đầu là câu lỗi kèm "Thử lại"; poll lỗi thì giữ bảng
//   cũ; trống thì "Chưa có kế hoạch tàu nào…" kèm link tới D4 Tàu/chuyến (nơi import danh sách dỡ/xếp).

export function VesselPlanListScreen({ me, search }: { me: Me; search: VesselPlanSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/ke-hoach-tau' })
  const [paused, setPaused] = useState(false)
  const filter = search['trang-thai']
  const status = filterStatus(filter)
  // Số dòng nạp theo lọc: đổi lọc thì về một trang.
  const [more, setMore] = useState<{ filter: PlanStatusFilter | undefined; limit: number }>({ filter, limit: PLAN_PAGE_SIZE })
  // Đổi lọc thì bỏ số đã "Xem thêm" (quay lại lọc cũ cũng về 50, không hiện lại 100 dòng cũ).
  if (more.filter !== filter) setMore({ filter, limit: PLAN_PAGE_SIZE })
  const limit = more.filter === filter ? more.limit : PLAN_PAGE_SIZE

  const plans = usePolledQuery<VesselPlanPageOut>({
    queryKey: vesselPlanKeys.list(status, limit),
    queryFn: (request) => unwrap(listVesselPlans({ query: { status, limit }, ...request })),
    paused,
  })

  const page = plans.data
  const switching = plans.switching
  const shown = page?.items.length ?? 0
  const waiting = page === undefined || (switching && shown === 0)

  function changeFilter(next: PlanStatusFilter | undefined) {
    if (next === filter) return
    void navigate({ to: '/ke-hoach-tau', search: { 'trang-thai': next }, replace: true })
  }

  return (
    <AppShell me={me} heading={t(SCREENS['/ke-hoach-tau'].titleKey)} width={screenWidth('/ke-hoach-tau')}>
      <p role="status" className="sr-only">
        {plans.loading ? t('vesselPlans.loading') : switching ? t('vesselPlans.switching') : ''}
      </p>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div role="group" aria-label={t('vesselPlans.filter.label')} className="flex flex-wrap gap-2">
          {FILTER_OPTIONS.map((option) => (
            <FilterButton key={option.key} pressed={option.value === filter} onClick={() => changeFilter(option.value)}>
              {t(option.key)}
            </FilterButton>
          ))}
        </div>
        {page && (
          <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-2">
            <Freshness
              updatedAt={plans.updatedAt}
              stale={plans.stale}
              refreshing={plans.refreshing}
              onRefresh={plans.refresh}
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
              {paused ? t('vesselPlans.resume') : t('vesselPlans.pause')}
            </Button>
          </div>
        )}
      </div>

      {plans.error ? (
        <LoadError message={t('vesselPlans.error')} error={plans.error} retrying={plans.refreshing} onRetry={plans.refresh} />
      ) : !waiting && shown === 0 ? (
        <div role="status" data-slot="plans-empty" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-slate">
            {filter === undefined ? t('vesselPlans.empty') : t('vesselPlans.emptyFiltered')}
          </p>
          {filter !== undefined ? (
            <Button variant="secondary" size="row" onClick={() => changeFilter(undefined)}>
              {t('vesselPlans.showAll')}
            </Button>
          ) : (
            <Button asChild variant="secondary" size="row">
              <Link to="/quan-tri/tau-chuyen" data-slot="plans-empty-link">
                {t('vesselPlans.toVesselVisits')}
              </Link>
            </Button>
          )}
        </div>
      ) : (
        <div className="flex min-w-0 flex-col gap-3">
          <PlansTable items={waiting ? [] : page.items} loading={waiting} busy={switching} filter={filter} />
          {page && !switching && page.count > shown && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <p data-slot="plans-partial" className="body-sm text-slate tabular-nums">
                {t('vesselPlans.partial', { shown: formatInteger(shown), count: formatInteger(page.count) })}
              </p>
              {canShowMore(limit, shown, page.count) && (
                <Button variant="secondary" size="row" onClick={() => setMore({ filter, limit: nextLimit(limit) })}>
                  {t('vesselPlans.showMore')}
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </AppShell>
  )
}

/** Một lựa chọn của bộ lọc (cùng hình nút lọc của D6): đang chọn thì nền mực kèm icon check, có
 *  `aria-pressed` (không chỉ đổi màu). */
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

interface PlansTableProps {
  items: readonly VesselPlanRowOut[]
  loading: boolean
  busy: boolean
  /** Bộ lọc đang chọn: đi theo link mã để trang chi tiết về lại đúng bộ lọc. */
  filter: PlanStatusFilter | undefined
}

function PlansTable({ items, loading, busy, filter }: PlansTableProps) {
  const { t } = useTranslation()

  const columns: DataTableColumn<VesselPlanRowOut>[] = [
    {
      id: 'code',
      header: t('vesselPlans.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span className="flex flex-col items-start">
          <Link
            to="/ke-hoach-tau/$code"
            params={{ code: row.code }}
            search={{ 'trang-thai': filter }}
            data-slot="plan-code"
            className="mono-id rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
          >
            {row.code}
          </Link>
          {/* Story 6.6 phần C: kế hoạch thay thế (tàu đổi lịch) ghi kế hoạch cũ mà nó thay. */}
          {row.supersedes_code !== null && (
            <span data-slot="plan-supersedes" className="body-sm text-slate">
              {t('vesselPlans.replacement.listSupersedes', { code: row.supersedes_code })}
            </span>
          )}
        </span>
      ),
    },
    {
      id: 'visit',
      header: t('vesselPlans.columns.visit'),
      className: 'max-xl:min-w-40',
      cell: (row) => <span data-slot="plan-visit">{row.visit_code}</span>,
    },
    {
      id: 'status',
      header: t('vesselPlans.columns.status'),
      className: 'max-xl:min-w-36',
      cell: (row) => (
        <span data-slot="plan-status" data-status={row.status}>
          <Chip variant={planStatusChip(row.status)}>{row.status_label}</Chip>
        </span>
      ),
    },
    {
      id: 'orders',
      header: t('vesselPlans.columns.orders'),
      className: 'text-right tabular-nums whitespace-nowrap',
      cell: (row) => <span data-slot="plan-orders">{formatInteger(row.order_count)}</span>,
    },
    {
      id: 'kinds',
      header: t('vesselPlans.columns.kinds'),
      className: 'text-right tabular-nums whitespace-nowrap',
      cell: (row) => (
        <span data-slot="plan-kinds">
          {t('vesselPlans.kindsValue', { discharge: formatInteger(row.discharge_count), load: formatInteger(row.load_count) })}
        </span>
      ),
    },
    {
      id: 'created-at',
      header: t('vesselPlans.columns.createdAt'),
      className: 'whitespace-nowrap',
      cell: (row) =>
        Number.isFinite(Date.parse(row.created_at)) ? (
          <time dateTime={row.created_at} className="tabular-nums">
            {formatShortDateTime(row.created_at)}
          </time>
        ) : (
          <span>{t('vesselPlans.dash')}</span>
        ),
    },
  ]

  return (
    <DataTable
      label={t('vesselPlans.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.code}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-200"
    />
  )
}
