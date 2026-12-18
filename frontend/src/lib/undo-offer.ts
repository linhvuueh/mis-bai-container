// Luật thuần dùng chung của nút "Hoàn tác" ở màn hiện trường (UX-DR36): cabin R1 sau "Hoàn thành" (story
// 4.11 phần B, src/features/cabin/cabin-undo.ts) và G3 sau "Xác nhận gate-in" (story 5.11 phần B,
// src/features/gate-in/gate-in-undo.ts). Một nguồn luật cho: hạn của lời mời, nút "Hoàn tác" chiếm chỗ nút
// chính (đang gửi, mất kết nối, khóa 1 giây, hết hạn), dải lỗi và "Thử lại".
//
// - Lời mời chỉ sống trong phiên màn hình; thời lượng lấy từ /api/meta (meta chưa về thì không có lời mời).
// - Hạn là giờ máy khách (ms); màn kiểm lại hạn lúc bấm và khi trang hiện lại.
// - Mỗi màn truyền khóa dịch của mình (`UndoKeys`) và định danh lời mời của mình (id lệnh, mã lượt).
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.
//
// Đường dẫn tương đối, không alias: test đơn vị (tests/unit/undo-offer.test.ts) import file này.

/** Phần chung của mọi lời mời hoàn tác: mã hiện cho người dùng và mốc hết hạn. */
export interface ExpiringOffer {
  /** Mã hiện ở phụ đề nút và câu thông báo (vd. L-0931, LX-1042). */
  code: string
  /** Mốc hết hạn (ms, giờ máy khách). */
  expiresAt: number
}

/** Khóa 1 giây ngay khi nút "Hoàn tác" hiện (chạm đúp nút vừa bấm không hoàn tác nhầm), và khi nút chính quay
 *  lại sau lời mời. Định nghĩa duy nhất: khóa nút chính của cabin (`COOLDOWN_MS` ở cabin-orders.ts) dùng lại
 *  hằng này. */
export const UNDO_COOLDOWN_MS = 1_000

/** Mốc hết hạn khi đã biết thời lượng (> 0 giây); thời lượng chưa biết (meta chưa về) hay không dương thì
 *  null: không có lời mời, không đoán. `from`: lúc bắt đầu tính (ms). */
export function offerExpiry(seconds: number | undefined, from: number): number | null {
  if (seconds === undefined || !(seconds > 0)) return null
  return from + seconds * 1_000
}

/** Còn trong hạn ở thời điểm `now`. */
export function offerLive<T extends Pick<ExpiringOffer, 'expiresAt'>>(offer: T | null, now: number): offer is T {
  return offer !== null && now < offer.expiresAt
}

/** Thời gian còn lại tới hạn (ms, không âm); không có lời mời thì 0. */
export function offerRemaining(offer: Pick<ExpiringOffer, 'expiresAt'> | null, now: number): number {
  return offer === null ? 0 : Math.max(0, offer.expiresAt - now)
}

// ---------------------------------------------------------------------------------------
// Nút "Hoàn tác"
// ---------------------------------------------------------------------------------------

/** Khóa dịch của một màn: nhãn nút, nhãn khi đang gửi, phụ đề (tham số `code`). */
export interface UndoKeys {
  action: string
  undoing: string
  hint: string
}

export interface UndoButton<K extends UndoKeys = UndoKeys> {
  labelKey: K['action'] | K['undoing']
  /** Phụ đề có mã của lời mời. */
  hint: { key: K['hint']; values: { code: string } }
  /** Đang chờ máy chủ: `pending` (giữ cỡ, `aria-busy`, chặn chạm lặp). */
  pending: boolean
  /** `aria-disabled`: mất kết nối (kèm dòng "Mất kết nối, chưa gửi được."), hoặc trong 1 giây khóa ngay sau
   *  khi nút hiện (không có dòng lý do). null là bấm được. */
  blocked: 'offline' | 'cooldown' | null
}

export interface UndoUi {
  /** Đang gửi hoàn tác. */
  sending: boolean
  /** Mất kết nối (src/lib/connection.ts). */
  offline: boolean
  /** Lời mời đã quá hạn (`!offerLive(offer, now)`). Mặc định false (màn bỏ lời mời đúng lúc hết hạn). */
  expired?: boolean
  /** Trong 1 giây khóa ngay sau khi lời mời được tạo. Mặc định false. */
  cooling?: boolean
}

/** Nút "Hoàn tác" ở chỗ nút chính: có khi lời mời còn hạn, hoặc đang gửi (yêu cầu đang bay giữ nút tới khi
 *  máy chủ trả lời, kể cả khi vừa quá hạn). Không có lời mời thì null (nút chính thường của màn). */
export function undoButton<K extends UndoKeys>(
  offer: Pick<ExpiringOffer, 'code'> | null,
  ui: UndoUi,
  keys: K,
): UndoButton<K> | null {
  if (offer === null) return null
  const hint = { key: keys.hint as K['hint'], values: { code: offer.code } }
  if (ui.sending) return { labelKey: keys.undoing, hint, pending: true, blocked: null }
  if (ui.expired) return null
  const blocked = ui.offline ? 'offline' : ui.cooling ? 'cooldown' : null
  return { labelKey: keys.action, hint, pending: false, blocked }
}

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

/** Dạng lỗi tối thiểu (ApiError của src/lib/errors.ts). */
export interface UndoErrorLike {
  code: string
  status: number | null
  message: string
}

export interface UndoErrorView {
  /** Mã của lời mời lúc gửi (tiêu đề dải). */
  code: string
  /** Câu của máy chủ (hoặc câu lỗi mạng/5xx của client). */
  message: string
  /** Có "Thử lại" (cùng Idempotency-Key) khi lời mời còn hạn. */
  retry: boolean
  /** Lời mời kết thúc (máy chủ đã kết luận: 409 `UNDO_NOT_ALLOWED`, 403, …): nút "Hoàn tác" mất. */
  endsOffer: boolean
}

/** Dải lỗi của hoàn tác. 401 thì null (luồng phiên đưa về trang đăng nhập).
 *  - Lỗi mạng, 5xx (`retryable`): câu lỗi kèm "Thử lại" cùng key; lời mời giữ tới hạn.
 *  - 409 `UNDO_NOT_ALLOWED` và lỗi khác máy chủ đã kết luận: câu máy chủ, không thử lại; lời mời kết thúc. */
export function undoErrorView(error: UndoErrorLike, retryable: boolean, code: string): UndoErrorView | null {
  if (error.status === 401) return null
  return { code, message: error.message, retry: retryable, endsOffer: !retryable }
}

/** "Thử lại" trong dải chỉ hiện khi lỗi gửi lại được và lời mời còn (còn hạn hoặc đang gửi). */
export function showsRetry(view: UndoErrorView | null, offerShown: boolean): boolean {
  return view !== null && view.retry && offerShown
}
