import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import type { GateOutResultOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { successTitle } from '@/features/gate-out/rules'
import { dwellText } from '@/lib/dwell'
import { formatTime } from '@/lib/format'

// Gate-out thành công (story 5.8 phần B; EXPERIENCE.md UJ-2b bước 6, "Cao trào"): `banner-success` "Đã
// gate-out · LX-0512 · 10:52" (nhận focus khi hiện) và dòng "Thời gian trong cảng: 1 giờ 14 phút" (tính từ
// giờ vào và giờ ra cổng, src/lib/dwell.ts; thiếu giờ vào thì không có dòng). Nút chính "Lượt xe tiếp
// theo". Trạng thái cuối của route G4 (/ra-cong), không phải trang riêng.

interface SuccessViewProps {
  result: GateOutResultOut
  /** Khung hiện trường (điện thoại): thanh đáy cố định; không thì hàng nút trong trang. */
  field: boolean
  onNext: () => void
}

export function GateOutSuccessView({ result, field, onNext }: SuccessViewProps) {
  const { t } = useTranslation()
  const bannerRef = useRef<HTMLDivElement>(null)
  const title = successTitle(result, formatTime)
  const dwell = dwellText(result.gated_in_at, result.gated_out_at)

  useEffect(() => {
    bannerRef.current?.focus()
  }, [])

  return (
    <FieldActions
      inline={!field}
      className={field ? undefined : 'rounded-xl bg-panel p-4 sm:p-6'}
      primary={
        <FieldPrimaryButton type="button" onClick={onNext} className={field ? undefined : 'w-auto'}>
          {t('gateIn.result.next')}
        </FieldPrimaryButton>
      }
    >
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="success"
        data-slot="gate-out-success"
        className="focus-visible:outline-offset-4"
        title={t(title.key, title.params)}
      >
        {dwell ? <span data-slot="dwell">{t('gateOut.result.dwell', { duration: t(dwell.key, dwell.values) })}</span> : undefined}
      </Banner>
    </FieldActions>
  )
}
