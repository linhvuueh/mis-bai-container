import { useTranslation } from 'react-i18next'

import type { AccountStatus } from '@/client'
import { Chip, type ChipVariant } from '@/components/ui/chip'

// Trạng thái tài khoản (D11, UX-DR62): "Chờ đổi mật khẩu" là chip-pending (viền nét đứt, icon
// clock), "Đang hoạt động" là chip-success, "Đã khóa" là chip-cancelled (nền mist, chữ muted).
const STATUS_VARIANT: Record<AccountStatus, ChipVariant> = {
  PENDING_PASSWORD_CHANGE: 'pending',
  ACTIVE: 'success',
  LOCKED: 'cancelled',
}

export function AccountStatusChip({ status }: { status: AccountStatus }) {
  const { t } = useTranslation()
  return <Chip variant={STATUS_VARIANT[status]}>{t(`accounts.status.${status}`)}</Chip>
}
