// Đường dẫn tương đối: test đơn vị (tests/unit/gate-transactions.test.ts) import file này.
import type { TransactionOut } from '../../client/types.gen.ts'
import { CARGO_KINDS, EMPTY_VALUES, FORM_FIELDS, isKind, type FormValues } from './rules.ts'

// Nháp của form K2 (epic 3 context: "Nháp form K2 lưu ở sessionStorage, khóa theo user + route"):
// nhập dở rồi tải lại trang, hay rời K2 rồi mở lại trong cùng tab, thì các ô được điền lại. Xóa khi
// gửi thành công hoặc bấm "Hủy". "Đăng ký lại" ở K3 (story 3.3) ghi đè nháp bằng dữ liệu của giao
// dịch bị từ chối (`draftFromTransaction`) rồi mở K2. sessionStorage chỉ sống trong tab đó, không sang tab hay máy khác.
//
// Mọi lần đọc, ghi bọc try/catch (như src/lib/theme.ts): trình duyệt chặn storage (chế độ riêng tư,
// chính sách) hay nháp hỏng thì form bắt đầu trống, trang không vỡ. GET /api/me không trả id người
// dùng; tên đăng nhập là duy nhất nên dùng làm khóa người dùng.

export const DRAFT_ROUTE = '/giao-dich/dang-ky'

/** Khóa nháp của một người dùng trên K2. */
export function draftKey(username: string): string {
  return `mis-nhap:${username}:${DRAFT_ROUTE}`
}

/** Nháp đọc từ storage (chuỗi JSON); hỏng hay sai dạng thì null. Ô thiếu hoặc không phải chuỗi lấy
 *  giá trị trống; loại giao dịch lạ thì bỏ cả nháp. */
export function parseDraft(raw: string | null): FormValues | null {
  if (raw === null) return null
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof data !== 'object' || data === null) return null
  const record = data as Record<string, unknown>
  if (!isKind(record.kind)) return null
  const values: FormValues = { ...EMPTY_VALUES, kind: record.kind }
  for (const field of FORM_FIELDS) {
    const value = record[field]
    if (typeof value === 'string') values[field] = value
  }
  return values
}

/** Phần của giao dịch mà "Đăng ký lại" đọc (để test dựng dữ liệu gọn). */
export type ReregisterSource = Pick<
  TransactionOut,
  | 'kind'
  | 'container_number'
  | 'cargo_kind'
  | 'booking_no'
  | 'declaration_no'
  | 'document_no'
  | 'vessel_visit'
  | 'vgm_kg'
  | 'seal_no'
  | 'imdg_class'
  | 'set_temperature_c'
  | 'line'
>

/** Nháp K2 cho "Đăng ký lại" (K3, story 3.3) từ một giao dịch bị từ chối: loại, số container (dạng
 *  lưu: liền, chữ hoa, như giá trị của ô số container), loại hàng (chỉ khi loại giao dịch khai loại hàng; lấy
 *  hàng thì máy chủ chép từ lượt container), chứng từ, chuyến, VGM, seal, lớp IMDG, nhiệt độ cài đặt
 *  (dấu phẩy thập phân như ô nhập), hãng tàu. Ngày dự kiến để trống: ngày cũ có thể đã qua, khách
 *  chọn lại. Chuyến đã quá cut-off thì K2 coi như chưa chọn (ô chuyến chỉ có chuyến còn mở). */
export function draftFromTransaction(transaction: ReregisterSource): FormValues {
  const cargoAllowed = (CARGO_KINDS[transaction.kind] as readonly string[]).includes(transaction.cargo_kind)
  return {
    ...EMPTY_VALUES,
    kind: transaction.kind,
    container_number: transaction.container_number,
    cargo_kind: cargoAllowed ? transaction.cargo_kind : '',
    imdg_class: transaction.imdg_class ?? '',
    set_temperature_c:
      transaction.set_temperature_c === null ? '' : String(transaction.set_temperature_c).replace('.', ','),
    booking_no: transaction.booking_no ?? '',
    declaration_no: transaction.declaration_no ?? '',
    document_no: transaction.document_no ?? '',
    vgm_kg: transaction.vgm_kg === null ? '' : String(transaction.vgm_kg),
    seal_no: transaction.seal_no ?? '',
    vessel_visit_id: transaction.vessel_visit ? String(transaction.vessel_visit.id) : '',
    line: transaction.line ?? '',
    expected_date: '',
  }
}

/** Phần của Web Storage mà nháp dùng. Đọc qua `globalThis` (không qua kiểu DOM `window`) để test
 *  đơn vị chạy bằng node import được file này; không có storage thì lời gọi ném lỗi và bị bắt. */
interface DraftStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
  removeItem: (key: string) => void
}

function storage(): DraftStorage {
  return (globalThis as unknown as { sessionStorage: DraftStorage }).sessionStorage
}

/** Nháp của người dùng; không có, hỏng hoặc storage bị chặn thì null. */
export function readDraft(username: string): FormValues | null {
  try {
    return parseDraft(storage().getItem(draftKey(username)))
  } catch {
    return null
  }
}

export function writeDraft(username: string, values: FormValues) {
  try {
    storage().setItem(draftKey(username), JSON.stringify(values))
  } catch {
    // Bị chặn hoặc đầy: nháp chỉ mất khi tải lại trang.
  }
}

export function clearDraft(username: string) {
  try {
    storage().removeItem(draftKey(username))
  } catch {
    // Bị chặn: không có nháp nào để xóa.
  }
}
