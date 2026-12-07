import { BarChart3, Table2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bar, BarChart, CartesianGrid, LabelList, XAxis, YAxis } from 'recharts'

import type { KpiCode, KpiOut } from '@/client'
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { DefinitionPopover } from '@/components/ui/definition-popover'
import { chartDimension, chartRows, ignoredFilters, type ChartRow } from '@/features/kpi-report/rules'
import { formatDecimal, formatInteger, formatPercent } from '@/lib/format'

// Khối KPI của S2 · Báo cáo KPI (story 8.3 phần A; UX-DR25, UX-DR65): mỗi KPI một khối gồm tên, giá trị kèm
// đơn vị, số mẫu, p95 (hai KPI thời gian), nút "Định nghĩa" (câu của máy chủ), các bộ lọc KPI không áp dụng
// được. KPI có breakdown thì thêm biểu đồ cột một chuỗi màu `graphite` (`--chart-1`; theme tối `ink-dark`),
// cột bo 4px ở đầu, nhãn giá trị đặt trực tiếp trên cột (chữ màu mực), tooltip khi rê; không màu trạng thái,
// không mint. Nút "Xem dạng bảng" đổi sang bảng cùng số. Chưa có mẫu (`value` null) thì "Chưa có dữ liệu".

const RATIO_KEYS: Partial<Record<KpiCode, `kpiReport.kpis.ratio.${'RESHUFFLE_RATE' | 'RTG_PRODUCTIVITY' | 'YARD_FILL' | 'ORDERS_BY_STATUS'}`>> = {
  RESHUFFLE_RATE: 'kpiReport.kpis.ratio.RESHUFFLE_RATE',
  RTG_PRODUCTIVITY: 'kpiReport.kpis.ratio.RTG_PRODUCTIVITY',
  YARD_FILL: 'kpiReport.kpis.ratio.YARD_FILL',
  ORDERS_BY_STATUS: 'kpiReport.kpis.ratio.ORDERS_BY_STATUS',
}

const CHART_CONFIG = { bar: { label: 'bar', color: 'var(--chart-1)' } } satisfies ChartConfig

/** Giá trị KPI kèm đơn vị: phần trăm "22,2%", số lệnh "12 lệnh", còn lại "14 phút", "1,8 lệnh/giờ". */
function formatKpiValue(value: number, unit: string): string {
  if (unit === '%') return formatPercent(value)
  if (unit === 'lệnh') return `${formatInteger(value)} ${unit}`
  return `${formatDecimal(value)} ${unit}`
}

/** Nhãn ngắn trên cột: không kèm đơn vị dài (đơn vị ghi ở mô tả biểu đồ). */
function shortValue(value: number | null, unit: string): string {
  if (value === null) return '–'
  if (unit === '%') return formatPercent(value)
  if (unit === 'lệnh') return formatInteger(value)
  return formatDecimal(value)
}

export function KpiSection({ kpis }: { kpis: readonly KpiOut[] }) {
  const { t } = useTranslation()
  const headingId = useId()

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <h2 id={headingId} className="title">
        {t('kpiReport.kpis.heading')}
      </h2>
      <ul className="grid gap-4 xl:grid-cols-2">
        {kpis.map((kpi) => (
          <KpiBlock key={kpi.code} kpi={kpi} />
        ))}
      </ul>
    </section>
  )
}

function KpiBlock({ kpi }: { kpi: KpiOut }) {
  const { t } = useTranslation()
  const [tableView, setTableView] = useState(false)
  const rows = chartRows(kpi)
  const ignored = ignoredFilters(kpi.ignored_filters).map((item) => ('key' in item ? t(item.key) : item.name))
  const p95 = kpi.extra.p95

  return (
    <li data-kpi={kpi.code} className="flex min-w-0 flex-col gap-3 rounded-xl bg-panel p-4">
      <div className="flex items-start justify-between gap-2">
        <h3 className="body font-medium">{kpi.title}</h3>
        <DefinitionPopover
          label={t('kpiReport.kpis.definition')}
          subject={kpi.title}
          definition={kpi.definition}
          className="-mt-1 -mr-1.5 shrink-0"
        />
      </div>
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <p data-slot="kpi-value" className="heading tabular-nums">
          {kpi.value === null ? (
            <span className="body text-muted-foreground">{t('kpiReport.kpis.noData')}</span>
          ) : (
            formatKpiValue(kpi.value, kpi.unit)
          )}
        </p>
        <p className="label flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground tabular-nums">
          <span data-slot="kpi-sample">{t('kpiReport.kpis.sample', { count: formatInteger(kpi.sample_size) })}</span>
          {p95 !== undefined && p95 !== null && (
            <span data-slot="kpi-p95">{t('kpiReport.kpis.p95', { value: formatDecimal(p95), unit: kpi.unit })}</span>
          )}
        </p>
      </div>
      {ignored.length > 0 && (
        <p data-slot="kpi-ignored" className="body-sm text-slate">
          {t('kpiReport.kpis.ignored', { filters: ignored.join(', ') })}
        </p>
      )}
      {rows.length > 0 && (
        <div className="flex flex-col gap-2 border-t border-line pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="label text-slate">
              {t(`kpiReport.kpis.by.${chartDimension(kpi) ?? 'ZONE'}`)}
            </p>
            <Button
              variant="secondary"
              size="row"
              aria-pressed={tableView}
              aria-label={`${tableView ? t('kpiReport.kpis.viewChart') : t('kpiReport.kpis.viewTable')}: ${kpi.title}`}
              onClick={() => setTableView((value) => !value)}
            >
              {tableView ? <BarChart3 aria-hidden="true" className="size-4" /> : <Table2 aria-hidden="true" className="size-4" />}
              {tableView ? t('kpiReport.kpis.viewChart') : t('kpiReport.kpis.viewTable')}
            </Button>
          </div>
          {tableView ? <BreakdownTable kpi={kpi} rows={rows} /> : <BreakdownBars kpi={kpi} rows={rows} />}
        </div>
      )}
    </li>
  )
}

function BreakdownBars({ kpi, rows }: { kpi: KpiOut; rows: ChartRow[] }) {
  const { t } = useTranslation()
  const config = { bar: { ...CHART_CONFIG.bar, label: kpi.title } } satisfies ChartConfig
  // Nhiều cột (24 block): nhãn trục nghiêng bớt chỗ, nhãn giá trị nhỏ lại.
  const dense = rows.length > 12

  return (
    <ChartContainer
      config={config}
      role="img"
      aria-label={t('kpiReport.kpis.chartLabel', { title: kpi.title, count: rows.length })}
      className="aspect-auto h-56 w-full"
    >
      <BarChart data={rows} margin={{ top: 20, right: 4, bottom: 0, left: 0 }} barCategoryGap={2} accessibilityLayer={false}>
        <CartesianGrid vertical={false} />
        <XAxis dataKey="label" tickLine={false} axisLine={false} interval={0} tickMargin={6} fontSize={dense ? 11 : 13} />
        <YAxis allowDecimals={kpi.unit !== 'lệnh'} tickLine={false} axisLine={false} width={40} />
        <ChartTooltip
          cursor={{ fillOpacity: 0.08 }}
          content={
            <ChartTooltipContent
              hideIndicator
              formatter={(_, __, item) => {
                const row = item.payload as ChartRow
                return (
                  <span className="tabular-nums">
                    {row.value === null ? t('kpiReport.kpis.noData') : formatKpiValue(row.value, kpi.unit)}
                  </span>
                )
              }}
            />
          }
        />
        <Bar dataKey="bar" fill="var(--color-bar)" radius={[4, 4, 0, 0]} isAnimationActive={false}>
          <LabelList
            dataKey="value"
            position="top"
            className="fill-ink"
            fontSize={dense ? 11 : 13}
            formatter={(value: unknown) => shortValue(typeof value === 'number' ? value : null, kpi.unit)}
          />
        </Bar>
      </BarChart>
    </ChartContainer>
  )
}

function BreakdownTable({ kpi, rows }: { kpi: KpiOut; rows: ChartRow[] }) {
  const { t } = useTranslation()
  const dimension = chartDimension(kpi) ?? 'ZONE'
  const columns: DataTableColumn<ChartRow>[] = [
    { id: 'label', header: t(`kpiReport.kpis.dimension.${dimension}`), cell: (row) => row.label },
    {
      id: 'value',
      header: t('kpiReport.kpis.columns.value'),
      className: 'text-right',
      cell: (row) => (
        <span className="tabular-nums">
          {row.value === null ? t('kpiReport.kpis.noData') : formatKpiValue(row.value, kpi.unit)}
        </span>
      ),
    },
  ]
  // Cột tử số / mẫu số chỉ cho KPI có breakdown dạng tỷ số, tên cột nói rõ chia gì cho gì.
  const ratioKey = RATIO_KEYS[kpi.code]
  if (ratioKey) {
    columns.push({
      id: 'ratio',
      header: t(ratioKey),
      className: 'text-right',
      cell: (row) => (
        <span className="tabular-nums">
          {formatInteger(row.numerator)} / {formatInteger(row.denominator)}
        </span>
      ),
    })
  }

  return <DataTable label={kpi.title} columns={columns} rows={rows} rowKey={(row) => row.key} />
}
