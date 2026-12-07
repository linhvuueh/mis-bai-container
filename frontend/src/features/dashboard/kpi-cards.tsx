import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { KpiOut } from '@/client'
import { DefinitionPopover } from '@/components/ui/definition-popover'
import { DELTA_ARROWS, deltaSign, kpiCards, type KpiCard, type KpiDelta } from '@/features/dashboard/rules'
import { formatDecimal, formatInteger, formatPercent } from '@/lib/format'

// Thẻ KPI của S1 (story 8.2; UX-DR64): mỗi KPI hôm nay một thẻ gồm tên, giá trị kèm đơn vị, số mẫu, giá
// trị cả ngày hôm qua kèm chênh lệch (mũi tên chữ ▲/▼, không màu trạng thái), nút "Định nghĩa" mở câu
// định nghĩa của máy chủ. Chưa có mẫu (`value` null) thì "Chưa có dữ liệu", không hiện 0; hôm qua chưa có
// (hay máy chủ không trả) thì "Hôm qua (cả ngày): chưa có dữ liệu". KPI ảnh chụp (`ORDERS_BY_STATUS`) không
// thành thẻ (khối "Lệnh theo trạng thái" riêng, yard-fill.tsx). Lưới thẻ: 1 cột, 2 cột từ 640px, 3 cột từ 1280px.

/** Giá trị KPI kèm đơn vị: phần trăm "22,2%", còn lại "14 phút", "1,8 lệnh/giờ". */
function formatKpiValue(value: number, unit: string): string {
  return unit === '%' ? formatPercent(value) : `${formatDecimal(value)} ${unit}`
}

export function KpiCards({ today, yesterday }: { today: readonly KpiOut[]; yesterday: readonly KpiOut[] }) {
  const { t } = useTranslation()
  const headingId = useId()

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <h2 id={headingId} className="title">
        {t('dashboard.kpis.heading')}
      </h2>
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {kpiCards(today, yesterday).map((card) => (
          <KpiCardItem key={card.today.code} card={card} />
        ))}
      </ul>
    </section>
  )
}

function KpiCardItem({ card }: { card: KpiCard }) {
  const { t } = useTranslation()
  const { today: kpi, yesterday } = card
  const p95 = kpi.extra.p95

  return (
    <li data-kpi={kpi.code} className="flex flex-col gap-2 rounded-xl bg-panel p-4">
      <div className="flex items-start justify-between gap-2">
        <h3 className="body-sm font-medium text-slate">{kpi.title}</h3>
        <DefinitionPopover
          label={t('dashboard.kpis.definition')}
          subject={kpi.title}
          definition={kpi.definition}
          className="-mt-1 -mr-1.5 shrink-0"
        />
      </div>
      <p data-slot="kpi-value" className="heading tabular-nums">
        {kpi.value === null ? (
          <span className="body text-muted-foreground">{t('dashboard.kpis.noData')}</span>
        ) : (
          formatKpiValue(kpi.value, kpi.unit)
        )}
      </p>
      <p className="label flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground tabular-nums">
        <span data-slot="kpi-sample">{t('dashboard.kpis.sample', { count: formatInteger(kpi.sample_size) })}</span>
        {p95 !== undefined && p95 !== null && (
          <span data-slot="kpi-p95">{t('dashboard.kpis.p95', { value: formatDecimal(p95), unit: kpi.unit })}</span>
        )}
      </p>
      <div data-slot="kpi-yesterday" className="label mt-auto flex flex-wrap gap-x-3 gap-y-1 border-t border-line pt-2 text-slate tabular-nums">
        <span>
          {yesterday === null || yesterday.value === null
            ? t('dashboard.kpis.yesterdayNoData')
            : t('dashboard.kpis.yesterday', { value: formatKpiValue(yesterday.value, yesterday.unit) })}
        </span>
        {card.delta && <DeltaText delta={card.delta} unit={kpi.unit} />}
      </div>
    </li>
  )
}

/** Chênh lệch hôm nay so với hôm qua: "▲ +1,2 điểm %", "▼ −3,5 phút", "= không đổi". Chữ màu mực,
 *  không xanh/đỏ (tăng không phải lúc nào cũng tốt). */
function DeltaText({ delta, unit }: { delta: KpiDelta; unit: string }) {
  const { t } = useTranslation()
  const params = {
    arrow: DELTA_ARROWS[delta.direction],
    sign: deltaSign(delta.direction),
    amount: formatDecimal(delta.amount),
    unit,
  }
  const text =
    delta.direction === 'same'
      ? t('dashboard.kpis.same')
      : delta.points
        ? t('dashboard.kpis.deltaPoints', params)
        : t('dashboard.kpis.deltaUnit', params)

  return (
    <span data-slot="kpi-delta" data-direction={delta.direction} className="font-semibold text-ink">
      {text}
    </span>
  )
}
