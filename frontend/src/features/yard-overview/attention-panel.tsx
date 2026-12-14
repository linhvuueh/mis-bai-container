import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import {
  ArrowRight,
  Box,
  ClipboardList,
  History,
  ListPlus,
  Map as MapIcon,
  OctagonX,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Rows3,
  Truck,
} from 'lucide-react'
import { useEffect, useId, useRef, useState, type FocusEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { AttentionListOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { AlertResolveAction, FactsNoticeBanner } from '@/features/containers/container-facts-actions'
import { useFactsBlocks, type FactsBlockControl } from '@/features/containers/use-facts-blocks'
import { dismissCall } from '@/features/gate-in/queries'
import { failureLabelKey } from '@/features/vessel-plans/rules'
import {
  ATTENTION_VIEW_KEY,
  alertAction,
  alertAttentionRows,
  alertChipVariant,
  attentionAnnouncement,
  attentionEmpty,
  attentionLink,
  attentionRows,
  canDismissLaneAttempt,
  kindChip,
  laneAttentionRows,
  laneKindChip,
  orderRoute,
  orderTitle,
  pendingLabel,
  planAttentionRows,
  replacementAttentionRows,
  RETARGET_WORK_ORDER,
  type AlertAttentionRow,
  type AttentionLink,
  type AttentionRow,
  type LaneAttentionRow,
  type PlanAttentionRow,
  type ReplacementAttentionRow,
  type Translate,
} from '@/features/yard-overview/attention'
import { useAttention, useLaneAndAlertAttention } from '@/features/yard-overview/queries'
import { pendingButton, receiveQueue, releaseQueue, type QueueView } from '@/features/work-orders/queue'
import { useAction } from '@/lib/actions'
import { formatInteger, formatShortDateTime, formatTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Cột "Cần xử lý" của D1 (FR-15, UX-DR52, UX-DR28; story 4.7 phần C): 360px bên phải heatmap từ 1280px,
// hẹp hơn thì nằm dưới. Câu hỏi chính: lệnh nào đang kẹt và việc kế tiếp là gì? Dùng chung cho Điều
// độ/Quản trị và Quản lý (cùng danh sách; Quản lý không có "Chọn ô mới").
//
// - Dữ liệu: GET /api/work-orders/attention, poll 3 giây (`usePolledQuery`), đúng thứ tự máy chủ trả.
// - Mỗi mục một thẻ: chip loại (Tạm dừng, Bị chặn, Chưa có RTG), "mã · loại lệnh", container, từ → đến,
//   RTG, câu lý do của máy chủ (nguyên văn), "+N lệnh phụ thuộc", và đúng một hành động (attention.ts
//   `attentionLink`): "Chọn ô mới" (/lenh/<mã>/chon-o, chỉ khi có quyền `retarget_work_order`), "Mở trên
//   sơ đồ bãi" (mặt cắt bay D2 của ô nguồn, `o=` ô đó), "Mở hàng đợi" (/hang-doi, mục "Chưa có RTG" thì
//   `?rtg=none`).
// - Cập nhật trực tiếp (UX-DR28, luật thuần ở work-orders/queue.ts như D5): focus hoặc con trỏ trong
//   vùng danh sách thì không đổi thứ tự; thay đổi chờ ở nút "{n} mục mới" / "Cập nhật danh sách". Mục
//   mới mang chip "Mới" và nổi nền mist 2 giây; vùng `aria-live` đọc một câu ("2 mục cần xử lý mới.").
//   Nút "Tạm dừng cập nhật"/"Tiếp tục" (`aria-pressed`) và dòng độ mới (`paused`).
// - Trạng thái: lần đầu là skeleton; lỗi trước lần dữ liệu đầu là LoadError kèm "Thử lại"; poll lỗi
//   thì giữ danh sách cũ (dòng độ mới báo cũ); trống là "Không có mục cần xử lý.".
// - Story 5.5 phần B: sau các nhóm lệnh là hai nhóm từ GET /api/attention/lane-and-alerts (poll 3 giây,
//   cùng nút tạm dừng), nhóm trống thì ẩn, mỗi mục đúng một hành động:
//   - "Ở làn cổng": chip loại lần thử, mã lượt · làn, container, giờ và ngày mở; "Xem lượt xe" (chi tiết D6
//     /luot-xe-cong/<mã LX>, story 5.10 phần B). Có quyền `dismiss_lane_attempt` (Điều độ/Quản trị,
//     không phải Quản lý; retro Epic 5 A1) thì thêm nút "Bỏ khỏi danh sách" (POST /api/gate/lane-attempts/{id}/dismiss,
//     như "Bỏ khỏi danh sách" của GATE): dọn dòng xe đã bỏ về, kể cả dòng của ca trước. Bỏ xong, hay
//     dòng đã đóng (409) hoặc không còn (404), thì nhóm tải lại; lỗi hiện câu của máy chủ trong thẻ.
//   - "Cảnh báo mở": chip theo `kind_label`, container, nội dung, giờ mở; "Gỡ cảnh báo" (khối lý do ngay
//     trong thẻ, dùng lại `AlertResolveAction`; gỡ xong thì dải trên nhóm và nhóm tải lại) khi gỡ được và
//     có quyền, còn lại "Mở container".
//   - "Kế hoạch chờ duyệt" (story 6.2 phần B; Quản lý nhận danh sách rỗng): mã · chuyến, số lệnh, giờ cập
//     nhật kèm ngày (kế hoạch có thể chờ từ hôm trước); "Xem kế hoạch" (chi tiết D3 /ke-hoach-tau/<mã KH>).
//   - "Kế hoạch thay thế không có kết quả" (story 6.6 phần C; Quản lý nhận danh sách rỗng): job của kế hoạch
//     thay thế lỗi hay quá hạn khi tàu đổi lịch; kế hoạch thay thế đã bị hủy, kế hoạch cũ giữ nguyên. Thẻ:
//     mã kế hoạch thay thế · chuyến, nhãn lỗi, câu của máy chủ, "KH-… giữ nguyên", giờ cập nhật; "Xem kế hoạch cũ" (chi tiết
//     D3 của kế hoạch cũ: Điều độ tính lại hay sửa dòng theo lịch mới ở đó).
//   - Thẻ "Kế hoạch chờ duyệt" của kế hoạch thay thế thêm dòng "Thay thế KH-…".
//   Cột chỉ "trống" khi cả năm nhóm đều không có mục.

/** Nền nổi của mục mới: mist nhạt dần 2 giây; giảm chuyển động thì giữ mist 2 giây rồi tắt. */
const NEW_ITEM_CLASS = 'motion-safe:animate-row-arrive motion-reduce:animate-row-arrive-static'

export function AttentionPanel({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Hàm thuần của attention.ts nhận khóa dạng chuỗi (test đơn vị dùng bản giả); khóa vẫn nằm trong file dịch.
  const translate = t as unknown as Translate
  const headingId = useId()
  const [paused, setPaused] = useState(false)
  const attention = useAttention(paused)
  const canRetarget = me.permissions.includes(RETARGET_WORK_ORDER)
  const canDismissLane = canDismissLaneAttempt(me.permissions)
  const laneAlert = useLaneAndAlertAttention(paused)
  const laneRows = laneAttentionRows(laneAlert.data?.lane_items ?? [])
  const alertRows = alertAttentionRows(laneAlert.data?.alert_items ?? [])
  const planRows = planAttentionRows(laneAlert.data?.plan_items ?? [])
  const replacementRows = replacementAttentionRows(laneAlert.data?.replacement_items ?? [])
  const blocks = useFactsBlocks()

  /** Điều khiển khối "Gỡ cảnh báo" của một thẻ: gỡ xong (hay người khác vừa gỡ) thì tải lại hai nhóm. */
  function alertControl(key: string): FactsBlockControl {
    const control = blocks.control(key)
    return {
      ...control,
      onNotice: (text, tone) => {
        control.onNotice(text, tone)
        if (text !== null) laneAlert.refresh()
      },
    }
  }

  // Người dùng đang thao tác trong vùng danh sách: focus (focusin/focusout có relatedTarget) hoặc con trỏ.
  const [focusInside, setFocusInside] = useState(false)
  const [pointerInside, setPointerInside] = useState(false)
  const holding = focusInside || pointerInside

  // Bản chụp đang hiện, điều chỉnh ngay lúc render khi có danh sách mới hoặc khi người dùng vừa rời vùng
  // danh sách (như D5).
  const [view, setView] = useState<QueueView<AttentionRow> | null>(null)
  const [received, setReceived] = useState<AttentionListOut | undefined>(undefined)
  const incoming = attention.data
  if (incoming !== undefined && incoming !== received) {
    setReceived(incoming)
    setView(
      receiveQueue(
        view,
        ATTENTION_VIEW_KEY,
        { rows: attentionRows(incoming.items), count: incoming.count, updatedAt: attention.updatedAt },
        holding,
      ),
    )
  } else if (view?.pending && !holding) {
    setView(releaseQueue(view))
  }

  const regionRef = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const emptyRef = useRef<HTMLParagraphElement>(null)
  const button = pendingButton(view)

  // Phần tử đang có focus trong vùng bị gỡ (nút cập nhật sau khi áp, thẻ của mục đã rời danh sách) thì
  // trình duyệt không phát blur: kiểm lại sau mỗi lần render, focus rơi về <body> thì đưa về danh sách
  // (hoặc câu trống) trong vùng.
  useEffect(() => {
    if (!focusInside) return
    const region = regionRef.current
    const active = document.activeElement
    if (region && active && region.contains(active)) return
    if (region && (active === null || active === document.body)) {
      const target = listRef.current ?? emptyRef.current
      if (target) {
        target.focus()
        return
      }
    }
    setFocusInside(false)
  }, [focusInside, view, attention.error, laneAlert.data])

  function applyPending() {
    // Nút sắp biến mất: đưa focus về danh sách (vẫn trong vùng, nên các thay đổi sau lại chờ ở nút).
    ;(listRef.current ?? emptyRef.current)?.focus()
    setView((previous) => (previous ? releaseQueue(previous) : previous))
  }

  function onRegionBlur(event: FocusEvent<HTMLDivElement>) {
    const next = event.relatedTarget
    if (!(next instanceof Node) || !event.currentTarget.contains(next)) setFocusInside(false)
  }

  const announcement = view?.announcement
  const sentence = announcement ? attentionAnnouncement(announcement, translate, formatInteger) : ''
  const rows = view?.snapshot.rows ?? []

  return (
    <section
      aria-labelledby={headingId}
      data-slot="attention-panel"
      className="flex min-w-0 flex-col gap-3 rounded-xl bg-panel p-4"
    >
      <h2 id={headingId} className="title">
        {t('yardOverview.attention.heading')}
      </h2>
      {/* Một câu cho mỗi lần áp có mục mới hoặc mục rời danh sách, và khi bắt đầu có thay đổi đang chờ;
          `key` đổi để câu giống lần trước vẫn được đọc lại. */}
      <p aria-live="polite" className="sr-only" data-slot="attention-announcement">
        {sentence && <span key={announcement?.seq}>{sentence}</span>}
      </p>
      <p role="status" className="sr-only">
        {attention.loading ? t('yardOverview.attention.loading') : ''}
      </p>

      {attention.data && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="attention-toolbar">
          <Freshness
            // Danh sách đang giữ bản cũ (thay đổi chờ ở nút) hay đang tạm dừng: độ mới là của bản đang hiện.
            updatedAt={(view?.pending || paused) && view?.snapshot.updatedAt !== undefined ? view.snapshot.updatedAt : attention.updatedAt}
            stale={attention.stale}
            refreshing={attention.refreshing}
            onRefresh={attention.refresh}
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
            {paused ? t('yardOverview.attention.resume') : t('yardOverview.attention.pause')}
          </Button>
        </div>
      )}

      {attention.error ? (
        <LoadError
          message={t('yardOverview.attention.error')}
          error={attention.error}
          retrying={attention.refreshing}
          onRetry={attention.refresh}
        />
      ) : (
        <div
          ref={regionRef}
          data-slot="attention-region"
          className="flex min-w-0 flex-col gap-2"
          onFocus={() => setFocusInside(true)}
          onBlur={onRegionBlur}
          onPointerEnter={() => setPointerInside(true)}
          onPointerLeave={() => setPointerInside(false)}
        >
          {button && (
            <Button variant="primary" size="row" data-slot="attention-pending" className="self-start" onClick={applyPending}>
              {button.kind === 'new' ? (
                <ListPlus aria-hidden="true" className="size-4" />
              ) : (
                <RefreshCw aria-hidden="true" className="size-4" />
              )}
              {pendingLabel(button, translate, formatInteger)}
            </Button>
          )}
          <FactsNoticeBanner notice={blocks.notice} />
          {view === null ? (
            <AttentionSkeleton />
          ) : laneAlert.data !== undefined && attentionEmpty(rows.length, laneRows.length, alertRows.length, planRows.length, replacementRows.length) ? (
            // Nhận focus (tabIndex -1) khi danh sách đang có focus thành câu trống.
            <p ref={emptyRef} tabIndex={-1} className="body-sm text-pretty text-slate">
              {t('yardOverview.attention.empty')}
            </p>
          ) : (
            <>
              {rows.length > 0 && (
                <ul
                  ref={listRef}
                  tabIndex={-1}
                  aria-label={t('yardOverview.attention.listLabel')}
                  data-slot="attention-list"
                  className="flex flex-col divide-y divide-line rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
                >
                  {rows.map((row) => (
                    <AttentionCard key={row.id} row={row} isNew={view.newIds.includes(row.id)} canRetarget={canRetarget} />
                  ))}
                </ul>
              )}
              {laneRows.length > 0 && (
                <AttentionGroup slot="attention-lane-group" heading={t('yardOverview.attention.laneGroup')} listLabel={t('yardOverview.attention.laneListLabel')}>
                  {laneRows.map((row) => (
                    <LaneCard key={row.key} row={row} canDismiss={canDismissLane} onChanged={laneAlert.refresh} />
                  ))}
                </AttentionGroup>
              )}
              {alertRows.length > 0 && (
                <AttentionGroup slot="attention-alert-group" heading={t('yardOverview.attention.alertGroup')} listLabel={t('yardOverview.attention.alertListLabel')}>
                  {alertRows.map((row) => (
                    <AlertCard key={row.key} row={row} permissions={me.permissions} control={alertControl(row.key)} />
                  ))}
                </AttentionGroup>
              )}
              {planRows.length > 0 && (
                <AttentionGroup slot="attention-plan-group" heading={t('yardOverview.attention.planGroup')} listLabel={t('yardOverview.attention.planListLabel')}>
                  {planRows.map((row) => (
                    <PlanCard key={row.key} row={row} />
                  ))}
                </AttentionGroup>
              )}
              {replacementRows.length > 0 && (
                <AttentionGroup
                  slot="attention-replacement-group"
                  heading={t('yardOverview.attention.replacementGroup')}
                  listLabel={t('yardOverview.attention.replacementListLabel')}
                >
                  {replacementRows.map((row) => (
                    <ReplacementCard key={row.key} row={row} />
                  ))}
                </AttentionGroup>
              )}
            </>
          )}
          {laneAlert.error ? (
            <LoadError
              message={t('yardOverview.attention.laneError')}
              error={laneAlert.error}
              retrying={laneAlert.refreshing}
              onRetry={laneAlert.refresh}
            />
          ) : null}
        </div>
      )}
    </section>
  )
}

/** Một thẻ: chip loại (kèm "Mới"), "mã · loại", container, từ → đến, RTG, lý do, lệnh phụ thuộc, hành
 *  động. */
function AttentionCard({ row, isNew, canRetarget }: { row: AttentionRow; isNew: boolean; canRetarget: boolean }) {
  const { t } = useTranslation()
  const chip = kindChip(row.kind)
  const link = attentionLink(row, canRetarget)
  const dash = t('yardOverview.attention.dash')
  const { from, to } = orderRoute(row.order, dash)

  return (
    <li
      data-slot="attention-item"
      data-order={row.order.code}
      data-new={isNew || undefined}
      className={cn('flex min-w-0 flex-col gap-2 py-3 first:pt-1 last:pb-1', isNew && NEW_ITEM_CLASS)}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Chip variant={chip.variant} data-slot="attention-kind">
          {t(chip.labelKey)}
        </Chip>
        {isNew && (
          <Chip variant="source" icon={Plus} data-slot="new-chip">
            {t('yardOverview.attention.new')}
          </Chip>
        )}
      </div>
      <h3 data-slot="attention-title" className="body font-semibold text-ink [overflow-wrap:anywhere]">
        {orderTitle(row.order)}
      </h3>
      <dl className="body-sm grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.container')}</dt>
        <dd data-slot="attention-container" className="mono-id">
          {row.order.container.number_display}
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.route')}</dt>
        <dd data-slot="attention-route" className="mono-id">
          <span className="whitespace-nowrap">{from} →</span> <span className="whitespace-nowrap">{to}</span>
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.rtg')}</dt>
        <dd data-slot="attention-rtg">
          {row.order.rtg_code ? (
            <span className="mono-id">{row.order.rtg_code}</span>
          ) : (
            <span className="text-slate">{t('yardOverview.attention.noRtg')}</span>
          )}
        </dd>
      </dl>
      <p data-slot="attention-reason" className="body-sm text-pretty break-words text-ink">
        {row.reason}
      </p>
      {row.cascade_count > 0 && (
        <p data-slot="attention-cascade" className="label text-slate">
          {t('yardOverview.attention.cascade', { count: formatInteger(row.cascade_count) })}
        </p>
      )}
      {link && <ActionLink link={link} />}
    </li>
  )
}

/** Link chữ của hành động trong thẻ (cao ≥ 44px). */
const TEXT_LINK =
  'body-sm inline-flex min-h-11 items-center gap-1.5 self-start rounded-sm font-medium text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2'

/** Một nhóm thêm của cột (sau các nhóm lệnh): tiêu đề nhóm và danh sách thẻ. */
function AttentionGroup({ slot, heading, listLabel, children }: { slot: string; heading: string; listLabel: string; children: ReactNode }) {
  const headingId = useId()
  return (
    <section aria-labelledby={headingId} data-slot={slot} className="flex min-w-0 flex-col gap-1 border-t border-line pt-3">
      <h3 id={headingId} className="label font-semibold text-slate">
        {heading}
      </h3>
      <ul aria-label={listLabel} className="flex flex-col divide-y divide-line">
        {children}
      </ul>
    </section>
  )
}

/** Link "Mở container" (D7 của số container). */
function OpenContainerLink({ number }: { number: string }) {
  const { t } = useTranslation()
  return (
    <Link to="/container/$number" params={{ number }} data-slot="attention-action" className={TEXT_LINK}>
      <Box aria-hidden="true" className="size-4" />
      {t('yardOverview.attention.openContainer')}
    </Link>
  )
}

/** Link "Xem lượt xe" (chi tiết D6 của mã lượt). */
function ViewVisitLink({ code }: { code: string }) {
  const { t } = useTranslation()
  return (
    <Link to="/luot-xe-cong/$code" params={{ code }} data-slot="attention-action" className={TEXT_LINK}>
      <Truck aria-hidden="true" className="size-4" />
      {t('yardOverview.attention.viewVisit')}
    </Link>
  )
}

/** Thẻ "Ở làn cổng": chip loại lần thử, mã lượt · làn, container, giờ và ngày mở (dòng của ca trước, ngày
 *  trước nhận ra được), "Xem lượt xe", và "Bỏ khỏi danh sách" khi có
 *  quyền (`canDismiss`). `onChanged`: tải lại nhóm sau khi bỏ xong hay khi dòng đã đóng/không còn. */
function LaneCard({ row, canDismiss, onChanged }: { row: LaneAttentionRow; canDismiss: boolean; onChanged: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const titleId = useId()
  const chip = laneKindChip(row)
  const dismiss = useAction((id: number, options) => dismissCall(id, options), {
    onSuccess: onChanged,
    onError: (error) => {
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      if (error.status === 404 || error.status === 409) onChanged()
    },
  })
  const error = dismiss.error && dismiss.error.status !== 401 ? dismiss.error : null

  function runDismiss() {
    if (dismiss.pending) return
    if (dismiss.retryable) dismiss.retry()
    else dismiss.run(row.id)
  }
  return (
    <li data-slot="attention-lane-item" data-key={row.key} data-visit={row.truck_visit_code} className="flex min-w-0 flex-col gap-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Chip variant={chip.variant} data-slot="attention-lane-kind">
          {t(chip.labelKey)}
        </Chip>
      </div>
      <h4 id={titleId} data-slot="attention-lane-title" className="body font-semibold text-ink [overflow-wrap:anywhere]">
        <span className="mono-id">{row.truck_visit_code}</span> · {row.lane_label}
      </h4>
      <dl className="body-sm grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.container')}</dt>
        <dd data-slot="attention-lane-container" className="mono-id">
          {row.container_number_display}
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.openedAt')}</dt>
        <dd data-slot="attention-lane-time" className="tabular-nums">
          {formatShortDateTime(row.created_at)}
        </dd>
      </dl>
      {error && (
        <p role="alert" data-slot="attention-lane-error" className="body-sm flex items-start gap-2 font-medium text-pretty break-words text-destructive">
          <OctagonX aria-hidden="true" className="mt-px size-5 shrink-0" />
          <span className="min-w-0">{error.message}</span>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <ViewVisitLink code={row.truck_visit_code} />
        {canDismiss && (
          <Button
            type="button"
            variant="secondary"
            size="row"
            data-slot="attention-lane-dismiss"
            aria-describedby={titleId}
            pending={dismiss.pending}
            onClick={runDismiss}
          >
            {dismiss.pending
              ? t('yardOverview.attention.dismissing')
              : dismiss.retryable
                ? t('yardOverview.attention.dismissRetry')
                : t('yardOverview.attention.dismiss')}
          </Button>
        )}
      </div>
    </li>
  )
}

/** Thẻ "Cảnh báo mở": chip theo `kind_label`, container, nội dung, giờ mở, một hành động. */
function AlertCard({ row, permissions, control }: { row: AlertAttentionRow; permissions: readonly string[]; control: FactsBlockControl }) {
  const { t } = useTranslation()
  const action = alertAction(row, permissions)
  return (
    <li data-slot="attention-alert-item" data-key={row.key} data-alert-kind={row.kind} className="flex min-w-0 flex-col gap-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Chip variant={alertChipVariant(row.kind)} data-slot="attention-alert-kind">
          {row.kind_label}
        </Chip>
      </div>
      <dl className="body-sm grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.container')}</dt>
        <dd data-slot="attention-alert-container" className="mono-id">
          {row.container_number_display}
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.openedAt')}</dt>
        <dd data-slot="attention-alert-time" className="tabular-nums">
          {formatTime(row.opened_at)}
        </dd>
      </dl>
      <p data-slot="attention-alert-detail" className="body-sm text-pretty break-words text-ink">
        {row.detail}
      </p>
      {action === 'resolve' ? (
        <AlertResolveAction
          containerId={row.container_id}
          alert={{ id: row.id, kind: row.kind }}
          kindLabel={row.kind_label}
          field={false}
          control={control}
        />
      ) : (
        <OpenContainerLink number={row.container_number} />
      )}
    </li>
  )
}

/** Thẻ "Kế hoạch chờ duyệt": mã · chuyến, (kế hoạch thay thế) "Thay thế KH-…", số lệnh, giờ và ngày cập
 *  nhật, "Xem kế hoạch". */
function PlanCard({ row }: { row: PlanAttentionRow }) {
  const { t } = useTranslation()
  return (
    <li data-slot="attention-plan-item" data-key={row.key} data-plan={row.code} className="flex min-w-0 flex-col gap-2 py-3">
      <h4 data-slot="attention-plan-title" className="body font-semibold text-ink [overflow-wrap:anywhere]">
        <span className="mono-id">{row.code}</span> · {row.visit_code}
      </h4>
      {row.supersedes_code != null && (
        <p data-slot="attention-plan-supersedes" className="body-sm text-slate">
          {t('yardOverview.attention.planSupersedes', { code: row.supersedes_code })}
        </p>
      )}
      <dl className="body-sm grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.planOrders')}</dt>
        <dd data-slot="attention-plan-orders" className="tabular-nums">
          {formatInteger(row.order_count)}
        </dd>
        <dt className="text-slate">{t('yardOverview.attention.updatedAt')}</dt>
        <dd data-slot="attention-plan-time" className="tabular-nums">
          {formatShortDateTime(row.updated_at)}
        </dd>
      </dl>
      <Link to="/ke-hoach-tau/$code" params={{ code: row.code }} data-slot="attention-action" className={TEXT_LINK}>
        <ClipboardList aria-hidden="true" className="size-4" />
        {t('yardOverview.attention.viewPlan')}
      </Link>
    </li>
  )
}

/** Thẻ "Kế hoạch thay thế không có kết quả": mã kế hoạch thay thế · chuyến, nhãn lỗi (quá hạn, bộ tối ưu
 *  báo lỗi, không có gợi ý dùng được), "KH-… giữ nguyên" (kế hoạch cũ), giờ và ngày cập nhật, "Xem kế
 *  hoạch cũ" (chi tiết D3 của kế hoạch cũ). */
function ReplacementCard({ row }: { row: ReplacementAttentionRow }) {
  const { t } = useTranslation()
  return (
    <li
      data-slot="attention-replacement-item"
      data-key={row.key}
      data-plan={row.code}
      className="flex min-w-0 flex-col gap-2 py-3"
    >
      <h4 data-slot="attention-replacement-title" className="body font-semibold text-ink [overflow-wrap:anywhere]">
        <span className="mono-id">{row.code}</span> · {row.visit_code}
      </h4>
      <p data-slot="attention-replacement-failure" data-failure={row.failure_code} className="body-sm font-medium text-pretty text-ink">
        {t(failureLabelKey(row.failure_code))}
      </p>
      <p data-slot="attention-replacement-message" className="body-sm text-pretty break-words text-ink">
        {row.message}
      </p>
      <p data-slot="attention-replacement-kept" className="body-sm text-pretty text-slate">
        {t('yardOverview.attention.replacementKept', { code: row.supersedes_code })}
      </p>
      <dl className="body-sm grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate">{t('yardOverview.attention.updatedAt')}</dt>
        <dd data-slot="attention-replacement-time" className="tabular-nums">
          {formatShortDateTime(row.updated_at)}
        </dd>
      </dl>
      <Link to="/ke-hoach-tau/$code" params={{ code: row.supersedes_code }} data-slot="attention-action" className={TEXT_LINK}>
        <History aria-hidden="true" className="size-4" />
        {t('yardOverview.attention.replacementViewOld')}
      </Link>
    </li>
  )
}

/** Hành động duy nhất của thẻ. "Chọn ô mới" là nút chính (link mở trang riêng); hai hành động còn lại
 *  là link chữ. */
function ActionLink({ link }: { link: AttentionLink }) {
  const { t } = useTranslation()
  const textLink = TEXT_LINK

  switch (link.kind) {
    case 'choose':
      return (
        <Button asChild size="row" className="self-start">
          <Link to="/lenh/$code/chon-o" params={{ code: link.code }} data-slot="attention-action">
            {t('yardOverview.attention.actions.CHOOSE_SLOT')}
            <ArrowRight aria-hidden="true" className="size-4" />
          </Link>
        </Button>
      )
    case 'map':
      return (
        <Link
          to="/bai/$code/$bay"
          params={{ code: link.block, bay: link.bay }}
          search={{ o: link.o }}
          data-slot="attention-action"
          className={textLink}
        >
          <MapIcon aria-hidden="true" className="size-4" />
          {t('yardOverview.attention.actions.OPEN_MAP')}
        </Link>
      )
    case 'queue':
      return (
        <Link to="/hang-doi" search={{ rtg: link.rtg }} data-slot="attention-action" className={textLink}>
          <Rows3 aria-hidden="true" className="size-4" />
          {t('yardOverview.attention.actions.OPEN_QUEUE')}
        </Link>
      )
  }
}

/** Skeleton của lần tải đầu: hai thẻ. */
function AttentionSkeleton() {
  return (
    <div aria-hidden="true" className="flex flex-col gap-3" data-slot="attention-skeleton">
      {[0, 1].map((index) => (
        <div key={index} className="flex flex-col gap-2 py-1">
          <span className="h-7 w-24 rounded-full bg-mist motion-safe:animate-pulse" />
          <span className="h-5 w-48 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="h-4 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
    </div>
  )
}
