import { ChevronDown } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { OptimizerInfoOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import {
  finalSourceChip,
  jobStatusKey,
  optimizerOpenerId,
  optimizerPanelId,
  reasonSentence,
  violationLines,
} from '@/features/work-orders/optimizer'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { cn } from '@/lib/utils'

// "Chi tiết tối ưu" của D5 (story 7.3 phần B; luật thuần ở optimizer.ts). Bề mặt: Hàng đợi · Chế độ: Vận hành ·
// Núm 2/2/8 · Theme: theo nút Sáng/Tối. Dòng có khối `optimizer` của máy chủ có nút "Chi tiết tối ưu" dưới
// chip nguồn (`aria-expanded`, `aria-controls`; Enter/Space như mọi nút). Bấm mở một vùng ngay dưới dòng
// (hàng mở rộng của DataTable, cạnh khối thao tác nếu đang mở) với ba mục: job (`mono-id`), "Nguồn cuối
// cùng" (chip nguồn như cột Nguồn), lý do theo `reason_kind`; đề xuất bị loại thì thêm mỗi vi phạm một dòng
// "HC-1 — câu". Lệnh không qua bộ tối ưu (gán tay): không có nút.

/** Nút mở/đóng "Chi tiết tối ưu" của một dòng; tên đọc kèm mã lệnh. */
export function OptimizerToggle({
  orderId,
  code,
  open,
  onToggle,
}: {
  orderId: number
  code: string
  open: boolean
  onToggle: () => void
}) {
  const { t } = useTranslation()
  return (
    <Button
      id={optimizerOpenerId(orderId)}
      type="button"
      variant="secondary"
      size="row"
      data-slot="optimizer-toggle"
      aria-label={t('optimizer.toggleLabel', { code })}
      aria-expanded={open}
      aria-controls={open ? optimizerPanelId(orderId) : undefined}
      onClick={onToggle}
    >
      <ChevronDown
        aria-hidden="true"
        className={cn('size-4 motion-safe:transition-transform motion-safe:duration-150', !open && '-rotate-90')}
      />
      {t('optimizer.toggle')}
    </Button>
  )
}

/** Vùng "Chi tiết tối ưu" dưới một dòng. */
export function OptimizerPanel({ orderId, code, info }: { orderId: number; code: string; info: OptimizerInfoOut }) {
  const { t } = useTranslation()
  const chip = finalSourceChip(info.final_source)
  const sentence = reasonSentence(info, t('optimizer.noReason'))
  const lines = info.reason_kind === 'MIP_REJECTED' ? violationLines(info.hc_violations) : []

  return (
    <section
      id={optimizerPanelId(orderId)}
      aria-label={t('optimizer.panelLabel', { code })}
      data-slot="optimizer-panel"
      data-reason={info.reason_kind}
      className="rounded-lg border border-line bg-panel px-4 py-3 whitespace-normal"
    >
      <dl className="grid grid-cols-1 gap-x-8 gap-y-2 sm:grid-cols-[auto_auto_minmax(0,1fr)]">
        <div className="flex flex-col gap-1">
          <dt className="label text-muted-foreground">{t('optimizer.job')}</dt>
          <dd className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span data-slot="optimizer-job" className="mono-id text-ink">
              {info.job_code}
            </span>
            <span data-slot="optimizer-job-status" className="body-sm text-slate">
              {t(jobStatusKey(info.job_status))}
            </span>
          </dd>
        </div>
        <div className="flex flex-col gap-1">
          <dt className="label text-muted-foreground">{t('optimizer.finalSource')}</dt>
          <dd data-slot="optimizer-final-source" data-source={info.final_source ?? undefined}>
            {chip ? (
              <Chip variant="source" icon={SOURCE_ICONS[chip.icon]}>
                {t(chip.labelKey)}
              </Chip>
            ) : (
              <span className="body-sm text-slate">{t('optimizer.noSource')}</span>
            )}
          </dd>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <dt className="label text-muted-foreground">{t('optimizer.reason')}</dt>
          <dd className="body-sm text-pretty text-ink">
            <p data-slot="optimizer-reason">
              {sentence.params ? t(sentence.key, sentence.params) : t(sentence.key)}
            </p>
            {lines.length > 0 && (
              <ul data-slot="optimizer-violations" className="mt-1 flex list-disc flex-col gap-0.5 pl-5">
                {lines.map((line, index) => (
                  <li key={`${index}-${line}`}>{line}</li>
                ))}
              </ul>
            )}
          </dd>
        </div>
      </dl>
    </section>
  )
}
