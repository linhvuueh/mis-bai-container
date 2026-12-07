import { Link, useNavigate } from '@tanstack/react-router'
import { Map as MapIcon, OctagonX, Table2 } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { YardOverviewOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Freshness } from '@/components/ui/freshness'
import { LOAD_DEFAULT_BLOCKS } from '@/features/blocks/rules'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { AttentionPanel } from '@/features/yard-overview/attention-panel'
import { HeatmapLegend, HeatmapSkeleton, YardHeatmap } from '@/features/yard-overview/heatmap'
import { OverviewFilters } from '@/features/yard-overview/overview-filters'
import { OverviewTable } from '@/features/yard-overview/overview-table'
import { useYardOverview } from '@/features/yard-overview/queries'
import { hasFilters, type YardSearch } from '@/features/yard-overview/search'
import { toApiError } from '@/lib/errors'
import { formatInteger, formatPercent } from '@/lib/format'
import type { Me } from '@/lib/me'

// D1 · Tổng quan bãi (FR-09, UX-DR20, UX-DR27, UX-DR52), màn đầu của Điều độ/Quản trị (Quản lý vào
// S1 từ story 8.2, vẫn mở D1 qua menu). Bề mặt: Sơ đồ bãi · Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút
// Sáng/Tối. Câu hỏi chính: bãi đang đầy ở đâu, chỗ nào có vấn đề? Khối lớn nhất là heatmap 24
// block theo layout TCTT (heatmap.tsx); bên phải (từ 1280px, hẹp hơn thì bên dưới) là cột "Cần
// xử lý" 360px (attention-panel.tsx, story 4.7 phần C).
//
// Dữ liệu: GET /api/yard/overview, poll 3 giây qua `usePolledQuery` (src/lib/polled-query.ts),
// dòng độ mới "Cập nhật n giây trước" + "Làm mới" (src/components/ui/freshness.tsx). Bộ lọc tàu,
// POD, loại hàng và cách xem (sơ đồ/bảng) nằm trong URL (search.ts).
//
// Trạng thái: lần đầu là skeleton; lần đầu lỗi là thông điệp kèm "Thử lại"; poll lỗi thì giữ dữ
// liệu cũ, quá 15 giây dòng độ mới chuyển "Dữ liệu có thể đã cũ"; đổi lọc thì giữ số cũ với
// `aria-busy` tới khi số mới về; bãi chưa có block thì báo, kèm link sang D9 nếu được nạp cấu
// hình. Màn chỉ đọc: Quản lý thấy y hệt Điều độ/Quản trị, trừ nút "Chọn ô mới" của cột "Cần xử lý"
// (mở trang ghi riêng, chỉ Điều độ/Quản trị).

export function YardOverviewScreen({ me, search }: { me: Me; search: YardSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/bai' })
  const mapHeadingId = useId()
  const overview = useYardOverview(search)
  const data = overview.data
  const filtered = hasFilters(search)
  const tableView = search.xem === 'bang'
  // Bãi chưa có block: không có gì để lọc, đổi cách xem hay tóm tắt theo khu.
  const emptyYard = data !== undefined && data.blocks.length === 0

  /** Đổi search từ search mới nhất của router (không từ prop có thể chưa kịp cập nhật). */
  function changeSearch(update: (previous: YardSearch) => YardSearch) {
    void navigate({ to: '/bai', search: (previous) => update(previous) })
  }

  return (
    <AppShell me={me} heading={t(SCREENS['/bai'].titleKey)} width={screenWidth('/bai')}>
      <div className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_360px] xl:items-start">
        <section aria-labelledby={mapHeadingId} className="flex min-w-0 flex-col gap-3">
          <h2 id={mapHeadingId} className="sr-only">
            {t('yardOverview.map.heading')}
          </h2>

          {!emptyYard && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <OverviewFilters
                search={search}
                options={data?.options}
                optionsError={Boolean(overview.error)}
                onChange={changeSearch}
              />
              <Button
                variant="secondary"
                size="row"
                className="ml-auto"
                onClick={() => changeSearch((previous) => ({ ...previous, xem: tableView ? undefined : 'bang' }))}
              >
                {tableView ? <MapIcon aria-hidden="true" className="size-4" /> : <Table2 aria-hidden="true" className="size-4" />}
                {tableView ? t('yardOverview.viewMap') : t('yardOverview.viewTable')}
              </Button>
            </div>
          )}

          <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
            {data && !emptyYard ? <ZoneSummary overview={data} filtered={filtered} /> : <span />}
            {data && (
              <Freshness
                updatedAt={overview.updatedAt}
                stale={overview.stale}
                refreshing={overview.refreshing}
                onRefresh={overview.refresh}
              />
            )}
          </div>

          <p role="status" className="sr-only">
            {overview.loading ? t('yardOverview.loading') : overview.switching ? t('yardOverview.switching') : ''}
          </p>

          {overview.error ? (
            <LoadError error={overview.error} retrying={overview.refreshing} onRetry={overview.refresh} />
          ) : emptyYard ? (
            <EmptyYard me={me} />
          ) : tableView ? (
            <OverviewTable
              blocks={data?.blocks ?? []}
              search={search}
              filtered={filtered}
              loading={overview.loading}
              busy={overview.switching}
            />
          ) : (
            <>
              {data ? <YardHeatmap blocks={data.blocks} search={search} busy={overview.switching} /> : <HeatmapSkeleton />}
              <HeatmapLegend filtered={filtered} />
            </>
          )}
        </section>

        <AttentionPanel me={me} />
      </div>
    </AppShell>
  )
}

/** Dòng tóm tắt trên heatmap: "Khu F x% · Khu H y%", có lọc thì thêm tổng số container khớp. */
function ZoneSummary({ overview, filtered }: { overview: YardOverviewOut; filtered: boolean }) {
  const { t } = useTranslation()
  const matching = overview.blocks.reduce((sum, block) => sum + (block.matching ?? 0), 0)

  return (
    <p data-slot="zone-summary" className="body-sm font-medium text-ink tabular-nums">
      {t('yardOverview.zones', {
        f: formatPercent(overview.zones.F.fill_percent),
        h: formatPercent(overview.zones.H.fill_percent),
      })}
      {filtered && (
        <span className="font-normal text-slate">
          {t('yardOverview.matchingTotal', { count: formatInteger(matching) })}
        </span>
      )}
    </p>
  )
}

/** Lần tải đầu lỗi: thông điệp kèm "Thử lại" (tải lại không gắn header poll). */
function LoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()

  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('yardOverview.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('yardOverview.retrying') : t('yardOverview.retry')}
      </Button>
    </div>
  )
}

/** Bãi chưa có block: báo (vùng status chỉ chứa câu báo), và chỉ đường sang D9 cho tài khoản được
 *  nạp cấu hình mặc định (link nằm ngoài vùng status). */
function EmptyYard({ me }: { me: Me }) {
  const { t } = useTranslation()
  const canLoad = me.permissions.includes(LOAD_DEFAULT_BLOCKS)

  return (
    <div className="flex flex-col items-start gap-2 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="body text-pretty text-slate">
        {t('yardOverview.empty')}
      </p>
      {canLoad && (
        <Link
          to="/quan-tri/cau-hinh-bai"
          className="body inline-flex min-h-11 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {t('yardOverview.toBlocks')}
        </Link>
      )}
    </div>
  )
}
