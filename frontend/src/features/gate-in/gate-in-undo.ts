// Đường dẫn tương đối: test đơn vị (tests/unit/gate-in-undo.test.ts) import file này.
import type { GateInStatusOut } from '../../client/types.gen.ts'
import {
  offerExpiry,
  offerLive,
  undoButton,
  undoErrorView,
  type ExpiringOffer,
  type UndoButton,
  type UndoErrorLike,
  type UndoErrorView,
  type UndoUi,
} from '../../lib/undo-offer.ts'
import type { GateInDraft } from './draft.ts'
import { LAST_STEP, stagePhase } from './rules.ts'

// Luật thuần của nút "Hoàn tác" ở G3 (story 5.11 phần B; UX-DR36). Phần chung với cabin 4.11 (hạn, nút,
// dải lỗi, "Thử lại") ở src/lib/undo-offer.ts; ở đây là phần riêng của G3:
// - Lời mời tạo khi G3 hiện (kết quả `PLACED` của lượt vừa xác nhận), hạn = lúc G3 hiện +
//   `gate_undo_seconds` của /api/meta; meta chưa về thì không có lời mời. Định danh lời mời là mã lượt.
//   Lời mời chỉ sống trong phiên màn hình: tải lại trang mà G3 hiện lại thì lời mời tính lại từ lúc đó.
// - Nút chính của G3: "Hoàn tác" khi còn lời mời (hoặc đang gửi), không thì "Lượt xe tiếp theo". Nút
//   "Lượt xe tiếp theo" quay lại sau lời mời thì khóa 1 giây.
// - Lỗi: dải (src/lib/undo-offer.ts `undoErrorView`); máy chủ đã kết luận thì lời mời kết thúc, G3 giữ
//   "Đã gate-in".
// - Thành công: G2 mở lại đúng lượt ở bước Xác nhận, nháp đã nhập giữ nguyên, chưa xác nhận.
// Không gọi API, không đọc i18n.

/** Lời mời hoàn tác gate-in: `code` là mã lượt (LX-…). */
export type GateUndoOffer = ExpiringOffer

/** Trạng thái hoàn tác của G3: lời mời và dải lỗi. */
export interface G3UndoState {
  offer: GateUndoOffer | null
  failure: UndoErrorView | null
}

export const NO_G3_UNDO: G3UndoState = { offer: null, failure: null }

/** G3 vừa hiện: lời mời mới khi kết quả là `PLACED` và đã biết thời lượng (`gate_undo_seconds` > 0).
 *  `shownAt`: lúc G3 hiện (ms, giờ máy khách). Không có dải lỗi cũ. */
export function g3Shown(
  result: Pick<GateInStatusOut, 'code' | 'stage'>,
  seconds: number | undefined,
  shownAt: number,
): G3UndoState {
  if (stagePhase(result.stage) !== 'placed') return NO_G3_UNDO
  const expiresAt = offerExpiry(seconds, shownAt)
  return { offer: expiresAt === null ? null : { code: result.code, expiresAt }, failure: null }
}

/** Hết hạn (hẹn giờ, hoặc kiểm lại khi trang hiện lại hay lúc bấm): bỏ lời mời, giữ dải lỗi. */
export function g3Expired(state: G3UndoState, now: number): G3UndoState {
  return state.offer !== null && !offerLive(state.offer, now) ? { ...state, offer: null } : state
}

/** Bấm "Hoàn tác" (lần gửi mới): bỏ dải lỗi cũ. */
export function g3Sending(state: G3UndoState): G3UndoState {
  return state.failure === null ? state : { ...state, failure: null }
}

/** Máy chủ trả lỗi cho lần hoàn tác của lượt `code`. 401: không dải (luồng phiên). Máy chủ đã kết luận
 *  (409 `UNDO_NOT_ALLOWED`, 403, `CONFLICT_RETRY` …): lời mời kết thúc. Mạng/5xx: giữ lời mời tới hạn để
 *  "Thử lại" cùng key. */
export function g3Failed(state: G3UndoState, error: UndoErrorLike, retryable: boolean, code: string): G3UndoState {
  const failure = undoErrorView(error, retryable, code)
  const ends = failure === null || failure.endsOffer
  return { offer: ends && state.offer?.code === code ? null : state.offer, failure }
}

/** "Đóng" của dải lỗi. */
export function g3Dismissed(state: G3UndoState): G3UndoState {
  return { ...state, failure: null }
}

// ---------------------------------------------------------------------------------------
// Nút chính của G3
// ---------------------------------------------------------------------------------------

export const GATE_UNDO_KEYS = {
  action: 'gateIn.undo.action',
  undoing: 'gateIn.undo.undoing',
  hint: 'gateIn.undo.hint',
} as const

export type GateUndoButton = UndoButton<typeof GATE_UNDO_KEYS>

export type G3Primary =
  | { kind: 'undo'; button: GateUndoButton }
  /** "Lượt xe tiếp theo"; `cooling`: 1 giây khóa ngay sau khi nút "Hoàn tác" rời chỗ. */
  | { kind: 'next'; cooling: boolean }

/** Nút chính của G3. `ui.cooling`: 1 giây khóa đầu của nút "Hoàn tác"; `nextCooling`: 1 giây khóa của
 *  "Lượt xe tiếp theo" sau lời mời. */
export function g3Primary(state: G3UndoState, ui: UndoUi & { nextCooling: boolean }): G3Primary {
  const button = undoButton(state.offer, ui, GATE_UNDO_KEYS)
  return button ? { kind: 'undo', button } : { kind: 'next', cooling: ui.nextCooling }
}

/** "Lượt xe tiếp theo" vừa quay lại chỗ nút "Hoàn tác" (hết hạn, máy chủ từ chối): khóa 1 giây. */
export function nextStartsCooling(previous: G3Primary['kind'], current: G3Primary['kind']): boolean {
  return previous === 'undo' && current === 'next'
}

// ---------------------------------------------------------------------------------------
// Thành công
// ---------------------------------------------------------------------------------------

/** Nháp G2 sau khi hoàn tác được: giữ mọi ô đã nhập (biển số, tài xế, container, seal, lý do gỡ cảnh báo) và
 *  mã lượt; về bước Xác nhận, chưa xác nhận (thôi hỏi lặp). Nháp ảnh không đổi (ảnh giữ nguyên). */
export function reopenedDraft(draft: GateInDraft): GateInDraft {
  return { ...draft, step: LAST_STEP, confirmed: false, confirmedAt: null }
}

export interface GateUndoAnnouncement {
  key: 'gateIn.undo.done'
  values: { code: string }
}

/** Câu `aria-live` sau khi hoàn tác được: "Đã hoàn tác gate-in lượt {mã}. Sửa và xác nhận lại.". */
export function gateUndoAnnouncement(code: string): GateUndoAnnouncement {
  return { key: 'gateIn.undo.done', values: { code } }
}
