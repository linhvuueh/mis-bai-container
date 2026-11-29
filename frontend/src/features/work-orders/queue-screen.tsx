import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import { Cpu, LifeBuoy, ListPlus, Pause, Pen, Play, Plus, RefreshCw, TriangleAlert, type LucideIcon } from 'lucide-react'
import { useEffect, useRef, useState, type FocusEvent, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import {
  listEquipment,
  listWorkOrderQueue,
  type WorkOrderQueueItemOut,
  type WorkOrderQueueOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { ChipFilter, ChipFilterOption, ChipFilterOptions } from '@/components/ui/chip-filter'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { rtgOptions } from '@/features/cabin/shift-label'
import { equipmentKeys } from '@/features/equipment/queries'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import {
  NO_RTG,
  pendingButton,
  QUEUE_LIMIT,
  queueAnnouncement,
  queueFilterKey,
  queueKeys,
  receiveQueue,
  releaseQueue,
  routeParts,
  sourceChip,
  statusChip,
  type QueueSearch,
  type QueueView,
  type SourceChip,
} from '@/features/work-orders/queue'
import { unwrap } from '@/lib/api'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'

// D5 · Hàng đợi (/hang-doi; FR-11, UX-DR27, UX-DR28, UX-DR56; story 4.4 phần B). Bề mặt: Hàng đợi ·
// Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: RTG nào đang phải làm gì
// trước, và vì sao? Khối lớn nhất là bảng mọi lệnh chưa xong, đúng thứ tự máy chủ trả (GET
// /api/work-orders/queue, tối đa 200 dòng), mỗi dòng kèm dòng lý do của máy chủ.
//
// - Lọc RTG bằng chip-filter ("Tất cả", từng RTG, "Chưa có RTG"), lưu trong URL (`?rtg=`).
// - Tự cập nhật qua `usePolledQuery` (3 giây), dòng độ mới, nút "Tạm dừng cập nhật"/"Tiếp tục"
//   (`aria-pressed`; dừng thì không poll, "Tiếp tục" tải ngay).
// - Luật cập nhật trực tiếp (EXPERIENCE.md "Hàng đợi và độ mới dữ liệu", luật thuần ở queue.ts): khi
//   focus hoặc con trỏ ở trong vùng bảng (nút cập nhật và bảng), bảng giữ thứ tự đang hiện; thay đổi
//   thành phần hay thứ tự chờ ở nút "{n} lệnh mới" / "Cập nhật bảng" đặt trên bảng (đổi nội dung dòng
//   hay tổng số thì áp ngay tại chỗ). Bấm nút hoặc rời vùng thì áp. Trong lúc chờ, dòng độ mới tính
//   theo bản đang hiện. Dòng mới mang chip "Mới" tới lần áp kế tiếp có lệnh mới hay lệnh rời, và nổi
//   nền mist 2 giây. Vùng `aria-live` đọc một câu cho mỗi lần áp có lệnh mới hoặc lệnh rời hàng đợi, và
//   một câu khi bắt đầu có thay đổi đang chờ; lần tải đầu và lần đổi lọc không đọc.
// - Trạng thái: lần đầu là skeleton bảng; lỗi lần đầu là LoadError kèm "Thử lại"; poll lỗi thì giữ
//   bảng cũ, dòng độ mới báo dữ liệu có thể đã cũ; trống thì câu theo lọc.
//
// Màn chỉ đọc: Quản lý thấy y hệt Điều độ/Quản trị. Nút điều chỉnh lệnh (sửa ô đích, chuyển RTG, hủy)
// do story 4.8 thêm.

type Item = WorkOrderQueueItemOut

const SOURCE_ICONS: Record<SourceChip['icon'], LucideIcon> = { pen: Pen, mip: Cpu, fallback: LifeBuoy }

/** Nền nổi của dòng mới: mist nhạt dần 2 giây; giảm chuyển động thì giữ mist 2 giây rồi tắt. */
const NEW_ROW_CLASS = 'motion-safe:[&>td]:animate-row-arrive motion-reduce:[&>td]:animate-row-arrive-static'

export function QueueScreen({ me, search }: { me: Me; search: QueueSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/hang-doi' })
  const [paused, setPaused] = useState(false)
  const queue = usePolledQuery<WorkOrderQueueOut>({
    queryKey: queueKeys.list(search.rtg),
    queryFn: (request) =>
      unwrap(listWorkOrderQueue({ query: { rtg: search.rtg, limit: QUEUE_LIMIT }, ...request })),
    paused,
  })
  const filterKey = queueFilterKey(search)

  // Người dùng đang thao tác trong vùng bảng: focus (focusin/focusout có relatedTarget) hoặc con trỏ.
  const [focusInside, setFocusInside] = useState(false)
  const [pointerInside, setPointerInside] = useState(false)
  const holding = focusInside || pointerInside

  // Bản chụp đang hiện. Điều chỉnh ngay lúc render khi có danh sách mới (của đúng lọc đang chọn, không
  // phải dữ liệu cũ đang giữ chỗ lúc đổi lọc) hoặc khi người dùng vừa rời vùng bảng.
  const [view, setView] = useState<QueueView<Item> | null>(null)
  const [received, setReceived] = useState<WorkOrderQueueOut | undefined>(undefined)
  const incoming = queue.switching ? undefined : queue.data
  if (incoming !== undefined && incoming !== received) {
    setReceived(incoming)
    setView(
      receiveQueue(view, filterKey, { rows: incoming.items, count: incoming.count, updatedAt: queue.updatedAt }, holding),
    )
  } else if (view?.pending && !holding) {
    setView(releaseQueue(view))
  }

  const regionRef = useRef<HTMLDivElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const emptyRef = useRef<HTMLDivElement>(null)
  // Đổi lọc: đang tải danh sách của lọc mới (bản chụp còn là của lọc cũ).
  const switching = queue.switching || (view !== null && view.key !== filterKey)
  const current = view !== null && !switching ? view : null
  const button = current ? pendingButton(current) : null

  // Phần tử đang có focus trong vùng bị gỡ (nút cập nhật sau khi áp, bảng thành câu trống, vùng thành
  // lỗi) thì trình duyệt không phát blur: sau mỗi lần render, kiểm lại focus còn trong vùng không. Focus
  // rơi về <body> thì đưa về bảng (hoặc câu trống) trong vùng; không còn gì để nhận thì thôi giữ bảng.
  // Các phần tử đó chỉ bị gỡ khi bản chụp đổi hay khi lỗi tải.
  useEffect(() => {
    if (!focusInside) return
    const region = regionRef.current
    const active = document.activeElement
    if (region && active && region.contains(active)) return
    if (region && (active === null || active === document.body)) {
      const target = tableRef.current ?? emptyRef.current
      if (target) {
        target.focus()
        return
      }
    }
    setFocusInside(false)
  }, [focusInside, view, queue.error])

  function applyPending() {
    // Nút sắp biến mất: đưa focus về bảng (vẫn trong vùng, nên các thay đổi sau lại chờ ở nút).
    tableRef.current?.focus()
    setView((previous) => (previous ? releaseQueue(previous) : previous))
  }

  function onRegionBlur(event: FocusEvent<HTMLDivElement>) {
    const next = event.relatedTarget
    if (!(next instanceof Node) || !event.currentTarget.contains(next)) setFocusInside(false)
  }

  function changeRtg(rtg: string | undefined) {
    void navigate({ to: '/hang-doi', search: (previous) => ({ ...previous, rtg }) })
  }

  const announcement = view?.announcement
  const sentence = announcement
    ? queueAnnouncement(announcement, {
        added: (count) => t('queue.announce.added', { count: formatInteger(count) }),
        removed: (count) => t('queue.announce.removed', { count: formatInteger(count) }),
        pendingNew: (count) => t('queue.announce.pendingNew', { count: formatInteger(count) }),
        pendingUpdate: () => t('queue.announce.pendingUpdate'),
      })
    : ''
  const rows = view?.snapshot.rows ?? []
  const count = view?.snapshot.count ?? 0

  return (
    <AppShell me={me} heading={t(SCREENS['/hang-doi'].titleKey)} width={screenWidth('/hang-doi')}>
      {/* Một câu cho mỗi lần áp có lệnh mới hoặc lệnh rời hàng đợi, và khi bắt đầu có thay đổi đang chờ
          ("2 lệnh mới đang chờ."); `key` đổi để câu giống lần trước vẫn được đọc lại. */}
      <p aria-live="polite" className="sr-only" data-slot="queue-announcement">
        {sentence && <span key={announcement?.seq}>{sentence}</span>}
      </p>
      <p role="status" className="sr-only">
        {queue.loading ? t('queue.loading') : switching ? t('queue.switching') : ''}
      </p>

      <div
        role="group"
        aria-label={t('queue.toolbar')}
        className="flex flex-wrap items-center gap-x-4 gap-y-2"
      >
        <RtgFilter rtg={search.rtg} onChange={changeRtg} />
        {queue.data && (
          <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-2">
            <Freshness
              // Bảng đang giữ bản cũ (thay đổi chờ ở nút) hay đang tạm dừng: độ mới là của bản đang hiện.
              updatedAt={(current?.pending || paused) && view?.snapshot.updatedAt !== undefined ? view.snapshot.updatedAt : queue.updatedAt}
              stale={queue.stale}
              refreshing={queue.refreshing}
              onRefresh={queue.refresh}
              paused={paused}
            />
            <Button
              variant="secondary"
              size="row"
              aria-pressed={paused}
              className="aria-pressed:border-ink aria-pressed:text-ink"
              onClick={() => setPaused((value) => !value)}
            >
              {paused ? <Play aria-hidden="true" className="size-4" /> : <Pause aria-hidden="true" className="size-4" />}
              {paused ? t('queue.resume') : t('queue.pause')}
            </Button>
          </div>
        )}
      </div>

      {queue.error ? (
        <LoadError
          message={t('queue.error')}
          error={queue.error}
          retrying={queue.refreshing}
          onRetry={queue.refresh}
        />
      ) : (
        <div
          ref={regionRef}
          data-slot="queue-region"
          className="flex min-w-0 flex-col gap-2"
          onFocus={() => setFocusInside(true)}
          onBlur={onRegionBlur}
          onPointerEnter={() => setPointerInside(true)}
          onPointerLeave={() => setPointerInside(false)}
        >
          {/* Hàng cố định trên bảng (không đẩy bảng khi nút hiện ra): nút áp thay đổi đang chờ, số lệnh. */}
          <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-2">
            {button && (
              <Button variant="primary" size="row" data-slot="queue-pending" onClick={applyPending}>
                {button.kind === 'new' ? (
                  <ListPlus aria-hidden="true" className="size-4" />
                ) : (
                  <RefreshCw aria-hidden="true" className="size-4" />
                )}
                {button.kind === 'new'
                  ? t('queue.pending.new', { count: formatInteger(button.count) })
                  : t('queue.pending.update')}
              </Button>
            )}
            {view && !switching && rows.length > 0 && (
              <p data-slot="queue-count" className="body-sm ml-auto text-slate tabular-nums">
                {count > rows.length
                  ? t('queue.partial', { shown: formatInteger(rows.length), count: formatInteger(count) })
                  : t('queue.total', { count: formatInteger(count) })}
              </p>
            )}
          </div>

          {view && !switching && rows.length === 0 ? (
            // Nhận focus (tabIndex -1) khi bảng đang có focus thành câu trống.
            <div ref={emptyRef} tabIndex={-1} role="status" className="rounded-xl bg-panel p-4 sm:p-6">
              <p className="body text-pretty text-slate">{emptyText(t, view.key)}</p>
            </div>
          ) : (
            <QueueTable
              ref={tableRef}
              rows={rows}
              newIds={view?.newIds ?? []}
              // Đổi lọc từ một lọc trống: chưa có dòng nào để giữ, hiện khung đang tải.
              loading={view === null || (switching && rows.length === 0)}
              busy={switching}
            />
          )}
        </div>
      )}
    </AppShell>
  )
}

function emptyText(t: TFunction, key: string): string {
  if (key === '') return t('queue.empty')
  if (key === NO_RTG) return t('queue.emptyNoRtg')
  return t('queue.emptyRtg', { rtg: key })
}

/** Chip lọc RTG: "Tất cả", từng RTG (GET /api/equipment, chỉ RTG, thứ tự máy chủ), "Chưa có RTG". */
function RtgFilter({ rtg, onChange }: { rtg: string | undefined; onChange: (rtg: string | undefined) => void }) {
  const { t } = useTranslation()
  const equipment = useQuery({
    queryKey: equipmentKeys.list,
    queryFn: () => unwrap(listEquipment()),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const rtgs = equipment.data ? rtgOptions(equipment.data.items) : undefined
  const value = rtg === undefined ? undefined : rtg === NO_RTG ? t('queue.filter.none') : rtg

  return (
    <ChipFilter label={t('queue.filter.label')} value={value} onClear={() => onChange(undefined)}>
      <ChipFilterOptions>
        <ChipFilterOption onSelect={() => onChange(undefined)}>{t('queue.filter.all')}</ChipFilterOption>
        {rtgs?.map((item) => (
          <ChipFilterOption key={item.code} onSelect={() => onChange(item.code)}>
            {item.code}
          </ChipFilterOption>
        ))}
        <ChipFilterOption onSelect={() => onChange(NO_RTG)}>{t('queue.filter.none')}</ChipFilterOption>
      </ChipFilterOptions>
      {rtgs === undefined ? (
        equipment.isError ? (
          <div className="flex flex-col items-start gap-2 px-3 py-2">
            <p className="body-sm text-pretty text-slate">{t('queue.filter.error')}</p>
            <Button
              variant="secondary"
              size="row"
              pending={equipment.isFetching}
              onClick={() => void equipment.refetch()}
            >
              {equipment.isFetching ? t('loadError.retrying') : t('loadError.retry')}
            </Button>
          </div>
        ) : (
          <p className="body-sm px-3 py-2 text-pretty text-slate">{t('queue.filter.loading')}</p>
        )
      ) : (
        rtgs.length === 0 && <p className="body-sm px-3 py-2 text-pretty text-slate">{t('queue.filter.empty')}</p>
      )}
    </ChipFilter>
  )
}

interface QueueTableProps {
  ref: Ref<HTMLDivElement>
  rows: readonly Item[]
  newIds: readonly number[]
  loading: boolean
  busy: boolean
}

/** Bảng hàng đợi: 8 cột, đúng thứ tự máy chủ trả. */
function QueueTable({ ref, rows, newIds, loading, busy }: QueueTableProps) {
  const { t } = useTranslation()
  const dash = t('queue.dash')

  const columns: DataTableColumn<Item>[] = [
    {
      id: 'code',
      header: t('queue.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span className="flex flex-col items-start gap-1">
          <span data-slot="order-code" className="mono-id">
            {row.code}
          </span>
          {newIds.includes(row.id) && (
            <Chip variant="source" icon={Plus} data-slot="new-chip">
              {t('queue.new')}
            </Chip>
          )}
        </span>
      ),
    },
    // Ngắt theo từ (không cắt giữa chữ như "contai-ner"): nhãn loại chỉ vài từ ngắn.
    { id: 'kind', header: t('queue.columns.kind'), className: '[overflow-wrap:normal]', cell: (row) => row.kind_label },
    {
      id: 'container',
      header: t('queue.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => <span className="mono-id">{row.container.number_display}</span>,
    },
    {
      id: 'route',
      header: t('queue.columns.route'),
      cell: (row) => {
        const { from, to } = routeParts(row, dash)
        return (
          // Hẹp thì xuống dòng sau mũi tên, không cắt giữa mã ô.
          <span data-slot="order-route" className="mono-id">
            <span className="whitespace-nowrap">{from} →</span> <span className="whitespace-nowrap">{to}</span>
          </span>
        )
      },
    },
    {
      id: 'rtg',
      header: t('queue.columns.rtg'),
      cell: (row) =>
        row.rtg_code ? <span className="mono-id whitespace-nowrap">{row.rtg_code}</span> : <span className="text-slate">{t('queue.noRtg')}</span>,
    },
    {
      id: 'status',
      header: t('queue.columns.status'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => <Chip variant={statusChip(row.status)}>{row.status_label}</Chip>,
    },
    {
      id: 'source',
      header: t('queue.columns.source'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        const source = sourceChip(row.target_source)
        if (!source) return <span className="text-slate">{dash}</span>
        return (
          <Chip variant="source" icon={SOURCE_ICONS[source.icon]}>
            {t(source.labelKey)}
          </Chip>
        )
      },
    },
    {
      id: 'reason',
      header: t('queue.columns.reason'),
      cell: (row) => (
        <span className="flex flex-col gap-0.5">
          <span data-slot="priority-reason">{row.priority_reason}</span>
          {row.issue && (
            <span data-slot="order-issue" className="flex items-start gap-1.5 text-status-warning-text">
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>{row.issue}</span>
            </span>
          )}
        </span>
      ),
    },
  ]

  return (
    <DataTable
      ref={ref}
      label={t('queue.tableLabel')}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.id}
      loading={loading}
      busy={busy}
      rowProps={(row) => (newIds.includes(row.id) ? { className: NEW_ROW_CLASS, 'data-new': 'true' } : undefined)}
    />
  )
}
