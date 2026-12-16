import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner, BannerButton } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { OverrideForm } from '@/features/gate-lane/override-form'
import type { PlateGate } from '@/features/gate-photos/use-plate-gate'

// So biển số trên ảnh với biển số đã nhập, dùng chung cho bước Ảnh của G2 và G4 (FR-07). Mỗi khi danh sách
// ảnh hay biển số đổi thì hỏi POST …/plate-check một lần:
// - khớp: chip "Biển số trong ảnh khớp";
// - không thấy biển số, hoặc đọc ra biển khác: `banner-warning` với câu máy chủ, "Tiếp tục" chưa mở. Lối ra:
//   chụp lại, sửa biển số ở Đối chiếu, hoặc "Vẫn cho qua" kèm lý do;
// - bộ đọc không chạy, hoặc không hỏi được: một dòng chữ, không chặn (máy chủ vẫn so lại lúc xác nhận).

export function PlateCheckPanel({ gate, field }: { gate: PlateGate; field: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  // Đổi ảnh hay biển số: lý do đang chọn dở nói về lần so cũ, bỏ.
  const [formKey, setFormKey] = useState(gate.key)
  if (formKey !== gate.key) {
    setFormKey(gate.key)
    setOpen(false)
    setText('')
  }
  const bannerRef = useRef<HTMLDivElement>(null)
  const focusBanner = useRef(false)
  useEffect(() => {
    if (!focusBanner.current) return
    focusBanner.current = false
    bannerRef.current?.focus()
  })

  function close() {
    setOpen(false)
    setText('')
    focusBanner.current = true
  }

  function changeReason() {
    setText(gate.reason ?? '')
    setOpen(true)
    gate.allow(null)
  }

  if (gate.phase === 'idle') return null

  return (
    <div data-slot="plate-check" data-phase={gate.phase} className="flex flex-col gap-3">
      <div aria-live="polite" className="flex flex-col items-start gap-2">
        {gate.phase === 'checking' && <p className="label-field text-slate">{t('gatePhotos.plate.checking')}</p>}
        {gate.phase === 'match' && <Chip variant="success">{t('gatePhotos.plate.match')}</Chip>}
        {gate.phase === 'unavailable' && <p className="label-field text-pretty text-slate">{t('gatePhotos.plate.unavailable')}</p>}
        {gate.phase === 'error' && (
          <>
            <p className="label-field text-pretty text-slate">{t('gatePhotos.plate.error')}</p>
            <Button type="button" variant="secondary" size="field" onClick={gate.recheck}>
              {t('gatePhotos.retry')}
            </Button>
          </>
        )}
      </div>
      {gate.phase === 'refused' &&
        (gate.reason !== null ? (
          <Banner
            ref={bannerRef}
            tabIndex={-1}
            variant="info"
            compact
            field={field}
            data-slot="plate-allowed"
            className="focus-visible:outline-offset-4"
            actions={
              <BannerButton className="h-12" onClick={changeReason}>
                {t('gatePhotos.plate.changeReason')}
              </BannerButton>
            }
          >
            {t('gatePhotos.plate.allowed', { reason: gate.reason })}
          </Banner>
        ) : (
          <Banner
            ref={bannerRef}
            tabIndex={-1}
            variant="warning"
            data-slot="plate-refused"
            className="focus-visible:outline-offset-4"
            title={gate.message ?? t('gatePhotos.plate.blocked')}
            actions={
              <BannerButton className="h-12" data-action="allow" aria-expanded={open} onClick={() => setOpen(!open)}>
                {t('gatePhotos.plate.allow')}
              </BannerButton>
            }
          />
        ))}
      {gate.phase === 'refused' && gate.reason === null && open && (
        <OverrideForm
          slot="plate-override"
          label={t('gatePhotos.plate.formLabel')}
          presets="plateOverride"
          placeholder={t('gatePhotos.plate.placeholder')}
          confirmLabel={t('gatePhotos.plate.confirm')}
          cancelLabel={t('gatePhotos.plate.cancel')}
          value={text}
          onChange={setText}
          onConfirm={() => {
            gate.allow(text.trim())
            close()
          }}
          onCancel={close}
          field={field}
        />
      )}
    </div>
  )
}
