import { Link } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { ContainerVisitOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { HistoryLink } from '@/features/audit/history-link'
import {
  AlertResolveAction,
  CustomsStatusAction,
  FactsNoticeBanner,
} from '@/features/containers/container-facts-actions'
import { canResolveAlerts, canSetCustoms } from '@/features/containers/facts'
import { useContainerLookup } from '@/features/containers/queries'
import { conditionKind, isClosedStage, loadOrderBlock, removedByCorrection, timelineOf } from '@/features/containers/rules'
import { useFactsBlocks } from '@/features/containers/use-facts-blocks'
import { AppShell } from '@/features/shell/app-shell'
import { screenWidth } from '@/features/shell/screens'
import { LoadError } from '@/features/yard-block/load-error'
import { checkContainerNumber, formatContainerNumber, normalizeContainerNumber } from '@/lib/container-number'
import { toApiError } from '@/lib/errors'
import { formatDateTime, formatDecimal, formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// D7 · Container, trang một số (/container/<số>; FR-18, UX-DR58). Bề mặt: Vận hành, máy tính ·
// Núm 2/2/7 · Theme: theo nút Sáng/Tối. Câu hỏi chính: container này đang ở đâu, đã qua những đâu,
// có bị giữ không? Khối lớn nhất là lượt mới nhất (mở sẵn): dữ kiện, điều kiện xếp/giao kèm lý do
// bị giữ, cảnh báo mở, link "Lịch sử" sang S3 và dòng thời gian vòng đời (mốc chữ, không chip, cũ
// trước). Lượt cũ hơn là nút mở/gập (`aria-expanded`) ghi giai đoạn, chuyến, ngày tạo lượt.
//
// Số trên URL được chuẩn hóa và kiểm chữ số kiểm tra qua src/lib/container-number.ts trước khi gọi
// API: sai thì báo câu lỗi của ô số (máy chủ trả 422 cũng vậy), không gọi API. Chưa có lượt nào
// (404) thì "Chưa có lượt nào của …". Cả hai có link về danh sách. Dữ liệu: GET
// /api/containers/{number}, poll 3 giây, dòng độ mới.
//
// Thao tác (story 3.4 phần B, container-facts-actions.tsx, cùng khối với G5 của GATE) gắn vào lượt
// đang mở (không phải DEPARTED/VOID): "Cập nhật cờ hải quan" (lượt EXPECTED/IN_YARD) ngay dưới dữ
// kiện, "Gỡ cảnh báo" ở từng cảnh báo mở. Chỉ hiện theo `me.permissions` (`set_customs_status`,
// `resolve_container_alert`): Điều độ/Quản trị có nút, Quản lý không thấy nút (ẩn hẳn, không nút xám).
// Thành công: dải `banner-success` ngay trên các lượt, tra cứu đọc lại nên chip, lý do bị giữ và cảnh
// báo đổi theo máy chủ.
//
// Lệnh xếp tàu (story 6.5 phần B): lượt có `load_order` (lệnh LOAD còn hoạt động mới nhất) thì ngay dưới
// khối điều kiện có khối "Lệnh xếp tàu": mã lệnh (mono), nhãn trạng thái, chip "Bị giữ" khi lệnh đang bị
// giữ (chờ container vào bãi hay đủ điều kiện xếp) và các câu lý do. Không bị giữ thì không chip;
// `load_order` null thì không khối.

export function ContainerDetailScreen({ me, number: raw }: { me: Me; number: string }) {
  const { t } = useTranslation()
  const number = normalizeContainerNumber(raw)
  const messages = {
    required: t('containers.number.required'),
    format: t('containers.number.format'),
    checkDigit: t('containers.number.checkDigit'),
  }
  const problem = checkContainerNumber(number, messages)
  const display = formatContainerNumber(number)
  const lookup = useContainerLookup(number, problem === null)
  const apiError = lookup.error ? toApiError(lookup.error) : null
  const status = apiError?.status ?? null
  // Máy chủ cũng kiểm: 422 thì hiện đúng lý do máy chủ trả (ở `number`), không đoán.
  const invalid =
    problem ?? (apiError && status === 422 ? (apiError.fields.number?.[0] ?? apiError.message) : null)

  return (
    <AppShell
      me={me}
      heading={display}
      width={screenWidth('/container')}
      headingClassName="font-mono"
      breadcrumb={<ContainerBreadcrumb display={display} />}
    >
      {invalid ? (
        <Notice text={invalid} tone="error" />
      ) : status === 404 ? (
        <Notice text={t('containers.detail.notFound', { number: display })} tone="info" />
      ) : lookup.error ? (
        <LoadError
          message={t('containers.detail.error')}
          error={lookup.error}
          retrying={lookup.refreshing}
          onRetry={lookup.refresh}
        />
      ) : (
        <>
          <div className="flex min-h-8 flex-wrap items-center justify-end gap-x-4 gap-y-2">
            {lookup.data && (
              <Freshness
                updatedAt={lookup.updatedAt}
                stale={lookup.stale}
                refreshing={lookup.refreshing}
                onRefresh={lookup.refresh}
              />
            )}
          </div>
          <p role="status" className="sr-only">
            {lookup.loading ? t('containers.detail.loading') : ''}
          </p>
          {/* Đổi số trên trang đang mở (ô tìm ở top bar): dữ liệu giữ chỗ là của số trước, không
              hiện dưới h1 của số mới. */}
          {lookup.data && !lookup.switching && lookup.data.number === number ? (
            <Visits key={number} me={me} visits={lookup.data.visits} />
          ) : (
            <VisitSkeleton />
          )}
        </>
      )}
    </AppShell>
  )
}

const LINK =
  'inline-flex min-h-11 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2'

/** "Container › TCXU 075954 3": mục đầu là link về danh sách, mục cuối mang `aria-current`. */
function ContainerBreadcrumb({ display }: { display: string }) {
  const { t } = useTranslation()

  return (
    <nav aria-label={t('containers.detail.breadcrumb.label')} data-slot="breadcrumb">
      <ol className="body flex flex-wrap items-center gap-x-1.5">
        <li className="flex items-center gap-1.5">
          <Link to="/container" search={{}} activeOptions={{ exact: true }} className={LINK}>
            {t('containers.detail.breadcrumb.list')}
          </Link>
          <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
        </li>
        <li>
          <span aria-current="page" className="font-mono text-ink">
            {display}
          </span>
        </li>
      </ol>
    </nav>
  )
}

/** Số sai hay chưa có lượt: câu báo (vùng status/alert chỉ chứa câu) và link về danh sách. */
function Notice({ text, tone }: { text: string; tone: 'error' | 'info' }) {
  const { t } = useTranslation()

  return (
    <div className="flex flex-col items-start gap-2 rounded-xl bg-panel p-4 sm:p-6" data-slot="lookup-notice">
      <p
        role={tone === 'error' ? 'alert' : 'status'}
        className={cn('body text-pretty', tone === 'error' ? 'font-medium text-destructive' : 'text-slate')}
      >
        {text}
      </p>
      <Link to="/container" search={{}} className={cn('body', LINK)}>
        {t('containers.detail.backToList')}
      </Link>
    </div>
  )
}

function VisitSkeleton() {
  return (
    <div aria-hidden="true" data-slot="visit-skeleton" className="flex flex-col gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <span className="block h-5 w-40 rounded-sm bg-mist motion-safe:animate-pulse" />
      <span className="block h-4 w-64 rounded-sm bg-mist motion-safe:animate-pulse" />
      <span className="block h-4 w-52 rounded-sm bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Các lượt, mới nhất trước (thứ tự máy chủ trả): lượt đầu mở sẵn, lượt sau là nút mở/gập. */
function Visits({ me, visits }: { me: Me; visits: ContainerVisitOut[] }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<ReadonlySet<number>>(() => new Set())
  // Dải xác nhận của thao tác cờ hải quan / gỡ cảnh báo gần nhất (story 3.4 phần B).
  // Mỗi lúc một khối thao tác mở trên cả trang, và dải trên các lượt (use-facts-blocks.ts).
  const blocks = useFactsBlocks()
  const [latest, ...older] = visits
  if (!latest) return null

  return (
    <section aria-label={t('containers.detail.visits')} className="flex flex-col gap-3">
      <FactsNoticeBanner notice={blocks.notice} />
      <VisitCard heading={<h2 className="title">{t('containers.detail.latest')}</h2>} visit={latest}>
        <VisitDetails me={me} visit={latest} blocks={blocks} />
      </VisitCard>
      {older.map((visit) => (
        <OlderVisit
          key={visit.id}
          me={me}
          blocks={blocks}
          visit={visit}
          expanded={open.has(visit.id)}
          onToggle={() =>
            setOpen((current) => {
              const next = new Set(current)
              if (next.has(visit.id)) next.delete(visit.id)
              else next.add(visit.id)
              return next
            })
          }
        />
      ))}
    </section>
  )
}

function visitSummary(t: TFunction, visit: ContainerVisitOut): string {
  const stage: string = t(`containers.stages.${visit.stage}`)
  const vessel: string = visit.vessel_visit?.label ?? t('containers.detail.noVessel')
  return t('containers.detail.visitSummary', { stage, vessel, date: formatDateTime(visit.created_at) })
}

function VisitCard({ heading, visit, children }: { heading: ReactNode; visit: ContainerVisitOut; children?: ReactNode }) {
  const { t } = useTranslation()

  return (
    <article data-slot="visit" data-visit-id={visit.id} className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        {heading}
        {children !== undefined && <p className="body-sm text-slate">{visitSummary(t, visit)}</p>}
      </div>
      {children}
    </article>
  )
}

function OlderVisit({
  me,
  visit,
  expanded,
  onToggle,
  blocks,
}: {
  me: Me
  visit: ContainerVisitOut
  expanded: boolean
  onToggle: () => void
  blocks: FactsBlocks
}) {
  const { t } = useTranslation()
  const contentId = useId()

  return (
    <article data-slot="visit" data-visit-id={visit.id} className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <h2 className="body">
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={contentId}
          onClick={onToggle}
          className={cn(
            '-mx-2 inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-sm px-2 text-left font-medium text-ink',
            'transition-[background-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in) motion-reduce:transition-none',
          )}
        >
          <ChevronDown
            aria-hidden="true"
            className={cn('size-4 shrink-0 text-slate motion-safe:transition-transform', !expanded && '-rotate-90')}
          />
          {visitSummary(t, visit)}
        </button>
      </h2>
      <div id={contentId} hidden={!expanded}>
        {expanded && <VisitDetails me={me} visit={visit} blocks={blocks} />}
      </div>
    </article>
  )
}

/** Trạng thái khối thao tác và dải của trang (`useFactsBlocks`). */
type FactsBlocks = ReturnType<typeof useFactsBlocks>

function VisitDetails({ me, visit, blocks }: { me: Me; visit: ContainerVisitOut; blocks: FactsBlocks }) {
  const { t } = useTranslation()
  const dash = t('containers.dash')
  const kind = conditionKind(visit.direction)
  // Thao tác chỉ ở lượt đang mở, theo quyền (facts.ts); Quản lý không có nút.
  const canCustoms = canSetCustoms(me.permissions, visit.stage)
  const canResolve = canResolveAlerts(me.permissions, visit.stage)
  const rows: { key: string; term: string; value: ReactNode }[] = [
    { key: 'stage', term: t('containers.detail.fields.stage'), value: t(`containers.stages.${visit.stage}`) },
    { key: 'kind', term: t('containers.detail.fields.kind'), value: t(`yardOverview.kinds.${visit.kind}`) },
    { key: 'direction', term: t('containers.detail.fields.direction'), value: t(`blocks.directions.${visit.direction}`) },
    { key: 'vessel', term: t('containers.detail.fields.vessel'), value: visit.vessel_visit?.label ?? dash },
    { key: 'pod', term: t('containers.detail.fields.pod'), value: visit.pod ?? dash },
    {
      key: 'vgm',
      term: t('containers.detail.fields.vgm'),
      value: visit.vgm_kg === null ? dash : t('yardBlock.panel.vgm', { value: formatInteger(visit.vgm_kg) }),
    },
  ]
  if (visit.set_temperature_c !== null) {
    rows.push({
      key: 'temperature',
      term: t('containers.detail.fields.temperature'),
      value: t('yardBlock.panel.temperature', { value: formatDecimal(visit.set_temperature_c) }),
    })
  }
  if (visit.kind === 'DG' || visit.imdg_class !== null) {
    rows.push({ key: 'imdg', term: t('containers.detail.fields.imdg'), value: visit.imdg_class ?? dash })
  }
  rows.push(
    {
      key: 'slot',
      term: t('containers.detail.fields.slot'),
      value: visit.slot ? <span className="font-mono">{visit.slot.code}</span> : dash,
    },
    {
      key: 'customs',
      term: t('containers.detail.fields.customs'),
      // Cùng nhãn "Đủ" / "Chưa đủ" với khối đổi cờ và dải xác nhận.
      value: t(`containerFacts.customs.${visit.customs_status}`),
    },
  )
  if (visit.stage === 'DEPARTED' && visit.exit_via) {
    // Gỡ khỏi bãi do sửa tồn bãi: máy chủ ghi rời qua cổng, nhưng container không thật sự qua cổng.
    rows.push({
      key: 'exitVia',
      term: t('containers.detail.fields.exitVia'),
      value: removedByCorrection(visit)
        ? t('yardBlock.panel.causes.CORRECTION')
        : t(`containers.exitVia.${visit.exit_via}`),
    })
  }

  return (
    <div className="flex flex-col gap-5 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:items-start lg:gap-x-8">
      <div className="flex min-w-0 flex-col gap-4">
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2" data-slot="visit-facts">
          {rows.map((row) => (
            <div key={row.key} className="contents">
              <dt className="label self-baseline text-muted-foreground">{row.term}</dt>
              <dd className="body-sm self-baseline text-ink tabular-nums [overflow-wrap:anywhere]" data-field={row.key}>
                {row.value}
              </dd>
            </div>
          ))}
        </dl>

        {canCustoms && <CustomsStatusAction visit={visit} field={false} control={blocks.control(`customs-${visit.id}`)} />}

        <div className="flex flex-col gap-1.5" data-slot="visit-condition">
          <span className="label text-muted-foreground">{t(`containers.detail.condition.${kind}`)}</span>
          <span>
            {isClosedStage(visit.stage) ? (
              <span className="body-sm text-muted-foreground" data-slot="condition-none">
                {dash}
              </span>
            ) : visit.held ? (
              <Chip variant="blocked">{t('containers.detail.held')}</Chip>
            ) : (
              <Chip variant="success">{t(`containers.detail.eligible.${kind}`)}</Chip>
            )}
          </span>
          {visit.held_reasons.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className="label text-muted-foreground">{t('containers.detail.fields.heldReasons')}</span>
              <ul className="body-sm flex list-disc flex-col gap-1 pl-5 text-ink" data-slot="visit-held-reasons">
                {visit.held_reasons.map((reason, index) => (
                  <li key={`${reason.code}-${index}`}>{reason.message}</li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <LoadOrder visit={visit} />

        <div className="flex flex-col gap-1.5" data-slot="visit-alerts">
          <span className="label text-muted-foreground">{t('containers.detail.fields.alerts')}</span>
          {visit.open_alerts.length === 0 ? (
            <span className="body-sm text-slate">{t('containers.detail.noAlerts')}</span>
          ) : (
            <ul className="flex flex-col gap-2">
              {visit.open_alerts.map((alert) => {
                const kindLabel = t(`yardBlock.alertKinds.${alert.kind}`, { defaultValue: alert.kind })
                return (
                  <li key={alert.id} data-slot="alert" data-alert-id={alert.id} className="flex flex-col items-start gap-1">
                    <Chip variant="warning">{kindLabel}</Chip>
                    <span className="body-sm text-pretty text-ink">{alert.detail}</span>
                    {canResolve && (
                      <AlertResolveAction
                        containerId={visit.id}
                        alert={alert}
                        kindLabel={kindLabel}
                        field={false}
                        control={blocks.control(`alert-${alert.id}`)}
                      />
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        <HistoryLink me={me} objectType="Container" objectId={visit.id} objectCode={visit.number_display} className="self-start" />
      </div>

      <Timeline visit={visit} />
    </div>
  )
}

/** Khối "Lệnh xếp tàu" (story 6.5 phần B); lượt không có lệnh xếp còn hoạt động thì không hiện gì. */
function LoadOrder({ visit }: { visit: ContainerVisitOut }) {
  const { t } = useTranslation()
  const order = loadOrderBlock(visit)
  if (!order) return null

  return (
    <div className="flex flex-col gap-1.5" data-slot="visit-load-order" data-held={order.held || undefined}>
      <span className="label text-muted-foreground">{t('containers.detail.loadOrder.heading')}</span>
      <span className="flex flex-wrap items-center gap-2">
        <span className="mono-id text-ink" data-slot="load-order-code">
          {order.code}
        </span>
        <span className="body-sm text-slate" data-slot="load-order-status">
          {order.statusLabel}
        </span>
        {order.held && (
          <Chip variant="blocked" data-slot="load-order-held">
            {t('containers.detail.held')}
          </Chip>
        )}
      </span>
      {order.reasons.length > 0 && (
        <ul className="body-sm flex list-disc flex-col gap-1 pl-5 text-ink" data-slot="load-order-reasons">
          {order.reasons.map((reason, index) => (
            <li key={`${index}-${reason}`}>{reason}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Dòng thời gian vòng đời: danh sách có thứ tự, mốc là chữ (không chip), cũ trước; mỗi mốc có
 *  giờ và nguồn (trừ "Tạo lượt" không có nguồn, "Ra cổng" không có giờ). */
function Timeline({ visit }: { visit: ContainerVisitOut }) {
  const { t } = useTranslation()
  const headingId = useId()
  const milestones = timelineOf(t, visit)

  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-3" data-slot="timeline">
      <h3 id={headingId} className="label text-muted-foreground">
        {t('containers.detail.timeline.heading')}
      </h3>
      <ol className="flex flex-col">
        {milestones.map((milestone, index) => (
          <li
            key={milestone.key}
            data-slot="milestone"
            className={cn('relative flex flex-col gap-0.5 border-l border-ash pb-4 pl-5 last:pb-0', index === milestones.length - 1 && 'border-transparent')}
          >
            <span aria-hidden="true" className="absolute top-[0.45em] -left-[5px] size-[9px] rounded-full border-2 border-slate bg-panel" />
            <span className="body-sm font-medium text-ink [overflow-wrap:anywhere]" data-slot="milestone-label">
              {milestone.label}
            </span>
            {(milestone.time || milestone.source) && (
              <span className="label text-muted-foreground tabular-nums" data-slot="milestone-meta">
                {milestone.time && <time dateTime={milestone.time}>{formatDateTime(milestone.time)}</time>}
                {milestone.time && milestone.source && ' · '}
                {milestone.source && t('containers.detail.timeline.source', { cause: milestone.source })}
              </span>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}
