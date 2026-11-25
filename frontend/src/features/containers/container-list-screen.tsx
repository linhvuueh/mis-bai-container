import { Link, useNavigate } from '@tanstack/react-router'
import { ArrowLeft, ArrowRight, OctagonX } from 'lucide-react'
import { useEffect, useRef, useState, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import type { ContainerListItemOut, VisitOrdering } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { SelectField } from '@/components/ui/select-field'
import { ContainerFilters } from '@/features/containers/container-filters'
import { useContainerList, useVesselOptions } from '@/features/containers/queries'
import { isClosedStage } from '@/features/containers/rules'
import {
  DEFAULT_ORDERING,
  ORDERINGS,
  hasFilters,
  pageOffset,
  withChange,
  withoutFilters,
  type ContainerSearch,
} from '@/features/containers/search'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { isContainerSearch } from '@/lib/container-number'
import { toApiError } from '@/lib/errors'
import { formatInteger, formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// D7 · Container, chế độ danh sách (FR-18, UX-DR58). Bề mặt: Vận hành, máy tính · Núm 2/2/8 ·
// Theme: theo nút Sáng/Tối. Câu hỏi chính: container nào đang ở đâu, có bị giữ không? Khối lớn
// nhất là bảng lượt (50 dòng một trang), số container là link sang trang một số.
//
// Lọc nằm trong URL (search.ts): ô số container ở đầu trang (`so`, chạy sau 300 ms ngừng gõ, thay
// mục lịch sử), chip giai đoạn, chuyến, "Bị giữ", thứ tự. Không lọc giai đoạn thì máy chủ chỉ trả
// lượt chưa rời cảng, nên màn ghi rõ điều đó. Dữ liệu: GET /api/containers, poll 3 giây qua
// `usePolledQuery`, dòng độ mới "Cập nhật n giây trước" + "Làm mới".
//
// Trạng thái: lần đầu là skeleton đúng hình bảng; đổi lọc hay trang thì giữ dòng cũ với
// `aria-busy`; lỗi tải kèm "Thử lại" (422 thì "Xóa bộ lọc"); rỗng thì "Không có lượt nào khớp bộ
// lọc."; trang vượt quá số lượt thì chỉ đường về trang đầu. Màn chỉ đọc (nút cờ hải quan, gỡ cảnh
// báo ở Epic 3).

const NUMBER_DEBOUNCE_MS = 300

export function ContainerListScreen({ me, search }: { me: Me; search: ContainerSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/container' })
  const list = useContainerList(search)
  const vessels = useVesselOptions()
  const tableRef = useRef<HTMLDivElement>(null)
  // Nút trang vừa bấm có thể biến mất khi trang mới về: khi đó focus về vùng bảng.
  const pageFocus = useRef(false)

  // Chữ đang gõ ở ô số (chưa vào URL); null là hiện đúng `so` của URL.
  const [draft, setDraft] = useState<string | null>(null)
  // `so` cuối cùng ô này tự ghi vào URL, và `so` của URL ở lần vẽ trước: `so` đổi từ nơi khác (ô
  // tìm ở top bar, Back) thì bỏ chữ đang gõ để ô khớp bộ lọc trên URL.
  const [sentSo, setSentSo] = useState<string | undefined>(undefined)
  const [seenSo, setSeenSo] = useState(search.so)
  if (seenSo !== search.so) {
    setSeenSo(search.so)
    if (search.so !== sentSo) setDraft(null)
  }
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const numberValue = draft ?? search.so ?? ''

  function changeSearch(update: (previous: ContainerSearch) => ContainerSearch, replace = false) {
    return navigate({ to: '/container', search: (previous) => update(previous), replace })
  }

  function changeNumber(value: string) {
    setDraft(value)
    window.clearTimeout(timer.current)
    // Đoạn có ký tự không tìm được (ô báo lỗi ngay): không đổi URL.
    if (value && !isContainerSearch(value)) return
    timer.current = window.setTimeout(() => {
      setSentSo(value || undefined)
      void changeSearch((previous) => withChange(previous, { so: value || undefined }), true).then(() =>
        setDraft((current) => (current === value ? null : current)),
      )
    }, NUMBER_DEBOUNCE_MS)
  }

  function clearFilters() {
    window.clearTimeout(timer.current)
    setDraft(null)
    void changeSearch(withoutFilters)
  }

  function goToPage(page: number) {
    pageFocus.current = true
    void changeSearch((previous) => ({ ...previous, trang: page > 1 ? page : undefined }))
  }

  const settled = !list.loading && !list.switching
  useEffect(() => {
    if (!settled || !pageFocus.current) return
    pageFocus.current = false
    const active = document.activeElement
    if (!active || active === document.body) tableRef.current?.focus()
  }, [settled, search])

  const data = list.data
  const page = search.trang ?? 1
  const offset = pageOffset(search.trang)
  const ordering = search['sap-xep'] ?? DEFAULT_ORDERING
  const filtered = hasFilters(search)

  return (
    <AppShell me={me} heading={t(SCREENS['/container'].titleKey)} width={screenWidth('/container')}>
      <ContainerNumberInput
        label={t('containers.list.searchLabel')}
        value={numberValue}
        onValueChange={changeNumber}
        className="w-full max-w-80"
      />

      <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
        <div className="flex min-w-0 flex-col gap-2">
          <ContainerFilters
            search={search}
            vessels={vessels.data}
            vesselsError={vessels.isError}
            onChange={(update) => void changeSearch(update)}
          />
          {!search['giai-doan']?.length && (
            <p className="label text-muted-foreground" data-slot="default-scope">
              {t('containers.list.filters.defaultScope')}
            </p>
          )}
        </div>
        {filtered && (
          <button
            type="button"
            onClick={clearFilters}
            className={cn(
              'body-sm inline-flex min-h-9 cursor-pointer items-center self-start rounded-sm px-2 font-medium text-ink',
              'underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
            )}
          >
            {t('containers.list.filters.clear')}
          </button>
        )}
        <SelectField
          label={t('containers.list.ordering.label')}
          value={ordering}
          onChange={(event) => {
            const value = event.target.value as VisitOrdering
            void changeSearch((previous) =>
              withChange(previous, { 'sap-xep': value === DEFAULT_ORDERING ? undefined : value }),
            )
          }}
          className="ml-auto w-64 max-w-full"
        >
          {ORDERINGS.map((value) => (
            <option key={value} value={value}>
              {t(`containers.list.ordering.${value}`)}
            </option>
          ))}
        </SelectField>
      </div>

      <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p className="body-sm text-slate tabular-nums" data-slot="range">
          {/* Đang tải trang hay lọc mới: dòng cũ còn hiện nhưng `trang` đã mới, nên chưa ghi khoảng. */}
          {data && data.items.length > 0 && !list.switching
            ? t('containers.list.range', {
                from: formatInteger(offset + 1),
                to: formatInteger(offset + data.items.length),
                count: formatInteger(data.count),
              })
            : ''}
        </p>
        {data && (
          <Freshness updatedAt={list.updatedAt} stale={list.stale} refreshing={list.refreshing} onRefresh={list.refresh} />
        )}
      </div>

      <p role="status" className="sr-only">
        {list.loading ? t('containers.list.loading') : list.switching ? t('containers.list.switching') : ''}
      </p>

      {list.error ? (
        <LoadError error={list.error} retrying={list.refreshing} onRetry={list.refresh} onClearFilters={clearFilters} />
      ) : data && data.items.length === 0 ? (
        <EmptyResult page={data.count > 0 ? page : null} onFirstPage={() => goToPage(1)} />
      ) : (
        <ContainerTable
          ref={tableRef}
          rows={data?.items ?? []}
          ordering={ordering}
          loading={list.loading}
          busy={list.switching}
        />
      )}

      {!list.error && data && (page > 1 || offset + data.items.length < data.count) && data.items.length > 0 && (
        <nav aria-label={t('containers.list.pagination')} className="flex flex-wrap items-center gap-3">
          {page > 1 && (
            <Button variant="secondary" pending={list.switching} onClick={() => goToPage(page - 1)}>
              <ArrowLeft aria-hidden="true" />
              {t('containers.list.previous')}
            </Button>
          )}
          {offset + data.items.length < data.count && (
            <Button variant="secondary" className="ml-auto" pending={list.switching} onClick={() => goToPage(page + 1)}>
              {t('containers.list.next')}
              <ArrowRight aria-hidden="true" />
            </Button>
          )}
        </nav>
      )}
    </AppShell>
  )
}

interface ContainerTableProps {
  rows: readonly ContainerListItemOut[]
  ordering: VisitOrdering
  loading: boolean
  busy: boolean
  ref?: Ref<HTMLDivElement>
}

function ContainerTable({ rows, ordering, loading, busy, ref }: ContainerTableProps) {
  const { t } = useTranslation()
  const dash = <span className="text-muted-foreground">{t('containers.dash')}</span>
  const sortOf = (field: 'number' | 'created_at') =>
    ordering === field ? 'ascending' : ordering === `-${field}` ? 'descending' : undefined

  const columns: DataTableColumn<ContainerListItemOut>[] = [
    {
      id: 'number',
      header: t('containers.list.columns.number'),
      sort: sortOf('number'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <Link
          to="/container/$number"
          params={{ number: row.number }}
          aria-label={t('containers.list.openNumber', { number: row.number_display })}
          className="mono-id inline-flex min-h-6 items-center rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {row.number_display}
        </Link>
      ),
    },
    {
      id: 'stage',
      header: t('containers.list.columns.stage'),
      className: 'max-lg:min-w-24',
      cell: (row) => t(`containers.stages.${row.stage}`),
    },
    {
      id: 'kind',
      header: t('containers.list.columns.kind'),
      className: 'max-lg:min-w-28',
      cell: (row) => t(`yardOverview.kinds.${row.kind}`),
    },
    {
      id: 'vessel',
      header: t('containers.list.columns.vessel'),
      className: 'max-lg:min-w-36',
      cell: (row) => row.vessel_visit?.label ?? dash,
    },
    {
      id: 'pod',
      header: t('containers.list.columns.pod'),
      cell: (row) => row.pod ?? dash,
    },
    {
      id: 'slot',
      header: t('containers.list.columns.slot'),
      className: 'whitespace-nowrap',
      cell: (row) => (row.slot ? <span className="mono-id">{row.slot.code}</span> : dash),
    },
    {
      id: 'condition',
      header: t('containers.list.columns.condition'),
      className: 'max-lg:min-w-32',
      cell: (row) =>
        isClosedStage(row.stage) ? (
          dash
        ) : row.held ? (
          <Chip variant="blocked">{t('containers.list.held')}</Chip>
        ) : (
          <Chip variant="success">{t('containers.list.eligible')}</Chip>
        ),
    },
    {
      id: 'alerts',
      header: t('containers.list.columns.alerts'),
      className: 'max-lg:min-w-28',
      cell: (row) =>
        row.open_alert_count > 0 ? (
          <Chip variant="warning">{t('containers.list.alertCount', { count: formatInteger(row.open_alert_count) })}</Chip>
        ) : (
          <span className="text-muted-foreground tabular-nums">{formatInteger(0)}</span>
        ),
    },
    {
      id: 'created',
      header: t('containers.list.columns.created'),
      sort: sortOf('created_at'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <time dateTime={row.created_at} className="tabular-nums">
          {formatShortDateTime(row.created_at)}
        </time>
      ),
    },
  ]

  return (
    <DataTable
      ref={ref}
      label={t('containers.list.tableLabel')}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.id}
      loading={loading}
      busy={busy}
    />
  )
}

interface LoadErrorProps {
  error: unknown
  retrying: boolean
  onRetry: () => void
  onClearFilters: () => void
}

/** Lỗi tải. 422 (lọc sai) thì thử lại vô ích: hiện "Xóa bộ lọc". Lỗi khác thì "Thử lại". */
function LoadError({ error, retrying, onRetry, onClearFilters }: LoadErrorProps) {
  const { t } = useTranslation()
  const apiError = toApiError(error)
  const invalid = apiError.status === 422
  const detail = invalid
    ? (Object.values(apiError.fields).flat()[0] ?? t('containers.list.invalidRequest'))
    : apiError.message

  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('containers.list.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{detail}</p>
      </div>
      {invalid ? (
        <Button variant="secondary" onClick={onClearFilters}>
          {t('containers.list.filters.clear')}
        </Button>
      ) : (
        <Button variant="secondary" pending={retrying} onClick={onRetry}>
          {retrying ? t('containers.list.retrying') : t('containers.list.retry')}
        </Button>
      )}
    </div>
  )
}

/** Không có lượt nào: khớp lọc thì báo; trang vượt quá số lượt (`page`) thì chỉ đường về trang đầu. */
function EmptyResult({ page, onFirstPage }: { page: number | null; onFirstPage: () => void }) {
  const { t } = useTranslation()

  return (
    <div className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="body text-pretty text-slate">
        {page === null ? t('containers.list.empty') : t('containers.list.pageEmpty', { page: formatInteger(page) })}
      </p>
      {page !== null && (
        <Button variant="secondary" onClick={onFirstPage}>
          {t('containers.list.firstPage')}
        </Button>
      )}
    </div>
  )
}
