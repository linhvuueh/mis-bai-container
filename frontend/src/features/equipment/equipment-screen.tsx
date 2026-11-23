import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { OctagonX, Plus } from 'lucide-react'
import { useEffect, useRef, useState, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { listEquipment, type EquipmentListOut, type EquipmentOut, type EquipmentStatus } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { EquipmentStatusPanel } from '@/features/equipment/equipment-status-panel'
import { equipmentKeys } from '@/features/equipment/queries'
import {
  ASSIGN_RTG_BLOCKS,
  CREATE_EQUIPMENT,
  nextStatus,
  SET_EQUIPMENT_STATUS,
  UPDATE_EQUIPMENT,
} from '@/features/equipment/rules'
import { SCREENS } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'

// D10 · Thiết bị (FR-03, UX-DR61), trong trang Quản trị (subnav sau "Cấu hình bãi", trước "Tài
// khoản"). Bề mặt: Vận hành, máy tính · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: RTG
// nào phụ trách block nào, chiếc nào đang bảo trì? Khối lớn nhất là bảng thiết bị (data-table,
// STS trước RTG, trong mỗi loại theo mã, như máy chủ trả): mã, loại, trạng thái ("Bảo trì" là
// chip-paused, "Hoạt động" là chữ thường), block phụ trách ("F5, F6"; STS và RTG chưa có block
// là "—").
//
// Dữ liệu từ GET /api/equipment qua client sinh. Trạng thái: lần tải đầu là skeleton; tải lại
// giữ dòng cũ với `aria-busy`, nạp lại ngầm lỗi thì giữ dòng cũ và dòng trạng thái báo dữ liệu có
// thể chưa mới; lỗi tải lần đầu là thông điệp kèm "Thử lại". Chưa có thiết bị: "Chưa có
// thiết bị nào." (Điều độ/Quản trị có nút chính ngay trên).
//
// Điều độ/Quản trị (theo `me.permissions`): nút chính "Thêm thiết bị" (trang riêng); cột cuối
// mỗi hàng có link "Sửa" (trang riêng), "Gán block" (chỉ RTG, trang riêng) và nút "Chuyển bảo
// trì" / "Chuyển hoạt động" mở khối xác nhận ngay dưới hàng (equipment-status-panel.tsx), mỗi
// lúc một khối; bấm lại nút đang mở thì đóng. Đang chờ máy chủ thì mọi nút thao tác của mọi
// hàng `aria-disabled`. Thành công: hàng cập nhật tại chỗ theo thiết bị máy chủ trả
// (`setQueryData`), toast, khối đóng, focus về nút của hàng.
// Quản lý chỉ xem: không có nút chính, không có cột thao tác (ẩn hẳn, không hiện nút xám).

export function EquipmentScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const canCreate = me.permissions.includes(CREATE_EQUIPMENT)

  const equipment = useQuery({
    queryKey: equipmentKeys.list,
    queryFn: () => unwrap(listEquipment()),
    // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab.
    retry: false,
    refetchOnWindowFocus: false,
  })

  const createRef = useRef<HTMLAnchorElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  // "Thử lại" biến mất khi dữ liệu về: đưa focus tới vùng bảng (hoặc nút của thông báo lỗi nếu
  // vẫn lỗi) thay vì để rơi về <body>.
  const restoreFocus = useRef(false)
  const settled = !equipment.isPending && !equipment.isFetching

  useEffect(() => {
    if (!settled || !restoreFocus.current) return
    restoreFocus.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    const errorAction = errorRef.current?.querySelector<HTMLElement>('button')
    const target = errorAction ?? tableRef.current ?? createRef.current
    target?.focus()
  }, [settled])

  const firstLoad = equipment.isPending
  const busy = equipment.isSuccess && equipment.isFetching
  const list = equipment.data
  // Nạp lại ngầm lỗi (bảng cũ vẫn hiện): báo dữ liệu có thể chưa mới.
  const statusText = firstLoad
    ? t('equipment.loading')
    : busy
      ? t('equipment.refreshing')
      : equipment.isError && list !== undefined
        ? t('equipment.refreshError')
        : ''

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/thiet-bi'].titleKey)}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {canCreate && (
          <Button asChild>
            <Link ref={createRef} to="/quan-tri/thiet-bi/them">
              <Plus aria-hidden="true" />
              {t('equipment.create')}
            </Link>
          </Button>
        )}
        <p role="status" className="label text-muted-foreground">
          {statusText}
        </p>
      </div>

      {/* Lỗi tải chỉ thay bảng khi chưa có dữ liệu; nạp lại ngầm lỗi thì giữ bảng đang có. */}
      {equipment.isError && list === undefined ? (
        <LoadError
          ref={errorRef}
          error={toApiError(equipment.error)}
          retrying={equipment.isFetching}
          onRetry={() => {
            restoreFocus.current = true
            void equipment.refetch()
          }}
        />
      ) : list && list.items.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {t('equipment.empty')}
        </p>
      ) : (
        <EquipmentTable ref={tableRef} me={me} items={list?.items ?? []} loading={firstLoad} busy={busy} />
      )}
    </AdminFrame>
  )
}

function openerId(code: string): string {
  return `thiet-bi-${code}-trang-thai`
}

function panelId(code: string): string {
  return `thiet-bi-${code}-xac-nhan`
}

/** Đưa focus về nút đổi trạng thái của hàng (sau khi đóng khối). */
function focusOpener(code: string) {
  document.getElementById(openerId(code))?.focus()
}

interface OpenPanel {
  code: string
  target: EquipmentStatus
}

const TOAST_KEYS = {
  MAINTENANCE: 'equipment.toast.maintenance',
  ACTIVE: 'equipment.toast.active',
} as const satisfies Record<EquipmentStatus, string>

interface EquipmentTableProps {
  me: Me
  items: readonly EquipmentOut[]
  loading: boolean
  busy: boolean
  ref?: Ref<HTMLDivElement>
}

function EquipmentTable({ me, items, loading, busy, ref }: EquipmentTableProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const toast = useToast()
  const canUpdate = me.permissions.includes(UPDATE_EQUIPMENT)
  const canSetStatus = me.permissions.includes(SET_EQUIPMENT_STATUS)
  const canAssign = me.permissions.includes(ASSIGN_RTG_BLOCKS)
  // Khối đang mở (mỗi lúc một khối). Bản sao trong ref cho phản hồi về muộn: bảng đã gỡ (rời
  // màn) thì không đóng khối, không kéo focus đi.
  const [open, setOpenState] = useState<OpenPanel | null>(null)
  const openRef = useRef<OpenPanel | null>(null)
  // Khối đang chờ máy chủ: mọi nút thao tác của mọi hàng `aria-disabled`.
  const [actionPending, setActionPending] = useState(false)

  useEffect(
    () => () => {
      openRef.current = null
    },
    [],
  )

  function setOpen(next: OpenPanel | null) {
    openRef.current = next
    setOpenState(next)
  }

  function toggle(item: EquipmentOut) {
    // Bấm lại nút đang mở khối của chính nó: đóng (focus vẫn ở nút).
    if (openRef.current?.code === item.code) {
      setOpen(null)
      return
    }
    setOpen({ code: item.code, target: nextStatus(item.status) })
  }

  function cancel(code: string) {
    setOpen(null)
    focusOpener(code)
  }

  function done(code: string, target: EquipmentStatus, updated: EquipmentOut) {
    queryClient.setQueryData<EquipmentListOut>(equipmentKeys.list, (current) =>
      current && { ...current, items: current.items.map((item) => (item.code === code ? updated : item)) },
    )
    toast(t(TOAST_KEYS[target], { code: updated.code }))
    const current = openRef.current
    if (current && current.code === code) {
      setOpen(null)
      focusOpener(updated.code)
    }
  }

  const columns: DataTableColumn<EquipmentOut>[] = [
    // Mã (tối đa 20 ký tự), loại và trạng thái là chữ ngắn đã biết: một dòng (mã không ngắt sau
    // dấu gạch ngang, chip không gãy đôi); cột block và cột thao tác nhận phần còn lại.
    {
      id: 'code',
      header: t('equipment.columns.code'),
      className: 'whitespace-nowrap',
      cell: (item) => <span className="mono-id">{item.code}</span>,
    },
    {
      id: 'type',
      header: t('equipment.columns.type'),
      className: 'whitespace-nowrap',
      cell: (item) => t(`equipment.types.${item.type}`),
    },
    {
      id: 'status',
      header: t('equipment.columns.status'),
      className: 'whitespace-nowrap',
      cell: (item) =>
        item.status === 'MAINTENANCE' ? (
          <Chip variant="paused">{t('equipment.status.MAINTENANCE')}</Chip>
        ) : (
          t('equipment.status.ACTIVE')
        ),
    },
    {
      id: 'blocks',
      header: t('equipment.columns.blocks'),
      // Danh sách mã block: xuống dòng sau dấu phẩy, không cắt giữa mã.
      className: 'max-lg:min-w-40 [overflow-wrap:normal]',
      cell: (item) =>
        item.blocks.length > 0 ? (
          <span className="mono-id">{item.blocks.join(', ')}</span>
        ) : (
          <span className="text-muted-foreground">{t('equipment.noBlocks')}</span>
        ),
    },
  ]
  if (canUpdate || canSetStatus || canAssign) {
    columns.push({
      id: 'actions',
      header: <span className="sr-only">{t('equipment.columns.actions')}</span>,
      // Từ 1280px cột rộng cố định đủ ba nút trên một dòng; hẹp hơn thì nút xếp theo chỗ còn
      // lại, mỗi nút không ngắt chữ.
      className: 'max-lg:min-w-56 xl:w-[23rem]',
      cell: (item) => (
        <RowActions
          item={item}
          canUpdate={canUpdate}
          canSetStatus={canSetStatus}
          canAssign={canAssign}
          open={open?.code === item.code}
          disabled={actionPending}
          onToggle={() => toggle(item)}
        />
      ),
    })
  }

  return (
    <DataTable
      ref={ref}
      label={t('equipment.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(item) => item.code}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-200"
      expandedRow={(item) =>
        open && open.code === item.code ? (
          <EquipmentStatusPanel
            key={open.target}
            id={panelId(item.code)}
            equipment={item}
            target={open.target}
            onCancel={() => cancel(item.code)}
            onDone={(updated) => done(item.code, open.target, updated)}
            onPendingChange={setActionPending}
          />
        ) : null
      }
    />
  )
}

interface RowActionsProps {
  item: EquipmentOut
  canUpdate: boolean
  canSetStatus: boolean
  canAssign: boolean
  /** Khối đổi trạng thái đang mở dưới hàng này. */
  open: boolean
  /** Một thao tác đang chờ máy chủ: mọi nút `aria-disabled`. */
  disabled: boolean
  onToggle: () => void
}

/** Nút của hàng: "Sửa", "Gán block" (chỉ RTG), "Chuyển bảo trì"/"Chuyển hoạt động"; tên đọc kèm
 *  mã thiết bị. */
function RowActions({ item, canUpdate, canSetStatus, canAssign, open, disabled, onToggle }: RowActionsProps) {
  const { t } = useTranslation()
  const { code } = item
  const toMaintenance = item.status === 'ACTIVE'

  return (
    <div className="flex flex-wrap gap-2">
      {canUpdate && (
        <Button asChild variant="secondary" size="row" aria-disabled={disabled || undefined}>
          <Link to="/quan-tri/thiet-bi/$code" params={{ code }} aria-label={t('equipment.editLabel', { code })}>
            {t('equipment.edit')}
          </Link>
        </Button>
      )}
      {canAssign && item.type === 'RTG' && (
        <Button asChild variant="secondary" size="row" aria-disabled={disabled || undefined}>
          <Link
            to="/quan-tri/thiet-bi/$code/gan-block"
            params={{ code }}
            aria-label={t('equipment.assignLabel', { code })}
          >
            {t('equipment.assign')}
          </Link>
        </Button>
      )}
      {canSetStatus && (
        <Button
          id={openerId(code)}
          variant="secondary"
          size="row"
          aria-label={t(toMaintenance ? 'equipment.toMaintenanceLabel' : 'equipment.toActiveLabel', { code })}
          aria-expanded={open}
          aria-controls={open ? panelId(code) : undefined}
          aria-disabled={disabled || undefined}
          onClick={onToggle}
        >
          {toMaintenance ? t('equipment.toMaintenance') : t('equipment.toActive')}
        </Button>
      )}
    </div>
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
          <span>{t('equipment.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{error.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('equipment.retrying') : t('equipment.retry')}
      </Button>
    </div>
  )
}
