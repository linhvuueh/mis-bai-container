import { Link } from '@tanstack/react-router'
import { ArrowRight, ListPlus, Map as MapIcon, Pause, Play, Plus, RefreshCw, Rows3 } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FocusEvent } from 'react'
import { useTranslation } from 'react-i18next'

import type { AttentionListOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import {
  ATTENTION_VIEW_KEY,
  attentionAnnouncement,
  attentionLink,
  attentionRows,
  kindChip,
  orderRoute,
  orderTitle,
  pendingLabel,
  RETARGET_WORK_ORDER,
  type AttentionLink,
  type AttentionRow,
  type Translate,
} from '@/features/yard-overview/attention'
import { useAttention } from '@/features/yard-overview/queries'
import { pendingButton, receiveQueue, releaseQueue, type QueueView } from '@/features/work-orders/queue'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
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
  }, [focusInside, view, attention.error])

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
          {view === null ? (
            <AttentionSkeleton />
          ) : rows.length === 0 ? (
            // Nhận focus (tabIndex -1) khi danh sách đang có focus thành câu trống.
            <p ref={emptyRef} tabIndex={-1} className="body-sm text-pretty text-slate">
              {t('yardOverview.attention.empty')}
            </p>
          ) : (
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

/** Hành động duy nhất của thẻ. "Chọn ô mới" là nút chính (link mở trang riêng); hai hành động còn lại
 *  là link chữ. */
function ActionLink({ link }: { link: AttentionLink }) {
  const { t } = useTranslation()
  const textLink =
    'body-sm inline-flex min-h-11 items-center gap-1.5 self-start rounded-sm font-medium text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2'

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
