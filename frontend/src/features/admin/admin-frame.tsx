import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { AppShell } from '@/features/shell/app-shell'
import { GroupSubnav } from '@/features/shell/group-subnav'
import type { Me } from '@/lib/me'

// Khung trang Quản trị (UX-DR7, UX-DR8; DESIGN.md subnav). Bề mặt: Vận hành, máy tính · Núm
// 2/2/8 · Theme: theo nút Sáng/Tối. Khung của vai trò (top bar, mục "Quản trị" đang chọn) với
// subnav dọc bên trái (src/features/shell/group-subnav.tsx: panel 240px, dưới 1024px thành ô chọn ở
// đầu trang). Chỉ hiện các mục vai trò xem được; mục đang chọn với mọi đường dẫn dưới mục (trang tạo,
// trang sửa). Đổi mục thì đổi URL, h1 của trang mới nhận focus (`useScreenHeading`).

interface AdminFrameProps {
  me: Me
  /** h1 của trang, cũng là `document.title`. */
  heading: string
  children: ReactNode
}

export function AdminFrame({ me, heading, children }: AdminFrameProps) {
  const { t } = useTranslation()
  return (
    <AppShell
      me={me}
      heading={heading}
      width="full"
      subnav={<GroupSubnav me={me} group="quan-tri" label={t('admin.subnav')} hint={t('admin.subnavHint')} />}
    >
      {children}
    </AppShell>
  )
}
