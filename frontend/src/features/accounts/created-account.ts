// Mật khẩu tạm vừa có, chuyển tới bảng D11: từ trang tạo (story 1.7), hoặc từ thao tác đặt lại
// mật khẩu trên hàng (story 1.8; người dùng có thể đã rời bảng trước khi máy chủ trả lời). Chỉ
// nằm trong bộ nhớ của tab: không vào URL, history.state, storage hay cache của react-query
// (AD-19).
//
// Bảng nhận khi mở (`peekCreatedAccount`), hoặc khi đang mở mà mật khẩu mới được chuyển giao
// (`subscribeCreatedAccount`: người dùng đã về bảng trong lúc máy chủ chưa trả lời). Nhận xong
// thì bảng giữ trong state của chính nó và xóa bộ nhớ chung (`clearCreatedAccount`), nên đóng
// dải, rời màn hay tải lại trang là mất. Không bảng nào nhận (điều hướng hỏng, bị chuyển
// hướng) thì mật khẩu tự xóa sau CREATED_ACCOUNT_TTL_MS, và xóa ngay khi đăng xuất: lần mở
// bảng sau đó không còn mật khẩu.

export interface CreatedAccount {
  username: string
  /** null: phản hồi gửi lại của lần đặt lại trước (`replayed`), mật khẩu không xem lại được. */
  temporaryPassword: string | null
  /** created: vừa tạo tài khoản; reset: vừa đặt lại mật khẩu. */
  kind: 'created' | 'reset'
  /** Tên đăng nhập của người tạo: tab chuyển sang tài khoản khác (hết phiên, đăng nhập lại
   *  bằng người khác) thì không nhận. */
  createdBy: string
}

/** Thời hạn chờ bảng nhận mật khẩu, tính từ lúc chuyển giao. */
export const CREATED_ACCOUNT_TTL_MS = 30_000

let pending: CreatedAccount | null = null
let expiry: ReturnType<typeof setTimeout> | undefined
const listeners = new Set<() => void>()

function notify() {
  for (const listener of [...listeners]) listener()
}

/** Trang tạo gọi ngay khi máy chủ trả lời thành công, trước khi về bảng. */
export function handOverCreatedAccount(account: CreatedAccount): void {
  clearTimeout(expiry)
  pending = account
  expiry = setTimeout(clearCreatedAccount, CREATED_ACCOUNT_TTL_MS)
  notify()
}

/** Mật khẩu đang chờ nhận, nếu người đang xem là người đã tạo (không xóa: render lặp của
 *  React vẫn thấy cùng giá trị). */
export function peekCreatedAccount(viewer: string): CreatedAccount | null {
  return pending && pending.createdBy === viewer ? pending : null
}

/** Nghe việc chuyển giao (và xóa); trả hàm bỏ nghe. */
export function subscribeCreatedAccount(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Xóa mật khẩu đang chờ: bảng đã nhận, hết hạn, hoặc đăng xuất. */
export function clearCreatedAccount(): void {
  clearTimeout(expiry)
  expiry = undefined
  if (pending === null) return
  pending = null
  notify()
}
