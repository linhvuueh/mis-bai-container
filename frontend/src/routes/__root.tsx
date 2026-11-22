import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, Outlet, useRouter, useRouterState } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { NotFoundPage } from '@/features/shell/x1'
import { useDocumentTitle } from '@/lib/document-title'
import { useSessionEndRedirect } from '@/lib/session'
import { useThemeForPath } from '@/lib/theme'

export interface RouterContext {
  queryClient: QueryClient
}

export const Route = createRootRouteWithContext<RouterContext>()({
  component: RootLayout,
  // X1 bản "không tìm thấy" (src/features/shell/x1.tsx).
  notFoundComponent: NotFoundPage,
  errorComponent: RouteError,
})

function RootLayout() {
  const router = useRouter()
  // Đường dẫn của màn đang hiển thị (sau khi route tải xong): C2 ép sáng, màn khác theo
  // lựa chọn Sáng/Tối (src/lib/theme.ts).
  const pathname = useRouterState({
    select: (state) => (state.resolvedLocation ?? state.location).pathname,
  })
  useThemeForPath(pathname)
  // Phiên kết thúc (hết hạn vì không hoạt động, hoặc đăng xuất ở nơi khác): xóa cache rồi về
  // C2, kèm `?next=` và `het-phien=1` khi hết hạn (src/lib/session.ts).
  useSessionEndRedirect()

  // Trang được trình duyệt khôi phục từ bộ nhớ đệm khi bấm Back (bfcache): chạy lại
  // beforeLoad của các route để không hiện dữ liệu của phiên đã đăng xuất.
  useEffect(() => {
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) void router.invalidate()
    }
    window.addEventListener('pageshow', onPageShow)
    return () => window.removeEventListener('pageshow', onPageShow)
  }, [router])

  return <Outlet />
}

function RouteError() {
  const { t } = useTranslation()
  useDocumentTitle(t('routeError.pageTitle'))

  return (
    <main
      role="alert"
      className="mx-auto flex min-h-svh max-w-2xl flex-col justify-center gap-3 px-4 py-12"
    >
      <h1 className="heading">{t('routeError.heading')}</h1>
      <p className="body text-muted-foreground">{t('routeError.hint')}</p>
    </main>
  )
}
