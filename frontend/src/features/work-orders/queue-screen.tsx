import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import type { TFunction } from 'i18next'
import { ListPlus, Pause, Play, Plus, RefreshCw, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState, type FocusEvent, type ReactNode, type Ref } from 'react'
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
import { useToast } from '@/components/ui/toast'
import { rtgOptions } from '@/features/cabin/shift-label'
import { equipmentKeys } from '@/features/equipment/queries'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { QueueActionPanel } from '@/features/work-orders/queue-action-panels'
import {
  ACTION_PERMISSIONS,
  actionGone,
  actionApplies,
  actionLock,
  actionWithdrawn,
  oldTargetLine,
  openerId,
  panelId,
  QUEUE_ACTIONS,
  RETARGET_WORK_ORDER,
  toggleAction,
  type OpenAction,
  type QueueActionKind,
} from '@/features/work-orders/queue-actions'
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
} from '@/features/work-orders/queue'
import { toggleExpanded } from '@/features/work-orders/optimizer'
import { OptimizerPanel, OptimizerToggle } from '@/features/work-orders/optimizer-details'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { attentionKeys } from '@/features/yard-overview/attention'
import { yardOverviewKeys } from '@/features/yard-overview/queries'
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
// Điều chỉnh lệnh (story 4.8 phần B; FR-12c, UX-DR30, UX-DR34): Điều độ/Quản trị (quyền
// `retarget_work_order`) có cột thứ 9 "Thao tác", mỗi hàng ba nút "Sửa ô đích", "Chuyển RTG", "Hủy lệnh"
// (tên đọc kèm mã lệnh; máy chủ báo `reassign` LOCKED thì "Chuyển RTG" `aria-disabled` kèm câu). Bấm nút mở khối ngay dưới
// hàng (queue-action-panels.tsx; mỗi lúc một khối, bấm lại nút đang mở thì đóng). Khối đang mở thì vùng
// bảng tính là đang thao tác (giữ thứ tự). Lệnh của khối rời hàng đợi: khối đóng, câu "Lệnh … không còn
// trong hàng đợi.". Đang gửi thì nút của mọi hàng `aria-disabled`. Thành công: toast, khối đóng, đọc lại
// hàng đợi và áp ngay kể cả khi đang giữ thứ tự (thay đổi do chính người dùng), làm mới "Cần xử lý", tổng
// quan và D2; focus về nút của hàng (hàng đã rời thì về bảng). Quản lý không có cột này: bảng như cũ.
// Mọi người thấy chip "Chờ lái xem ô mới" kèm "Ô cũ … · …" (lệnh có ô đích đổi mà Lái RTG chưa bấm "Đã
// xem") và chữ "· gán tay" sau RTG do Điều độ gán tay.
//
// Chi tiết tối ưu (story 7.3 phần B; optimizer-details.tsx): dòng có khối `optimizer` (lệnh qua bộ tối ưu)
// có nút "Chi tiết tối ưu" dưới chip nguồn, mở vùng ngay dưới hàng (job, nguồn cuối cùng, lý do kèm mã HC).
// Mở được nhiều dòng, giữ qua các lần poll theo id lệnh; vùng nằm trên khối thao tác khi cả hai cùng mở.
// Mở vùng không giữ thứ tự bảng (chỉ đọc), trừ khi focus hay con trỏ đang ở trong vùng bảng như mọi lúc.

type Item = WorkOrderQueueItemOut

/** Nền nổi của dòng mới: mist nhạt dần 2 giây; giảm chuyển động thì giữ mist 2 giây rồi tắt. */
const NEW_ROW_CLASS = 'motion-safe:[&>td]:animate-row-arrive motion-reduce:[&>td]:animate-row-arrive-static'

/** Khối đang mở, kèm khóa lọc lúc mở (đổi lọc thì khối đóng). */
type OpenPanel = OpenAction & { key: string }

export function QueueScreen({ me, search }: { me: Me; search: QueueSearch }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/hang-doi' })
  const queryClient = useQueryClient()
  const toast = useToast()
  const [paused, setPaused] = useState(false)
  const canAct = me.permissions.includes(RETARGET_WORK_ORDER)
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
  // Khối điều chỉnh đang mở (mỗi lúc một khối); đang chờ máy chủ; lệnh của khối vừa rời hàng đợi (mã).
  const [open, setOpen] = useState<OpenPanel | null>(null)
  // Dòng đang mở "Chi tiết tối ưu" (id lệnh).
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => new Set())
  const [actionPending, setActionPending] = useState(false)
  // Kèm khóa lọc: đổi lọc (kể cả qua URL) thì câu không còn hiện.
  const [gone, setGone] = useState<{ code: string; key: string; withdrawn?: boolean } | null>(null)
  // Đọc lại hàng đợi và áp ngay dù đang giữ thứ tự (`refreshQueueNow`: sau khi chính người dùng vừa đổi
  // lệnh, "Tải lại", máy chủ báo lệnh đã khác). `pending`: đang đọc, danh sách về lúc này áp ngay;
  // `settled`: đọc xong (được, lỗi, hay về đúng bản cũ), lần render kế tiếp áp danh sách mới nhất (kể cả
  // danh sách đang chờ) rồi thôi ép.
  const [forceApply, setForceApply] = useState<'pending' | 'settled' | null>(null)
  // Nút của hàng cần nhận lại focus sau khi khối đóng và (nếu đang chờ) danh sách mới đã áp.
  // `seq` tăng mỗi lần yêu cầu; `restoredSeq` là lần đã làm.
  const [restoreFocus, setRestoreFocus] = useState<{ target: OpenAction; seq: number } | null>(null)
  const restoredSeq = useRef(0)
  const holding = focusInside || pointerInside || open !== null

  // Bản chụp đang hiện. Điều chỉnh ngay lúc render khi có danh sách mới (của đúng lọc đang chọn, không
  // phải dữ liệu cũ đang giữ chỗ lúc đổi lọc) hoặc khi người dùng vừa rời vùng bảng.
  const [view, setView] = useState<QueueView<Item> | null>(null)
  const [received, setReceived] = useState<WorkOrderQueueOut | undefined>(undefined)
  const incoming = queue.switching ? undefined : queue.data
  if (incoming !== undefined && incoming !== received) {
    setReceived(incoming)
    setView(
      receiveQueue(
        view,
        filterKey,
        { rows: incoming.items, count: incoming.count, updatedAt: queue.updatedAt },
        holding && forceApply === null,
      ),
    )
    if (forceApply === 'settled') setForceApply(null)
  } else if (forceApply === 'settled') {
    // Lần đọc ép về đúng bản đã nhận (hay lỗi): áp danh sách đang chờ, nếu có.
    if (view?.pending) setView(releaseQueue(view))
    setForceApply(null)
  } else if (view?.pending && !holding) {
    setView(releaseQueue(view))
  }
  // Khối đang mở: đổi lọc thì đóng; lệnh của khối không còn trong danh sách mới nhất (kể cả danh sách đang
  // chờ), hay không còn cần thao tác của khối (người khác đã cho lệnh chạy tiếp), thì đóng và báo một câu, focus về nút của hàng (hàng còn hiện tới khi danh sách chờ được áp).
  // Đang gửi thì không đóng: phản hồi phải về tới khối.
  if (open !== null && view !== null && !queue.switching && !actionPending) {
    if (view.key !== open.key) {
      setOpen(null)
    } else {
      const latest = (view.pending ?? view.snapshot).rows
      const withdrawn = actionWithdrawn(open, latest)
      if (withdrawn || actionGone(open, latest)) {
        setRestoreFocus({ target: open, seq: (restoreFocus?.seq ?? 0) + 1 })
        setOpen(null)
        setGone({ code: open.code, key: open.key, withdrawn })
      }
    }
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

  // Trả focus về nút của hàng sau khi khối đóng (đợi lần áp ép nếu có). Nút không còn (hàng đã rời) thì về
  // bảng. Chỉ khi focus còn trong vùng bảng hay đã rơi về <body>: người dùng đã đi chỗ khác thì thôi.
  useEffect(() => {
    if (restoreFocus === null || restoreFocus.seq === restoredSeq.current || forceApply !== null || open !== null) return
    restoredSeq.current = restoreFocus.seq
    const { target } = restoreFocus
    const active = document.activeElement
    const region = regionRef.current
    if (active && active !== document.body && !(region && region.contains(active))) return
    const button = document.getElementById(openerId(target.orderId, target.kind))
    ;(button ?? tableRef.current)?.focus()
  }, [restoreFocus, view, forceApply, open])

  function toggleActionPanel(row: Item, kind: QueueActionKind) {
    if (actionPending) return
    const next = toggleAction(open, row, kind)
    setGone(null)
    setOpen(next && { ...next, key: filterKey })
  }

  function closeActionPanel() {
    if (open === null) return
    // Khối (đang có focus) sắp biến mất: focus về nút đã mở nó, nút không còn thì về bảng.
    ;(document.getElementById(openerId(open.orderId, open.kind)) ?? tableRef.current)?.focus()
    setOpen(null)
  }

  function invalidateAfterAction() {
    void Promise.all([
      // Hàng đợi của lọc đang xem đọc lại qua `refreshQueueNow`; các lọc khác chỉ đánh dấu cũ.
      queryClient.invalidateQueries({ queryKey: queueKeys.all, refetchType: 'none' }),
      queryClient.invalidateQueries({ queryKey: attentionKeys.all }),
      queryClient.invalidateQueries({ queryKey: yardOverviewKeys.all }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks }),
    ])
  }

  function actionDone(text: string) {
    toast(text)
    if (open !== null) {
      document.getElementById(openerId(open.orderId, open.kind))?.focus()
      setRestoreFocus({ target: open, seq: restoredSeq.current + 1 })
    }
    setOpen(null)
    setGone(null)
    invalidateAfterAction()
    void refreshQueueNow()
  }

  /** Đọc lại hàng đợi của lọc đang xem và áp ngay, kể cả khi đang giữ thứ tự (đọc lỗi hay về đúng bản
   *  cũ thì vẫn áp danh sách đang chờ). Dùng sau khi chính người dùng vừa đổi lệnh, cho "Tải lại" sau
   *  `STALE_VERSION` và khi máy chủ báo lệnh đã khác. false khi đọc lỗi. */
  async function refreshQueueNow(): Promise<boolean> {
    const key = queueKeys.list(search.rtg)
    const started = Date.now()
    setForceApply('pending')
    try {
      await queryClient.refetchQueries({ queryKey: key, exact: true })
    } finally {
      setForceApply('settled')
    }
    const state = queryClient.getQueryState(key)
    return state !== undefined && state.status === 'success' && state.dataUpdatedAt >= started
  }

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
    setGone(null)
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
            {gone !== null && gone.key === filterKey && (
              <p role="status" data-slot="queue-action-gone" className="body-sm text-pretty text-slate">
                {t(gone.withdrawn ? 'queue.actions.resumePanel.withdrawn' : 'queue.actions.gone', { code: gone.code })}
              </p>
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
              optimizer={{ expanded, onToggle: (id) => setExpanded((previous) => toggleExpanded(previous, id)) }}
              actions={
                canAct
                  ? {
                      permissions: me.permissions,
                      open,
                      pending: actionPending,
                      onToggle: toggleActionPanel,
                      panel: (row) =>
                        open !== null && open.orderId === row.id ? (
                          <QueueActionPanel
                            key={open.kind}
                            id={panelId(row.id)}
                            kind={open.kind}
                            row={row}
                            onClose={closeActionPanel}
                            onDone={actionDone}
                            onPendingChange={setActionPending}
                            onReload={refreshQueueNow}
                            onStale={() => void refreshQueueNow()}
                          />
                        ) : null,
                    }
                  : undefined
              }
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

/** Cột "Thao tác" và khối dưới hàng (chỉ Điều độ/Quản trị). */
interface QueueTableActions {
  permissions: readonly string[]
  open: OpenAction | null
  /** Một khối đang chờ máy chủ: mọi nút của mọi hàng `aria-disabled`. */
  pending: boolean
  onToggle: (row: Item, kind: QueueActionKind) => void
  /** Khối dưới hàng; null là không có. */
  panel: (row: Item) => ReactNode
}

/** "Chi tiết tối ưu" theo dòng: các dòng đang mở và nút bật/tắt. */
interface QueueTableOptimizer {
  expanded: ReadonlySet<number>
  onToggle: (orderId: number) => void
}

interface QueueTableProps {
  ref: Ref<HTMLDivElement>
  rows: readonly Item[]
  newIds: readonly number[]
  loading: boolean
  busy: boolean
  optimizer: QueueTableOptimizer
  actions?: QueueTableActions
}

/** Bảng hàng đợi: 8 cột (Điều độ/Quản trị thêm cột 9 "Thao tác"), đúng thứ tự máy chủ trả. */
function QueueTable({ ref, rows, newIds, loading, busy, optimizer, actions }: QueueTableProps) {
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
        const { from, to } = routeParts(row, dash, t('queue.loadTarget'))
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
      cell: (row) => {
        if (!row.rtg_code) return <span className="text-slate">{t('queue.noRtg')}</span>
        if (!row.rtg_pinned) return <span className="mono-id whitespace-nowrap">{row.rtg_code}</span>
        // RTG do Điều độ gán tay (Chuyển RTG): tính lại RTG tự động bỏ qua lệnh này.
        return (
          <span data-slot="rtg-pinned" className="whitespace-nowrap">
            <span className="mono-id">{row.rtg_code}</span>
            <span className="text-slate"> · {t('queue.actions.pinned')}</span>
          </span>
        )
      },
    },
    {
      id: 'status',
      header: t('queue.columns.status'),
      // Từ 1280px chip một dòng; 1024–1279px (thêm cột "Thao tác") chip dài được xuống dòng để bảng
      // không cuộn ngang.
      className: 'xl:whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        const chip = <Chip variant={statusChip(row.status)}>{row.status_label}</Chip>
        if (!row.target_change) return chip
        // Ô đích đổi mà Lái RTG chưa bấm "Đã xem" (cabin chặn "Hoàn thành" tới lúc đó).
        return (
          <span className="flex flex-col items-start gap-1">
            {chip}
            <Chip variant="warning" data-slot="awaiting-ack">
              {t('queue.actions.awaitingAck')}
            </Chip>
            <span data-slot="old-target" className="body-sm whitespace-normal text-slate">
              {oldTargetLine(row.target_change, t('queue.actions.oldTarget'))}
            </span>
          </span>
        )
      },
    },
    {
      id: 'source',
      header: t('queue.columns.source'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        const source = sourceChip(row.target_source)
        const chip = source ? (
          <Chip variant="source" icon={SOURCE_ICONS[source.icon]}>
            {t(source.labelKey)}
          </Chip>
        ) : (
          <span className="text-slate">{dash}</span>
        )
        if (!row.optimizer) return chip
        return (
          <span className="flex flex-col items-start gap-1">
            {chip}
            <OptimizerToggle
              orderId={row.id}
              code={row.code}
              open={optimizer.expanded.has(row.id)}
              onToggle={() => optimizer.onToggle(row.id)}
            />
          </span>
        )
      },
    },
    {
      id: 'reason',
      header: t('queue.columns.reason'),
      cell: (row) => (
        <span className="flex flex-col gap-0.5">
          <span data-slot="priority-reason">{row.priority_reason}</span>
          {/* Story 6.5 phần B: lệnh chưa phát hành vì bị giữ (cờ `held` của máy chủ, không đoán từ câu). */}
          {row.held && (
            <Chip variant="blocked" data-slot="order-held" className="self-start">
              {t('containers.detail.held')}
            </Chip>
          )}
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

  if (actions) {
    columns.push({
      id: 'actions',
      header: t('queue.actions.column'),
      // Ba nút trên một dòng khi đủ chỗ, hẹp thì xếp xuống; mỗi nút không ngắt chữ.
      className: 'max-lg:min-w-48 [overflow-wrap:normal]',
      cell: (row) => <RowActions row={row} actions={actions} />,
    })
  }

  return (
    <DataTable
      ref={ref}
      label={t('queue.tableLabel')}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.id}
      loading={loading}
      busy={busy}
      expandedRow={(row) => {
        const info = row.optimizer && optimizer.expanded.has(row.id) ? row.optimizer : null
        const panel = actions?.panel(row) ?? null
        if (info === null && panel === null) return null
        return (
          <div className="flex flex-col gap-2">
            {info && <OptimizerPanel orderId={row.id} code={row.code} info={info} />}
            {panel}
          </div>
        )
      }}
      rowProps={(row) => (newIds.includes(row.id) ? { className: NEW_ROW_CLASS, 'data-new': 'true' } : undefined)}
    />
  )
}

const ACTION_WORDS = {
  resume: { text: 'queue.actions.resume', label: 'queue.actions.resumeLabel' },
  retarget: { text: 'queue.actions.retarget', label: 'queue.actions.retargetLabel' },
  reassign: { text: 'queue.actions.reassign', label: 'queue.actions.reassignLabel' },
  cancel: { text: 'queue.actions.cancel', label: 'queue.actions.cancelLabel' },
} as const satisfies Record<QueueActionKind, { text: string; label: string }>

/** Nút của một hàng: "Sửa ô đích", "Chuyển RTG", "Hủy lệnh", thêm "Tiếp tục lệnh" khi
 *  lệnh tạm dừng vì sự cố "Khác" (mỗi nút theo quyền của nó); tên đọc kèm mã
 *  lệnh. Máy chủ báo chưa chuyển RTG được: "Chuyển RTG" `aria-disabled` kèm câu ngay dưới. */
function RowActions({ row, actions }: { row: Item; actions: QueueTableActions }) {
  const { t } = useTranslation()
  const kinds = QUEUE_ACTIONS.filter(
    (kind) => actionApplies(kind, row) && actions.permissions.includes(ACTION_PERMISSIONS[kind]),
  )
  const locked = kinds.some((kind) => actionLock(kind, row) !== null)
  const noteId = `${panelId(row.id)}-khoa`

  return (
    <div className="flex flex-col items-start gap-1">
      <div className="flex flex-wrap gap-1.5">
        {kinds.map((kind) => {
          const lock = actionLock(kind, row)
          const isOpen = actions.open?.orderId === row.id && actions.open.kind === kind
          return (
            <Button
              key={kind}
              id={openerId(row.id, kind)}
              variant="secondary"
              size="row"
              data-action={kind}
              aria-label={t(ACTION_WORDS[kind].label, { code: row.code })}
              aria-expanded={isOpen}
              aria-controls={isOpen ? panelId(row.id) : undefined}
              aria-disabled={actions.pending || lock !== null || undefined}
              aria-describedby={lock !== null ? noteId : undefined}
              onClick={() => {
                if (lock === null) actions.onToggle(row, kind)
              }}
            >
              {t(ACTION_WORDS[kind].text)}
            </Button>
          )
        })}
      </div>
      {locked && (
        <span id={noteId} data-slot="action-lock" className="body-sm text-pretty text-slate">
          {t('queue.actions.started')}
        </span>
      )}
    </div>
  )
}
