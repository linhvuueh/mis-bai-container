import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import type { GateInStatusOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { Chip } from '@/components/ui/chip'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { blockBayParams, placementSourceChip, rtgLine, usedFallback } from '@/features/gate-in/rules'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'

// G3 · gate-in thành công (story 5.4 phần B; EXPERIENCE.md G3, UJ-2 bước 6). Bề mặt: Màn GATE · Chế độ:
// Hiện trường · Núm 1/1/4 · Theme: theo nút Sáng/Tối. Câu hỏi chính: báo tài xế chạy tới đâu? Khối lớn
// nhất là block–bay "F5 – bay 31" cỡ `field-key`, ngay dưới `banner-success` "Đã gate-in · LX-…" (nhận
// focus khi hiện, để trình đọc màn hình đọc ngay). Rồi dòng "Lệnh hạ bãi đã tới cabin RTG-07" (chưa gán
// RTG thì "… đã phát hành, chờ gán RTG") kèm chip nguồn (MIP · Dự phòng · Thủ công, mỗi loại một icon).
// Nguồn Dự phòng có thêm `banner-info` gọn "Đã dùng luật dự phòng" (ngoại lệ "một dải" mà EXPERIENCE.md
// G3 cho phép). Nút chính "Lượt xe tiếp theo".
//
// G3 là trạng thái cuối của route G2 (/vao-cong), không phải trang riêng: không có trang trước để Back
// về giữa chừng.

interface SuccessViewProps {
  result: GateInStatusOut
  /** Khung hiện trường (điện thoại): thanh đáy cố định; không thì hàng nút trong trang. */
  field: boolean
  onNext: () => void
}

export function SuccessView({ result, field, onNext }: SuccessViewProps) {
  const { t } = useTranslation()
  const bannerRef = useRef<HTMLDivElement>(null)
  const blockBay = blockBayParams(result.slot)
  const rtg = rtgLine(result.rtg_code)
  const chip = placementSourceChip(result.source)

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
        data-slot="gate-in-success"
        className="focus-visible:outline-offset-4"
        title={t('gateIn.result.title', { code: result.code })}
      />

      <section aria-labelledby="g3-block-bay-nhan" className="flex flex-col gap-1">
        <h2 id="g3-block-bay-nhan" className="label-field text-slate">
          {t('gateIn.result.blockBayLabel')}
        </h2>
        <p data-slot="block-bay" className="field-key break-words text-ink">
          {blockBay ? t('gateIn.result.blockBay', blockBay) : t('gateIn.result.noSlot')}
        </p>
      </section>

      <div className="flex flex-col items-start gap-2">
        <p data-slot="rtg-line" className="body-field text-pretty break-words text-ink">
          {rtg.params ? t(rtg.key, rtg.params) : t(rtg.key)}
        </p>
        {chip && (
          <Chip variant="source" size="field" icon={SOURCE_ICONS[chip.icon]} data-slot="source-chip">
            {t(chip.labelKey)}
          </Chip>
        )}
      </div>

      {usedFallback(result.source) && (
        <Banner variant="info" compact field data-slot="fallback-used">
          {t('gateIn.result.fallbackUsed')}
        </Banner>
      )}
    </FieldActions>
  )
}
