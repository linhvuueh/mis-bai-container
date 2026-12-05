import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { ReasonMissingNote } from '@/components/ui/reason-field'
import type { PlanActionKind } from '@/features/vessel-plans/rules'
import type { PanelAction } from '@/features/work-orders/action-panel-state'
import type { QueueActionKind, SaveBlock } from '@/features/work-orders/queue-actions'

// Phần giao diện dùng chung của các khối điều chỉnh mở trong luồng (không dialog): khung khối, alert lỗi
// kèm "Thử lại"/"Tải lại", hàng nút cuối khối. Rút từ ba khối dưới hàng của D5 · Hàng đợi
// (queue-action-panels.tsx, story 4.8 phần B); dùng thêm ở D3 · Kế hoạch tàu (vessel-plans/plan-actions.tsx,
// story 6.3 phần B) và khối "Hủy chuyến" của D4 · Tàu/chuyến (vessel-visits/cancel-visit-panel.tsx, story 6.6
// phần B). Trạng thái gửi ở action-panel-state.ts.

/** Thao tác của D4 mở khối trong luồng. */
type VisitActionKind = 'cancel-visit'

/** Khung khối: nhãn, Esc đóng khối (trừ khi đang gửi), focus control đầu khi mở. */
export function PanelFrame({
  id,
  kind,
  heading,
  pending,
  onClose,
  focusReady = true,
  slot = 'queue-action-panel',
  children,
}: {
  id: string
  /** Giá trị `data-action` của khối: thao tác của D5, D3 hay D4. */
  kind: QueueActionKind | PlanActionKind | VisitActionKind
  heading: ReactNode
  pending: boolean
  onClose: () => void
  /** Control đầu đã có (vd. danh sách RTG đã tải): focus lúc này nếu chưa focus lần nào. */
  focusReady?: boolean
  /** Giá trị `data-slot` của khối. */
  slot?: string
  children: ReactNode
}) {
  const headingId = useId()
  const ref = useRef<HTMLElement>(null)
  const focused = useRef(false)

  useEffect(() => {
    if (focused.current || !focusReady) return
    const first = ref.current?.querySelector<HTMLElement>('select, input:not([type="hidden"]), textarea, button')
    if (!first) return
    focused.current = true
    first.focus()
  }, [focusReady])

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Escape' || pending) return
    event.preventDefault()
    onClose()
  }

  return (
    <section
      ref={ref}
      id={id}
      aria-labelledby={headingId}
      onKeyDown={handleKeyDown}
      data-slot={slot}
      data-action={kind}
      className="flex max-w-3xl min-w-0 flex-col gap-4 rounded-xl border border-line bg-panel p-4"
    >
      <h2 id={headingId} className="body font-medium text-pretty text-ink">
        {heading}
      </h2>
      {children}
    </section>
  )
}

/** Alert lỗi của khối: các dòng, "Thử lại" (gửi lại cùng key) hay "Tải lại" (đọc lại dữ liệu của màn). */
export function FailureAlert({
  panel,
  submitRef,
}: {
  panel: Pick<PanelAction, 'failure' | 'reloading' | 'retry' | 'reload'> & {
    action: { retryable: boolean }
  }
  submitRef: RefObject<HTMLButtonElement | null>
}) {
  const { t } = useTranslation()
  const { failure, action, reloading } = panel
  if (!failure) return null
  return (
    <div role="alert" data-slot="queue-action-error" className="flex flex-col items-start gap-2">
      {failure.lines.map((line, index) => (
        <p key={index} className="body-sm flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 break-words">{line}</span>
        </p>
      ))}
      {action.retryable && (
        <Button type="button" variant="secondary" size="row" onClick={() => panel.retry(submitRef)}>
          {t('queue.actions.retry')}
        </Button>
      )}
      {failure.stale && (
        <Button type="button" variant="secondary" size="row" pending={reloading} onClick={() => void panel.reload(submitRef)}>
          {reloading ? t('queue.actions.reloading') : t('queue.actions.reload')}
        </Button>
      )}
    </div>
  )
}

/** Hàng nút cuối khối: nút lưu (`aria-disabled` kèm câu khi chưa bấm được), nút đóng. */
export function PanelActions({
  submitRef,
  submitLabel,
  pending,
  locked = false,
  block,
  blockText,
  reasonText,
  danger = false,
  closeLabel,
  onSubmit,
  onClose,
}: {
  submitRef: RefObject<HTMLButtonElement | null>
  submitLabel: string
  pending: boolean
  /** Một thao tác ghi khác của màn đang chạy: nút lưu `aria-disabled` (nơi dùng bỏ qua lần bấm). */
  locked?: boolean
  block: SaveBlock
  /** Câu khi chưa chọn ô / RTG, hay khi còn giao dịch cổng mở (`gate`). */
  blockText?: string
  /** Câu thay cho "Cần lý do để lưu" khi chưa có lý do (vd. "Cần lý do để hủy"). */
  reasonText?: string
  /** Thao tác phá hủy ("Hủy lệnh", "Hủy kế hoạch"): nút ngoại lệ (viền và chữ status-blocked-text). */
  danger?: boolean
  closeLabel: string
  onSubmit: () => void
  onClose: () => void
}) {
  const noteId = useId()
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="queue-action-buttons">
      <Button
        ref={submitRef}
        type="button"
        variant={danger ? 'exception' : 'primary'}
        pending={pending}
        aria-disabled={block !== null || locked || undefined}
        aria-describedby={block !== null ? noteId : undefined}
        onClick={onSubmit}
      >
        {submitLabel}
      </Button>
      <Button
        type="button"
        variant="secondary"
        // Đang gửi: không đóng khối (phản hồi phải về tới màn).
        aria-disabled={pending || undefined}
        onClick={() => {
          if (!pending) onClose()
        }}
      >
        {closeLabel}
      </Button>
      {block === 'reason' && reasonText === undefined ? (
        <ReasonMissingNote id={noteId} />
      ) : (
        block !== null && (
          <span id={noteId} data-slot="queue-action-need" className="body-sm text-slate">
            {block === 'reason' ? reasonText : blockText}
          </span>
        )
      )}
    </div>
  )
}
