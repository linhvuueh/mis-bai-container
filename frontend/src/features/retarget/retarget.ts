// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/retarget.test.ts, tsconfig.node.json không có
// alias `@/`) import file này.
import type { AttentionItemOut, AttentionOrderOut, OrderStatus, SlotSchema } from '../../client/types.gen.ts'

// Luật thuần của trang "Chọn ô mới" (/lenh/<mã>/chon-o; FR-15, UX-DR52; story 4.7 phần C): tìm mục của
// lệnh trong danh sách "Cần xử lý", block/bay mở sẵn của bộ chọn ô, lý do nút "Chọn ô này" chưa bấm
// được, câu toast sau khi lưu, và cách xử lý từng lỗi của POST …/retarget. Kết luận về ô (đạt hay không)
// là việc của máy chủ.

/** Mục "Cần xử lý" của lệnh `code` còn cần chọn ô mới (`action = CHOOSE_SLOT`); không còn thì null. Mã
 *  lệnh so không phân biệt hoa thường (URL gõ tay). */
export function retargetItem(items: readonly AttentionItemOut[], code: string): AttentionItemOut | null {
  const wanted = code.trim().toUpperCase()
  return items.find((item) => item.order.code.toUpperCase() === wanted && item.action === 'CHOOSE_SLOT') ?? null
}

/** Block và bay mở sẵn: của ô đích cũ, không có thì của ô nguồn; cả hai rỗng thì null. */
export function pickerStart(order: Pick<AttentionOrderOut, 'source' | 'target'>): { block: string; bay: number } | null {
  const slot: SlotSchema | null = order.target ?? order.source
  return slot ? { block: slot.block_code, bay: slot.bay } : null
}

/** Vì sao "Chọn ô này" chưa bấm được (`aria-disabled` kèm câu): chưa chọn ô đạt, hay chưa có lý do
 *  (rỗng hoặc chỉ khoảng trắng). Bấm được thì null. */
export function submitBlock(target: string | null, reason: string): 'target' | 'reason' | null {
  if (target === null) return 'target'
  if (reason.trim() === '') return 'reason'
  return null
}

export interface ToastWords {
  /** "Đã chọn ô {{slot}} cho {{code}}." */
  done: (slot: string, code: string) => string
  /** "Lệnh vẫn tạm dừng." (nối sau câu trên, cách một dấu cách). */
  stillPaused: string
}

/** Câu toast sau khi lưu. Lệnh còn lý do tạm dừng khác (vd. container bị giữ) thì thêm "Lệnh vẫn tạm
 *  dừng.". Ô lấy theo máy chủ trả, thiếu thì ô đã gửi. */
export function retargetToast(
  order: { code: string; status: OrderStatus; target: Pick<SlotSchema, 'code'> | null },
  slot: string,
  words: ToastWords,
): string {
  const text = words.done(order.target?.code ?? slot, order.code)
  return order.status === 'SUSPENDED' ? `${text} ${words.stillPaused}` : text
}

/** Phần của ApiError (src/lib/errors.ts) mà luật dưới đây đọc. */
export interface RetargetError {
  status: number | null
  code: string
  fields: Record<string, string[]>
}

/** Cách xử lý một lỗi của POST …/retarget:
 *  - `signIn`: 401, về đăng nhập;
 *  - `retry`: mạng, 5xx; alert kèm "Thử lại" gửi lại cùng key;
 *  - `gone`: 404 hay 409 `INVALID_TRANSITION` (lệnh đã được xử lý): banner "không còn cần chọn ô mới";
 *  - `slot`: 409 `SLOT_TAKEN`/`HC_VIOLATION`: dòng lỗi, bỏ ô đã chọn, đọc lại ô;
 *  - `blocked`: 409 `ORDER_BLOCKED`: câu của máy chủ, đọc lại ô;
 *  - `stale`: 409 `STALE_VERSION`: câu của máy chủ kèm "Tải lại";
 *  - `reason`: `REASON_REQUIRED` hay 422 tại `reason`: câu dưới ô lý do;
 *  - `target`: 422 tại `target`: câu trong alert, bỏ ô đã chọn;
 *  - `other`: còn lại (403, 409 lạ…): câu trong alert. */
export type RetargetFailure = 'signIn' | 'retry' | 'gone' | 'slot' | 'blocked' | 'stale' | 'reason' | 'target' | 'other'

export function retargetFailure(error: RetargetError): RetargetFailure {
  if (error.status === 401) return 'signIn'
  if (error.code === 'NETWORK_ERROR' || (error.status !== null && error.status >= 500)) return 'retry'
  if (error.status === 404) return 'gone'
  if (error.code === 'REASON_REQUIRED' || (error.status === 422 && error.fields.reason)) return 'reason'
  if (error.status === 422 && error.fields.target) return 'target'
  if (error.status === 409) {
    switch (error.code) {
      case 'INVALID_TRANSITION':
        return 'gone'
      case 'SLOT_TAKEN':
      case 'HC_VIOLATION':
        return 'slot'
      case 'ORDER_BLOCKED':
        return 'blocked'
      case 'STALE_VERSION':
        return 'stale'
    }
  }
  return 'other'
}

/** Lỗi lúc đọc hay kiểm ô làm trang không dùng được nữa: lệnh không còn (404) hay không còn Tạm dừng vì
 *  ô đích (409 `INVALID_TRANSITION`). */
export function isOrderGone(error: Pick<RetargetError, 'status' | 'code'>): boolean {
  return error.status === 404 || (error.status === 409 && error.code === 'INVALID_TRANSITION')
}
