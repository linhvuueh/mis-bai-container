// Đường dẫn tương đối, chỉ nhập kiểu (và hàm thuần của src/lib/container-number.ts): test đơn vị
// (tests/unit/correction-rules.test.ts, tsconfig.node.json không có alias `@/`) import file này.
import type { CorrectionKind, InventoryCorrectionIn, InventoryCorrectionOut } from '../../client/types.gen.ts'
import { formatContainerNumber, normalizeContainerNumber } from '../../lib/container-number.ts'
import { violationLine } from './transfer-picker-rules.ts'

// Luật thuần của khối "Sửa tồn bãi" trong panel ô của D2 (FR-15, UX-DR53, UX-DR16, UX-DR30; story 4.9 phần
// B): kiểu sửa nào được phép ở ô nào, lựa chọn nào bị khóa, nút lưu chưa bấm được vì sao, body gửi POST
// /api/inventory-corrections, câu toast sau khi lưu và cách xử lý từng lỗi. Ô mới có đạt HC không là việc
// của máy chủ (kiểm lúc lưu); client không tự tính HC.

/** Quyền sửa tồn bãi (operation_id trong `me.permissions`; Điều độ/Quản trị, Quản lý không có). */
export const CORRECT_INVENTORY = 'correct_inventory'

/** Phần của ô (SectionCell của rules.ts) mà khối sửa đọc. */
export interface CorrectionCell {
  /** Mã ô đang mở, ví dụ F5-31-2-3. */
  code: string
  state: 'empty' | 'occupied' | 'reserved'
  /** Container trong ô (ô có container); ô trống, ô giữ chỗ không dùng. */
  container: { number: string; number_display: string } | null
  /** Mã lệnh đang hoạt động của container trong ô; không có thì null. */
  activeOrderCode: string | null
  /** Mã lệnh giữ ô (ô giữ chỗ); không có thì null. */
  holderOrderCode: string | null
}

/** Kiểu sửa theo ô: ô có container thì "Dời sang ô khác" và "Gỡ khỏi bãi"; ô trống, ô giữ chỗ thì chỉ "Ghi
 *  nhận container ở ô này". Ô có container mà máy chủ không trả thông tin container: không sửa được từ
 *  panel (không biết số container), rỗng. */
export function correctionKinds(cell: Pick<CorrectionCell, 'state' | 'container'>): CorrectionKind[] {
  if (cell.state === 'occupied') return cell.container ? ['MOVE', 'REMOVE'] : []
  return ['PLACE']
}

/** Hiện nút "Sửa tồn bãi": có quyền và ô có ít nhất một kiểu sửa. */
export function canCorrect(permissions: readonly string[], cell: Pick<CorrectionCell, 'state' | 'container'>): boolean {
  return permissions.includes(CORRECT_INVENTORY) && correctionKinds(cell).length > 0
}

/** Lựa chọn bị khóa (`aria-disabled` kèm câu): "Gỡ khỏi bãi" khi container còn lệnh đang hoạt động (máy
 *  chủ cũng trả 409 `INVALID_TRANSITION`). Trả mã lệnh chặn; không khóa thì null. */
export function kindLock(kind: CorrectionKind, cell: Pick<CorrectionCell, 'activeOrderCode'>): string | null {
  return kind === 'REMOVE' ? cell.activeOrderCode : null
}

/** Dữ liệu người dùng nhập trong khối. */
export interface CorrectionInput {
  /** Mã ô mới ("Dời sang ô khác"). */
  slot: string
  /** Số container ("Ghi nhận container ở ô này"). */
  number: string
  reason: string
}

/** Vì sao nút lưu chưa bấm được (`aria-disabled` kèm câu): lựa chọn bị khóa, chưa nhập ô mới, chưa nhập số
 *  container, chưa có lý do (rỗng hoặc chỉ khoảng trắng). Bấm được thì null. */
export type CorrectionBlock = 'locked' | 'slot' | 'number' | 'reason' | null

export function correctionBlock(
  kind: CorrectionKind,
  cell: Pick<CorrectionCell, 'activeOrderCode'>,
  input: CorrectionInput,
): CorrectionBlock {
  if (kindLock(kind, cell) !== null) return 'locked'
  if (kind === 'MOVE' && input.slot.trim() === '') return 'slot'
  if (kind === 'PLACE' && input.number.trim() === '') return 'number'
  if (input.reason.trim() === '') return 'reason'
  return null
}

/** Body của POST /api/inventory-corrections. Ô đang mở là `expected_slot` (MOVE, REMOVE) hay `slot`
 *  (PLACE); trường không dùng theo kiểu gửi null. Mã ô viết hoa, số container chuẩn hóa như máy chủ. */
export function correctionBody(
  kind: CorrectionKind,
  cell: Pick<CorrectionCell, 'code' | 'container'>,
  input: CorrectionInput,
): InventoryCorrectionIn {
  const reason = input.reason.trim()
  switch (kind) {
    case 'MOVE':
      return {
        kind,
        container_number: cell.container?.number ?? '',
        slot: input.slot.trim().toUpperCase(),
        expected_slot: cell.code,
        reason,
      }
    case 'PLACE':
      return { kind, container_number: normalizeContainerNumber(input.number), slot: cell.code, expected_slot: null, reason }
    case 'REMOVE':
      return { kind, container_number: cell.container?.number ?? '', slot: null, expected_slot: cell.code, reason }
  }
}

// ---------------------------------------------------------------------------------------
// Toast
// ---------------------------------------------------------------------------------------

export interface CorrectionToastWords {
  /** "Đã sửa tồn bãi: {{number}} dời sang {{slot}}." */
  MOVE: (number: string, slot: string) => string
  /** "Đã sửa tồn bãi: {{number}} ghi nhận ở {{slot}}." */
  PLACE: (number: string, slot: string) => string
  /** "Đã sửa tồn bãi: {{number}} gỡ khỏi bãi." */
  REMOVE: (number: string) => string
  /** "Đã hủy {{codes}}, container đã ở trong bãi." */
  cancelled: (codes: string) => string
  /** "Tạm dừng {{codes}}." */
  suspended: (codes: string) => string
  /** "Chạy tiếp {{codes}}." */
  resumed: (codes: string) => string
}

/** Câu toast sau khi lưu: số container dạng hiển thị, ô theo máy chủ trả (thiếu thì ô đã gửi), rồi các
 *  lệnh vừa hủy, vừa tạm dừng và vừa chạy tiếp (có thì mới thêm). */
export function correctionToast(
  result: Pick<InventoryCorrectionOut, 'kind' | 'container_number' | 'to' | 'suspended' | 'resumed' | 'cancelled'>,
  sent: Pick<InventoryCorrectionIn, 'slot'>,
  words: CorrectionToastWords,
): string {
  const number = formatContainerNumber(result.container_number)
  const slot = result.to?.code ?? sent.slot ?? ''
  const parts = [
    result.kind === 'MOVE' ? words.MOVE(number, slot) : result.kind === 'PLACE' ? words.PLACE(number, slot) : words.REMOVE(number),
  ]
  if (result.cancelled.length > 0) parts.push(words.cancelled(result.cancelled.join(', ')))
  if (result.suspended.length > 0) parts.push(words.suspended(result.suspended.join(', ')))
  if (result.resumed.length > 0) parts.push(words.resumed(result.resumed.join(', ')))
  return parts.join(' ')
}

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

/** Phần của ApiError (src/lib/errors.ts) mà luật dưới đây đọc. */
export interface CorrectionError {
  status: number | null
  code: string
  message: string
  fields: Record<string, string[]>
  hcViolations: { code: string; message: string }[]
}

/** Trường có ô nhập riêng trong khối (lỗi 422 hiện ngay dưới ô đó). */
export type CorrectionField = 'slot' | 'container_number' | 'reason'

/** Cách xử lý một lỗi của POST /api/inventory-corrections:
 *  - `signIn`: 401, về đăng nhập;
 *  - `retry`: mạng, 5xx; alert kèm "Thử lại" gửi lại cùng key;
 *  - `fields`: 422 (kể cả `REASON_REQUIRED`): câu dưới trường có trên khối, phần còn lại trong alert;
 *  - `hc`: 409 `HC_VIOLATION`: mỗi vi phạm một dòng trong alert, khối giữ mở;
 *  - `stale`: 409 `STALE_VERSION` (container không còn ở ô đang mở): câu của máy chủ, khối đóng, D2 đọc lại;
 *  - `other`: còn lại (409 `INVALID_TRANSITION`, 403, 404…): câu của máy chủ trong alert, khối giữ mở. */
export type CorrectionFailure = 'signIn' | 'retry' | 'fields' | 'hc' | 'stale' | 'other'

export function correctionFailure(error: Pick<CorrectionError, 'status' | 'code'>): CorrectionFailure {
  if (error.status === 401) return 'signIn'
  if (error.code === 'NETWORK_ERROR' || (error.status !== null && error.status >= 500)) return 'retry'
  if (error.status === 422 || error.code === 'REASON_REQUIRED') return 'fields'
  if (error.status === 409 && error.code === 'HC_VIOLATION') return 'hc'
  if (error.status === 409 && error.code === 'STALE_VERSION') return 'stale'
  return 'other'
}

/** Trường nào có ô nhập trên khối theo kiểu sửa: lý do luôn có; ô mới chỉ ở "Dời sang ô khác"; số container
 *  chỉ ở "Ghi nhận container ở ô này". */
export function visibleFields(kind: CorrectionKind): CorrectionField[] {
  if (kind === 'MOVE') return ['slot', 'reason']
  if (kind === 'PLACE') return ['container_number', 'reason']
  return ['reason']
}

export interface SplitErrors {
  /** Câu dưới từng trường có trên khối. */
  fields: Partial<Record<CorrectionField, string>>
  /** Các dòng của alert khối (bỏ dòng trùng); rỗng là không hiện alert. */
  alert: string[]
}

/** Chia lỗi 422 theo kiểu sửa: câu của trường có ô nhập trên khối hiện dưới ô đó; câu của trường khác
 *  (vd. `slot` khi "Ghi nhận", `container_number` khi "Dời") vào alert. `REASON_REQUIRED` không kèm câu
 *  trường thì câu chung hiện dưới ô lý do. Máy chủ không kèm câu trường nào thì câu chung vào alert. */
export function splitErrors(kind: CorrectionKind, error: Pick<CorrectionError, 'code' | 'message' | 'fields'>): SplitErrors {
  const shown = visibleFields(kind)
  const fields: Partial<Record<CorrectionField, string>> = {}
  const alert: string[] = []
  for (const [name, lines] of Object.entries(error.fields)) {
    const text = lines.filter((line) => line !== '').join(' ')
    if (text === '') continue
    if ((shown as string[]).includes(name)) fields[name as CorrectionField] = text
    else alert.push(...lines.filter((line) => line !== ''))
  }
  if (error.code === 'REASON_REQUIRED' && fields.reason === undefined) fields.reason = error.message
  if (Object.keys(fields).length === 0 && alert.length === 0 && error.message !== '') alert.push(error.message)
  return { fields, alert: alert.filter((line, index) => alert.indexOf(line) === index) }
}

/** Các dòng alert của 409 `HC_VIOLATION`: mỗi vi phạm một dòng (mã và câu, câu đã có mã thì giữ nguyên); máy
 *  chủ không trả danh sách thì câu chung. */
export function hcLines(error: Pick<CorrectionError, 'message' | 'hcViolations'>): string[] {
  return error.hcViolations.length > 0 ? error.hcViolations.map(violationLine) : [error.message]
}
