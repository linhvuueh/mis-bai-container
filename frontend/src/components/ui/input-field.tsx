import { Eye, EyeOff, OctagonX } from 'lucide-react'
import { useId, useState, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

// Ô nhập dùng chung (DESIGN.md input-field): nhãn luôn ở trên ô, viền 1px muted (≥ 3:1),
// lỗi là viền 2px status-blocked-text + dòng có icon octagon-x ngay dưới ô, nối bằng
// aria-describedby. Không chặn dán (EXPERIENCE.md Accessibility Floor).
type InputFieldProps = Omit<ComponentProps<'input'>, 'size'> & {
  label: string
  /** Thông điệp lỗi của riêng ô này; có thì ô mang aria-invalid. */
  error?: string
  /** `default` cao 44px, nhãn `label`; `field` cao 48px, nhãn `label-field` (C2, hiện trường). */
  size?: 'default' | 'field'
  /** id khác cần đọc kèm, ví dụ thông điệp chung của form. */
  describedBy?: string
  /** Gợi ý luôn hiện dưới ô (ví dụ luật mật khẩu), đọc kèm sau dòng lỗi. */
  hint?: ReactNode
  /** Lớp cho khối bao (nhãn + ô + dòng lỗi). */
  className?: string
  /** Lớp thêm cho chính ô nhập, ví dụ `font-mono` cho ô mã định danh. */
  inputClassName?: string
  /** Cỡ dòng lỗi và gợi ý: `default` là `body-sm`; `field` là `label-field` (15px, màn hiện
   *  trường G1, G5: chữ không dưới 15px). */
  messageSize?: 'default' | 'field'
}

function InputField({
  label,
  error,
  size = 'default',
  describedBy,
  hint,
  className,
  inputClassName,
  messageSize = 'default',
  id,
  type = 'text',
  required,
  ...props
}: InputFieldProps) {
  const { t } = useTranslation()
  const autoId = useId()
  const inputId = id ?? autoId
  const errorId = `${inputId}-loi`
  const hintId = `${inputId}-goi-y`
  const [revealed, setRevealed] = useState(false)
  const isPassword = type === 'password'
  const isField = size === 'field'
  const messageClass = messageSize === 'field' ? 'label-field' : 'body-sm'
  const describedByIds = [describedBy, error ? errorId : undefined, hint ? hintId : undefined]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={cn('flex min-w-0 flex-col', className)}>
      <label htmlFor={inputId} className={cn('mb-2 text-slate', isField ? 'label-field' : 'label')}>
        {label}
        {required && <span className="font-normal text-muted-foreground"> {t('form.required')}</span>}
      </label>
      <div className="relative">
        <input
          id={inputId}
          type={isPassword && revealed ? 'text' : type}
          required={required}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedByIds || undefined}
          className={cn(
            'body block w-full min-w-0 rounded-md border border-input bg-card px-3 text-foreground',
            'transition-[border-color] duration-(--m-out) ease-control hover:border-ink hover:duration-(--m-in)',
            'placeholder:text-muted-foreground motion-reduce:transition-none',
            'disabled:cursor-not-allowed disabled:border-line disabled:bg-mist disabled:text-muted-foreground',
            // Chỉ đọc (ví dụ tên đăng nhập ở form sửa): cùng dáng vô hiệu nhưng vẫn nhận focus.
            'read-only:border-line read-only:bg-mist read-only:text-muted-foreground read-only:hover:border-line',
            // Viền lỗi 2px: bớt 1px đệm để chữ không xê dịch.
            'aria-invalid:border-2 aria-invalid:border-destructive aria-invalid:px-[11px] aria-invalid:hover:border-destructive',
            // Ô mật khẩu luôn cao 48px để chứa nút "Hiện" cao ≥ 48px.
            isField || isPassword ? 'h-12' : 'h-11',
            isPassword && 'pr-26 aria-invalid:pr-26',
            inputClassName,
          )}
          {...props}
        />
        {isPassword && (
          <button
            type="button"
            aria-controls={inputId}
            aria-pressed={revealed}
            aria-label={t('form.showPassword')}
            onClick={() => setRevealed((value) => !value)}
            className={cn(
              'label-field absolute top-0 right-0 inline-flex h-12 min-w-12 cursor-pointer items-center gap-1.5 rounded-md px-3 leading-[1.25] text-slate',
              'transition-[background-color,color] duration-(--m-out) ease-control hover:bg-mist hover:text-ink hover:duration-(--m-in)',
              'focus-visible:-outline-offset-4 motion-reduce:transition-none',
            )}
          >
            {revealed ? (
              <EyeOff aria-hidden="true" className="size-5" />
            ) : (
              <Eye aria-hidden="true" className="size-5" />
            )}
            {t('form.show')}
          </button>
        )}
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

export { InputField }
export type { InputFieldProps }
