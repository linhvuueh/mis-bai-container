import { Link } from '@tanstack/react-router'
import { ArrowLeft, OctagonX } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { BlockOverviewOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Freshness } from '@/components/ui/freshness'
import { AppShell } from '@/features/shell/app-shell'
import { screenWidth } from '@/features/shell/screens'
import { X1 } from '@/features/shell/x1'
import { useYardOverview } from '@/features/yard-overview/queries'
import { slotsText } from '@/features/yard-overview/rules'
import { hasFilters, type YardSearch } from '@/features/yard-overview/search'
import { toApiError } from '@/lib/errors'
import { formatInteger, formatPercent } from '@/lib/format'
import type { Me } from '@/lib/me'

// D2 · trang block (/bai/<mã>), khung tối giản của story 2.7: h1 "Block F5", link về D1 giữ
// nguyên bộ lọc và cách xem, thẻ tóm tắt của block lấy từ cùng GET /api/yard/overview (cùng
// mục cache với D1, cùng nhịp poll). Story 2.8 thay phần thân trang bằng dải bay và mặt cắt.
// Mã block không có trong bãi (máy chủ không trả) thì X1 "không tìm thấy".

export function BlockScreen({ me, code, search }: { me: Me; code: string; search: YardSearch }) {
  const { t } = useTranslation()
  const overview = useYardOverview(search)
  const block = overview.data?.blocks.find((item) => item.code === code)

  if (overview.data && !overview.switching && !block) return <X1 kind="notFound" me={me} />

  return (
    <AppShell me={me} heading={t('yardOverview.blockPage.heading', { code })} width={screenWidth('/bai')}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <Link
          to="/bai"
          search={search}
          className="body inline-flex min-h-11 items-center gap-1.5 rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          <ArrowLeft aria-hidden="true" className="size-4" />
          {t('yardOverview.blockPage.back')}
        </Link>
        {overview.data && (
          <Freshness
            updatedAt={overview.updatedAt}
            stale={overview.stale}
            refreshing={overview.refreshing}
            onRefresh={overview.refresh}
          />
        )}
      </div>

      <p role="status" className="sr-only">
        {overview.loading ? t('yardOverview.blockPage.loading') : ''}
      </p>

      {overview.error ? (
        <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
          <div className="flex flex-col gap-1">
            <p className="body flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
              <span>{t('yardOverview.blockPage.error')}</span>
            </p>
            <p className="body-sm text-pretty text-slate">{toApiError(overview.error).message}</p>
          </div>
          <Button variant="secondary" pending={overview.refreshing} onClick={overview.refresh}>
            {overview.refreshing ? t('yardOverview.retrying') : t('yardOverview.retry')}
          </Button>
        </div>
      ) : (
        <BlockSummary block={block} filtered={hasFilters(search)} />
      )}
    </AppShell>
  )
}

/** Thẻ tóm tắt: lấp đầy, ô đã dùng/tổng, bay cao nhất, khu, và số khớp lọc khi có lọc. Chưa có
 *  dữ liệu thì skeleton cùng hình. */
function BlockSummary({ block, filtered }: { block: BlockOverviewOut | undefined; filtered: boolean }) {
  const { t } = useTranslation()

  const rows: { key: string; term: string; value: string | undefined }[] = [
    { key: 'fill', term: t('yardOverview.blockPage.fill'), value: block && formatPercent(block.fill_percent) },
    { key: 'slots', term: t('yardOverview.blockPage.slots'), value: block && slotsText(t, block) },
    {
      key: 'max-bay',
      term: t('yardOverview.blockPage.maxBay'),
      value:
        block &&
        (block.max_bay === null
          ? t('yardOverview.table.none')
          : t('yardOverview.table.maxBay', {
              bay: block.max_bay,
              percent: formatPercent(block.max_bay_percent),
              occupied: formatInteger(block.max_bay_occupied),
            })),
    },
    {
      key: 'zone',
      term: t('yardOverview.blockPage.zone'),
      value:
        block &&
        (block.special_zone === 'NONE'
          ? t(`blocks.directions.${block.direction}`)
          : t('yardOverview.table.zoneWithSpecial', {
              direction: t(`blocks.directions.${block.direction}`),
              zone: t(`blocks.zones.${block.special_zone}`),
            })),
    },
  ]
  if (filtered) {
    rows.push({
      key: 'matching',
      term: t('yardOverview.blockPage.matching'),
      value: block && t('yardOverview.blockPage.matchingValue', { count: formatInteger(block.matching ?? 0) }),
    })
  }

  return (
    <section
      aria-label={t('yardOverview.blockPage.summary')}
      aria-busy={block === undefined || undefined}
      data-slot="block-summary"
      className="rounded-xl bg-panel p-4 sm:p-6"
    >
      <dl className="grid grid-cols-1 gap-x-8 gap-y-3 sm:grid-cols-[max-content_minmax(0,1fr)]">
        {rows.map((row) => (
          <div key={row.key} className="contents">
            <dt className="label text-muted-foreground sm:self-center">{row.term}</dt>
            <dd className="body text-ink tabular-nums">
              {row.value ?? <span aria-hidden="true" className="block h-4 w-32 rounded-sm bg-mist motion-safe:animate-pulse" />}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
