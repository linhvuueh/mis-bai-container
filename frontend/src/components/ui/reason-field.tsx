import { useEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import type common from '@/i18n/vi/common.json'
import { canonicalReason } from '@/lib/reasons'
import { cn } from '@/lib/utils'

// Ô lý do dùng chung (UX-DR16, EXPERIENCE.md "Ô lý do"): nằm ngay trong luồng (không mở
// modal). Có `presets` thì là danh sách chọn "Lý do (bắt buộc)" với các lý do của thao tác đó
// (`reasonField.presets` trong common.json), cuối danh sách là "Khác (nhập tay)": chọn thì hiện thêm ô chữ
// "Nêu rõ lý do (bắt buộc)" và focus vào ô đó. Giá trị vẫn là một chuỗi: câu đã chọn, hoặc chữ đã gõ; gõ
// trùng một câu có sẵn thì giá trị là câu có sẵn (`canonicalReason`), chữ trong ô giữ nguyên. Không có
// `presets` thì chỉ là ô chữ. Placeholder của ô chữ là ví dụ thật bắt đầu
// bằng "Ví dụ:" (nơi gọi truyền, theo thao tác); tối đa REASON_MAX_LENGTH ký tự, không gõ
// quá được. Khối mở ra thì control đầu tiên nhận focus. Lỗi của máy chủ (`REASON_REQUIRED`, lỗi trường `reason`)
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

/** Bộ lý do có sẵn của một thao tác. */
export type ReasonPresets = keyof typeof common.reasonField.presets

type ReasonFieldProps = Omit<
  ComponentProps<'input'>,
  'size' | 'value' | 'onChange' | 'maxLength' | 'required' | 'type' | 'ref'
> & {
  value: string
  onChange: (value: string) => void
  /** Ví dụ thật, bắt đầu bằng "Ví dụ:". */
  placeholder: string
  /** Bộ lý do có sẵn để chọn; không có thì chỉ là ô chữ. */
  presets?: ReasonPresets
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

/** Giá trị của mục "Khác" trong danh sách (không bao giờ là lý do được gửi). */
const OTHER = '__khac__'

function ReasonField({ presets, ...props }: ReasonFieldProps) {
  return presets ? <ReasonSelect presets={presets} {...props} /> : <ReasonText {...props} />
}

function ReasonSelect({
  presets,
  value,
  onChange,
  error,
  focusOnMount = false,
  size = 'default',
  label,
  required = true,
  hint,
  className,
  id,
  name,
  readOnly,
  ...props
}: Omit<ReasonFieldProps, 'presets'> & { presets: ReasonPresets }) {
  const { t } = useTranslation()
  const options: readonly string[] = t(`reasonField.presets.${presets}`, { returnObjects: true })
  const selectRef = useRef<HTMLSelectElement>(null)
  const focusOnce = useRef(focusOnMount)
  // Chữ đang gõ ở "Khác"; null là đang chọn trong danh sách.
  const [typed, setTyped] = useState<string | null>(null)
  // Chữ đã gõ ở "Khác" trước khi chuyển sang chọn trong danh sách: quay lại "Khác" thì còn nguyên.
  const [kept, setKept] = useState('')
  // Lướt danh sách bằng phím mũi tên (danh sách đóng) tới "Khác": không kéo focus sang ô chữ.
  const browsing = useRef(false)
  const [focusText, setFocusText] = useState(false)
  // Lý do có từ trước mà không nằm trong danh sách (nháp, lần gõ trước): cũng là "Khác".
  // Nơi gọi đặt lại giá trị về rỗng (gửi xong) khi đang có chữ: về lại danh sách.
  const typing = typed !== null && typed !== '' && value === '' ? null : typed
  const text = typing ?? (value !== '' && !options.includes(value) ? value : null)
  const isOther = text !== null

  useEffect(() => {
    if (focusOnce.current) selectRef.current?.focus()
  }, [])

  // Đổi bộ lý do (vd. đổi cờ hải quan từ "đã" sang "chưa" thông quan): lý do đã chọn của bộ cũ không còn
  // đúng thao tác, bỏ chọn. Chữ tự gõ thì giữ.
  const shown = useRef({ presets, options })
  useEffect(() => {
    const before = shown.current
    if (before.presets === presets) return
    shown.current = { presets, options }
    if (typed === null && before.options.includes(value) && !options.includes(value)) onChange('')
  }, [presets, options, typed, value, onChange])

  const hintText = hint ?? t('reasonField.hint', { max: REASON_MAX_LENGTH })
  return (
    <div className={cn('flex w-full min-w-0 flex-col gap-4', className)}>
      <SelectField
        ref={selectRef}
        id={id}
        name={name}
        label={label ?? t('reasonField.label')}
        required={required}
        size={size}
        value={isOther ? OTHER : value}
        onPointerDown={() => {
          browsing.current = false
        }}
        onKeyDown={(event) => {
          browsing.current = event.key !== 'Enter'
        }}
        onChange={(event) => {
          const next = event.target.value
          if (next === OTHER) {
            setFocusText(!browsing.current)
            setTyped(kept)
            onChange(canonicalReason(kept, options))
            return
          }
          if (text !== null) setKept(text)
          setTyped(null)
          onChange(next)
        }}
        aria-disabled={readOnly || undefined}
        error={isOther ? undefined : error}
        hint={isOther ? undefined : hintText}
      >
        <option value="">{t('reasonField.choose')}</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
        <option value={OTHER}>{t('reasonField.other')}</option>
      </SelectField>
      {isOther && (
        <ReasonText
          {...props}
          id={id && `${id}-khac`}
          name={name && `${name}-other`}
          label={t('reasonField.otherLabel')}
          required={required}
          size={size}
          readOnly={readOnly}
          value={text}
          onChange={(next) => {
            setTyped(next)
            onChange(canonicalReason(next, options))
          }}
          error={error}
          hint={hintText}
          focusOnMount={focusText}
        />
      )}
    </div>
  )
}

function ReasonText({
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
}: Omit<ReasonFieldProps, 'presets'>) {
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
