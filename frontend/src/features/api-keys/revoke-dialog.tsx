import { OctagonX, TriangleAlert } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { revokeApiKey, type ApiKeyOut } from '@/client'
import { Button } from '@/components/ui/button'
import { revokeCall, revokeParams } from '@/features/api-keys/rules'
import { useAction } from '@/lib/actions'
import type { ApiError } from '@/lib/errors'

// Hộp xác nhận một bước "Thu hồi key" của D12 (story 7.1 phần B), theo mẫu dialog cảnh báo phiên
// (src/features/shell/session-warning.tsx): một tầng, phẳng, nền panel, viền 1px ash, lớp phủ. Câu xác nhận
// nêu key và hệ thống bị ảnh hưởng. Mở thì focus vào "Giữ nguyên" (lỡ bấm Enter cũng không thu hồi); Esc
// hoặc "Giữ nguyên" đóng hộp. Đang gửi thì không đóng được.
//
// Gửi qua bộ gửi hành động (src/lib/actions.ts: Idempotency-Key theo lần bấm). Lỗi 409 (key đã thu hồi)
// hay 404: màn đóng hộp và hiện câu máy chủ cạnh bảng (`onError`). Lỗi khác (mạng, 5xx…): câu lỗi trong
// hộp, hộp vẫn mở, bấm lại "Thu hồi key" là gửi lại cùng key. Thành công: `onDone`, màn đóng hộp và nạp lại.

interface RevokeDialogProps {
  apiKey: ApiKeyOut
  /** Đóng hộp không thu hồi (Esc, "Giữ nguyên"). */
  onCancel: () => void
  onDone: (result: ApiKeyOut) => void
  /** Mọi lỗi: màn nạp lại khi cần; 409, 404 thì màn đóng hộp. */
  onError: (error: ApiError) => void
}

export function RevokeDialog({ apiKey, onCancel, onDone, onError }: RevokeDialogProps) {
  const { t } = useTranslation()
  const keepRef = useRef<HTMLButtonElement>(null)
  const questionId = useId()
  const params = revokeParams(apiKey, (key) => t(key))

  const action = useAction(revokeCall(revokeApiKey, apiKey.id), { onSuccess: onDone, onError })

  // Bấm lại sau lỗi mạng, 5xx: cùng key (lần trước có thể đã xong).
  function confirm() {
    if (action.pending) return
    if (action.retryable) action.retry()
    else action.run(undefined)
  }

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !action.pending) onCancel()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-overlay" />
        <Dialog.Content
          aria-modal="true"
          aria-describedby={questionId}
          data-slot="api-key-revoke-dialog"
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            keepRef.current?.focus()
          }}
          // Màn tự trả focus (nút mở hộp có thể đã biến mất sau khi thu hồi).
          onCloseAutoFocus={(event) => event.preventDefault()}
          onPointerDownOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
          className="fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100svh-2rem)] w-[min(32rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-6 overflow-y-auto rounded-xl border border-ash bg-panel p-6 text-ink outline-none"
        >
          <div className="flex items-start gap-3">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-6 shrink-0 text-status-warning-text" />
            <div className="flex min-w-0 flex-col gap-2">
              <Dialog.Title className="title text-balance">{t('apiKeys.revokeDialog.title')}</Dialog.Title>
              <p id={questionId} className="body text-pretty text-slate">
                {t('apiKeys.revokeDialog.question', params)}
              </p>
            </div>
          </div>

          {action.error && (
            <p role="alert" className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">{action.error.message}</span>
            </p>
          )}

          <div className="flex flex-wrap gap-3">
            <Button className="min-w-40" pending={action.pending} onClick={confirm}>
              {action.pending ? t('apiKeys.revokeDialog.confirming') : t('apiKeys.revokeDialog.confirm')}
            </Button>
            <Button
              ref={keepRef}
              variant="secondary"
              aria-disabled={action.pending || undefined}
              onClick={() => {
                if (!action.pending) onCancel()
              }}
            >
              {t('apiKeys.revokeDialog.keep')}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
