// Đường dẫn tương đối: test đơn vị (tests/unit/gate-out.test.ts) import file này.
import { clampStep, visitDigits } from '../gate-in/rules.ts'
import { EMPTY_GATE_OUT_ENTRY, GATE_OUT_PATH, type GateOutEntry } from './rules.ts'

// Nháp form của G4 (story 5.8 phần B), theo mẫu nháp G2 (src/features/gate-in/draft.ts): khóa
// `mis-nhap:<tên đăng nhập>:/ra-cong`, mọi lần đọc, ghi bọc try/catch, storage đọc qua `globalThis`. Giữ mã
// lượt (phần chữ số), bước đang làm và các ô của bước Đối chiếu. Không có cờ đã xác nhận: xác nhận gate-out
// trả kết quả ngay (không hỏi lặp), xong thì nháp bị xóa. Tải lại trang thì khôi phục (tra lại lượt để có hồ
// sơ). Ảnh có nháp riêng (src/features/gate-photos/draft.ts, route `/ra-cong`). "Lượt xe tiếp theo" xóa cả
// hai.
//
// Biển số là dữ liệu cá nhân: chỉ nằm trong sessionStorage của tab (mất khi đóng tab), như mọi ô đang nhập
// dở; không gửi đi đâu ngoài lần xác nhận.

export interface GateOutDraft extends GateOutEntry {
  /** Phần chữ số sau "LX-". */
  digits: string
  /** Bước đang làm (0…3). */
  step: number
}

export const EMPTY_GATE_OUT_DRAFT: GateOutDraft = { ...EMPTY_GATE_OUT_ENTRY, digits: '', step: 0 }

const TEXT_FIELDS = ['plate', 'container', 'sealPrefix', 'sealNumber', 'sealText'] as const

/** Khóa nháp G4 của một người dùng. */
export function gateOutDraftKey(username: string): string {
  return `mis-nhap:${username}:${GATE_OUT_PATH}`
}

/** Nháp đọc từ storage (chuỗi JSON); hỏng hay sai dạng thì null. Ô thiếu hay không phải chuỗi lấy giá trị
 *  trống; bước sai thì bước đầu; chưa có mã lượt thì bước đầu. */
export function parseGateOutDraft(raw: string | null): GateOutDraft | null {
  if (raw === null) return null
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  const record = data as Record<string, unknown>
  const draft: GateOutDraft = { ...EMPTY_GATE_OUT_DRAFT }
  for (const field of TEXT_FIELDS) {
    const value = record[field]
    if (typeof value === 'string') draft[field] = value
  }
  draft.digits = typeof record.digits === 'string' ? visitDigits(record.digits) : ''
  draft.step = draft.digits === '' ? 0 : clampStep(record.step)
  return draft
}

/** Chuỗi JSON lưu vào storage: chỉ các trường của nháp. */
export function serializeGateOutDraft(draft: GateOutDraft): string {
  return JSON.stringify({
    digits: draft.digits,
    step: draft.step,
    plate: draft.plate,
    container: draft.container,
    sealPrefix: draft.sealPrefix,
    sealNumber: draft.sealNumber,
    sealText: draft.sealText,
  })
}

/** Nháp không có gì đáng giữ (chưa gõ mã lượt, các ô trống): xóa khỏi storage thay vì ghi. */
export function isBlankGateOutDraft(draft: GateOutDraft): boolean {
  return draft.digits === '' && TEXT_FIELDS.every((field) => draft[field] === '')
}

/** Phần của Web Storage mà nháp dùng (như nháp G2). */
interface DraftStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
  removeItem: (key: string) => void
}

function storage(): DraftStorage {
  return (globalThis as unknown as { sessionStorage: DraftStorage }).sessionStorage
}

/** Nháp của người dùng; không có, hỏng hoặc storage bị chặn thì null. */
export function readGateOutDraft(username: string): GateOutDraft | null {
  try {
    return parseGateOutDraft(storage().getItem(gateOutDraftKey(username)))
  } catch {
    return null
  }
}

export function writeGateOutDraft(username: string, draft: GateOutDraft) {
  try {
    storage().setItem(gateOutDraftKey(username), serializeGateOutDraft(draft))
  } catch {
    // Bị chặn hoặc đầy: nháp chỉ mất khi tải lại trang.
  }
}

export function clearGateOutDraft(username: string) {
  try {
    storage().removeItem(gateOutDraftKey(username))
  } catch {
    // Bị chặn: không có nháp nào để xóa.
  }
}
