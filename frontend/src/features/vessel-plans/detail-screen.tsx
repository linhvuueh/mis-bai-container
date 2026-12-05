import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronLeft, Map as MapIcon } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { getVesselPlan, type VesselPlanDetailOut, type VesselPlanItemOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { forgetPlanForMap, vesselPlanKeys } from '@/features/vessel-plans/queries'
import {
  isPlanFinal,
  isPlanHighlightable,
  mapBlock,
  planStatusChip,
  type PlanStatusFilter,
} from '@/features/vessel-plans/rules'
import { sourceChip, statusChip } from '@/features/work-orders/queue'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'

// D3 · Kế hoạch tàu, chi tiết (/ke-hoach-tau/<mã KH>; FR-12(a), FR-10, UX-DR8/24/52/53/54; story 6.2 phần
// B), trang con của D3. Câu hỏi chính (EXPERIENCE.md): duyệt được cả lô chưa, dòng nào cần sửa? Khối lớn
// nhất là bảng lệnh. Chỉ xem: sửa dòng, tính lại, hủy, duyệt ở story 6.3/6.4.
//
// - Đầu trang: mã (h1 `font-mono`), chuyến, trạng thái. Đang COMPUTING: chip `in-progress` "Đang tạo gợi ý
//   vị trí…" kèm dòng "Tối đa 120 giây"; quá hạn job (`job_deadline` trước giờ máy chủ) thì dòng đổi thành
//   "Đã quá 120 giây, MIS đang áp dụng luật dự phòng…".
// - Đọc GET /api/vessel-plans/{code} qua `usePolledQuery` (3 giây); kế hoạch đã hủy hay đã bị thay thì
//   thôi poll (dòng độ mới ghi "Đã tạm dừng cập nhật"; "Làm mới" vẫn dùng được). Poll lỗi thì giữ dữ liệu
//   cũ, dòng độ mới báo cũ.
// - `fallback_used`: `banner-info` "Bộ tối ưu không trả kết quả trong 120 giây. Kế hoạch dùng luật dự
//   phòng."
// - Thanh tóm tắt: Số lệnh, Đã sửa tay, Nguồn dự phòng, Cảnh báo.
// - Bảng lệnh theo thứ tự máy chủ trả: mã lệnh, loại, container, ô đích ("—" khi chưa có), nguồn (chip
//   nguồn như D5), trạng thái lệnh, vấn đề (chip chặn với câu của máy chủ). Không có lệnh nào: "Kế hoạch
//   chưa có lệnh nào.".
// - "Xem trên sơ đồ bãi" (chỉ khi kế hoạch chờ duyệt hay đã duyệt và có ô đích): mở D2 ở block có nhiều ô
//   đích nhất, `?ke-hoach=<mã>` để D2 tô các bay và ô giữ chỗ của kế hoạch. Bấm thì bỏ bản kế hoạch D2 đã
//   đọc trước đó, để D2 đọc bản mới.
// - 404: "Không tìm thấy kế hoạch này." kèm link về danh sách. Lỗi khác lần đầu: câu lỗi kèm "Thử lại".

export function VesselPlanDetailScreen({ me, code, filter }: { me: Me; code: string; filter: PlanStatusFilter | undefined }) {
  const { t } = useTranslation()
  // Kế hoạch đã hủy hay đã bị thay thì thôi poll (không đổi nữa); "Làm mới" vẫn tải lại.
  const [final, setFinal] = useState(false)
  const plan = usePolledQuery<VesselPlanDetailOut>({
    queryKey: vesselPlanKeys.detail(code),
    queryFn: (request) => unwrap(getVesselPlan({ path: { code }, ...request })),
    paused: final,
  })
  if (plan.data && isPlanFinal(plan.data.status) && !final) setFinal(true)
  const loadError = plan.error ? toApiError(plan.error) : null
  const notFound = loadError?.status === 404

  return (
    <AppShell
      me={me}
      heading={plan.data?.code ?? code}
      headingClassName="font-mono"
      width={screenWidth('/ke-hoach-tau')}
      breadcrumb={<BackLink filter={filter} />}
    >
      {notFound ? (
        <div role="status" className="flex flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-ink">{t('vesselPlans.detail.notFound')}</p>
          <Button asChild variant="secondary">
            <Link to="/ke-hoach-tau" search={{ 'trang-thai': filter }}>
              {t('vesselPlans.detail.backToList')}
            </Link>
          </Button>
        </div>
      ) : plan.data ? (
        <PlanDetail
          plan={plan.data}
          freshness={
            <Freshness
              updatedAt={plan.updatedAt}
              stale={plan.stale}
              refreshing={plan.refreshing}
              onRefresh={plan.refresh}
              paused={final}
            />
          }
        />
      ) : loadError ? (
        <LoadError message={t('vesselPlans.detail.loadError')} error={plan.error} retrying={plan.refreshing} onRetry={plan.refresh} />
      ) : (
        <DetailSkeleton />
      )}
    </AppShell>
  )
}

/** Link nhỏ trên h1 về danh sách D3, giữ bộ lọc. */
function BackLink({ filter }: { filter: PlanStatusFilter | undefined }) {
  const { t } = useTranslation()
  return (
    <Link
      to="/ke-hoach-tau"
      search={{ 'trang-thai': filter }}
      className="body-sm -ml-1 inline-flex min-h-11 items-center gap-1 self-start rounded-md pr-2 font-medium text-slate no-underline hover:text-ink"
    >
      <ChevronLeft aria-hidden="true" className="size-5" />
      {t(SCREENS['/ke-hoach-tau'].titleKey)}
    </Link>
  )
}

function PlanDetail({ plan, freshness }: { plan: VesselPlanDetailOut; freshness: ReactNode }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const now = useServerNow()
  const computing = plan.status === 'COMPUTING'
  const deadline = plan.job_deadline ? Date.parse(plan.job_deadline) : Number.NaN
  const overdue = computing && Number.isFinite(deadline) && deadline < now
  const block = isPlanHighlightable(plan.status) ? mapBlock(plan.items) : null

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <section aria-label={t('vesselPlans.detail.headerLabel')} className="flex flex-col items-start gap-2">
          <p data-slot="plan-visit" className="body font-medium text-ink">
            {t('vesselPlans.detail.visit', { visit: plan.visit_code })}
          </p>
          {computing ? (
            <div data-slot="plan-computing" className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <Chip variant="in-progress">{t('vesselPlans.detail.computing')}</Chip>
              <span data-slot="plan-computing-limit" className="body-sm text-slate">
                {overdue ? t('vesselPlans.detail.computingOverdue') : t('vesselPlans.detail.computingLimit')}
              </span>
            </div>
          ) : (
            <span data-slot="plan-status" data-status={plan.status}>
              <Chip variant={planStatusChip(plan.status)}>{plan.status_label}</Chip>
            </span>
          )}
        </section>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {freshness}
          {block !== null && (
            <Button asChild variant="secondary" size="row">
              <Link
                to="/bai/$code"
                params={{ code: block }}
                search={{ 'ke-hoach': plan.code }}
                data-slot="plan-map-link"
                onClick={() => forgetPlanForMap(queryClient, plan.code)}
              >
                <MapIcon aria-hidden="true" className="size-4" />
                {t('vesselPlans.detail.viewOnMap')}
              </Link>
            </Button>
          )}
        </div>
      </div>

      {plan.fallback_used && (
        <Banner variant="info" data-slot="plan-fallback">
          {t('vesselPlans.detail.fallback')}
        </Banner>
      )}

      <SummaryBar plan={plan} />

      <ItemsTable items={plan.items} />
    </div>
  )
}

/** Thanh tóm tắt (EXPERIENCE.md "Thanh tóm tắt duyệt"): số lệnh, số dòng sửa tay, số dòng dự phòng, số
 *  cảnh báo. */
function SummaryBar({ plan }: { plan: VesselPlanDetailOut }) {
  const { t } = useTranslation()
  const items = [
    { key: 'orders', term: t('vesselPlans.summary.orders'), value: plan.summary.order_count },
    { key: 'edited', term: t('vesselPlans.summary.edited'), value: plan.summary.edited_count },
    { key: 'fallback', term: t('vesselPlans.summary.fallback'), value: plan.summary.fallback_count },
    { key: 'warnings', term: t('vesselPlans.summary.warnings'), value: plan.summary.warning_count },
  ]
  return (
    <section aria-label={t('vesselPlans.summary.label')} data-slot="plan-summary" className="rounded-xl bg-panel p-4">
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {items.map((item) => (
          <div key={item.key} data-slot={`summary-${item.key}`} className="flex flex-col">
            <dt className="label text-muted-foreground">{item.term}</dt>
            <dd className="body font-medium text-ink tabular-nums">{formatInteger(item.value)}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function ItemsTable({ items }: { items: readonly VesselPlanItemOut[] }) {
  const { t } = useTranslation()
  if (items.length === 0) {
    return (
      <p data-slot="plan-items-empty" className="body rounded-xl bg-panel p-4 text-pretty text-slate">
        {t('vesselPlans.items.empty')}
      </p>
    )
  }

  const columns: DataTableColumn<VesselPlanItemOut>[] = [
    {
      id: 'code',
      header: t('vesselPlans.items.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="item-code" className="mono-id text-ink">
          {row.code}
        </span>
      ),
    },
    { id: 'kind', header: t('vesselPlans.items.columns.kind'), className: 'whitespace-nowrap', cell: (row) => row.kind_label },
    {
      id: 'container',
      header: t('vesselPlans.items.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="item-container" className="mono-id text-ink">
          {row.container.number_display}
        </span>
      ),
    },
    {
      id: 'target',
      header: t('vesselPlans.items.columns.target'),
      className: 'whitespace-nowrap',
      cell: (row) =>
        row.target ? (
          <span data-slot="item-target" className="mono-id text-ink">
            {row.target.code}
          </span>
        ) : (
          <span data-slot="item-target" className="text-slate">
            {t('vesselPlans.dash')}
          </span>
        ),
    },
    {
      id: 'source',
      header: t('vesselPlans.items.columns.source'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        const source = sourceChip(row.target_source)
        if (!source) return null
        return (
          <Chip variant="source" icon={SOURCE_ICONS[source.icon]} data-slot="item-source" data-source={row.target_source ?? undefined}>
            {t(source.labelKey)}
          </Chip>
        )
      },
    },
    {
      id: 'status',
      header: t('vesselPlans.items.columns.status'),
      className: 'max-xl:min-w-32',
      cell: (row) => (
        <span data-slot="item-status" data-status={row.status}>
          <Chip variant={statusChip(row.status)}>{row.status_label}</Chip>
        </span>
      ),
    },
    {
      id: 'issue',
      header: t('vesselPlans.items.columns.issue'),
      className: 'max-xl:min-w-48',
      cell: (row) =>
        row.issue ? (
          <Chip variant="blocked" data-slot="item-issue" data-reason={row.issue.reason_code}>
            {row.issue.message}
          </Chip>
        ) : null,
    },
  ]

  return (
    <DataTable
      label={t('vesselPlans.items.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      rowProps={(row) => ({ 'data-order': row.code })}
      minWidthClassName="min-w-240"
    />
  )
}

/** Đang tải: khung đúng hình nền mist, kèm chữ trạng thái. */
function DetailSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy="true" className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('vesselPlans.detail.loading')}
      </p>
      <span aria-hidden="true" className="block h-8 w-48 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      {Array.from({ length: 6 }, (_, index) => (
        <span key={index} aria-hidden="true" className="block h-5 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      ))}
    </div>
  )
}
