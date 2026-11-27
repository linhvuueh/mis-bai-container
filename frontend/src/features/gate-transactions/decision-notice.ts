// Kết quả vừa duyệt hoặc từ chối ở hồ sơ G1, chuyển về danh sách chờ duyệt để hiện dải
// `banner-success` ở đầu danh sách (không dùng toast ở hiện trường). Chỉ nằm trong bộ nhớ của tab:
// không vào URL hay history.state, nên Back/Forward hay tải lại trang không hiện lại dải cũ.
//
// Hồ sơ gọi `handOverDecision` ngay khi máy chủ trả lời thành công, trước khi về danh sách. Danh
// sách đọc khi mở (`peekDecision`), giữ trong state của chính nó (dải không tự ẩn) rồi xóa bộ nhớ
// chung (`clearDecision`). Không danh sách nào nhận (điều hướng hỏng) thì tự xóa sau
// DECISION_NOTICE_TTL_MS. Tab chuyển sang tài khoản khác thì không nhận.

export type DecisionNotice =
  | { kind: 'approved'; code: string; truckVisitCode: string }
  | { kind: 'rejected'; containerNumber: string }

interface PendingNotice {
  notice: DecisionNotice
  /** Tên đăng nhập của GATE vừa quyết. */
  decidedBy: string
}

/** Thời hạn chờ danh sách nhận, tính từ lúc chuyển giao. */
export const DECISION_NOTICE_TTL_MS = 30_000

let pending: PendingNotice | null = null
let expiry: ReturnType<typeof setTimeout> | undefined

export function handOverDecision(notice: DecisionNotice, decidedBy: string): void {
  clearTimeout(expiry)
  pending = { notice, decidedBy }
  expiry = setTimeout(clearDecision, DECISION_NOTICE_TTL_MS)
}

/** Kết quả đang chờ nhận của người đang xem (không xóa: render lặp của React thấy cùng giá trị). */
export function peekDecision(viewer: string): DecisionNotice | null {
  return pending && pending.decidedBy === viewer ? pending.notice : null
}

export function clearDecision(): void {
  clearTimeout(expiry)
  expiry = undefined
  pending = null
}
