// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/queue-actions.test.ts, tsconfig.node.json không
// có alias `@/`) import file này.
import type { EquipmentOut, SlotSchema, WorkOrderQueueItemOut } from '../../client/types.gen.ts'

// Luật thuần của các nút điều chỉnh lệnh trên D5 · Hàng đợi (/hang-doi; FR-12c, UX-DR30, UX-DR34; story 4.8
// phần B): nút nào khóa, lựa chọn RTG của "Chuyển RTG", câu xác nhận "Hủy lệnh", lý do nút lưu chưa bấm
// được, câu toast sau khi lưu, và cách xử lý từng lỗi của POST …/resume, …/retarget, …/reassign, …/cancel. Kết luận
// cuối (ô đạt hay không, lệnh còn chuyển được không) là việc của máy chủ.

/** Quyền mở cột "Thao tác" (Điều độ/Quản trị; Quản lý không có). */
export const RETARGET_WORK_ORDER = 'retarget_work_order'
export const REASSIGN_WORK_ORDER = 'reassign_work_order'
export const RESUME_WORK_ORDER = 'resume_work_order'
export const CANCEL_WORK_ORDER = 'cancel_work_order'

/** Các thao tác trên một hàng, theo thứ tự nút. "Tiếp tục lệnh" chỉ có ở lệnh tạm dừng vì sự cố "Khác"
 *  (`actionApplies`, retro Epic 6 B4). */
export type QueueActionKind = 'resume' | 'retarget' | 'reassign' | 'cancel'

export const QUEUE_ACTIONS: readonly QueueActionKind[] = ['resume', 'retarget', 'reassign', 'cancel']

/** Quyền của từng thao tác. */
export const ACTION_PERMISSIONS: Record<QueueActionKind, string> = {
  resume: RESUME_WORK_ORDER,
  retarget: RETARGET_WORK_ORDER,
  reassign: REASSIGN_WORK_ORDER,
  cancel: CANCEL_WORK_ORDER,
}

type Row = Pick<WorkOrderQueueItemOut, 'id' | 'code' | 'status' | 'rtg_code' | 'source' | 'target' | 'container'>

/** Nút có mặt ở hàng này không: "Tiếp tục lệnh" chỉ khi máy chủ báo lệnh tiếp tục được (`resumable`); ba
 *  nút kia luôn có. */
export function actionApplies(kind: QueueActionKind, row: Pick<WorkOrderQueueItemOut, 'resumable'>): boolean {
  return kind !== 'resume' || row.resumable
}

/** Vì sao một nút của hàng bị khóa (`aria-disabled` kèm câu); dùng được thì null. "Chuyển RTG" khóa theo
 *  trường `reassign` của máy chủ (không suy từ trạng thái lệnh); các nút kia luôn dùng được. */
export type ActionLock = 'started' | null

export function actionLock(kind: QueueActionKind, row: Pick<WorkOrderQueueItemOut, 'reassign'>): ActionLock {
  return kind === 'reassign' && row.reassign === 'LOCKED' ? 'started' : null
}

/** Chuyển RTG thì lệnh phải bắt đầu lại ở RTG mới (lệnh đã bắt đầu): khối nhắc hỏi lái RTG cũ. */
export function reassignRestarts(row: Pick<WorkOrderQueueItemOut, 'reassign'>): boolean {
  return row.reassign === 'RESTART'
}

/** id của nút mở khối (trả focus về đây khi khối đóng) và của khối (`aria-controls`). */
export function openerId(orderId: number, kind: QueueActionKind): string {
  return `hang-doi-${orderId}-${kind}`
}

export function panelId(orderId: number): string {
  return `hang-doi-${orderId}-khoi`
}

/** Khối đang mở dưới một hàng (mỗi lúc một khối). */
export interface OpenAction {
  orderId: number
  code: string
  kind: QueueActionKind
}

/** Bấm một nút: nút đang mở khối của chính nó thì đóng (null); không thì mở khối của nút đó (khối khác
 *  đang mở, kể cả ở hàng khác, thì thay). */
export function toggleAction(open: OpenAction | null, row: Pick<Row, 'id' | 'code'>, kind: QueueActionKind): OpenAction | null {
  if (open && open.orderId === row.id && open.kind === kind) return null
  return { orderId: row.id, code: row.code, kind }
}

/** Khối đang mở mà nút của nó không còn ở hàng: lệnh còn trong danh sách mới nhất nhưng thao tác không áp dụng
 *  nữa (người khác vừa bấm "Tiếp tục lệnh"). */
export function actionWithdrawn(
  open: OpenAction | null,
  latest: readonly Pick<WorkOrderQueueItemOut, 'id' | 'resumable'>[],
): boolean {
  return open !== null && latest.some((row) => row.id === open.orderId && !actionApplies(open.kind, row))
}

/** Lệnh của khối đang mở đã rời hàng đợi: không còn trong danh sách mới nhất (bản đang chờ nếu có, không
 *  thì bản đang hiện). */
export function actionGone(open: OpenAction | null, latest: readonly { id: number }[]): boolean {
  return open !== null && !latest.some((row) => row.id === open.orderId)
}

// ---------------------------------------------------------------------------------------
// Chuyển RTG
// ---------------------------------------------------------------------------------------

export interface RtgChoice {
  /** Id thiết bị, gửi làm `rtg_id`. */
  id: number
  code: string
  /** "RTG-09 · F5, F6"; RTG chưa phụ trách block thì chỉ mã. */
  label: string
}

/** Lựa chọn của "Chuyển RTG": RTG đang hoạt động, bỏ RTG hiện tại của lệnh, giữ thứ tự máy chủ. */
export function rtgChoices(
  equipment: readonly Pick<EquipmentOut, 'id' | 'code' | 'type' | 'status' | 'blocks'>[],
  currentCode: string | null,
): RtgChoice[] {
  return equipment
    .filter((item) => item.type === 'RTG' && item.status === 'ACTIVE' && item.code !== currentCode)
    .map((item) => ({
      id: item.id,
      code: item.code,
      label: item.blocks.length > 0 ? `${item.code} · ${item.blocks.join(', ')}` : item.code,
    }))
}

// ---------------------------------------------------------------------------------------
// Hủy lệnh
// ---------------------------------------------------------------------------------------

export interface CancelWords {
  /** "Hủy lệnh {{code}}? Container {{number}} giữ nguyên ở {{slot}}." */
  withSource: (code: string, number: string, slot: string) => string
  /** "Hủy lệnh {{code}}? Container {{number}}." (không có ô nguồn). */
  withoutSource: (code: string, number: string) => string
}

/** Câu xác nhận của "Hủy lệnh": nêu lệnh, container và ô container giữ nguyên (ô nguồn); không có ô
 *  nguồn thì bỏ vế "giữ nguyên ở …". */
export function cancelQuestion(row: Pick<Row, 'code' | 'source' | 'container'>, words: CancelWords): string {
  const number = row.container.number_display
  return row.source ? words.withSource(row.code, number, row.source.code) : words.withoutSource(row.code, number)
}

// ---------------------------------------------------------------------------------------
// Nút lưu
// ---------------------------------------------------------------------------------------

/** Vì sao nút lưu của khối chưa bấm được (`aria-disabled` kèm câu): chưa chọn ô đạt / chưa chọn RTG, hay
 *  chưa có lý do (rỗng hoặc chỉ khoảng trắng). Bấm được thì null. "Tiếp tục lệnh" và "Hủy lệnh" chỉ cần lý do. `gate`: còn
 *  giao dịch cổng mở (khối "Hủy chuyến" của D4, story 6.6 phần B). */
export type SaveBlock = 'target' | 'rtg' | 'reason' | 'gate' | null

export function saveBlock(kind: QueueActionKind, choice: string | number | null, reason: string): SaveBlock {
  if (kind === 'retarget' && choice === null) return 'target'
  if (kind === 'reassign' && choice === null) return 'rtg'
  if (reason.trim() === '') return 'reason'
  return null
}

// ---------------------------------------------------------------------------------------
// Toast
// ---------------------------------------------------------------------------------------

export interface ToastWords {
  /** "Đã cho lệnh {{code}} chạy tiếp." hoặc câu lệnh còn tạm dừng. */
  resume: (code: string, stillSuspended: boolean) => string
  /** "Đã đổi ô đích {{code}} sang {{slot}}." */
  retarget: (code: string, slot: string) => string
  /** "Đã chuyển {{code}} sang {{rtg}}." */
  reassign: (code: string, rtg: string) => string
  /** "Đã hủy lệnh {{code}}." */
  cancel: (code: string) => string
}

/** Lệnh máy chủ trả sau khi lưu (phần câu toast đọc). */
export interface SavedOrder {
  code: string
  status?: WorkOrderQueueItemOut['status']
  target: Pick<SlotSchema, 'code'> | null
  rtg_code: string | null
}

/** Câu toast sau khi lưu. Ô và RTG lấy theo máy chủ trả, thiếu thì giá trị đã gửi (`sent`). */
export function actionToast(kind: QueueActionKind, order: SavedOrder, sent: string, words: ToastWords): string {
  switch (kind) {
    case 'resume':
      return words.resume(order.code, order.status === 'SUSPENDED')
    case 'retarget':
      return words.retarget(order.code, order.target?.code ?? sent)
    case 'reassign':
      return words.reassign(order.code, order.rtg_code ?? sent)
    case 'cancel':
      return words.cancel(order.code)
  }
}

// ---------------------------------------------------------------------------------------
// Dòng "Chờ lái xem" và cột RTG
// ---------------------------------------------------------------------------------------

/** Dòng dưới chip "Chờ lái xem ô mới": "Ô cũ F5-31-2-3 · Misu"; không có tên người đổi thì chỉ ô cũ. */
export function oldTargetLine(change: { from: string; by: string }, oldLabel: string): string {
  return change.by ? `${oldLabel} ${change.from} · ${change.by}` : `${oldLabel} ${change.from}`
}

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

/** Phần của ApiError (src/lib/errors.ts) mà luật dưới đây đọc. */
export interface ActionError {
  status: number | null
  code: string
  message: string
  fields: Record<string, string[]>
}

/** Cách xử lý một lỗi của POST …/resume, …/retarget, …/reassign, …/cancel (khối giữ mở, giữ lý do):
 *  - `signIn`: 401, về đăng nhập;
 *  - `retry`: mạng, 5xx; alert kèm "Thử lại" gửi lại cùng key;
 *  - `reason`: `REASON_REQUIRED` hay 422 tại `reason`: câu dưới ô lý do;
 *  - `slot`: 409 `SLOT_TAKEN`/`HC_VIOLATION`: dòng như D2, bỏ ô đã chọn, đọc lại ô;
 *  - `blocked`: 409 `ORDER_BLOCKED`: câu của máy chủ, bỏ ô đã chọn, đọc lại ô (như trang "Chọn ô mới");
 *  - `target`: 422 tại `target`: câu của máy chủ, bỏ ô đã chọn;
 *  - `stale`: 409 `STALE_VERSION`: câu của máy chủ kèm "Tải lại";
 *  - `other`: còn lại (`INVALID_TRANSITION`, 422 khác, 403, 404…): câu của máy chủ. */
export type ActionFailure = 'signIn' | 'retry' | 'reason' | 'slot' | 'blocked' | 'target' | 'stale' | 'other'

export function actionFailure(error: Pick<ActionError, 'status' | 'code' | 'fields'>): ActionFailure {
  if (error.status === 401) return 'signIn'
  if (error.code === 'NETWORK_ERROR' || (error.status !== null && error.status >= 500)) return 'retry'
  if (error.code === 'REASON_REQUIRED' || (error.status === 422 && error.fields.reason)) return 'reason'
  if (error.status === 422 && error.fields.target) return 'target'
  if (error.status === 409) {
    switch (error.code) {
      case 'SLOT_TAKEN':
      case 'HC_VIOLATION':
        return 'slot'
      case 'ORDER_BLOCKED':
        return 'blocked'
      case 'STALE_VERSION':
        return 'stale'
    }
  }
  return 'other'
}

/** Các dòng của alert cho lỗi `other`/`target`: câu theo trường (vd. 422 tại `rtg_id`) rồi câu chung, bỏ
 *  dòng trùng. */
export function errorLines(error: Pick<ActionError, 'message' | 'fields'>): string[] {
  const lines = [...Object.values(error.fields).flat(), error.message]
  return lines.filter((line, index) => line !== '' && lines.indexOf(line) === index)
}
