import { Link } from '@tanstack/react-router'
import { ArrowRight } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { DashboardOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { HourlyChart } from '@/features/dashboard/hourly-chart'
import { KpiCards } from '@/features/dashboard/kpi-cards'
import { useDashboard } from '@/features/dashboard/queries'
import { OrdersByStatus, YardFill } from '@/features/dashboard/yard-fill'
import { BLOCK_SIDES, sideCodes } from '@/features/blocks/rules'
import { ReportSubnav } from '@/features/kpi-report/report-subnav'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { HeatmapLegend, YardHeatmap } from '@/features/yard-overview/heatmap'
import { formatDayMonth, formatTime } from '@/lib/format'
import type { Me } from '@/lib/me'

// S1 · Dashboard vận hành (FR-19, UX-DR64; story 8.2), màn đầu của Quản lý và mục "Báo cáo" của Điều
// độ/Quản trị. Bề mặt: Dashboard · Chế độ: Vận hành · Núm 2/2/7 · Theme: theo nút Sáng/Tối. Câu hỏi
// chính: hôm qua (và hôm nay tới giờ) vận hành tốt hay kém, vì sao? Khối lớn nhất là thẻ KPI hôm nay kèm
// hôm qua (cả ngày); sau đó biểu đồ "Nâng hạ theo giờ" và lệnh theo trạng thái (trái), heatmap thu nhỏ
// dùng lại component D1 (phải, từ 1280px); cuối là tồn bãi theo khu, block.
//
// Dữ liệu: GET /api/reports/dashboard (một lần gọi, cùng hàm KPI với S2), poll 3 giây (queries.ts), dòng
// độ mới "Cập nhật n giây trước" + "Làm mới" ở góc; poll lỗi quá 15 giây thì `chip-warning` dữ liệu cũ,
// vẫn giữ số cũ. Cờ `simulated` thì chip "Có dữ liệu giả lập" cạnh h1. Lần đầu là skeleton đúng hình;
// lần đầu lỗi là thông điệp kèm "Thử lại". Màn chỉ đọc: chỉ có link ("Mở báo cáo", "Mở block", bấm
// block) và nút làm mới, không có nút thao tác nghiệp vụ. Subnav nhóm "Báo cáo" (S1, S2; story 8.3) ở
// cột trái từ 1024px.

export function DashboardScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const dashboard = useDashboard()
  const data = dashboard.data

  return (
    <AppShell
      me={me}
      heading={t(SCREENS['/bao-cao'].titleKey)}
      width={screenWidth('/bao-cao')}
      subnav={<ReportSubnav me={me} />}
      headingAside={
        data?.simulated ? (
          <Chip variant="warning">
            {t('dashboard.simulated')}
          </Chip>
        ) : undefined
      }
    >
      <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p className="body-sm text-slate tabular-nums" data-slot="dashboard-period">
          {data
            ? t('dashboard.period', {
                from: formatTime(data.today.start),
                to: formatTime(data.generated_at),
                day: formatDayMonth(data.today.start),
                yesterday: formatDayMonth(data.yesterday.start),
              })
            : ''}
        </p>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {data && (
            <Freshness
              updatedAt={dashboard.updatedAt}
              stale={dashboard.stale}
              refreshing={dashboard.refreshing}
              onRefresh={dashboard.refresh}
            />
          )}
          <Button variant="secondary" size="row" asChild>
            <Link to="/bao-cao/kpi">
              {t('dashboard.openReport')}
              <ArrowRight aria-hidden="true" className="size-4" />
            </Link>
          </Button>
        </div>
      </div>

      <p role="status" className="sr-only">
        {dashboard.loading ? t('dashboard.loading') : ''}
      </p>

      {dashboard.error ? (
        <LoadError
          message={t('dashboard.error')}
          error={dashboard.error}
          retrying={dashboard.refreshing}
          onRetry={dashboard.refresh}
        />
      ) : data ? (
        <DashboardBody data={data} />
      ) : (
        <DashboardSkeleton />
      )}
    </AppShell>
  )
}

function DashboardBody({ data }: { data: DashboardOut }) {
  const { t } = useTranslation()
  const mapHeadingId = useId()

  return (
    <div className="flex flex-col gap-6">
      <KpiCards today={data.kpis_today} yesterday={data.kpis_yesterday} />

      <div className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_minmax(0,26rem)] xl:items-start">
        <div className="flex min-w-0 flex-col gap-4">
          <HourlyChart today={data.hourly_today} yesterday={data.hourly_yesterday} />
          <OrdersByStatus kpis={data.kpis_today} />
        </div>
        {data.blocks.length > 0 && (
          <section aria-labelledby={mapHeadingId} className="flex min-w-0 flex-col gap-3">
            <h2 id={mapHeadingId} className="title">
              {t('dashboard.map.heading')}
            </h2>
            <YardHeatmap blocks={data.blocks} search={{}} compact />
            <HeatmapLegend filtered={false} />
          </section>
        )}
      </div>

      <YardFill blocks={data.blocks} zones={data.zones} />
    </div>
  )
}

/** Skeleton đúng hình lần tải đầu: 6 thẻ KPI, khối biểu đồ, heatmap thu nhỏ 2 cột × 12 ô. */
function DashboardSkeleton() {
  return (
    <div aria-hidden="true" data-slot="dashboard-skeleton" className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <span className="h-6 w-40 rounded-sm bg-panel" />
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }, (_, index) => (
            <span key={index} className="flex h-40 flex-col gap-3 rounded-xl bg-panel p-4">
              <span className="h-4 w-2/3 rounded-sm bg-mist motion-safe:animate-pulse" />
              <span className="h-8 w-1/3 rounded-sm bg-mist motion-safe:animate-pulse" />
              <span className="mt-auto h-4 w-1/2 rounded-sm bg-mist motion-safe:animate-pulse" />
            </span>
          ))}
        </div>
      </div>
      <div className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]">
        <span className="h-80 rounded-xl bg-panel p-4">
          <span className="block h-full rounded-sm bg-mist motion-safe:animate-pulse" />
        </span>
        <span className="grid grid-cols-2 gap-3 rounded-xl bg-panel p-3">
          {BLOCK_SIDES.map((side) => (
            <span key={side} className="flex flex-col gap-1">
              {sideCodes(side).map((code) => (
                <span key={code} className="h-[30px] rounded-sm bg-mist motion-safe:animate-pulse" />
              ))}
            </span>
          ))}
        </span>
      </div>
    </div>
  )
}
