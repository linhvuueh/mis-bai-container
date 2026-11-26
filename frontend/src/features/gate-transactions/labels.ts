import type { TransactionKind } from '@/client'

/** Khóa i18n tên loại giao dịch (cột "Loại" của K1, nhóm radio của K2). */
export const KIND_KEYS = {
  EXPORT_DROP: 'gateTransactions.kinds.EXPORT_DROP',
  IMPORT_PICKUP: 'gateTransactions.kinds.IMPORT_PICKUP',
  EMPTY_DROP: 'gateTransactions.kinds.EMPTY_DROP',
  EMPTY_PICKUP: 'gateTransactions.kinds.EMPTY_PICKUP',
} as const satisfies Record<TransactionKind, string>
