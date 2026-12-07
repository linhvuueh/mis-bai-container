import { useTranslation } from 'react-i18next'

import { AppShell } from '@/features/shell/app-shell'
import { EmptyState } from '@/features/shell/empty-state'
import { SCREENS, screenWidth, type ScreenPath } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { X1 } from '@/features/shell/x1'
import type { Me } from '@/lib/me'

interface HomeScreenProps {
  path: ScreenPath
  /** Kết quả của `guardScreen(path)` trong `beforeLoad` của route. */
  me: Me
  allowed: boolean
  /** h1 khác h1 của màn `path` (trang con giữ chỗ, vd. /bao-cao/kpi). */
  heading?: string
  /** Câu của trạng thái trống thay câu chung. */
  message?: string
}

/** Màn đầu của một vai trò (K1, màn đầu GATE, R1, D1, S1) trong khung của vai trò, với trạng
 *  thái trống cho tới khi epic dựng màn thật; cũng là trang giữ chỗ của màn chưa dựng (S2). Vai trò
 *  khác mở thì thấy X1 "không có quyền". */
export function HomeScreen({ path, me, allowed, heading, message }: HomeScreenProps) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'

  if (!allowed) return <X1 kind="forbidden" me={me} />

  return (
    <AppShell me={me} heading={heading ?? t(SCREENS[path].titleKey)} width={screenWidth(path)}>
      <EmptyState field={field} message={message} />
    </AppShell>
  )
}
