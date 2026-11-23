import { Link, useNavigate, useRouterState } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { SelectField } from '@/components/ui/select-field'
import { AppShell } from '@/features/shell/app-shell'
import { groupScreensFor, isUnder, SCREENS, type ScreenPath } from '@/features/shell/screens'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// Khung trang Quản trị (UX-DR7, UX-DR8; DESIGN.md subnav). Bề mặt: Vận hành, máy tính · Núm
// 2/2/8 · Theme: theo nút Sáng/Tối. Khung của vai trò (top bar, mục "Quản trị" đang chọn) với
// subnav dọc bên trái: panel 240px bo 16px đệm 8px, mục cao 44px bo 8px chữ slate 14px, hover
// nền mist, mục đang chọn nền mint chữ đen 600 và `aria-current="page"`, không icon, cách nội
// dung 16px. Dưới 1024px subnav thành ô chọn ở đầu trang. Chỉ hiện các mục vai trò xem được
// (`groupScreensFor`); mục đang chọn với mọi đường dẫn dưới mục (trang tạo, trang sửa). Đổi
// mục thì đổi URL, h1 của trang mới nhận focus (`useScreenHeading`).

interface AdminFrameProps {
  me: Me
  /** h1 của trang, cũng là `document.title`. */
  heading: string
  children: ReactNode
}

export function AdminFrame({ me, heading, children }: AdminFrameProps) {
  return (
    <AppShell me={me} heading={heading} width="full" subnav={<AdminSubnav me={me} />}>
      {children}
    </AppShell>
  )
}

function AdminSubnav({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const items = groupScreensFor('quan-tri', me.role)
  const current = items.find((path) => isUnder(pathname, path))

  return (
    <>
      <nav aria-label={t('admin.subnav')} className="hidden w-60 rounded-xl bg-panel p-2 lg:block">
        <ul className="flex flex-col gap-1">
          {items.map((path) => (
            <li key={path}>
              <Link
                to={path}
                aria-current={path === current ? 'page' : undefined}
                className={cn(
                  'flex min-h-11 items-center rounded-md px-3 py-1.5 text-sm leading-[1.25] font-medium text-slate',
                  'transition-[background-color,color] duration-(--m-out) ease-control motion-reduce:transition-none',
                  'not-aria-[current=page]:hover:bg-mist not-aria-[current=page]:hover:text-ink hover:duration-(--m-in)',
                  'aria-[current=page]:bg-mint aria-[current=page]:font-semibold aria-[current=page]:text-on-mint',
                )}
              >
                {t(SCREENS[path].titleKey)}
              </Link>
            </li>
          ))}
        </ul>
      </nav>

      <SelectField
        className="lg:hidden"
        label={t('admin.subnav')}
        hint={t('admin.subnavHint')}
        value={current ?? ''}
        onChange={(event) => void navigate({ to: event.target.value as ScreenPath })}
      >
        {items.map((path) => (
          <option key={path} value={path}>
            {t(SCREENS[path].titleKey)}
          </option>
        ))}
      </SelectField>
    </>
  )
}
