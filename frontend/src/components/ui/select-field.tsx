import { ChevronDown, OctagonX } from 'lucide-react'
import { useId, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

// Ô chọn dùng chung: `<select>` gốc của trình duyệt (danh sách chọn do trình duyệt vẽ, theo
// color-scheme), cùng kiểu với `input-field` (DESIGN.md): nhãn luôn ở trên ô, viền 1px muted,
// bo 8px, cao 44px, mũi tên chevron bên phải; lỗi là viền 2px status-blocked-text + dòng có
// icon octagon-x ngay dưới ô, nối bằng aria-describedby.
//
// `aria-disabled` (chờ điều kiện, kèm lý do ở `hint`): ô vẫn nhận focus và đọc được lý do,
// nhưng không mở danh sách và không đổi giá trị bằng chuột hay phím.

type SelectFieldProps = Omit<ComponentProps<'select'>, 'size'> & {
  label: string
  /** `default` cao 44px, nhãn `label`; `field` cao 48px, nhãn và dòng lỗi, gợi ý 15px (hiện trường). */
  size?: 'default' | 'field'
  /** Thông điệp lỗi của riêng ô này; có thì ô mang aria-invalid. */
  error?: string
  /** id khác cần đọc kèm, ví dụ thông điệp chung của form. */
  describedBy?: string
  /** Gợi ý hoặc lý do luôn hiện dưới ô, đọc kèm sau dòng lỗi. */
  hint?: ReactNode
  /** Lớp cho khối bao (nhãn + ô + dòng lỗi). */
  className?: string
  children: ReactNode
}

/** Phím vẫn dùng được khi ô `aria-disabled`: rời ô, phím tắt của trình duyệt. */
const KEYS_ALLOWED_WHEN_DISABLED = new Set(['Tab', 'Escape'])

function SelectField({
  label,
  size = 'default',
  error,
  describedBy,
  hint,
  className,
  id,
  required,
  children,
  onChange,
  onKeyDown,
  onMouseDown,
  ...props
}: SelectFieldProps) {
  const { t } = useTranslation()
  const autoId = useId()
  const selectId = id ?? autoId
  const errorId = `${selectId}-loi`
  const hintId = `${selectId}-goi-y`
  const blocked = props['aria-disabled'] === true || props['aria-disabled'] === 'true'
  const isField = size === 'field'
  const messageClass = isField ? 'label-field' : 'body-sm'
  const describedByIds = [describedBy, error ? errorId : undefined, hint ? hintId : undefined]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={cn('flex min-w-0 flex-col', className)}>
      <label htmlFor={selectId} className={cn('mb-2 text-slate', isField ? 'label-field' : 'label')}>
        {label}
        {required && <span className="font-normal text-muted-foreground"> {t('form.required')}</span>}
      </label>
      <div className="relative">
        <select
          id={selectId}
          required={required}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedByIds || undefined}
          onChange={(event) => {
            if (!blocked) onChange?.(event)
          }}
          onKeyDown={(event) => {
            if (blocked && !KEYS_ALLOWED_WHEN_DISABLED.has(event.key) && !event.ctrlKey && !event.metaKey) {
              event.preventDefault()
            }
            onKeyDown?.(event)
          }}
          onMouseDown={(event) => {
            // Không mở danh sách chọn; vẫn nhận focus để đọc lý do.
            if (blocked) {
              event.preventDefault()
              event.currentTarget.focus()
            }
            onMouseDown?.(event)
          }}
          className={cn(
            'body block w-full min-w-0 cursor-pointer appearance-none rounded-md border border-input bg-card pr-10 pl-3 text-foreground',
            isField ? 'h-12' : 'h-11',
            'transition-[border-color] duration-(--m-out) ease-control hover:border-ink hover:duration-(--m-in) motion-reduce:transition-none',
            // Viền lỗi 2px: bớt 1px đệm để chữ không xê dịch.
            'aria-invalid:border-2 aria-invalid:border-destructive aria-invalid:pl-[11px] aria-invalid:hover:border-destructive',
            'aria-disabled:cursor-not-allowed aria-disabled:border-line aria-disabled:bg-mist aria-disabled:text-muted-foreground aria-disabled:hover:border-line',
          )}
          {...props}
        >
          {children}
        </select>
        <ChevronDown
          aria-hidden="true"
          className={cn(
            'pointer-events-none absolute top-1/2 right-3 size-5 -translate-y-1/2',
            blocked ? 'text-muted-foreground' : 'text-slate',
          )}
        />
      </div>
      {error && (
        <p id={errorId} className={cn(messageClass, 'mt-2 flex items-start gap-2 font-medium text-destructive')}>
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}
      {hint && (
        <div id={hintId} className={cn(messageClass, 'mt-2 text-pretty text-slate')}>
          {hint}
        </div>
      )}
    </div>
  )
}

export { SelectField }
export type { SelectFieldProps }
