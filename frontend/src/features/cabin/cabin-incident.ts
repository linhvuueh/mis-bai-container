// Đường dẫn tương đối, chỉ nhập kiểu hoặc file không dùng alias `@/`: test đơn vị
// (tests/unit/cabin-incident.test.ts, tsconfig.node.json không có alias) import file này.
import type {
  CabinActionOut,
  CabinOrderOut,
  IncidentIn,
  IncidentKind,
  IncidentOut,
  OrderKind,
} from '../../client/types.gen.ts'
import { actionErrorView, type ActionErrorLike, type ActionErrorView } from './cabin-orders.ts'

// Luật thuần của R1 · Cabin RTG, phần "Báo sự cố" (story 4.7 phần B; FR-15, UX-DR51): nút "Báo sự cố" ở
// thanh đáy hiện hay không và khi nào `aria-disabled`, nút "Gửi báo sự cố" của bước hai (chữ, đang gửi,
// các dòng lý do cạnh nút), thân POST /api/work-orders/{id}/incident, ánh xạ lỗi, câu thông báo sau khi
// gửi được, và kết quả của máy chủ ở dạng kết quả "Tạm dừng" của cabin (để áp ngay như "Bắt đầu").
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.

/** Ba loại sự cố, theo thứ tự của nhóm radio `[GIẢ ĐỊNH]` (epic context). */
export const INCIDENT_KINDS: readonly IncidentKind[] = ['SLOT_TAKEN', 'WRONG_POSITION', 'OTHER']

/** Loại lệnh không có ô đích trong bãi (máy chủ: ngoài `NEEDS_TARGET`, mis/operations/rules/work_order.py). */
const NO_YARD_TARGET: ReadonlySet<OrderKind> = new Set<OrderKind>(['LOAD', 'YARD_OUT'])

/** Các loại sự cố cho một loại lệnh: "Ô đích đã có container" chỉ khi lệnh có ô đích trong bãi (máy chủ từ
 *  chối 409 với `LOAD`, `YARD_OUT`: `incident_kind_error`). */
export function incidentKinds(orderKind: OrderKind): IncidentKind[] {
  return INCIDENT_KINDS.filter((kind) => kind !== 'SLOT_TAKEN' || !NO_YARD_TARGET.has(orderKind))
}

/** Chỉ lệnh Đã phát hành hoặc Đang làm mới báo sự cố được (máy chủ cũng chỉ nhận hai trạng thái này). */
export function canReportIncident(order: Pick<CabinOrderOut, 'status'> | null): boolean {
  return order?.status === 'RELEASED' || order?.status === 'IN_PROGRESS'
}

// ---------------------------------------------------------------------------------------
// Nút "Báo sự cố" (ngoại lệ, thanh đáy)
// ---------------------------------------------------------------------------------------

/** Vì sao nút "Báo sự cố" đang `aria-disabled`: mất kết nối (kèm dòng "Mất kết nối, chưa gửi được.", dùng
 *  chung với nút chính), hoặc đang bận (`busy`: đang gửi "Bắt đầu"/"Hoàn thành" hay báo sự cố, hoặc trong 1
 *  giây khóa sau khi lệnh hiện tại hay trạng thái của nó đổi; không có dòng lý do). */
export type ReportBlock = 'offline' | 'busy'

export interface ReportButton {
  /** null là bấm được. */
  blocked: ReportBlock | null
}

/** Nút "Báo sự cố": chỉ có khi lệnh hiện tại là Đã phát hành hoặc Đang làm (lệnh Tạm dừng thì không). */
export function reportButton(
  order: Pick<CabinOrderOut, 'status'> | null,
  ui: { offline: boolean; busy: boolean },
): ReportButton | null {
  if (!canReportIncident(order)) return null
  return { blocked: ui.offline ? 'offline' : ui.busy ? 'busy' : null }
}

// ---------------------------------------------------------------------------------------
// Bước hai: nút "Gửi báo sự cố"
// ---------------------------------------------------------------------------------------

/** Lựa chọn của bước hai: loại sự cố (rỗng là chưa chọn) và ghi chú (chữ đang gõ). */
export interface IncidentForm {
  kind: IncidentKind | ''
  note: string
}

/** "Khác" bắt buộc ghi chú; hai loại còn lại thì tùy chọn. */
export function noteRequired(kind: IncidentKind | ''): boolean {
  return kind === 'OTHER'
}

/** Có ghi chú: còn chữ sau khi bỏ khoảng trắng đầu/cuối (máy chủ cũng bỏ như vậy). */
function hasNote(note: string): boolean {
  return note.trim() !== ''
}

/** Dòng lý do cạnh "Gửi báo sự cố" khi nút `aria-disabled`. */
export type SubmitNote = 'kind' | 'note' | 'offline'

export const SUBMIT_NOTE_KEYS = {
  kind: 'cabin.incident.needKind',
  note: 'cabin.incident.needNote',
  offline: 'cabin.connection.blocked',
} as const satisfies Record<SubmitNote, string>

export interface SubmitButton {
  labelKey: 'cabin.incident.submit' | 'cabin.incident.submitting'
  /** Đang chờ máy chủ: nút `pending` (giữ cỡ, `aria-busy`, chặn chạm lặp). */
  pending: boolean
  /** Các dòng lý do, theo thứ tự hiện; rỗng là bấm được. Thiếu lựa chọn trước, rồi mất kết nối (cả hai
   *  có thể cùng hiện: mất kết nối khi chưa chọn gì). */
  notes: SubmitNote[]
}

/** Nút "Gửi báo sự cố": chưa chọn loại → "Chọn loại sự cố."; "Khác" mà chưa có ghi chú → "Cần ghi chú cho
 *  sự cố Khác."; mất kết nối → "Mất kết nối, chưa gửi được.". Đang gửi thì chữ "Đang gửi…", không dòng
 *  lý do nào (yêu cầu đang bay tự xong hoặc lỗi, kể cả khi vừa mất kết nối). */
export function submitButton(form: IncidentForm, ui: { sending: boolean; offline: boolean }): SubmitButton {
  if (ui.sending) return { labelKey: 'cabin.incident.submitting', pending: true, notes: [] }
  const notes: SubmitNote[] = []
  if (form.kind === '') notes.push('kind')
  else if (noteRequired(form.kind) && !hasNote(form.note)) notes.push('note')
  if (ui.offline) notes.push('offline')
  return { labelKey: 'cabin.incident.submit', pending: false, notes }
}

/** Thân POST /api/work-orders/{id}/incident: loại, ghi chú đã bỏ khoảng trắng đầu/cuối (rỗng thì null), và
 *  giá trị bảo vệ `{target_version, rtg_id}` của lệnh đang hiện. */
export function incidentBody(
  form: { kind: IncidentKind; note: string },
  order: Pick<CabinOrderOut, 'target_version'> & { rtg_id: number },
): IncidentIn {
  const note = form.note.trim()
  return { kind: form.kind, note: note === '' ? null : note, target_version: order.target_version, rtg_id: order.rtg_id }
}

// ---------------------------------------------------------------------------------------
// Kết quả
// ---------------------------------------------------------------------------------------

/** Kết quả báo sự cố ở dạng kết quả "Tạm dừng" của cabin: `applyOutcome`/`outcomeCabin` (cabin-orders.ts,
 *  cabin-live.ts) đưa lệnh sang Tạm dừng ngay, trước lần đọc lại. Dòng sự cố chờ `issue` của máy chủ. */
export function incidentOutcome(result: IncidentOut): CabinActionOut {
  return { order: result.order, outcome: 'SUSPENDED', reason: null }
}

export interface IncidentAnnouncement {
  key: 'cabin.incident.announce'
  values: { code: string }
}

/** Câu cho vùng `aria-live` sau khi gửi được: "Đã báo sự cố L-…. Lệnh tạm dừng, chờ Điều độ chọn ô mới.". */
export function incidentAnnouncement(result: IncidentOut): IncidentAnnouncement {
  return { key: 'cabin.incident.announce', values: { code: result.order.code } }
}

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

/** Phần cần của một ApiError (src/lib/errors.ts), kèm lỗi theo trường. */
export interface IncidentErrorLike extends ActionErrorLike {
  fields: Readonly<Record<string, readonly string[]>>
}

/** Lỗi của "Gửi báo sự cố": `note` hiện dưới ô ghi chú; còn lại hiện ở dòng `role="alert"` của bước hai. */
export type IncidentErrorView = { field: 'note'; message: string } | { field: null; view: ActionErrorView }

/** Ánh xạ lỗi. 401 thì null (luồng phiên đưa về trang đăng nhập).
 *  - 422 có lỗi tại `note` (thiếu ghi chú cho "Khác", quá 500 ký tự): câu máy chủ dưới ô ghi chú.
 *  - 409 `TARGET_CHANGED`: câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh.", đọc lại lệnh ngay.
 *  - 409 `INVALID_TRANSITION`, 403: chỉ câu máy chủ, đọc lại lệnh ngay (lệnh đã đổi trạng thái hay RTG).
 *  - Lỗi khác máy chủ đã kết luận: chỉ câu máy chủ.
 *  - Lỗi mạng, 5xx (`retryable`): câu lỗi kèm "Thử lại" (cùng Idempotency-Key). */
export function incidentErrorView(error: IncidentErrorLike, retryable: boolean): IncidentErrorView | null {
  if (error.status === 401) return null
  const noteMessages = error.fields.note
  if (noteMessages && noteMessages.length > 0) return { field: 'note', message: noteMessages.join(' ') }
  const view = actionErrorView(error, retryable)
  if (!view) return null
  const stale = error.code === 'INVALID_TRANSITION' || error.status === 403
  return { field: null, view: stale ? { ...view, reload: true } : view }
}
