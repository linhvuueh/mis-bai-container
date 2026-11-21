import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, Link, Outlet, useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { useDocumentTitle } from '@/lib/document-title'

export interface RouterContext {
  queryClient: QueryClient
}

export const Route = createRootRouteWithContext<RouterContext>()({
  component: RootLayout,
  notFoundComponent: NotFound,
  errorComponent: RouteError,
})

function RootLayout() {
  const router = useRouter()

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

function NotFound() {
  const { t } = useTranslation()
  useDocumentTitle(t('notFound.pageTitle'))

  return (
    <main className="mx-auto flex min-h-svh max-w-2xl flex-col justify-center gap-4 px-4 py-12">
      <h1 className="heading">{t('notFound.heading')}</h1>
      <p>
        <Link to="/" className="font-medium underline decoration-1 underline-offset-3 hover:decoration-2">
          {t('notFound.backHome')}
        </Link>
      </p>
    </main>
  )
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
