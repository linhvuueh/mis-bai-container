import { Check } from 'lucide-react'
import type { Ref } from 'react'

import { canSelectStep, stepState } from '@/features/gate-in/rules'
import { cn } from '@/lib/utils'

// Chỉ báo bước của màn hiện trường (DESIGN.md step-indicator; EXPERIENCE.md "Chỉ báo bước"): G2 (story 5.4
// phần B), sau này G4 (5.8). `<ol>` lưới 4 cột cách 4px, mỗi bước có vạch 3px phía trên và chữ
// `label-field`, cao tối thiểu 48px.
//
// - Chưa làm: vạch ash (trang trí), chữ slate.
// - Đã xong: vạch slate, chữ slate, dấu tích 16px trước chữ. Là nút: chạm thì quay lại bước đó (nơi dùng
//   giữ dữ liệu các bước khác). `locked` (đã xác nhận) thì không bước nào chạm được.
// - Đang làm: vạch mực, chữ mực đậm 600, `aria-current="step"`.
// Ba trạng thái tách nhau bằng icon và độ đậm, không chỉ bằng sắc xám. Tên đọc của mỗi bước do nơi dùng
// soạn (`positionLabel`, vd. "Bước 2/4: Đối chiếu"); chữ hiện trên màn chỉ là tên bước. Bước đã xong đọc thêm
// `doneLabel` (vd. "(đã xong)"), vì dấu tích chỉ để nhìn. Trạng thái và bước chạm được theo luật thuần
// `stepState`, `canSelectStep` (src/features/gate-in/rules.ts).

interface StepIndicatorProps {
  /** Tên các bước, theo thứ tự. */
  steps: readonly string[]
  /** Bước đang làm (0-based). */
  current: number
  /** Tên đọc của bước `index` (vd. "Bước 2/4: Đối chiếu"). */
  positionLabel: (index: number) => string
  /** Chữ đọc thêm (ẩn) của bước đã xong, vd. "(đã xong)". */
  doneLabel: string
  /** Nhãn của danh sách (vd. "Các bước gate-in"). */
  label: string
  /** Khóa mọi bước (sau khi xác nhận): bước đã xong không còn là nút. */
  locked?: boolean
  /** Chạm một bước đã xong. */
  onSelect?: (index: number) => void
  className?: string
  ref?: Ref<HTMLOListElement>
}

function StepIndicator({ steps, current, positionLabel, doneLabel, label, locked = false, onSelect, className, ref }: StepIndicatorProps) {
  return (
    <ol ref={ref} aria-label={label} data-slot="step-indicator" className={cn('grid grid-cols-4 gap-1', className)}>
      {steps.map((step, index) => {
        const state = stepState(index, current)
        const selectable = canSelectStep(index, current, locked) && onSelect !== undefined
        const body = (
          <>
            <span
              aria-hidden="true"
              className={cn(
                'block h-[3px] w-full rounded-full',
                state === 'todo' && 'bg-ash',
                state === 'done' && 'bg-slate',
                state === 'current' && 'bg-ink',
              )}
            />
            <span className="flex min-w-0 items-start gap-1 pt-2">
              {state === 'done' && <Check aria-hidden="true" className="mt-px size-4 shrink-0" />}
              <span aria-hidden="true" className="min-w-0 break-words">
                {step}
              </span>
              <span className="sr-only">
                {state === 'done' ? `${positionLabel(index)} ${doneLabel}` : positionLabel(index)}
              </span>
            </span>
          </>
        )
        return (
          <li
            key={step}
            data-state={state}
            aria-current={state === 'current' ? 'step' : undefined}
            className={cn(
              'label-field flex min-h-12 min-w-0 flex-col',
              state === 'current' ? 'font-semibold text-ink' : 'text-slate',
            )}
          >
            {selectable ? (
              <button
                type="button"
                onClick={() => onSelect(index)}
                className={cn(
                  'flex min-h-12 w-full min-w-0 cursor-pointer flex-col rounded-sm text-left',
                  'transition-[color] duration-(--m-out) ease-control hover:text-ink hover:duration-(--m-in) motion-reduce:transition-none',
                )}
              >
                {body}
              </button>
            ) : (
              body
            )}
          </li>
        )
      })}
    </ol>
  )
}

export { StepIndicator }
export type { StepIndicatorProps }
