import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { ArrowRight, OctagonX } from 'lucide-react'
import { useEffect, useRef, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { listAuditEntries, type AuditEntryOut } from '@/client'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { AuditFilters } from '@/features/audit/audit-filters'
import { changeLines, labelOf, type ChangeLabels, type LabelMap } from '@/features/audit/format-change'
import { HistoryLink } from '@/features/audit/history-link'
import { hasFilters, toAuditQuery, withFilters, type AuditSearch } from '@/features/audit/search'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatDateTime, formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'

// S3 · Nhật ký kiểm toán (FR-24). Bề mặt: Vận hành, máy tính · Núm 2/2/7 · Theme: theo nút
// Sáng/Tối. Câu hỏi chính: ai làm gì, lúc nào, vì sao? Khối lớn nhất là bảng chỉ đọc, mới
// nhất trước (không nút sửa, xóa). Bộ lọc và trang nằm trong URL (src/features/audit/
// search.ts); dữ liệu từ GET /api/audit-entries qua client sinh, không poll.
//
// Trạng thái (UX-DR29): lần tải đầu là skeleton đúng hình bảng; đổi trang hay đổi lọc thì
// giữ dòng cũ với `aria-busy`; lỗi thì thông điệp kèm "Thử lại" (422 thì "Xóa bộ lọc"), bộ
// lọc giữ nguyên; rỗng thì phân biệt có lọc và không lọc. Phân trang keyset: "Trang sau"
// đẩy cursor vào URL, "Về trang mới nhất" bỏ cursor, lùi trang bằng Back của trình duyệt.

/** Nơi đưa focus khi nút vừa bấm biến mất lúc dữ liệu mới về: `filters` chip lọc đầu tiên
 *  ("Xóa bộ lọc"), `table` vùng bảng (lọc từ bảng, "Thử lại"), `page` nút trang còn lại rồi
 *  mới tới vùng bảng (đổi trang). Không có bảng (rỗng) thì về chip lọc đầu tiên; tải lỗi
 *  thì về nút hành động của thông báo lỗi. */
type FocusTarget = 'filters' | 'table' | 'page'

export function AuditScreen({ me, search }: { me: Me; search: AuditSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/nhat-ky' })
  const query = toAuditQuery(search)
  const filtered = hasFilters(search)
  const entries = useQuery({
    queryKey: ['audit-entries', query],
    // Kèm cờ "có lọc" của chính lần tải này: khi đổi lọc, dữ liệu giữ chỗ (trang cũ) vẫn hiện
    // đúng thông điệp rỗng của nó cho tới khi trang mới về.
    queryFn: async () => ({ ...(await unwrap(listAuditEntries({ query }))), filtered }),
    placeholderData: keepPreviousData,
    // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab (không poll).
    retry: false,
    refetchOnWindowFocus: false,
  })

  const filtersRef = useRef<HTMLDivElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const nextRef = useRef<HTMLButtonElement>(null)
  const latestRef = useRef<HTMLButtonElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  // Nút vừa bấm có thể biến mất khi dữ liệu mới về ("Thử lại", "Xóa bộ lọc", nút trang, nút
  // trong bảng): khi đó đưa focus tới chỗ hợp lý thay vì để rơi về <body>.
  const lostFocusTarget = useRef<FocusTarget | null>(null)
  // Đã có kết quả (thành công hay lỗi) và không còn đang tải.
  const settled = !entries.isPending && !entries.isFetching

  useEffect(() => {
    if (!settled || !lostFocusTarget.current) return
    const target = lostFocusTarget.current
    lostFocusTarget.current = null
    const active = document.activeElement
    if (active && active !== document.body) return
    const firstFilter = filtersRef.current?.querySelector<HTMLElement>('button')
    const errorAction = errorRef.current?.querySelector<HTMLElement>('a, button')
    const candidates =
      target === 'filters'
        ? [errorAction, firstFilter]
        : target === 'page'
          ? [errorAction, nextRef.current, latestRef.current, tableRef.current, firstFilter]
          : [errorAction, tableRef.current, firstFilter]
    candidates.find((element) => element)?.focus()
  }, [settled, search])

  function changeFilters(patch: Partial<AuditSearch>) {
    lostFocusTarget.current = 'table'
    void navigate({ to: '/nhat-ky', search: (previous) => withFilters(previous, patch) })
  }

  function goToPage(cursor: string | undefined) {
    lostFocusTarget.current = 'page'
    void navigate({ to: '/nhat-ky', search: (previous) => ({ ...previous, trang: cursor }) })
  }

  const firstLoad = entries.isPending
  const busy = entries.isSuccess && entries.isFetching
  const page = entries.data

  return (
    <AppShell me={me} heading={t(SCREENS['/nhat-ky'].titleKey)} width={screenWidth('/nhat-ky')}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <AuditFilters ref={filtersRef} search={search} onChange={changeFilters} />
        <p role="status" className="label text-muted-foreground">
          {firstLoad ? t('audit.loading') : busy ? t('audit.refreshing') : ''}
        </p>
      </div>

      {entries.isError ? (
        <LoadError
          ref={errorRef}
          error={toApiError(entries.error)}
          retrying={entries.isFetching}
          onRetry={() => {
            lostFocusTarget.current = 'table'
            void entries.refetch()
          }}
          onClearFilters={() => {
            lostFocusTarget.current = 'filters'
          }}
        />
      ) : page && page.items.length === 0 ? (
        <EmptyResult
          filtered={page.filtered}
          onClearFilters={() => {
            lostFocusTarget.current = 'filters'
          }}
        />
      ) : (
        <AuditTable
          ref={tableRef}
          me={me}
          entries={page?.items ?? []}
          loading={firstLoad}
          busy={busy}
          onOpenHistory={() => {
            lostFocusTarget.current = 'table'
          }}
          onFilterByActor={(entry) => {
            const id = entry.actor_kind === 'SYSTEM' ? undefined : (entry.actor_id ?? undefined)
            changeFilters({
              'loai-tac-nhan': entry.actor_kind,
              'tac-nhan': id,
              'ten-tac-nhan': id === undefined ? undefined : entry.actor_label,
            })
          }}
        />
      )}

      {!entries.isError && page && (page.next_cursor || search.trang) && (
        <nav aria-label={t('audit.pagination')} className="flex flex-wrap items-center gap-3">
          {search.trang && (
            <Button ref={latestRef} variant="secondary" onClick={() => goToPage(undefined)}>
              {t('audit.latestPage')}
            </Button>
          )}
          {page.next_cursor && (
            <Button
              ref={nextRef}
              variant="secondary"
              className="ml-auto"
              // Đang tải trang mới: dữ liệu giữ chỗ còn cursor cũ, chặn bấm lặp.
              pending={busy}
              onClick={() => goToPage(page.next_cursor ?? undefined)}
            >
              {t('audit.nextPage')}
              <ArrowRight aria-hidden="true" />
            </Button>
          )}
        </nav>
      )}
    </AppShell>
  )
}

interface AuditTableProps {
  me: Me
  entries: readonly AuditEntryOut[]
  loading: boolean
  busy: boolean
  onFilterByActor: (entry: AuditEntryOut) => void
  /** Bấm link "Lịch sử" ở cột Đối tượng (màn đặt nơi nhận focus nếu link biến mất). */
  onOpenHistory: () => void
  ref?: Ref<HTMLDivElement>
}

function AuditTable({ me, entries, loading, busy, onFilterByActor, onOpenHistory, ref }: AuditTableProps) {
  const { t } = useTranslation()
  const actions = t('audit.actions', { returnObjects: true }) as LabelMap
  const objectTypes = t('audit.objectTypes', { returnObjects: true }) as LabelMap
  const changeLabels: ChangeLabels = {
    fields: t('audit.fields', { returnObjects: true }) as LabelMap,
    values: {
      role: t('roles', { returnObjects: true }) as LabelMap,
      direction: t('blocks.directions', { returnObjects: true }) as LabelMap,
      special_zone: t('blocks.zones', { returnObjects: true }) as LabelMap,
      // Nhật ký thiết bị (story 2.2): loại (STS, RTG) và trạng thái (Hoạt động, Bảo trì).
      type: t('equipment.types', { returnObjects: true }) as LabelMap,
      status: t('equipment.status', { returnObjects: true }) as LabelMap,
      // Nhật ký phân công ca (story 4.1): ca DAY/NIGHT là "Ca ngày"/"Ca đêm"; RTG, tên đăng nhập và
      // ngày bắt đầu ca (YYYY-MM-DD) giữ nguyên.
      shift: t('shifts', { returnObjects: true }) as LabelMap,
      // Nhật ký tàu/chuyến (story 2.3) không có mã enum: tên tàu, số chuyến, hãng tàu giữ
      // nguyên, bến là số; ETA, ETB, ETD, cut-off hiện theo giờ Việt Nam (format-change.ts).
    },
    personalFields: t('audit.personalFields', { returnObjects: true }) as LabelMap,
    yes: t('audit.yes'),
    no: t('audit.no'),
    empty: t('audit.empty'),
    byObjectType: {
      // Nhật ký làn cổng (story 5.1 phần B): `direction` là chiều làn ("Chiều: Làn vào"), không phải
      // hướng hàng của block.
      Lane: {
        fields: t('audit.laneFields', { returnObjects: true }) as LabelMap,
        values: { direction: t('gateLane.directions', { returnObjects: true }) as LabelMap },
      },
      // Nhật ký dùng luật dự phòng của job tối ưu (story 5.2 phần B): lý do và kết quả là mã. Áp
      // dụng job đảo chuyển (story 5.6 phần A) ghi lý do ở `fallback_reason`.
      OptimizationJob: {
        fields: t('audit.optimizationJobFields', { returnObjects: true }) as LabelMap,
        values: {
          reason: t('audit.fallbackReasons', { returnObjects: true }) as LabelMap,
          fallback_reason: t('audit.fallbackReasons', { returnObjects: true }) as LabelMap,
          outcome: t('audit.applyOutcomes', { returnObjects: true }) as LabelMap,
        },
      },
      // Nhật ký gate-in của lượt xe (story 5.4 phần A): trạng thái lượt, kết quả áp dụng job, nguồn ô
      // và loại lần thử ở làn là mã; id, làn, ô giữ nguyên. "Cho xe chờ", "Bỏ khỏi danh sách"
      // (story 5.5 phần A) ghi loại lần thử ở `kind`.
      TruckVisit: {
        fields: t('audit.truckVisitFields', { returnObjects: true }) as LabelMap,
        values: {
          status: t('audit.truckVisitStatuses', { returnObjects: true }) as LabelMap,
          outcome: t('audit.applyOutcomes', { returnObjects: true }) as LabelMap,
          source: t('queue.source', { returnObjects: true }) as LabelMap,
          // Kết quả AI đọc biển số trên ảnh cổng; cho qua thì lý do ở cột Lý do.
          photo_check: t('audit.photoChecks', { returnObjects: true }) as LabelMap,
          lane_attempt: t('audit.laneAttemptKinds', { returnObjects: true }) as LabelMap,
          kind: t('audit.laneAttemptKinds', { returnObjects: true }) as LabelMap,
          // Đóng lượt xe (`TRUCK_VISIT_CLOSE`, retro Epic 5 A5): trạng thái giao dịch, container, lệnh cổng.
          transaction_status: t('gateTransactions.statuses', { returnObjects: true }) as LabelMap,
          container_stage: t('containers.stages', { returnObjects: true }) as LabelMap,
          order_status: t('dashboard.orders.status', { returnObjects: true }) as LabelMap,
        },
      },
      // Nhật ký kế hoạch tàu (story 6.1, 6.2): `VESSEL_PLAN_STATUS` ghi trạng thái trước/sau là mã
      // (COMPUTING, PENDING_APPROVAL…); hiện nhãn tiếng Việt như D3.
      VesselPlan: {
        values: { status: t('audit.planStatuses', { returnObjects: true }) as LabelMap },
      },
      // Cảnh báo của container (story 5.5 phần A): `ALERT_OPEN`, `ALERT_RESOLVE` ghi id, loại cảnh báo
      // và câu. `kind` cũng là loại hàng ở nhật ký import container: nhãn trường trung tính ("Loại"), mã
      // không phải loại cảnh báo giữ nguyên.
      Container: {
        fields: t('audit.containerFields', { returnObjects: true }) as LabelMap,
        values: { kind: t('yardBlock.alertKinds', { returnObjects: true }) as LabelMap },
      },
    },
    formatDateTime,
    formatInteger,
  }
  const empty = <span className="text-muted-foreground">{t('audit.empty')}</span>

  const columns: DataTableColumn<AuditEntryOut>[] = [
    {
      id: 'actor',
      header: t('audit.columns.actor'),
      className: 'max-lg:min-w-32',
      cell: (entry) => (
        <div className="flex flex-col items-start">
          <button
            type="button"
            aria-label={t('audit.filterByActor', { name: entry.actor_label })}
            onClick={() => onFilterByActor(entry)}
            className="min-h-6 cursor-pointer rounded-sm text-left font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
          >
            {entry.actor_label}
          </button>
          {entry.on_behalf_of !== null && (
            <span className="label text-muted-foreground">{t('audit.onBehalfOf', { id: entry.on_behalf_of })}</span>
          )}
        </div>
      ),
    },
    {
      id: 'time',
      header: t('audit.columns.time'),
      sort: 'descending',
      // Giờ và ngày trên một dòng (~150px); cột khác xuống dòng thay.
      className: 'whitespace-nowrap',
      cell: (entry) => (
        <time dateTime={entry.occurred_at} className="tabular-nums">
          {formatDateTime(entry.occurred_at)}
        </time>
      ),
    },
    {
      id: 'action',
      header: t('audit.columns.action'),
      className: 'max-lg:min-w-32',
      cell: (entry) => labelOf(actions, entry.action),
    },
    {
      id: 'object',
      header: t('audit.columns.object'),
      className: 'max-lg:min-w-36',
      cell: (entry) => (
        <div className="flex flex-col items-start gap-0.5" onClickCapture={onOpenHistory}>
          <span>
            <span className="text-slate">{labelOf(objectTypes, entry.object_type)}</span>{' '}
            <span className="font-medium">{entry.object_code || t('audit.objectId', { id: entry.object_id })}</span>
          </span>
          <HistoryLink
            me={me}
            objectType={entry.object_type}
            objectId={entry.object_id}
            objectCode={entry.object_code}
          />
        </div>
      ),
    },
    {
      id: 'change',
      header: t('audit.columns.change'),
      className: 'max-lg:min-w-48 w-[22%]',
      cell: (entry) => {
        const lines = changeLines(entry.before, entry.after, changeLabels, entry.object_type)
        if (lines.length === 0) return empty
        return (
          <ul className="flex flex-col gap-0.5">
            {lines.map((line) => (
              <li key={line.key}>
                <span className="text-slate">{line.label}:</span>{' '}
                {line.before === null ? (
                  line.after
                ) : (
                  <>
                    {line.before} <span className="text-muted-foreground">→</span> {line.after}
                  </>
                )}
              </li>
            ))}
          </ul>
        )
      },
    },
    {
      id: 'reason',
      header: t('audit.columns.reason'),
      className: 'max-lg:min-w-48 w-[26%]',
      // Lý do hiện đủ, giữ xuống dòng của người nhập, không cắt.
      cell: (entry) => (entry.reason ? <p className="whitespace-pre-line">{entry.reason}</p> : empty),
    },
  ]

  return (
    <DataTable
      ref={ref}
      label={t('audit.tableLabel')}
      columns={columns}
      rows={entries}
      rowKey={(entry) => entry.id}
      loading={loading}
      busy={busy}
    />
  )
}

interface LoadErrorProps {
  error: ApiError
  retrying: boolean
  onRetry: () => void
  onClearFilters: () => void
  ref?: Ref<HTMLDivElement>
}

/** Lỗi tải. 422 (cursor hỏng, bộ lọc sai) thì thử lại vô ích: hiện "Xóa bộ lọc" về
 *  `/nhat-ky`. Lỗi khác (5xx, mạng) thì "Thử lại". */
function LoadError({ error, retrying, onRetry, onClearFilters, ref }: LoadErrorProps) {
  const { t } = useTranslation()
  const invalid = error.status === 422
  const detail = invalid
    ? (Object.values(error.fields).flat()[0] ?? t('audit.invalidRequest'))
    : error.message

  return (
    <div ref={ref} role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('audit.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{detail}</p>
      </div>
      {invalid ? (
        <Button asChild variant="secondary">
          <Link to="/nhat-ky" search={{}} onClick={onClearFilters}>
            {t('audit.clearFilters')}
          </Link>
        </Button>
      ) : (
        <Button variant="secondary" pending={retrying} onClick={onRetry}>
          {retrying ? t('audit.retrying') : t('audit.retry')}
        </Button>
      )}
    </div>
  )
}

/** Không có bản ghi: có lọc thì gợi ý "Xóa bộ lọc" (về `/nhat-ky`), không lọc thì báo sổ
 *  còn trống. */
function EmptyResult({ filtered, onClearFilters }: { filtered: boolean; onClearFilters: () => void }) {
  const { t } = useTranslation()

  return (
    <div role="status" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p className="body text-pretty text-slate">{filtered ? t('audit.emptyFiltered') : t('audit.emptyAll')}</p>
      {filtered && (
        <Button asChild variant="secondary">
          <Link to="/nhat-ky" search={{}} onClick={onClearFilters}>
            {t('audit.clearFilters')}
          </Link>
        </Button>
      )}
    </div>
  )
}
