import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { ChevronRight, OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  checkTargetSlot,
  listAttention,
  listTargetSlots,
  retargetWorkOrder,
  type AttentionItemOut,
  type RetargetIn,
  type WorkOrderOut,
} from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { LoadError } from '@/components/ui/load-error'
import { ReasonField, ReasonMissingNote } from '@/components/ui/reason-field'
import { useToast } from '@/components/ui/toast'
import {
  isOrderGone,
  pickerStart,
  retargetFailure,
  retargetItem,
  retargetToast,
  submitBlock,
} from '@/features/retarget/retarget'
import { AppShell } from '@/features/shell/app-shell'
import { PAGES } from '@/features/shell/screens'
import { queueKeys } from '@/features/work-orders/queue'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { SlotPickerFields } from '@/features/yard-block/slot-picker'
import { useSlotPicker } from '@/features/yard-block/slot-picker-state'
import { violationLine, type PickerView } from '@/features/yard-block/transfer-picker-rules'
import { attentionKeys, orderRoute, orderTitle } from '@/features/yard-overview/attention'
import { yardOverviewKeys } from '@/features/yard-overview/queries'
import { useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Trang "Chọn ô mới" (/lenh/<mã>/chon-o; FR-15, UX-DR52, UX-DR23; story 4.7 phần C). Bề mặt: Sơ đồ bãi ·
// Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: lệnh tạm dừng này chạy tiếp
// ở ô nào? Mở từ nút "Chọn ô mới" của cột "Cần xử lý" (D1), rộng hết khung; chỉ Điều độ/Quản trị.
//
// - Lệnh: GET /api/work-orders/attention (đọc một lần, không poll), mục của mã lệnh có `action =
//   CHOOSE_SLOT`. Không còn mục đó (đã có người xử lý), hay máy chủ trả 404/409 `INVALID_TRANSITION` lúc
//   đọc ô, kiểm ô hay lưu: `banner-info` "Lệnh … không còn cần chọn ô mới." kèm link về D1.
// - Đầu trang: mã, loại, container, từ → đến, RTG, câu lý do tạm dừng của máy chủ.
// - Bộ chọn ô: lõi chung với D2 (yard-block/slot-picker.tsx), mở sẵn ở block/bay của ô đích cũ (không
//   có thì của ô nguồn), đọc GET …/{id}/target-slots và …/target-slots/check (ô đích cũ của chính lệnh
//   coi như trống).
// - Ô lý do (`reason-field`, bắt buộc). "Chọn ô này" `aria-disabled` kèm "Chọn một ô đạt." hoặc "Cần lý
//   do để lưu".
// - Lưu: POST …/{id}/retarget `{target, version, reason}` qua `useAction` (Idempotency-Key). Thành công:
//   toast "Đã chọn ô … cho …." (lệnh còn tạm dừng vì lý do khác thì thêm "Lệnh vẫn tạm dừng."), làm mới
//   "Cần xử lý", tổng quan, D2 và hàng đợi, về /bai. Lỗi: xem `retargetFailure` (retarget.ts).

export function RetargetScreen({ me, code }: { me: Me; code: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  // Đã biết lệnh không còn cần chọn ô (lỗi của máy chủ lúc đọc ô, kiểm ô hay lưu).
  const [gone, setGone] = useState(false)

  const attention = useQuery({
    queryKey: attentionKeys.order(code),
    queryFn: ({ signal }) => unwrap(listAttention({ signal })),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const item = attention.data ? retargetItem(attention.data.items, code) : null
  const start = item ? pickerStart(item.order) : null
  const unauthorized = attention.isError && toApiError(attention.error).status === 401
  useEffect(() => {
    if (unauthorized) void navigate(loginTarget(router.state.location))
  }, [unauthorized, navigate, router])

  let body
  if (attention.isPending) {
    body = (
      <p role="status" className="body text-slate">
        {t('retarget.loading')}
      </p>
    )
  } else if (attention.isError && !attention.data) {
    body = (
      <LoadError
        message={t('retarget.error')}
        error={attention.error}
        retrying={attention.isFetching}
        onRetry={() => void attention.refetch()}
      />
    )
  } else if (gone || !item) {
    body = <GoneNotice code={item?.order.code ?? code} />
  } else {
    body = (
      <div className="flex max-w-3xl min-w-0 flex-col gap-4">
        <OrderSummary item={item} />
        {start ? (
          <RetargetForm
            key={item.order.id}
            item={item}
            start={start}
            reloading={attention.isFetching}
            onReload={() => attention.refetch()}
            onGone={() => setGone(true)}
          />
        ) : (
          <p className="body text-pretty text-slate">{t('retarget.noStart')}</p>
        )}
      </div>
    )
  }

  return (
    <AppShell me={me} heading={t(PAGES.retarget.titleKey)} width={PAGES.retarget.width} breadcrumb={<BackBreadcrumb />}>
      {body}
    </AppShell>
  )
}

/** "Tổng quan bãi › Chọn ô mới". */
function BackBreadcrumb() {
  const { t } = useTranslation()
  return (
    <nav aria-label={t('yardBlock.breadcrumb.label')} data-slot="breadcrumb">
      <ol className="body flex flex-wrap items-center gap-x-1.5">
        <li className="flex items-center gap-1.5">
          <Link
            to="/bai"
            search={{}}
            className="inline-flex min-h-11 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
          >
            {t('shell.screens.bai')}
          </Link>
          <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
        </li>
        <li>
          <span aria-current="page" className="text-ink">
            {t('shell.screens.chon-o')}
          </span>
        </li>
      </ol>
    </nav>
  )
}

/** Lệnh đã được xử lý (không còn trong "Cần xử lý" với "Chọn ô mới"). */
function GoneNotice({ code }: { code: string }) {
  const { t } = useTranslation()
  const bannerRef = useRef<HTMLDivElement>(null)
  // Khối chọn ô (đang có focus) vừa biến mất: đưa focus sang banner, không để rơi về <body>.
  useEffect(() => {
    if (document.activeElement === null || document.activeElement === document.body) bannerRef.current?.focus()
  }, [])
  return (
    <div className="flex max-w-3xl flex-col items-start gap-3" data-slot="retarget-gone">
      <Banner ref={bannerRef} tabIndex={-1} variant="info" compact>
        {t('retarget.gone', { code })}
      </Banner>
      <Link
        to="/bai"
        search={{}}
        className="body inline-flex min-h-11 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
      >
        {t('retarget.backToYard')}
      </Link>
    </div>
  )
}

/** Đầu trang: lệnh và lý do tạm dừng. */
function OrderSummary({ item }: { item: AttentionItemOut }) {
  const { t } = useTranslation()
  const headingId = useId()
  const { order } = item
  const { from, to } = orderRoute(order, t('yardOverview.attention.dash'))

  return (
    <section aria-labelledby={headingId} data-slot="retarget-order" className="flex flex-col gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 id={headingId} className="title [overflow-wrap:anywhere]">
          {orderTitle(order)}
        </h2>
        <Chip variant="paused">{order.status_label}</Chip>
      </div>
      <dl className="body grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.container')}</dt>
        <dd data-slot="retarget-container" className="mono-id">
          {order.container.number_display}
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.route')}</dt>
        <dd data-slot="retarget-route" className="mono-id">
          <span className="whitespace-nowrap">{from} →</span> <span className="whitespace-nowrap">{to}</span>
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.rtg')}</dt>
        <dd>
          {order.rtg_code ? <span className="mono-id">{order.rtg_code}</span> : <span className="text-slate">{t('yardOverview.attention.noRtg')}</span>}
        </dd>
        <dt className="text-slate">{t('retarget.pausedReason')}</dt>
        <dd data-slot="retarget-reason" className="text-pretty break-words text-ink">
          {item.reason}
        </dd>
      </dl>
    </section>
  )
}

interface RetargetVars {
  orderId: number
  body: RetargetIn
}

/** Lỗi đang hiện trong alert của khối: các dòng, kèm nút "Thử lại" (gửi lại cùng key) hay "Tải lại" (đọc
 *  lại lệnh sau `STALE_VERSION`). */
interface Failure {
  lines: string[]
  stale?: true
}

function RetargetForm({
  item,
  start,
  reloading,
  onReload,
  onGone,
}: {
  item: AttentionItemOut
  start: PickerView
  reloading: boolean
  onReload: () => Promise<{ isError: boolean }>
  onGone: () => void
}) {
  const { t } = useTranslation()
  const toast = useToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const id = useId()
  const headingId = `${id}-tieu-de`
  const noteId = `${id}-chua-bam`
  const submitRef = useRef<HTMLButtonElement>(null)
  const { order } = item

  const [reason, setReason] = useState('')
  const [reasonError, setReasonError] = useState<string | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [finishing, setFinishing] = useState(false)

  const save = useAction<RetargetVars, WorkOrderOut>(
    ({ orderId, body }, options) => retargetWorkOrder({ path: { order_id: orderId }, body, ...options }),
    { onSuccess: (result, vars) => void finish(result, vars.body.target), onError: failed },
  )
  const busy = save.pending || finishing

  const slotsPrefix = ['target-slots', order.id] as const
  const picker = useSlotPicker({
    initial: start,
    slotsKey: (view) => [...slotsPrefix, view.block, view.bay],
    loadSlots: (view, signal) =>
      unwrap(listTargetSlots({ path: { order_id: order.id }, query: { block: view.block, bay: view.bay }, signal })),
    checkSlot: (slot) => unwrap(checkTargetSlot({ path: { order_id: order.id }, query: { slot } })),
    busy,
    isGone: isOrderGone,
    onGone,
    onPicked: clearAttempt,
  })
  const { target, loadError } = picker
  const loadGone = loadError !== null && isOrderGone(loadError)
  useEffect(() => {
    if (loadGone) onGone()
  }, [loadGone, onGone])

  const blocked = submitBlock(target, reason)

  async function finish(result: WorkOrderOut, slot: string) {
    setFinishing(true)
    toast(
      retargetToast(result, slot, {
        done: (cell, code) => t('retarget.done', { slot: cell, code }),
        stillPaused: t('retarget.stillPaused'),
      }),
    )
    // Rời trang trước (đọc lại danh sách của trang này lúc còn mở thì mục vừa xử lý biến mất, banner
    // "không còn cần chọn ô mới" lóe lên), rồi làm mới "Cần xử lý" và tổng quan (cùng D2 và hàng đợi: ô
    // đích đổi).
    await navigate({ to: '/bai', search: {} })
    void Promise.all([
      queryClient.invalidateQueries({ queryKey: attentionKeys.all }),
      queryClient.invalidateQueries({ queryKey: yardOverviewKeys.all }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks }),
      queryClient.invalidateQueries({ queryKey: queueKeys.all }),
    ])
  }

  function failed(error: ApiError) {
    switch (retargetFailure(error)) {
      case 'signIn':
        void navigate(loginTarget(router.state.location))
        return
      case 'gone':
        onGone()
        return
      case 'reason':
        setReasonError(error.fields.reason?.join(' ') ?? error.message)
        return
      case 'target':
        setFailure({ lines: error.fields.target ?? [error.message] })
        picker.setTarget(null)
        return
      case 'slot':
        setFailure({
          lines: error.hcViolations.length > 0 ? error.hcViolations.map(violationLine) : [error.message],
        })
        // Bỏ ô đã chọn, đánh giá lại mọi bay của lệnh (ô có thể ở bay khác bay đang xem).
        picker.setTarget(null)
        void queryClient.invalidateQueries({ queryKey: slotsPrefix })
        return
      case 'blocked':
        // Ô tựa lên ô giữ chỗ của lệnh đang tạm dừng: bỏ ô đã chọn (như D2 với mọi 409), đọc lại ô.
        setFailure({ lines: [error.message] })
        picker.setTarget(null)
        void queryClient.invalidateQueries({ queryKey: slotsPrefix })
        return
      case 'stale':
        setFailure({ lines: [error.message], stale: true })
        return
      case 'retry':
        setFailure({ lines: [error.message] })
        return
      case 'other':
        setFailure({
          lines: [...Object.values(error.fields).flat(), error.message].filter((line, index, all) => all.indexOf(line) === index),
        })
        return
    }
  }

  /** Người dùng đổi ô sau lỗi: alert cũ và "Thử lại" (gửi ô cũ) không còn đúng. */
  function clearAttempt() {
    setFailure(null)
    if (save.retryable) save.reset()
  }

  function changeReason(value: string) {
    setReason(value)
    setReasonError(null)
    // Lý do đổi: câu lỗi cũ (và "Tải lại", "Thử lại") không còn đúng; lần gửi sau là một yêu cầu mới (key
    // mới), không gửi lại lý do cũ.
    setFailure(null)
    if (save.retryable) save.reset()
  }

  function submit() {
    if (busy || blocked !== null || target === null) return
    picker.dropPendingCheck()
    setFailure(null)
    if (save.retryable) {
      save.retry()
      return
    }
    picker.setTypedError(null)
    setReasonError(null)
    save.run({ orderId: order.id, body: { target, version: order.version, reason: reason.trim() } })
  }

  function retry() {
    submitRef.current?.focus()
    setFailure(null)
    save.retry()
  }

  async function reload() {
    // Đọc lại lệnh (`version` mới). Đọc lỗi thì giữ câu và nút để thử lại. Đọc được: ô đã chọn được đánh
    // giá theo lệnh cũ nên bỏ, và đánh giá lại mọi bay theo lệnh mới.
    const result = await onReload()
    if (result.isError) return
    setFailure(null)
    picker.setTarget(null)
    void queryClient.invalidateQueries({ queryKey: slotsPrefix })
  }

  return (
    <section
      aria-labelledby={headingId}
      data-slot="retarget-picker"
      className="flex min-w-0 flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id={headingId} className="title">
          {t('retarget.pickerHeading')}
        </h2>
        <p className="body-sm text-pretty text-slate">
          {t('retarget.pickerIntro', { number: order.container.number_display })}
        </p>
      </div>

      <SlotPickerFields
        picker={picker}
        words={{
          target: (slot) => t('retarget.target', { slot }),
          noTarget: t('retarget.noTarget'),
          loadError: t('retarget.loadError'),
        }}
      />

      <ReasonField
        id={`${id}-ly-do`}
        value={reason}
        onChange={changeReason}
        error={reasonError ?? undefined}
        presets="orderRetarget"
        placeholder={t('retarget.reasonPlaceholder')}
        readOnly={busy}
      />

      {failure && (
        <div role="alert" data-slot="retarget-error" className="flex flex-col items-start gap-2">
          {failure.lines.map((line, index) => (
            <p key={index} className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">{line}</span>
            </p>
          ))}
          {save.retryable && (
            <Button type="button" variant="secondary" onClick={retry}>
              {t('retarget.retry')}
            </Button>
          )}
          {failure.stale && (
            <Button type="button" variant="secondary" pending={reloading} onClick={() => void reload()}>
              {reloading ? t('retarget.reloading') : t('retarget.reload')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="retarget-actions">
        <Button
          ref={submitRef}
          type="button"
          pending={busy}
          aria-disabled={blocked !== null || undefined}
          aria-describedby={blocked !== null ? noteId : undefined}
          onClick={submit}
        >
          {busy ? t('retarget.submitting') : t('retarget.submit')}
        </Button>
        <Button asChild variant="secondary">
          <Link to="/bai" search={{}}>
            {t('retarget.cancel')}
          </Link>
        </Button>
        {blocked === 'target' && (
          <span id={noteId} data-slot="retarget-need-target" className="body-sm text-slate">
            {t('retarget.needTarget')}
          </span>
        )}
        {blocked === 'reason' && <ReasonMissingNote id={noteId} />}
      </div>
    </section>
  )
}
