import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  lockAccount,
  resetAccountPassword,
  unlockAccount,
  type AccountOut,
  type AccountPasswordResetOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { hasReason, ReasonField, ReasonMissingNote } from '@/components/ui/reason-field'
import { accountKeys } from '@/features/accounts/queries'
import { isRetryable, useAction, type ActionCall } from '@/lib/actions'
import { ErrorCode, type ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Khối xác nhận một bước của thao tác trên hàng D11 (FR-23, UX-DR16, UX-DR34): mở ngay dưới
// hàng (hàng mở rộng của data-table), không dialog. Nêu tài khoản và hậu quả; một nút chính
// ghi đúng thao tác, nút phụ "Giữ nguyên". Esc hoặc "Giữ nguyên" đóng khối (màn trả focus về
// nút đã mở nó); đang gửi thì không đóng được, để phản hồi (mật khẩu tạm) không bị bỏ dở.
//
// - Khóa, mở khóa: có ô lý do (nhận focus khi mở). Chưa có lý do thì nút chính
//   `aria-disabled` kèm "Cần lý do để lưu".
// - Đặt lại mật khẩu: không có ô lý do; mở khối thì focus vào "Giữ nguyên".
//
// Gửi qua bộ gửi hành động (src/lib/actions.ts: Idempotency-Key theo lần bấm). Đang gửi thì
// nút chính `pending`, ghi tên thao tác đang chạy. Lỗi:
// - `REASON_REQUIRED` hoặc lỗi trường `reason`: dưới ô lý do.
// - 409, 422 và lỗi khác máy chủ đã trả lời: nguyên thông điệp máy chủ trong khối; khối vẫn
//   mở, lý do còn nguyên.
// - Mạng, 5xx (kể cả quá giờ chờ): thông điệp kèm "Thử lại" (gửi lại cùng key); bấm nút chính
//   lúc này cũng là thử lại, vì dữ liệu chưa đổi. Sửa lý do sau lỗi này thì lần gửi sau là yêu
//   cầu mới (bỏ "Thử lại").
// - 409 hoặc lỗi gửi lại được: máy chủ có thể đã khác (hoặc đã làm xong mà mất phản hồi), nên
//   nạp lại danh sách ngầm; khối vẫn mở.
// - 401 (phiên đã hết hoặc bị hủy): về trang đăng nhập.
// Thành công (máy chủ đã trả lời): màn cập nhật hàng, hiện toast, đóng khối (`onDone`). Trạng
// thái chờ báo lên màn (`onPendingChange`) để màn khóa các nút của mọi hàng trong lúc gửi.

export type AccountActionKind = 'lock' | 'unlock' | 'reset'

export type AccountActionResult = AccountOut | AccountPasswordResetOut

interface ReasonVars {
  reason: string
}

const CALLS: Record<AccountActionKind, (accountId: number) => ActionCall<ReasonVars, AccountActionResult>> = {
  lock:
    (accountId) =>
    ({ reason }, options) =>
      lockAccount({ path: { account_id: accountId }, body: { reason }, ...options }),
  unlock:
    (accountId) =>
    ({ reason }, options) =>
      unlockAccount({ path: { account_id: accountId }, body: { reason }, ...options }),
  reset: (accountId) => (_vars, options) => resetAccountPassword({ path: { account_id: accountId }, ...options }),
}

const TEXT_KEYS = {
  lock: {
    question: 'accounts.actions.lock.question',
    submit: 'accounts.actions.lock.submit',
    submitting: 'accounts.actions.lock.submitting',
    placeholder: 'accounts.actions.lock.placeholder',
    presets: 'accountLock',
    customerPresets: 'accountLockCustomer',
  },
  unlock: {
    question: 'accounts.actions.unlock.question',
    submit: 'accounts.actions.unlock.submit',
    submitting: 'accounts.actions.unlock.submitting',
    placeholder: 'accounts.actions.unlock.placeholder',
    presets: 'accountUnlock',
    customerPresets: 'accountUnlockCustomer',
  },
  reset: {
    question: 'accounts.actions.reset.question',
    submit: 'accounts.actions.reset.submit',
    submitting: 'accounts.actions.reset.submitting',
    placeholder: null,
    presets: null,
    customerPresets: null,
  },
} as const

/** Lỗi thuộc ô lý do: `REASON_REQUIRED`, hoặc lỗi theo trường `reason` của máy chủ. */
function reasonErrorOf(error: ApiError | null): string | undefined {
  if (!error) return undefined
  const messages = error.fields.reason
  if (messages && messages.length > 0) return messages.join(' ')
  if (error.code === ErrorCode.REASON_REQUIRED) return error.message
  return undefined
}

interface AccountActionPanelProps {
  account: AccountOut
  kind: AccountActionKind
  /** id của khối, cho `aria-controls` của nút đã mở nó. */
  id: string
  /** "Giữ nguyên" hoặc Esc: đóng khối, trả focus về nút đã mở. */
  onCancel: () => void
  /** Máy chủ đã trả lời thành công. */
  onDone: (kind: AccountActionKind, result: AccountActionResult) => void
  /** Bắt đầu hoặc thôi chờ máy chủ. */
  onPendingChange: (pending: boolean) => void
}

export function AccountActionPanel({ account, kind, id, onCancel, onDone, onPendingChange }: AccountActionPanelProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const [reason, setReason] = useState('')
  const questionId = useId()
  const missingId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const keepRef = useRef<HTMLButtonElement>(null)

  const action = useAction(CALLS[kind](account.id), {
    onSuccess: (result) => onDone(kind, result),
    onError: (error) => {
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      // 409: máy chủ đã khác; mạng, 5xx: có thể đã làm xong mà mất phản hồi. Nạp lại danh
      // sách ngầm (khối vẫn mở) để hàng đúng với máy chủ.
      if (error.status === 409 || isRetryable(error)) void queryClient.invalidateQueries({ queryKey: accountKeys.list })
    },
  })

  const needsReason = kind !== 'reset'
  const missingReason = needsReason && !hasReason(reason)
  const reasonError = needsReason ? reasonErrorOf(action.error) : undefined
  // Lỗi chung của khối: mọi lỗi không thuộc ô lý do (401 thì đang về trang đăng nhập).
  const blockError = action.error && reasonError === undefined && action.error.status !== 401 ? action.error : null
  const text = TEXT_KEYS[kind]

  // Đặt lại mật khẩu không có ô lý do: mở khối thì focus vào "Giữ nguyên" (lỡ bấm Enter cũng
  // không đặt lại). Khóa, mở khóa: ô lý do tự nhận focus.
  useEffect(() => {
    if (kind === 'reset') keepRef.current?.focus()
  }, [kind])

  // Báo màn: đang chờ máy chủ thì các nút của mọi hàng bị khóa. Khối gỡ đi thì thôi chờ.
  useEffect(() => {
    onPendingChange(action.pending)
  }, [action.pending, onPendingChange])
  useEffect(() => () => onPendingChange(false), [onPendingChange])

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.pending || missingReason) return
    // Vừa lỗi mạng hoặc 5xx và lý do chưa sửa (sửa thì lỗi đã bỏ): gửi lại cùng key, như "Thử
    // lại". Lần trước có thể đã làm xong; key mới thì khóa gặp 409, đặt lại chạy hai lần.
    if (action.retryable) {
      action.retry()
      return
    }
    action.run({ reason: reason.trim() })
  }

  function handleReasonChange(value: string) {
    setReason(value)
    // Lý do vừa sửa: bỏ lỗi của ô; sau lỗi mạng thì "Thử lại" (gửi lý do cũ) không còn đúng.
    if (action.error && (action.retryable || reasonErrorOf(action.error) !== undefined)) action.reset()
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
      data-slot="account-action-panel"
      data-kind={kind}
      className="flex max-w-2xl flex-col gap-4 rounded-xl border border-line bg-panel p-4"
    >
      <p id={questionId} className="body text-pretty text-ink">
        {t(text.question, { username: account.username })}
      </p>

      {blockError && (
        <div role="alert" className="flex flex-col items-start gap-3">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">{blockError.message}</span>
          </p>
          {action.retryable && (
            <Button type="button" variant="secondary" className="min-w-32" onClick={retry}>
              {t('accounts.actions.retry')}
            </Button>
          )}
        </div>
      )}

      {needsReason && text.placeholder && (
        <ReasonField
          id={`${id}-ly-do`}
          name="reason"
          value={reason}
          onChange={handleReasonChange}
          presets={account.role === 'CUSTOMER' ? text.customerPresets : text.presets}
          placeholder={t(text.placeholder)}
          error={reasonError}
          focusOnMount
        />
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button
          ref={submitRef}
          type="submit"
          className={cn(kind === 'reset' ? 'min-w-44' : 'min-w-48')}
          pending={action.pending}
          aria-disabled={missingReason || undefined}
          aria-describedby={missingReason ? missingId : undefined}
        >
          {action.pending ? t(text.submitting) : t(text.submit)}
        </Button>
        {missingReason && <ReasonMissingNote id={missingId} />}
        <Button
          ref={keepRef}
          type="button"
          variant="secondary"
          // Đang gửi: không đóng khối (phản hồi, nhất là mật khẩu tạm, phải về tới màn).
          aria-disabled={action.pending || undefined}
          onClick={onCancel}
        >
          {t('accounts.actions.keep')}
        </Button>
      </div>
    </form>
  )
}
