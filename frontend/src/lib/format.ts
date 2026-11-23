// Định dạng hiển thị dùng chung (AD-27): luôn theo giờ Việt Nam, vi-VN, 24 giờ.
// Máy chủ lưu và trả giờ UTC dạng ISO-8601 có múi giờ; chỉ đổi múi khi hiển thị.

export const APP_LOCALE = 'vi-VN'
export const APP_TIME_ZONE = 'Asia/Ho_Chi_Minh'

const dateTimeFormatter = new Intl.DateTimeFormat(APP_LOCALE, {
  timeZone: APP_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

/** Ngày giờ đầy đủ, ví dụ "17:05:09 17/11/2026". */
export function formatDateTime(value: string | Date): string {
  return dateTimeFormatter.format(typeof value === 'string' ? new Date(value) : value)
}

// Ngày lịch (YYYY-MM-DD, không có giờ) đã là ngày theo giờ Việt Nam: chỉ định dạng, không
// đổi múi. Dựng mốc 00:00 UTC của ngày đó rồi in theo UTC, nên múi của trình duyệt không
// làm lệch ngày.
const calendarDateFormatter = new Intl.DateTimeFormat(APP_LOCALE, {
  timeZone: 'UTC',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})

/** Ngày lịch dạng YYYY-MM-DD, ví dụ "2026-11-17" → "17/11/2026". */
export function formatCalendarDate(value: string): string {
  const [year, month, day] = value.split('-').map(Number)
  return calendarDateFormatter.format(new Date(Date.UTC(year, month - 1, day)))
}

const integerFormatter = new Intl.NumberFormat(APP_LOCALE, { maximumFractionDigits: 0 })

/** Số nguyên theo vi-VN, dấu chấm ngăn hàng nghìn, ví dụ 1800 → "1.800". */
export function formatInteger(value: number): string {
  return integerFormatter.format(value)
}
