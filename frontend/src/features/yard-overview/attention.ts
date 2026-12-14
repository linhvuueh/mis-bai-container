// Đường dẫn tương đối: test đơn vị (tests/unit/attention.test.ts, tsconfig.node.json không có alias `@/`)
// import file này.
import type {
  AlertAttentionItemOut,
  AlertKind,
  AttentionItemOut,
  AttentionKind,
  AttentionOrderOut,
  LaneAttentionItemOut,
  PlanAttentionItemOut,
  ReplacementAttentionItemOut,
} from '../../client/types.gen.ts'
import { RESOLVE_CONTAINER_ALERT } from '../containers/facts.ts'
import { attemptKindChip, type AttemptKindChip } from '../gate-in/lane-errors.ts'
import { NO_RTG, queueAnnouncement, type AnnouncementWords, type PendingButton, type QueueAnnouncement } from '../work-orders/queue.ts'

// Luật thuần của cột "Cần xử lý" trên D1 (FR-15, UX-DR52, UX-DR28; story 4.7 phần C): dòng của danh
// sách (id là `order.id`), chip loại mục, dòng xem của thẻ, hành động → link, câu `aria-live` và chữ của
// nút "{n} mục mới". Luật cập nhật trực tiếp (giữ thứ tự khi đang thao tác, "Mới", danh sách chờ) dùng
// lại `receiveQueue`/`applyQueue`/`releaseQueue`/`pendingButton` của D5 (work-orders/queue.ts).
//
// Thứ tự mục, câu lý do, loại mục và hành động đều do máy chủ trả (GET /api/work-orders/attention); ở
// đây không sắp lại, không tự suy hành động.
//
// Story 5.5 phần B: hai nhóm sau các nhóm lệnh, từ GET /api/attention/lane-and-alerts (cũ nhất trước,
// đúng thứ tự máy chủ): "Ở làn cổng" (lần thử ở làn còn mở; chip loại như "Xe đang chờ" của G2, hành
// động "Xem lượt xe" tới chi tiết D6, story 5.10 phần B) và "Cảnh báo mở" (chip theo `kind_label`;
// "Gỡ cảnh báo" khi gỡ được và có quyền, còn lại "Mở container"). Khóa dòng có tiền tố `lane-`/`alert-` để không trùng id lệnh.
//
// Story 6.2 phần B: nhóm "Kế hoạch chờ duyệt" (`plan_items` của cùng API, chờ lâu nhất trước; Quản lý
// nhận danh sách rỗng), đúng một hành động "Xem kế hoạch" tới chi tiết D3. Khóa dòng `plan-{mã}`.
//
// Story 6.6 phần C: nhóm "Kế hoạch thay thế không có kết quả" (`replacement_items`, cũ nhất trước; Quản lý
// nhận danh sách rỗng; mock cũ thiếu trường thì coi như rỗng), hành động "Xem kế hoạch cũ" tới chi tiết D3
// của kế hoạch cũ (việc Điều độ làm tiếp nằm ở đó). Khóa dòng `replacement-{mã}`.

/** Quyền "Chọn ô mới" (operation_id trong `me.permissions`): chỉ Điều độ/Quản trị. */
export const RETARGET_WORK_ORDER = 'retarget_work_order'
/** Quyền "Bỏ" một lần thử ở làn (GATE; Điều độ/Quản trị trên thẻ "Ở làn cổng", retro Epic 5 A1). */
export const DISMISS_LANE_ATTEMPT = 'dismiss_lane_attempt'

/** Khóa bản chụp của cột (không có lọc): `receiveQueue` coi mọi lần nhận là cùng một danh sách. */
export const ATTENTION_VIEW_KEY = ''

/** Khóa react-query. `list`: cột của D1 (poll); `order`: trang "Chọn ô mới" đọc một lần (không poll,
 *  nên khác khóa: mục cache của poll mang thêm giờ nhận). Invalidate `all` làm mới cả hai. */
export const attentionKeys = {
  all: ['work-orders', 'attention'] as const,
  list: ['work-orders', 'attention', 'list'] as const,
  order: (code: string) => ['work-orders', 'attention', 'order', code] as const,
}

/** Một dòng của danh sách: mục của máy chủ kèm `id` (id lệnh; mỗi lệnh tối đa một mục). */
export type AttentionRow = AttentionItemOut & { id: number }

export function attentionRows(items: readonly AttentionItemOut[]): AttentionRow[] {
  return items.map((item) => ({ ...item, id: item.order.id }))
}

/** Chip loại mục: Tạm dừng (`chip-paused`), Bị chặn (`chip-warning`), Chưa có RTG (`chip-pending`, viền
 *  nét đứt: lệnh chờ một RTG). Chữ ở `yardOverview.attention.kinds.*`. */
export interface KindChip {
  variant: 'paused' | 'warning' | 'pending'
  labelKey: `yardOverview.attention.kinds.${AttentionKind}`
}

const KIND_CHIPS: Record<AttentionKind, KindChip> = {
  SUSPENDED: { variant: 'paused', labelKey: 'yardOverview.attention.kinds.SUSPENDED' },
  BLOCKED: { variant: 'warning', labelKey: 'yardOverview.attention.kinds.BLOCKED' },
  NO_RTG: { variant: 'pending', labelKey: 'yardOverview.attention.kinds.NO_RTG' },
}

export function kindChip(kind: AttentionKind): KindChip {
  return KIND_CHIPS[kind]
}

/** Dòng đầu của thẻ: "L-0931 · Dời container". */
export function orderTitle(order: Pick<AttentionOrderOut, 'code' | 'kind_label'>): string {
  return `${order.code} · ${order.kind_label}`
}

/** Từ → đến: mã ô nguồn và ô đích, thiếu thì `dash`. */
export function orderRoute(order: Pick<AttentionOrderOut, 'source' | 'target'>, dash: string): { from: string; to: string } {
  return { from: order.source?.code ?? dash, to: order.target?.code ?? dash }
}

/** Hành động của mục, thành link:
 *  - `choose`: "Chọn ô mới" mở /lenh/<mã>/chon-o; chỉ khi có quyền `retarget_work_order` (Quản lý không có
 *    hành động nào cho mục này);
 *  - `map`: "Mở trên sơ đồ bãi" mở mặt cắt bay D2 của ô nguồn (rỗng thì ô đích) với `o=row-tier`; cả hai
 *    rỗng thì không có link;
 *  - `queue`: "Mở hàng đợi" (/hang-doi), mục "Chưa có RTG" thì lọc `?rtg=none`. */
export type AttentionLink =
  | { kind: 'choose'; code: string }
  | { kind: 'map'; block: string; bay: string; o: string }
  | { kind: 'queue'; rtg: typeof NO_RTG | undefined }

export function attentionLink(
  item: Pick<AttentionItemOut, 'action' | 'kind'> & { order: Pick<AttentionOrderOut, 'code' | 'source' | 'target'> },
  canRetarget: boolean,
): AttentionLink | null {
  switch (item.action) {
    case 'CHOOSE_SLOT':
      return canRetarget ? { kind: 'choose', code: item.order.code } : null
    case 'OPEN_MAP': {
      const slot = item.order.source ?? item.order.target
      if (!slot) return null
      return { kind: 'map', block: slot.block_code, bay: String(slot.bay), o: `${slot.row}-${slot.tier}` }
    }
    case 'OPEN_QUEUE':
      return { kind: 'queue', rtg: item.kind === 'NO_RTG' ? NO_RTG : undefined }
  }
}

/** Hàm dịch tối thiểu (i18next `t`, hay bản giả trong test). */
export type Translate = (key: string, options?: Record<string, unknown>) => string

/** Các vế của câu `aria-live`, ví dụ "2 mục cần xử lý mới". `count` đã định dạng. */
export function attentionWords(t: Translate, format: (count: number) => string = String): AnnouncementWords {
  return {
    added: (count) => t('yardOverview.attention.announce.added', { count: format(count) }),
    removed: (count) => t('yardOverview.attention.announce.removed', { count: format(count) }),
    pendingNew: (count) => t('yardOverview.attention.announce.pendingNew', { count: format(count) }),
    pendingUpdate: () => t('yardOverview.attention.announce.pendingUpdate'),
  }
}

/** Câu của vùng `aria-live`, ví dụ "2 mục cần xử lý mới." hay "1 mục mới đang chờ."; không có gì thì
 *  chuỗi rỗng. */
export function attentionAnnouncement(
  counts: Pick<QueueAnnouncement, 'added' | 'removed' | 'pending'>,
  t: Translate,
  format?: (count: number) => string,
): string {
  return queueAnnouncement(counts, attentionWords(t, format))
}

/** Chữ của nút áp danh sách chờ: "{n} mục mới" hay "Cập nhật danh sách". */
export function pendingLabel(button: PendingButton, t: Translate, format: (count: number) => string = String): string {
  return button.kind === 'new'
    ? t('yardOverview.attention.pending.new', { count: format(button.count) })
    : t('yardOverview.attention.pending.update')
}

// --- Ở làn cổng, cảnh báo mở (story 5.5 phần B) ------------------------------------------------------

/** Khóa react-query của hai nhóm (poll riêng, cùng nút tạm dừng của cột). */
export const laneAlertKeys = {
  list: ['attention', 'lane-and-alerts'] as const,
}

/** Mục "Ở làn cổng" kèm khóa dòng `lane-{id}`. */
export type LaneAttentionRow = LaneAttentionItemOut & { key: string }

export function laneAttentionRows(items: readonly LaneAttentionItemOut[]): LaneAttentionRow[] {
  return items.map((item) => ({ ...item, key: `lane-${item.id}` }))
}

/** Mục "Cảnh báo mở" kèm khóa dòng `alert-{id}`. */
export type AlertAttentionRow = AlertAttentionItemOut & { key: string }

export function alertAttentionRows(items: readonly AlertAttentionItemOut[]): AlertAttentionRow[] {
  return items.map((item) => ({ ...item, key: `alert-${item.id}` }))
}

/** Mục "Kế hoạch chờ duyệt" kèm khóa dòng `plan-{mã}`. */
export type PlanAttentionRow = PlanAttentionItemOut & { key: string }

export function planAttentionRows(items: readonly PlanAttentionItemOut[]): PlanAttentionRow[] {
  return items.map((item) => ({ ...item, key: `plan-${item.code}` }))
}

/** Mục "Kế hoạch thay thế không có kết quả" kèm khóa dòng `replacement-{mã kế hoạch thay thế}`. */
export type ReplacementAttentionRow = ReplacementAttentionItemOut & { key: string }

export function replacementAttentionRows(items: readonly ReplacementAttentionItemOut[]): ReplacementAttentionRow[] {
  return items.map((item) => ({ ...item, key: `replacement-${item.code}` }))
}

/** Chip loại của mục "Ở làn cổng" (cùng nhãn và màu với "Xe đang chờ" của G2). */
export function laneKindChip(item: Pick<LaneAttentionItemOut, 'kind'>): AttemptKindChip {
  return attemptKindChip(item.kind)
}

/** Chip của mục "Cảnh báo mở": vi phạm ràng buộc cứng là chặn, còn lại cảnh báo (chữ là `kind_label`). */
export function alertChipVariant(kind: AlertKind): 'blocked' | 'warning' {
  return kind === 'HC_VIOLATION' ? 'blocked' : 'warning'
}

/** Hành động duy nhất của mục "Cảnh báo mở": `resolve` ("Gỡ cảnh báo", khối lý do ngay trong thẻ) khi
 *  máy chủ báo gỡ được (`resolvable`, không phải `HC_VIOLATION`) và người dùng có quyền
 *  `resolve_container_alert`; còn lại (Quản lý, `HC_VIOLATION`) `open` ("Mở container", D7). */
export function alertAction(item: Pick<AlertAttentionItemOut, 'resolvable' | 'kind'>, permissions: readonly string[]): 'resolve' | 'open' {
  return item.resolvable && item.kind !== 'HC_VIOLATION' && permissions.includes(RESOLVE_CONTAINER_ALERT) ? 'resolve' : 'open'
}

/** Thẻ "Ở làn cổng" có nút "Bỏ" khi người dùng có quyền `dismiss_lane_attempt` (Điều độ/Quản trị; Quản
 *  lý không có). Mọi loại lần thử đều bỏ được, máy chủ không kiểm thêm loại. */
export function canDismissLaneAttempt(permissions: readonly string[]): boolean {
  return permissions.includes(DISMISS_LANE_ATTEMPT)
}

/** Cột trống khi không có mục nào ở cả năm nhóm (các nhóm của lane-and-alerts chưa tải hay lỗi coi như
 *  rỗng). */
export function attentionEmpty(
  orderRows: number,
  laneRows: number,
  alertRows: number,
  planRows: number,
  replacementRows: number,
): boolean {
  return orderRows === 0 && laneRows === 0 && alertRows === 0 && planRows === 0 && replacementRows === 0
}
