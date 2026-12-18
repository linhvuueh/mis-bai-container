// Đường dẫn tương đối: test đơn vị (tests/unit/cabin-undo.test.ts, tsconfig.node.json không có alias) import
// file này.
import type { CabinActionOut, CabinOrdersOut } from '../../client/types.gen.ts'
import {
  offerExpiry,
  offerLive,
  offerRemaining,
  showsRetry,
  undoButton as sharedUndoButton,
  undoErrorView,
  type UndoButton as SharedUndoButton,
  type UndoErrorView,
  type UndoUi,
} from '../../lib/undo-offer.ts'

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
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch. Phần không riêng cabin (hạn, nút,
// dải lỗi, "Thử lại") ở src/lib/undo-offer.ts, dùng chung với G3 của GATE (story 5.11 phần B).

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
  if (result.outcome !== 'DONE') return null
  const expiresAt = offerExpiry(seconds, receivedAt)
  return expiresAt === null ? null : { orderId: result.order.id, code: result.order.code, expiresAt }
}

export { offerLive, offerRemaining, showsRetry, undoErrorView }
export type { UndoErrorView, UndoUi }

// ---------------------------------------------------------------------------------------
// Nút "Hoàn tác"
// ---------------------------------------------------------------------------------------

const CABIN_UNDO_KEYS = {
  action: 'cabin.undo.action',
  undoing: 'cabin.undo.undoing',
  hint: 'cabin.undo.hint',
} as const

export type UndoLabelKey = 'cabin.undo.action' | 'cabin.undo.undoing'

/** Nút "Hoàn tác" của cabin; phụ đề "Hoàn tác Hoàn thành lệnh {mã}". */
export type UndoButton = SharedUndoButton<typeof CABIN_UNDO_KEYS>

/** Nút "Hoàn tác" ở chỗ nút chính (luật chung ở src/lib/undo-offer.ts). */
export function undoButton(offer: UndoOffer | null, ui: UndoUi): UndoButton | null {
  return sharedUndoButton(offer, ui, CABIN_UNDO_KEYS)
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

/** Dữ liệu cabin vừa nhận cho thấy lệnh đã quay lại Đang làm (vd. lỗi mạng mà máy chủ thật ra đã hoàn tác):
 *  dải lỗi hoàn tác của lệnh đó không còn đúng. */
export function orderBackInProgress(data: Pick<CabinOrdersOut, 'current' | 'next'>, orderId: number): boolean {
  return [data.current, ...data.next].some((order) => order?.id === orderId && order.status === 'IN_PROGRESS')
}
