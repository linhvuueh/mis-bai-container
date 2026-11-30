// Lõi thuần của trạng thái kết nối (story 4.6 phần A), dùng trong `useConnection` (src/lib/connection.ts,
// file đó re-export các tên dưới đây). Tách riêng, không import React hay đọc `window`/`navigator`: test
// đơn vị (tests/unit/connection.test.ts, tsconfig.node.json không có kiểu DOM) import file này.

export interface ConnectionState {
  /** Mất kết nối: offline, hoặc dữ liệu đã cũ. */
  lost: boolean
  /** Vừa kết nối lại (dải "Đã kết nối lại" đang hiện). */
  reconnected: boolean
}

export interface ConnectionInput {
  /** `navigator.onLine`. */
  online: boolean
  /** Dữ liệu tự cập nhật đã cũ (`stale` của các vùng poll của màn). */
  stale: boolean
}

/** Trạng thái ban đầu: chưa mất kết nối, chưa có gì để báo. */
export const INITIAL_CONNECTION: ConnectionState = { lost: false, reconnected: false }

/** Trạng thái kế tiếp, thuần: `lost = !online || stale`; `reconnected` bật khi `lost` true → false, tắt
 *  khi `lost` bật lại, còn lại giữ như trước. Không đổi gì thì trả lại đúng `prev`. */
export function nextConnection(prev: ConnectionState, input: ConnectionInput): ConnectionState {
  const lost = !input.online || input.stale
  const reconnected = lost ? false : prev.lost ? true : prev.reconnected
  if (lost === prev.lost && reconnected === prev.reconnected) return prev
  return { lost, reconnected }
}

/** Bỏ dải "Đã kết nối lại", thuần. Không đang hiện thì trả lại đúng `prev`. */
export function dismissReconnected(prev: ConnectionState): ConnectionState {
  return prev.reconnected ? { ...prev, reconnected: false } : prev
}
