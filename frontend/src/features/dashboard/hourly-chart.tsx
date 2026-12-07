import { LineChart as LineChartIcon, Table2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from 'recharts'

import type { HourBucketOut } from '@/client'
import { Button } from '@/components/ui/button'
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { hourlyRows, hourlyTotal, lastPoint, type HourRow } from '@/features/dashboard/rules'
import { formatInteger } from '@/lib/format'

// Biểu đồ "Nâng hạ theo giờ" của S1 (story 8.2; UX-DR25, EXPERIENCE.md "Biểu đồ KPI"): biểu đồ đường
// shadcn (components/ui/chart.tsx, recharts), 24 giờ theo giờ Việt Nam, hai chuỗi trên một trục: hôm nay
// nét liền màu `graphite` (`--chart-1`; theme tối là `ink-dark`), hôm qua nét đứt màu `heatmap-3`
// (`--chart-2`). Chuỗi phân biệt bằng cả màu lẫn kiểu nét; chú giải có mẫu nét ở trên, nhãn tên đặt
// trực tiếp ở cuối mỗi đường (chữ màu mực, không mang màu chuỗi). Không dùng màu trạng thái hay mint.
// Đường hôm nay dừng ở giờ hiện tại; giờ đang chạy (chưa trọn) ghi "(đang chạy)" trong tooltip và bảng. Nút "Xem dạng bảng" đổi sang bảng giờ / hôm nay / hôm qua.

const CHART_CONFIG = {
  today: { label: 'today', color: 'var(--chart-1)' },
  yesterday: { label: 'yesterday', color: 'var(--chart-2)' },
} satisfies ChartConfig

const DASH = '6 4'

export function HourlyChart({
  today,
  yesterday,
}: {
  today: readonly HourBucketOut[]
  yesterday: readonly HourBucketOut[]
}) {
  const { t } = useTranslation()
  const headingId = useId()
  const [tableView, setTableView] = useState(false)
  const rows = hourlyRows(today, yesterday)
  const config = {
    today: { ...CHART_CONFIG.today, label: t('dashboard.chart.today') },
    yesterday: { ...CHART_CONFIG.yesterday, label: t('dashboard.chart.yesterday') },
  } satisfies ChartConfig

  return (
    <section aria-labelledby={headingId} data-slot="hourly-chart" className="flex flex-col gap-3 rounded-xl bg-panel p-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex flex-col gap-1">
          <h2 id={headingId} className="title">
            {t('dashboard.chart.heading')}
          </h2>
          <p className="body-sm text-slate">{t('dashboard.chart.description')}</p>
        </div>
        <Button variant="secondary" size="row" aria-pressed={tableView} onClick={() => setTableView((value) => !value)}>
          {tableView ? <LineChartIcon aria-hidden="true" className="size-4" /> : <Table2 aria-hidden="true" className="size-4" />}
          {tableView ? t('dashboard.chart.viewChart') : t('dashboard.chart.viewTable')}
        </Button>
      </div>

      {tableView ? <HourlyTable rows={rows} /> : <HourlyLines rows={rows} config={config} />}
    </section>
  )
}

function HourlyLines({ rows, config }: { rows: HourRow[]; config: ChartConfig }) {
  const { t } = useTranslation()
  const todayEnd = lastPoint(rows, 'today')
  const yesterdayEnd = lastPoint(rows, 'yesterday')

  const inProgress = t('dashboard.chart.inProgress')
  return (
    <div className="flex flex-col gap-2">
      <ul className="label flex flex-wrap gap-x-4 gap-y-1 text-slate" aria-label={t('dashboard.chart.heading')}>
        <LegendItem dashed={false} color="var(--chart-1)" text={t('dashboard.chart.today')} />
        <LegendItem dashed color="var(--chart-2)" text={t('dashboard.chart.yesterday')} />
      </ul>
      <ChartContainer
        config={config}
        role="img"
        aria-label={t('dashboard.chart.label', {
          today: formatInteger(hourlyTotal(rows, 'today')),
          yesterday: formatInteger(hourlyTotal(rows, 'yesterday')),
        })}
        className="aspect-auto h-64 w-full"
      >
        <LineChart data={rows} margin={{ top: 12, right: 72, bottom: 0, left: 0 }} accessibilityLayer={false}>
          <CartesianGrid vertical={false} />
          <XAxis dataKey="label" tickLine={false} axisLine={false} interval={2} tickMargin={8} />
          <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={36} />
          <ChartTooltip
            content={
              <ChartTooltipContent
                indicator="line"
                labelFormatter={(label, payload) =>
                  (payload[0]?.payload as HourRow | undefined)?.todayInProgress ? `${label} ${inProgress}` : label
                }
              />
            }
          />
          <Line
            dataKey="yesterday"
            type="linear"
            stroke="var(--color-yesterday)"
            strokeWidth={2}
            strokeDasharray={DASH}
            dot={false}
            activeDot={{ r: 4 }}
            connectNulls={false}
            isAnimationActive={false}
            label={(props: EndLabelProps) => <EndLabel {...props} end={yesterdayEnd} text={t('dashboard.chart.yesterday')} />}
          />
          <Line
            dataKey="today"
            type="linear"
            stroke="var(--color-today)"
            strokeWidth={2}
            dot={false}
            activeDot={{ r: 4 }}
            connectNulls={false}
            isAnimationActive={false}
            label={(props: EndLabelProps) => <EndLabel {...props} end={todayEnd} text={t('dashboard.chart.today')} />}
          />
        </LineChart>
      </ChartContainer>
    </div>
  )
}

type EndLabelProps = { x?: number | string; y?: number | string; index?: number }

/** Nhãn tên ở cuối đường: chỉ vẽ ở điểm cuối có số của chuỗi. */
function EndLabel({ x, y, index, end, text }: EndLabelProps & { end: HourRow | null; text: string }) {
  if (end === null || index !== end.hour) return null
  return (
    <text x={Number(x) + 8} y={Number(y)} dy={4} className="fill-ink text-[13px] font-medium">
      {text}
    </text>
  )
}

/** Mục chú giải: mẫu nét (liền hoặc đứt) đúng màu chuỗi, chữ màu mực. */
function LegendItem({ dashed, color, text }: { dashed: boolean; color: string; text: string }) {
  return (
    <li className="flex items-center gap-1.5">
      <svg aria-hidden="true" width="24" height="8" className="shrink-0">
        <line x1="0" y1="4" x2="24" y2="4" stroke={color} strokeWidth="2" strokeDasharray={dashed ? DASH : undefined} />
      </svg>
      <span>{text}</span>
    </li>
  )
}

function HourlyTable({ rows }: { rows: HourRow[] }) {
  const { t } = useTranslation()
  const count = (value: number | null) => (value === null ? t('dashboard.chart.notYet') : formatInteger(value))
  const columns: DataTableColumn<HourRow>[] = [
    { id: 'hour', header: t('dashboard.chart.columns.hour'), cell: (row) => <span className="tabular-nums">{row.label}</span> },
    {
      id: 'today',
      header: t('dashboard.chart.columns.today'),
      cell: (row) => (
        <span className="tabular-nums">
          {count(row.today)}
          {row.todayInProgress && ` ${t('dashboard.chart.inProgress')}`}
        </span>
      ),
      className: 'text-right',
    },
    {
      id: 'yesterday',
      header: t('dashboard.chart.columns.yesterday'),
      cell: (row) => <span className="tabular-nums">{count(row.yesterday)}</span>,
      className: 'text-right',
    },
  ]

  return (
    <div className="flex flex-col gap-2">
      <DataTable
        label={t('dashboard.chart.heading')}
        columns={columns}
        rows={rows}
        rowKey={(row) => row.hour}
      />
      <p className="body-sm font-medium tabular-nums" data-slot="hourly-total">
        {t('dashboard.chart.total', {
          today: formatInteger(hourlyTotal(rows, 'today')),
          yesterday: formatInteger(hourlyTotal(rows, 'yesterday')),
        })}
      </p>
    </div>
  )
}
