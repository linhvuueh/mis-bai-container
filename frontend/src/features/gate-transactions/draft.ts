// Đường dẫn tương đối: test đơn vị (tests/unit/gate-transactions.test.ts) import file này.
import { EMPTY_VALUES, FORM_FIELDS, isKind, type FormValues } from './rules.ts'

// Nháp của form K2 (epic 3 context: "Nháp form K2 lưu ở sessionStorage, khóa theo user + route"):
// nhập dở rồi tải lại trang, hay rời K2 rồi mở lại trong cùng tab, thì các ô được điền lại. Xóa khi
// gửi thành công hoặc bấm "Hủy". sessionStorage chỉ sống trong tab đó, không sang tab hay máy khác.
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
