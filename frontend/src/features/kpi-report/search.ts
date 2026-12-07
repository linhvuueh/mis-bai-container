// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/kpi-report.test.ts, tsconfig.node.json không
// có alias `@/`) import file này.
import type { ListReportEventsData } from '../../client/types.gen.ts'
import { BLOCK_CODES } from '../blocks/codes.ts'

// Luật URL của S2 · Báo cáo KPI (story 8.3 phần A; một chỗ duy nhất): search params ↔ query của
// GET /api/reports/kpi và GET /api/reports/events, ranh ngày theo giờ Việt Nam. Hàm thuần, không gọi API.
//
// Tham số viết kebab tiếng Việt như S3 (src/features/audit/search.ts): `tu`, `den` (ngày YYYY-MM-DD, gồm
// trọn ngày `den`), `khu` (F/H), `block` (nhiều mã), `chuyen` (id chuyến), `trang` (cursor của nhật ký).
// Thiếu ngày thì mặc định hôm nay. Giá trị sai bị bỏ khi đọc URL, màn không vỡ.

export type Zone = 'F' | 'H'

export interface KpiReportSearch {
  /** Từ ngày (YYYY-MM-DD, giờ Việt Nam), gồm cả ngày đó. Không có là hôm nay. */
  tu?: string
  /** Đến ngày (YYYY-MM-DD, giờ Việt Nam), gồm trọn ngày đó. Không có là hôm nay. */
  den?: string
  khu?: Zone
  /** Mã block (theo thứ tự F1…F12, H1…H12, không trùng). */
  block?: string[]
  /** Id chuyến tàu. */
  chuyen?: number
  /** Cursor trang của nhật ký tác nghiệp; không có là trang mới nhất. */
  trang?: string
}

/** Query chung của hai API (nhật ký thêm `cursor`). */
export type ReportQuery = Omit<NonNullable<ListReportEventsData['query']>, 'cursor' | 'limit'>

const VIETNAM_OFFSET = '+07:00'
const DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/
const POSITIVE_INT_PATTERN = /^[1-9]\d*$/
/** Cursor là chuỗi base64url của (thời điểm, id): dài hơn mức này chắc chắn là sai. */
const MAX_CURSOR_LENGTH = 200
const ZONES: readonly Zone[] = ['F', 'H']

/** `validateSearch` của route `/bao-cao/kpi`: giá trị sai thì bỏ (ngày không có thật, `den` trước `tu`,
 *  khu lạ, mã block lạ, id không phải số nguyên dương). Mọi khóa đều được ghi rõ, kể cả undefined: khóa bị
 *  bỏ đi thì router giữ lại giá trị thô của URL. */
export function validateKpiReportSearch(search: Record<string, unknown>): KpiReportSearch {
  let from = asCalendarDate(search.tu)
  let to = asCalendarDate(search.den)
  if (from && to && to < from) {
    from = undefined
    to = undefined
  }
  const blocks = asBlocks(search.block)
  return {
    tu: from,
    den: to,
    khu: ZONES.find((zone) => zone === search.khu),
    block: blocks.length > 0 ? blocks : undefined,
    chuyen: asPositiveInt(search.chuyen),
    trang: asText(search.trang, MAX_CURSOR_LENGTH),
  }
}

/** Khoảng ngày đang xem; đầu thiếu lấy hôm nay, trừ khi như thế thành khoảng ngược thì thu về một ngày
 *  (đối xứng hai chiều): chỉ có `tu` thì `tu`…hôm nay (`tu` sau hôm nay thì chỉ ngày `tu`); chỉ có `den`
 *  thì hôm nay…`den` (`den` trước hôm nay thì chỉ ngày `den`); không có gì thì hôm nay. */
export function resolveRange(search: KpiReportSearch, today: string): { tu: string; den: string } {
  const tu = search.tu ?? (search.den && search.den < today ? search.den : today)
  const den = search.den ?? (search.tu && search.tu > today ? search.tu : today)
  return { tu, den }
}

/** Query của hai API cho search đã kiểm: `start` là 00:00 ngày `tu`, `end` là 00:00 ngày sau `den` (nửa
 *  mở), cả hai theo giờ Việt Nam `+07:00`. */
export function toReportQuery(search: KpiReportSearch, today: string): ReportQuery {
  const { tu, den } = resolveRange(search, today)
  return {
    start: startOfDay(tu),
    end: startOfDay(addDays(den, 1)),
    block_codes: search.block,
    zone: search.khu,
    vessel_visit_id: search.chuyen,
  }
}

/** Có bộ lọc nào khác mặc định không (trang không tính). */
export function hasFilters(search: KpiReportSearch): boolean {
  return Boolean(search.tu || search.den || search.khu || search.block?.length || search.chuyen)
}

/** Bản vá khi đổi khu: bỏ các block đã chọn không thuộc khu mới (không còn block nào thì bỏ hẳn), để
 *  báo cáo không lặng lẽ thành rỗng vì giao của khu và block. */
export function zonePatch(search: KpiReportSearch, khu: Zone | undefined): Partial<KpiReportSearch> {
  const kept = (search.block ?? []).filter((code) => khu === undefined || code.startsWith(khu))
  return { khu, block: kept.length > 0 ? kept : undefined }
}

/** Search sau khi đổi bộ lọc: luôn bỏ cursor (về trang mới nhất của nhật ký). */
export function withFilters(search: KpiReportSearch, patch: Partial<KpiReportSearch>): KpiReportSearch {
  return { ...search, ...patch, trang: undefined }
}

// ---------------------------------------------------------------------------------------
// Mốc thời gian có sẵn.
// ---------------------------------------------------------------------------------------

export type DatePreset = 'today' | 'yesterday' | 'thisWeek' | 'last7' | 'last30'

export const DATE_PRESETS: readonly DatePreset[] = ['today', 'yesterday', 'thisWeek', 'last7', 'last30']

/** Khoảng ngày của mốc có sẵn (giờ Việt Nam): "Hôm qua" là trọn ngày hôm qua; "Tuần này" từ thứ Hai
 *  tới hôm nay; "7 ngày" là hôm nay và 6 ngày trước. */
export function presetRange(preset: DatePreset, today: string): { tu: string; den: string } {
  switch (preset) {
    case 'today':
      return { tu: today, den: today }
    case 'yesterday': {
      const day = addDays(today, -1)
      return { tu: day, den: day }
    }
    case 'thisWeek':
      return { tu: addDays(today, -daysSinceMonday(today)), den: today }
    case 'last7':
      return { tu: addDays(today, -6), den: today }
    case 'last30':
      return { tu: addDays(today, -29), den: today }
  }
}

/** Mốc có sẵn khớp đúng khoảng đang xem; không khớp mốc nào thì null ("Tự chọn"). */
export function matchingPreset(range: { tu: string; den: string }, today: string): DatePreset | null {
  return DATE_PRESETS.find((preset) => {
    const candidate = presetRange(preset, today)
    return candidate.tu === range.tu && candidate.den === range.den
  }) ?? null
}

/** Ngày lịch YYYY-MM-DD có thật, năm 1000…9998 (cộng một ngày vẫn là năm 4 chữ số). */
export function isCalendarDate(value: string): boolean {
  const match = DATE_PATTERN.exec(value)
  if (!match) return false
  const [year, month, day] = match.slice(1).map(Number)
  if (year < 1000 || year > 9998) return false
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
}

export function addDays(date: string, days: number): string {
  const [year, month, day] = date.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10)
}

function daysSinceMonday(date: string): number {
  const [year, month, day] = date.split('-').map(Number)
  // getUTCDay: 0 là Chủ nhật, 1 là thứ Hai.
  return (new Date(Date.UTC(year, month - 1, day)).getUTCDay() + 6) % 7
}

function startOfDay(date: string): string {
  return `${date}T00:00:00${VIETNAM_OFFSET}`
}

function asCalendarDate(value: unknown): string | undefined {
  return typeof value === 'string' && isCalendarDate(value) ? value : undefined
}

/** Mã block hợp lệ, không trùng, theo thứ tự F1…F12, H1…H12. Router đọc `?block=F1` thành chuỗi và
 *  `?block=["F1","H2"]` thành mảng. */
function asBlocks(value: unknown): string[] {
  const values = Array.isArray(value) ? value : [value]
  const wanted = new Set(values.filter((item): item is string => typeof item === 'string'))
  return BLOCK_CODES.filter((code) => wanted.has(code))
}

function asPositiveInt(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? value : undefined
  if (typeof value === 'string' && POSITIVE_INT_PATTERN.test(value)) {
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : undefined
  }
  return undefined
}

function asText(value: unknown, maxLength: number): string | undefined {
  const text = typeof value === 'number' || typeof value === 'boolean' ? String(value) : value
  if (typeof text !== 'string' || !text.trim() || text.length > maxLength) return undefined
  return text
}
