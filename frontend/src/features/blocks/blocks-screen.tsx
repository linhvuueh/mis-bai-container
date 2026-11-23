import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { listBlocks, loadDefaultBlocks, type BlockListOut, type BlockOut } from '@/client'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { useToast } from '@/components/ui/toast'
import { blockKeys } from '@/features/blocks/queries'
import { LOAD_DEFAULT_BLOCKS, UPDATE_BLOCK_LAYOUT } from '@/features/blocks/rules'
import { YardPreview } from '@/features/blocks/yard-preview'
import { AdminFrame } from '@/features/admin/admin-frame'
import { SCREENS } from '@/features/shell/screens'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// D9 · Cấu hình bãi (FR-02, UX-DR60), mục đầu của trang Quản trị. Bề mặt: Vận hành, máy tính ·
// Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: bãi trong MIS có khớp layout thật không?
// Khối lớn nhất là bảng 24 block (data-table, theo vị trí F1…F12 rồi H1…H12 như máy chủ trả),
// cạnh đó (từ 1280px; hẹp hơn thì bên dưới) là xem trước layout (yard-preview.tsx).
//
// Dữ liệu từ GET /api/blocks qua client sinh. Trạng thái: lần tải đầu là skeleton; tải lại giữ
// dòng cũ với `aria-busy`; lỗi tải là thông điệp kèm "Thử lại".
//
// Điều độ/Quản trị (theo `me.permissions`):
// - Nút chính "Nạp cấu hình mặc định" gửi POST /api/blocks/load-defaults qua bộ gửi hành động
//   (src/lib/actions.ts: mỗi lần bấm một Idempotency-Key). Lỗi mạng hay 5xx: thông điệp kèm
//   "Thử lại" (gửi lại cùng key). 409 (người khác vừa nạp): câu của máy chủ. 409 hay lỗi gửi
//   lại được thì nạp lại danh sách ngầm, vì máy chủ có thể đã có block. Nạp xong: bảng theo
//   danh sách máy chủ trả và toast.
// - Bãi đã có block: nút nạp `aria-disabled` kèm dòng lý do. Mỗi hàng có link "Sửa" dạng nút
//   (tên đọc kèm mã block) tới trang sửa riêng.
// Quản lý chỉ xem: không có nút nạp, không có link "Sửa" (ẩn hẳn, không hiện nút xám).

export function BlocksScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const toast = useToast()
  const canLoad = me.permissions.includes(LOAD_DEFAULT_BLOCKS)
  const canEdit = me.permissions.includes(UPDATE_BLOCK_LAYOUT)

  const blocks = useQuery({
    queryKey: blockKeys.list,
    queryFn: () => unwrap(listBlocks()),
    // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab.
    retry: false,
    refetchOnWindowFocus: false,
  })

  const load = useAction<null, BlockListOut>((_vars, options) => loadDefaultBlocks({ ...options }), {
    onSuccess: (result) => {
      queryClient.setQueryData<BlockListOut>(blockKeys.list, result)
      toast(t('blocks.toast.loaded', { count: result.count }))
    },
    onError: (error) => {
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      // 409: người khác vừa nạp; mạng, 5xx: có thể đã nạp xong mà mất phản hồi. Nạp lại danh
      // sách ngầm để bảng đúng với máy chủ.
      if (error.status === 409 || isRetryable(error)) void queryClient.invalidateQueries({ queryKey: blockKeys.list })
    },
  })

  const loadRef = useRef<HTMLButtonElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  const hasBlocksNoteId = useId()
  const statusId = useId()
  const listErrorId = useId()
  // "Thử lại" của lỗi tải biến mất khi dữ liệu về: đưa focus tới vùng bảng (hoặc nút của thông
  // báo lỗi nếu vẫn lỗi) thay vì để rơi về <body>.
  const restoreFocus = useRef(false)
  const settled = !blocks.isPending && !blocks.isFetching

  useEffect(() => {
    if (!settled || !restoreFocus.current) return
    restoreFocus.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    const errorAction = errorRef.current?.querySelector<HTMLElement>('button')
    const target = errorAction ?? tableRef.current ?? loadRef.current
    target?.focus()
  }, [settled])

  const firstLoad = blocks.isPending
  const busy = blocks.isSuccess && blocks.isFetching
  const list = blocks.data
  const hasBlocks = list !== undefined && list.items.length > 0
  // Lỗi của lần nạp (401 thì đang về trang đăng nhập). Lỗi mạng, 5xx mà danh sách nạp lại đã có
  // block (máy chủ thật ra đã nạp xong): không còn gì để báo. Câu 409 của máy chủ vẫn hiện.
  const loadError =
    load.error && load.error.status !== 401 && !(hasBlocks && load.retryable) ? load.error : null
  // Lý do nút nạp đang `aria-disabled`: đã có block, đang tải, hoặc lỗi tải danh sách.
  const loadBlockedBy = hasBlocks
    ? hasBlocksNoteId
    : list === undefined
      ? blocks.isError
        ? listErrorId
        : statusId
      : undefined

  function retryLoad() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút nạp (đang ghi tên thao tác).
    loadRef.current?.focus()
    load.retry()
  }

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/cau-hinh-bai'].titleKey)}>
      <div className="flex flex-col items-start gap-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {canLoad && (
            <Button
              ref={loadRef}
              className="min-w-68"
              pending={load.pending}
              // Chưa biết bãi có block chưa (đang tải, lỗi tải), hoặc đã có block: không nạp.
              aria-disabled={list === undefined || hasBlocks || undefined}
              aria-describedby={loadBlockedBy}
              onClick={() => load.run(null)}
            >
              {load.pending ? t('blocks.loadingDefaults') : t('blocks.loadDefaults')}
            </Button>
          )}
          {canLoad && hasBlocks && (
            <p id={hasBlocksNoteId} className="body-sm text-pretty text-slate">
              {t('blocks.hasBlocks')}
            </p>
          )}
          <p id={statusId} role="status" className="label text-muted-foreground">
            {firstLoad ? t('blocks.loading') : busy ? t('blocks.refreshing') : ''}
          </p>
        </div>

        {loadError && (
          <div role="alert" className="flex flex-col items-start gap-3">
            <div className="body-sm flex items-start gap-2 text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <div className="flex min-w-0 flex-col">
                <p className="font-medium">{t('blocks.loadDefaultsFailed')}</p>
                <p className="break-words">{loadError.message}</p>
              </div>
            </div>
            {load.retryable && !hasBlocks && (
              <Button variant="secondary" className="min-w-32" onClick={retryLoad}>
                {t('blocks.retry')}
              </Button>
            )}
          </div>
        )}
      </div>

      {/* Lỗi tải chỉ thay bảng khi chưa có dữ liệu; nạp lại ngầm lỗi thì giữ bảng đang có. */}
      {blocks.isError && list === undefined ? (
        <LoadError
          ref={errorRef}
          messageId={listErrorId}
          error={toApiError(blocks.error)}
          retrying={blocks.isFetching}
          onRetry={() => {
            restoreFocus.current = true
            void blocks.refetch()
          }}
        />
      ) : list && list.items.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {canLoad ? t('blocks.empty') : t('blocks.emptyReadOnly')}
        </p>
      ) : (
        <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1fr)_22rem] xl:items-start xl:gap-4">
          <BlocksTable ref={tableRef} blocks={list?.items ?? []} loading={firstLoad} busy={busy} canEdit={canEdit} />
          {list && list.items.length > 0 && <YardPreview blocks={list.items} />}
        </div>
      )}
    </AdminFrame>
  )
}

interface BlocksTableProps {
  blocks: readonly BlockOut[]
  loading: boolean
  busy: boolean
  /** Có quyền sửa bố cục: thêm cột link "Sửa". */
  canEdit: boolean
  ref?: Ref<HTMLDivElement>
}

/** Cột số: căn phải, số tabular. */
const NUMBER_COLUMN = 'text-right tabular-nums'

function BlocksTable({ blocks, loading, busy, canEdit, ref }: BlocksTableProps) {
  const { t } = useTranslation()

  const columns: DataTableColumn<BlockOut>[] = [
    {
      id: 'code',
      header: t('blocks.columns.code'),
      cell: (block) => <span className="mono-id">{block.code}</span>,
    },
    { id: 'rows', header: t('blocks.columns.rows'), className: NUMBER_COLUMN, cell: (block) => formatInteger(block.rows) },
    { id: 'bays', header: t('blocks.columns.bays'), className: NUMBER_COLUMN, cell: (block) => formatInteger(block.bays) },
    { id: 'tiers', header: t('blocks.columns.tiers'), className: NUMBER_COLUMN, cell: (block) => formatInteger(block.tiers) },
    {
      id: 'tier-limit',
      header: t('blocks.columns.tierLimit'),
      className: NUMBER_COLUMN,
      cell: (block) => formatInteger(block.tier_limit),
    },
    {
      id: 'direction',
      header: t('blocks.columns.direction'),
      // Chữ ngắn đã biết: chỉ xuống dòng ở khoảng trắng, không cắt giữa chữ.
      className: '[overflow-wrap:normal]',
      cell: (block) => t(`blocks.directions.${block.direction}`),
    },
    {
      id: 'special-zone',
      header: t('blocks.columns.specialZone'),
      className: '[overflow-wrap:normal]',
      cell: (block) => t(`blocks.zones.${block.special_zone}`),
    },
    {
      id: 'reefer-plugs',
      header: t('blocks.columns.reeferPlugs'),
      className: NUMBER_COLUMN,
      cell: (block) => formatInteger(block.reefer_plugs),
    },
  ]
  if (canEdit) {
    columns.push({
      id: 'actions',
      header: <span className="sr-only">{t('blocks.columns.actions')}</span>,
      className: 'w-20',
      cell: (block) => (
        <Button asChild variant="secondary" size="row">
          <Link
            to="/quan-tri/cau-hinh-bai/$code"
            params={{ code: block.code }}
            aria-label={t('blocks.editLabel', { code: block.code })}
          >
            {t('blocks.edit')}
          </Link>
        </Button>
      ),
    })
  }

  return (
    <DataTable
      ref={ref}
      label={t('blocks.tableLabel')}
      columns={columns}
      rows={blocks}
      rowKey={(block) => block.code}
      loading={loading}
      busy={busy}
      skeletonRows={8}
      minWidthClassName="min-w-160"
    />
  )
}

interface LoadErrorProps {
  error: ApiError
  retrying: boolean
  onRetry: () => void
  /** id của phần chữ (không gồm nút), làm lý do cho nút nạp đang `aria-disabled`. */
  messageId: string
  ref?: Ref<HTMLDivElement>
}

/** Lỗi tải cấu hình bãi: câu chung, câu của máy chủ (hoặc lỗi mạng), nút "Thử lại". */
function LoadError({ error, retrying, onRetry, messageId, ref }: LoadErrorProps) {
  const { t } = useTranslation()

  return (
    <div ref={ref} role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div id={messageId} className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('blocks.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{error.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('blocks.retrying') : t('blocks.retry')}
      </Button>
    </div>
  )
}
