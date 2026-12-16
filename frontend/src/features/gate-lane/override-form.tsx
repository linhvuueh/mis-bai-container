import type { FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import { hasReason, ReasonField, ReasonMissingNote, type ReasonPresets } from '@/components/ui/reason-field'
import { cn } from '@/lib/utils'

// Khối lý do "vẫn cho đi tiếp" ở làn cổng, ngay dưới dải cảnh báo: "Gỡ cảnh báo" sai seal (G2) và "Vẫn cho
// qua" khi ảnh không cho thấy biển số đã nhập (bước Ảnh của G2, G4). Lý do bắt buộc; xác nhận thì nơi gọi giữ
// lý do trong nháp, gửi kèm lần xác nhận cổng. Chưa có lý do: nút `aria-disabled` kèm "Cần lý do để lưu".
// Enter trong ô cũng xác nhận.

interface OverrideFormProps {
  /** Tiền tố của `data-slot` và id trong khối. */
  slot: string
  label: string
  presets: ReasonPresets
  placeholder: string
  confirmLabel: string
  cancelLabel: string
  value: string
  onChange: (value: string) => void
  onConfirm: () => void
  onCancel: () => void
  /** Khung hiện trường: nút rộng hết hàng. */
  field: boolean
}

export function OverrideForm({
  slot,
  label,
  presets,
  placeholder,
  confirmLabel,
  cancelLabel,
  value,
  onChange,
  onConfirm,
  onCancel,
  field,
}: OverrideFormProps) {
  const missingId = `${slot}-thieu`
  const missing = !hasReason(value)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!missing) onConfirm()
  }

  return (
    <form
      noValidate
      onSubmit={submit}
      aria-label={label}
      data-slot={`${slot}-form`}
      className="flex flex-col gap-3 rounded-lg border border-line p-3"
    >
      <ReasonField name="reason" size="field" value={value} onChange={onChange} presets={presets} placeholder={placeholder} focusOnMount />
      {missing && <ReasonMissingNote id={missingId} size="field" />}
      <div className={cn('flex gap-2', field ? 'flex-col' : 'flex-wrap')}>
        <Button
          type="submit"
          variant="secondary"
          data-slot={`${slot}-confirm`}
          className={cn('h-auto min-h-12 whitespace-normal', field && 'w-full')}
          aria-disabled={missing || undefined}
          aria-describedby={missing ? missingId : undefined}
        >
          {confirmLabel}
        </Button>
        <Button type="button" variant="secondary" className={cn('h-auto min-h-12 whitespace-normal', field && 'w-full')} onClick={onCancel}>
          {cancelLabel}
        </Button>
      </div>
    </form>
  )
}
