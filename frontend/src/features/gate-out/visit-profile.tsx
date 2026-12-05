import { useTranslation } from 'react-i18next'

import type { GateOutStatusOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { deliverChip, gatedInLine, orderLine } from '@/features/gate-out/rules'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { formatTime } from '@/lib/format'

// Hồ sơ lượt của G4 (story 5.8 phần B; EXPERIENCE.md G4, UJ-2b bước 2), đầu bước Đối chiếu: loại giao dịch,
// số container, biển số lúc gate-in, "Gate-in 09:38 · làn IN 3", chip điều kiện giao ("Đủ điều kiện giao",
// hoặc "Bị giữ" kèm lý do của máy chủ) và dòng lệnh lấy ra ("Lệnh lấy ra L-1302 · Xong") của xe lấy hàng.
// Xe hạ hàng không chở container ra: không có chip điều kiện giao, không có dòng lệnh.

export function VisitProfile({ visit }: { visit: GateOutStatusOut }) {
  const { t } = useTranslation()
  const gatedIn = gatedInLine(visit, formatTime)
  const chip = deliverChip(visit)
  const order = orderLine(visit)
  // Khóa chọn theo luật (rules.ts trả khóa và tham số dạng chuỗi); khóa vẫn nằm trong file dịch, test đơn
  // vị kiểm từng khóa.
  const translate = t as unknown as (key: string, options?: Record<string, string>) => string

  return (
    <section aria-labelledby="g4-ho-so" data-slot="profile" className="flex flex-col gap-2 rounded-lg bg-mist p-3">
      <h3 id="g4-ho-so" className="label-field text-slate">
        {t('gateOut.profile.heading')} · {t(KIND_KEYS[visit.kind])}
      </h3>
      <dl className="flex flex-col gap-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4">
          <dt className="label-field text-slate">{t('gateOut.profile.container')}</dt>
          <dd data-slot="profile-container" className="body-field font-mono break-words text-ink">
            {visit.container_number_display}
          </dd>
        </div>
        <div className="flex flex-wrap items-baseline justify-between gap-x-4">
          <dt className="label-field text-slate">{t('gateOut.profile.plateIn')}</dt>
          <dd data-slot="profile-plate" className="body-field font-mono break-words text-ink">
            {visit.plate_no_in}
          </dd>
        </div>
      </dl>
      {gatedIn && (
        <p data-slot="profile-gated-in" className="body-field text-pretty break-words text-ink">
          {translate(gatedIn.key, gatedIn.params)}
        </p>
      )}
      {order && (
        <p data-slot="profile-order" className="body-field text-pretty break-words text-ink">
          {order.params ? translate(order.key, order.params) : translate(order.key)}
        </p>
      )}
      {chip && (
        <div className="flex flex-col items-start gap-1">
          <Chip variant={chip.variant} size="field" data-slot="deliver-chip">
            {t(chip.labelKey)}
          </Chip>
          {chip.reasons && (
            <p data-slot="deliver-reasons" className="label-field text-pretty break-words text-ink">
              {chip.reasons}
            </p>
          )}
        </div>
      )}
    </section>
  )
}
