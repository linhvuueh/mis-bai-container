// Hàm thuần, không import gì: luật thuần (src/features/gate-transactions/truck-visits.ts) và test đơn vị
// import file này; src/lib/format.ts xuất lại các hằng ở đây (AD-27: luôn theo giờ Việt Nam).

/** Giờ Việt Nam cố định UTC+7 (không có giờ mùa hè): múi của ô ngày giờ gửi lên máy chủ. */
export const APP_UTC_OFFSET = '+07:00'
/** Cùng độ lệch đó tính bằng ms. */
export const APP_UTC_OFFSET_MS = 7 * 3_600_000

const DAY_MS = 86_400_000

/** Số thứ tự ngày theo lịch giờ Việt Nam của một mốc (ms), để so "cùng ngày"; null khi mốc không đọc
 *  được. */
export function appDay(ms: number): number | null {
  return Number.isFinite(ms) ? Math.floor((ms + APP_UTC_OFFSET_MS) / DAY_MS) : null
}
