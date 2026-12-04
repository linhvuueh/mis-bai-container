// Đường dẫn tương đối: test đơn vị (tests/unit/gate-in.test.ts) import file này.
import { clampStep, EMPTY_CHECK_ENTRY, GATE_IN_PATH, LAST_STEP, visitDigits, type CheckEntry } from './rules.ts'

// Nháp form của G2 (story 5.4 phần B), theo mẫu nháp K2 (src/features/gate-transactions/draft.ts): khóa
// `mis-nhap:<tên đăng nhập>:/vao-cong`, mọi lần đọc, ghi bọc try/catch, storage đọc qua `globalThis`. Giữ
// mã lượt (phần chữ số), bước đang làm, các ô của bước Đối chiếu và cờ đã xác nhận (kèm giờ xác nhận để
// nhịp nhanh 30 giây tính tiếp sau khi tải lại). Tải lại trang thì khôi phục; đã xác nhận thì hỏi lặp
// trạng thái tiếp. Lý do "Gỡ cảnh báo" sai seal (story 5.5 phần B) cũng nằm trong nháp, chỉ gửi đi khi
// xác nhận gate-in. Ảnh có nháp riêng (src/features/gate-photos/draft.ts, khóa có đuôi `:anh:<mã lượt>`).
// "Lượt xe tiếp theo" xóa cả hai.
//
// Biển số và tên tài xế là dữ liệu cá nhân: chỉ nằm trong sessionStorage của tab (mất khi đóng tab), như
// mọi ô đang nhập dở; không gửi đi đâu ngoài lần xác nhận.

export interface GateInDraft extends CheckEntry {
  /** Phần chữ số sau "LX-". */
  digits: string
  /** Bước đang làm (0…3). */
  step: number
  /** Đã xác nhận gate-in (đang chờ kết quả hoặc đã có ô). */
  confirmed: boolean
  /** Giờ máy khách (ms) lúc xác nhận; null khi chưa xác nhận hoặc không rõ. */
  confirmedAt: number | null
  /** Lý do "Gỡ cảnh báo" sai seal đã xác nhận ở bước Đối chiếu (chưa gửi); null khi chưa gỡ. Sửa ô seal
   *  thì bỏ. */
  sealOverrideReason: string | null
}

export const EMPTY_GATE_IN_DRAFT: GateInDraft = {
  ...EMPTY_CHECK_ENTRY,
  digits: '',
  step: 0,
  confirmed: false,
  confirmedAt: null,
  sealOverrideReason: null,
}

const TEXT_FIELDS = ['plate', 'driver', 'container', 'sealPrefix', 'sealNumber', 'sealText'] as const

/** Khóa nháp G2 của một người dùng. */
export function gateInDraftKey(username: string): string {
  return `mis-nhap:${username}:${GATE_IN_PATH}`
}

/** Nháp đọc từ storage (chuỗi JSON); hỏng hay sai dạng thì null. Ô thiếu hay không phải chuỗi lấy giá trị
 *  trống; bước sai thì bước đầu; chưa có mã lượt thì không thể đã xác nhận (về bước đầu); đã xác nhận
 *  thì bước Xác nhận. */
export function parseGateInDraft(raw: string | null): GateInDraft | null {
  if (raw === null) return null
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  const record = data as Record<string, unknown>
  const draft: GateInDraft = { ...EMPTY_GATE_IN_DRAFT }
  for (const field of TEXT_FIELDS) {
    const value = record[field]
    if (typeof value === 'string') draft[field] = value
  }
  draft.digits = typeof record.digits === 'string' ? visitDigits(record.digits) : ''
  if (draft.digits === '') return { ...EMPTY_GATE_IN_DRAFT, ...pickText(draft) }
  draft.confirmed = record.confirmed === true
  // Đã xác nhận thì luôn ở bước Xác nhận (đang chờ kết quả, bốn bước bị khóa).
  draft.step = draft.confirmed ? LAST_STEP : clampStep(record.step)
  const at = record.confirmedAt
  draft.confirmedAt = draft.confirmed && typeof at === 'number' && Number.isFinite(at) ? at : null
  const reason = record.sealOverrideReason
  draft.sealOverrideReason = typeof reason === 'string' && reason.trim() !== '' ? reason : null
  return draft
}

function pickText(draft: GateInDraft): CheckEntry {
  return {
    plate: draft.plate,
    driver: draft.driver,
    container: draft.container,
    sealPrefix: draft.sealPrefix,
    sealNumber: draft.sealNumber,
    sealText: draft.sealText,
  }
}

/** Chuỗi JSON lưu vào storage: chỉ các trường của nháp. */
export function serializeGateInDraft(draft: GateInDraft): string {
  return JSON.stringify({
    digits: draft.digits,
    step: draft.step,
    ...pickText(draft),
    confirmed: draft.confirmed,
    confirmedAt: draft.confirmedAt,
    sealOverrideReason: draft.sealOverrideReason,
  })
}

/** Nháp không có gì đáng giữ (chưa gõ mã lượt, các ô trống): xóa khỏi storage thay vì ghi. */
export function isBlankGateInDraft(draft: GateInDraft): boolean {
  return draft.digits === '' && !draft.confirmed && TEXT_FIELDS.every((field) => draft[field] === '')
}

/** Phần của Web Storage mà nháp dùng (như nháp K2). */
interface DraftStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
  removeItem: (key: string) => void
}

function storage(): DraftStorage {
  return (globalThis as unknown as { sessionStorage: DraftStorage }).sessionStorage
}

/** Nháp của người dùng; không có, hỏng hoặc storage bị chặn thì null. */
export function readGateInDraft(username: string): GateInDraft | null {
  try {
    return parseGateInDraft(storage().getItem(gateInDraftKey(username)))
  } catch {
    return null
  }
}

export function writeGateInDraft(username: string, draft: GateInDraft) {
  try {
    storage().setItem(gateInDraftKey(username), serializeGateInDraft(draft))
  } catch {
    // Bị chặn hoặc đầy: nháp chỉ mất khi tải lại trang.
  }
}

export function clearGateInDraft(username: string) {
  try {
    storage().removeItem(gateInDraftKey(username))
  } catch {
    // Bị chặn: không có nháp nào để xóa.
  }
}
