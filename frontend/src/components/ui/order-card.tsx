import { Clock, Plus, TriangleAlert } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { CabinOrderOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { cutoffChip, PREVIEW_SEPARATOR, previewLine, statusLabel } from '@/features/cabin/cabin-orders'
import { targetChangeLine } from '@/features/cabin/cabin-target-change'
import { routeParts, sourceChip, statusChip } from '@/features/work-orders/queue'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { formatRemaining, formatShortDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

// Thẻ lệnh cabin R1 (UX-DR19; DESIGN.md order-card; story 4.5 phần B). Hai phần:
//
// - `OrderCard`: lệnh hiện tại, khối to nhất của màn. Panel bo 16px, đệm 16px, viền 2px mực. Dòng đầu
//   `body-field`: nhãn loại + mã lệnh (chữ mono cùng cỡ dòng), chip trạng thái cỡ hiện trường; số
//   container `mono-key`; khối tuyến đường nền mist bo 12px, đệm 12px: "Từ" ô nguồn, "Đến" ô đích cỡ
//   `field-key`; dòng cuối (mục nào có mới hiện) STS, chip cut-off, chip nguồn; dòng lý do của máy chủ
//   (`priority_reason`), rồi câu sự cố (`issue`, màu cảnh báo, như D5). Lệnh Tạm dừng có chip-paused (từ
//   `statusChip`) "Tạm dừng · chờ Điều độ chọn ô mới" (story 4.7 phần B) kèm câu sự cố.
// - `OrderPreviewList`: tối đa 3 lệnh kế tiếp, chỉ để xem (không bấm được). Mỗi dòng `body-field`, cao ≥
//   48px, kẻ dưới 1px line: "loại · mã · số container → ô đích", kèm chip trạng thái khi khác Đã phát hành
//   (Tạm dừng: cùng chữ chip-paused như thẻ).
//   Xuống dòng ở 320px; số container và mã ô không bị cắt giữa chừng.
//
// Lệnh mới (story 4.6 phần B, `newIds`): thẻ và dòng xem trước có id mới mang chip "Mới" (`data-new`).
//
// Ô đích đổi (story 4.8 phần C; DESIGN.md order-card `changed-label`, `changed-old-value`): lệnh có
// `target_change` thì trong khối tuyến đường, dòng "Đến" có ô cũ (`target_change.from`) gạch ngang màu slate
// trước ô đích hiện tại, và `chip-warning` "Đã đổi" sau nó; ngay dưới khối tuyến đường là dòng "Ô đích đổi:
// {from} → {ô hiện tại} · {by}", rồi phần `ack` của màn (nút "Đã xem", dòng lỗi). Dòng xem trước có
// `target_change` mang chip nhỏ "Đã đổi" (không có nút). `target_change` null: DOM như trước 4.8C.
//
// Chuỗi đảo (story 5.6 phần B; DESIGN.md order-card "Lệnh đảo ghi "Đảo 1/2 cho L-…" ngay dưới dòng đầu"): màn
// truyền chữ đã dịch qua `chainLine` (luật thuần `reshuffleLine`/`reshuffledLine` ở cabin-orders.ts), để thẻ
// dùng chung không tự đọc chuỗi của cabin. Thẻ đặt chữ đó ngay dưới dòng đầu, trước số container, chữ
// `body-field`; mã lệnh được phục vụ trong câu dùng chữ mono như mã lệnh ở dòng đầu. Lệnh đảo (`reshuffle`)
// mang `data-slot="order-reshuffle"` ("Đảo 1/2 cho L-0931"); lệnh được phục vụ khi cả chuỗi xong
// (`reshuffled`) mang `data-slot="order-reshuffled"` ("Đã đảo 2/2 · container ở tier trên cùng"). Máy chủ
// không bao giờ trả cả hai cho cùng một lệnh. Dòng xem trước của lệnh đảo nhận chữ qua `chainLineOf`: chữ đó
// thay nhãn loại ("Đảo 2/2 cho L-0931 · L-0941 · …"); lệnh khác giữ nhãn loại.
//
// Xếp tàu (story 6.5 phần B; UX-DR19): lệnh `LOAD` không có ô đích trong bãi, nên "Đến" ghi "Làn xe · STS"
// (`queue.loadTarget`, chung với D5; cả ở dòng xem trước) thay cho "—": container đi từ ô trong bãi ra làn xe tới STS.
// Chưa có dữ liệu STS thật; khi có thì dòng cuối hiện `sts` riêng. Chip cut-off như mọi lệnh có `cut_off`.
//
// Nhãn loại, nhãn trạng thái, dòng lý do và câu sự cố là chữ của máy chủ.

/** Mã định danh trong dòng chữ hiện trường: JetBrains Mono theo cỡ của dòng (`mono-id` 13px nhỏ hơn
 *  sàn chữ hiện trường; DESIGN.md input-field cũng phóng mã định danh theo ô). */
const MONO_INLINE = 'font-mono font-medium tracking-[0.01em]'

/** Câu chuỗi đảo với mã lệnh được phục vụ (`code`) bằng chữ mono; câu không chứa mã đó (hay không có mã)
 *  thì giữ nguyên câu. */
function withMonoCode(text: string, code: string | undefined): ReactNode {
  const at = code ? text.indexOf(code) : -1
  if (!code || at < 0) return text
  return (
    <>
      {text.slice(0, at)}
      <span className={cn(MONO_INLINE, 'whitespace-nowrap')}>{code}</span>
      {text.slice(at + code.length)}
    </>
  )
}

interface OrderCardProps {
  order: CabinOrderOut
  /** Giờ máy chủ (ms) cho đếm ngược cut-off (`useServerNow`). */
  now: number
  /** `cutoff_warning_hours` của GET /api/meta; chưa có thì chip cut-off trung tính. */
  warningHours: number | undefined
  /** Id các lệnh mới (chip "Mới"); mặc định không có. */
  newIds?: readonly number[]
  /** Phần của màn đặt ngay dưới dòng "Ô đích đổi" (nút "Đã xem", dòng lỗi); chỉ hiện khi lệnh có
   *  `target_change`. */
  ack?: ReactNode
  /** Dòng chuỗi đảo đã dịch (story 5.6 phần B): "Đảo 1/2 cho L-0931" với lệnh đảo, "Đã đảo 2/2 · container
   *  ở tier trên cùng" với lệnh được phục vụ khi chuỗi xong; không có thì không hiện. */
  chainLine?: string | null
  className?: string
}

/** Chip "Mới" của lệnh vừa đến (cùng dạng chip "Mới" của D5, cỡ hiện trường). */
function NewChip() {
  const { t } = useTranslation()
  return (
    <Chip variant="source" icon={Plus} size="field" data-slot="new-chip">
      {t('cabin.live.new')}
    </Chip>
  )
}

function OrderCard({ order, now, warningHours, newIds, ack, chainLine, className }: OrderCardProps) {
  const { t } = useTranslation()
  const headingId = useId()
  const chainId = useId()
  const dash = t('queue.dash')
  const { from, to } = routeParts(order, dash, t('queue.loadTarget'))
  const change = targetChangeLine(order, dash)
  const source = sourceChip(order.target_source)
  const cutoff =
    order.cut_off === null
      ? null
      : cutoffChip(order.cut_off, now, warningHours, { time: formatShortDateTime, remaining: formatRemaining })
  const hasFooter = order.sts !== null || order.cut_off !== null || source !== null
  const isNew = newIds?.includes(order.id) ?? false

  return (
    <article
      aria-labelledby={headingId}
      aria-describedby={chainLine ? chainId : undefined}
      data-slot="order-card"
      data-order-id={order.id}
      data-status={order.status}
      data-new={isNew || undefined}
      className={cn('flex min-w-0 flex-col gap-3 rounded-xl border-2 border-ink bg-panel p-4 text-ink', className)}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <h2 id={headingId} className="body-field min-w-0 font-semibold break-words">
          {order.kind_label}
          {PREVIEW_SEPARATOR}
          <span data-slot="order-code" className={cn(MONO_INLINE, 'whitespace-nowrap')}>
            {order.code}
          </span>
        </h2>
        <span className="flex flex-wrap items-center gap-2">
          {isNew && <NewChip />}
          <Chip variant={statusChip(order.status)} size="field" data-slot="order-status">
            {statusLabel(order, t('cabin.incident.paused'))}
          </Chip>
        </span>
      </div>

      {chainLine && (
        <p
          id={chainId}
          data-slot={order.reshuffle ? 'order-reshuffle' : order.reshuffled ? 'order-reshuffled' : undefined}
          className="body-field break-words"
        >
          {withMonoCode(chainLine, order.reshuffle?.serves_code)}
        </p>
      )}

      <p data-slot="order-container" className="mono-key [overflow-wrap:anywhere]">
        {order.container.number_display}
      </p>

      <div data-slot="order-route" className="flex flex-col gap-1 rounded-lg bg-mist p-3">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className="label-field text-slate">{t('cabin.card.from')}</span>
          <span data-slot="order-source" className={cn('body-field', MONO_INLINE)}>
            {from}
          </span>
        </p>
        <p className={cn('flex flex-wrap items-baseline gap-x-2', change && 'gap-y-1')}>
          <span className="label-field text-slate">
            <span aria-hidden="true">→ </span>
            {t('cabin.card.to')}
          </span>
          {change && (
            <s data-slot="order-target-old" className={cn('body-field text-slate', MONO_INLINE, 'whitespace-nowrap')}>
              <span className="sr-only">{t('cabin.targetChange.old')} </span>
              {change.from}
            </s>
          )}
          <span data-slot="order-target" className="field-key [overflow-wrap:anywhere]">
            {to}
          </span>
          {change && (
            <Chip variant="warning" size="field" data-slot="order-target-changed" className="self-center">
              {t('cabin.targetChange.chip')}
            </Chip>
          )}
        </p>
      </div>

      {change && (
        <div data-slot="order-target-change" className="flex min-w-0 flex-col gap-3">
          <p data-slot="order-target-change-line" className="body-field font-semibold break-words">
            {t('cabin.targetChange.label')}{' '}
            <span className={cn(MONO_INLINE, 'whitespace-nowrap')}>{change.from}</span>
            {' → '}
            <span className={cn(MONO_INLINE, 'whitespace-nowrap')}>{change.to}</span>
            {PREVIEW_SEPARATOR}
            {change.by}
          </p>
          {ack}
        </div>
      )}

      {hasFooter && (
        <div data-slot="order-footer" className="flex flex-wrap items-center gap-2">
          {order.sts !== null && (
            <span data-slot="order-sts" className="label-field text-slate">
              {t('cabin.card.sts')} <span className={cn(MONO_INLINE, 'text-ink')}>{order.sts}</span>
            </span>
          )}
          {cutoff && (
            <Chip
              variant={cutoff.variant}
              icon={cutoff.icon === 'clock' ? Clock : undefined}
              size="field"
              data-slot="order-cutoff"
            >
              {t(cutoff.label.key, cutoff.label.values)}
            </Chip>
          )}
          {source && (
            <Chip variant="source" icon={SOURCE_ICONS[source.icon]} size="field" data-slot="order-target-source">
              {t(source.labelKey)}
            </Chip>
          )}
        </div>
      )}

      <div className="flex flex-col gap-1">
        <p data-slot="priority-reason" className="label-field text-pretty break-words text-slate">
          {order.priority_reason}
        </p>
        {order.issue && (
          <p data-slot="order-issue" className="label-field flex items-start gap-1.5 break-words text-status-warning-text">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-[18px] shrink-0" />
            <span className="min-w-0">{order.issue}</span>
          </p>
        )}
      </div>
    </article>
  )
}

interface OrderPreviewListProps {
  orders: readonly CabinOrderOut[]
  /** Id các lệnh mới (chip "Mới"); mặc định không có. */
  newIds?: readonly number[]
  /** Chữ đã dịch "Đảo 2/2 cho L-0931" của một lệnh đảo (story 5.6 phần B), thay nhãn loại trong dòng; null
   *  hoặc không truyền thì nhãn loại của máy chủ. */
  chainLineOf?: (order: CabinOrderOut) => string | null
  className?: string
}

/** Tối đa 3 lệnh kế tiếp (máy chủ đã cắt); không có lệnh nào thì không hiện gì. */
function OrderPreviewList({ orders, newIds, chainLineOf, className }: OrderPreviewListProps) {
  const { t } = useTranslation()
  const headingId = useId()
  if (orders.length === 0) return null
  const dash = t('queue.dash')
  const paused = t('cabin.incident.paused')
  const loadTarget = t('queue.loadTarget')

  return (
    <section aria-labelledby={headingId} data-slot="order-next" className={cn('flex min-w-0 flex-col', className)}>
      <h2 id={headingId} className="label-field text-slate">
        {t('cabin.card.next')}
      </h2>
      <ul className="flex flex-col">
        {orders.map((order) => {
          const line = previewLine(order, dash, { pausedLabel: paused, chainLabel: chainLineOf?.(order), loadTarget })
          const isNew = newIds?.includes(order.id) ?? false
          const changed = targetChangeLine(order, dash) !== null
          return (
            <li
              key={order.id}
              data-slot="order-preview"
              data-order-id={order.id}
              data-new={isNew || undefined}
              className="body-field flex min-h-12 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line py-2 text-ink"
            >
              <span className="min-w-0 break-words">
                {order.reshuffle ? withMonoCode(line.kind, order.reshuffle.serves_code) : line.kind}
                {PREVIEW_SEPARATOR}
                <span className={cn(MONO_INLINE, 'whitespace-nowrap')}>{line.code}</span>
                {PREVIEW_SEPARATOR}
                <span className={cn(MONO_INLINE, 'whitespace-nowrap')}>{line.container}</span>{' '}
                <span className="whitespace-nowrap">
                  <span aria-hidden="true">→ </span>
                  <span className="sr-only">{t('cabin.card.to')} </span>
                  <span className={MONO_INLINE}>{line.target}</span>
                </span>
              </span>
              {isNew && <NewChip />}
              {changed && (
                <Chip variant="warning" data-slot="order-preview-changed">
                  {t('cabin.targetChange.chip')}
                </Chip>
              )}
              {line.chip && (
                <Chip variant={line.chip.variant} size="field">
                  {line.chip.label}
                </Chip>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

export { OrderCard, OrderPreviewList }
