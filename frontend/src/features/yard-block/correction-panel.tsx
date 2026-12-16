import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  correctInventory,
  type CorrectionKind,
  type InventoryCorrectionIn,
  type InventoryCorrectionOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { RadioGroup } from '@/components/ui/radio-group'
import { ReasonField, ReasonMissingNote, type ReasonPresets } from '@/components/ui/reason-field'
import { useToast } from '@/components/ui/toast'
import {
  correctionBlock,
  correctionBody,
  correctionFailure,
  correctionKinds,
  correctionToast,
  hcLines,
  kindLock,
  splitErrors,
  type CorrectionCell,
  type CorrectionField,
  type CorrectionInput,
} from '@/features/yard-block/correction-rules'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { useAction } from '@/lib/actions'
import type { ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Khối "Sửa tồn bãi" của panel ô D2 (FR-15, UX-DR53, UX-DR16, UX-DR30; story 4.9 phần B). Bề mặt: Sơ đồ
// bãi · Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: thực tế container nằm ở
// đâu? Mở ngay trong panel (cell-panel.tsx), thay phần chi tiết như bộ chọn ô của "Dời container"; "Hủy"
// hoặc Esc (trừ khi đang gửi) đóng và panel trả focus về nút "Sửa tồn bãi".
//
// - Ô có container: nhóm radio "Kiểu sửa": "Dời sang ô khác" (ô nhập mã ô mới `font-mono`; máy chủ kiểm ô
//   lúc lưu, không có lưới chọn ô) và "Gỡ khỏi bãi" (dòng hậu quả; container còn lệnh thì lựa chọn này
//   `aria-disabled` kèm "Container còn lệnh {mã}. Hủy lệnh trước.").
// - Ô trống, ô giữ chỗ: chỉ "Ghi nhận container ở ô này" (ô nhập số container); ô giữ chỗ thêm dòng "Lệnh
//   {mã} đang giữ ô này sẽ tạm dừng…". Luôn có dòng báo lệnh đưa container vào bãi sẽ bị hủy.
// - Ô lý do bắt buộc (`ReasonField`); nút lưu `aria-disabled` kèm câu khi chưa nhập ô mới / số container hay
//   chưa có lý do ("Cần lý do để lưu"). Nút ghi theo kiểu ("Dời container", "Ghi nhận", "Gỡ khỏi bãi"),
//   đang gửi thì "Đang lưu…", `aria-busy`, giữ cỡ.
// - Gửi POST /api/inventory-corrections qua `useAction` (Idempotency-Key). Thành công: toast `role="status"`
//   ("Đã sửa tồn bãi: …", kèm lệnh vừa tạm dừng / chạy tiếp), khối đóng, D2 đọc lại. 422: câu dưới đúng
//   trường (ô mới, số container, lý do), trường không có trên khối thì vào alert. 409 HC_VIOLATION: mỗi vi
//   phạm một dòng; 409 INVALID_TRANSITION và lỗi khác: câu của máy chủ; khối giữ mở. 409 STALE_VERSION:
//   khối đóng kiểu "gone" (panel hiện câu, D2 đọc lại). Mạng, 5xx: "Thử lại" (bấm lại nút lưu cũng vậy)
//   gửi lại cùng key; sửa dữ liệu thì lần gửi sau là yêu cầu mới. 401: về đăng nhập.
//
// Luật (kiểu theo ô, body, toast, nhánh lỗi) ở correction-rules.ts. Client không tự tính HC.

/** Bộ lý do có sẵn theo loại đính chính. */
const REASON_PRESETS = {
  MOVE: 'correctionMove',
  PLACE: 'correctionPlace',
  REMOVE: 'correctionRemove',
} as const satisfies Record<CorrectionKind, ReasonPresets>

/** Khối đóng vì: người dùng hủy, đã lưu, hay vị trí đã đổi (câu của máy chủ, D2 đọc lại). */
export type CorrectionClose = { kind: 'cancel' } | { kind: 'done' } | { kind: 'gone'; message: string }

const EMPTY_INPUT: CorrectionInput = { slot: '', number: '', reason: '' }

export function CorrectionPanel({ cell, onClose }: { cell: CorrectionCell; onClose: (result: CorrectionClose) => void }) {
  const { t } = useTranslation()
  const toast = useToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const id = useId()
  const headingId = `${id}-tieu-de`
  const noteId = `${id}-can`
  const effectId = `${id}-hau-qua`
  const rootRef = useRef<HTMLDivElement>(null)
  const submitRef = useRef<HTMLButtonElement>(null)

  const kinds = correctionKinds(cell)
  const [kind, setKind] = useState<CorrectionKind>(kinds[0] ?? 'PLACE')
  const [input, setInput] = useState<CorrectionInput>(EMPTY_INPUT)
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<CorrectionField, string>>>({})
  const [alertLines, setAlertLines] = useState<string[] | null>(null)

  const action = useAction<InventoryCorrectionIn, InventoryCorrectionOut>(
    (body, options) => correctInventory({ body, ...options }),
    { onSuccess: done, onError: failed },
  )
  const busy = action.pending
  const block = correctionBlock(kind, cell, input)

  // Mở khối: focus control đầu (radio đang chọn, hay ô số container).
  useEffect(() => {
    rootRef.current?.querySelector<HTMLElement>('input:checked, input:not([type="radio"])')?.focus()
  }, [])

  function done(result: InventoryCorrectionOut, sent: InventoryCorrectionIn) {
    toast(
      correctionToast(result, sent, {
        MOVE: (number, slot) => t('yardBlock.correction.done.MOVE', { number, slot }),
        PLACE: (number, slot) => t('yardBlock.correction.done.PLACE', { number, slot }),
        REMOVE: (number) => t('yardBlock.correction.done.REMOVE', { number }),
        cancelled: (codes) => t('yardBlock.correction.cancelled', { codes }),
        suspended: (codes) => t('yardBlock.correction.suspended', { codes }),
        resumed: (codes) => t('yardBlock.correction.resumed', { codes }),
      }),
    )
    // Đóng trước, rồi D2 đọc lại: ô thường đổi container ngay sau đó (phần chi tiết gắn lại), panel đưa
    // focus về nút "Sửa tồn bãi" của phần mới.
    onClose({ kind: 'done' })
    void queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays })
    void queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks })
  }

  function failed(error: ApiError) {
    switch (correctionFailure(error)) {
      case 'signIn':
        void navigate(loginTarget(router.state.location))
        return
      case 'retry':
        setAlertLines([error.message])
        return
      case 'fields': {
        const split = splitErrors(kind, error)
        setFieldErrors(split.fields)
        setAlertLines(split.alert.length > 0 ? split.alert : null)
        return
      }
      case 'hc':
        setAlertLines(hcLines(error))
        return
      case 'stale':
        onClose({ kind: 'gone', message: error.message })
        return
      case 'other':
        setAlertLines([error.message])
        // Container vừa có lệnh, lệnh vừa bắt đầu…: D2 đọc lại để lựa chọn bị khóa đúng với máy chủ.
        if (error.status === 409) void queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays })
        return
    }
  }

  /** Người dùng đổi dữ liệu sau lỗi: alert cũ và "Thử lại" không còn đúng; lần gửi sau là yêu cầu mới. */
  function clearAttempt() {
    setAlertLines(null)
    if (action.retryable) action.reset()
  }

  function change(field: keyof CorrectionInput, value: string) {
    if (busy) return
    setInput((current) => ({ ...current, [field]: value }))
    const errorKey: CorrectionField = field === 'number' ? 'container_number' : field
    setFieldErrors((current) => ({ ...current, [errorKey]: undefined }))
    clearAttempt()
  }

  function choose(next: CorrectionKind) {
    if (busy || next === kind) return
    setKind(next)
    setFieldErrors({})
    clearAttempt()
  }

  function submit() {
    if (busy || block !== null) return
    setAlertLines(null)
    // Vừa lỗi mạng hoặc 5xx và chưa đổi dữ liệu: gửi lại cùng key, như "Thử lại".
    if (action.retryable) {
      action.retry()
      return
    }
    setFieldErrors({})
    action.run(correctionBody(kind, cell, input))
  }

  function retry() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút lưu (đang ghi "Đang lưu…").
    submitRef.current?.focus()
    setAlertLines(null)
    action.retry()
  }

  function cancel() {
    if (!busy) onClose({ kind: 'cancel' })
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape' || busy) return
    event.preventDefault()
    cancel()
  }

  const number = cell.container?.number_display ?? ''
  const lock = kindLock('REMOVE', cell)
  const needText =
    block === 'locked' && lock !== null
      ? t('yardBlock.correction.hasOrder', { code: lock })
      : block === 'slot'
        ? t('yardBlock.correction.needSlot')
        : block === 'number'
          ? t('yardBlock.correction.needNumber')
          : null
  const describedBy = [block !== null ? noteId : undefined, kind === 'REMOVE' ? effectId : undefined].filter(Boolean).join(' ')

  return (
    <div
      ref={rootRef}
      role="group"
      aria-labelledby={headingId}
      onKeyDown={onKeyDown}
      data-slot="correction-panel"
      data-kind={kind}
      className="flex min-w-0 flex-col gap-4 border-t border-line pt-4"
    >
      <div className="flex flex-col gap-1">
        <h3 id={headingId} className="body font-semibold text-ink">
          {t('yardBlock.correction.heading')}
        </h3>
        <p className="body-sm text-pretty text-slate">
          {cell.state === 'occupied'
            ? t('yardBlock.correction.introContainer', { number })
            : t('yardBlock.correction.introSlot', { slot: cell.code })}
        </p>
      </div>

      {kinds.length > 1 ? (
        <RadioGroup<CorrectionKind>
          name={`${id}-kieu`}
          legend={t('yardBlock.correction.legend')}
          options={kinds.map((value) => {
            const code = kindLock(value, cell)
            return {
              value,
              label: t(`yardBlock.correction.kinds.${value}`),
              unavailable: code === null ? undefined : t('yardBlock.correction.hasOrder', { code }),
            }
          })}
          value={kind}
          onChange={choose}
        />
      ) : (
        <p className="body font-medium text-ink" data-slot="correction-kind">
          {t(`yardBlock.correction.kinds.${kind}`)}
        </p>
      )}

      {kind === 'MOVE' && (
        <InputField
          label={t('yardBlock.correction.slot')}
          required
          autoComplete="off"
          spellCheck={false}
          value={input.slot}
          onChange={(event) => change('slot', event.target.value)}
          readOnly={busy}
          placeholder={t('yardBlock.correction.slotPlaceholder')}
          error={fieldErrors.slot}
          inputClassName="font-mono"
        />
      )}
      {kind === 'PLACE' && (
        <>
          <InputField
            label={t('yardBlock.correction.number')}
            required
            autoComplete="off"
            spellCheck={false}
            value={input.number}
            onChange={(event) => change('number', event.target.value)}
            readOnly={busy}
            placeholder={t('yardBlock.correction.numberPlaceholder')}
            error={fieldErrors.container_number}
            inputClassName="font-mono"
          />
          <p className="body-sm text-pretty text-ink" data-slot="correction-entry">
            {t('yardBlock.correction.placeEffect')}
          </p>
          {cell.state === 'reserved' && cell.holderOrderCode !== null && (
            <p className="body-sm text-pretty text-ink" data-slot="correction-holder">
              {t('yardBlock.correction.holder', { code: cell.holderOrderCode })}
            </p>
          )}
        </>
      )}
      {kind === 'REMOVE' && (
        <p id={effectId} className="body-sm text-pretty text-ink" data-slot="correction-effect">
          {t('yardBlock.correction.removeEffect', { number })}
        </p>
      )}

      <ReasonField
        value={input.reason}
        onChange={(value) => change('reason', value)}
        error={fieldErrors.reason}
        presets={REASON_PRESETS[kind]}
        placeholder={t('yardBlock.correction.reasonPlaceholder')}
        readOnly={busy}
      />

      {alertLines && (
        <div role="alert" data-slot="correction-error" className="flex flex-col items-start gap-2">
          {alertLines.map((line, index) => (
            <p key={index} className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">{line}</span>
            </p>
          ))}
          {action.retryable && (
            <Button type="button" variant="secondary" onClick={retry}>
              {t('yardBlock.correction.retry')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="correction-actions">
        <Button
          ref={submitRef}
          type="button"
          variant={kind === 'REMOVE' ? 'exception' : 'primary'}
          pending={busy}
          aria-disabled={block !== null || undefined}
          aria-describedby={describedBy || undefined}
          onClick={submit}
        >
          {/* Hai chữ chồng lên nhau trong một ô lưới: nút giữ cỡ khi đổi sang "Đang lưu…"; chữ ẩn
              (visibility) không vào tên đọc. */}
          <span className="grid">
            <span className={cn('col-start-1 row-start-1', busy && 'invisible')}>
              {t(`yardBlock.correction.submit.${kind}`)}
            </span>
            <span className={cn('col-start-1 row-start-1', !busy && 'invisible')}>
              {t('yardBlock.correction.submitting')}
            </span>
          </span>
        </Button>
        <Button type="button" variant="secondary" aria-disabled={busy || undefined} onClick={cancel}>
          {t('yardBlock.correction.cancel')}
        </Button>
        {block === 'reason' ? (
          <ReasonMissingNote id={noteId} />
        ) : (
          needText !== null && (
            <span id={noteId} data-slot="correction-need" className="body-sm text-pretty text-slate">
              {needText}
            </span>
          )
        )}
      </div>
    </div>
  )
}
