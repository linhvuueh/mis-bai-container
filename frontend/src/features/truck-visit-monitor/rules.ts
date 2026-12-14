// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/truck-visit-monitor.test.ts,
// tsconfig.node.json không có alias `@/`) import file này.
import type {
  LaneAttemptStatus,
  LaneDirection,
  PhotoSource,
  TruckVisitLaneAttemptRefOut,
  TruckVisitMonitorOut,
  TruckVisitPhotoRefOut,
  TruckVisitStatus,
} from '../../client/types.gen.ts'
import { dwellText, type DwellText } from '../../lib/dwell.ts'
import { photoAltParams } from '../gate-photos/rules.ts'

// Luật thuần của D6 · Lượt xe (/luot-xe-cong; story 5.10 phần B; UX-DR57, UX-DR39): bộ lọc trạng thái
// trong URL, số dòng nạp ("Xem thêm"), chip trạng thái lượt, thời gian trong cảng của một dòng, phần dữ
// liệu cá nhân của trang chi tiết (máy chủ đã che theo vai trò, màn không tự che), nhãn ảnh, các lần thử
// ở làn, ai thấy nút "Đóng lượt xe" (retro Epic 5 A5). Không gọi API, không đọc i18n: trả khóa dịch và
// tham số, màn dịch.

// ---------------------------------------------------------------------------------------
// Bộ lọc trạng thái (`?trang-thai=`)
// ---------------------------------------------------------------------------------------

/** Giá trị search param của từng bộ lọc và trạng thái lượt máy chủ lọc (`status`). */
export const STATUS_FILTERS = {
  'dang-trong-cang': 'GATED_IN',
  'da-ra-cong': 'GATED_OUT',
  'cho-xe': 'APPROVED',
  // Retro Epic 5 A5: Điều độ tìm lượt kẹt ở "Đang xin ô" và xem lại lượt đã đóng.
  'dang-xin-o': 'GATE_IN_PENDING',
  'da-dong': 'CLOSED',
} as const satisfies Record<string, TruckVisitStatus>

export type StatusFilter = keyof typeof STATUS_FILTERS

export interface MonitorSearch {
  /** Không có là "Tất cả". */
  'trang-thai'?: StatusFilter
}

/** `validateSearch` của route /luot-xe-cong: giá trị lạ coi như "Tất cả" (bỏ khỏi URL). Khóa luôn được
 *  ghi rõ, kể cả undefined (như `validateQueueSearch`). */
export function validateMonitorSearch(search: Record<string, unknown>): MonitorSearch {
  const value = search['trang-thai']
  return { 'trang-thai': typeof value === 'string' && Object.hasOwn(STATUS_FILTERS, value) ? (value as StatusFilter) : undefined }
}

/** Trạng thái gửi lên máy chủ (`status`); "Tất cả" thì undefined. */
export function filterStatus(filter: StatusFilter | undefined): TruckVisitStatus | undefined {
  return filter === undefined ? undefined : STATUS_FILTERS[filter]
}

/** Các lựa chọn của bộ lọc theo thứ tự hiện: Tất cả · Đang trong cảng · Đã ra cổng · Chờ xe · Đang xin ô ·
 *  Đã đóng. */
export const FILTER_OPTIONS = [
  { value: undefined, key: 'truckVisitMonitor.filter.all' },
  { value: 'dang-trong-cang', key: 'truckVisitMonitor.filter.dang-trong-cang' },
  { value: 'da-ra-cong', key: 'truckVisitMonitor.filter.da-ra-cong' },
  { value: 'cho-xe', key: 'truckVisitMonitor.filter.cho-xe' },
  { value: 'dang-xin-o', key: 'truckVisitMonitor.filter.dang-xin-o' },
  { value: 'da-dong', key: 'truckVisitMonitor.filter.da-dong' },
] as const satisfies readonly { value: StatusFilter | undefined; key: string }[]

// ---------------------------------------------------------------------------------------
// Số dòng nạp ("Xem thêm")
// ---------------------------------------------------------------------------------------

/** Lần đầu nạp 50 dòng; mỗi lần "Xem thêm" nạp thêm 50. */
export const MONITOR_PAGE_SIZE = 50
/** Trần `limit` của API (MAX_LIMIT); tới trần thì chỉ còn dòng "Đang hiện n/tổng". */
export const MONITOR_MAX_LIMIT = 200

export function nextLimit(limit: number): number {
  return Math.min(limit + MONITOR_PAGE_SIZE, MONITOR_MAX_LIMIT)
}

/** Có nút "Xem thêm": còn dòng chưa hiện và chưa tới trần. */
export function canShowMore(limit: number, shown: number, count: number): boolean {
  return count > shown && limit < MONITOR_MAX_LIMIT
}

// ---------------------------------------------------------------------------------------
// Chip trạng thái
// ---------------------------------------------------------------------------------------

export interface MonitorChip {
  variant: 'pending' | 'in-progress' | 'success' | 'warning' | 'cancelled'
  key: `truckVisitMonitor.statuses.${TruckVisitStatus}` | 'truckVisitMonitor.waiting'
}

const STATUS_CHIPS: Record<TruckVisitStatus, MonitorChip> = {
  APPROVED: { variant: 'pending', key: 'truckVisitMonitor.statuses.APPROVED' },
  GATE_IN_PENDING: { variant: 'pending', key: 'truckVisitMonitor.statuses.GATE_IN_PENDING' },
  GATED_IN: { variant: 'in-progress', key: 'truckVisitMonitor.statuses.GATED_IN' },
  GATED_OUT: { variant: 'success', key: 'truckVisitMonitor.statuses.GATED_OUT' },
  CLOSED: { variant: 'cancelled', key: 'truckVisitMonitor.statuses.CLOSED' },
}

/** Chip theo trạng thái lượt: chờ xe, đang xin ô (chờ), đang trong cảng, đã ra cổng, đã đóng. */
export function statusChip(status: TruckVisitStatus): MonitorChip {
  return STATUS_CHIPS[status]
}

// ---------------------------------------------------------------------------------------
// Đóng lượt xe (retro Epic 5 A5)
// ---------------------------------------------------------------------------------------

/** operation_id của API đóng lượt (`me.permissions`): chỉ Điều độ/Quản trị. */
export const CLOSE_TRUCK_VISIT = 'close_truck_visit'

/** Lượt đã kết thúc (ra cổng hoặc bị đóng): dữ liệu không đổi nữa, màn thôi poll. */
export function isFinished(status: TruckVisitStatus): boolean {
  return status === 'GATED_OUT' || status === 'CLOSED'
}

/** Nút "Đóng lượt xe" hiện khi tài khoản có quyền và lượt chưa kết thúc. */
export function canClose(permissions: readonly string[], status: TruckVisitStatus): boolean {
  return permissions.includes(CLOSE_TRUCK_VISIT) && !isFinished(status)
}

/** Chip "Đang chờ ở làn" kèm chip trạng thái khi lượt có lần thử ở làn đang mở. */
export const WAITING_CHIP: MonitorChip = { variant: 'warning', key: 'truckVisitMonitor.waiting' }

/** Lượt đang chờ ở làn: có lần thử `OPEN` (trang chi tiết không có cờ `waiting` của dòng danh sách). */
export function hasOpenAttempt(attempts: readonly Pick<TruckVisitLaneAttemptRefOut, 'status'>[]): boolean {
  return attempts.some((attempt) => attempt.status === 'OPEN')
}

// ---------------------------------------------------------------------------------------
// Thời gian trong cảng
// ---------------------------------------------------------------------------------------

/** Thời gian trong cảng của một lượt: đã ra cổng thì giờ vào → giờ ra; đang trong cảng thì giờ vào →
 *  giờ máy chủ `now` (ms), không sớm hơn giờ vào (đồng hồ theo phút có thể còn ở phút trước lúc xe vừa
 *  vào: "0 phút"); chưa vào cổng, hay không tính được: null ("—"). */
export function dwellFor(
  visit: { status: TruckVisitStatus; gated_in_at: string | null; gated_out_at: string | null },
  now: number,
): DwellText | null {
  if (visit.status === 'GATED_OUT') return dwellText(visit.gated_in_at, visit.gated_out_at)
  if (visit.status === 'GATED_IN') {
    const start = visit.gated_in_at ? Date.parse(visit.gated_in_at) : Number.NaN
    if (!Number.isFinite(now) || !Number.isFinite(start)) return null
    return dwellText(visit.gated_in_at, new Date(Math.max(now, start)).toISOString())
  }
  return null
}

// ---------------------------------------------------------------------------------------
// Dữ liệu cá nhân (trang chi tiết)
// ---------------------------------------------------------------------------------------

export interface PhotoRow {
  id: number
  /** Tham số của `gatePhotos.alt` ("Ảnh {{n}} · {{code}} · {{time}}"): nhãn dòng và `alt` của ảnh. */
  label: { key: 'gatePhotos.alt'; values: { n: number; code: string; time: string } }
  source: { key: `truckVisitMonitor.photos.sources.${PhotoSource}` }
}

export type PersonalField<T> = { kind: 'hidden' } | { kind: 'none' } | { kind: 'value'; value: T }

export interface PersonalView {
  /** Biển số đúng như máy chủ trả (Quản lý nhận bản che); chưa nhập thì `none`. */
  plate: PersonalField<string>
  /** Kèm chú thích "Đã che theo quyền của bạn". */
  plateMasked: boolean
  driver: PersonalField<string>
  photos: PersonalField<PhotoRow[]>
}

/** Khối "Dữ liệu cá nhân": máy chủ ẩn (`personal_data_hidden`) thì tài xế và ảnh là `hidden` (màn không
 *  gọi API ảnh); chưa có dữ liệu (chưa nhập, đã dọn sau 90 ngày) thì `none` ("—"). Biển số không bao giờ
 *  bị ẩn ở đây: luôn là chuỗi máy chủ trả. */
export function personalView(
  visit: Pick<TruckVisitMonitorOut, 'code' | 'plate_no' | 'plate_masked' | 'driver_name' | 'photos' | 'personal_data_hidden'>,
): PersonalView {
  const hidden = visit.personal_data_hidden
  return {
    plate: visit.plate_no ? { kind: 'value', value: visit.plate_no } : { kind: 'none' },
    plateMasked: visit.plate_masked && Boolean(visit.plate_no),
    driver: hidden ? { kind: 'hidden' } : visit.driver_name ? { kind: 'value', value: visit.driver_name } : { kind: 'none' },
    photos: hidden
      ? { kind: 'hidden' }
      : visit.photos && visit.photos.length > 0
        ? { kind: 'value', value: photoRows(visit.code, visit.photos) }
        : { kind: 'none' },
  }
}

/** Các dòng ảnh theo `captured_at` (cũ nhất trước, như máy chủ), đánh số từ 1. */
export function photoRows(code: string, photos: readonly TruckVisitPhotoRefOut[]): PhotoRow[] {
  return [...photos]
    .sort((a, b) => compareTime(a.captured_at, b.captured_at) || a.id - b.id)
    .map((photo, index) => ({
      id: photo.id,
      label: { key: 'gatePhotos.alt', values: photoAltParams(index, code, photo.captured_at) },
      source: { key: `truckVisitMonitor.photos.sources.${photo.source}` },
    }))
}

// ---------------------------------------------------------------------------------------
// Các lần thử ở làn
// ---------------------------------------------------------------------------------------

type AttemptStatusKey =
  | 'truckVisitMonitor.attempts.statuses.OPEN'
  | 'truckVisitMonitor.attempts.statuses.RESOLVED_IN'
  | 'truckVisitMonitor.attempts.statuses.RESOLVED_OUT'
  | 'truckVisitMonitor.attempts.statuses.DISMISSED'

/** Chữ trạng thái của một lần thử: đang chờ, đã gate-in (làn IN) hay đã gate-out (làn OUT), đã bỏ. */
export function attemptStatusKey(status: LaneAttemptStatus, direction: LaneDirection): AttemptStatusKey {
  if (status === 'RESOLVED') {
    return direction === 'OUT' ? 'truckVisitMonitor.attempts.statuses.RESOLVED_OUT' : 'truckVisitMonitor.attempts.statuses.RESOLVED_IN'
  }
  return status === 'OPEN' ? 'truckVisitMonitor.attempts.statuses.OPEN' : 'truckVisitMonitor.attempts.statuses.DISMISSED'
}

/** Các lần thử, mới nhất trước (giờ mở giảm dần, rồi id giảm dần). */
export function attemptRows<T extends Pick<TruckVisitLaneAttemptRefOut, 'id' | 'created_at'>>(attempts: readonly T[]): T[] {
  return [...attempts].sort((a, b) => compareTime(b.created_at, a.created_at) || b.id - a.id)
}

/** So hai giờ ISO; có giờ không đọc được thì coi như bằng nhau (nơi gọi xếp tiếp theo id). */
function compareTime(a: string, b: string): number {
  const left = Date.parse(a)
  const right = Date.parse(b)
  if (!Number.isFinite(left) || !Number.isFinite(right)) return 0
  return left - right
}
