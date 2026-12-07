import { Link } from '@tanstack/react-router'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { BlockOverviewOut, KpiOut, ZonesOut } from '@/client'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { statusRows } from '@/features/dashboard/rules'
import { formatInteger, formatPercent } from '@/lib/format'

// Hai khối số liệu hiện tại của S1 (story 8.2): tồn bãi và lấp đầy theo khu và theo block (cùng số với
// D1, máy chủ đếm như GET /api/yard/overview không lọc), mỗi dòng block có link "Mở block" sang D2; số
// lệnh theo trạng thái (breakdown của KPI `ORDERS_BY_STATUS`), nhãn tiếng Việt. Chỉ đọc: không có nút
// thao tác nghiệp vụ.

const LINK =
  'label inline-flex min-h-8 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2 max-lg:min-h-11'

export function YardFill({ blocks, zones }: { blocks: readonly BlockOverviewOut[]; zones: ZonesOut }) {
  const { t } = useTranslation()
  const headingId = useId()
  const columns: DataTableColumn<BlockOverviewOut>[] = [
    { id: 'block', header: t('dashboard.fill.columns.block'), cell: (block) => <span className="mono-id">{block.code}</span> },
    {
      id: 'used',
      header: t('dashboard.fill.columns.used'),
      cell: (block) => (
        <span className="tabular-nums">
          {t('dashboard.fill.used', { occupied: formatInteger(block.occupied), capacity: formatInteger(block.capacity) })}
        </span>
      ),
      className: 'text-right',
    },
    {
      id: 'percent',
      header: t('dashboard.fill.columns.percent'),
      cell: (block) => <span className="tabular-nums">{formatPercent(block.fill_percent)}</span>,
      className: 'text-right',
    },
    {
      id: 'action',
      header: <span className="sr-only">{t('dashboard.fill.columns.action')}</span>,
      cell: (block) => (
        <Link
          to="/bai/$code"
          params={{ code: block.code }}
          aria-label={t('dashboard.fill.openLabel', { code: block.code })}
          className={LINK}
        >
          {t('dashboard.fill.open')}
        </Link>
      ),
    },
  ]

  return (
    <section aria-labelledby={headingId} data-slot="yard-fill" className="flex flex-col gap-3">
      <h2 id={headingId} className="title">
        {t('dashboard.fill.heading')}
      </h2>
      {blocks.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-slate">
          {t('dashboard.fill.empty')}
        </p>
      ) : (
        <>
          <dl aria-label={t('dashboard.fill.zones')} className="grid gap-3 sm:grid-cols-2">
            {(['F', 'H'] as const).map((zone) => (
              <div key={zone} data-zone={zone} className="flex flex-col gap-1 rounded-xl bg-panel p-4">
                <dt className="body-sm font-medium text-slate">{t('dashboard.fill.zone', { zone })}</dt>
                <dd className="flex flex-wrap items-baseline gap-x-3">
                  <span className="heading tabular-nums">{formatPercent(zones[zone].fill_percent)}</span>
                  <span className="label text-muted-foreground tabular-nums">
                    {t('dashboard.fill.used', {
                      occupied: formatInteger(zones[zone].occupied),
                      capacity: formatInteger(zones[zone].capacity),
                    })}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
          <DataTable
            label={t('dashboard.fill.blocks')}
            columns={columns}
            rows={blocks}
            rowKey={(block) => block.code}
            minWidthClassName="max-lg:min-w-[28rem]"
          />
        </>
      )}
    </section>
  )
}

export function OrdersByStatus({ kpis }: { kpis: readonly KpiOut[] }) {
  const { t } = useTranslation()
  const headingId = useId()
  const rows = statusRows(kpis)
  // Tổng là giá trị KPI của máy chủ, không cộng lại ở đây; thiếu KPI thì báo chưa có dữ liệu, không hiện 0.
  const total = kpis.find((kpi) => kpi.code === 'ORDERS_BY_STATUS')?.value ?? null

  return (
    <section aria-labelledby={headingId} data-slot="orders-by-status" className="flex flex-col gap-3 rounded-xl bg-panel p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id={headingId} className="title">
          {t('dashboard.orders.heading')}
        </h2>
        {total !== null && (
          <p className="label text-slate tabular-nums">{t('dashboard.orders.total', { count: formatInteger(total) })}</p>
        )}
      </div>
      {total === null ? (
        <p role="status" data-slot="orders-no-data" className="body-sm text-slate">
          {t('dashboard.kpis.noData')}
        </p>
      ) : (
        <dl className="grid grid-cols-2 gap-x-6 sm:grid-cols-3 xl:grid-cols-4">
          {rows.map((row) => (
            <div key={row.status} data-status={row.status} className="flex items-baseline justify-between gap-2 border-b border-line py-2">
              <dt className="body-sm text-slate">{t(`dashboard.orders.status.${row.status}`)}</dt>
              <dd className="body-sm font-semibold tabular-nums">{formatInteger(row.count)}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  )
}
