import { Menu, OctagonX, X } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { SessionWarningBanner } from '@/features/shell/session-warning'
import { ThemeToggle } from '@/features/shell/theme-toggle'
import { useSignOut } from '@/features/shell/use-sign-out'
import { toApiError } from '@/lib/errors'
import { accountLine } from '@/lib/account-line'
import type { Me } from '@/lib/me'
import { useSessionWarning } from '@/lib/session'

// Header hiện trường cho GATE và Lái RTG, ở mọi độ rộng (UX-DR8): tên vai trò và nút "Menu".
// Nút mở menu toàn màn (dialog `aria-modal`, một tầng) có Sáng/Tối và "Đăng xuất"; các mục
// khác do epic sau thêm. Esc hoặc nút "Đóng" đóng dialog và trả focus về nút "Menu" (Radix
// Dialog). Vùng chạm 48px (spacing.touch-field). Sắp hết phiên (story 1.5) thì
// `banner-warning` hiện ngay dưới dòng này, vẫn trong header dính trên cùng; menu đang mở thì
// tự đóng (nó che kín màn và ẩn banner khỏi trình đọc màn hình), focus về nút "Menu".

export function FieldHeader({ me }: { me: Me }) {
  const { t } = useTranslation()
  const signOut = useSignOut()
  const themeLabelId = useId()
  const { warning } = useSessionWarning()
  const [menuOpen, setMenuOpen] = useState(false)
  // Cảnh báo vừa bật: đóng menu (điều chỉnh state ngay lúc render khi giá trị đổi).
  const [warningSeen, setWarningSeen] = useState(warning)
  if (warning !== warningSeen) {
    setWarningSeen(warning)
    if (warning) setMenuOpen(false)
  }

  return (
    <header className="sticky top-0 z-20 border-b border-line bg-panel px-4">
      <div className="flex items-center justify-between gap-4 py-2">
        <p className="title min-w-0 break-words">{me.role_label}</p>

        <Dialog.Root open={menuOpen} onOpenChange={setMenuOpen}>
          <Dialog.Trigger asChild>
            <Button variant="secondary" className="h-12">
              <Menu aria-hidden="true" />
              {t('shell.fieldMenu.open')}
            </Button>
          </Dialog.Trigger>

          <Dialog.Portal>
            {/* Lớp phủ trong suốt (panel đã che kín màn) nhưng bắt buộc có: Radix khóa cuộn trang
                bên dưới qua Overlay. Radix không tự đặt aria-modal nên đặt ở Content. */}
            <Dialog.Overlay className="fixed inset-0 z-50" />
            <Dialog.Content
              aria-modal="true"
              aria-describedby={undefined}
              className="fixed inset-0 z-50 flex flex-col overflow-y-auto bg-panel text-ink outline-none"
            >
              <div className="flex items-center justify-between gap-4 border-b border-line px-4 py-2">
                <Dialog.Title className="title">{t('shell.fieldMenu.title')}</Dialog.Title>
                <Dialog.Close asChild>
                  <Button variant="secondary" className="h-12">
                    <X aria-hidden="true" />
                    {t('shell.fieldMenu.close')}
                  </Button>
                </Dialog.Close>
              </div>

              <div className="flex flex-col gap-6 px-4 pt-4 pb-[calc(1rem+env(safe-area-inset-bottom))]">
                <p className="body-field break-words">
                  {accountLine(me)}
                  <span className="text-slate"> · {me.role_label}</span>
                </p>

                <div className="flex flex-col items-start gap-2">
                  <p id={themeLabelId} className="label-field text-slate">
                    {t('shell.theme.group')}
                  </p>
                  <ThemeToggle size="field" labelledBy={themeLabelId} />
                </div>

                <div className="flex flex-col gap-3 border-t border-line pt-6">
                  {signOut.isError && (
                    <p role="alert" className="body-field flex items-start gap-2 text-destructive">
                      <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
                      <span>{toApiError(signOut.error).message}</span>
                    </p>
                  )}
                  <Button
                    variant="secondary"
                    className="h-12 w-full"
                    pending={signOut.isPending}
                    onClick={() => signOut.mutate()}
                  >
                    {signOut.isPending ? t('shell.account.loggingOut') : t('shell.account.logout')}
                  </Button>
                </div>
              </div>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      </div>
      <SessionWarningBanner />
    </header>
  )
}
