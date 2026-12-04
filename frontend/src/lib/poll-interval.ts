// Nhịp poll của `usePolledQuery` (src/lib/polled-query.ts), hàm thuần: test đơn vị
// (tests/unit/gate-in.test.ts) import file này bằng đường dẫn tương đối, không kéo theo React.
//
// Mặc định mọi vùng tự cập nhật poll mỗi `POLL_INTERVAL_MS`. Một màn có thể xin nhịp nhanh có trần thời
// gian (`FastPoll`): poll mỗi `intervalMs` cho tới `untilMs` (giờ máy khách, ms), rồi về nhịp thường.
// Hiện chỉ G2 dùng (chờ gợi ý vị trí sau "Xác nhận gate-in": 1 giây trong 30 giây, story 5.4 phần B;
// EXPERIENCE.md "Chờ gợi ý": ngoại lệ duy nhất của nhịp 3 giây).

/** Nhịp poll `[GIẢ ĐỊNH]`, epic context (EXPERIENCE.md "Hàng đợi và độ mới dữ liệu": khoảng 3
 *  giây để đạt NFR-03 ≤ 5 giây). GET /api/meta chưa trả số này. */
export const POLL_INTERVAL_MS = 3_000

/** Nhịp nhanh có trần: poll mỗi `intervalMs` (ms) khi giờ máy khách còn trước `untilMs` (ms, như
 *  `Date.now()`). */
export interface FastPoll {
  intervalMs: number
  untilMs: number
}

/** Độ trễ tới lần poll kế tiếp lúc `now` (ms, như `Date.now()`): nhịp nhanh khi còn trong hạn, không thì
 *  `base` (mặc định `POLL_INTERVAL_MS`). Nhịp nhanh không dương hay không phải số thì bỏ qua. */
export function pollDelay(now: number, fast: FastPoll | null | undefined, base: number = POLL_INTERVAL_MS): number {
  if (!fast || !Number.isFinite(fast.intervalMs) || fast.intervalMs <= 0) return base
  return now < fast.untilMs ? fast.intervalMs : base
}
