import { Link, useRouterState } from '@tanstack/react-router'
import { ChevronRight, Menu, OctagonX, X } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { usePendingCount } from '@/features/gate-transactions/pending-count'
import { isUnder, navItemsFor, type NavItem } from '@/features/shell/screens'
import { SessionWarningBanner } from '@/features/shell/session-warning'
import { ThemeToggle } from '@/features/shell/theme-toggle'
import { useSignOut } from '@/features/shell/use-sign-out'
import { toApiError } from '@/lib/errors'
import { accountLine } from '@/lib/account-line'
import type { Me } from '@/lib/me'
import { useSessionWarning } from '@/lib/session'
import { cn } from '@/lib/utils'

// Header hiện trường cho Lái RTG ở mọi độ rộng và GATE dưới 1024px (UX-DR8, use-frame.ts; GATE trên
// máy tính dùng top bar, story 3.2 phần C): tên vai trò và nút "Menu".
// Nút mở menu toàn màn (dialog `aria-modal`, một tầng) có Sáng/Tối và "Đăng xuất". Với GATE, đầu
// menu là các mục điều hướng (story 3.2 phần B: "Chờ duyệt (n)", n là số giao dịch chờ duyệt, tự
// cập nhật; chưa có số thì chỉ "Chờ duyệt"); mục của màn đang mở mang `aria-current="page"`; bấm
// mục thì menu đóng. Lái RTG chưa có mục nào (cabin R1 ở Epic 4). Các mục khác ("Container", "Làn
// cổng") do story 3.4 và Epic 5 thêm. Esc hoặc nút "Đóng" đóng dialog và trả focus về nút "Menu" (Radix
// Dialog). Vùng chạm 48px (spacing.touch-field). Sắp hết phiên (story 1.5) thì
// `banner-warning` hiện ngay dưới dòng này, vẫn trong header dính trên cùng; menu đang mở thì
// tự đóng (nó che kín màn và ẩn banner khỏi trình đọc màn hình), focus về nút "Menu".

export function FieldHeader({ me }: { me: Me }) {
  const { t } = useTranslation()
  const signOut = useSignOut()
  const themeLabelId = useId()
  const { warning } = useSessionWarning()
  const [menuOpen, setMenuOpen] = useState(false)
  const gate = me.role === 'GATE'
  // Số "Chờ duyệt (n)": poll cả khi menu đóng, để mở menu là thấy số mới.
  const pendingCount = usePendingCount(gate)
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
                {gate && (
                  <FieldNav items={navItemsFor(me.role)} pendingCount={pendingCount} onNavigate={() => setMenuOpen(false)} />
                )}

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

/** Mục điều hướng của menu toàn màn: mỗi mục một link cao 48px, chữ `body-field`. Mục G1 kèm số
 *  giao dịch chờ duyệt. */
function FieldNav({
  items,
  pendingCount,
  onNavigate,
}: {
  items: readonly NavItem[]
  pendingCount: number | undefined
  onNavigate: () => void
}) {
  const { t } = useTranslation()
  const pathname = useRouterState({ select: (state) => state.location.pathname })

  return (
    <nav aria-label={t('shell.fieldMenu.nav')}>
      <ul className="flex flex-col gap-1">
        {items.map((item) => {
          const label = t(item.labelKey)
          return (
            <li key={item.key}>
              {/* Mục đang mở như mục đang chọn của subnav: nền mint, chữ 600. Đặt tay theo tiền tố
                  (hồ sơ /cho-duyet/<id> cũng thuộc màn G1). */}
              <Link
                to={item.to}
                aria-current={isUnder(pathname, item.prefix ?? item.to) ? 'page' : undefined}
                onClick={onNavigate}
                className={cn(
                  'body-field flex min-h-12 items-center justify-between gap-3 rounded-md px-3 py-2 text-ink no-underline',
                  'transition-[background-color] duration-(--m-out) ease-control motion-reduce:transition-none',
                  'not-aria-[current=page]:hover:bg-mist hover:duration-(--m-in)',
                  'aria-[current=page]:bg-mint aria-[current=page]:font-semibold aria-[current=page]:text-on-mint',
                )}
              >
                <span className="min-w-0 break-words">
                  {item.to === '/cho-duyet' && pendingCount !== undefined
                    ? t('shell.fieldMenu.withCount', { label, count: pendingCount })
                    : label}
                </span>
                <ChevronRight aria-hidden="true" className="size-5 shrink-0" />
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
