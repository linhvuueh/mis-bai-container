import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

import {
  cancelWorkOrder,
  checkTargetSlot,
  listEquipment,
  listTargetSlots,
  reassignWorkOrder,
  retargetWorkOrder,
  type WorkOrderOut,
  type WorkOrderQueueItemOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { RadioGroup } from '@/components/ui/radio-group'
import { ReasonField, ReasonMissingNote } from '@/components/ui/reason-field'
import { equipmentKeys } from '@/features/equipment/queries'
import { isOrderGone, pickerStart } from '@/features/retarget/retarget'
import {
  actionFailure,
  actionToast,
  cancelQuestion,
  errorLines,
  rtgChoices,
  saveBlock,
  type QueueActionKind,
  type SaveBlock,
  type ToastWords,
} from '@/features/work-orders/queue-actions'
import { SlotPickerFields } from '@/features/yard-block/slot-picker'
import { useSlotPicker, type SlotPicker } from '@/features/yard-block/slot-picker-state'
import { violationLine, type PickerView } from '@/features/yard-block/transfer-picker-rules'
import { useAction, type ActionCall } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import type { ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'

// Ba khối điều chỉnh lệnh mở ngay dưới một hàng của D5 · Hàng đợi (hàng mở rộng của data-table; FR-12c,
// UX-DR30, UX-DR34; story 4.8 phần B), theo mẫu khối đổi trạng thái thiết bị của D11
// (equipment-status-panel.tsx): không dialog, mỗi lúc một khối (màn giữ khối đang mở).
//
// - "Sửa ô đích": bộ chọn ô dùng chung (yard-block/slot-picker.tsx) đọc GET …/{id}/target-slots và
//   …/target-slots/check của lệnh, mở sẵn ở bay của ô đích (không có thì ô nguồn); ô lý do bắt buộc;
//   "Lưu ô đích" gửi POST …/{id}/retarget `{target, version, reason}`.
// - "Chuyển RTG": nhóm radio các RTG đang hoạt động (GET /api/equipment, bỏ RTG hiện tại), mỗi lựa chọn
//   "RTG-09 · F5, F6"; ô lý do; gửi POST …/{id}/reassign `{rtg_id, version, reason}`. Không có RTG nào
//   khác đang hoạt động: một câu, không có nút lưu.
// - "Hủy lệnh": câu xác nhận nêu lệnh, container và ô container giữ nguyên; ô lý do; [Hủy lệnh] (nút
//   ngoại lệ, viền đỏ) [Giữ lệnh]; gửi POST …/{id}/cancel `{version, reason}`.
//
// Chung: mở khối thì focus vào control đầu. Esc, "Đóng" hay "Giữ lệnh" đóng khối (màn trả focus về nút đã
// mở); đang gửi thì không đóng được. Gửi qua `useAction` (Idempotency-Key); đang gửi thì nút `pending`
// (`aria-busy`) và màn khóa các nút của mọi hàng. `version` lấy từ hàng đang hiện lúc bấm, nên sau "Tải
// lại" lần gửi sau mang `version` mới. Thành công: `onDone` với câu toast (màn đóng khối, hiện toast, đọc
// lại hàng đợi). Lỗi hiện trong khối (`role="alert"`), khối giữ mở và giữ lý do: xem `actionFailure`
// (queue-actions.ts).

type Item = WorkOrderQueueItemOut

export interface QueueActionPanelProps {
  /** id của khối, cho `aria-controls` của nút đã mở nó. */
  id: string
  kind: QueueActionKind
  /** Hàng đang hiện (đổi theo mỗi lần áp danh sách). */
  row: Item
  /** Esc, "Đóng", "Giữ lệnh": đóng khối, trả focus về nút đã mở. */
  onClose: () => void
  /** Máy chủ đã trả lời thành công; `toast` là câu toast. */
  onDone: (toast: string) => void
  /** Bắt đầu hoặc thôi chờ máy chủ. */
  onPendingChange: (pending: boolean) => void
  /** "Tải lại" sau `STALE_VERSION`: đọc lại hàng đợi và áp ngay; false khi đọc lỗi. */
  onReload: () => Promise<boolean>
  /** Máy chủ báo lệnh đã khác (409 khác, 404): đọc lại hàng đợi (không ép áp). */
  onStale: () => void
}

export function QueueActionPanel(props: QueueActionPanelProps) {
  switch (props.kind) {
    case 'retarget':
      return <RetargetPanel {...props} />
    case 'reassign':
      return <ReassignPanel {...props} />
    case 'cancel':
      return <CancelPanel {...props} />
  }
}

// ---------------------------------------------------------------------------------------
// Phần chung: lý do, lỗi, gửi
// ---------------------------------------------------------------------------------------

/** Lỗi đang hiện trong alert của khối, kèm "Tải lại" (sau `STALE_VERSION`). */
interface Failure {
  lines: string[]
  stale?: true
}

interface PanelActionOptions<Vars> {
  call: ActionCall<Vars, WorkOrderOut>
  /** Câu toast từ lệnh máy chủ trả và dữ liệu đã gửi. */
  toast: (result: WorkOrderOut, vars: Vars) => string
  props: QueueActionPanelProps
  /** 409 về ô (`SLOT_TAKEN`, `HC_VIOLATION`, `ORDER_BLOCKED`) và 422 tại `target`: bỏ ô đã chọn; `reread`:
   *  đọc lại ô. Chỉ "Sửa ô đích". */
  onSlotError?: (reread: boolean) => void
  /** Đã "Tải lại" xong (đọc được). */
  onReloaded?: () => void
  /** Lỗi `other` 409/422 (vd. RTG vừa chuyển bảo trì): đọc lại dữ liệu riêng của khối. */
  onOther?: () => void
}

function usePanelAction<Vars>({ call, toast, props, onSlotError, onReloaded, onOther }: PanelActionOptions<Vars>) {
  const navigate = useNavigate()
  const router = useRouter()
  const { onDone, onPendingChange, onReload, onStale } = props
  const [reason, setReason] = useState('')
  const [reasonError, setReasonError] = useState<string | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [reloading, setReloading] = useState(false)

  const action = useAction<Vars, WorkOrderOut>(call, {
    onSuccess: (result, vars) => onDone(toast(result, vars)),
    onError: failed,
  })

  function failed(error: ApiError) {
    switch (actionFailure(error)) {
      case 'signIn':
        void navigate(loginTarget(router.state.location))
        return
      case 'reason':
        setReasonError(error.fields.reason?.join(' ') ?? error.message)
        return
      case 'slot':
        setFailure({ lines: error.hcViolations.length > 0 ? error.hcViolations.map(violationLine) : [error.message] })
        onSlotError?.(true)
        return
      case 'blocked':
        setFailure({ lines: [error.message] })
        onSlotError?.(true)
        return
      case 'target':
        setFailure({ lines: errorLines(error) })
        onSlotError?.(false)
        return
      case 'stale':
        setFailure({ lines: [error.message], stale: true })
        return
      case 'retry':
        setFailure({ lines: [error.message] })
        return
      case 'other':
        setFailure({ lines: errorLines(error) })
        // Lệnh đã khác (đã bắt đầu, đã xong, đã hủy…): đọc lại hàng đợi để nút và hàng đúng với máy chủ.
        if (error.status === 409 || error.status === 404) onStale()
        if (error.status === 409 || error.status === 422) onOther?.()
        return
    }
  }

  // Báo màn: đang chờ máy chủ thì các nút của mọi hàng bị khóa. Khối gỡ đi thì thôi chờ.
  useEffect(() => {
    onPendingChange(action.pending)
  }, [action.pending, onPendingChange])
  useEffect(() => () => onPendingChange(false), [onPendingChange])

  /** Người dùng đổi dữ liệu sau lỗi: câu lỗi cũ (và "Thử lại", "Tải lại") không còn đúng; lần gửi sau là
   *  một yêu cầu mới (key mới). */
  function clearAttempt() {
    setFailure(null)
    if (action.retryable) action.reset()
  }

  function changeReason(value: string) {
    setReason(value)
    setReasonError(null)
    clearAttempt()
  }

  function submit(vars: Vars) {
    if (action.pending) return
    setFailure(null)
    // Vừa lỗi mạng hoặc 5xx: gửi lại cùng key (lần trước có thể đã làm xong).
    if (action.retryable) {
      action.retry()
      return
    }
    setReasonError(null)
    action.run(vars)
  }

  function retry(focusTarget: RefObject<HTMLButtonElement | null>) {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút lưu.
    focusTarget.current?.focus()
    setFailure(null)
    action.retry()
  }

  async function reload(focusTarget: RefObject<HTMLButtonElement | null>) {
    if (reloading) return
    setReloading(true)
    const ok = await onReload()
    setReloading(false)
    // Đọc lỗi thì giữ câu và nút để thử lại.
    if (!ok) return
    // "Tải lại" sắp biến mất: focus sang nút lưu.
    focusTarget.current?.focus()
    setFailure(null)
    onReloaded?.()
  }

  return { action, reason, reasonError, failure, setFailure, reloading, changeReason, clearAttempt, submit, retry, reload }
}

/** Khung khối: nhãn, Esc đóng khối (trừ khi đang gửi), focus control đầu khi mở. */
function PanelFrame({
  id,
  kind,
  heading,
  pending,
  onClose,
  focusReady = true,
  children,
}: {
  id: string
  kind: QueueActionKind
  heading: ReactNode
  pending: boolean
  onClose: () => void
  /** Control đầu đã có (vd. danh sách RTG đã tải): focus lúc này nếu chưa focus lần nào. */
  focusReady?: boolean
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
      data-slot="queue-action-panel"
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

/** Alert lỗi của khối: các dòng, "Thử lại" (gửi lại cùng key) hay "Tải lại" (đọc lại hàng đợi). */
function FailureAlert({
  panel,
  submitRef,
}: {
  panel: Pick<ReturnType<typeof usePanelAction>, 'failure' | 'reloading' | 'retry' | 'reload'> & {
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
function PanelActions({
  submitRef,
  submitLabel,
  pending,
  block,
  blockText,
  danger = false,
  closeLabel,
  onSubmit,
  onClose,
}: {
  submitRef: RefObject<HTMLButtonElement | null>
  submitLabel: string
  pending: boolean
  block: SaveBlock
  /** Câu khi chưa chọn ô / RTG. */
  blockText?: string
  /** "Hủy lệnh": nút ngoại lệ (viền và chữ status-blocked-text). */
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
        aria-disabled={block !== null || undefined}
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
      {block === 'reason' ? (
        <ReasonMissingNote id={noteId} />
      ) : (
        block !== null && (
          <span id={noteId} data-slot="queue-action-need" className="body-sm text-slate">
            {blockText}
          </span>
        )
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Sửa ô đích
// ---------------------------------------------------------------------------------------

interface RetargetVars {
  target: string
  version: number
  reason: string
}

function RetargetPanel(props: QueueActionPanelProps) {
  const { row, id, onClose } = props
  const { t } = useTranslation()
  const start = pickerStart(row)
  const heading = t('queue.actions.retargetPanel.heading', { code: row.code })
  if (start) return <RetargetForm {...props} start={start} heading={heading} />
  // Lệnh chưa có ô nguồn hay ô đích (chưa xảy ra ở Epic 4): chưa mở được bộ chọn ô.
  return (
    <PanelFrame id={id} kind="retarget" heading={heading} pending={false} onClose={onClose}>
      <p className="body text-pretty text-slate">{t('queue.actions.retargetPanel.noStart')}</p>
      <div>
        <Button type="button" variant="secondary" onClick={onClose}>
          {t('queue.actions.close')}
        </Button>
      </div>
    </PanelFrame>
  )
}

function RetargetForm({ start, heading, ...props }: QueueActionPanelProps & { start: PickerView; heading: string }) {
  const { row, id, onClose, onStale } = props
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const slotsPrefix = ['target-slots', row.id] as const
  // Bộ chọn ô cần `busy` của lần gửi, lần gửi cần bỏ ô đã chọn của bộ chọn: nối qua ref.
  const pickerRef = useRef<SlotPicker | null>(null)

  const panel = usePanelAction<RetargetVars>({
    call: (body, options) => retargetWorkOrder({ path: { order_id: row.id }, body, ...options }),
    toast: (result, vars) => actionToast('retarget', result, vars.target, toastWords(t)),
    props,
    onSlotError: (reread) => {
      // Bỏ ô đã chọn; 409 về ô thì đánh giá lại mọi bay của lệnh (ô có thể ở bay khác bay đang xem).
      pickerRef.current?.setTarget(null)
      if (reread) void queryClient.invalidateQueries({ queryKey: slotsPrefix })
    },
    onReloaded: () => {
      // Ô đã chọn được đánh giá theo lệnh cũ: bỏ, đánh giá lại theo lệnh mới.
      pickerRef.current?.setTarget(null)
      void queryClient.invalidateQueries({ queryKey: slotsPrefix })
    },
  })
  const busy = panel.action.pending

  const picker = useSlotPicker({
    initial: start,
    slotsKey: (view) => [...slotsPrefix, view.block, view.bay],
    loadSlots: (view, signal) =>
      unwrap(listTargetSlots({ path: { order_id: row.id }, query: { block: view.block, bay: view.bay }, signal })),
    checkSlot: (slot) => unwrap(checkTargetSlot({ path: { order_id: row.id }, query: { slot } })),
    busy,
    isGone: isOrderGone,
    onGone: (message) => {
      panel.setFailure({ lines: [message] })
      onStale()
    },
    onPicked: panel.clearAttempt,
  })
  useEffect(() => {
    pickerRef.current = picker
  })
  const { target } = picker
  const block = saveBlock('retarget', target, panel.reason)

  function submit() {
    if (busy || block !== null || target === null) return
    picker.dropPendingCheck()
    picker.setTypedError(null)
    panel.submit({ target, version: row.version, reason: panel.reason.trim() })
  }

  const intro = row.target
    ? t('queue.actions.retargetPanel.intro', { number: row.container.number_display, slot: row.target.code })
    : t('queue.actions.retargetPanel.introNoTarget', { number: row.container.number_display })

  return (
    <PanelFrame id={id} kind="retarget" heading={heading} pending={busy} onClose={onClose}>
      <p className="body-sm -mt-2 text-pretty text-slate">{intro}</p>
      <SlotPickerFields
        picker={picker}
        words={{
          target: (slot) => t('queue.actions.retargetPanel.target', { slot }),
          noTarget: t('queue.actions.retargetPanel.noTarget'),
          loadError: t('queue.actions.retargetPanel.loadError'),
        }}
      />
      <ReasonField
        id={reasonId}
        value={panel.reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        placeholder={t('queue.actions.retargetPanel.reasonPlaceholder')}
        readOnly={busy}
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('queue.actions.retargetPanel.submitting') : t('queue.actions.retargetPanel.submit')}
        pending={busy}
        block={block}
        blockText={t('queue.actions.retargetPanel.needTarget')}
        closeLabel={t('queue.actions.close')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}

// ---------------------------------------------------------------------------------------
// Chuyển RTG
// ---------------------------------------------------------------------------------------

interface ReassignVars {
  rtg_id: number
  version: number
  reason: string
  /** Mã RTG đã chọn (câu toast khi máy chủ không trả mã); không gửi. */
  code: string
}

function ReassignPanel(props: QueueActionPanelProps) {
  const { row, id, onClose } = props
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const [chosen, setChosen] = useState<string>('')

  const equipment = useQuery({
    queryKey: equipmentKeys.list,
    queryFn: () => unwrap(listEquipment()),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const choices = equipment.data ? rtgChoices(equipment.data.items, row.rtg_code) : null
  const choice = choices?.find((item) => String(item.id) === chosen) ?? null

  const panel = usePanelAction<ReassignVars>({
    call: ({ rtg_id, version, reason }, options) =>
      reassignWorkOrder({ path: { order_id: row.id }, body: { rtg_id, version, reason }, ...options }),
    toast: (result, vars) => actionToast('reassign', result, vars.code, toastWords(t)),
    props,
    // RTG đã chọn có thể vừa chuyển bảo trì hay không còn: đọc lại danh sách RTG (lựa chọn mất thì bỏ chọn).
    onOther: () => void queryClient.invalidateQueries({ queryKey: equipmentKeys.list }),
  })
  const busy = panel.action.pending
  const block = saveBlock('reassign', choice?.id ?? null, panel.reason)

  function choose(value: string) {
    if (busy) return
    setChosen(value)
    panel.clearAttempt()
  }

  function submit() {
    if (busy || block !== null || choice === null) return
    panel.submit({ rtg_id: choice.id, version: row.version, reason: panel.reason.trim(), code: choice.code })
  }

  let body: ReactNode
  if (choices === null) {
    body = equipment.isError ? (
      <div role="alert" className="flex flex-col items-start gap-2">
        <p className="body-sm flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>{t('queue.actions.reassignPanel.error')}</span>
        </p>
        <Button
          type="button"
          variant="secondary"
          size="row"
          pending={equipment.isFetching}
          onClick={() => void equipment.refetch()}
        >
          {equipment.isFetching ? t('loadError.retrying') : t('loadError.retry')}
        </Button>
      </div>
    ) : (
      <p role="status" className="body-sm text-slate">
        {t('queue.actions.reassignPanel.loading')}
      </p>
    )
  } else if (choices.length === 0) {
    body = (
      <p data-slot="reassign-none" className="body text-pretty text-slate">
        {t('queue.actions.reassignPanel.none')}
      </p>
    )
  }

  return (
    <PanelFrame
      id={id}
      kind="reassign"
      heading={t('queue.actions.reassignPanel.heading', { code: row.code })}
      pending={busy}
      onClose={onClose}
      // Tải lỗi: focus vào "Thử lại" của khối.
      focusReady={choices !== null || equipment.isError}
    >
      <p className="body-sm -mt-2 text-pretty text-slate">
        {row.rtg_code
          ? t('queue.actions.reassignPanel.intro', { rtg: row.rtg_code })
          : t('queue.actions.reassignPanel.introNoRtg')}
      </p>
      {body ?? (
        <>
          <RadioGroup
            name={`chuyen-rtg-${row.id}`}
            legend={t('queue.actions.reassignPanel.legend')}
            required
            columns={3}
            options={(choices ?? []).map((item) => ({ value: String(item.id), label: item.label }))}
            value={choice ? chosen : ''}
            onChange={choose}
          />
          <ReasonField
            id={reasonId}
            value={panel.reason}
            onChange={panel.changeReason}
            error={panel.reasonError ?? undefined}
            placeholder={t('queue.actions.reassignPanel.reasonPlaceholder')}
            readOnly={busy}
          />
          <FailureAlert panel={panel} submitRef={submitRef} />
        </>
      )}
      {body === undefined ? (
        <PanelActions
          submitRef={submitRef}
          submitLabel={busy ? t('queue.actions.reassignPanel.submitting') : t('queue.actions.reassignPanel.submit')}
          pending={busy}
          block={block}
          blockText={t('queue.actions.reassignPanel.needRtg')}
          closeLabel={t('queue.actions.close')}
          onSubmit={submit}
          onClose={onClose}
        />
      ) : (
        <div>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t('queue.actions.close')}
          </Button>
        </div>
      )}
    </PanelFrame>
  )
}

// ---------------------------------------------------------------------------------------
// Hủy lệnh
// ---------------------------------------------------------------------------------------

interface CancelVars {
  version: number
  reason: string
}

function CancelPanel(props: QueueActionPanelProps) {
  const { row, id, onClose } = props
  const { t } = useTranslation()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)

  const panel = usePanelAction<CancelVars>({
    call: (body, options) => cancelWorkOrder({ path: { order_id: row.id }, body, ...options }),
    toast: (result) => actionToast('cancel', result, row.code, toastWords(t)),
    props,
  })
  const busy = panel.action.pending
  const block = saveBlock('cancel', null, panel.reason)

  function submit() {
    if (busy || block !== null) return
    panel.submit({ version: row.version, reason: panel.reason.trim() })
  }

  const question = cancelQuestion(row, {
    withSource: (code, number, slot) => t('queue.actions.cancelPanel.question', { code, number, slot }),
    withoutSource: (code, number) => t('queue.actions.cancelPanel.questionNoSource', { code, number }),
  })

  return (
    <PanelFrame id={id} kind="cancel" heading={question} pending={busy} onClose={onClose}>
      <ReasonField
        id={reasonId}
        value={panel.reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        placeholder={t('queue.actions.cancelPanel.reasonPlaceholder')}
        readOnly={busy}
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('queue.actions.cancelPanel.submitting') : t('queue.actions.cancelPanel.submit')}
        pending={busy}
        block={block}
        danger
        closeLabel={t('queue.actions.cancelPanel.keep')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}

function toastWords(t: TFunction): ToastWords {
  return {
    retarget: (code: string, slot: string) => t('queue.actions.retargetPanel.done', { code, slot }),
    reassign: (code: string, rtg: string) => t('queue.actions.reassignPanel.done', { code, rtg }),
    cancel: (code: string) => t('queue.actions.cancelPanel.done', { code }),
  }
}
