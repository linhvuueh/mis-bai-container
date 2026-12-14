import { useTranslation } from 'react-i18next'

import type { TransactionOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { withPeriod } from '@/features/gate-transactions/approval'
import { STATUS_CHIPS } from '@/features/gate-transactions/labels'
import { gateView, showsHold, type GateFacts, type GateFormatters } from '@/features/gate-transactions/truck-visits'
import { formatShortDateTime, formatTime } from '@/lib/format'
import { useServerNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'

// Khối trạng thái của một giao dịch trên K3 · Lượt xe (danh sách và một lượt; story 3.3, story 5.8
// phần C):
//
// - Chờ duyệt: `chip-pending`.
// - Đã duyệt, xe chưa vào cổng (chưa có lượt, APPROVED, GATE_IN_PENDING): `chip-success` kèm câu "Chưa
//   có block–bay. Hiện sau khi xe gate-in.".
// - Đã gate-in (truck-visits.ts `gateView`): `chip-in-progress` "Đã gate-in · 09:38" thay chip "Đã
//   duyệt", kèm block–bay cần tới cỡ `field-key` ("F5 – bay 31"); lấy hàng mà container đã lên xe thì
//   câu "Container đã lên xe, xe chờ ra cổng." (không hiện khi container bị giữ).
// - Đã gate-out: `chip-success` "Đã gate-out · 10:52" kèm "Thời gian trong cảng: …" (src/lib/dwell.ts).
// - Từ chối: `chip-blocked` kèm "Lý do: …" của GATE.
// - Đã đóng (Điều độ đóng lượt xe kẹt, retro Epic 5 A5): `chip-cancelled` "Đã đóng", không kèm lý do
//   (lý do chỉ ở nhật ký và D6) và không hiện "Bị giữ".
// - Lấy hàng nhập hoặc lấy rỗng chưa bị từ chối, xe chưa ra cổng, mà máy chủ báo container bị giữ
//   (`container_condition.held`, truck-visits.ts `showsHold`): thêm `chip-blocked` "Bị giữ" kèm từng
//   lý do của máy chủ. Màn không tự tính điều kiện.
//
// Dữ liệu lượt đi qua prop `gate`: danh sách truyền `transaction.visit`, trang một lượt truyền từ chính
// `TruckVisitOut`. Chip luôn có icon và chữ (màu không là tín hiệu duy nhất). Không hiện làn, biển số
// hay tài xế cho Khách hàng.

const FORMATTERS: GateFormatters = { time: formatTime, shortDateTime: formatShortDateTime }

interface VisitStatusProps {
  transaction: TransactionOut
  gate: GateFacts | null | undefined
  className?: string
}

export function VisitStatus({ transaction, gate, className }: VisitStatusProps) {
  const { t } = useTranslation()
  const chip = STATUS_CHIPS[transaction.status]
  // "Cùng ngày" của giờ trên chip so với giờ máy chủ (đồng hồ theo phút dùng chung, src/lib/server-clock.ts).
  const now = useServerNow()
  const held = showsHold(transaction, gate?.status)
  const view = gateView(transaction.kind, gate, now, FORMATTERS, held)
  const reasons = transaction.container_condition.held_reasons

  return (
    <div
      data-slot="visit-status"
      data-status={transaction.status}
      data-gate={view.state}
      className={cn('flex min-w-0 max-w-full flex-col items-start gap-1.5', className)}
    >
      <span className="flex flex-wrap items-center gap-1.5">
        {view.state === 'none' ? (
          <Chip variant={chip.variant}>{t(chip.labelKey)}</Chip>
        ) : (
          <Chip variant={view.state === 'gatedIn' ? 'in-progress' : 'success'} data-gate-chip="">
            {t(view.chip.key, view.chip.values)}
          </Chip>
        )}
        {held && (
          <Chip variant="blocked" data-held="">
            {t('truckVisits.held')}
          </Chip>
        )}
      </span>
      {view.state === 'none' && transaction.status === 'APPROVED' && (
        <p className="body-sm text-pretty text-slate">{t('truckVisits.approvedNote')}</p>
      )}
      {view.state === 'gatedIn' && view.blockBay && (
        <dl data-slot="block-bay" className="flex min-w-0 max-w-full flex-col">
          <dt className="label text-muted-foreground">{t('truckVisits.gate.blockBayLabel')}</dt>
          <dd className="field-key break-words text-ink">{t(view.blockBay.key, view.blockBay.values)}</dd>
        </dl>
      )}
      {view.state === 'gatedIn' && view.note && (
        <p data-slot="on-truck" className="body-sm text-pretty text-ink">
          {t(view.note.key)}
        </p>
      )}
      {view.state === 'gatedOut' && view.dwell && (
        <p data-slot="dwell" className="body-sm text-pretty text-slate">
          {t(view.dwell.key, { duration: t(view.dwell.duration.key, view.dwell.duration.values) })}
        </p>
      )}
      {transaction.status === 'REJECTED' && transaction.reject_reason && (
        <p data-slot="reject-reason" className="body-sm min-w-0 break-words text-pretty text-ink">
          {t('truckVisits.rejectReason', { reason: withPeriod(transaction.reject_reason) })}
        </p>
      )}
      {held && reasons.length > 0 && (
        <ul aria-label={t('truckVisits.heldReasons')} data-slot="held-reasons" className="flex list-disc flex-col gap-0.5 pl-5">
          {/* Nhiều cảnh báo mở cùng mã OPEN_ALERT (mỗi loại Alert một lý do): khóa theo mã và vị trí. */}
          {reasons.map((reason, index) => (
            <li key={`${reason.code}-${index}`} className="body-sm text-pretty text-ink">
              {reason.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
