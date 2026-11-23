import { useSyncExternalStore } from 'react'

// Giờ máy chủ cho mọi "bây giờ" trên màn (AD-27, UX-DR38; story 2.3B, việc hoãn từ 1.4): đếm
// ngược cut-off ở D4, sau này "Cập nhật n giây trước". Đồng hồ của máy khách có thể lệch (máy
// để sai giờ), nên độ lệch được đo một lần từ `server_now` của GET /api/meta: src/lib/meta.ts
// ghi `Date.now()` ngay trước khi gửi và ngay sau khi nhận rồi gọi `recordServerTime`. Máy chủ
// ghi `server_now` ở đâu đó giữa hai mốc đó, nên lấy mốc giữa làm giờ máy khách tương ứng: sai số
// tối đa nửa thời gian khứ hồi của request (đúng khi đường đi và đường về mất bằng nhau). Giờ máy
// chủ là `Date.now()` cộng độ lệch đó; đủ cho đồng hồ theo phút.
//
// Chưa nhận meta thì độ lệch là 0 (giờ máy khách): màn cần giờ đúng chờ meta rồi mới hiện giờ.
// Phiên kết thúc thì cache react-query bị xóa, meta đọc lại ở lần sau và độ lệch được đo lại.

const MINUTE_MS = 60_000

/** Giờ máy chủ trừ giờ máy khách (ms); null khi chưa nhận meta. */
let offsetMs: number | null = null

/** Ghi độ lệch đồng hồ từ `server_now` (ISO-8601) của GET /api/meta, `Date.now()` lúc gửi
 *  (`sentAt`) và lúc nhận phản hồi (`receivedAt`): độ lệch là `server_now` trừ mốc giữa hai lúc.
 *  `server_now` không đọc được thì bỏ qua. */
export function recordServerTime(serverNow: string, sentAt: number, receivedAt: number) {
  const server = Date.parse(serverNow)
  if (!Number.isFinite(server) || !Number.isFinite(sentAt) || !Number.isFinite(receivedAt)) return
  offsetMs = server - (sentAt + receivedAt) / 2
  // Giờ đang giữ tính theo độ lệch cũ: tính lại, và báo các màn đang theo dõi.
  snapshot = null
  if (listeners.size > 0) tick()
}

/** Đã đo được độ lệch (đã nhận GET /api/meta). */
export function hasServerTime(): boolean {
  return offsetMs !== null
}

/** Giờ máy chủ lúc này (ms, cùng thang với `Date.now()`). */
export function serverNow(): number {
  return Date.now() + (offsetMs ?? 0)
}

// ---------------------------------------------------------------------------------------
// Đồng hồ theo phút: một hẹn giờ dùng chung cho mọi màn đang theo dõi, gọi ở đầu mỗi phút
// theo giờ máy chủ (mốc cut-off nhập từ ô ngày giờ luôn tròn phút, nên chữ "còn n phút" đổi
// đúng lúc), và ngay khi tab hiện lại (hẹn giờ của tab ẩn bị trình duyệt làm chậm).
// ---------------------------------------------------------------------------------------

/** Giờ máy chủ (ms) ở lần cập nhật gần nhất; null là chưa tính. */
let snapshot: number | null = null
const listeners = new Set<() => void>()
let timer: number | undefined

function minuteOf(time: number): number {
  return Math.floor(time / MINUTE_MS)
}

function schedule() {
  window.clearTimeout(timer)
  // Thêm 1 ms để chắc chắn đã sang phút mới khi hẹn giờ chạy.
  timer = window.setTimeout(tick, MINUTE_MS - (serverNow() % MINUTE_MS) + 1)
}

function tick() {
  snapshot = serverNow()
  for (const listener of listeners) listener()
  schedule()
}

function onVisibilityChange() {
  if (document.visibilityState === 'visible') tick()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  if (listeners.size === 1) {
    refreshIfStale()
    schedule()
    document.addEventListener('visibilitychange', onVisibilityChange)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size > 0) return
    window.clearTimeout(timer)
    timer = undefined
    document.removeEventListener('visibilitychange', onVisibilityChange)
  }
}

/** Không có hẹn giờ chạy (chưa ai theo dõi) thì giờ đang giữ có thể đã cũ: lấy lại khi đã sang
 *  phút khác. Trong cùng một phút trả đúng một giá trị, như `useSyncExternalStore` đòi. */
function refreshIfStale() {
  const now = serverNow()
  if (snapshot === null || minuteOf(now) !== minuteOf(snapshot)) snapshot = now
}

function getSnapshot(): number {
  if (snapshot === null || listeners.size === 0) refreshIfStale()
  return snapshot as number
}

/** Giờ máy chủ (ms), cập nhật ở đầu mỗi phút theo giờ máy chủ và khi tab hiện lại. Dùng cho
 *  chữ theo phút (đếm ngược cut-off); không đặt chữ này trong vùng `aria-live`. */
export function useServerNow(): number {
  return useSyncExternalStore(subscribe, getSnapshot)
}
