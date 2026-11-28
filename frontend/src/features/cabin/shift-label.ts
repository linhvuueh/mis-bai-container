import type { EquipmentOut, EquipmentStatus, MeShiftOut, Shift } from '../../client/types.gen.ts'

// Luật thuần của phân công ca (story 4.1 phần B): nhãn header cabin R1, trạng thái màn R1, ca hiện
// tại theo giờ cảng (chỉ cho giá trị mặc định và `min` của ô ngày ở D11), nhãn RTG trong ô chọn và
// dòng một phân công. Không gọi API, không đọc i18n: chữ đã dịch được truyền vào.
//
// R1 không tự tính ca để quyết định trạng thái: trạng thái luôn đọc từ `me.shift` của GET /api/me
// (`cabinState`). `currentShift` chỉ dùng ở D11 để điền sẵn ngày và ca, và đặt `min` của ô ngày.

/** Nối các phần của header và của dòng phân công. */
export const PART_SEPARATOR = ' · '

/** Giờ cảng và giờ bắt đầu hai ca `[GIẢ ĐỊNH]`, bằng setting MIS_TIME_ZONE, MIS_DAY_SHIFT_START,
 *  MIS_NIGHT_SHIFT_START của backend (config/settings/base.py). GET /api/meta chưa trả các số này,
 *  nên giữ hằng số ở đây; máy chủ vẫn là nơi kết luận (ca đã qua thì 422 ở `date`). */
export const SHIFT_CONFIG = {
  timeZone: 'Asia/Ho_Chi_Minh',
  dayStart: '06:00',
  nightStart: '18:00',
} as const

export interface ShiftConfig {
  timeZone: string
  /** "HH:MM", giờ bắt đầu ca ngày. */
  dayStart: string
  /** "HH:MM", giờ bắt đầu ca đêm (sau `dayStart`). */
  nightStart: string
}

export interface ShiftSlot {
  /** Ngày bắt đầu ca, YYYY-MM-DD theo giờ cảng. */
  date: string
  shift: Shift
}

function minutesOf(time: string): number {
  const [hours, minutes] = time.split(':').map(Number)
  return hours * 60 + minutes
}

/** Ngày lịch YYYY-MM-DD cộng `days` ngày. */
export function addDays(date: string, days: number): string {
  const [year, month, day] = date.split('-').map(Number)
  const moved = new Date(Date.UTC(year, month - 1, day + days))
  return moved.toISOString().slice(0, 10)
}

/** Ca đang diễn ra lúc `now` (ms) theo giờ cảng. Ca đêm qua nửa đêm thuộc ngày bắt đầu ca: 02:00
 *  ngày 29 là ca đêm ngày 28. */
export function currentShift(now: number, config: ShiftConfig = SHIFT_CONFIG): ShiftSlot {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: config.timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date(now))
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? '00'
  const date = `${part('year')}-${part('month')}-${part('day')}`
  const minutes = Number(part('hour')) * 60 + Number(part('minute'))
  if (minutes >= minutesOf(config.nightStart)) return { date, shift: 'NIGHT' }
  if (minutes >= minutesOf(config.dayStart)) return { date, shift: 'DAY' }
  return { date: addDays(date, -1), shift: 'NIGHT' }
}

/** Header hiện trường của Lái RTG: "RTG-07 · F5–F6 · Ca ngày"; RTG chưa phụ trách block nào thì
 *  "RTG-07 · Ca ngày"; chưa được gán ca này thì tên vai trò ("Lái RTG"). */
export function cabinHeaderTitle(
  shift: Pick<MeShiftOut, 'rtg_code' | 'blocks_label' | 'shift_label'> | null,
  roleLabel: string,
): string {
  if (!shift) return roleLabel
  return [shift.rtg_code, shift.blocks_label, shift.shift_label].filter((part) => part.trim() !== '').join(PART_SEPARATOR)
}

export type CabinState =
  | { kind: 'unassigned' }
  | { kind: 'idle'; rtgCode: string }
  | { kind: 'maintenance'; rtgCode: string }

/** Trạng thái màn R1 theo `me.shift`: chưa gán, đã gán và RTG hoạt động (chưa có lệnh), RTG bảo trì. */
export function cabinState(shift: Pick<MeShiftOut, 'rtg_code' | 'rtg_status'> | null): CabinState {
  if (!shift) return { kind: 'unassigned' }
  return shift.rtg_status === 'MAINTENANCE'
    ? { kind: 'maintenance', rtgCode: shift.rtg_code }
    : { kind: 'idle', rtgCode: shift.rtg_code }
}

/** Khóa so sánh của trạng thái: đổi khóa thì vùng `aria-live` đọc một câu. */
export function cabinStateKey(state: CabinState): string {
  return state.kind === 'unassigned' ? state.kind : `${state.kind}:${state.rtgCode}`
}

/** Thiết bị cho ô chọn RTG của D11: chỉ RTG, giữ thứ tự máy chủ; RTG bảo trì vẫn có. */
export function rtgOptions(equipment: readonly EquipmentOut[]): EquipmentOut[] {
  return equipment.filter((item) => item.type === 'RTG')
}

/** Nhãn một RTG trong ô chọn: "RTG-07"; đang bảo trì thì "RTG-07 · Bảo trì". */
export function rtgOptionLabel(
  rtg: { code: string; status: EquipmentStatus },
  maintenanceLabel: string,
): string {
  return rtg.status === 'MAINTENANCE' ? `${rtg.code}${PART_SEPARATOR}${maintenanceLabel}` : rtg.code
}

/** Dòng một phân công trong khung D11: "29/11/2026 · Ca ngày · RTG-07" (ngày đã định dạng). */
export function assignmentLine(dateText: string, shiftLabel: string, rtgCode: string): string {
  return [dateText, shiftLabel, rtgCode].join(PART_SEPARATOR)
}
