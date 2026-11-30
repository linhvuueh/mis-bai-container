// Đường dẫn tương đối: test đơn vị (tests/unit/attention.test.ts, tsconfig.node.json không có alias `@/`)
// import file này.
import type { AttentionItemOut, AttentionKind, AttentionOrderOut } from '../../client/types.gen.ts'
import { NO_RTG, queueAnnouncement, type AnnouncementWords, type PendingButton, type QueueAnnouncement } from '../work-orders/queue.ts'

// Luật thuần của cột "Cần xử lý" trên D1 (FR-15, UX-DR52, UX-DR28; story 4.7 phần C): dòng của danh
// sách (id là `order.id`), chip loại mục, dòng xem của thẻ, hành động → link, câu `aria-live` và chữ của
// nút "{n} mục mới". Luật cập nhật trực tiếp (giữ thứ tự khi đang thao tác, "Mới", danh sách chờ) dùng
// lại `receiveQueue`/`applyQueue`/`releaseQueue`/`pendingButton` của D5 (work-orders/queue.ts).
//
// Thứ tự mục, câu lý do, loại mục và hành động đều do máy chủ trả (GET /api/work-orders/attention); ở
// đây không sắp lại, không tự suy hành động.

/** Quyền "Chọn ô mới" (operation_id trong `me.permissions`): chỉ Điều độ/Quản trị. */
export const RETARGET_WORK_ORDER = 'retarget_work_order'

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
