import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX, TriangleAlert } from 'lucide-react'
import { useEffect, useId, useRef, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { setEquipmentStatus, type EquipmentOut, type EquipmentStatus } from '@/client'
import { Button } from '@/components/ui/button'
import { equipmentKeys } from '@/features/equipment/queries'
import { isRetryable, useAction, type ActionCall } from '@/lib/actions'
import { loginTarget } from '@/lib/session'

// Khối xác nhận đổi trạng thái một thiết bị trên D10 (FR-03, UX-DR61), theo mẫu khối khóa tài
// khoản (src/features/accounts/account-action-panel.tsx): mở ngay dưới hàng (hàng mở rộng của
// data-table), không dialog, không ô lý do (quyết định 23/11/2026). Nêu thiết bị và trạng thái
// đích; với RTG chuyển bảo trì thì báo trước "Lệnh chưa làm của RTG này sẽ trả về hàng đợi."
// ngay trên nút xác nhận (phản ứng đó do Epic 4 gắn vào điểm vào ở máy chủ). Một nút chính ghi
// đúng thao tác, nút phụ "Giữ nguyên"; mở khối thì focus vào "Giữ nguyên" (lỡ bấm Enter cũng
// không đổi gì). Esc hoặc "Giữ nguyên" đóng khối (màn trả focus về nút đã mở nó); đang gửi thì
// không đóng được.
//
// Gửi POST /api/equipment/{code}/status qua bộ gửi hành động (src/lib/actions.ts: mỗi lần bấm
// một Idempotency-Key). Lỗi:
// - 409 (đang ở đúng trạng thái đó, người khác vừa đổi) và lỗi khác máy chủ đã trả lời: nguyên
//   câu của máy chủ trong khối; khối vẫn mở.
// - Mạng, 5xx (kể cả quá giờ chờ): câu kèm "Thử lại" (gửi lại cùng key); bấm nút chính lúc này
//   cũng là thử lại.
// - 409 hoặc lỗi gửi lại được: máy chủ có thể đã khác (hoặc đã đổi xong mà mất phản hồi), nên
//   nạp lại danh sách ngầm.
// - 401: về trang đăng nhập.
// Thành công (máy chủ đã trả lời): màn cập nhật hàng, hiện toast, đóng khối (`onDone`). Trạng
// thái chờ báo lên màn (`onPendingChange`) để màn khóa các nút của mọi hàng trong lúc gửi.

const TEXT_KEYS = {
  MAINTENANCE: {
    question: 'equipment.statusActions.MAINTENANCE.question',
    submit: 'equipment.statusActions.MAINTENANCE.submit',
    submitting: 'equipment.statusActions.MAINTENANCE.submitting',
  },
  ACTIVE: {
    question: 'equipment.statusActions.ACTIVE.question',
    submit: 'equipment.statusActions.ACTIVE.submit',
    submitting: 'equipment.statusActions.ACTIVE.submitting',
  },
} as const satisfies Record<EquipmentStatus, Record<string, string>>

interface EquipmentStatusPanelProps {
  equipment: EquipmentOut
  /** Trạng thái sẽ chuyển sang. */
  target: EquipmentStatus
  /** id của khối, cho `aria-controls` của nút đã mở nó. */
  id: string
  /** "Giữ nguyên" hoặc Esc: đóng khối, trả focus về nút đã mở. */
  onCancel: () => void
  /** Máy chủ đã trả lời thành công. */
  onDone: (result: EquipmentOut) => void
  /** Bắt đầu hoặc thôi chờ máy chủ. */
  onPendingChange: (pending: boolean) => void
}

export function EquipmentStatusPanel({
  equipment,
  target,
  id,
  onCancel,
  onDone,
  onPendingChange,
}: EquipmentStatusPanelProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const questionId = useId()
  const noteId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const keepRef = useRef<HTMLButtonElement>(null)

  const call: ActionCall<EquipmentStatus, EquipmentOut> = (status, options) =>
    setEquipmentStatus({ path: { code: equipment.code }, body: { status }, ...options })

  const action = useAction(call, {
    onSuccess: (result) => onDone(result),
    onError: (error) => {
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      // 409: máy chủ đã khác; mạng, 5xx: có thể đã đổi xong mà mất phản hồi. Nạp lại danh sách
      // ngầm (khối vẫn mở) để hàng đúng với máy chủ.
      if (error.status === 409 || isRetryable(error)) void queryClient.invalidateQueries({ queryKey: equipmentKeys.list })
    },
  })

  const error = action.error && action.error.status !== 401 ? action.error : null
  const text = TEXT_KEYS[target]
  const warnQueue = equipment.type === 'RTG' && target === 'MAINTENANCE'

  // Mở khối: focus vào "Giữ nguyên".
  useEffect(() => {
    keepRef.current?.focus()
  }, [])

  // Báo màn: đang chờ máy chủ thì các nút của mọi hàng bị khóa. Khối gỡ đi thì thôi chờ.
  useEffect(() => {
    onPendingChange(action.pending)
  }, [action.pending, onPendingChange])
  useEffect(() => () => onPendingChange(false), [onPendingChange])

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.pending) return
    // Vừa lỗi mạng hoặc 5xx: gửi lại cùng key, như "Thử lại" (lần trước có thể đã đổi xong;
    // key mới thì gặp 409 "đang bảo trì").
    if (action.retryable) {
      action.retry()
      return
    }
    action.run(target)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLFormElement>) {
    if (event.key !== 'Escape' || action.pending) return
    event.preventDefault()
    onCancel()
  }

  function retry() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút chính (đang ghi tên thao tác).
    submitRef.current?.focus()
    action.retry()
  }

  return (
    <form
      id={id}
      noValidate
      aria-labelledby={questionId}
      onSubmit={handleSubmit}
      onKeyDown={handleKeyDown}
      data-slot="equipment-status-panel"
      data-target={target}
      className="flex max-w-2xl flex-col gap-4 rounded-xl border border-line bg-panel p-4"
    >
      <p id={questionId} className="body text-pretty text-ink">
        {t(text.question, { code: equipment.code })}
      </p>

      {error && (
        <div role="alert" className="flex flex-col items-start gap-3">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">{error.message}</span>
          </p>
          {action.retryable && (
            <Button type="button" variant="secondary" className="min-w-32" onClick={retry}>
              {t('equipment.statusActions.retry')}
            </Button>
          )}
        </div>
      )}

      {warnQueue && (
        <p id={noteId} data-slot="rtg-queue-note" className="body flex items-start gap-2 text-pretty text-ink">
          <TriangleAlert aria-hidden="true" className="mt-1 size-4 shrink-0 text-status-warning-text" />
          <span>{t('equipment.statusActions.rtgQueue')}</span>
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button
          ref={submitRef}
          type="submit"
          className="min-w-52"
          pending={action.pending}
          // Câu báo trước đọc kèm nút xác nhận.
          aria-describedby={warnQueue ? noteId : undefined}
        >
          {action.pending ? t(text.submitting) : t(text.submit)}
        </Button>
        <Button
          ref={keepRef}
          type="button"
          variant="secondary"
          // Đang gửi: không đóng khối (phản hồi phải về tới màn).
          aria-disabled={action.pending || undefined}
          onClick={onCancel}
        >
          {t('equipment.statusActions.keep')}
        </Button>
      </div>
    </form>
  )
}
