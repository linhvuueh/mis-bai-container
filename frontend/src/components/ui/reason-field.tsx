import { useEffect, useRef, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { InputField } from '@/components/ui/input-field'
import { cn } from '@/lib/utils'

// Ô lý do dùng chung (UX-DR16, EXPERIENCE.md "Ô lý do"): nằm ngay trong luồng (không mở
// modal), dựng trên input-field. Nhãn "Lý do (bắt buộc)"; placeholder là ví dụ thật bắt đầu
// bằng "Ví dụ:" (nơi gọi truyền, theo thao tác); tối đa REASON_MAX_LENGTH ký tự, không gõ
// quá được; mở ra thì nhận focus. Lỗi của máy chủ (`REASON_REQUIRED`, lỗi trường `reason`)
// hiện ngay dưới ô.
//
// Chưa có lý do (rỗng hoặc chỉ khoảng trắng, `hasReason`) thì nút lưu của khối mang
// `aria-disabled` và đứng cạnh dòng `ReasonMissingNote` ("Cần lý do để lưu"), nối bằng
// `aria-describedby`.
//
// Cỡ `field` (màn hiện trường G1, G5): ô cao 48px, nhãn `label-field`, dòng lỗi, gợi ý và
// "Cần lý do để lưu" 15px.
//
// Ô ghi chú (cabin R1 "Báo sự cố", story 4.7 phần B) dùng cùng ô với nhãn, gợi ý riêng và `required`
// theo loại sự cố (chỉ "Khác" bắt buộc).

/** Bằng giới hạn của máy chủ (độ dài cột `AuditEntry.reason`). */
export const REASON_MAX_LENGTH = 500

/** Có lý do: còn chữ sau khi bỏ khoảng trắng đầu/cuối (máy chủ cũng bỏ như vậy). */
export function hasReason(value: string): boolean {
  return value.trim() !== ''
}

type ReasonFieldProps = Omit<
  ComponentProps<'input'>,
  'size' | 'value' | 'onChange' | 'maxLength' | 'required' | 'type' | 'ref'
> & {
  value: string
  onChange: (value: string) => void
  /** Ví dụ thật, bắt đầu bằng "Ví dụ:". */
  placeholder: string
  /** Lỗi của máy chủ cho lý do. */
  error?: string
  /** Nhận focus ngay khi ô xuất hiện (khối vừa mở). */
  focusOnMount?: boolean
  /** `default` (máy tính) hoặc `field` (hiện trường). */
  size?: 'default' | 'field'
  /** Nhãn thay cho "Lý do" (vd. "Ghi chú" của bước "Báo sự cố" ở cabin R1, story 4.7 phần B). */
  label?: string
  /** Mặc định true; false thì nhãn không kèm "(bắt buộc)" (ghi chú tùy chọn). */
  required?: boolean
  /** Gợi ý thay cho câu "Lý do ghi vào nhật ký…". */
  hint?: ReactNode
  className?: string
}

function ReasonField({
  value,
  onChange,
  error,
  focusOnMount = false,
  size = 'default',
  label,
  required = true,
  hint,
  className,
  ...props
}: ReasonFieldProps) {
  const { t } = useTranslation()
  const inputRef = useRef<HTMLInputElement>(null)
  // Chỉ đọc một lần lúc ô xuất hiện.
  const focusOnce = useRef(focusOnMount)

  useEffect(() => {
    if (focusOnce.current) inputRef.current?.focus()
  }, [])

  return (
    <InputField
      ref={inputRef}
      label={label ?? t('reasonField.label')}
      required={required}
      type="text"
      autoComplete="off"
      maxLength={REASON_MAX_LENGTH}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      error={error}
      hint={hint ?? t('reasonField.hint', { max: REASON_MAX_LENGTH })}
      size={size}
      messageSize={size}
      className={cn('w-full', className)}
      {...props}
    />
  )
}

/** Dòng "Cần lý do để lưu" cạnh nút lưu đang chờ lý do; `id` cho `aria-describedby` của nút. */
function ReasonMissingNote({
  id,
  size = 'default',
  className,
}: {
  id: string
  /** `field`: chữ 15px (hiện trường). */
  size?: 'default' | 'field'
  className?: string
}) {
  const { t } = useTranslation()
  return (
    <span id={id} className={cn(size === 'field' ? 'label-field' : 'body-sm', 'text-slate', className)}>
      {t('reasonField.missing')}
    </span>
  )
}

export { ReasonField, ReasonMissingNote }
export type { ReasonFieldProps }
