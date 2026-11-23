import { useEffect, useRef, type ComponentProps } from 'react'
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
  className?: string
}

function ReasonField({ value, onChange, error, focusOnMount = false, className, ...props }: ReasonFieldProps) {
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
      label={t('reasonField.label')}
      required
      type="text"
      autoComplete="off"
      maxLength={REASON_MAX_LENGTH}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      error={error}
      hint={t('reasonField.hint', { max: REASON_MAX_LENGTH })}
      className={cn('w-full', className)}
      {...props}
    />
  )
}

/** Dòng "Cần lý do để lưu" cạnh nút lưu đang chờ lý do; `id` cho `aria-describedby` của nút. */
function ReasonMissingNote({ id, className }: { id: string; className?: string }) {
  const { t } = useTranslation()
  return (
    <span id={id} className={cn('body-sm text-slate', className)}>
      {t('reasonField.missing')}
    </span>
  )
}

export { ReasonField, ReasonMissingNote }
export type { ReasonFieldProps }
