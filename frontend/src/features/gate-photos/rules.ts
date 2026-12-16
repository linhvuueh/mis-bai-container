// Đường dẫn tương đối: test đơn vị (tests/unit/gate-photos.test.ts) import file này.
import type { PhotoSource, PlateCheckStatus } from '../../client/types.gen.ts'

// Luật thuần của bước Ảnh (story 5.3 phần B): tham số chữ của ảnh thu nhỏ và nút "Chụp lại ảnh N", thêm
// và thay ảnh trong danh sách id, lọc id theo ảnh còn trên máy chủ, kiểm dung lượng trước khi gửi, kết
// quả kiểm camera. Không gọi API, không đọc i18n, không dùng alias `@/`: chữ do nơi gọi dịch.

/** Giờ hiển thị của ảnh: giờ Việt Nam (AD-27), như src/lib/format.ts. */
export const PHOTO_TIME_ZONE = 'Asia/Ho_Chi_Minh'

const clockFormatter = new Intl.DateTimeFormat('vi-VN', {
  timeZone: PHOTO_TIME_ZONE,
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

/** Giờ thay thế khi `captured_at` không đọc được (không để màn vỡ vì RangeError). */
export const UNKNOWN_CLOCK = '--:--'

/** Giờ:phút theo giờ Việt Nam của `captured_at` (UTC, ISO-8601), ví dụ "10:37"; không đọc được thì "--:--". */
export function photoClock(capturedAt: string): string {
  const date = new Date(capturedAt)
  if (Number.isNaN(date.getTime())) return UNKNOWN_CLOCK
  const parts = clockFormatter.formatToParts(date)
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? '00'
  return `${part('hour')}:${part('minute')}`
}

/** Tham số của `gatePhotos.alt` ("Ảnh {{n}} · {{code}} · {{time}}"): số thứ tự đếm từ 1, mã lượt, giờ:phút. */
export function photoAltParams(index: number, visitCode: string, capturedAt: string) {
  return { n: index + 1, code: visitCode, time: photoClock(capturedAt) }
}

/** Tham số của `gatePhotos.retake` ("Chụp lại ảnh {{n}}"), số thứ tự đếm từ 1. */
export function retakeParams(index: number) {
  return { n: index + 1 }
}

/** Ảnh vừa tải lên đứng cuối danh sách. */
export function addPhoto(ids: readonly number[], id: number): number[] {
  return [...ids, id]
}

/** Chụp lại: ảnh mới chiếm đúng vị trí của ảnh cũ; `removed` là id ảnh cũ cần xóa trên máy chủ. Vị trí
 *  không còn trong danh sách thì ảnh mới đứng cuối, không xóa gì. */
export function replacePhoto(
  ids: readonly number[],
  index: number,
  id: number,
): { ids: number[]; removed: number | null } {
  if (!Number.isInteger(index) || index < 0 || index >= ids.length) return { ids: addPhoto(ids, id), removed: null }
  const next = [...ids]
  const removed = next[index]
  next[index] = id
  return { ids: next, removed }
}

/** Ảnh `photoId` vừa tải lên xong: `replaces` là id ảnh được chụp lại (null khi thêm ảnh). Ảnh cũ còn
 *  trong danh sách thì ảnh mới chiếm vị trí của nó và `removed` là id ảnh cũ cần xóa; không còn (hoặc
 *  thêm ảnh) thì ảnh mới đứng cuối, `removed` null. */
export function applyUpload(
  ids: readonly number[],
  photoId: number,
  replaces: number | null,
): { ids: number[]; removed: number | null } {
  const index = replaces === null ? -1 : ids.indexOf(replaces)
  if (index < 0) return { ids: addPhoto(ids, photoId), removed: null }
  return replacePhoto(ids, index, photoId)
}

/** Chỉ giữ id còn trên máy chủ (ảnh nháp có thể đã bị dọn sau 24 giờ), giữ nguyên thứ tự. */
export function keepExisting(ids: readonly number[], existing: Iterable<number>): number[] {
  const known = new Set(existing)
  return ids.filter((id) => known.has(id))
}

/** File lớn hơn `gate_photo_max_bytes` (GET /api/meta) thì không gửi. */
export function isTooLarge(bytes: number, maxBytes: number): boolean {
  return bytes > maxBytes
}

export type PhotoFileProblem = 'too_large'

/** Lỗi phát hiện được ở máy khách trước khi gửi; chưa đọc được giới hạn thì để máy chủ kiểm. */
export function fileProblem(bytes: number, maxBytes: number | undefined): PhotoFileProblem | null {
  if (maxBytes !== undefined && isTooLarge(bytes, maxBytes)) return 'too_large'
  return null
}

/** Nguồn ghi trên ảnh: input chụp (`capture="environment"`) là CAMERA, input thư viện là LIBRARY. */
export function sourceFor(input: 'camera' | 'library'): PhotoSource {
  return input === 'camera' ? 'CAMERA' : 'LIBRARY'
}

/** `file`: trình duyệt không chụp được qua ô chọn file (máy tính bỏ qua `capture`, chỉ mở hộp chọn
 *  file), nên ảnh luôn lấy từ máy, nguồn LIBRARY. */
export type CameraOutcome = 'ok' | 'unavailable' | 'file'

/** Kết quả thăm dò `getUserMedia`: không có `mediaDevices`, hoặc lời gọi lỗi vì bất kỳ lý do gì
 *  (`NotAllowedError`, `NotFoundError`, …) là `unavailable`; lấy được luồng (`error` null) là `ok`. */
export function cameraOutcome(error: unknown, hasMediaDevices: boolean): CameraOutcome {
  if (!hasMediaDevices) return 'unavailable'
  return error === null ? 'ok' : 'unavailable'
}

/** Trường của body xác nhận gate-in, gate-out: lý do cho qua khi ảnh không cho thấy biển số đã nhập. */
export const PLATE_OVERRIDE_FIELD = 'plate_override_reason'

/** Trạng thái so biển số ở bước Ảnh: chưa có gì để so; đang hỏi; khớp; chưa đạt (không thấy biển, hoặc biển
 *  khác); bộ đọc không chạy; không hỏi được máy chủ. */
export type PlatePhase = 'idle' | 'checking' | 'match' | 'refused' | 'unavailable' | 'error'

export function platePhase(query: { enabled: boolean; status: PlateCheckStatus | null; failed: boolean }): PlatePhase {
  if (!query.enabled) return 'idle'
  if (query.status === 'MATCH') return 'match'
  if (query.status === 'MISMATCH' || query.status === 'NOT_FOUND') return 'refused'
  if (query.status === 'UNAVAILABLE') return 'unavailable'
  return query.failed ? 'error' : 'checking'
}

/** Lần so biển số: lượt, biển số, bộ ảnh (không theo thứ tự). Lý do cho qua gắn với khóa này. */
export function plateCheckKey(visitCode: string, plateNo: string, photoIds: readonly number[]): string {
  return [visitCode, plateNo, ...[...photoIds].sort((a, b) => a - b)].join('|')
}

/** Đường tải file của ảnh (GET /api/gate/photos/{id}/file), dùng cookie phiên cùng origin. */
export function photoFileUrl(id: number): string {
  return `/api/gate/photos/${id}/file`
}
