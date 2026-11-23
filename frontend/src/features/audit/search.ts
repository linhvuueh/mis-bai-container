import type { ActorKind, ListAuditEntriesData } from '@/client'
import { APP_TIME_ZONE } from '@/lib/format'
import { serverNow } from '@/lib/server-clock'

// Luật URL của S3 · Nhật ký (một chỗ duy nhất): search params ↔ query của
// GET /api/audit-entries, ranh ngày theo giờ Việt Nam. Hàm thuần, không gọi API.
//
// Tên tham số viết kebab tiếng Việt như `loi-vao` của C2. `ten-tac-nhan` và `ma-doi-tuong`
// chỉ để hiện nhãn trên chip, không gửi lên API. `trang` là `next_cursor` của trang trước.

export interface AuditSearch {
  'loai-tac-nhan'?: ActorKind
  /** Id tác nhân; chỉ có khi có `loai-tac-nhan` khác SYSTEM. */
  'tac-nhan'?: number
  /** Tên tác nhân hiện trên chip (không gửi lên API). */
  'ten-tac-nhan'?: string
  /** Loại đối tượng: tên model ở máy chủ, ví dụ `User`. */
  'loai-doi-tuong'?: string
  /** Id đối tượng; chỉ có khi có `loai-doi-tuong`. */
  'doi-tuong'?: number
  /** Mã đối tượng hiện trên chip (không gửi lên API). */
  'ma-doi-tuong'?: string
  /** Từ ngày (YYYY-MM-DD, theo giờ Việt Nam), gồm cả ngày đó. */
  tu?: string
  /** Đến ngày (YYYY-MM-DD, theo giờ Việt Nam), gồm cả ngày đó. */
  den?: string
  /** Cursor của trang đang xem; không có là trang mới nhất. */
  trang?: string
}

export type AuditQuery = NonNullable<ListAuditEntriesData['query']>

export const ACTOR_KINDS: readonly ActorKind[] = ['USER', 'API_KEY', 'SYSTEM']

/** Giờ Việt Nam cố định UTC+7 (không có giờ mùa hè). */
const VIETNAM_OFFSET = '+07:00'
const DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/
/** Tên model ở máy chủ (cột `object_type` dài tối đa 64 ký tự). */
const OBJECT_TYPE_PATTERN = /^[A-Za-z][A-Za-z0-9_]{0,63}$/
const POSITIVE_INT_PATTERN = /^[1-9]\d*$/
/** Nhãn trên chip: tên đăng nhập, tên khóa API, mã đối tượng (cột dài tối đa 150 ký tự). */
const MAX_LABEL_LENGTH = 150
/** Cursor là chuỗi base64url của (thời điểm, id): dài hơn mức này chắc chắn là sai. */
const MAX_CURSOR_LENGTH = 200

/** `validateSearch` của route `/nhat-ky`: giá trị sai thì bỏ (id không phải số nguyên
 *  dương, ngày không có thật, id không kèm loại, `den` trước `tu`), để không gửi lên API.
 *  Mọi khóa đều được ghi rõ, kể cả undefined: khóa bị bỏ đi thì router giữ lại giá trị thô
 *  của URL. */
export function validateAuditSearch(search: Record<string, unknown>): AuditSearch {
  const actorKind = asActorKind(search['loai-tac-nhan'])
  // SYSTEM không có id tác nhân.
  const actorId = actorKind && actorKind !== 'SYSTEM' ? asPositiveInt(search['tac-nhan']) : undefined
  const objectType = asObjectType(search['loai-doi-tuong'])
  const objectId = objectType ? asPositiveInt(search['doi-tuong']) : undefined
  let from = asCalendarDate(search.tu)
  let to = asCalendarDate(search.den)
  // Khoảng ngược (đến trước từ) là khoảng sai: bỏ cả hai, máy chủ sẽ từ chối nó.
  if (from && to && to < from) {
    from = undefined
    to = undefined
  }
  return {
    'loai-tac-nhan': actorKind,
    'tac-nhan': actorId,
    'ten-tac-nhan': actorId === undefined ? undefined : asText(search['ten-tac-nhan'], MAX_LABEL_LENGTH),
    'loai-doi-tuong': objectType,
    'doi-tuong': objectId,
    'ma-doi-tuong': objectId === undefined ? undefined : asText(search['ma-doi-tuong'], MAX_LABEL_LENGTH),
    tu: from,
    den: to,
    trang: asText(search.trang, MAX_CURSOR_LENGTH),
  }
}

/** Query của GET /api/audit-entries cho search đã kiểm. `from` là 00:00 ngày `tu`, `to` là
 *  00:00 ngày sau `den` (khoảng nửa mở nên `den` gồm trọn ngày đó), theo giờ Việt Nam. */
export function toAuditQuery(search: AuditSearch): AuditQuery {
  return {
    actor_kind: search['loai-tac-nhan'],
    actor_id: search['tac-nhan'],
    object_type: search['loai-doi-tuong'],
    object_id: search['doi-tuong'],
    from: search.tu ? startOfDay(search.tu) : undefined,
    to: search.den ? startOfDay(addDays(search.den, 1)) : undefined,
    cursor: search.trang,
  }
}

/** Có bộ lọc nào không (trang không tính là bộ lọc). */
export function hasFilters(search: AuditSearch): boolean {
  return Boolean(search['loai-tac-nhan'] || search['loai-doi-tuong'] || search.tu || search.den)
}

/** Search sau khi đổi bộ lọc: luôn bỏ cursor (về trang mới nhất của bộ lọc mới). */
export function withFilters(search: AuditSearch, patch: Partial<AuditSearch>): AuditSearch {
  return { ...search, ...patch, trang: undefined }
}

export const NO_ACTOR_FILTER = {
  'loai-tac-nhan': undefined,
  'tac-nhan': undefined,
  'ten-tac-nhan': undefined,
} as const satisfies Partial<AuditSearch>

export const NO_OBJECT_FILTER = {
  'loai-doi-tuong': undefined,
  'doi-tuong': undefined,
  'ma-doi-tuong': undefined,
} as const satisfies Partial<AuditSearch>

export const NO_TIME_FILTER = { tu: undefined, den: undefined } as const satisfies Partial<AuditSearch>

/** Ngày hôm nay (YYYY-MM-DD) theo giờ Việt Nam, dù trình duyệt ở múi nào. Mặc định tính theo giờ
 *  máy chủ đã hiệu chỉnh (src/lib/server-clock.ts), không theo đồng hồ máy khách: dùng cho "Hôm
 *  nay", "7 ngày qua", "30 ngày qua" (`presetRange`) và nhãn chip "Thời gian". */
export function todayInVietnam(now: Date = new Date(serverNow())): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: APP_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now)
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? ''
  return `${part('year')}-${part('month')}-${part('day')}`
}

export type DatePreset = 'today' | 'last7' | 'last30'

export const DATE_PRESETS: readonly DatePreset[] = ['today', 'last7', 'last30']

const PRESET_DAYS: Record<DatePreset, number> = { today: 1, last7: 7, last30: 30 }

/** Khoảng ngày của mốc có sẵn, tính đến hết hôm nay (giờ Việt Nam): "7 ngày qua" là hôm nay
 *  và 6 ngày trước đó. */
export function presetRange(preset: DatePreset, today: string = todayInVietnam()): { tu: string; den: string } {
  return { tu: addDays(today, 1 - PRESET_DAYS[preset]), den: today }
}

/** Ngày lịch YYYY-MM-DD có thật (bỏ 2026-02-30, năm dưới 1000). Năm tối đa 9998 để `den`
 *  cộng một ngày vẫn là ngày 4 chữ số năm (máy chủ không đọc được `+010000-01-01`). */
export function isCalendarDate(value: string): boolean {
  const match = DATE_PATTERN.exec(value)
  if (!match) return false
  const [year, month, day] = match.slice(1).map(Number)
  if (year < 1000 || year > 9998) return false
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
}

function startOfDay(date: string): string {
  return `${date}T00:00:00${VIETNAM_OFFSET}`
}

function addDays(date: string, days: number): string {
  const [year, month, day] = date.split('-').map(Number)
  const next = new Date(Date.UTC(year, month - 1, day + days))
  return next.toISOString().slice(0, 10)
}

function asActorKind(value: unknown): ActorKind | undefined {
  return ACTOR_KINDS.find((kind) => kind === value)
}

function asPositiveInt(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? value : undefined
  if (typeof value === 'string' && POSITIVE_INT_PATTERN.test(value)) {
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : undefined
  }
  return undefined
}

function asObjectType(value: unknown): string | undefined {
  return typeof value === 'string' && OBJECT_TYPE_PATTERN.test(value) ? value : undefined
}

function asCalendarDate(value: unknown): string | undefined {
  return typeof value === 'string' && isCalendarDate(value) ? value : undefined
}

/** Chuỗi không rỗng. Router đọc giá trị dạng JSON (`?ten-tac-nhan=123` thành số 123), nên số
 *  và boolean được đổi lại thành chuỗi. */
function asText(value: unknown, maxLength: number): string | undefined {
  const text = typeof value === 'number' || typeof value === 'boolean' ? String(value) : value
  if (typeof text !== 'string' || !text.trim() || text.length > maxLength) return undefined
  return text
}
