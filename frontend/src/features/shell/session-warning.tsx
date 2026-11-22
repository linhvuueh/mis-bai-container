import { useQuery } from '@tanstack/react-query'
import { OctagonX, TriangleAlert } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { useSignOut } from '@/features/shell/use-sign-out'
import { metaQuery } from '@/lib/meta'
import { useSessionWarning, wholeMinutes } from '@/lib/session'

// Cảnh báo sắp hết phiên (UX-DR31, EXPERIENCE.md "Sắp hết phiên"), theo bộ theo dõi phiên
// (src/lib/session.ts): còn ít hơn SESSION_EXPIRY_WARNING_SECONDS thì máy tính hiện dialog,
// màn hiện trường hiện `banner-warning` trong header. Thông điệp đọc qua `role="alert"` một
// lần (chữ cố định, không đếm ngược). Giờ còn lại thật có thể ngắn hơn ngưỡng (tab vừa quay
// lại), nên câu nói "trong vòng n phút". "Gia hạn" gọi POST /api/session/extend; gia hạn ở
// tab khác cũng đóng cảnh báo. Gia hạn lỗi thì hiện lỗi ngay trong dialog hoặc dưới banner.

/** Câu cảnh báo; số phút báo trước lấy từ GET /api/meta (không viết số cứng), chưa đọc được
 *  meta thì dùng câu không có số phút. */
function useWarningMessage(): string {
  const { t } = useTranslation()
  const seconds = useQuery(metaQuery).data?.session_expiry_warning_seconds
  return seconds === undefined
    ? t('shell.sessionWarning.messageNoMinutes')
    : t('shell.sessionWarning.message', { minutes: wholeMinutes(seconds) })
}

/** Dialog trên máy tính (trong top bar): "Gia hạn" (chính, nhận focus) và "Đăng xuất"
 *  (phụ). Esc cũng là gia hạn: người dùng đang ở đây. Bấm ra ngoài không đóng dialog. Đóng
 *  thì focus về phần tử đang có focus lúc dialog mở (dialog không có nút mở nên Radix không
 *  tự trả focus được). Một tầng, phẳng: nền panel, viền 1px ash, lớp phủ đen 50%. */
export function SessionWarningDialog() {
  const { t } = useTranslation()
  const { warning, extending, extendError, extend } = useSessionWarning()
  const message = useWarningMessage()
  const signOut = useSignOut()
  const extendRef = useRef<HTMLButtonElement>(null)
  const restoreFocusRef = useRef<HTMLElement | null>(null)
  const error = extendError ?? (signOut.isError ? signOut.error : null)

  return (
    <Dialog.Root open={warning}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-overlay" />
        <Dialog.Content
          // Radix không tự đặt aria-modal. Thông điệp là role="alert" riêng, không gắn làm mô
          // tả của dialog để không bị đọc hai lần.
          aria-modal="true"
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            // Chạy trước khi Radix chuyển focus: phần tử đang có focus là chỗ cần trả về.
            const active = document.activeElement
            restoreFocusRef.current = active instanceof HTMLElement && active !== document.body ? active : null
            // Lỗi đăng xuất của lần cảnh báo trước không còn đúng.
            signOut.reset()
            event.preventDefault()
            extendRef.current?.focus()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            const target = restoreFocusRef.current
            restoreFocusRef.current = null
            if (target?.isConnected) target.focus()
          }}
          onEscapeKeyDown={(event) => {
            event.preventDefault()
            void extend()
          }}
          onPointerDownOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
          className="fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100svh-2rem)] w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-6 overflow-y-auto rounded-xl border border-ash bg-panel p-6 text-ink outline-none"
        >
          <div className="flex items-start gap-3">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-6 shrink-0 text-status-warning-text" />
            <div className="flex min-w-0 flex-col gap-2">
              <Dialog.Title className="title text-balance">{t('shell.sessionWarning.title')}</Dialog.Title>
              <p role="alert" className="body text-pretty text-slate">
                {message}
              </p>
            </div>
          </div>

          {error && (
            <p role="alert" className="flex items-start gap-2 text-base leading-normal font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
              <span>{error.message}</span>
            </p>
          )}

          <div className="flex flex-wrap gap-3">
            <Button ref={extendRef} className="min-w-40" pending={extending} onClick={() => void extend()}>
              {extending ? t('shell.sessionWarning.extending') : t('shell.sessionWarning.extend')}
            </Button>
            <Button
              variant="secondary"
              className="min-w-44"
              pending={signOut.isPending}
              onClick={() => signOut.mutate()}
            >
              {signOut.isPending ? t('shell.account.loggingOut') : t('shell.account.logout')}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

/** Banner trong header hiện trường (GATE, Lái RTG): `banner-warning` (lưới icon 26px và chữ,
 *  đệm 14px 16px, bo 16px, nền vàng đất đặc). Dải không chứa nút: "Gia hạn" (48px, rộng hết
 *  khung) nằm ngay dưới dải. Không lấy focus của màn đang làm. */
export function SessionWarningBanner() {
  const { t } = useTranslation()
  const { warning, extending, extendError, extend } = useSessionWarning()
  const message = useWarningMessage()

  if (!warning) return null

  return (
    <div className="flex flex-col gap-3 pb-3">
      <div role="alert" className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 rounded-xl bg-status-warning px-4 py-3.5 text-on-status">
        <TriangleAlert aria-hidden="true" strokeWidth={2.2} className="size-[26px]" />
        <div className="flex min-w-0 flex-col">
          <p className="banner-title text-balance">{t('shell.sessionWarning.title')}</p>
          <p className="text-base leading-normal font-medium text-pretty">{message}</p>
        </div>
      </div>

      {extendError && (
        <p role="alert" className="body-field flex items-start gap-2 text-destructive">
          <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
          <span>{extendError.message}</span>
        </p>
      )}

      <Button className="h-12 w-full" pending={extending} onClick={() => void extend()}>
        {extending ? t('shell.sessionWarning.extending') : t('shell.sessionWarning.extend')}
      </Button>
    </div>
  )
}
