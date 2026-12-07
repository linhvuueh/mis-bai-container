import { APP_UTC_OFFSET } from '@/lib/app-time'
import i18n from '@/lib/i18n'

// Định dạng hiển thị dùng chung (AD-27): luôn theo giờ Việt Nam, vi-VN, 24 giờ.
// Máy chủ lưu và trả giờ UTC dạng ISO-8601 có múi giờ; chỉ đổi múi khi hiển thị.

export const APP_LOCALE = 'vi-VN'
export const APP_TIME_ZONE = 'Asia/Ho_Chi_Minh'
// Độ lệch giờ Việt Nam (chuỗi và ms) và ngày theo lịch Việt Nam ở src/lib/app-time.ts (không import gì, để
// luật thuần và test đơn vị dùng được); xuất lại ở đây.
export { APP_UTC_OFFSET, APP_UTC_OFFSET_MS, appDay } from '@/lib/app-time'

const MINUTE_MS = 60_000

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

function toDate(value: string | Date): Date {
  return typeof value === 'string' ? new Date(value) : value
}

/** Ngày giờ đầy đủ, ví dụ "17:05:09 17/11/2026". */
export function formatDateTime(value: string | Date): string {
  return dateTimeFormatter.format(toDate(value))
}

// Các phần (năm, tháng, ngày, giờ, phút) theo giờ Việt Nam, để ghép giờ ngắn và giá trị ô
// `datetime-local` đúng một dạng, không phụ thuộc mẫu ngày giờ của trình duyệt.
const partsFormatter = new Intl.DateTimeFormat(APP_LOCALE, {
  timeZone: APP_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

interface AppParts {
  year: string
  month: string
  day: string
  hour: string
  minute: string
}

function appParts(value: string | Date): AppParts {
  const parts = partsFormatter.formatToParts(toDate(value))
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? ''
  return {
    year: part('year').padStart(4, '0'),
    month: part('month'),
    day: part('day'),
    hour: part('hour'),
    minute: part('minute'),
  }
}

/** Giờ ngắn theo giờ Việt Nam: giờ:phút rồi ngày/tháng, ví dụ "14:00 15/11". */
export function formatShortDateTime(value: string | Date): string {
  const { hour, minute, day, month } = appParts(value)
  return `${hour}:${minute} ${day}/${month}`
}

/** Ngày/tháng theo giờ Việt Nam, ví dụ "15/11" (S1: "hôm qua (cả ngày) 06/12"). */
export function formatDayMonth(value: string | Date): string {
  const { day, month } = appParts(value)
  return `${day}/${month}`
}

/** Giờ phút theo giờ Việt Nam, ví dụ "14:05" (mốc trong ngày, như "Đã tạm dừng cập nhật lúc 14:05"). */
export function formatTime(value: string | Date): string {
  const { hour, minute } = appParts(value)
  return `${hour}:${minute}`
}

/** Giờ phút kèm ngày đủ năm theo giờ Việt Nam, ví dụ "14:00 15/11/2026" (lịch sử dài nhiều tuần,
 *  nhiều năm, như "Xử lý lúc" của màn "Đã xử lý"). */
export function formatMinuteDateTime(value: string | Date): string {
  const { hour, minute, day, month, year } = appParts(value)
  return `${hour}:${minute} ${day}/${month}/${year}`
}

/** Giá trị ô `datetime-local` theo giờ Việt Nam (bỏ giây), dù trình duyệt ở múi giờ nào, ví dụ
 *  "2026-11-15T07:00:00Z" → "2026-11-15T14:00". */
export function toAppDateTimeInput(value: string | Date): string {
  const { year, month, day, hour, minute } = appParts(value)
  return `${year}-${month}-${day}T${hour}:${minute}`
}

const DATE_TIME_INPUT = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,3})?)?$/

/** ISO-8601 kèm múi giờ Việt Nam từ giá trị ô `datetime-local` (luôn hiểu là giờ Việt Nam, dù
 *  trình duyệt ở múi giờ nào), ví dụ "2026-11-15T14:00" → "2026-11-15T14:00:00+07:00". Rỗng
 *  hoặc không đọc được thì null. */
export function fromAppDateTimeInput(value: string): string | null {
  const match = DATE_TIME_INPUT.exec(value.trim())
  if (!match) return null
  const [, year, month, day, hour, minute, second = '00'] = match
  const iso = `${year}-${month}-${day}T${hour}:${minute}:${second}${APP_UTC_OFFSET}`
  return Number.isFinite(Date.parse(iso)) ? iso : null
}

/** Thời gian còn lại, làm tròn lên theo phút: dưới 1 giờ "còn 45 phút"; dưới 48 giờ "còn 4 giờ
 *  20 phút" (tròn giờ thì "còn 5 giờ"); từ 48 giờ "còn 3 ngày 2 giờ" (tròn ngày thì "còn 3
 *  ngày"). Đã hết (≤ 0) thì null. */
export function formatRemaining(ms: number): string | null {
  if (!(ms > 0)) return null
  const totalMinutes = Math.ceil(ms / MINUTE_MS)
  if (totalMinutes < 60) return i18n.t('format.remaining.minutes', { minutes: totalMinutes })
  const totalHours = Math.floor(totalMinutes / 60)
  if (totalHours < 48) {
    const minutes = totalMinutes % 60
    return minutes === 0
      ? i18n.t('format.remaining.hours', { hours: totalHours })
      : i18n.t('format.remaining.hoursMinutes', { hours: totalHours, minutes })
  }
  const days = Math.floor(totalHours / 24)
  const hours = totalHours % 24
  return hours === 0
    ? i18n.t('format.remaining.days', { days })
    : i18n.t('format.remaining.daysHours', { days, hours })
}

/** Cut-off kèm đếm ngược theo `now` (giờ máy chủ, src/lib/server-clock.ts): "còn 4 giờ 20 phút
 *  · 14:00 15/11"; đã qua thì "Đã qua cut-off · 14:00 15/11". */
export function formatCutoff(cutoff: string | Date, now: number): string {
  const time = formatShortDateTime(cutoff)
  const remaining = formatRemaining(toDate(cutoff).getTime() - now)
  return remaining === null
    ? i18n.t('format.cutoff.passed', { time })
    : i18n.t('format.cutoff.remaining', { remaining, time })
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

const percentFormatter = new Intl.NumberFormat(APP_LOCALE, { maximumFractionDigits: 1 })

/** Phần trăm theo vi-VN, tối đa một chữ số thập phân, ví dụ 14 → "14%", 14.2 → "14,2%". Số
 *  đã là phần trăm (0–100), không nhân 100. */
export function formatPercent(value: number): string {
  return `${percentFormatter.format(value)}%`
}

const decimalFormatter = new Intl.NumberFormat(APP_LOCALE, { maximumFractionDigits: 1 })

/** Số thập phân theo vi-VN, tối đa một chữ số thập phân, ví dụ -18.5 → "-18,5". */
export function formatDecimal(value: number): string {
  return decimalFormatter.format(value)
}
