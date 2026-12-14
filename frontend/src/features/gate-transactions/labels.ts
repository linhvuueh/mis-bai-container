// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/truck-visits.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type { CargoKind, TransactionKind, TransactionStatus } from '../../client/types.gen.ts'
import type { FormField } from './rules.ts'

// Nhãn dùng chung của giao dịch cổng: K1 (cột "Loại"), K2 (nhãn ô của form) và G1 (thẻ chờ duyệt,
// hồ sơ chứng từ), K3 (trạng thái lượt xe), để một trường mang cùng một tên ở mọi màn.

/** Khóa i18n tên loại giao dịch (cột "Loại" của K1, nhóm radio của K2, thẻ của G1). */
export const KIND_KEYS = {
  EXPORT_DROP: 'gateTransactions.kinds.EXPORT_DROP',
  IMPORT_PICKUP: 'gateTransactions.kinds.IMPORT_PICKUP',
  EMPTY_DROP: 'gateTransactions.kinds.EMPTY_DROP',
  EMPTY_PICKUP: 'gateTransactions.kinds.EMPTY_PICKUP',
} as const satisfies Record<TransactionKind, string>

/** Khóa i18n tên loại hàng. */
export const CARGO_KEYS = {
  GP: 'gateTransactions.cargoKinds.GP',
  RF: 'gateTransactions.cargoKinds.RF',
  DG: 'gateTransactions.cargoKinds.DG',
} as const satisfies Record<CargoKind, string>

/** Nhãn của số chứng từ (`document_no`) theo loại giao dịch: lệnh giao hàng, lệnh trả rỗng... */
export const DOCUMENT_LABEL_KEYS = {
  // Hạ hàng xuất không có ô số chứng từ; khóa chỉ để bảng đủ loại.
  EXPORT_DROP: 'gateTransactions.form.documentNo.EMPTY_PICKUP',
  IMPORT_PICKUP: 'gateTransactions.form.documentNo.IMPORT_PICKUP',
  EMPTY_DROP: 'gateTransactions.form.documentNo.EMPTY_DROP',
  EMPTY_PICKUP: 'gateTransactions.form.documentNo.EMPTY_PICKUP',
} as const satisfies Record<TransactionKind, string>

/** Nhãn của từng trường (trừ số chứng từ, nhãn theo loại ở `DOCUMENT_LABEL_KEYS`). */
export const LABEL_KEYS = {
  container_number: 'gateTransactions.form.containerNumber',
  cargo_kind: 'gateTransactions.form.cargoKind',
  imdg_class: 'gateTransactions.form.imdgClass',
  set_temperature_c: 'gateTransactions.form.setTemperature',
  booking_no: 'gateTransactions.form.bookingNo',
  declaration_no: 'gateTransactions.form.declarationNo',
  vgm_kg: 'gateTransactions.form.vgm',
  seal_no: 'gateTransactions.form.sealNo',
  vessel_visit_id: 'gateTransactions.form.vesselVisit',
  line: 'gateTransactions.form.line',
  expected_date: 'gateTransactions.form.expectedDate',
} as const satisfies Record<Exclude<FormField, 'document_no'>, string>

/** Chip trạng thái giao dịch (K1, K3): `chip-pending` Chờ duyệt, `chip-success` Đã duyệt,
 *  `chip-blocked` Từ chối, `chip-cancelled` Đã đóng (Điều độ đóng lượt xe kẹt, retro Epic 5 A5; lý do
 *  chỉ ở nhật ký và D6, không hiện cho Khách hàng). */
export const STATUS_CHIPS = {
  PENDING: { variant: 'pending', labelKey: 'gateTransactions.statuses.PENDING' },
  APPROVED: { variant: 'success', labelKey: 'gateTransactions.statuses.APPROVED' },
  REJECTED: { variant: 'blocked', labelKey: 'gateTransactions.statuses.REJECTED' },
  CLOSED: { variant: 'cancelled', labelKey: 'gateTransactions.statuses.CLOSED' },
} as const satisfies Record<TransactionStatus, { variant: 'pending' | 'success' | 'blocked' | 'cancelled'; labelKey: string }>
