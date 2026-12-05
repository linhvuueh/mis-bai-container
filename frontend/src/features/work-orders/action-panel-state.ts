import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect, useState, type RefObject } from 'react'

import { actionFailure, errorLines, type ActionFailure } from '@/features/work-orders/queue-actions'
import { violationLine } from '@/features/yard-block/transfer-picker-rules'
import { useAction, type ActionCall } from '@/lib/actions'
import type { ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'

// Trạng thái gửi dùng chung của các khối điều chỉnh mở trong luồng (không dialog): ba khối dưới hàng của
// D5 · Hàng đợi (queue-action-panels.tsx, story 4.8 phần B) và các thao tác của D3 · Kế hoạch tàu
// (vessel-plans/plan-actions.tsx, story 6.3 phần B). Phần giao diện chung (khung khối, alert lỗi, hàng
// nút) ở action-panel.tsx; tách file để Fast Refresh chỉ thấy component ở đó.
//
// Gửi qua `useAction` (Idempotency-Key). Lý do và lỗi giữ trong hook; khối giữ mở và giữ lý do khi lỗi.
// Cách xử lý từng lỗi theo `classify` (mặc định `actionFailure` của D5).

/** Lỗi đang hiện trong alert của khối, kèm "Tải lại" (sau `STALE_VERSION`, hay 409 mà nơi dùng coi là dữ
 *  liệu đã khác). */
export interface Failure {
  lines: string[]
  stale?: true
}

/** Phần nơi dùng (màn) cắm vào khối. */
export interface PanelCallbacks {
  /** Máy chủ đã trả lời thành công; `toast` là câu toast. */
  onDone: (toast: string) => void
  /** Bắt đầu hoặc thôi chờ máy chủ. Phải giữ nguyên tham chiếu giữa các lần render. */
  onPendingChange: (pending: boolean) => void
  /** "Tải lại": đọc lại dữ liệu của màn và áp ngay; false khi đọc lỗi. */
  onReload: () => Promise<boolean>
  /** Máy chủ báo dữ liệu đã khác (409 khác, 404): đọc lại (không ép áp). */
  onStale: () => void
}

export interface PanelActionOptions<Vars, Result> {
  call: ActionCall<Vars, Result>
  /** Câu toast từ kết quả máy chủ trả và dữ liệu đã gửi. */
  toast: (result: Result, vars: Vars) => string
  props: PanelCallbacks
  /** Cách xử lý một lỗi; mặc định `actionFailure` (D5). */
  classify?: (error: ApiError) => ActionFailure
  /** Câu thay cho câu chung của máy chủ khi 404 (vd. "Dòng này không còn trong kế hoạch."). */
  goneMessage?: string
  /** 409 về ô (`SLOT_TAKEN`, `HC_VIOLATION`, `ORDER_BLOCKED`) và 422 tại `target`: bỏ ô đã chọn; `reread`:
   *  đọc lại ô. Chỉ khối có bộ chọn ô. */
  onSlotError?: (reread: boolean) => void
  /** Đã "Tải lại" xong (đọc được). */
  onReloaded?: () => void
  /** Lỗi `other` 409/422 (vd. RTG vừa chuyển bảo trì): đọc lại dữ liệu riêng của khối. */
  onOther?: () => void
}

export function usePanelAction<Vars, Result>({
  call,
  toast,
  props,
  classify = actionFailure,
  goneMessage,
  onSlotError,
  onReloaded,
  onOther,
}: PanelActionOptions<Vars, Result>) {
  const navigate = useNavigate()
  const router = useRouter()
  const { onDone, onPendingChange, onReload, onStale } = props
  const [reason, setReason] = useState('')
  const [reasonError, setReasonError] = useState<string | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [reloading, setReloading] = useState(false)

  const action = useAction<Vars, Result>(call, {
    onSuccess: (result, vars) => onDone(toast(result, vars)),
    onError: failed,
  })

  function failed(error: ApiError) {
    switch (classify(error)) {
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
        setFailure({ lines: error.status === 404 && goneMessage ? [goneMessage] : errorLines(error) })
        // Dữ liệu đã khác (đã bắt đầu, đã xong, đã hủy…): đọc lại để nút và hàng đúng với máy chủ.
        if (error.status === 409 || error.status === 404) onStale()
        if (error.status === 409 || error.status === 422) onOther?.()
        return
    }
  }

  // Báo màn: đang chờ máy chủ. Khối gỡ đi thì thôi chờ.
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

export type PanelAction = ReturnType<typeof usePanelAction>
