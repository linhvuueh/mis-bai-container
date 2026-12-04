import { OctagonX } from 'lucide-react'
import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { VISIT_DIGITS_MAX, VISIT_PREFIX, visitDigits } from '@/features/gate-in/rules'
import { cn } from '@/lib/utils'

// Ô mã lượt của G2 (EXPERIENCE.md "Ô mã lượt"; DESIGN.md input-field cỡ hiện trường): tiền tố "LX-" cố
// định nằm trong ô (không xóa được, không thuộc giá trị), phần sau chỉ nhận chữ số, `inputmode="numeric"`,
// chữ mono. Dán cả mã "LX-000457" thì giữ phần số. Lỗi (không tìm thấy mã, chưa tra được) hiện ngay dưới
// ô, viền 2px status-blocked-text, nối `aria-describedby`. Enter gửi form chứa ô (tra mã).

interface VisitCodeFieldProps {
  id: string
  /** Phần chữ số sau "LX-". */
  value: string
  onValueChange: (digits: string) => void
  error?: string
  readOnly?: boolean
  ref?: Ref<HTMLInputElement>
}

export function VisitCodeField({ id, value, onValueChange, error, readOnly, ref }: VisitCodeFieldProps) {
  const { t } = useTranslation()
  const errorId = `${id}-loi`
  const prefixId = `${id}-tien-to`

  return (
    <div className="flex min-w-0 flex-col">
      <label htmlFor={id} className="label-field mb-2 text-slate">
        {t('gateIn.code.label')}
      </label>
      <div className="relative">
        <span
          id={prefixId}
          className="body-field pointer-events-none absolute inset-y-0 left-3 flex items-center font-mono text-slate"
        >
          {VISIT_PREFIX}
        </span>
        <input
          ref={ref}
          id={id}
          type="text"
          inputMode="numeric"
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          enterKeyHint="search"
          maxLength={VISIT_DIGITS_MAX + VISIT_PREFIX.length}
          value={value}
          readOnly={readOnly}
          onChange={(event) => onValueChange(visitDigits(event.target.value))}
          aria-invalid={error ? true : undefined}
          aria-describedby={[prefixId, error ? errorId : undefined].filter(Boolean).join(' ')}
          className={cn(
            'body-field block h-12 w-full min-w-0 rounded-md border border-input bg-card pr-3 pl-12 font-mono tracking-[0.01em] text-foreground',
            'transition-[border-color] duration-(--m-out) ease-control hover:border-ink hover:duration-(--m-in) motion-reduce:transition-none',
            'placeholder:text-muted-foreground',
            'read-only:border-line read-only:bg-mist read-only:text-muted-foreground read-only:hover:border-line',
            'aria-invalid:border-2 aria-invalid:border-destructive aria-invalid:pl-[47px] aria-invalid:hover:border-destructive',
          )}
        />
      </div>
      {error && (
        <p id={errorId} className="label-field mt-2 flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 break-words">{error}</span>
        </p>
      )}
    </div>
  )
}
