// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/cabin-undo.test.ts, tsconfig.node.json không có
// alias) import file này.
import type { CabinActionOut, CabinOrdersOut } from '../../client/types.gen.ts'
import type { ActionErrorLike } from './cabin-orders.ts'

// Luật thuần của R1 · Cabin RTG, phần "Hoàn tác" (story 4.11 phần B; UX-DR36): lời mời hoàn tác sau một lần
// "Hoàn thành" của chính Lái RTG, hạn của nó, nút "Hoàn tác" chiếm chỗ nút chính, ánh xạ lỗi của
// POST /api/work-orders/{id}/undo và câu thông báo sau khi hoàn tác được.
//
// - Lời mời chỉ sống trong phiên màn hình (state của CabinScreen): không có cho lệnh hoàn thành ở thiết bị
//   khác hay trước khi tải lại trang.
// - Thời lượng là `cabin_undo_seconds` của /api/meta; meta chưa về thì không có lời mời (không đoán).
// - Hạn tính từ lúc nhận response "Hoàn thành" thành công (`receivedAt`, giờ máy khách).
// - Trong hạn (hoặc đang gửi hoàn tác), nút "Hoàn tác" chiếm chỗ nút chính của thanh đáy, kể cả khi không
//   còn lệnh nào; "Bắt đầu" lệnh kế chỉ bấm được khi lời mời hết hạn hay đã dùng.
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.

/** Lời mời hoàn tác "Hoàn thành" của một lệnh. */
export interface UndoOffer {
  orderId: number
  /** Mã lệnh, vd. L-0931 (phụ đề nút, câu thông báo). */
  code: string
  /** Mốc hết hạn (ms, giờ máy khách). */
  expiresAt: number
}

/** Lời mời từ kết quả "Hoàn thành": chỉ khi `outcome = DONE` và đã biết thời lượng (`cabin_undo_seconds` > 0).
 *  `receivedAt`: lúc nhận response thành công. */
export function undoOffer(
  result: Pick<CabinActionOut, 'outcome' | 'order'>,
  seconds: number | undefined,
  receivedAt: number,
): UndoOffer | null {
  if (result.outcome !== 'DONE' || seconds === undefined || !(seconds > 0)) return null
  return { orderId: result.order.id, code: result.order.code, expiresAt: receivedAt + seconds * 1_000 }
}

/** Còn trong hạn ở thời điểm `now`. */
export function offerLive(offer: UndoOffer | null, now: number): offer is UndoOffer {
  return offer !== null && now < offer.expiresAt
}

/** Thời gian còn lại tới hạn (ms, không âm); không có lời mời thì 0. */
export function offerRemaining(offer: UndoOffer | null, now: number): number {
  return offer === null ? 0 : Math.max(0, offer.expiresAt - now)
}

// ---------------------------------------------------------------------------------------
// Nút "Hoàn tác"
// ---------------------------------------------------------------------------------------

export type UndoLabelKey = 'cabin.undo.action' | 'cabin.undo.undoing'

export interface UndoButton {
  labelKey: UndoLabelKey
  /** Phụ đề "Hoàn tác Hoàn thành lệnh {mã}". */
  hint: { key: 'cabin.undo.hint'; values: { code: string } }
  /** Đang chờ máy chủ: `pending` (giữ cỡ, `aria-busy`, chặn chạm lặp). */
  pending: boolean
  /** `aria-disabled`: mất kết nối (kèm dòng "Mất kết nối, chưa gửi được."), hoặc trong 1 giây khóa ngay sau
   *  khi nút hiện (chạm đúp "Hoàn thành" không hoàn tác nhầm; không có dòng lý do). null là bấm được. */
  blocked: 'offline' | 'cooldown' | null
}

export interface UndoUi {
  /** Đang gửi hoàn tác. */
  sending: boolean
  /** Mất kết nối (src/lib/connection.ts). */
  offline: boolean
  /** Lời mời đã quá hạn (`!offerLive(offer, now)`). Màn bỏ lời mời đúng lúc hết hạn bằng hẹn giờ, nên lời mời
   *  còn trong state là còn hạn (mặc định false). */
  expired?: boolean
  /** Trong 1 giây khóa (`COOLDOWN_MS`) ngay sau khi lời mời được tạo. Mặc định false. */
  cooling?: boolean
}

/** Nút "Hoàn tác" ở chỗ nút chính: có khi lời mời còn hạn, hoặc đang gửi (yêu cầu đang bay giữ nút tới khi
 *  máy chủ trả lời, kể cả khi vừa quá hạn). Không có lời mời thì null (nút chính của lệnh hiện tại). */
export function undoButton(offer: UndoOffer | null, ui: UndoUi): UndoButton | null {
  if (offer === null) return null
  const hint = { key: 'cabin.undo.hint' as const, values: { code: offer.code } }
  if (ui.sending) return { labelKey: 'cabin.undo.undoing', hint, pending: true, blocked: null }
  if (ui.expired) return null
  const blocked = ui.offline ? 'offline' : ui.cooling ? 'cooldown' : null
  return { labelKey: 'cabin.undo.action', hint, pending: false, blocked }
}

// ---------------------------------------------------------------------------------------
// Kết quả
// ---------------------------------------------------------------------------------------

export interface UndoAnnouncement {
  key: 'cabin.undo.done'
  values: { code: string }
}

/** Câu `aria-live` sau khi máy chủ trả hoàn tác được: "Đã hoàn tác lệnh {mã}. Lệnh quay lại Đang làm.". */
export function undoAnnouncement(code: string): UndoAnnouncement {
  return { key: 'cabin.undo.done', values: { code } }
}

export interface UndoErrorView {
  /** Mã lệnh của lời mời lúc gửi (tiêu đề dải). */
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
 *  - 409 `UNDO_NOT_ALLOWED` và lỗi khác máy chủ đã kết luận: câu máy chủ, không thử lại; lời mời kết thúc,
 *    lệnh giữ Hoàn thành. */
export function undoErrorView(error: ActionErrorLike, retryable: boolean, code: string): UndoErrorView | null {
  if (error.status === 401) return null
  return { code, message: error.message, retry: retryable, endsOffer: !retryable }
}

/** "Thử lại" trong dải chỉ hiện khi lỗi gửi lại được và lời mời còn (còn hạn hoặc đang gửi). */
export function showsRetry(view: UndoErrorView | null, offerShown: boolean): boolean {
  return view !== null && view.retry && offerShown
}

/** Dữ liệu cabin vừa nhận cho thấy lệnh đã quay lại Đang làm (vd. lỗi mạng mà máy chủ thật ra đã hoàn tác):
 *  dải lỗi hoàn tác của lệnh đó không còn đúng. */
export function orderBackInProgress(data: Pick<CabinOrdersOut, 'current' | 'next'>, orderId: number): boolean {
  return [data.current, ...data.next].some((order) => order?.id === orderId && order.status === 'IN_PROGRESS')
}
