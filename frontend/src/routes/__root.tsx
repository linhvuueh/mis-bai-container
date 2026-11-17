import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, Link, Outlet } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

export interface RouterContext {
  queryClient: QueryClient
}

export const Route = createRootRouteWithContext<RouterContext>()({
  component: RootLayout,
  notFoundComponent: NotFound,
  errorComponent: RouteError,
})

function RootLayout() {
  const { t } = useTranslation()

  useEffect(() => {
    document.title = t('app.title')
  }, [t])

  return <Outlet />
}

function NotFound() {
  const { t } = useTranslation()

  return (
    <main className="mx-auto flex min-h-svh max-w-2xl flex-col justify-center gap-4 px-4 py-12">
      <h1 className="text-2xl font-semibold leading-tight">{t('notFound.heading')}</h1>
      <p>
        <Link to="/" className="text-primary underline underline-offset-4">
          {t('notFound.backHome')}
        </Link>
      </p>
    </main>
  )
}

function RouteError() {
  const { t } = useTranslation()

  return (
    <main
      role="alert"
      className="mx-auto flex min-h-svh max-w-2xl flex-col justify-center gap-3 px-4 py-12"
    >
      <h1 className="text-2xl font-semibold leading-tight">{t('routeError.heading')}</h1>
      <p className="leading-relaxed text-muted-foreground">{t('routeError.hint')}</p>
    </main>
  )
}
