import { OctagonX } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

// Nhóm radio dùng chung (mockup K2 dang-ky-giao-dich.html `.opts`, `.opt`): `<fieldset>` với
// `<legend>` kiểu nhãn của `input-field` (luôn ở trên, kèm "(bắt buộc)"), các lựa chọn là ô nhãn bọc
// `<input type="radio">` gốc (phím mũi tên của trình duyệt chuyển lựa chọn). Ô cao tối thiểu 44px,
// viền 1px muted (≥ 3:1), bo 8px, chữ 14px 500; hover nền mist; đang chọn nền mint, viền mực, chữ
// on-mint 600 (dấu chọn của radio vẫn là tín hiệu chính, không chỉ có màu); focus là vòng focus
// chung quanh cả ô. Lỗi: dòng có icon octagon-x ngay dưới nhóm, mỗi radio mang `aria-invalid` và
// đọc kèm dòng lỗi, gợi ý qua `aria-describedby`. Lựa chọn có `unavailable`: radio `aria-disabled` (vẫn
// focus được, bấm không chọn), ô nền mist chữ muted, câu lý do dưới nhóm nối bằng `aria-describedby`.
//
// Cỡ `field` (màn hiện trường, vd. G5 của GATE trên điện thoại): ô cao tối thiểu 48px, chữ lựa chọn,
// legend, dòng lỗi và gợi ý 15px.

export interface RadioOption<Value extends string> {
  value: Value
  label: ReactNode
  /** Lựa chọn không chọn được, kèm câu lý do (vd. "Gỡ khỏi bãi" khi container còn lệnh, story 4.9 phần B):
   *  radio mang `aria-disabled` (vẫn nhận focus), bấm không đổi lựa chọn; câu hiện dưới nhóm và đọc kèm
   *  qua `aria-describedby`. */
  unavailable?: string
}

interface RadioGroupProps<Value extends string> {
  /** Tên nhóm (`name` của các radio). */
  name: string
  legend: string
  options: readonly RadioOption<Value>[]
  /** Giá trị đang chọn; rỗng là chưa chọn. */
  value: Value | ''
  onChange: (value: Value) => void
  /** Rời nhóm (focus ra ngoài mọi radio của nhóm). */
  onBlur?: () => void
  required?: boolean
  error?: string
  hint?: ReactNode
  /** id của nhóm; dòng lỗi là `<id>-loi`, gợi ý là `<id>-goi-y`. */
  id?: string
  /** Số cột từ 640px (dưới 640px: hai cột). */
  columns?: 2 | 3 | 4
  /** `default` (máy tính) hoặc `field` (hiện trường). */
  size?: 'default' | 'field'
  className?: string
}

const COLUMNS = {
  2: 'sm:grid-cols-2',
  3: 'sm:grid-cols-3',
  4: 'sm:grid-cols-4',
} as const

export function RadioGroup<Value extends string>({
  name,
  legend,
  options,
  value,
  onChange,
  onBlur,
  required,
  error,
  hint,
  id,
  columns = 2,
  size = 'default',
  className,
}: RadioGroupProps<Value>) {
  const { t } = useTranslation()
  const field = size === 'field'
  const messageClass = field ? 'label-field' : 'body-sm'
  const autoId = useId()
  const groupId = id ?? autoId
  const errorId = `${groupId}-loi`
  const hintId = `${groupId}-goi-y`
  const describedBy = [error ? errorId : undefined, hint ? hintId : undefined].filter(Boolean).join(' ') || undefined

  return (
    <fieldset
      id={groupId}
      className={cn('flex min-w-0 flex-col', className)}
      onBlur={(event) => {
        // Chỉ khi focus rời cả nhóm, không khi chuyển giữa các radio.
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) onBlur?.()
      }}
    >
      <legend className={cn(field ? 'label-field' : 'label', 'mb-2 text-slate')}>
        {legend}
        {required && <span className="font-normal text-muted-foreground"> {t('form.required')}</span>}
      </legend>
      <div className={cn('grid grid-cols-2 gap-2', COLUMNS[columns])}>
        {options.map((option, index) => {
          const locked = option.unavailable !== undefined
          const lockId = `${groupId}-khoa-${index}`
          const optionDescribedBy = [locked ? lockId : undefined, describedBy].filter(Boolean).join(' ') || undefined
          return (
            <label
              key={option.value}
              className={cn(
                'flex min-w-0 items-center gap-2 rounded-md border border-input bg-card px-3 py-2',
                field ? 'min-h-12 text-[15px]' : 'min-h-11 text-sm',
                'leading-[1.25] font-medium text-ink',
                'transition-[background-color,border-color] duration-(--m-out) ease-control motion-reduce:transition-none',
                locked
                  ? 'cursor-not-allowed border-line bg-mist text-muted-foreground'
                  : 'cursor-pointer not-has-checked:hover:bg-mist hover:duration-(--m-in)',
                'has-checked:border-ink has-checked:bg-mint has-checked:font-semibold has-checked:text-on-mint',
                'has-focus-visible:outline-2 has-focus-visible:outline-offset-3 has-focus-visible:outline-(--c-focus)',
                error && 'border-destructive',
              )}
            >
              <input
                type="radio"
                name={name}
                value={option.value}
                checked={option.value === value}
                required={required}
                aria-invalid={error ? true : undefined}
                aria-disabled={locked || undefined}
                aria-describedby={optionDescribedBy}
                onClick={(event) => {
                  // aria-disabled không chặn như `disabled`: bỏ lần bấm (radio không được chọn).
                  if (locked) event.preventDefault()
                }}
                onChange={() => {
                  if (!locked) onChange(option.value)
                }}
                // Vòng focus vẽ quanh cả ô (nhãn), không quanh nút radio.
                className={cn('size-4 shrink-0 focus-visible:outline-none', locked ? 'cursor-not-allowed' : 'cursor-pointer')}
              />
              <span className="min-w-0 break-words">{option.label}</span>
            </label>
          )
        })}
      </div>
      {options.map((option, index) =>
        option.unavailable === undefined ? null : (
          <p key={option.value} id={`${groupId}-khoa-${index}`} className={cn(messageClass, 'mt-2 text-pretty text-slate')}>
            {option.unavailable}
          </p>
        ),
      )}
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
    </fieldset>
  )
}
