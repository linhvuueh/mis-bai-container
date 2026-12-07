import { Link } from '@tanstack/react-router'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { KpiOut } from '@/client'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { yardStock, type StockRow } from '@/features/kpi-report/rules'
import { formatDateTime, formatInteger, formatPercent } from '@/lib/format'

// Tồn bãi theo block/khu của S2 (story 8.3 phần A): breakdown của KPI YARD_FILL tại cuối khoảng lọc (máy
// chủ replay sự kiện khi cuối khoảng ở quá khứ), theo khu và theo block trong phạm vi lọc. Mỗi block có
// link "Mở block" sang D2. Chỉ đọc.

const LINK =
  'label inline-flex min-h-8 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2 max-lg:min-h-11'

export function YardStock({ kpis, at }: { kpis: readonly KpiOut[]; at: string }) {
  const { t } = useTranslation()
  const headingId = useId()
  const { blocks, zones } = yardStock(kpis)
  const percent = (value: number | null) => (value === null ? '–' : formatPercent(value))
  const columns: DataTableColumn<StockRow>[] = [
    { id: 'zone', header: t('kpiReport.stock.columns.zone'), cell: (row) => row.zone },
    { id: 'block', header: t('kpiReport.stock.columns.block'), cell: (row) => <span className="mono-id">{row.block}</span> },
    {
      id: 'used',
      header: t('kpiReport.stock.columns.used'),
      className: 'text-right',
      cell: (row) => (
        <span className="tabular-nums">
          {t('kpiReport.stock.used', { occupied: formatInteger(row.occupied), capacity: formatInteger(row.capacity) })}
        </span>
      ),
    },
    {
      id: 'percent',
      header: t('kpiReport.stock.columns.percent'),
      className: 'text-right',
      cell: (row) => <span className="tabular-nums">{percent(row.percent)}</span>,
    },
    {
      id: 'action',
      header: <span className="sr-only">{t('kpiReport.stock.columns.action')}</span>,
      cell: (row) => (
        <Link to="/bai/$code" params={{ code: row.block }} aria-label={t('kpiReport.stock.openLabel', { code: row.block })} className={LINK}>
          {t('kpiReport.stock.open')}
        </Link>
      ),
    },
  ]

  return (
    <section aria-labelledby={headingId} data-slot="yard-stock" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h2 id={headingId} className="title">
          {t('kpiReport.stock.heading')}
        </h2>
        <p className="body-sm text-slate tabular-nums">{t('kpiReport.stock.at', { at: formatDateTime(at) })}</p>
      </div>
      {blocks.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-slate">
          {t('kpiReport.stock.empty')}
        </p>
      ) : (
        <>
          <dl aria-label={t('kpiReport.stock.zones')} className="grid gap-3 sm:grid-cols-2">
            {zones.map((zone) => (
              <div key={zone.zone} data-zone={zone.zone} className="flex flex-col gap-1 rounded-xl bg-panel p-4">
                <dt className="body-sm font-medium text-slate">{t('kpiReport.filters.zoneValue', { zone: zone.zone })}</dt>
                <dd className="flex flex-wrap items-baseline gap-x-3">
                  <span className="heading tabular-nums">{percent(zone.percent)}</span>
                  <span className="label text-muted-foreground tabular-nums">
                    {t('kpiReport.stock.used', { occupied: formatInteger(zone.occupied), capacity: formatInteger(zone.capacity) })}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
          <DataTable
            label={t('kpiReport.stock.blocks')}
            columns={columns}
            rows={blocks}
            rowKey={(row) => row.block}
            minWidthClassName="max-lg:min-w-[32rem]"
          />
        </>
      )}
    </section>
  )
}
