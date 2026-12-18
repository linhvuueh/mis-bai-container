// Đường dẫn tương đối, chỉ nhập kiểu hoặc file không dùng alias `@/`: test đơn vị
// (tests/unit/cabin-orders.test.ts, tsconfig.node.json không có alias) import file này.
import type {
  CabinActionOut,
  CabinOrderOut,
  CabinOrdersOut,
  OrderStatus,
} from '../../client/types.gen.ts'
import { UNDO_COOLDOWN_MS } from '../../lib/undo-offer.ts'
import { routeParts, statusChip, type QueueStatusChip } from '../work-orders/queue.ts'

// Luật thuần của R1 · Cabin RTG, phần lệnh (story 4.5 phần B; FR-13, FR-14, UX-DR6, UX-DR19): nút chính
// của thanh đáy, câu thông báo sau một thao tác, nội dung dòng xem trước của lệnh kế tiếp, ánh xạ lỗi
// của "Bắt đầu"/"Hoàn thành", và dữ liệu cabin ngay sau khi máy chủ trả kết quả (trước lần đọc lại).
// Story 5.6 phần B thêm dòng chuỗi đảo ("Đảo 1/2 cho L-…", "Đã đảo 2/2 · …") từ `reshuffle`/`reshuffled`.
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.
//
// Thứ tự lệnh, nhãn loại, nhãn trạng thái, dòng lý do và câu sự cố đều do máy chủ trả; ở đây không sắp.

/** Thao tác của nút chính. */
export type CabinActionKind = 'start' | 'complete'

/** Lệnh hiện tại của cabin: `current` của GET /api/cabin/orders. Có phân công nhưng `count` 0 thì
 *  null (màn hiện trạng thái "chưa có lệnh"). */
export function currentOrder(data: Pick<CabinOrdersOut, 'current' | 'count'> | undefined): CabinOrderOut | null {
  if (!data || data.count <= 0) return null
  return data.current
}

// ---------------------------------------------------------------------------------------
// Nút chính
// ---------------------------------------------------------------------------------------

/** Vì sao nút chính đang `aria-disabled`, theo thứ tự ưu tiên: lệnh tạm dừng (kèm dòng lý do cạnh nút),
 *  mất kết nối (story 4.6 phần A, kèm dòng "Mất kết nối, chưa gửi được."), ô đích đã đổi mà chưa bấm "Đã
 *  xem" (story 4.8 phần C, chỉ "Hoàn thành", kèm dòng "Bấm "Đã xem" trước khi hoàn thành."), hoặc vừa đổi
 *  trạng thái lệnh (khóa 1 giây chống chạm đúp, không có dòng lý do). */
export type PrimaryBlock = 'suspended' | 'offline' | 'target-changed' | 'cooldown'

export type PrimaryLabelKey =
  | 'cabin.action.start'
  | 'cabin.action.complete'
  | 'cabin.action.starting'
  | 'cabin.action.completing'

export interface PrimaryButton {
  action: CabinActionKind
  labelKey: PrimaryLabelKey
  /** Đang chờ máy chủ: nút `pending` (giữ cỡ, `aria-busy`, chặn chạm lặp). */
  pending: boolean
  /** null là bấm được. */
  blocked: PrimaryBlock | null
}

export interface PrimaryUi {
  /** Thao tác đang gửi; null là không gửi gì. */
  sending: CabinActionKind | null
  /** Đang trong 1 giây khóa sau khi trạng thái lệnh đổi. */
  cooling: boolean
  /** Mất kết nối (offline hoặc dữ liệu cũ, src/lib/connection.ts). Mặc định false. */
  offline?: boolean
}

const ACTION_OF: Partial<Record<OrderStatus, CabinActionKind>> = {
  RELEASED: 'start',
  SUSPENDED: 'start',
  IN_PROGRESS: 'complete',
}

const LABEL: Record<CabinActionKind, PrimaryLabelKey> = { start: 'cabin.action.start', complete: 'cabin.action.complete' }
const PENDING_LABEL: Record<CabinActionKind, PrimaryLabelKey> = {
  start: 'cabin.action.starting',
  complete: 'cabin.action.completing',
}

/** Nút chính theo trạng thái lệnh hiện tại: Đã phát hành → "Bắt đầu"; Đang làm → "Hoàn thành"; Tạm dừng
 *  → "Bắt đầu" `aria-disabled` (chờ Điều độ chọn ô mới; "Báo sự cố" ở cabin-incident.ts). Mất kết
 *  nối → `aria-disabled` (sau tạm dừng). "Hoàn thành" của lệnh còn `target_change` → `aria-disabled` (sau
 *  mất kết nối, trước khóa 1 giây; "Bắt đầu" không bị khóa vì lý do này). Đang gửi thì chữ chờ của thao tác
 *  đang gửi, kể cả khi vừa mất kết nối (yêu cầu đang bay tự xong hoặc lỗi). Không có lệnh, hoặc trạng thái
 *  khác: không có nút. */
export function primaryButton(
  order: Pick<CabinOrderOut, 'status' | 'target_change'> | null,
  ui: PrimaryUi,
): PrimaryButton | null {
  if (ui.sending !== null) {
    return { action: ui.sending, labelKey: PENDING_LABEL[ui.sending], pending: true, blocked: null }
  }
  const action = order ? ACTION_OF[order.status] : undefined
  if (!order || !action) return null
  const blocked: PrimaryBlock | null =
    order.status === 'SUSPENDED'
      ? 'suspended'
      : ui.offline
        ? 'offline'
        : action === 'complete' && order.target_change !== null
          ? 'target-changed'
          : ui.cooling
            ? 'cooldown'
            : null
  return { action, labelKey: LABEL[action], pending: false, blocked }
}

/** Kết quả có đổi trạng thái lệnh (bắt đầu được, hoàn thành): nút mới khóa 1 giây. Tạm dừng thì nút đã
 *  `aria-disabled` vì lệnh tạm dừng. */
export function startsCooldown(result: Pick<CabinActionOut, 'outcome'>): boolean {
  return result.outcome === 'STARTED' || result.outcome === 'DONE'
}

/** Thời gian khóa nút sau khi trạng thái lệnh đổi `[GIẢ ĐỊNH]` (EXPERIENCE.md "Nút hiện trường"). Một định
 *  nghĩa chung với khóa của nút "Hoàn tác" (src/lib/undo-offer.ts). */
export const COOLDOWN_MS = UNDO_COOLDOWN_MS

// ---------------------------------------------------------------------------------------
// Câu thông báo
// ---------------------------------------------------------------------------------------

export type OutcomeAnnouncement =
  | { key: 'cabin.announce.started'; values: { code: string } }
  | { key: 'cabin.announce.done'; values: { code: string } }
  | { key: 'cabin.announce.suspended'; values: { code: string; reason: string } }

/** Câu cho vùng `aria-live` sau một thao tác: "Đã bắt đầu L-…", "Đã hoàn thành L-…", "L-… tạm dừng:
 *  {lý do}". Thiếu lý do (không nên xảy ra) thì dùng `fallbackReason`. */
export function outcomeAnnouncement(result: CabinActionOut, fallbackReason = ''): OutcomeAnnouncement {
  const code = result.order.code
  switch (result.outcome) {
    case 'STARTED':
      return { key: 'cabin.announce.started', values: { code } }
    case 'DONE':
      return { key: 'cabin.announce.done', values: { code } }
    case 'SUSPENDED':
      return { key: 'cabin.announce.suspended', values: { code, reason: result.reason?.message ?? fallbackReason } }
  }
}

// ---------------------------------------------------------------------------------------
// Dữ liệu ngay sau kết quả
// ---------------------------------------------------------------------------------------

/** Nhãn trạng thái mà kết quả có thể đưa lệnh vào (WorkOrderOut của kết quả không có nhãn). */
export type OutcomeStatusLabels = Record<'IN_PROGRESS' | 'SUSPENDED', string>

/** Dữ liệu cabin ngay sau khi máy chủ trả kết quả, để màn đổi ngay, trước lần đọc lại:
 *  - STARTED: lệnh thành Đang làm, `started_by_me`; ô đích, nguồn, `version` theo `order` trả về.
 *  - SUSPENDED: lệnh thành Tạm dừng; dòng sự cố là câu lý do của kết quả cho tới khi lần đọc lại trả
 *    `issue` của máy chủ (đã có `issue` thì giữ).
 *  - DONE: lệnh rời danh sách; lệnh kế tiếp đầu tiên lên làm lệnh hiện tại (máy chủ cũng chọn như vậy:
 *    không còn lệnh Đang làm thì lệnh đầu hàng đợi), `count` giảm 1.
 *  Lệnh của kết quả không còn là lệnh hiện tại (poll vừa đổi) thì giữ nguyên dữ liệu. */
export function applyOutcome(data: CabinOrdersOut, result: CabinActionOut, labels: OutcomeStatusLabels): CabinOrdersOut {
  const current = data.current
  if (!current || current.id !== result.order.id) return data
  const { order } = result
  const synced = { target: order.target, target_source: order.target_source, version: order.version }
  switch (result.outcome) {
    case 'STARTED':
      return {
        ...data,
        current: { ...current, ...synced, status: 'IN_PROGRESS', status_label: labels.IN_PROGRESS, started_by_me: true },
      }
    case 'SUSPENDED':
      return {
        ...data,
        current: {
          ...current,
          ...synced,
          status: 'SUSPENDED',
          status_label: labels.SUSPENDED,
          issue: current.issue ?? result.reason?.message ?? null,
        },
      }
    case 'DONE': {
      const [next, ...rest] = data.next
      return { ...data, current: next ?? null, next: rest, count: Math.max(0, data.count - 1) }
    }
  }
}

// ---------------------------------------------------------------------------------------
// Dòng xem trước của lệnh kế tiếp
// ---------------------------------------------------------------------------------------

export interface PreviewLine {
  /** "Dời container · L-0932 · TCXU 075954 3 → F5-31-2-1": các phần theo thứ tự. */
  kind: string
  code: string
  container: string
  target: string
  /** Chip trạng thái khi khác Đã phát hành (Tạm dừng, Đang làm); null là không có chip. */
  chip: { variant: QueueStatusChip; label: string } | null
}

/** Chữ đã dịch tùy chọn của dòng xem trước (`previewLine`). */
export interface PreviewLabels {
  /** Chữ chip của lệnh Tạm dừng (`statusLabel`); thiếu thì nhãn trạng thái của máy chủ. */
  pausedLabel?: string
  /** Story 5.6 phần B: chữ của `reshuffleLine` ("Đảo 2/2 cho L-0931"); lệnh đảo có chữ này thì nó thay
   *  nhãn loại, để Lái RTG thấy thứ tự chuỗi. Lệnh khác (hay thiếu chữ) giữ `kind_label` của máy chủ. */
  chainLabel?: string | null
  /** Story 6.5 phần B: chữ đích "Làn xe · STS" của lệnh xếp tàu chưa có ô đích, như thẻ (`routeParts`). */
  loadTarget?: string
}

/** Nội dung một dòng xem trước. Chưa có ô đích thì `dash` (lệnh xếp tàu: `loadTarget` nếu có). */
export function previewLine(
  order: CabinOrderOut,
  dash: string,
  { pausedLabel, chainLabel, loadTarget }: PreviewLabels = {},
): PreviewLine {
  return {
    kind: order.reshuffle && chainLabel ? chainLabel : order.kind_label,
    code: order.code,
    container: order.container.number_display,
    target: routeParts(order, dash, loadTarget).to,
    chip:
      order.status === 'RELEASED' ? null : { variant: statusChip(order.status), label: statusLabel(order, pausedLabel) },
  }
}

/** Chữ chip trạng thái trên thẻ và dòng xem trước của cabin. Lệnh Tạm dừng: chip-paused "Tạm dừng · chờ
 *  Điều độ chọn ô mới" (`pausedLabel`, story 4.7 phần B; EXPERIENCE.md UJ-3); còn lại nhãn của máy chủ. */
export function statusLabel(order: Pick<CabinOrderOut, 'status' | 'status_label'>, pausedLabel?: string): string {
  return order.status === 'SUSPENDED' && pausedLabel !== undefined ? pausedLabel : order.status_label
}

/** Phần chữ thường của dòng xem trước (trước số container), nối bằng " · ". */
export const PREVIEW_SEPARATOR = ' · '

// ---------------------------------------------------------------------------------------
// Chuỗi đảo (story 5.6 phần B; UX-DR19, DESIGN.md order-card)
// ---------------------------------------------------------------------------------------

export interface ReshuffleLine {
  key: 'cabin.card.reshuffle'
  values: { step: number; total: number; code: string }
}

export interface ReshuffledLine {
  key: 'cabin.card.reshuffled'
  values: { total: number }
}

/** Dòng "Đảo {step}/{total} cho {mã lệnh được phục vụ}" của lệnh đảo, đúng như `reshuffle` của máy chủ
 *  (client không tự tính chuỗi). Lệnh không phải lệnh đảo (`reshuffle` null) thì null. */
export function reshuffleLine(order: Pick<CabinOrderOut, 'reshuffle'>): ReshuffleLine | null {
  const chain = order.reshuffle
  if (!chain) return null
  return { key: 'cabin.card.reshuffle', values: { step: chain.step, total: chain.total, code: chain.serves_code } }
}

/** Dòng "Đã đảo {total}/{total} · container ở tier trên cùng" của lệnh được phục vụ khi cả chuỗi đảo đã
 *  xong (`reshuffled` của máy chủ). Không có thì null. */
export function reshuffledLine(order: Pick<CabinOrderOut, 'reshuffled'>): ReshuffledLine | null {
  const done = order.reshuffled
  if (!done) return null
  return { key: 'cabin.card.reshuffled', values: { total: done.total } }
}

// ---------------------------------------------------------------------------------------
// Cut-off
// ---------------------------------------------------------------------------------------

/** Cut-off còn ≤ `warningHours` giờ (kể cả đã qua) thì chip cảnh báo (DESIGN.md: "Cut-off còn ≤ 6 giờ
 *  … dùng nhóm Cảnh báo"); chưa có ngưỡng (meta chưa về) thì không cảnh báo. */
export function cutoffWarned(cutOff: string, now: number, warningHours: number | undefined): boolean {
  if (warningHours === undefined) return false
  return Date.parse(cutOff) - now <= warningHours * 3_600_000
}

/** Hàm định dạng của src/lib/format.ts (`formatShortDateTime`, `formatRemaining`), truyền vào để file này
 *  không phụ thuộc alias `@/` (format.ts đọc i18n). */
export interface CutoffFormat {
  /** "14:00 15/11". */
  time: (value: string) => string
  /** "còn 4 giờ 20 phút"; hết hạn thì null. */
  remaining: (ms: number) => string | null
}

export interface CutoffChip {
  /** Cảnh báo khi còn ≤ ngưỡng giờ hoặc đã qua; còn lại chip trung tính (chip nguồn, nền mist). */
  variant: 'warning' | 'source'
  /** Chip trung tính mang icon đồng hồ; chip cảnh báo dùng icon tam giác mặc định. */
  icon: 'clock' | null
  /** Đã qua: "Đã qua cut-off · 14:00 15/11" (không thêm chữ "Cut-off" ở đầu); còn hạn: "Cut-off còn 4 giờ 20
   *  phút · 14:00 15/11". */
  label:
    | { key: 'format.cutoff.passed'; values: { time: string } }
    | { key: 'cabin.card.cutoff'; values: { remaining: string; time: string } }
}

/** Chip cut-off trên thẻ lệnh: biến thể, icon và chữ (khóa dịch kèm giá trị). */
export function cutoffChip(cutOff: string, now: number, warningHours: number | undefined, format: CutoffFormat): CutoffChip {
  const warned = cutoffWarned(cutOff, now, warningHours)
  const time = format.time(cutOff)
  const remaining = format.remaining(Date.parse(cutOff) - now)
  return {
    variant: warned || remaining === null ? 'warning' : 'source',
    icon: warned || remaining === null ? null : 'clock',
    label:
      remaining === null
        ? { key: 'format.cutoff.passed', values: { time } }
        : { key: 'cabin.card.cutoff', values: { remaining, time } },
  }
}

// ---------------------------------------------------------------------------------------
// Lỗi của "Bắt đầu"/"Hoàn thành"
// ---------------------------------------------------------------------------------------

/** Phần cần của một ApiError (src/lib/errors.ts), để file này không phụ thuộc alias `@/`. */
export interface ActionErrorLike {
  code: string
  status: number | null
  message: string
}

export interface ActionErrorView {
  /** Câu của máy chủ (hoặc câu lỗi mạng/5xx của client). */
  message: string
  /** Câu thêm: ô đích đổi thì "Ô đích vừa đổi, đã tải lại lệnh.". */
  extraKey: 'cabin.action.targetChanged' | null
  /** Đọc lại hàng đợi lệnh ngay. */
  reload: boolean
  /** Có nút "Thử lại" (cùng Idempotency-Key). */
  retry: boolean
}

/** Dòng ghi chú lỗi cạnh nút. 401 thì null (luồng phiên đưa về trang đăng nhập).
 *  - 409 `TARGET_CHANGED`: câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh.", đọc lại lệnh.
 *  - 409 `TARGET_NOT_ACKED` (story 4.8 phần C: "Hoàn thành" khi ô đích đã đổi mà chưa "Đã xem"): câu máy
 *    chủ, đọc lại lệnh (lần đọc lại mang `target_change`, thẻ hiện "Ô đích đổi" và nút "Đã xem").
 *  - 409 `ORDER_WAITING`, `INVALID_TRANSITION`, 403 và lỗi khác máy chủ đã kết luận: chỉ câu máy chủ.
 *  - Lỗi mạng, 5xx (`retryable` của bộ gửi hành động): câu lỗi kèm "Thử lại". */
export function actionErrorView(error: ActionErrorLike, retryable: boolean): ActionErrorView | null {
  if (error.status === 401) return null
  const targetChanged = error.code === 'TARGET_CHANGED'
  return {
    message: error.message,
    extraKey: targetChanged ? 'cabin.action.targetChanged' : null,
    reload: targetChanged || error.code === 'TARGET_NOT_ACKED',
    retry: retryable,
  }
}
