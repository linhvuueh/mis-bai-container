import { useEffect, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { TruckVisitOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { visitStatusChip } from '@/features/gate-in/lane-errors'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { formatTime } from '@/lib/format'
import { cn } from '@/lib/utils'

// "Xem lượt" của dải tra lượt trên G2 (story 5.5 phần B; UX-DR47): khối chỉ đọc ngay trên G2, không rời
// màn. Mã lượt, chip trạng thái lượt (nhãn như nhật ký/K3), loại giao dịch, số container, giờ gate-in,
// làn vào; nút "Đóng" trả focus về nơi gọi. Tiêu đề khối nhận focus khi mở.

interface VisitSummaryProps {
  visit: TruckVisitOut
  onClose: () => void
}

export function VisitSummary({ visit, onClose }: VisitSummaryProps) {
  const { t } = useTranslation()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const chip = visitStatusChip(visit.status)
  const none = t('gateIn.visitSummary.none')

  useEffect(() => {
    headingRef.current?.focus()
  }, [])

  const rows: { key: string; label: string; value: ReactNode; mono?: boolean }[] = [
    { key: 'code', label: t('gateIn.visitSummary.code'), value: visit.code, mono: true },
    {
      key: 'status',
      label: t('gateIn.visitSummary.status'),
      value: (
        <Chip variant={chip.variant} size="field" data-slot="visit-status-chip">
          {t(chip.labelKey)}
        </Chip>
      ),
    },
    { key: 'kind', label: t('gateIn.visitSummary.kind'), value: t(KIND_KEYS[visit.transaction.kind]) },
    { key: 'container', label: t('gateIn.visitSummary.container'), value: visit.transaction.container_number_display, mono: true },
    { key: 'gatedInAt', label: t('gateIn.visitSummary.gatedInAt'), value: visit.gated_in_at ? formatTime(visit.gated_in_at) : none },
    { key: 'laneIn', label: t('gateIn.visitSummary.laneIn'), value: visit.lane_in?.label ?? none },
  ]

  return (
    <section aria-labelledby="g2-xem-luot" data-slot="visit-summary" className="flex flex-col gap-3 rounded-lg bg-mist p-3">
      <h3 ref={headingRef} id="g2-xem-luot" tabIndex={-1} className="body-field font-semibold text-ink focus-visible:outline-offset-4">
        {t('gateIn.visitSummary.heading', { code: visit.code })}
      </h3>
      <dl className="flex flex-col">
        {rows.map((row) => (
          <div
            key={row.key}
            data-field={row.key}
            className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line py-2 last:border-b-0"
          >
            <dt className="label-field text-slate">{row.label}</dt>
            <dd className={cn('body-field min-w-0 text-right break-words text-ink', row.mono && 'font-mono')}>{row.value}</dd>
          </div>
        ))}
      </dl>
      <Button type="button" variant="secondary" className="h-12 w-full" data-slot="visit-summary-close" onClick={onClose}>
        {t('gateIn.visitSummary.close')}
      </Button>
    </section>
  )
}
