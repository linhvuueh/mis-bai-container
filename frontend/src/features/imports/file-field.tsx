import { FileUp, OctagonX } from 'lucide-react'
import { useId, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { sizeParts } from '@/features/imports/rules'
import { formatDecimal, formatInteger } from '@/lib/format'
import { cn } from '@/lib/utils'

// Ô chọn file của D8 (story 2.10 phần C). Là `<input type="file">` gốc của trình duyệt (đi được
// bằng Tab, Enter/Space mở hộp chọn file), chỉ ẩn phần chữ của trình duyệt (tiếng Anh, theo ngôn
// ngữ máy) và vẽ lại bằng nút phụ "Chọn file" cùng tên, dung lượng file đã chọn. Bấm vào nút vẽ
// lại (thẻ `<label>` của ô) cũng mở hộp chọn. Vòng focus của ô hiện trên nút vẽ lại.
//
// Nhãn luôn ở trên như `input-field`; lỗi là các dòng có icon octagon-x ngay dưới, nối bằng
// aria-describedby; gợi ý (đuôi nhận, giới hạn) luôn hiện sau dòng lỗi.

interface FileFieldProps {
  label: string
  accept: string
  file: File | null
  onFileChange: (file: File | null) => void
  /** Mỗi phần tử một dòng lỗi. */
  errors?: readonly string[]
  hint?: string
  id?: string
  ref?: Ref<HTMLInputElement>
  className?: string
}

export function FileField({ label, accept, file, onFileChange, errors = [], hint, id, ref, className }: FileFieldProps) {
  const { t } = useTranslation()
  const autoId = useId()
  const inputId = id ?? autoId
  const labelId = `${inputId}-nhan`
  const fileId = `${inputId}-file`
  const errorId = `${inputId}-loi`
  const hintId = `${inputId}-goi-y`
  const hasError = errors.length > 0
  const describedBy = [fileId, hasError ? errorId : undefined, hint ? hintId : undefined].filter(Boolean).join(' ')

  return (
    <div className={cn('flex min-w-0 flex-col', className)}>
      <span id={labelId} className="label mb-2 text-slate">
        {label}
      </span>
      <div className="relative flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
        <input
          ref={ref}
          id={inputId}
          type="file"
          accept={accept}
          aria-labelledby={labelId}
          aria-describedby={describedBy}
          aria-invalid={hasError || undefined}
          // Chọn lại cùng một file vẫn báo đổi: xóa giá trị trước mỗi lần mở hộp chọn.
          onClick={(event) => {
            event.currentTarget.value = ''
          }}
          onChange={(event) => onFileChange(event.currentTarget.files?.[0] ?? null)}
          className="peer sr-only"
        />
        <label
          htmlFor={inputId}
          aria-hidden="true"
          className={cn(
            'inline-flex h-11 shrink-0 cursor-pointer items-center justify-center gap-2 rounded-md border-[1.5px] border-slate px-4',
            'text-base leading-[1.25] font-medium whitespace-nowrap text-slate select-none',
            'transition-[border-color,color] duration-(--m-out) ease-control hover:border-ink hover:text-ink hover:duration-(--m-in)',
            'motion-reduce:transition-none',
            // Vòng focus của ô (đang ẩn) vẽ trên nút này, cùng kiểu với vòng focus chung.
            'peer-focus-visible:outline-2 peer-focus-visible:outline-offset-3 peer-focus-visible:outline-ring',
            'peer-aria-invalid:border-destructive peer-aria-invalid:text-destructive',
          )}
        >
          <FileUp aria-hidden="true" className="size-5" />
          {t('imports.chooseFile')}
        </label>
        <span id={fileId} data-slot="file-name" className="body-sm min-w-0 break-words text-ink">
          {file ? (
            <>
              <span className="font-medium">{file.name}</span>
              <span className="text-slate tabular-nums"> · <FileSize bytes={file.size} /></span>
            </>
          ) : (
            <span className="text-muted-foreground">{t('imports.noFile')}</span>
          )}
        </span>
      </div>
      {hasError && (
        <div id={errorId} className="mt-2 flex flex-col gap-1">
          {errors.map((error, index) => (
            <p key={`${index}-${error}`} className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>{error}</span>
            </p>
          ))}
        </div>
      )}
      {hint && (
        <p id={hintId} className="body-sm mt-2 text-pretty text-slate">
          {hint}
        </p>
      )}
    </div>
  )
}

/** Dung lượng theo B, KB hay MB (số theo vi-VN, MB và KB một chữ số thập phân). */
function FileSize({ bytes }: { bytes: number }) {
  const { t } = useTranslation()
  const { unit, value } = sizeParts(bytes)
  if (unit === 'bytes') return t('imports.size.bytes', { n: formatInteger(value) })
  if (unit === 'kb') return t('imports.size.kb', { n: formatDecimal(value) })
  return t('imports.size.mb', { n: formatDecimal(value) })
}
