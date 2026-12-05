import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  checkTransferSlot,
  createTransfer,
  listTransferSlots,
  type CellContainerOut,
  type TransferCreateIn,
  type WorkOrderOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { useToast } from '@/components/ui/toast'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { SlotPickerFields } from '@/features/yard-block/slot-picker'
import { useSlotPicker } from '@/features/yard-block/slot-picker-state'
import { violationLine } from '@/features/yard-block/transfer-picker-rules'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { ErrorCode, type ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'

// Bộ chọn ô "Dời container" của D2 (FR-10, FR-11, UX-DR23, UX-DR30; story 4.3 phần B). Bề mặt: Sơ đồ
// bãi · Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: container này dời sang
// ô nào được? Mở ngay trong panel ô (cell-panel.tsx), thay phần chi tiết container; "Hủy" hoặc Esc đóng
// và panel trả focus về nút "Dời container". Không kéo-thả.
//
// Phần chọn ô (select block/bay, lưới, bàn phím, gõ mã ô, dòng tóm tắt) là lõi dùng chung
// slot-picker.tsx (story 4.7 phần C rút ra, dùng thêm ở trang "Chọn ô mới"); ở đây cắm vào:
//
// - Chọn vùng: select block (GET /api/blocks) và bay, mặc định block/bay đang mở; chọn được mọi block,
//   mọi bay.
// - Lưới: GET /api/work-orders/transfer-slots cho container ở block/bay đang chọn (không poll; tải lại
//   sau xung đột). Cao `tiers` tầng của bố cục; dựng theo row-tier, chỉ vẽ dữ liệu khớp block/bay đang
//   chọn (transfer-picker-rules.ts). Ô đạt (DESIGN.md slot-picker-cell): nền panel, viền 1,5px slate,
//   "Trống", hover nền mist. Ô không đạt: `aria-disabled` nhưng vẫn focus được, icon ban 14px và mã
//   ngắn (HC-4, "Nguồn", "Chặn"); nền mist, riêng ô có container và ô giữ chỗ giữ dáng `bay-cell-*`. Lý
//   do đầy đủ hiện thành dòng chữ dưới lưới khi ô được focus hoặc bấm, nối bằng `aria-describedby`.
// - Bàn phím: lưới ARIA một điểm dừng Tab (grid-nav.ts, chung với mặt cắt); Enter/Space chọn ô đạt, ở
//   ô không đạt chỉ hiện lý do.
// - Gõ mã ô (ô `font-mono`, "Kiểm" hoặc Enter): GET …/transfer-slots/check. 422 hay ô không đạt: lý do
//   dưới ô nhập. Ô đạt: chọn ô đó, lưới chuyển sang block/bay của nó.
// - "Tạo lệnh dời" (POST /api/work-orders/transfers qua `useAction`, Idempotency-Key): chưa chọn ô thì
//   `aria-disabled` kèm "Chọn ô đích trước.". Thành công: toast `role="status"` có mã lệnh, D2 đọc lại
//   (ô đích thành "Giữ chỗ", nút "Dời container" ghi mã lệnh), rồi bộ chọn đóng. Container bị đè (story
//   5.6 phần B): máy chủ vẫn trả 201 nhưng lệnh ở trạng thái Đang lập (`PLANNING`, chưa giữ ô đích) và
//   MIS tự dựng chuỗi lệnh đảo; toast thêm câu "Container đang bị đè: MIS đang tạo lệnh đảo cho container
//   phía trên." (`createdBuried`). Ô đích chưa được giữ (không thành "Giữ chỗ") cho tới khi chuỗi đảo được
//   áp dụng; D2 vẫn đọc lại (nút "Dời container" ghi mã lệnh) rồi bộ chọn đóng. 409: câu của máy chủ
//   trong alert (HC_VIOLATION: mỗi vi phạm một dòng), bỏ ô đang chọn, tải lại lưới mọi bay của
//   container. 422 ở `target`: câu trong alert, bỏ ô đang chọn. Mạng, 5xx: alert kèm "Thử lại" (bấm lại
//   "Tạo lệnh dời" cũng vậy) gửi lại cùng key; chọn ô khác thì lần gửi sau là yêu cầu mới. Đang gửi thì
//   không đổi ô, không "Kiểm"; kết quả "Kiểm" về muộn (sau khi đã chọn ô hay đổi bay) bị bỏ. 401: về
//   đăng nhập.
// - Lỗi của chính container (409 CONTAINER_HAS_ORDER, INVALID_TRANSITION, hay 404), dù
//   lúc mở, lúc "Kiểm" hay lúc tạo lệnh: bộ chọn đóng kiểu "gone" (panel hiện câu và làm mới D2). Lúc
//   mở thì câu hiện trong bộ chọn trước, không vẽ lưới; "Hủy"/Esc mới đóng.
//
// Client không tự tính HC: máy chủ kết luận lúc tạo lệnh.

/** Bộ chọn đóng vì: người dùng hủy, đã tạo lệnh, hay container không dời được nữa (câu của máy chủ). */
export type PickerClose = { kind: 'cancel' } | { kind: 'created' } | { kind: 'gone'; message: string }

/** 409 do chính container (đã có lệnh, không còn nằm trong bãi): bộ chọn không dùng được nữa. Container
 *  bị đè không còn là lỗi (story 5.6: máy chủ dựng chuỗi đảo), nên `CONTAINER_BURIED` không có ở đây. */
const CONTAINER_GONE: ReadonlySet<string> = new Set([
  ErrorCode.CONTAINER_HAS_ORDER,
  ErrorCode.INVALID_TRANSITION,
])

/** Lỗi do chính container (409 ở trên, hay 404: không còn lượt): đóng bộ chọn, panel hiện câu của máy
 *  chủ và D2 tải lại. Áp cho cả lúc mở (GET), lúc "Kiểm" và lúc tạo lệnh. */
function isGone(error: ApiError): boolean {
  return error.status === 404 || (error.status === 409 && CONTAINER_GONE.has(error.code))
}

interface TransferPickerProps {
  container: Pick<CellContainerOut, 'id' | 'number_display'>
  /** Ô nguồn (ô container đang nằm), ví dụ F5-31-2-1. */
  source: string
  /** Block và bay mở mặc định (của mặt cắt). */
  block: string
  bay: number
  onClose: (result: PickerClose) => void
}

export function TransferPicker({ container, source, block, bay, onClose }: TransferPickerProps) {
  const { t } = useTranslation()
  const toast = useToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const id = useId()
  const headingId = `${id}-tieu-de`
  const needId = `${id}-can-o`
  const submitRef = useRef<HTMLButtonElement>(null)
  const goneRef = useRef<HTMLParagraphElement>(null)

  const [errorLines, setErrorLines] = useState<string[] | null>(null)
  const [finishing, setFinishing] = useState(false)

  const create = useAction<TransferCreateIn, WorkOrderOut>((body, options) => createTransfer({ body, ...options }), {
    onSuccess: (order, vars) => void finish(order, vars.target),
    onError: failed,
  })
  const busy = create.pending || finishing

  const picker = useSlotPicker({
    initial: { block, bay },
    slotsKey: (view) => yardBlockKeys.transferSlots(container.id, view.block, view.bay),
    loadSlots: (view, signal) =>
      unwrap(listTransferSlots({ query: { container_id: container.id, block: view.block, bay: view.bay }, signal })),
    checkSlot: (slot) => unwrap(checkTransferSlot({ query: { container_id: container.id, slot } })),
    busy,
    isGone,
    onGone: (message) => onClose({ kind: 'gone', message }),
    onPicked: clearAttempt,
  })
  const { target, loadError, blockRef } = picker
  const goneMessage = loadError && isGone(loadError) ? loadError.message : null

  // Container không dời được nữa: select block vừa nhận focus đã biến mất, focus sang câu báo (Esc
  // vẫn đóng bộ chọn).
  useEffect(() => {
    if (goneMessage) goneRef.current?.focus()
  }, [goneMessage])

  useEffect(() => {
    blockRef.current?.focus()
  }, [blockRef])

  async function finish(order: WorkOrderOut, slot: string) {
    setFinishing(true)
    // Lệnh còn Đang lập: container bị đè, lệnh chờ chuỗi đảo mà máy chủ đang dựng.
    toast(
      t(order.status === 'PLANNING' ? 'yardBlock.transfer.createdBuried' : 'yardBlock.transfer.created', {
        code: order.code,
        number: order.container.number_display,
        slot: order.target?.code ?? slot,
      }),
    )
    // Chờ D2 đọc lại để ô đích hiện "Giữ chỗ" và nút "Dời container" ghi mã lệnh khi focus quay về.
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks }),
    ])
    onClose({ kind: 'created' })
  }

  function failed(error: ApiError) {
    if (error.status === 401) {
      void navigate(loginTarget(router.state.location))
      return
    }
    if (isRetryable(error)) {
      setErrorLines([error.message])
      return
    }
    if (isGone(error)) {
      onClose({ kind: 'gone', message: error.message })
      return
    }
    if (error.status === 422 && error.fields.target) {
      // Ô đích máy chủ không nhận: câu trong alert của bộ chọn, bỏ ô đang chọn.
      setErrorLines(error.fields.target)
      picker.setTarget(null)
      return
    }
    if (error.status === 409) {
      setErrorLines(
        error.code === ErrorCode.HC_VIOLATION && error.hcViolations.length > 0
          ? error.hcViolations.map(violationLine)
          : [error.message],
      )
      // Ô vừa bị giữ, vi phạm HC, phụ thuộc lệnh tạm dừng: bỏ ô đang chọn, đánh giá lại mọi bay của
      // container này (ô đích có thể ở bay khác bay đang xem).
      picker.setTarget(null)
      void queryClient.invalidateQueries({ queryKey: yardBlockKeys.transferSlotsOf(container.id) })
      return
    }
    setErrorLines([...Object.values(error.fields).flat(), error.message].filter((line, index, all) => all.indexOf(line) === index))
  }

  /** Người dùng đổi lựa chọn sau lỗi: alert cũ và "Thử lại" (gửi ô cũ) không còn đúng. */
  function clearAttempt() {
    setErrorLines(null)
    if (create.retryable) create.reset()
  }

  function submit() {
    if (busy || target === null) return
    // Lần "Kiểm" còn chờ không được đổi ô đích trong lúc gửi.
    picker.dropPendingCheck()
    setErrorLines(null)
    // Vừa lỗi mạng hoặc 5xx và chưa đổi ô: gửi lại cùng key, như "Thử lại".
    if (create.retryable) {
      create.retry()
      return
    }
    picker.setTypedError(null)
    create.run({ container_id: container.id, target })
  }

  function retry() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút "Tạo lệnh dời" (đang ghi "Đang tạo lệnh…").
    submitRef.current?.focus()
    setErrorLines(null)
    create.retry()
  }

  /** "Hủy", Esc. Container đã không dời được (lúc mở máy chủ trả lỗi của container): đóng như "gone"
   *  để panel giữ câu báo và D2 tải lại. */
  function cancel() {
    if (busy) return
    onClose(goneMessage ? { kind: 'gone', message: goneMessage } : { kind: 'cancel' })
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape' || busy) return
    event.preventDefault()
    cancel()
  }

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      onKeyDown={onKeyDown}
      data-slot="transfer-picker"
      className="flex min-w-0 flex-col gap-4 border-t border-line pt-4"
    >
      <div className="flex flex-col gap-1">
        <h3 id={headingId} className="body font-semibold text-ink">
          {t('yardBlock.transfer.heading')}
        </h3>
        <p className="body-sm text-pretty text-slate">
          {t('yardBlock.transfer.intro', { number: container.number_display, slot: source })}
        </p>
      </div>

      {goneMessage ? (
        <p
          ref={goneRef}
          role="alert"
          tabIndex={-1}
          data-slot="transfer-gone"
          className="body-sm flex items-start gap-2 font-medium text-destructive"
        >
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 break-words">{goneMessage}</span>
        </p>
      ) : (
        <>
          <SlotPickerFields
            picker={picker}
            words={{
              target: (slot) => t('yardBlock.transfer.target', { slot }),
              noTarget: t('yardBlock.transfer.noTarget'),
              loadError: t('yardBlock.transfer.loadError'),
            }}
          />

          {errorLines && (
            <div role="alert" data-slot="transfer-error" className="flex flex-col items-start gap-2">
              {errorLines.map((line, index) => (
                <p key={index} className="body-sm flex items-start gap-2 font-medium text-destructive">
                  <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  <span className="min-w-0 break-words">{line}</span>
                </p>
              ))}
              {create.retryable && (
                <Button type="button" variant="secondary" onClick={retry}>
                  {t('yardBlock.transfer.retry')}
                </Button>
              )}
            </div>
          )}
        </>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="transfer-actions">
        {!goneMessage && (
          <Button
            ref={submitRef}
            type="button"
            pending={busy}
            aria-disabled={target === null || undefined}
            aria-describedby={target === null ? needId : undefined}
            onClick={submit}
          >
            {busy ? t('yardBlock.transfer.submitting') : t('yardBlock.transfer.submit')}
          </Button>
        )}
        <Button
          type="button"
          variant="secondary"
          aria-disabled={busy || undefined}
          onClick={cancel}
        >
          {t('yardBlock.transfer.cancel')}
        </Button>
        {!goneMessage && target === null && (
          <span id={needId} data-slot="transfer-need-target" className="body-sm text-slate">
            {t('yardBlock.transfer.needTarget')}
          </span>
        )}
      </div>
    </div>
  )
}
