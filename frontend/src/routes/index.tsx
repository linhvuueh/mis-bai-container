import { queryOptions, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { getMeta } from '@/client'
import { Button } from '@/components/ui/button'
import { APP_TIME_ZONE, formatDateTime } from '@/lib/format'

const metaQuery = queryOptions({
  queryKey: ['meta'],
  queryFn: async () => {
    const { data } = await getMeta({ throwOnError: true })
    return data
  },
  // Máy chủ chưa sẵn sàng thì báo lỗi ngay sau một lần gọi (không chờ 3 lần thử lại);
  // người dùng tải lại bằng nút trên trang.
  retry: false,
})

export const Route = createFileRoute('/')({
  component: HomePage,
})

function HomePage() {
  const { t } = useTranslation()
  const { data, isPending, isError, isFetching, refetch } = useQuery(metaQuery)

  return (
    <main className="mx-auto flex min-h-svh max-w-2xl flex-col justify-center gap-8 px-4 py-12">
      <header className="flex flex-col gap-3">
        <p className="text-sm font-medium text-muted-foreground">{t('app.name')}</p>
        <h1 className="text-3xl font-semibold leading-tight">{t('home.heading')}</h1>
        <p className="leading-relaxed text-muted-foreground">{t('home.intro')}</p>
      </header>

      <section aria-labelledby="server-time-heading" className="flex flex-col gap-3">
        <h2 id="server-time-heading" className="text-base font-medium">
          {t('home.serverTime')}
        </h2>

        <div aria-live="polite" className="flex flex-col gap-2">
          {isPending && !isError && (
            <div>
              <div
                aria-hidden="true"
                className="h-9 w-64 rounded-md bg-muted motion-safe:animate-pulse"
              />
              <span className="sr-only">{t('home.loading')}</span>
            </div>
          )}

          {data && !isError && (
            <p className="flex flex-col gap-1">
              <time
                dateTime={data.server_now}
                className="text-3xl font-semibold tabular-nums leading-tight"
              >
                {formatDateTime(data.server_now)}
              </time>
              <span className="text-sm text-muted-foreground">
                {t('home.timeZoneNote', { timeZone: APP_TIME_ZONE })}
              </span>
            </p>
          )}

          {isError && (
            <p role="alert" className="leading-relaxed text-destructive">
              {t('home.error')}
            </p>
          )}
        </div>

        {(data || isError) && (
          <div>
            <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>
              {isFetching ? t('home.reloading') : t('home.reload')}
            </Button>
          </div>
        )}
      </section>
    </main>
  )
}
