import { Link, useRouterState } from '@tanstack/react-router'
import { ChevronDown, LogOut, OctagonX } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useLayoutEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { LANE_PICKER_PATH } from '@/features/gate-lane/rules'
import { usePendingCount } from '@/features/gate-transactions/pending-count'
import { ContainerSearch } from '@/features/shell/container-search'
import { canView, isUnder, navItemsFor } from '@/features/shell/screens'
import { SessionWarningDialog } from '@/features/shell/session-warning'
import { ThemeToggle } from '@/features/shell/theme-toggle'
import { useWide } from '@/features/shell/use-frame'
import { useSignOut } from '@/features/shell/use-sign-out'
import { toApiError } from '@/lib/errors'
import { accountLine } from '@/lib/account-line'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// Top bar máy tính (UX-DR7, mock ke-hoach-tau.html): tên sản phẩm kèm nhãn "Môi trường
// demo", nav-pill, ô tìm container (story 2.9, chỉ với vai trò mở được D7; phím `/`,
// src/features/shell/container-search.tsx), Sáng/Tối, nút tài khoản mở menu có "Đăng xuất". Dính
// trên cùng, nền canvas đặc, viền dưới 1px line. GATE trên máy tính (≥ 1024px, story 3.2 phần C) cũng
// dùng top bar này: nav-pill "Import cờ hải quan · Chờ duyệt (n) · Đã xử lý · Container" (G6, story 3.5
// phần B; mục `wideOnly` của screens.ts chỉ có ở đây), n là số giao dịch chờ duyệt, gắn với
// mục /cho-duyet chứ không theo vị trí (src/features/gate-transactions/pending-count.ts, chỉ poll khi
// top bar đang hiện; chưa có số hoặc số đã cũ thì chỉ "Chờ duyệt"); GATE không có ô tìm container.
// Đang trực làn thì "Vào cổng" hoặc "Ra cổng" (theo chiều làn) đứng đầu; nút làn cạnh Sáng/Tối ghi "Làn
// IN 3 · Đổi làn" hay "Chọn làn trực" (mở /chon-lan), để làm việc ở làn ngay trên máy tính.
// Lái RTG trên máy tính (≥ 1024px, R1 máy tính ngày 01/12/2026) cũng dùng top bar này: nav-pill một mục
// "Cabin RTG", không có ô tìm container.
// Chưa có nút "Thêm" và "Menu" (hoãn tới sau khi nộp, xem deferred-work.md). Với năm mục của GATE, ở
// 1024px nút làn, nhóm Sáng/Tối và nút tài khoản xuống dòng thứ hai (không cuộn ngang).
// Hẹp thì các nhóm xuống dòng theo đúng thứ tự đọc, không cuộn ngang. Dialog cảnh báo sắp
// hết phiên (story 1.5) thuộc top bar.

export function TopBar({ me }: { me: Me }) {
  const { t } = useTranslation()
  const headerRef = useTopBarHeight()
  // Đường dẫn router đang đi tới (cùng mốc router dùng để đặt aria-current cho link thường).
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  // Số của mục "Chờ duyệt": chỉ với vai trò có màn G1 (GATE), chỉ khi top bar đang hiện.
  const pendingCount = usePendingCount(canView('/cho-duyet', me.role))
  // Mục `wideOnly` (G6 của GATE) chỉ có khi cửa sổ ≥ 1024px. Top bar của GATE chỉ hiện từ mốc đó; các
  // vai trò khác chưa có mục `wideOnly` nào.
  const wide = useWide()

  return (
    <header ref={headerRef} className="sticky top-0 z-20 border-b border-line bg-canvas">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-6">
        <div className="min-w-0">
          <p className="text-base leading-[1.25] font-semibold">{t('app.name')}</p>
          <p className="label text-muted-foreground">{t('shell.demoEnvironment')}</p>
        </div>

        {/* Nhiều mục (Điều độ) ở khung hẹp: dải nav cuộn ngang trong chính nó, trang không cuộn ngang. */}
        <nav aria-label={t('shell.mainNav')} className="max-w-full min-w-0 overflow-x-auto">
          <ul className="inline-flex max-w-full gap-0.5 rounded-full bg-panel p-1">
            {navItemsFor(me.role, wide, me.lane).map((item) => (
              <li key={item.key} className="min-w-0">
                {/* Router tự đặt aria-current="page" cho link khớp đường dẫn đang mở; mục của
                    nhóm (Quản trị) thì đặt tay theo tiền tố, đúng với mọi /quan-tri/*. */}
                <Link
                  to={item.to}
                  aria-current={item.prefix && isUnder(pathname, item.prefix) ? 'page' : undefined}
                  className={cn(
                    'inline-flex h-11 items-center rounded-full px-4 text-sm leading-[1.25] font-medium text-slate',
                    'transition-[background-color,color] duration-(--m-out) ease-control motion-reduce:transition-none',
                    'not-aria-[current=page]:hover:bg-mist not-aria-[current=page]:hover:text-ink hover:duration-(--m-in)',
                    'aria-[current=page]:bg-mint aria-[current=page]:font-semibold aria-[current=page]:text-on-mint',
                  )}
                >
                  {item.to === '/cho-duyet' && pendingCount !== undefined
                    ? t('shell.fieldMenu.withCount', { label: t(item.labelKey), count: pendingCount })
                    : t(item.labelKey)}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-3">
          {canView('/container', me.role) && <ContainerSearch />}
          {me.role === 'GATE' && <LaneLink me={me} />}
          <ThemeToggle />
          <AccountMenu me={me} />
        </div>
      </div>
      <SessionWarningDialog />
    </header>
  )
}

/** Làn đang trực của GATE, mở trang chọn làn. */
function LaneLink({ me }: { me: Me }) {
  const { t } = useTranslation()

  return (
    <Link
      to={LANE_PICKER_PATH}
      data-slot="top-bar-lane"
      className={cn(
        'inline-flex h-11 items-center rounded-full border border-ash px-4 text-sm leading-[1.25] font-medium text-ink',
        'transition-[background-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in)',
        'motion-reduce:transition-none',
      )}
    >
      {me.lane ? `${me.lane.label} · ${t('gateLane.change')}` : t('shell.screens.chon-lan')}
    </Link>
  )
}

/** Ghi chiều cao top bar (kể cả viền) vào biến CSS `--top-bar-height` của <html>, cập nhật
 *  khi top bar xuống dòng: header dính của `data-table` dừng ngay dưới top bar thay vì nằm
 *  khuất sau nó. */
function useTopBarHeight() {
  const headerRef = useRef<HTMLElement>(null)

  useLayoutEffect(() => {
    const header = headerRef.current
    if (!header) return
    const root = document.documentElement
    const update = () => root.style.setProperty(TOP_BAR_HEIGHT_VAR, `${header.offsetHeight}px`)
    update()
    const observer = new ResizeObserver(update)
    observer.observe(header)
    return () => {
      observer.disconnect()
      root.style.removeProperty(TOP_BAR_HEIGHT_VAR)
    }
  }, [])

  return headerRef
}

const TOP_BAR_HEIGHT_VAR = '--top-bar-height'

/** Nút tài khoản và menu (Radix DropdownMenu: aria-haspopup="menu", aria-expanded, phím
 *  mũi tên; Esc đóng và trả focus về nút). Popover phẳng: nền panel, viền 1px ash. */
function AccountMenu({ me }: { me: Me }) {
  const { t } = useTranslation()
  const signOut = useSignOut()

  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          title={`${me.display_name} · ${me.role_label}`}
          className={cn(
            'inline-flex h-11 max-w-60 min-w-0 cursor-pointer items-center gap-1.5 rounded-full bg-panel pr-3 pl-4',
            'text-sm leading-[1.25] font-medium text-ink',
            'transition-[background-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in)',
            'motion-reduce:transition-none data-[state=open]:bg-mist',
          )}
        >
          <span className="truncate">{me.display_name}</span>
          <span className="sr-only">, {me.role_label}</span>
          <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-slate" />
        </button>
      </DropdownMenu.Trigger>

      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          collisionPadding={16}
          // Menu nhận focus khi mở bằng chuột; vòng focus chỉ vẽ ở mục (bàn phím).
          className="z-30 w-64 max-w-[calc(100vw-2rem)] rounded-md border border-ash bg-panel p-1 text-ink outline-none"
        >
          {/* Label của menu để trình đọc màn hình đọc được ở chế độ menu. */}
          <DropdownMenu.Label className="px-3 pt-2 pb-3">
            <span className="block text-sm leading-normal font-medium break-words">{accountLine(me)}</span>
            <span className="label block text-muted-foreground">{me.role_label}</span>
          </DropdownMenu.Label>
          <DropdownMenu.Separator className="-mx-1 mb-1 h-px bg-line" />
          <DropdownMenu.Item
            // Giữ menu mở để thấy "Đang đăng xuất…" và lỗi (nếu có); xong thì sang C2.
            onSelect={(event) => {
              event.preventDefault()
              if (!signOut.isPending) signOut.mutate()
            }}
            aria-busy={signOut.isPending || undefined}
            className={cn(
              'flex h-11 cursor-pointer items-center gap-2 rounded-sm px-3 text-sm leading-[1.25] font-medium select-none',
              // Vòng focus chung (index.css) vẽ vào trong mục để không chạm viền menu.
              'focus-visible:-outline-offset-2 data-highlighted:bg-mist aria-busy:cursor-progress',
            )}
          >
            <LogOut aria-hidden="true" className="size-4 shrink-0 text-slate" />
            {signOut.isPending ? t('shell.account.loggingOut') : t('shell.account.logout')}
          </DropdownMenu.Item>
          {signOut.isError && (
            <p role="alert" className="flex items-start gap-2 px-3 py-2 text-sm leading-normal font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>{toApiError(signOut.error).message}</span>
            </p>
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
