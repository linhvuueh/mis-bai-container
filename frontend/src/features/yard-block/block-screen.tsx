import { useNavigate } from '@tanstack/react-router'
import { Columns3, Table2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { YardBlockSummaryOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Freshness } from '@/components/ui/freshness'
import { AppShell } from '@/features/shell/app-shell'
import { screenWidth } from '@/features/shell/screens'
import { X1 } from '@/features/shell/x1'
import { planBays } from '@/features/vessel-plans/rules'
import { BayStrip, BayStripSkeleton } from '@/features/yard-block/bay-strip'
import { BayTable } from '@/features/yard-block/bay-table'
import { YardBreadcrumb } from '@/features/yard-block/breadcrumb'
import { LoadError } from '@/features/yard-block/load-error'
import { highlightedPlan, usePlanMapState } from '@/features/yard-block/plan-highlight'
import { PlanNote } from '@/features/yard-block/plan-note'
import { isNotFound, useYardBlock } from '@/features/yard-block/queries'
import type { BlockSearch } from '@/features/yard-block/search'
import { HeatmapLegend } from '@/features/yard-overview/heatmap'
import { formatInteger, formatPercent } from '@/lib/format'
import type { Me } from '@/lib/me'

// D2 cấp 2 · Block (/bai/<mã>, UX-DR21). Bề mặt: Sơ đồ bãi · Chế độ: Vận hành · Núm 2/2/8 ·
// Theme: theo nút Sáng/Tối. Câu hỏi chính: bay nào của block đang đầy? Khối lớn nhất là dải bay
// (bay-strip.tsx), có dạng bảng cùng số liệu ("Xem dạng bảng", `xem-bay=bang` trong URL). Trên
// dải là tóm tắt block (ô đã dùng/tổng, %, khu) và dòng độ mới.
//
// Dữ liệu: GET /api/yard/blocks/{code}, poll 3 giây qua `usePolledQuery`. Lần đầu là skeleton; lần
// đầu lỗi là thông điệp kèm "Thử lại"; 404 (block không có trong bãi) là X1 "không tìm thấy". Màn
// chỉ đọc: không có nút ghi nào (Epic 4 thêm "Sửa tồn bãi", "Dời container").
//
// `?ke-hoach=KH-…` (story 6.2 phần B, plan-highlight.ts, plan-note.tsx): đọc kế hoạch một lần; kế
// hoạch chờ duyệt hay đã duyệt thì tô các bay của block có ô đích của kế hoạch và còn ô giữ chỗ
// (`data-plan`, ở cả dải bay và bảng bay), kèm dòng chú thích và link block khác.

export function BlockScreen({ me, code, search }: { me: Me; code: string; search: BlockSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/bai/$code' })
  const block = useYardBlock(code)
  const data = block.data
  const tableView = search['xem-bay'] === 'bang'
  const planState = usePlanMapState(search['ke-hoach'])
  const plan = highlightedPlan(planState)
  const planHighlight = plan ? { code: plan.code, bays: planBays(plan.items, code) } : undefined

  if (isNotFound(block.error)) return <X1 kind="notFound" me={me} />

  function toggleView() {
    void navigate({
      search: (previous) => ({ ...previous, 'xem-bay': tableView ? undefined : 'bang' }),
      resetScroll: false,
    })
  }

  return (
    <AppShell
      me={me}
      heading={t('yardBlock.heading', { code })}
      width={screenWidth('/bai')}
      breadcrumb={<YardBreadcrumb code={code} search={search} />}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <BlockSummary block={data?.block} />
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {data && (
            <Freshness
              updatedAt={block.updatedAt}
              stale={block.stale}
              refreshing={block.refreshing}
              onRefresh={block.refresh}
            />
          )}
          <Button variant="secondary" size="row" onClick={toggleView}>
            {tableView ? <Columns3 aria-hidden="true" className="size-4" /> : <Table2 aria-hidden="true" className="size-4" />}
            {tableView ? t('yardBlock.viewStrip') : t('yardBlock.viewTable')}
          </Button>
        </div>
      </div>

      <p role="status" className="sr-only">
        {block.loading ? t('yardBlock.loading') : ''}
      </p>

      {planState && <PlanNote state={planState} block={code} search={search} />}

      {block.error ? (
        <LoadError message={t('yardBlock.error')} error={block.error} retrying={block.refreshing} onRetry={block.refresh} />
      ) : tableView ? (
        <BayTable
          code={code}
          bays={data?.bays ?? []}
          search={search}
          loading={block.loading}
          busy={block.refreshing}
          plan={planHighlight}
        />
      ) : (
        <section aria-label={t('yardBlock.strip.heading')} className="flex flex-col gap-3">
          {data ? (
            <BayStrip
              code={code}
              bays={data.bays}
              search={search}
              busy={block.refreshing}
              plan={planHighlight}
            />
          ) : (
            <BayStripSkeleton />
          )}
          <HeatmapLegend filtered={false}>
            <p className="label flex items-center gap-1.5 text-muted-foreground" data-slot="bay-reserved-legend">
              <span aria-hidden="true" className="relative h-4 w-3 shrink-0 rounded-sm border border-muted-foreground bg-heatmap-0">
                <span className="absolute top-0.5 left-1/2 size-1.5 -translate-x-1/2 rounded-full bg-heatmap-ink-low" />
              </span>
              {t('yardBlock.strip.reservedLegend')}
            </p>
          </HeatmapLegend>
        </section>
      )}
    </AppShell>
  )
}

/** Tóm tắt block: ô đã dùng/tổng, lấp đầy, khu. Chưa có dữ liệu thì skeleton cùng hình. */
function BlockSummary({ block }: { block: YardBlockSummaryOut | undefined }) {
  const { t } = useTranslation()

  const items: { key: string; term: string; value: string | undefined }[] = [
    {
      key: 'slots',
      term: t('yardBlock.summary.slots'),
      value:
        block &&
        t('yardBlock.summary.slotsValue', {
          occupied: formatInteger(block.occupied),
          capacity: formatInteger(block.capacity),
        }),
    },
    { key: 'fill', term: t('yardBlock.summary.fill'), value: block && formatPercent(block.fill_percent) },
    {
      key: 'zone',
      term: t('yardBlock.summary.zone'),
      value:
        block &&
        (block.special_zone === 'NONE'
          ? t(`blocks.directions.${block.direction}`)
          : t('yardBlock.summary.zoneWithSpecial', {
              direction: t(`blocks.directions.${block.direction}`),
              zone: t(`blocks.zones.${block.special_zone}`),
            })),
    },
  ]

  return (
    <section aria-label={t('yardBlock.summary.label')} aria-busy={block === undefined || undefined} data-slot="block-summary">
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {items.map((item) => (
          <div key={item.key} className="flex flex-col">
            <dt className="label text-muted-foreground">{item.term}</dt>
            <dd className="body font-medium text-ink tabular-nums">
              {item.value ?? <span aria-hidden="true" className="my-1 block h-4 w-24 rounded-sm bg-mist motion-safe:animate-pulse" />}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
