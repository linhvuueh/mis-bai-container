import { useNavigate } from '@tanstack/react-router'
import { useEffect, useId, useMemo } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner } from '@/components/ui/banner'
import { Freshness } from '@/components/ui/freshness'
import { AppShell } from '@/features/shell/app-shell'
import { screenWidth } from '@/features/shell/screens'
import { X1 } from '@/features/shell/x1'
import { planOrderCodes, planSlotCodes } from '@/features/vessel-plans/rules'
import { BaySection, CellBadge } from '@/features/yard-block/bay-section'
import { YardBreadcrumb } from '@/features/yard-block/breadcrumb'
import { CellPanel } from '@/features/yard-block/cell-panel'
import { LoadError } from '@/features/yard-block/load-error'
import { highlightedPlan, usePlanMapState } from '@/features/yard-block/plan-highlight'
import { PlanNote } from '@/features/yard-block/plan-note'
import { isNotFound, useYardBay } from '@/features/yard-block/queries'
import { buildSection, cellAt, sectionCounts, type Section } from '@/features/yard-block/rules'
import { cellInGrid, cellParam, parseCell, type BlockSearch, type CellPosition } from '@/features/yard-block/search'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'

// D2 cấp 3 · Mặt cắt bay (/bai/<mã>/<bay>, UX-DR22, UX-DR53). Bề mặt: Sơ đồ bãi · Chế độ: Vận hành
// · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: container nào nằm ở ô nào của bay, có bị
// giữ không? Khối lớn nhất là mặt cắt (bay-section.tsx); panel ô (cell-panel.tsx) 380px bên phải
// từ 1280px, hẹp hơn thì nằm dưới lưới. Ô đang chọn nằm trong URL (`?o=row-tier`), giữ nguyên qua
// các lần poll; ô đó vừa trống thì panel ghi "Ô trống".
//
// Dữ liệu: GET /api/yard/blocks/{code}/bays/{bay}, poll 3 giây qua `usePolledQuery`. Lần đầu lỗi
// là thông điệp kèm "Thử lại"; 404 (block không có, bay ngoài 1..bays) là X1 "không tìm thấy".
// Claim trùng ô, ngoài lưới hay container lơ lửng (chốt phòng thủ, rules.ts `buildSection`) thì
// không vẽ, ghi lỗi console và hiện `banner-warning`; vòng poll tải lại sau 3 giây.
//
// `?ke-hoach=KH-…` (story 6.2 phần B, plan-highlight.ts, plan-note.tsx): đọc kế hoạch một lần; kế
// hoạch chờ duyệt hay đã duyệt thì tô các ô đích của kế hoạch đang giữ chỗ cho chính lệnh của kế hoạch
// (`data-plan`), kèm dòng chú thích và link block khác còn ô đích của kế hoạch.

export function BayScreen({ me, code, bay, search }: { me: Me; code: string; bay: number; search: BlockSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/bai/$code/$bay' })
  const headingId = useId()
  const query = useYardBay(code, bay)
  const data = query.data
  const section = useMemo(() => (data ? buildSection(data) : null), [data])
  const problems = section?.problems ?? []
  const problemKey = problems.map((problem) => `${problem.kind}:${problem.code}`).join('|')
  const planState = usePlanMapState(search['ke-hoach'])
  const plan = highlightedPlan(planState)
  const planHighlight = plan
    ? { code: plan.code, slots: planSlotCodes(plan.items, code, bay), orders: planOrderCodes(plan.items) }
    : undefined

  // Ghi lỗi console một lần cho mỗi tập lỗi (không lặp lại ở mỗi lần poll cùng dữ liệu).
  useEffect(() => {
    if (!problemKey) return
    for (const entry of problemKey.split('|')) {
      console.error(`Mặt cắt ${code}-${bay}: bỏ claim không vẽ được (${entry}).`)
    }
  }, [problemKey, code, bay])

  if (isNotFound(query.error)) return <X1 kind="notFound" me={me} />

  const requested = parseCell(search.o)
  const selected: CellPosition | null =
    requested && section && cellInGrid(requested, section.rows, section.tiers) ? requested : null

  function select(position: CellPosition) {
    void navigate({ search: (previous) => ({ ...previous, o: cellParam(position) }), replace: true, resetScroll: false })
  }

  return (
    <AppShell
      me={me}
      heading={t('yardBlock.headingBay', { code, bay })}
      width={screenWidth('/bai')}
      breadcrumb={<YardBreadcrumb code={code} bay={bay} search={search} />}
    >
      <div className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_380px] xl:items-start">
        <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-3">
          <h2 id={headingId} className="sr-only">
            {t('yardBlock.section.heading', { bay })}
          </h2>
          <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
            {section ? <SectionCounts section={section} /> : <span />}
            {data && (
              <Freshness
                updatedAt={query.updatedAt}
                stale={query.stale}
                refreshing={query.refreshing}
                onRefresh={query.refresh}
              />
            )}
          </div>

          <p role="status" className="sr-only">
            {query.loading ? t('yardBlock.section.loading') : ''}
          </p>

          {planState && <PlanNote state={planState} block={code} search={search} />}

          {problems.length > 0 && <Banner variant="warning">{t('yardBlock.section.mismatch')}</Banner>}

          {query.error ? (
            <LoadError
              message={t('yardBlock.section.error')}
              error={query.error}
              retrying={query.refreshing}
              onRetry={query.refresh}
            />
          ) : section ? (
            <>
              <BaySection
                section={section}
                code={code}
                bay={bay}
                selected={selected}
                onSelect={select}
                busy={query.refreshing}
                plan={planHighlight}
              />
              <SectionLegend />
            </>
          ) : (
            <SectionSkeleton />
          )}
        </section>

        {!query.error && (
          <CellPanel
            me={me}
            code={code}
            bay={bay}
            cell={section && selected ? cellAt(section, selected) : null}
            loading={section === null && requested !== null}
          />
        )}
      </div>
    </AppShell>
  )
}

/** "22/24 ô có container · 2 ô giữ chỗ", đếm trên lưới đã dựng. */
function SectionCounts({ section }: { section: Section }) {
  const { t } = useTranslation()
  const { occupied, reserved, capacity } = sectionCounts(section)

  return (
    <p data-slot="section-counts" className="body-sm font-medium text-ink tabular-nums">
      {t('yardBlock.section.counts', { occupied: formatInteger(occupied), capacity: formatInteger(capacity) })}
      {reserved > 0 && (
        <span className="font-normal text-slate">
          {t('yardBlock.section.countsReserved', { count: formatInteger(reserved) })}
        </span>
      )}
    </p>
  )
}

/** Chú giải trạng thái ô, luôn hiện cùng mặt cắt. */
function SectionLegend() {
  const { t } = useTranslation()
  const swatch = 'h-5 w-7 shrink-0 rounded-sm'

  return (
    <ul aria-label={t('yardBlock.section.legend.label')} className="flex flex-wrap items-center gap-x-4 gap-y-2" data-slot="section-legend">
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} bg-slot-occupied dark:border dark:border-muted-foreground`} />
        {t('yardBlock.section.legend.occupied')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} border border-muted-foreground bg-mist`} />
        {t('yardBlock.section.legend.empty')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} slot-hatch border-[1.5px] border-dashed border-slot-reserved-border`} />
        {t('yardBlock.section.legend.reserved')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <CellBadge kind="blocked" />
        {t('yardBlock.section.legend.held')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <CellBadge kind="warning" />
        {t('yardBlock.section.legend.warning')}
      </li>
    </ul>
  )
}

/** Skeleton đúng hình mặt cắt 6 × 4 cho lần tải đầu. */
function SectionSkeleton() {
  return (
    <div aria-hidden="true" className="max-w-full overflow-x-auto rounded-xl bg-panel" data-slot="bay-section-skeleton">
      <div className="grid w-max min-w-full grid-cols-[36px_repeat(6,minmax(64px,96px))] gap-1.5 p-4 pt-5">
        {Array.from({ length: 35 }, (_, index) =>
          index % 7 === 0 ? (
            <span key={index} />
          ) : (
            <span key={index} className="h-[58px] rounded-md bg-mist motion-safe:animate-pulse" />
          ),
        )}
      </div>
    </div>
  )
}
