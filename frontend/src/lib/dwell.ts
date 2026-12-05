// Hàm thuần, không import gì: test đơn vị (tests/unit/gate-out.test.ts) import file này.

// Thời gian xe trong cảng (FR-07, FR-20; story 5.8 phần B; EXPERIENCE.md UJ-2b bước 6): từ giờ vào cổng
// (`gated_in_at`) tới giờ ra cổng (`gated_out_at`), làm tròn xuống theo phút. Không đọc i18n: trả khóa dịch
// và tham số, màn dịch. Dùng ở G4 (dải "Đã gate-out") và K3 (story 5.8 phần C).
//
// - dưới 60 phút: "{{m}} phút";
// - từ 60 phút: "{{h}} giờ {{m}} phút";
// - từ 24 giờ: "{{d}} ngày {{h}} giờ".

export type DwellText =
  | { key: 'gateOut.dwell.minutes'; values: { m: number } }
  | { key: 'gateOut.dwell.hours'; values: { h: number; m: number } }
  | { key: 'gateOut.dwell.days'; values: { d: number; h: number } }

const MINUTE_MS = 60_000
const HOUR_MINUTES = 60
const DAY_MINUTES = 24 * HOUR_MINUTES

/** Thời gian trong cảng theo phút đã làm tròn xuống. Thiếu giờ vào, giờ không đọc được, hay giờ ra trước
 *  giờ vào: null (không hiện dòng). */
export function dwellMinutes(gatedInAt: string | null | undefined, gatedOutAt: string | null | undefined): number | null {
  if (!gatedInAt || !gatedOutAt) return null
  const start = Date.parse(gatedInAt)
  const end = Date.parse(gatedOutAt)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null
  return Math.floor((end - start) / MINUTE_MS)
}

/** Câu thời gian trong cảng (khóa và tham số); null khi không tính được. */
export function dwellText(gatedInAt: string | null | undefined, gatedOutAt: string | null | undefined): DwellText | null {
  const minutes = dwellMinutes(gatedInAt, gatedOutAt)
  if (minutes === null) return null
  if (minutes < HOUR_MINUTES) return { key: 'gateOut.dwell.minutes', values: { m: minutes } }
  if (minutes < DAY_MINUTES) {
    return { key: 'gateOut.dwell.hours', values: { h: Math.floor(minutes / HOUR_MINUTES), m: minutes % HOUR_MINUTES } }
  }
  return {
    key: 'gateOut.dwell.days',
    values: { d: Math.floor(minutes / DAY_MINUTES), h: Math.floor((minutes % DAY_MINUTES) / HOUR_MINUTES) },
  }
}
