import { useTranslation } from 'react-i18next'

import type { TransactionOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { withPeriod } from '@/features/gate-transactions/approval'
import { STATUS_CHIPS } from '@/features/gate-transactions/labels'
import { showsHold } from '@/features/gate-transactions/truck-visits'
import { cn } from '@/lib/utils'

// Khối trạng thái của một giao dịch trên K3 · Lượt xe (danh sách và một lượt; story 3.3):
//
// - Chờ duyệt: `chip-pending`.
// - Đã duyệt: `chip-success` kèm câu "Chưa có block–bay. Hiện sau khi xe gate-in." (block–bay và
//   trạng thái gate do Epic 5 thêm).
// - Từ chối: `chip-blocked` kèm "Lý do: …" của GATE.
// - Lấy hàng nhập hoặc lấy rỗng chưa bị từ chối mà máy chủ báo container bị giữ
//   (`container_condition.held`, truck-visits.ts `showsHold`): thêm `chip-blocked` "Bị giữ" kèm từng
//   lý do của máy chủ. Màn không tự tính điều kiện.
//
// Chip luôn có icon và chữ (màu không là tín hiệu duy nhất).

export function VisitStatus({ transaction, className }: { transaction: TransactionOut; className?: string }) {
  const { t } = useTranslation()
  const chip = STATUS_CHIPS[transaction.status]
  const held = showsHold(transaction)
  const reasons = transaction.container_condition.held_reasons

  return (
    <div data-slot="visit-status" data-status={transaction.status} className={cn('flex flex-col items-start gap-1.5', className)}>
      <span className="flex flex-wrap items-center gap-1.5">
        <Chip variant={chip.variant}>{t(chip.labelKey)}</Chip>
        {held && (
          <Chip variant="blocked" data-held="">
            {t('truckVisits.held')}
          </Chip>
        )}
      </span>
      {transaction.status === 'APPROVED' && (
        <p className="body-sm text-pretty text-slate">{t('truckVisits.approvedNote')}</p>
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
