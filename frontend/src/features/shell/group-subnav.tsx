import { Link, useNavigate, useRouterState } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { SelectField } from '@/components/ui/select-field'
import { groupScreensFor, isUnder, SCREENS, type NavGroup, type ScreenPath } from '@/features/shell/screens'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// Subnav của một nhóm màn (UX-DR7, UX-DR8; DESIGN.md subnav), dùng cho "Quản trị"
// (src/features/admin/admin-frame.tsx) và "Báo cáo" (S1, S2; story 8.3 phần A), đặt qua `AppShell subnav=`.
// Từ 1024px là cột dọc: panel 240px bo 16px đệm 8px, mục cao 44px bo 8px chữ slate 14px, hover nền mist,
// mục đang chọn nền mint chữ đen 600 và `aria-current="page"`, không icon. Dưới 1024px là ô chọn ở đầu
// trang. Chỉ hiện các mục vai trò xem được (`groupScreensFor`). Mục đang chọn là mục có đường dẫn dài nhất
// chứa đường dẫn hiện tại (trang tạo, trang sửa của một mục; `/bao-cao/kpi` không làm `/bao-cao` sáng).

export function GroupSubnav({ me, group, label, hint }: { me: Me; group: NavGroup; label: string; hint: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const items = groupScreensFor(group, me.role)
  const current = items
    .filter((path) => isUnder(pathname, path))
    .reduce<ScreenPath | undefined>((best, path) => (best && best.length >= path.length ? best : path), undefined)

  return (
    <>
      <nav aria-label={label} className="hidden w-60 rounded-xl bg-panel p-2 lg:block">
        <ul className="flex flex-col gap-1">
          {items.map((path) => (
            <li key={path}>
              <Link
                to={path}
                // Router tự đặt aria-current cho mọi trang con của `to` (vd. /bao-cao khi ở /bao-cao/kpi): tắt,
                // mục đang chọn là mục khớp dài nhất ở trên.
                activeOptions={{ exact: true }}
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
        label={label}
        hint={hint}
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
