import { CircleCheck, OctagonX } from 'lucide-react'
import { useId, useLayoutEffect, useRef, useState, type ClipboardEvent, type ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'

import { InputField } from '@/components/ui/input-field'
import {
  CONTAINER_NUMBER_LENGTH,
  checkContainerNumber,
  groupContainerNumber,
  normalizeContainerNumber,
} from '@/lib/container-number'
import { cn } from '@/lib/utils'

// Ô số container dùng chung (UX-DR14, story 2.9), dựng trên `input-field`:
// - Nhập: nhận mọi khoảng trắng và tự viết hoa (giá trị của ô là dạng đã chuẩn hóa: liền, chữ hoa;
//   không cắt bớt: quá 11 ký tự thì báo sai dạng); `autocapitalize="characters"`, không tự sửa,
//   không kiểm chính tả. Xóa đúng khoảng trắng tách nhóm thì xóa luôn ký tự cạnh nó.
// - Hiển thị: chữ mono, tách nhóm `TCXU 075954 3` ngay khi gõ (con trỏ giữ đúng chỗ).
// - Kiểm: từ 11 ký tự (hoặc có ký tự không phải chữ, số) thì kiểm qua src/lib/container-number.ts,
//   kết quả đọc qua vùng `aria-live="polite"` dưới ô: "Đúng chữ số kiểm tra" hoặc câu lỗi.
// - Sao chép, cắt: ra chuỗi liền (bỏ khoảng trắng tách nhóm).
// - Lỗi từ nơi dùng (`error`, vd. ô trống khi rời ô của form K2, câu của máy chủ) hiện ở cùng dòng
//   kết quả; khi ô đang tự báo lỗi thì câu của ô được ưu tiên.
// - Cỡ `field` (màn hiện trường G5): ô cao 48px, nhãn và dòng kết quả 15px.

type ContainerNumberInputProps = Omit<
  ComponentProps<'input'>,
  'value' | 'onChange' | 'size' | 'type' | 'defaultValue'
> & {
  label: string
  /** Số đang nhập, dạng đã chuẩn hóa (liền, chữ hoa). */
  value: string
  onValueChange: (value: string) => void
  /** Lỗi do nơi dùng kiểm (ô trống, câu của máy chủ); có thì ô mang aria-invalid. */
  error?: string
  /** `default` (máy tính) hoặc `field` (hiện trường). */
  size?: 'default' | 'field'
  /** Lớp cho khối bao (nhãn + ô + dòng kết quả). */
  className?: string
}

const INVALID_CHARACTER = /[^A-Z0-9]/

export function ContainerNumberInput({
  label,
  value,
  onValueChange,
  error,
  size = 'default',
  className,
  id,
  ...props
}: ContainerNumberInputProps) {
  const { t } = useTranslation()
  const autoId = useId()
  const inputId = id ?? autoId
  const statusId = `${inputId}-kiem-tra`
  const inputRef = useRef<HTMLInputElement>(null)
  /** Số ký tự (đã chuẩn hóa) đứng trước con trỏ, đặt lại con trỏ sau khi tách nhóm lại. */
  const caret = useRef<number | null>(null)
  // Đếm lần gõ: đặt lại con trỏ sau mỗi lần gõ (kể cả khi chữ hiện không đổi), không để
  // `caret` cũ áp vào một lần vẽ sau.
  const [edits, setEdits] = useState(0)
  const display = groupContainerNumber(value)

  const checked = value.length >= CONTAINER_NUMBER_LENGTH || INVALID_CHARACTER.test(value)
  const problem = checked
    ? checkContainerNumber(value, {
        required: t('containers.number.required'),
        format: t('containers.number.format'),
        checkDigit: t('containers.number.checkDigit'),
      })
    : null
  const ok = checked && problem === null && !error
  const message = problem ?? error ?? null

  useLayoutEffect(() => {
    const input = inputRef.current
    const count = caret.current
    caret.current = null
    if (!input || count === null || document.activeElement !== input) return
    const position = displayPosition(count)
    input.setSelectionRange(position, position)
  }, [edits])

  function change(raw: string, caretAt: number | null, inputType?: string) {
    let text = raw
    let at = caretAt
    // Chỉ xóa đúng khoảng trắng tách nhóm (giá trị không đổi): xóa ký tự trước nó (Backspace) hoặc
    // sau nó (Delete), không thì con trỏ nhảy mà chữ không đổi.
    if (at !== null && normalizeContainerNumber(text) === value && text.length === display.length - 1) {
      if (inputType === 'deleteContentBackward' && at > 0) {
        text = text.slice(0, at - 1) + text.slice(at)
        at -= 1
      } else if (inputType === 'deleteContentForward') {
        text = text.slice(0, at) + text.slice(at + 1)
      }
    }
    const next = normalizeContainerNumber(text)
    const before = at === null ? next.length : normalizeContainerNumber(text.slice(0, at)).length
    caret.current = Math.min(before, next.length)
    setEdits((count) => count + 1)
    onValueChange(next)
  }

  function copy(event: ClipboardEvent<HTMLInputElement>, cut: boolean) {
    const input = event.currentTarget
    const start = input.selectionStart ?? 0
    const end = input.selectionEnd ?? 0
    if (start === end) return
    event.preventDefault()
    event.clipboardData.setData('text/plain', input.value.slice(start, end).replace(/\s+/g, ''))
    if (cut) change(input.value.slice(0, start) + input.value.slice(end), start)
  }

  return (
    <div className={cn('flex min-w-0 flex-col', className)}>
      <InputField
        ref={inputRef}
        id={inputId}
        label={label}
        value={display}
        onChange={(event) =>
          change(
            event.target.value,
            event.target.selectionStart,
            (event.nativeEvent as InputEvent).inputType,
          )
        }
        onCopy={(event) => copy(event, false)}
        onCut={(event) => copy(event, true)}
        placeholder={t('containers.number.placeholder')}
        autoCapitalize="characters"
        autoCorrect="off"
        autoComplete="off"
        spellCheck={false}
        inputMode="text"
        describedBy={statusId}
        aria-invalid={message ? true : undefined}
        inputClassName="font-mono tracking-[0.01em]"
        size={size}
        {...props}
      />
      <p
        id={statusId}
        aria-live="polite"
        data-slot="container-number-status"
        className={cn(
          size === 'field' ? 'label-field' : 'body-sm',
          'mt-2 flex min-h-[1.5em] items-start gap-2 font-medium',
          message ? 'text-destructive' : 'text-status-success-text',
        )}
      >
        {message ? (
          <>
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span>{message}</span>
          </>
        ) : ok ? (
          <>
            <CircleCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span>{t('containers.number.ok')}</span>
          </>
        ) : null}
      </p>
    </div>
  )
}

/** Vị trí trong dạng tách nhóm sau `count` ký tự đã chuẩn hóa (khoảng trắng sau ký tự 4 và 10). */
function displayPosition(count: number): number {
  if (count <= 4) return count
  if (count <= 10) return count + 1
  return count + 2
}
