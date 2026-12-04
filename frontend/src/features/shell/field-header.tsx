import { Link, useNavigate, useRouterState } from '@tanstack/react-router'
import { OctagonX, Settings, X } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { useCabinHeaderTitle } from '@/features/cabin/queries'
import { LANE_PICKER_PATH, laneMenuLine } from '@/features/gate-lane/rules'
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

// Header hiện trường cho GATE và Lái RTG dưới 1024px (UX-DR8, use-frame.ts; trên máy tính hai vai trò
// dùng top bar: GATE story 3.2 phần C, Lái RTG R1 máy tính ngày 01/12/2026): dòng đầu (tên làn, RTG và
// ca, hay tên vai trò), các mục điều hướng và nút "Cài đặt".
//
// - GATE (story 5.1 phần B; AD-18, UX-DR8): dòng đầu là tên làn đang chọn (`me.lane.label`, "Làn IN
//   3"); chưa có làn thì tên vai trò ("Cổng"). Trên điện thoại GATE chưa có làn không tới được màn nào
//   khác trang chọn làn (guard.ts), nên dòng "Cổng" chỉ còn thấy ở chính trang đó.
//
// - Lái RTG (story 4.1 phần B, UX-DR51): dòng đầu là RTG, block và ca của phân công hiện tại ("RTG-07
//   · F5–F6 · Ca ngày", RTG chưa phụ trách block thì "RTG-07 · Ca ngày"); chưa được gán ca này thì
//   "Lái RTG". Đọc cùng dữ liệu `/api/me` mà cabin R1 đang poll (src/features/cabin/queries.ts), nên
//   header và màn đổi cùng lúc (≤ 5 giây), không gọi API hai lần.
//
// - Mục điều hướng (người dùng chọn 28/11/2026: nằm ngay cạnh tên vai trò, không trong menu): với
//   GATE là "Chờ duyệt (n)" (n là số giao dịch chờ duyệt, tự cập nhật; chưa có số thì chỉ "Chờ
//   duyệt"), "Đã xử lý" và "Container" (G5, story 3.4 phần B). Không có "Import cờ hải quan" (G6, mục
//   `wideOnly` chỉ có ở top bar máy tính, header này luôn lấy mục của độ rộng hẹp; mở URL thì vẫn xem
//   được). Mục của màn đang mở mang `aria-current="page"`, kể cả trang con. Dưới 640px cả nhóm nằm ở dòng thứ hai, rộng hết dòng; dòng
//   đầu là tên vai trò và nút "Cài đặt" (căn phải), nên header tối đa hai dòng ở 390px. Từ 640px nhóm
//   nằm giữa tên vai trò và nút trên một dòng. Lái RTG chưa có mục nào (chỉ có cabin R1). Điều
//   hướng vẫn ở header, không chuyển vào menu (story 5.1 phần B giữ quyết định 28/11).
// - Nút "Cài đặt" (biểu tượng bánh răng, tên đọc "Cài đặt") mở menu toàn màn (dialog `aria-modal`,
//   một tầng). Với GATE, trên cùng là dòng "Làn cổng · Làn IN 3" (chưa có làn: "Làn cổng · Chưa chọn")
//   và nút phụ "Đổi làn" (cao 48px, rộng hết dòng; đóng menu rồi mở trang chọn làn); vai trò khác
//   không có hai mục này. Rồi dòng tài khoản, Sáng/Tối, "Đăng xuất". Esc hoặc nút "Đóng" đóng dialog và
//   trả focus về nút (Radix Dialog).
//
// Vùng chạm 48px (spacing.touch-field). Sắp hết phiên (story 1.5) thì `banner-warning` hiện ngay
// dưới dòng này, vẫn trong header dính trên cùng; menu đang mở thì tự đóng (nó che kín màn và ẩn
// banner khỏi trình đọc màn hình), focus về nút "Cài đặt".

export function FieldHeader({ me }: { me: Me }) {
  const { t } = useTranslation()
  const signOut = useSignOut()
  const navigate = useNavigate()
  const { warning } = useSessionWarning()
  const [menuOpen, setMenuOpen] = useState(false)
  const title = useCabinHeaderTitle(me)
  const gate = me.role === 'GATE'
  // Số "Chờ duyệt (n)" của mục điều hướng trên header (tự cập nhật).
  const pendingCount = usePendingCount(gate)
  // Header hiện trường chỉ hiện dưới 1024px, luôn là nav hẹp: không bao giờ có mục
  // `wideOnly` (G6 · Import cờ hải quan).
  const navItems = gate ? navItemsFor(me.role, false, me.lane) : []
  // Cảnh báo vừa bật: đóng menu (điều chỉnh state ngay lúc render khi giá trị đổi).
  const [warningSeen, setWarningSeen] = useState(warning)
  if (warning !== warningSeen) {
    setWarningSeen(warning)
    if (warning) setMenuOpen(false)
  }

  return (
    <header className="sticky top-0 z-20 border-b border-line bg-panel px-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
        {/* Lái RTG: dòng đầu chiếm phần còn lại cạnh nút "Cài đặt" và tự xuống dòng (320px: tối đa hai
            dòng chữ, nút không bị đẩy xuống). */}
        <p data-slot="field-header-title" className={cn('title min-w-0 break-words', !gate && 'flex-1')}>
          {title}
        </p>

        {navItems.length > 0 && <FieldNav items={navItems} pendingCount={pendingCount} />}

        <Dialog.Root open={menuOpen} onOpenChange={setMenuOpen}>
          <Dialog.Trigger asChild>
            <Button
              variant="secondary"
              aria-label={t('shell.fieldMenu.open')}
              title={t('shell.fieldMenu.open')}
              className="ml-auto size-12 shrink-0 px-0"
            >
              <Settings aria-hidden="true" className="size-6" />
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
                  <div data-slot="field-menu-lane" className="flex flex-col gap-3 border-b border-line pb-6">
                    <p className="body-field text-center break-words">
                      {laneMenuLine(me.lane, { title: t('gateLane.menuTitle'), none: t('gateLane.menuNone') })}
                    </p>
                    <Button
                      variant="secondary"
                      className="h-12 w-full"
                      onClick={() => {
                        setMenuOpen(false)
                        void navigate({ to: LANE_PICKER_PATH })
                      }}
                    >
                      {t('gateLane.change')}
                    </Button>
                  </div>
                )}

                {/* Dòng tài khoản và Sáng/Tối căn giữa; nhóm Sáng/Tối không có nhãn hiện trên màn,
                    dùng nhãn ẩn "Giao diện" của ThemeToggle (người dùng chọn 28/11/2026). */}
                <p className="body-field text-center break-words">
                  {accountLine(me)}
                  <span className="text-slate"> · {me.role_label}</span>
                </p>

                <div className="flex justify-center">
                  <ThemeToggle size="field" />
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

/** Mục điều hướng trên header, cạnh tên vai trò: dạng viên như nav-pill của top bar, mỗi mục cao
 *  48px, chữ `label-field` (15px). Mục G1 kèm số giao dịch chờ duyệt. */
function FieldNav({ items, pendingCount }: { items: readonly NavItem[]; pendingCount: number | undefined }) {
  const { t } = useTranslation()
  const pathname = useRouterState({ select: (state) => state.location.pathname })

  return (
    // Điện thoại (< 640px): cả nhóm xuống dòng thứ hai, rộng hết dòng (tên vai trò và nút "Cài đặt" ở
    // dòng đầu); từ 640px: nằm giữa tên vai trò và nút, trên cùng một dòng.
    <nav aria-label={t('shell.fieldMenu.nav')} className="order-last min-w-0 basis-full sm:order-none sm:basis-auto">
      <ul className="flex flex-wrap gap-1">
        {items.map((item) => {
          const label = t(item.labelKey)
          return (
            <li key={item.key}>
              {/* Mục đang mở: nền mint, chữ 600. Đặt tay theo tiền tố (hồ sơ /cho-duyet/<id> cũng
                  thuộc màn G1). */}
              <Link
                to={item.to}
                aria-current={isUnder(pathname, item.prefix ?? item.to) ? 'page' : undefined}
                className={cn(
                  'label-field inline-flex min-h-12 items-center rounded-full px-3 font-medium whitespace-nowrap text-slate no-underline',
                  'transition-[background-color,color] duration-(--m-out) ease-control motion-reduce:transition-none',
                  'not-aria-[current=page]:hover:bg-mist not-aria-[current=page]:hover:text-ink hover:duration-(--m-in)',
                  'aria-[current=page]:bg-mint aria-[current=page]:font-semibold aria-[current=page]:text-on-mint',
                )}
              >
                {item.to === '/cho-duyet' && pendingCount !== undefined
                  ? t('shell.fieldMenu.withCount', { label, count: pendingCount })
                  : label}
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
