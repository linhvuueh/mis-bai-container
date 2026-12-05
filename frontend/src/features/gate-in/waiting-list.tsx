import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useId, useRef, useState, type FocusEvent } from 'react'
import { useTranslation } from 'react-i18next'

import type { LaneAttemptListOut, LaneAttemptOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { LoadError } from '@/components/ui/load-error'
import { sameIds, stableWaitingOrder, waitingRowView } from '@/features/gate-in/lane-errors'
import { dismissCall, gateInKeys, waitingFn } from '@/features/gate-in/queries'
import { useAction } from '@/lib/actions'
import { formatTime } from '@/lib/format'
import { usePolledQuery } from '@/lib/polled-query'
import { loginTarget } from '@/lib/session'

// "Xe đang chờ" ở bước Mã lượt của G2 và G4 (story 5.5 phần B, 5.8 phần B; EXPERIENCE.md "Xe đang chờ",
// UX-DR28): các lần thử ở làn còn mở của làn đang chọn trong ca hiện tại (GET
// /api/gate/lane-attempts/waiting), poll 3 giây qua `usePolledQuery`. Tiêu đề "Xe đang chờ ({n})".
//
// - Mỗi dòng: mã lượt (mono), chip lý do theo loại lần thử, số container, giờ mở (HH:MM); hai nút "Mở
//   lượt" (điền mã vào ô và tra luôn, `onOpen`) và "Bỏ khỏi danh sách" (POST …/dismiss qua `useAction`,
//   mỗi lần bấm một Idempotency-Key). Bỏ xong thì dòng biến mất ngay (không chờ poll), focus về tiêu đề
//   vùng; lỗi thì câu của máy chủ ở dòng (mạng/5xx kèm "Thử lại").
// - Một vùng `aria-live="polite"` đọc "Xe đang chờ: n xe." mỗi khi số xe đổi (không đọc ở lần tải đầu).
// - Focus đang ở trong vùng thì không đổi thứ tự dòng đang hiện: dòng mới thêm vào cuối, dòng đã đi thì
//   bỏ (lane-errors.ts `stableWaitingOrder`).
// - Dòng `RESOLVED` (story 5.7 phần B; UX-DR50: xe lấy hàng bị giữ vừa vào cổng, máy chủ giữ 10 phút):
//   chip thành công "Đã gate-in", dòng phụ "Lệnh lấy ra L-…", không có "Mở lượt" hay "Bỏ khỏi danh sách"
//   (lane-errors.ts `waitingRowView`), không tính vào số xe đang chờ. Thứ tự vẫn theo máy chủ. Ở làn OUT
//   (G4, story 5.8 phần B; `lane_direction`): chip "Đã gate-out"; dòng còn mở loại "Lệnh lấy ra chưa xong"
//   có dòng phụ "Lệnh lấy ra L-…".
// - "Mở lượt" mở lượt ở màn chứa danh sách (G2 hay G4, qua `onOpen`).
// - Trống: "Không có xe đang chờ.". Lần tải đầu: skeleton. Lỗi trước lần dữ liệu đầu: LoadError cỡ hiện
//   trường kèm "Thử lại".

interface WaitingListProps {
  /** Mã làn đang chọn (khóa của danh sách). */
  lane: string
  /** Điền mã vào ô mã lượt và tra luôn. */
  onOpen: (code: string) => void
  /** Đang tra mã hoặc mất kết nối: "Mở lượt" chờ. */
  busy: boolean
}

export function WaitingList({ lane, onOpen, busy }: WaitingListProps) {
  const { t } = useTranslation()
  const headingId = useId()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const waiting = usePolledQuery<LaneAttemptListOut>({ queryKey: gateInKeys.waiting(lane), queryFn: waitingFn })

  // Dòng vừa bỏ thành công: ẩn ngay, không chờ lần poll sau.
  const [dismissed, setDismissed] = useState<number[]>([])
  const items = (waiting.data?.items ?? []).filter((item) => !dismissed.includes(item.id))

  const [focusInside, setFocusInside] = useState(false)
  const [shownIds, setShownIds] = useState<number[]>([])
  const rows = stableWaitingOrder(shownIds, items, focusInside)
  const ids = rows.map((row) => row.id)
  if (!sameIds(ids, shownIds)) setShownIds(ids)

  // Câu `aria-live` khi số xe đổi (bỏ lần tải đầu). Điều chỉnh state ngay lúc render khi số đổi. Chỉ đếm
  // xe còn chờ (dòng `OPEN`); dòng `RESOLVED` đã vào cổng.
  const count = waiting.data ? items.filter((item) => item.status === 'OPEN').length : null
  const [lastCount, setLastCount] = useState<number | null>(null)
  const [announcement, setAnnouncement] = useState<{ seq: number; count: number } | null>(null)
  if (count !== null && count !== lastCount) {
    if (lastCount !== null) setAnnouncement((previous) => ({ seq: (previous?.seq ?? 0) + 1, count }))
    setLastCount(count)
  }

  function onRegionBlur(event: FocusEvent<HTMLElement>) {
    const next = event.relatedTarget
    if (!(next instanceof Node) || !event.currentTarget.contains(next)) setFocusInside(false)
  }

  function dismissedOne(id: number) {
    // Nút của dòng sắp biến mất: focus về tiêu đề vùng (vẫn trong vùng, thứ tự còn được giữ).
    headingRef.current?.focus()
    setDismissed((current) => [...current, id])
    waiting.refresh()
  }

  return (
    <section
      aria-labelledby={headingId}
      data-slot="waiting-list"
      className="flex min-w-0 flex-col gap-2 border-t border-line pt-4"
      onFocus={() => setFocusInside(true)}
      onBlur={onRegionBlur}
    >
      <h3 ref={headingRef} id={headingId} tabIndex={-1} data-slot="waiting-heading" className="body-field font-semibold text-ink focus-visible:outline-offset-4">
        {count === null ? t('gateIn.waitingList.listLabel') : t('gateIn.waitingList.heading', { count })}
      </h3>
      <p aria-live="polite" className="sr-only" data-slot="waiting-announcement">
        {announcement && <span key={announcement.seq}>{t('gateIn.waitingList.announce', { count: announcement.count })}</span>}
      </p>
      <p role="status" className="sr-only">
        {waiting.loading ? t('gateIn.waitingList.loading') : ''}
      </p>

      {waiting.error ? (
        <LoadError
          field
          message={t('gateIn.waitingList.error')}
          error={waiting.error}
          retrying={waiting.refreshing}
          onRetry={waiting.refresh}
        />
      ) : waiting.data === undefined ? (
        <div aria-hidden="true" data-slot="waiting-skeleton" className="flex flex-col gap-2">
          <div className="h-16 rounded-md bg-mist motion-safe:animate-pulse" />
          <div className="h-16 rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ) : rows.length === 0 ? (
        <p data-slot="waiting-empty" className="body-field text-pretty text-slate">
          {t('gateIn.waitingList.empty')}
        </p>
      ) : (
        <ul aria-label={t('gateIn.waitingList.listLabel')} data-slot="waiting-rows" className="flex flex-col divide-y divide-line">
          {rows.map((row) => (
            <WaitingRow key={row.id} row={row} busy={busy} onOpen={onOpen} onDismissed={dismissedOne} onStale={waiting.refresh} />
          ))}
        </ul>
      )}
    </section>
  )
}

interface WaitingRowProps {
  row: LaneAttemptOut
  busy: boolean
  onOpen: (code: string) => void
  onDismissed: (id: number) => void
  /** Lần thử đã đóng (409) hay không còn (404): đọc lại danh sách. */
  onStale: () => void
}

function WaitingRow({ row, busy, onOpen, onDismissed, onStale }: WaitingRowProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const codeId = useId()
  const view = waitingRowView(row)
  const chip = view.chip

  const dismiss = useAction((id: number, options) => dismissCall(id, options), {
    onSuccess: () => onDismissed(row.id),
    onError: (error) => {
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      if (error.status === 404 || error.status === 409) onStale()
    },
  })
  const error = dismiss.error && dismiss.error.status !== 401 ? dismiss.error : null

  function runDismiss() {
    if (dismiss.pending) return
    if (dismiss.retryable) dismiss.retry()
    else dismiss.run(row.id)
  }

  return (
    <li data-slot="waiting-row" data-code={row.truck_visit_code} data-status={row.status} className="flex min-w-0 flex-col gap-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span id={codeId} data-slot="waiting-code" className="body-field font-mono font-semibold text-ink">
          {row.truck_visit_code}
        </span>
        <Chip variant={chip.variant} size="field" data-slot="waiting-kind">
          {t(chip.labelKey)}
        </Chip>
      </div>
      {view.orderLine && (
        <p data-slot="waiting-order" className="label-field font-mono break-words text-ink">
          {t(view.orderLine.key, view.orderLine.params)}
        </p>
      )}
      <p className="label-field flex flex-wrap gap-x-2 text-slate">
        <span data-slot="waiting-container" className="font-mono text-ink">
          {row.container_number_display}
        </span>
        <span data-slot="waiting-time">{t('gateIn.waitingList.openedAt', { time: formatTime(row.created_at) })}</span>
      </p>
      {error && (
        <p role="alert" data-slot="waiting-error" className="label-field flex items-start gap-2 font-medium text-pretty break-words text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0">{error.message}</span>
        </p>
      )}
      {(view.openable || view.dismissible) && (
        <div className={view.openable && view.dismissible ? 'grid grid-cols-2 gap-2' : 'grid grid-cols-1 gap-2'}>
          {view.openable && (
            <Button
              type="button"
              variant="secondary"
              className="h-auto min-h-12 px-3 whitespace-normal"
              aria-describedby={codeId}
              aria-disabled={busy || undefined}
              onClick={() => {
                if (!busy) onOpen(row.truck_visit_code)
              }}
            >
              {t('gateIn.waitingList.open')}
            </Button>
          )}
          {view.dismissible && (
            <Button
              type="button"
              variant="secondary"
              data-slot="waiting-dismiss"
              className="h-auto min-h-12 px-3 whitespace-normal"
              aria-describedby={codeId}
              pending={dismiss.pending}
              onClick={runDismiss}
            >
              {dismiss.pending ? t('gateIn.waitingList.dismissing') : dismiss.retryable ? t('gateIn.waitingList.retry') : t('gateIn.waitingList.dismiss')}
            </Button>
          )}
        </div>
      )}
    </li>
  )
}

