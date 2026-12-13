import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { FileUp, OctagonX, Plus } from 'lucide-react'
import { useEffect, useRef, useState, type Ref, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { listVesselVisits, type VesselVisitRowOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { DISCHARGE_LIST_KIND, LOAD_LIST_KIND, START_IMPORT, VESSEL_VISITS_KIND } from '@/features/imports/rules'
import { SCREENS } from '@/features/shell/screens'
import { CANCEL_VESSEL_VISIT, canCancelVisit, isCancelled } from '@/features/vessel-visits/cancel-rules'
import { CancelVisitPanel } from '@/features/vessel-visits/cancel-visit-panel'
import { VESSEL_VISIT_LIST_LIMIT, vesselVisitKeys } from '@/features/vessel-visits/queries'
import { CREATE_VESSEL_VISIT, isCutoffNear, UPDATE_VESSEL_VISIT, visitCode } from '@/features/vessel-visits/rules'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatCutoff, formatInteger, formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { useServerNow } from '@/lib/server-clock'

// D4 · Tàu/chuyến (FR-01, UX-DR55), mục đầu của trang Quản trị (subnav trước "Cấu hình bãi").
// Bề mặt: Vận hành, máy tính · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: chuyến nào
// sắp cut-off? Khối lớn nhất là bảng chuyến (data-table, ETA sớm trước như máy chủ trả): tàu
// ("MSC ANNA / 245N"), hãng tàu, bến, ETA, ETB, ETD (giờ ngắn "14:00 15/11"), cut-off đếm ngược
// kèm giờ ("còn 4 giờ 20 phút · 14:00 15/11"; đã qua: "Đã qua cut-off · 14:00 15/11"), số lệnh
// (story 6.1 phần B: `order_count`, số lệnh chưa hủy thuộc kế hoạch tàu của chuyến; căn phải, null hiện
// "—" phòng hờ, vì máy chủ chỉ trả null cho vai trò không mở được D4).
//
// Đếm ngược theo giờ máy chủ (src/lib/server-clock.ts, độ lệch đo từ GET /api/meta), tự cập nhật
// ở đầu mỗi phút, không nằm trong vùng `aria-live`. Còn ≤ `cutoff_warning_hours` (GET /api/meta)
// thì ô cut-off là `chip-warning`; chưa tới ngưỡng hay đã qua thì chữ thường.
//
// Dữ liệu từ GET /api/vessel-visits?limit=200 qua client sinh (không phân trang); tổng lớn hơn
// số dòng thì ghi "Đang hiện n/tổng chuyến". Trạng thái: lần tải đầu (cả meta) là skeleton; tải
// lại giữ dòng cũ với `aria-busy`, nạp lại ngầm lỗi thì giữ dòng cũ và dòng trạng thái báo dữ
// liệu có thể chưa mới; lỗi tải lần đầu là thông điệp kèm "Thử lại". Chưa có chuyến: "Chưa có
// chuyến nào." (Điều độ/Quản trị có nút chính ngay trên).
//
// Điều độ/Quản trị (theo `me.permissions`): nút chính "Thêm chuyến" (trang riêng), cột cuối mỗi
// hàng có link "Sửa" (trang riêng). Quản lý chỉ xem: không có nút chính, không có cột thao tác
// (ẩn hẳn, không hiện nút xám). Các nút phụ cùng quyền `start_import`, mỗi nút mở D8 với loại chọn sẵn
// (`?loai=`): "Import từ file" (tàu/chuyến, story 2.10 phần C), "Import danh sách dỡ" và "Import danh
// sách xếp" (story 6.1 phần B; hai nút thay cho một vì chưa có menu, để loại luôn chọn sẵn). Quản lý
// không có quyền này nên không thấy nút nào.
//
// Hủy chuyến (story 6.6 phần B, quyền `cancel_vessel_visit`): hàng chưa hủy có nút "Hủy chuyến" cạnh "Sửa";
// bấm mở khối ngay dưới hàng (cancel-visit-panel.tsx: câu hỏi một bước nêu số kế hoạch, số lệnh bị hủy, ô lý
// do bắt buộc), mỗi lúc một khối. Xong: toast, đóng khối, đọc lại bảng (focus về vùng bảng). Chuyến đã hủy
// vẫn hiện (D4 là sổ chuyến) với badge "Đã hủy" cạnh mã, cut-off chỉ hiện giờ (không đếm ngược, không
// cảnh báo), không có "Sửa" hay "Hủy chuyến".

/** Các nút import của D4, theo thứ tự hiện: mỗi nút mở D8 với loại chọn sẵn. */
const IMPORT_LINKS = [
  { kind: VESSEL_VISITS_KIND, labelKey: 'vesselVisits.import' },
  { kind: DISCHARGE_LIST_KIND, labelKey: 'vesselVisits.importDischarge' },
  { kind: LOAD_LIST_KIND, labelKey: 'vesselVisits.importLoad' },
] as const

export function VesselVisitsScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const canCreate = me.permissions.includes(CREATE_VESSEL_VISIT)
  const canImport = me.permissions.includes(START_IMPORT)

  const visits = useQuery({
    queryKey: vesselVisitKeys.list,
    queryFn: () => unwrap(listVesselVisits({ query: { limit: VESSEL_VISIT_LIST_LIMIT } })),
    // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab.
    retry: false,
    refetchOnWindowFocus: false,
  })
  // Ngưỡng cảnh báo và độ lệch đồng hồ. Cùng tùy chọn với bộ theo dõi phiên (src/lib/session.ts:
  // thử lại mãi), để hai nơi đọc meta không giành nhau cách thử lại; meta thường đã có sẵn trong
  // cache từ lúc đăng nhập.
  const meta = useQuery({ ...metaQuery, retry: true })

  const createRef = useRef<HTMLAnchorElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  // "Thử lại" biến mất khi dữ liệu về: đưa focus tới vùng bảng (hoặc nút của thông báo lỗi nếu
  // vẫn lỗi) thay vì để rơi về <body>.
  const restoreFocus = useRef(false)
  const settled = !visits.isPending && !visits.isFetching && meta.data !== undefined

  useEffect(() => {
    if (!settled || !restoreFocus.current) return
    restoreFocus.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    const errorAction = errorRef.current?.querySelector<HTMLElement>('button')
    const target = errorAction ?? tableRef.current ?? createRef.current
    target?.focus()
  }, [settled])

  const page = visits.data
  const warningHours = meta.data?.cutoff_warning_hours
  const firstLoad = visits.isPending || warningHours === undefined
  const busy = visits.isSuccess && visits.isFetching
  const shown = page?.items.length ?? 0
  // Nạp lại ngầm lỗi (bảng cũ vẫn hiện): báo dữ liệu có thể chưa mới.
  const statusText = firstLoad
    ? t('vesselVisits.loading')
    : busy
      ? t('vesselVisits.refreshing')
      : visits.isError && page !== undefined
        ? t('vesselVisits.refreshError')
        : ''

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/tau-chuyen'].titleKey)}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {canCreate && (
          <Button asChild>
            <Link ref={createRef} to="/quan-tri/tau-chuyen/them">
              <Plus aria-hidden="true" />
              {t('vesselVisits.create')}
            </Link>
          </Button>
        )}
        {canImport &&
          IMPORT_LINKS.map(({ kind, labelKey }) => (
            <Button key={kind} asChild variant="secondary">
              <Link to="/quan-tri/import" search={{ loai: kind }}>
                <FileUp aria-hidden="true" />
                {t(labelKey)}
              </Link>
            </Button>
          ))}
        {page && page.count > shown && (
          <p className="body-sm text-slate">{t('vesselVisits.partial', { shown, count: page.count })}</p>
        )}
        <p role="status" className="label text-muted-foreground">
          {statusText}
        </p>
      </div>

      {/* Lỗi tải chỉ thay bảng khi chưa có dữ liệu; nạp lại ngầm lỗi thì giữ bảng đang có. */}
      {visits.isError && page === undefined ? (
        <LoadError
          ref={errorRef}
          error={toApiError(visits.error)}
          retrying={visits.isFetching}
          onRetry={() => {
            restoreFocus.current = true
            void visits.refetch()
          }}
        />
      ) : page && page.items.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {t('vesselVisits.empty')}
        </p>
      ) : (
        <VesselVisitsTable
          ref={tableRef}
          me={me}
          items={firstLoad ? [] : (page?.items ?? [])}
          loading={firstLoad}
          busy={busy}
          warningHours={warningHours ?? 0}
        />
      )}
    </AdminFrame>
  )
}

interface VesselVisitsTableProps {
  me: Me
  items: readonly VesselVisitRowOut[]
  loading: boolean
  busy: boolean
  /** `cutoff_warning_hours` của GET /api/meta. */
  warningHours: number
  /** Vùng bảng: nhận focus khi nút vừa bấm biến mất (vd. sau khi hủy chuyến). */
  ref: RefObject<HTMLDivElement | null>
}

/** id của nút "Hủy chuyến" của hàng (trả focus về đây khi khối đóng) và của khối (`aria-controls`). */
function cancelOpenerId(visitId: number): string {
  return `tau-chuyen-${visitId}-huy`
}

function cancelPanelId(visitId: number): string {
  return `tau-chuyen-${visitId}-huy-khoi`
}

function VesselVisitsTable({ me, items, loading, busy, warningHours, ref }: VesselVisitsTableProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const toast = useToast()
  const canUpdate = me.permissions.includes(UPDATE_VESSEL_VISIT)
  const canCancel = me.permissions.includes(CANCEL_VESSEL_VISIT)
  // Chuyến đang mở khối "Hủy chuyến" (mỗi lúc một khối) và khối đang chờ máy chủ (mọi nút "Hủy chuyến"
  // khác `aria-disabled`).
  const [cancelOpen, setCancelOpen] = useState<number | null>(null)
  const [cancelPending, setCancelPending] = useState(false)

  function toggleCancel(visitId: number) {
    if (cancelPending) return
    setCancelOpen((current) => (current === visitId ? null : visitId))
  }

  function closeCancel(visitId: number) {
    setCancelOpen(null)
    // Hàng đã thành "Đã hủy" (đọc lại sau 409) thì không còn nút: focus về vùng bảng.
    const opener = document.getElementById(cancelOpenerId(visitId))
    if (opener) opener.focus()
    else ref.current?.focus()
  }

  function cancelled(text: string) {
    setCancelOpen(null)
    // Hàng vừa hủy không còn nút: focus về vùng bảng (không rơi về <body>).
    ref.current?.focus()
    toast(text)
    void queryClient.resetQueries({ queryKey: vesselVisitKeys.list })
  }
  // Giờ máy chủ, đổi ở đầu mỗi phút: chỉ bảng vẽ lại, không đọc lại API.
  const now = useServerNow()

  const time = (value: string) => (
    <time dateTime={value} className="tabular-nums">
      {formatShortDateTime(value)}
    </time>
  )
  // Giờ và ngày trên một dòng; 1024–1279px nhường chỗ cho cột tàu và cột cut-off: giờ và ngày được
  // xuống hai dòng, chỉ ngắt ở khoảng trắng (không cắt giữa "14:00" hay "15/11"), đệm ngang 8px để
  // cột số lệnh vừa khung 1024px.
  const timeColumn = 'whitespace-nowrap lg:max-xl:whitespace-normal lg:max-xl:px-2 [overflow-wrap:normal]'

  const columns: DataTableColumn<VesselVisitRowOut>[] = [
    {
      id: 'vessel',
      header: t('vesselVisits.columns.vessel'),
      className: 'max-lg:min-w-40',
      cell: (visit) =>
        isCancelled(visit) ? (
          <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-medium">{visitCode(visit)}</span>
            <Chip variant="cancelled">
              {t('vesselVisits.cancelled')}
            </Chip>
          </span>
        ) : (
          <span className="font-medium">{visitCode(visit)}</span>
        ),
    },
    {
      id: 'line',
      header: t('vesselVisits.columns.line'),
      // 1024–1279px giữ 80px: tên hãng ngắn ("Evergreen", "CMA CGM") không bị cắt giữa chữ.
      className: 'max-lg:min-w-32 lg:max-xl:min-w-20',
      cell: (visit) => visit.line,
    },
    {
      id: 'berth',
      header: t('vesselVisits.columns.berth'),
      // 1024–1279px nhường chỗ cho cột số lệnh: "Bến 2" được xuống hai dòng như các cột giờ, chỉ ngắt ở
      // khoảng trắng.
      className: 'whitespace-nowrap lg:max-xl:whitespace-normal [overflow-wrap:normal]',
      cell: (visit) => t('vesselVisits.berth', { berth: visit.berth }),
    },
    {
      id: 'eta',
      header: t('vesselVisits.columns.eta'),
      sort: 'ascending',
      className: timeColumn,
      cell: (visit) => time(visit.eta),
    },
    {
      id: 'etb',
      header: t('vesselVisits.columns.etb'),
      className: timeColumn,
      cell: (visit) => time(visit.etb),
    },
    {
      id: 'etd',
      header: t('vesselVisits.columns.etd'),
      className: timeColumn,
      cell: (visit) => time(visit.etd),
    },
    {
      id: 'cutoff',
      header: t('vesselVisits.columns.cutoff'),
      // Đếm ngược và giờ: từ 1280px trên một dòng (chip không gãy); hẹp hơn thì chỉ xuống dòng ở
      // khoảng trắng, không cắt giữa chữ. 1024–1279px giữ 152px, đệm ngang 8px (chữ còn 136px) để chip
      // không gãy quá hai dòng; cột tàu nhường chỗ (tổng độ rộng tối thiểu các cột, kể cả cột "Hủy chuyến"
      // của story 6.6, vẫn vừa khung 1024px, cả khi font web chưa nạp xong và font dự phòng rộng hơn).
      className: 'max-lg:min-w-56 lg:max-xl:min-w-38 lg:max-xl:px-2 [overflow-wrap:normal] xl:whitespace-nowrap',
      // Chuyến đã hủy: chỉ giờ cut-off, không đếm ngược, không cảnh báo.
      cell: (visit) =>
        isCancelled(visit) ? time(visit.cutoff) : <CutoffCell cutoff={visit.cutoff} now={now} warningHours={warningHours} />,
    },
    {
      id: 'orders',
      header: t('vesselVisits.columns.orders'),
      // Cột hẹp: số căn phải, không ngắt ("1.800"). 1024–1279px tiêu đề "Số lệnh" được xuống hai dòng
      // (chỉ ở khoảng trắng), đệm ngang 8px, để cả bảng vẫn vừa khung 1024px.
      className:
        'text-right whitespace-nowrap tabular-nums lg:max-xl:whitespace-normal lg:max-xl:px-2 [overflow-wrap:normal]',
      cell: (visit) =>
        visit.order_count === null ? t('vesselVisits.noOrderCount') : formatInteger(visit.order_count),
    },
  ]
  if (canUpdate || canCancel) {
    columns.push({
      id: 'actions',
      header: <span className="sr-only">{t('vesselVisits.columns.actions')}</span>,
      // 1024–1535px: "Sửa" và "Hủy chuyến" xếp chồng (cột rộng bằng nút dài hơn), đệm ngang 4px, để bảng
      // vẫn vừa khung 1024px và 1280px (cột cut-off không gãy dòng từ 1280px); từ 1536px hai nút trên một dòng.
      className: 'whitespace-nowrap lg:max-2xl:px-1',
      // Chuyến đã hủy: không sửa, không hủy lại được (ô trống).
      cell: (visit) =>
        isCancelled(visit) ? null : (
          <div className="flex items-center gap-2 lg:max-2xl:flex-col lg:max-2xl:items-stretch">
            {canUpdate && (
              <Button asChild variant="secondary" size="row">
                <Link
                  to="/quan-tri/tau-chuyen/$id"
                  params={{ id: String(visit.id) }}
                  aria-label={t('vesselVisits.editLabel', { code: visitCode(visit) })}
                >
                  {t('vesselVisits.edit')}
                </Link>
              </Button>
            )}
            {canCancelVisit(visit, me) && (
              <Button
                id={cancelOpenerId(visit.id)}
                type="button"
                variant="secondary"
                size="row"
                data-slot="vessel-visit-cancel-open"
                aria-label={t('vesselVisits.cancel.openLabel', { code: visitCode(visit) })}
                aria-expanded={cancelOpen === visit.id}
                aria-controls={cancelOpen === visit.id ? cancelPanelId(visit.id) : undefined}
                aria-disabled={(cancelPending && cancelOpen !== visit.id) || undefined}
                onClick={() => toggleCancel(visit.id)}
              >
                {t('vesselVisits.cancel.open')}
              </Button>
            )}
          </div>
        ),
    })
  }

  return (
    <DataTable
      ref={ref}
      label={t('vesselVisits.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(visit) => visit.id}
      loading={loading}
      busy={busy}
      expandedRow={(visit) =>
        cancelOpen === visit.id ? (
          <CancelVisitPanel
            id={cancelPanelId(visit.id)}
            visit={visit}
            onClose={() => closeCancel(visit.id)}
            onDone={cancelled}
            onPendingChange={setCancelPending}
          />
        ) : null
      }
    />
  )
}

interface CutoffCellProps {
  cutoff: string
  /** Giờ máy chủ (ms). */
  now: number
  warningHours: number
}

/** Cut-off đếm ngược kèm giờ; còn ≤ ngưỡng thì `chip-warning` (icon tam giác và chữ, không chỉ
 *  có màu). */
function CutoffCell({ cutoff, now, warningHours }: CutoffCellProps) {
  const text = (
    <time dateTime={cutoff} className="tabular-nums">
      {formatCutoff(cutoff, now)}
    </time>
  )
  if (!isCutoffNear(cutoff, now, warningHours)) return text
  return (
    <Chip variant="warning" className="[overflow-wrap:normal]">
      {text}
    </Chip>
  )
}

interface LoadErrorProps {
  error: ApiError
  retrying: boolean
  onRetry: () => void
  ref?: Ref<HTMLDivElement>
}

/** Lỗi tải bảng: câu chung, câu của máy chủ (hoặc lỗi mạng), nút "Thử lại". */
function LoadError({ error, retrying, onRetry, ref }: LoadErrorProps) {
  const { t } = useTranslation()

  return (
    <div ref={ref} role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('vesselVisits.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{error.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('vesselVisits.retrying') : t('vesselVisits.retry')}
      </Button>
    </div>
  )
}
