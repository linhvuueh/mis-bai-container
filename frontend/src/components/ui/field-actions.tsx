import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import { Button, type ButtonProps } from '@/components/ui/button'
import { cn } from '@/lib/utils'

// Nút và thanh đáy hiện trường dùng chung (UX-DR6; DESIGN.md button-field-primary,
// button-field-exception, Layout "Hiện trường"; EXPERIENCE.md "Nút hiện trường"): G1 (story 3.2),
// G5 (story 3.4), cabin R1 và màn làn của Epic 4, 5.
//
// - `FieldPrimaryButton`: cao 56px, rộng hết khung, nền mực, chữ 600 17px, bo 12px.
// - `FieldExceptionButton`: cao 48px, nền trong, viền 2px và chữ cùng màu status-blocked-text, bo
//   12px.
// Cả hai là `Button`: chờ điều kiện dùng `aria-disabled` (bấm không chạy), đang gửi dùng `pending`
// (chữ chờ do nơi gọi truyền, `aria-busy`, chặn chạm lặp), vòng focus chung.
//
// `FieldActions` đặt nội dung màn và thanh đáy: thanh cố định dưới cùng (nền đặc panel, đường 1px
// line, không blur), nút ngoại lệ ở trên, nút chính ở dưới cùng, cách nhau 24px; đệm dưới cộng
// `env(safe-area-inset-bottom)`. Cuối nội dung có khoảng trống bằng chiều cao thanh (đo bằng
// ResizeObserver) để thanh không che nội dung cuối; chiều cao đó cũng thành
// `--field-bar-height` cho `scroll-padding-bottom` (src/index.css), để ô nhận focus không nằm dưới
// thanh; thanh đổi chiều cao (vd. thêm dòng "Cần lý do để lưu") khi focus đang ở trong nội dung thì ô
// đó được cuộn lại lên trên thanh. Xoay ngang (cao ≤ 500px): nội dung bên trái, nút ở cột phải, không còn thanh đáy.
//
// `inline` (màn hiện trường mở trên máy tính, vd. G1 của GATE từ 1024px, story 3.2 phần C): cùng cây
// phần tử, nhưng nút nằm trong luồng trang thành một hàng ngay dưới nội dung (nút chính, nút ngoại lệ,
// rồi dòng ghi chú), không thanh đáy cố định, không đo chiều cao, không bản xoay ngang. Đổi qua lại
// giữa hai chế độ chỉ đổi lớp và hàng nút, nội dung (`children`) không bị gỡ: state và focus trong đó
// còn nguyên. `contentClassName`, `actionsClassName` thêm lớp cho khối nội dung và hàng nút, để màn đặt
// chúng vào lưới của riêng nó (R1 máy tính: hai cột, hàng nút ngay dưới thẻ lệnh ở cột trái).

type FieldButtonProps = Omit<ButtonProps, 'variant' | 'size'>

/** Nút chính hiện trường (button-field-primary). */
function FieldPrimaryButton(props: FieldButtonProps) {
  return <Button variant="primary" size="field-primary" {...props} />
}

/** Nút ngoại lệ hiện trường (button-field-exception), vd. "Từ chối", "Báo sự cố". */
function FieldExceptionButton(props: FieldButtonProps) {
  return <Button variant="exception" size="field" {...props} />
}

interface FieldActionsProps {
  /** Nội dung màn (một cột, các khối cách nhau 16px). */
  children: ReactNode
  /** Nút ngoại lệ, đứng trên nút chính. */
  exception?: ReactNode
  /** Nút chính, ở dưới cùng. Không có cả hai nút thì không có thanh đáy. */
  primary?: ReactNode
  /** Dòng ngay trên nút chính (vd. `ReasonMissingNote` "Cần lý do để lưu"); ở `inline` thì đứng
   *  cuối hàng nút. */
  note?: ReactNode
  /** Hàng nút trong luồng trang thay cho thanh đáy cố định (máy tính). */
  inline?: boolean
  className?: string
  /** Lớp thêm cho khối nội dung (bọc `children`), khi có hàng nút. */
  contentClassName?: string
  /** Lớp thêm cho thanh đáy / hàng nút. */
  actionsClassName?: string
}

function FieldActions({
  children,
  exception,
  primary,
  note,
  inline = false,
  className,
  contentClassName,
  actionsClassName,
}: FieldActionsProps) {
  const hasBar = Boolean(exception || primary)
  const barRef = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const [barHeight, setBarHeight] = useState(0)

  useLayoutEffect(() => {
    const bar = barRef.current
    if (!hasBar || inline || !bar) return
    const root = document.documentElement
    const measure = () => {
      const height = bar.offsetHeight
      setBarHeight(height)
      root.style.setProperty('--field-bar-height', `${height}px`)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(bar)
    return () => {
      observer.disconnect()
      root.style.removeProperty('--field-bar-height')
    }
  }, [hasBar, inline])

  // Thanh vừa đổi chiều cao (khoảng trống cuối nội dung đã theo kịp): ô đang có focus trong nội dung
  // (vd. ô lý do vừa mở, tự nhận focus) không được nằm dưới thanh.
  useEffect(() => {
    const active = document.activeElement
    if (barHeight > 0 && active instanceof HTMLElement && contentRef.current?.contains(active)) {
      active.scrollIntoView({ block: 'nearest' })
    }
  }, [barHeight])

  if (!hasBar) return <div className={cn('flex min-w-0 flex-col gap-4', className)}>{children}</div>

  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-4',
        !inline &&
          'field-landscape:grid field-landscape:grid-cols-[minmax(0,1fr)_minmax(12rem,38%)] field-landscape:items-start field-landscape:gap-6',
        className,
      )}
    >
      <div ref={contentRef} className={cn('flex min-w-0 flex-col gap-4', contentClassName)}>
        {children}
        {/* Chỗ của thanh đáy: cuộn hết trang thì nội dung cuối nằm trên thanh (`inline`: không cần). */}
        <div aria-hidden="true" className="shrink-0 field-landscape:hidden" style={{ height: inline ? 0 : barHeight }} />
      </div>
      <div
        ref={barRef}
        data-slot={inline ? 'field-action-row' : 'field-action-bar'}
        className={cn(
          inline
            ? 'flex flex-wrap items-center gap-x-3 gap-y-2'
            : [
                'fixed inset-x-0 bottom-0 z-10 flex flex-col gap-6 border-t border-line bg-panel px-4 pt-4',
                'pb-[calc(1rem+env(safe-area-inset-bottom))]',
                // Xoay ngang: cột phải, dính dưới header khi cuộn; không viền, không đệm riêng.
                'field-landscape:sticky field-landscape:top-20 field-landscape:bottom-auto field-landscape:z-auto',
                'field-landscape:border-t-0 field-landscape:bg-transparent field-landscape:p-0',
              ],
          actionsClassName,
        )}
      >
        {inline ? (
          <>
            {primary}
            {exception}
            {note}
          </>
        ) : (
          <>
            {exception}
            {(note || primary) && (
              <div className="flex flex-col gap-2">
                {note}
                {primary}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}

export { FieldActions, FieldExceptionButton, FieldPrimaryButton }
export type { FieldActionsProps }
