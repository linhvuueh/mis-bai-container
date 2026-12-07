import { ArrowRight, Undo2 } from 'lucide-react'
import { useId, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import type { ReportEventOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { moveText } from '@/features/kpi-report/rules'
import { sourceChip } from '@/features/work-orders/queue'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { formatContainerNumber } from '@/lib/container-number'
import { formatDateTime } from '@/lib/format'

// Nhật ký tác nghiệp của S2 (story 8.3 phần A): sự kiện vị trí (đặt, dời, nhấc; mọi nguồn) theo cùng bộ
// lọc, mới nhất trước, từ GET /api/reports/events. Cột: thời điểm (giờ Việt Nam, 24 giờ), lệnh (mã + loại;
// không theo lệnh thì nguồn thao tác), container, từ → đến, RTG, nguồn gợi ý (chip `source` và icon của
// D5; không có thì trống). Sự kiện đã bị bù có chip "Đã hoàn tác". Phân trang keyset bằng cursor trong URL
// ("Trang sau", "Về trang đầu"; lùi bằng Back của trình duyệt), như S3.

interface EventLogProps {
  events: readonly ReportEventOut[]
  loading: boolean
  busy: boolean
  nextCursor: string | null
  /** Đang xem trang sau trang đầu (URL có `trang`). */
  paged: boolean
  onPage: (cursor: string | undefined) => void
  ref?: Ref<HTMLDivElement>
}

export function EventLog({ events, loading, busy, nextCursor, paged, onPage, ref }: EventLogProps) {
  const { t } = useTranslation()
  const headingId = useId()
  const dash = t('kpiReport.events.missing')
  const columns: DataTableColumn<ReportEventOut>[] = [
    {
      id: 'time',
      header: t('kpiReport.events.columns.time'),
      sort: 'descending',
      className: 'whitespace-nowrap',
      cell: (event) => (
        <time dateTime={event.occurred_at} className="tabular-nums">
          {formatDateTime(event.occurred_at)}
        </time>
      ),
    },
    {
      id: 'order',
      header: t('kpiReport.events.columns.order'),
      className: 'max-lg:min-w-32',
      cell: (event) => (
        <div className="flex flex-col items-start gap-0.5">
          {event.order_code ? (
            <span className="mono-id">{event.order_code}</span>
          ) : (
            <span className="text-slate">{t(`kpiReport.events.causes.${event.cause}`)}</span>
          )}
          <span className="label text-muted-foreground">
            {event.order_kind ? t(`kpiReport.events.orderKinds.${event.order_kind}`) : t(`kpiReport.events.kinds.${event.kind}`)}
          </span>
          {event.reversed && (
            <Chip variant="cancelled" icon={Undo2}>
              {t('kpiReport.events.reversed')}
            </Chip>
          )}
        </div>
      ),
    },
    {
      id: 'container',
      header: t('kpiReport.events.columns.container'),
      className: 'whitespace-nowrap',
      cell: (event) => <span className="mono-id">{formatContainerNumber(event.container_number)}</span>,
    },
    {
      id: 'move',
      header: t('kpiReport.events.columns.move'),
      className: 'whitespace-nowrap',
      cell: (event) => <span className="mono-id">{moveText(event, dash)}</span>,
    },
    {
      id: 'rtg',
      header: t('kpiReport.events.columns.rtg'),
      cell: (event) => (event.rtg_code ? <span className="mono-id">{event.rtg_code}</span> : null),
    },
    {
      id: 'source',
      header: t('kpiReport.events.columns.source'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (event) => {
        const source = sourceChip(event.suggestion_source)
        return source ? (
          <Chip variant="source" icon={SOURCE_ICONS[source.icon]}>
            {t(source.labelKey)}
          </Chip>
        ) : null
      },
    },
  ]

  return (
    <section aria-labelledby={headingId} data-slot="event-log" className="flex flex-col gap-3">
      <h2 id={headingId} className="title">
        {t('kpiReport.events.heading')}
      </h2>
      {!loading && events.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-slate">
          {t('kpiReport.events.empty')}
        </p>
      ) : (
        <DataTable
          ref={ref}
          label={t('kpiReport.events.heading')}
          columns={columns}
          rows={events}
          rowKey={(event) => event.id}
          loading={loading}
          busy={busy}
          minWidthClassName="max-lg:min-w-[56rem]"
        />
      )}
      {(nextCursor || paged) && (
        <nav aria-label={t('kpiReport.events.pagination')} className="flex flex-wrap items-center gap-3">
          {paged && (
            <Button variant="secondary" onClick={() => onPage(undefined)}>
              {t('kpiReport.events.firstPage')}
            </Button>
          )}
          {nextCursor && (
            <Button variant="secondary" className="ml-auto" pending={busy} onClick={() => onPage(nextCursor)}>
              {t('kpiReport.events.nextPage')}
              <ArrowRight aria-hidden="true" />
            </Button>
          )}
        </nav>
      )}
    </section>
  )
}
