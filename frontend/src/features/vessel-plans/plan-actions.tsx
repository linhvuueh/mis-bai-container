import { useQuery, useQueryClient } from '@tanstack/react-query'
import { OctagonX } from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import {
  approveVesselPlan,
  cancelVesselPlan,
  checkPlanItemSlot,
  listBlocks,
  listPlanItemSlots,
  recomputeVesselPlan,
  retargetVesselPlanItem,
  type VesselPlanApproveOut,
  type VesselPlanDetailOut,
  type VesselPlanItemOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { ReasonField } from '@/components/ui/reason-field'
import { blockKeys } from '@/features/blocks/queries'
import { submitBlock } from '@/features/retarget/retarget'
import { reloadPlan } from '@/features/vessel-plans/queries'
import {
  approveBlock,
  approveOutcome,
  cancelPlanQuestion,
  isPlanItemGone,
  missingReasonCount,
  needsBlockList,
  pickerStartOf,
  planActionFailure,
  recomputeBlock,
  type ApproveActionInfo,
  type PlanDraft,
} from '@/features/vessel-plans/rules'
import { FailureAlert, PanelActions, PanelFrame } from '@/features/work-orders/action-panel'
import { usePanelAction, type PanelCallbacks } from '@/features/work-orders/action-panel-state'
import { SlotPickerFields } from '@/features/yard-block/slot-picker'
import { useSlotPicker, type SlotPicker } from '@/features/yard-block/slot-picker-state'
import type { PickerView } from '@/features/yard-block/transfer-picker-rules'
import { unwrap } from '@/lib/api'
import { formatInteger } from '@/lib/format'

// Thao tác trên kế hoạch tàu ở D3 (/ke-hoach-tau/<mã>; FR-12, UX-DR5/16/23/30/34; story 6.3 phần B), theo
// mẫu khối trong luồng của D5 (khung, alert lỗi, hàng nút và bộ gửi dùng chung ở
// work-orders/action-panel*.ts[x]); không dialog.
//
// - "Sửa dòng" (`EditRowPanel`, mở ngay dưới dòng dỡ chờ duyệt; nhiều dòng mở cùng lúc): câu mở đầu nêu
//   container và ô đích hiện tại; bộ chọn ô đọc GET /api/vessel-plans/{code}/items/{id}/target-slots và
//   …/check (container còn trên tàu, không có ô nguồn), mở ở block/bay của ô đích dòng đó, không có thì
//   của dòng khác có ô, không dòng nào có ô thì block đầu tiên của bãi, bay 1; ô lý do bắt buộc; "Lưu ô
//   đích" (`aria-disabled` kèm "Chọn một ô đạt"/"Cần lý do để lưu") gửi POST …/items/{id}/retarget
//   `{target, version, reason}`; "Bỏ sửa" đóng. Ô đã chọn và lý do được báo lên màn (bản nháp) để thanh
//   tóm tắt đếm dòng thiếu lý do.
// - "Yêu cầu tính lại" (`RecomputeAction`): một lần bấm gửi POST …/recompute (body rỗng), không hỏi
//   xác nhận (không phá hủy: dòng sửa tay giữ nguyên). `aria-disabled` kèm câu khi không có dòng nào để
//   tính lại hay còn dòng đang sửa.
// - "Hủy kế hoạch" (`CancelPlanPanel`, mở ngay dưới đầu trang): câu hỏi nêu mã và số lệnh bị hủy
//   (`cancel_count`; kế hoạch có kế hoạch thay thế đang mở thêm "Kế hoạch thay thế … cũng bị hủy.", hủy
//   chính kế hoạch thay thế đang mở thì câu riêng, story 6.6); ô lý do bắt buộc; [Hủy kế hoạch] (nút ngoại lệ, `aria-disabled` kèm "Cần lý do để
//   hủy") [Giữ kế hoạch]; gửi POST …/cancel `{reason}`.
// - "Duyệt N lệnh" / "Phát hành N lệnh còn lại" (`ApproveAction`, story 6.4 phần B): một lần bấm gửi POST
//   …/approve (không body), không hỏi xác nhận (hành động chính của màn; UX-DR34 chỉ xác nhận thao tác phá
//   hủy). `aria-disabled` kèm câu khi còn dòng sửa thiếu lý do ("Còn n dòng sửa thiếu lý do") hay còn
//   dòng đang sửa. Toast theo `released_count`/`kept_count` của phản hồi.
//
// Mọi POST mang Idempotency-Key (`useAction`). Lỗi theo `planActionFailure` (rules.ts): 409 về ô thì bỏ ô
// đã chọn và đánh giá lại bay; 409 dữ liệu cũ (`STALE_VERSION`, `INVALID_TRANSITION`; với tính lại và hủy
// là mọi 409) thì câu kèm "Tải lại" (đọc lại chi tiết); 404 thì câu "không còn". Thành công: `onDone` với
// câu toast (màn đóng panel, bỏ bản nháp, hiện toast, làm mới D3, D2, D1).

type Item = VesselPlanItemOut

// ---------------------------------------------------------------------------------------
// Sửa dòng
// ---------------------------------------------------------------------------------------

export interface EditRowPanelProps extends Omit<PanelCallbacks, 'onPendingChange'> {
  /** id của panel, cho `aria-controls` của nút "Sửa dòng". */
  id: string
  planCode: string
  /** Dòng đang hiện (đổi theo mỗi lần poll). */
  row: Item
  /** `version` của dòng ghi trong bản nháp lúc mở panel (hay lúc "Tải lại"); gửi kèm khi lưu. */
  version: number
  /** Một thao tác ghi khác trên kế hoạch đang chạy: nút lưu `aria-disabled`, bấm không gửi. */
  locked: boolean
  /** Mọi dòng của kế hoạch (tìm chỗ mở bộ chọn khi dòng chưa có ô). */
  items: readonly Item[]
  /** "Bỏ sửa", Esc: đóng panel, bỏ bản nháp, trả focus về nút "Sửa dòng". */
  onClose: () => void
  /** Ô đã chọn và lý do đang gõ. Tham chiếu không đổi giữa các lần render. */
  onDraftChange: (draft: Omit<PlanDraft, 'version'>) => void
  /** Bắt đầu/thôi gửi của dòng này. Tham chiếu không đổi giữa các lần render. */
  onPendingChange: (orderId: number, pending: boolean) => void
}

export function EditRowPanel(props: EditRowPanelProps) {
  const { row, items, id, onClose } = props
  const { t } = useTranslation()
  const heading = t('vesselPlans.actions.retarget.heading', { code: row.code })
  // Không dòng nào của kế hoạch có ô đích: mở ở block đầu tiên của bãi (danh sách block sẵn có).
  const needBlocks = needsBlockList(items)
  const blocks = useQuery({
    queryKey: blockKeys.list,
    queryFn: () => unwrap(listBlocks()),
    enabled: needBlocks,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const firstBlock = blocks.data?.items[0]?.code ?? null
  const start = pickerStartOf(row, items, firstBlock)
  if (start) return <EditRowForm {...props} start={start} heading={heading} />

  let body: ReactNode
  if (blocks.isError) {
    body = (
      <div role="alert" className="flex flex-col items-start gap-2">
        <p className="body-sm flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>{t('vesselPlans.actions.retarget.blocksError')}</span>
        </p>
        <Button type="button" variant="secondary" size="row" pending={blocks.isFetching} onClick={() => void blocks.refetch()}>
          {blocks.isFetching ? t('loadError.retrying') : t('loadError.retry')}
        </Button>
      </div>
    )
  } else if (blocks.data) {
    body = <p className="body text-pretty text-slate">{t('vesselPlans.actions.retarget.noBlocks')}</p>
  } else {
    body = (
      <p role="status" className="body-sm text-slate">
        {t('vesselPlans.actions.retarget.blocksLoading')}
      </p>
    )
  }
  return (
    <PanelFrame
      id={id}
      kind="retarget"
      slot="plan-action-panel"
      heading={heading}
      pending={false}
      onClose={onClose}
      focusReady={blocks.isError || blocks.data !== undefined}
    >
      {body}
      <div>
        <Button type="button" variant="secondary" onClick={onClose}>
          {t('vesselPlans.actions.retarget.close')}
        </Button>
      </div>
    </PanelFrame>
  )
}

interface RetargetVars {
  target: string
  version: number
  reason: string
}

function EditRowForm({
  start,
  heading,
  row,
  version,
  locked,
  id,
  planCode,
  onClose,
  onDone,
  onStale,
  onReload,
  onDraftChange,
  onPendingChange,
}: EditRowPanelProps & { start: PickerView; heading: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const slotsPrefix = ['plan-item-slots', planCode, row.id] as const
  // Bộ chọn ô cần `busy` của lần gửi, lần gửi cần bỏ ô đã chọn của bộ chọn: nối qua ref.
  const pickerRef = useRef<SlotPicker | null>(null)
  const rowId = row.id
  const pendingChange = useCallback((pending: boolean) => onPendingChange(rowId, pending), [onPendingChange, rowId])

  const panel = usePanelAction<RetargetVars, Item>({
    call: (body, options) => retargetVesselPlanItem({ path: { code: planCode, order_id: row.id }, body, ...options }),
    toast: (result, vars) =>
      t('vesselPlans.actions.retarget.done', { slot: result.target?.code ?? vars.target, code: result.code }),
    props: { onDone, onStale, onPendingChange: pendingChange, onReload },
    classify: (error) => planActionFailure(error, 'item'),
    goneMessage: t('vesselPlans.actions.retarget.gone'),
    onSlotError: (reread) => {
      // Bỏ ô đã chọn; 409 về ô thì đánh giá lại mọi bay của dòng (ô có thể ở bay khác bay đang xem).
      pickerRef.current?.setTarget(null)
      if (reread) void queryClient.invalidateQueries({ queryKey: slotsPrefix })
    },
    onReloaded: () => {
      // Ô đã chọn được đánh giá theo dòng cũ: bỏ, đánh giá lại theo dòng mới.
      pickerRef.current?.setTarget(null)
      void queryClient.invalidateQueries({ queryKey: slotsPrefix })
    },
  })
  const busy = panel.action.pending
  const blocked = locked && !busy

  const picker = useSlotPicker({
    initial: start,
    slotsKey: (view) => [...slotsPrefix, view.block, view.bay],
    loadSlots: (view, signal) =>
      unwrap(listPlanItemSlots({ path: { code: planCode, order_id: row.id }, query: { block: view.block, bay: view.bay }, signal })),
    checkSlot: (slot) => unwrap(checkPlanItemSlot({ path: { code: planCode, order_id: row.id }, query: { slot } })),
    busy,
    isGone: isPlanItemGone,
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
  const reason = panel.reason

  // Báo bản nháp lên màn (thanh tóm tắt đếm dòng đã chọn ô mà thiếu lý do).
  useEffect(() => {
    onDraftChange({ orderId: rowId, target, reason })
  }, [onDraftChange, rowId, target, reason])

  const block = submitBlock(target, reason)

  function submit() {
    if (busy || blocked || block !== null || target === null) return
    picker.dropPendingCheck()
    picker.setTypedError(null)
    // `version` của bản nháp (lúc mở panel), không phải của lần poll mới nhất: dòng bị người khác sửa trong
    // lúc panel mở thì máy chủ trả 409 STALE_VERSION thay vì ghi đè.
    panel.submit({ target, version, reason: reason.trim() })
  }

  const intro = row.target
    ? t('vesselPlans.actions.retarget.intro', { number: row.container.number_display, slot: row.target.code })
    : t('vesselPlans.actions.retarget.introNoTarget', { number: row.container.number_display })

  return (
    <PanelFrame id={id} kind="retarget" slot="plan-action-panel" heading={heading} pending={busy} onClose={onClose}>
      <p data-slot="plan-edit-intro" className="body-sm -mt-2 text-pretty text-slate">
        {intro}
      </p>
      <SlotPickerFields
        picker={picker}
        words={{
          target: (slot) => t('vesselPlans.actions.retarget.target', { slot }),
          noTarget: t('vesselPlans.actions.retarget.noTarget'),
          loadError: t('vesselPlans.actions.retarget.loadError'),
        }}
      />
      <ReasonField
        id={reasonId}
        value={reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        presets="orderRetarget"
        placeholder={t('vesselPlans.actions.retarget.reasonPlaceholder')}
        readOnly={busy}
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('vesselPlans.actions.retarget.submitting') : t('vesselPlans.actions.retarget.submit')}
        pending={busy}
        locked={blocked}
        block={block}
        blockText={t('vesselPlans.actions.retarget.needTarget')}
        closeLabel={t('vesselPlans.actions.retarget.close')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}

// ---------------------------------------------------------------------------------------
// Yêu cầu tính lại
// ---------------------------------------------------------------------------------------

type NoVars = Record<string, never>

/** Nút "Yêu cầu tính lại" của vùng thao tác đầu trang, kèm câu khi chưa bấm được và alert lỗi. */
export function RecomputeAction({
  plan,
  draftCount,
  locked,
  onDone,
  onStale,
  onPendingChange,
}: {
  plan: VesselPlanDetailOut
  /** Số panel "Sửa dòng" đang mở. */
  draftCount: number
  /** Một thao tác ghi khác trên kế hoạch đang chạy (hay vừa xong, chưa đọc lại): `aria-disabled`, bấm không
   *  gửi. */
  locked: boolean
} & Omit<PanelCallbacks, 'onReload'>) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const noteId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const code = plan.code
  const panel = usePanelAction<NoVars, VesselPlanDetailOut>({
    call: (_vars, options) => recomputeVesselPlan({ path: { code }, body: {}, ...options }),
    toast: (result) => t('vesselPlans.actions.recompute.done', { code: result.code }),
    props: { onDone, onStale, onPendingChange, onReload: () => reloadPlan(queryClient, code) },
    classify: (error) => planActionFailure(error, 'plan'),
    goneMessage: t('vesselPlans.actions.recompute.gone'),
  })
  const busy = panel.action.pending
  const block = recomputeBlock(plan.items, draftCount)
  const blocked = locked && !busy

  function submit() {
    if (busy || blocked || block !== null) return
    panel.submit({})
  }

  return (
    <div data-slot="plan-recompute" className="flex max-w-md flex-col items-start gap-1">
      <Button
        ref={submitRef}
        type="button"
        variant="secondary"
        size="row"
        pending={busy}
        aria-disabled={block !== null || blocked || undefined}
        aria-describedby={block !== null ? noteId : undefined}
        onClick={submit}
      >
        {busy ? t('vesselPlans.actions.recompute.submitting') : t('vesselPlans.actions.recompute.submit')}
      </Button>
      {block !== null && (
        <span id={noteId} data-slot="plan-recompute-block" className="body-sm text-pretty text-slate">
          {block === 'manualOnly' ? t('vesselPlans.actions.recompute.manualOnly') : t('vesselPlans.actions.recompute.drafts')}
        </span>
      )}
      <FailureAlert panel={panel} submitRef={submitRef} />
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Duyệt kế hoạch (story 6.4 phần B)
// ---------------------------------------------------------------------------------------

interface ApproveVars {
  kind: ApproveActionInfo['kind']
}

/** Nút "Duyệt N lệnh" (nút chính, kế hoạch chờ duyệt) hay "Phát hành N lệnh còn lại" (nút phụ, kế hoạch đã
 *  duyệt) của vùng thao tác đầu trang, kèm câu khi chưa bấm được và alert lỗi. */
export function ApproveAction({
  plan,
  action,
  drafts,
  locked,
  onDone,
  onStale,
  onPendingChange,
  onFailureChange,
}: {
  plan: VesselPlanDetailOut
  /** Loại nút và số dòng (`approveAction` của rules.ts). */
  action: ApproveActionInfo
  /** Bản nháp "Sửa dòng" đang mở. */
  drafts: readonly PlanDraft[]
  /** Một thao tác ghi khác trên kế hoạch đang chạy (hay vừa xong, chưa đọc lại): `aria-disabled`, bấm không
   *  gửi. */
  locked: boolean
  /** Alert lỗi đang hiện hay đã hết: màn giữ nút (và alert) tới khi lỗi được bỏ, kể cả khi poll vừa làm
   *  kế hoạch hết dòng để duyệt. Tham chiếu không đổi giữa các lần render. */
  onFailureChange: (failed: boolean) => void
} & Omit<PanelCallbacks, 'onReload'>) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const noteId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const code = plan.code
  // Nút lúc bấm (loại, số dòng): poll trong lúc chờ có thể đổi kế hoạch (vd. vừa sang Đã duyệt), câu toast
  // và chữ "Đang …" vẫn theo lần bấm.
  const [sent, setSent] = useState<ApproveActionInfo>(action)
  const panel = usePanelAction<ApproveVars, VesselPlanApproveOut>({
    // Không body: `kind` chỉ để chọn câu toast.
    call: (_vars, options) => approveVesselPlan({ path: { code }, ...options }),
    toast: (result, vars) => {
      const again = vars.kind === 'reapprove'
      const values = {
        code: result.plan.code,
        released: formatInteger(result.released_count),
        kept: formatInteger(result.kept_count),
      }
      switch (approveOutcome(result)) {
        case 'none':
          return t('vesselPlans.actions.approve.none')
        case 'partial':
          return t(again ? 'vesselPlans.actions.approve.reapprovePartial' : 'vesselPlans.actions.approve.donePartial', values)
        case 'all':
          return t(again ? 'vesselPlans.actions.approve.reapproveDone' : 'vesselPlans.actions.approve.done', values)
      }
    },
    props: { onDone, onStale, onPendingChange, onReload: () => reloadPlan(queryClient, code) },
    classify: (error) => planActionFailure(error, 'plan'),
    goneMessage: t('vesselPlans.actions.approve.gone'),
  })
  const busy = panel.action.pending
  const block = approveBlock(drafts)
  const blocked = locked && !busy
  const count = formatInteger(action.count)
  const again = (busy ? sent.kind : action.kind) === 'reapprove'

  const failed = panel.failure !== null
  useEffect(() => {
    onFailureChange(failed)
  }, [failed, onFailureChange])
  useEffect(() => () => onFailureChange(false), [onFailureChange])

  function submit() {
    if (busy || blocked || block !== null) return
    const changed = sent.kind !== action.kind || sent.count !== action.count
    setSent(action)
    // Sau lỗi mạng/5xx mà kế hoạch đã đổi (poll): lần bấm này là một yêu cầu mới (key mới), không gửi lại
    // key cũ (máy chủ sẽ trả kết quả đã lưu của lần trước).
    if (panel.action.retryable && changed) {
      panel.clearAttempt()
      panel.action.run({ kind: action.kind })
      return
    }
    panel.submit({ kind: action.kind })
  }

  let label: string
  if (busy) label = again ? t('vesselPlans.actions.approve.reapproving') : t('vesselPlans.actions.approve.submitting')
  else label = again ? t('vesselPlans.actions.approve.reapprove', { count }) : t('vesselPlans.actions.approve.submit', { count })

  return (
    <div data-slot="plan-approve" data-kind={action.kind} className="flex max-w-md flex-col items-start gap-1">
      <Button
        ref={submitRef}
        type="button"
        variant={again ? 'secondary' : 'primary'}
        size="row"
        pending={busy}
        aria-disabled={block !== null || blocked || undefined}
        aria-describedby={block !== null ? noteId : undefined}
        onClick={submit}
      >
        {label}
      </Button>
      {block !== null && (
        <span
          id={noteId}
          data-slot="plan-approve-block"
          data-reason={block}
          className={
            block === 'missingReason'
              ? 'body-sm text-pretty font-medium text-status-warning-text'
              : 'body-sm text-pretty text-slate'
          }
        >
          {block === 'missingReason'
            ? t('vesselPlans.actions.approve.missingReason', { count: formatInteger(missingReasonCount(drafts)) })
            : t('vesselPlans.actions.approve.drafts')}
        </span>
      )}
      <FailureAlert panel={panel} submitRef={submitRef} />
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Hủy kế hoạch
// ---------------------------------------------------------------------------------------

interface CancelVars {
  reason: string
}

/** Panel "Hủy kế hoạch" mở ngay dưới đầu trang (trong luồng, xác nhận một bước). */
export function CancelPlanPanel({
  id,
  plan,
  locked,
  onClose,
  onDone,
  onStale,
  onPendingChange,
}: {
  id: string
  plan: VesselPlanDetailOut
  /** Một thao tác ghi khác trên kế hoạch đang chạy: nút hủy `aria-disabled`, bấm không gửi. */
  locked: boolean
  /** "Giữ kế hoạch", Esc: đóng panel, trả focus về nút "Hủy kế hoạch". */
  onClose: () => void
} & Omit<PanelCallbacks, 'onReload'>) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const code = plan.code
  const panel = usePanelAction<CancelVars, VesselPlanDetailOut>({
    call: (body, options) => cancelVesselPlan({ path: { code }, body, ...options }),
    toast: () => t('vesselPlans.actions.cancel.done', { code }),
    props: { onDone, onStale, onPendingChange, onReload: () => reloadPlan(queryClient, code) },
    classify: (error) => planActionFailure(error, 'plan'),
    goneMessage: t('vesselPlans.actions.cancel.gone'),
  })
  const busy = panel.action.pending
  const block = panel.reason.trim() === '' ? 'reason' : null
  const blocked = locked && !busy

  function submit() {
    if (busy || blocked || block !== null) return
    panel.submit({ reason: panel.reason.trim() })
  }

  const question = cancelPlanQuestion(plan, {
    question: (planCode, count) => t('vesselPlans.actions.cancel.question', { code: planCode, count: formatInteger(count) }),
    replacement: (replacementCode) => t('vesselPlans.actions.cancel.replacementToo', { code: replacementCode }),
    openReplacement: (planCode, count, old) =>
      t('vesselPlans.actions.cancel.questionReplacement', { code: planCode, count: formatInteger(count), old }),
  })

  return (
    <PanelFrame id={id} kind="cancel" slot="plan-action-panel" heading={question} pending={busy} onClose={onClose}>
      <ReasonField
        id={reasonId}
        value={panel.reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        presets="planCancel"
        placeholder={t('vesselPlans.actions.cancel.reasonPlaceholder')}
        readOnly={busy}
        focusOnMount
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('vesselPlans.actions.cancel.submitting') : t('vesselPlans.actions.cancel.submit')}
        pending={busy}
        locked={blocked}
        block={block}
        reasonText={t('vesselPlans.actions.cancel.needReason')}
        danger
        closeLabel={t('vesselPlans.actions.cancel.keep')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}
