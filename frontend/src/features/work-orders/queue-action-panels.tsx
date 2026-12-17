import { useQuery, useQueryClient } from '@tanstack/react-query'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

import {
  cancelWorkOrder,
  checkTargetSlot,
  listEquipment,
  listTargetSlots,
  reassignWorkOrder,
  resumeWorkOrder,
  retargetWorkOrder,
  type WorkOrderOut,
  type WorkOrderQueueItemOut,
} from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { RadioGroup } from '@/components/ui/radio-group'
import { ReasonField } from '@/components/ui/reason-field'
import { equipmentKeys } from '@/features/equipment/queries'
import { isOrderGone, pickerStart } from '@/features/retarget/retarget'
import { FailureAlert, PanelActions, PanelFrame } from '@/features/work-orders/action-panel'
import { usePanelAction, type PanelCallbacks } from '@/features/work-orders/action-panel-state'
import {
  actionToast,
  cancelQuestion,
  reassignRestarts,
  rtgChoices,
  saveBlock,
  type QueueActionKind,
  type ToastWords,
} from '@/features/work-orders/queue-actions'
import { SlotPickerFields } from '@/features/yard-block/slot-picker'
import { useSlotPicker, type SlotPicker } from '@/features/yard-block/slot-picker-state'
import type { PickerView } from '@/features/yard-block/transfer-picker-rules'
import { unwrap } from '@/lib/api'

// Các khối điều chỉnh lệnh mở ngay dưới một hàng của D5 · Hàng đợi (hàng mở rộng của data-table; FR-12c,
// UX-DR30, UX-DR34; story 4.8 phần B), theo mẫu khối đổi trạng thái thiết bị của D11
// (equipment-status-panel.tsx): không dialog, mỗi lúc một khối (màn giữ khối đang mở).
//
// - "Sửa ô đích": bộ chọn ô dùng chung (yard-block/slot-picker.tsx) đọc GET …/{id}/target-slots và
//   …/target-slots/check của lệnh, mở sẵn ở bay của ô đích (không có thì ô nguồn); ô lý do bắt buộc;
//   "Lưu ô đích" gửi POST …/{id}/retarget `{target, version, reason}`.
// - "Chuyển RTG": nhóm radio các RTG đang hoạt động (GET /api/equipment, bỏ RTG hiện tại), mỗi lựa chọn
//   "RTG-09 · F5, F6"; ô lý do; gửi POST …/{id}/reassign `{rtg_id, version, reason}`. Không có RTG nào
//   khác đang hoạt động: một câu, không có nút lưu. Lệnh đã bắt đầu (`reassign` RESTART): dải nhắc hỏi lái
//   RTG cũ container còn trên xe hay đang treo trên cẩu, vì MIS không biết.
// - "Tiếp tục lệnh" (retro Epic 6 B4; chỉ ở lệnh tạm dừng vì sự cố "Khác"): câu sự cố của lệnh, ô lý do bắt buộc;
//   gửi POST …/{id}/resume `{version, reason}`. Còn lý do tạm dừng khác thì toast nói lệnh vẫn tạm dừng.
// - "Hủy lệnh": câu xác nhận nêu lệnh, container và ô container giữ nguyên; ô lý do; [Hủy lệnh] (nút
//   ngoại lệ, viền đỏ) [Giữ lệnh]; gửi POST …/{id}/cancel `{version, reason}`.
//
// Chung (khung, alert lỗi, hàng nút ở action-panel.tsx; trạng thái gửi ở action-panel-state.ts, dùng chung
// với D3 · Kế hoạch tàu): mở khối thì focus vào control đầu. Esc, "Đóng" hay "Giữ lệnh" đóng khối (màn trả focus về nút đã
// mở); đang gửi thì không đóng được. Gửi qua `useAction` (Idempotency-Key); đang gửi thì nút `pending`
// (`aria-busy`) và màn khóa các nút của mọi hàng. `version` lấy từ hàng đang hiện lúc bấm, nên sau "Tải
// lại" lần gửi sau mang `version` mới. Thành công: `onDone` với câu toast (màn đóng khối, hiện toast, đọc
// lại hàng đợi). Lỗi hiện trong khối (`role="alert"`), khối giữ mở và giữ lý do: xem `actionFailure`
// (queue-actions.ts).

type Item = WorkOrderQueueItemOut

export interface QueueActionPanelProps extends PanelCallbacks {
  /** id của khối, cho `aria-controls` của nút đã mở nó. */
  id: string
  kind: QueueActionKind
  /** Hàng đang hiện (đổi theo mỗi lần áp danh sách). */
  row: Item
  /** Esc, "Đóng", "Giữ lệnh": đóng khối, trả focus về nút đã mở. */
  onClose: () => void
}

export function QueueActionPanel(props: QueueActionPanelProps) {
  switch (props.kind) {
    case 'resume':
      return <ResumePanel {...props} />
    case 'retarget':
      return <RetargetPanel {...props} />
    case 'reassign':
      return <ReassignPanel {...props} />
    case 'cancel':
      return <CancelPanel {...props} />
  }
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

  const panel = usePanelAction<RetargetVars, WorkOrderOut>({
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
        presets="orderRetarget"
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

  const panel = usePanelAction<ReassignVars, WorkOrderOut>({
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
          {reassignRestarts(row) && (
            <Banner
              variant="warning"
              data-slot="reassign-restart"
              title={t('queue.actions.reassignPanel.restartTitle', { rtg: row.rtg_code })}
            >
              {t('queue.actions.reassignPanel.restart')}
            </Banner>
          )}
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
            presets="orderReassign"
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
// Tiếp tục lệnh
// ---------------------------------------------------------------------------------------

interface VersionedReason {
  version: number
  reason: string
}

function ResumePanel(props: QueueActionPanelProps) {
  const { row, id, onClose } = props
  const { t } = useTranslation()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)

  const panel = usePanelAction<VersionedReason, WorkOrderOut>({
    call: (body, options) => resumeWorkOrder({ path: { order_id: row.id }, body, ...options }),
    toast: (result) => actionToast('resume', result, row.code, toastWords(t)),
    props,
  })
  const busy = panel.action.pending
  const block = saveBlock('resume', null, panel.reason)

  function submit() {
    if (busy || block !== null) return
    panel.submit({ version: row.version, reason: panel.reason.trim() })
  }

  return (
    <PanelFrame
      id={id}
      kind="resume"
      heading={t('queue.actions.resumePanel.heading', { code: row.code })}
      pending={busy}
      onClose={onClose}
    >
      <p className="body-sm -mt-2 text-pretty text-slate">{t('queue.actions.resumePanel.intro')}</p>
      <ReasonField
        id={reasonId}
        value={panel.reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        presets="orderResume"
        placeholder={t('queue.actions.resumePanel.reasonPlaceholder')}
        readOnly={busy}
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('queue.actions.resumePanel.submitting') : t('queue.actions.resumePanel.submit')}
        pending={busy}
        block={block}
        closeLabel={t('queue.actions.close')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}

// ---------------------------------------------------------------------------------------
// Hủy lệnh
// ---------------------------------------------------------------------------------------

function CancelPanel(props: QueueActionPanelProps) {
  const { row, id, onClose } = props
  const { t } = useTranslation()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)

  const panel = usePanelAction<VersionedReason, WorkOrderOut>({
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
        presets="orderCancel"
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
    resume: (code: string, stillSuspended: boolean) =>
      t(stillSuspended ? 'queue.actions.resumePanel.doneStillSuspended' : 'queue.actions.resumePanel.done', { code }),
    retarget: (code: string, slot: string) => t('queue.actions.retargetPanel.done', { code, slot }),
    reassign: (code: string, rtg: string) => t('queue.actions.reassignPanel.done', { code, rtg }),
    cancel: (code: string) => t('queue.actions.cancelPanel.done', { code }),
  }
}
