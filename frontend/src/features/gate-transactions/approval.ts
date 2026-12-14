// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/approval.test.ts,
// tsconfig.node.json không có alias `@/`) import file này.
import type { CargoKind, TransactionOut } from '../../client/types.gen.ts'
import { displayDate } from './rules.ts'

// Luật hiển thị của G1 · Chờ duyệt (FR-04, story 3.2 phần B), hàm thuần:
//
// - `documentRows`: các dòng chứng từ của hồ sơ, theo thứ tự cố định, chỉ trường có giá trị (trường
//   không dùng cho loại giao dịch là null ở máy chủ). Loại giao dịch và số container nằm ở đầu hồ sơ,
//   không lặp ở đây.
// - `decisionOf`: giao dịch đã được quyết (duyệt kèm mã GD-, hoặc từ chối kèm lý do) hay còn chờ.
// - `withPeriod`: câu kết thúc bằng dấu chấm (lý do từ chối do người gõ, có thể đã có dấu câu).
//
// Điều kiện container ("Bị giữ" kèm lý do) không tính ở đây: màn chỉ đọc `container_condition` của
// máy chủ.

/** Dòng chứng từ của hồ sơ. `document_no` mang nhãn theo loại giao dịch; `cargo_kind` mang mã loại
 *  hàng (màn dịch ra tên). */
export type DocumentRow =
  | { field: 'cargo_kind'; value: CargoKind }
  | {
      field:
        | 'booking_no'
        | 'document_no'
        | 'declaration_no'
        | 'vessel_visit'
        | 'expected_date'
        | 'vgm_kg'
        | 'seal_no'
        | 'imdg_class'
        | 'set_temperature_c'
        | 'line'
        | 'company'
      value: string
    }

export type DocumentField = DocumentRow['field']

/** Phần của giao dịch mà hồ sơ đọc (để test dựng dữ liệu gọn). */
export type DocumentSource = Pick<
  TransactionOut,
  | 'kind'
  | 'cargo_kind'
  | 'booking_no'
  | 'document_no'
  | 'declaration_no'
  | 'vessel_visit'
  | 'expected_date'
  | 'vgm_kg'
  | 'seal_no'
  | 'imdg_class'
  | 'set_temperature_c'
  | 'line'
  | 'company'
>

const integerFormatter = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 })
const temperatureFormatter = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

/** Trường chữ có giá trị (không null, không chỉ khoảng trắng). */
function hasText(value: string | null): value is string {
  return value !== null && value.trim() !== ''
}

/** Các dòng chứng từ có giá trị, theo thứ tự: loại hàng (luôn có; lấy hàng thì máy chủ chép từ lượt
 *  container, vẫn hiện để GATE biết container khô, lạnh hay DG), booking, số chứng từ, tờ khai, chuyến, ngày
 *  dự kiến, VGM, seal, lớp IMDG, nhiệt độ cài đặt, hãng tàu, doanh nghiệp. */
export function documentRows(transaction: DocumentSource): DocumentRow[] {
  const rows: DocumentRow[] = [{ field: 'cargo_kind', value: transaction.cargo_kind }]
  if (hasText(transaction.booking_no)) rows.push({ field: 'booking_no', value: transaction.booking_no })
  if (hasText(transaction.document_no)) rows.push({ field: 'document_no', value: transaction.document_no })
  if (hasText(transaction.declaration_no)) rows.push({ field: 'declaration_no', value: transaction.declaration_no })
  if (transaction.vessel_visit) rows.push({ field: 'vessel_visit', value: transaction.vessel_visit.label })
  rows.push({ field: 'expected_date', value: displayDate(transaction.expected_date) })
  if (transaction.vgm_kg !== null) rows.push({ field: 'vgm_kg', value: `${integerFormatter.format(transaction.vgm_kg)} kg` })
  if (hasText(transaction.seal_no)) rows.push({ field: 'seal_no', value: transaction.seal_no })
  if (hasText(transaction.imdg_class)) rows.push({ field: 'imdg_class', value: transaction.imdg_class })
  if (transaction.set_temperature_c !== null) {
    rows.push({ field: 'set_temperature_c', value: `${temperatureFormatter.format(transaction.set_temperature_c)} °C` })
  }
  if (hasText(transaction.line)) rows.push({ field: 'line', value: transaction.line })
  rows.push({ field: 'company', value: transaction.company.name })
  return rows
}

/** Kết quả đã quyết của giao dịch; còn chờ duyệt thì null. Giao dịch đã đóng (retro Epic 5 A5) từng
 *  được duyệt nên vẫn là `approved` (giữ mã giao dịch). */
export type Decision = { kind: 'approved'; code: string } | { kind: 'rejected'; reason: string }

export function decisionOf(
  transaction: Pick<TransactionOut, 'status' | 'code' | 'reject_reason'>,
): Decision | null {
  switch (transaction.status) {
    case 'PENDING':
      return null
    case 'APPROVED':
    case 'CLOSED':
      return { kind: 'approved', code: transaction.code ?? '' }
    case 'REJECTED':
      return { kind: 'rejected', reason: transaction.reject_reason ?? '' }
  }
}

/** Câu kết thúc bằng dấu chấm: thêm "." nếu câu chưa kết thúc bằng . ! ? hoặc …. */
export function withPeriod(text: string): string {
  const trimmed = text.trim()
  return /[.!?…]$/.test(trimmed) ? trimmed : `${trimmed}.`
}

/** id giao dịch trên đường dẫn /cho-duyet/<id>: số nguyên dương; không thì null. */
export function parseTransactionId(value: string): number | null {
  if (!/^[1-9][0-9]{0,15}$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) ? id : null
}
