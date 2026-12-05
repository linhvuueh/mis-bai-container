// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/queue.test.ts, tsconfig.node.json không
// có alias `@/`) import file này.
import type { OrderKind, OrderStatus, TargetSource, WorkOrderQueueItemOut } from '../../client/types.gen.ts'

// Luật thuần của D5 · Hàng đợi (/hang-doi; FR-11, UX-DR27, UX-DR28, UX-DR56; story 4.4 phần B): đọc
// search param lọc RTG, khóa react-query, ánh xạ chip trạng thái và chip nguồn, và "bảng đang hiện" của
// luật cập nhật trực tiếp (EXPERIENCE.md "Hàng đợi và độ mới dữ liệu"):
//
// - Bảng hiện một bản chụp (`QueueView`). Mỗi lần poll về một danh sách mới (`receiveQueue`): người
//   dùng đang thao tác trong vùng bảng (focus hoặc con trỏ) và danh sách đổi thành phần hay thứ tự thì
//   danh sách mới chờ ở `pending`, thứ tự trên màn giữ nguyên (lần đầu có danh sách chờ thì đọc một câu
//   "… đang chờ."). Chỉ đổi nội dung dòng (trạng thái, dòng lý do đếm ngược cut-off…) hay chỉ đổi tổng
//   số thì áp ngay tại chỗ, kể cả khi đang thao tác: thứ tự không đổi nên không làm người dùng lạc.
// - Áp (`applyQueue`): có lệnh mới hoặc lệnh rời hàng đợi thì dòng có id chưa có ở bản đang hiện là
//   "Mới" (nhãn của lần trước mất) và tăng `announcement.seq` để vùng `aria-live` đọc đúng một câu. Áp
//   không đổi thành phần thì giữ nguyên nhãn "Mới".
// - Lần tải đầu và lần đổi lọc (khóa đổi) thay bản chụp thẳng: không có "Mới", không đọc câu nào.
//
// Thứ tự, nhãn loại, nhãn trạng thái, dòng lý do và câu sự cố đều do máy chủ trả; ở đây không sắp lại.

/** Số lệnh tối đa một lần đọc (máy chủ cho tối đa 200). */
export const QUEUE_LIMIT = 200

/** Giá trị `?rtg=` của lọc "Chưa có RTG" (cùng giá trị máy chủ nhận). */
export const NO_RTG = 'none'

/** Mã thiết bị như máy chủ nhận (mis/catalog/rules/equipment.py `CODE_PATTERN`): chữ hoa, số, `-`,
 *  2–20 ký tự. */
const RTG_CODE_PATTERN = /^[A-Z0-9-]{2,20}$/

export interface QueueSearch {
  /** Mã RTG (vd. RTG-07) hoặc `none` (lệnh chưa có RTG); không có là "Tất cả". */
  rtg?: string
}

/** `validateSearch` của route /hang-doi: mã RTG sai dạng thì bỏ (về "Tất cả"). Mã viết thường hay có
 *  khoảng trắng hai đầu được chuẩn hóa như máy chủ. Router đọc `?rtg=15` thành số nên số được đổi lại
 *  thành chuỗi. Mọi khóa đều được ghi rõ, kể cả undefined (như `validateAuditSearch`). */
export function validateQueueSearch(search: Record<string, unknown>): QueueSearch {
  return { rtg: asRtg(search.rtg) }
}

function asRtg(value: unknown): string | undefined {
  const text = typeof value === 'number' ? String(value) : value
  if (typeof text !== 'string') return undefined
  const trimmed = text.trim()
  if (trimmed.toLowerCase() === NO_RTG) return NO_RTG
  const code = trimmed.toUpperCase()
  return RTG_CODE_PATTERN.test(code) ? code : undefined
}

/** Khóa react-query của hàng đợi theo lọc. */
export const queueKeys = {
  all: ['work-orders', 'queue'] as const,
  list: (rtg: string | undefined) => ['work-orders', 'queue', rtg ?? null] as const,
}

/** Khóa so sánh của lọc: đổi khóa là đổi lọc (bản chụp thay thẳng, không có "Mới"). */
export function queueFilterKey(search: QueueSearch): string {
  return search.rtg ?? ''
}

// ---------------------------------------------------------------------------------------
// Chip
// ---------------------------------------------------------------------------------------

/** Biến thể chip trạng thái (src/components/ui/chip.tsx `ChipVariant`). Chữ của chip là
 *  `status_label` của máy chủ. DONE và CANCELLED không có trong hàng đợi; ánh xạ chỉ để đủ kiểu. */
export type QueueStatusChip = 'pending' | 'released' | 'in-progress' | 'paused' | 'success' | 'cancelled'

const STATUS_CHIPS: Record<OrderStatus, QueueStatusChip> = {
  PLANNING: 'pending',
  PENDING_APPROVAL: 'pending',
  RELEASED: 'released',
  IN_PROGRESS: 'in-progress',
  SUSPENDED: 'paused',
  DONE: 'success',
  CANCELLED: 'cancelled',
}

export function statusChip(status: OrderStatus): QueueStatusChip {
  return STATUS_CHIPS[status]
}

/** Chip nguồn ô đích: khóa dịch của nhãn và icon (màn chọn icon lucide theo `icon`). Không có nguồn
 *  (chưa có ô đích) thì null, cột hiện "—". */
export interface SourceChip {
  labelKey: `queue.source.${TargetSource}`
  icon: 'pen' | 'mip' | 'fallback'
}

const SOURCE_CHIPS: Record<TargetSource, SourceChip> = {
  MANUAL: { labelKey: 'queue.source.MANUAL', icon: 'pen' },
  SUGGESTION: { labelKey: 'queue.source.SUGGESTION', icon: 'mip' },
  FALLBACK: { labelKey: 'queue.source.FALLBACK', icon: 'fallback' },
}

export function sourceChip(source: TargetSource | null): SourceChip | null {
  return source === null ? null : SOURCE_CHIPS[source]
}

/** Cột "Từ → Đến": mã ô nguồn và ô đích, thiếu thì `dash`. `loadTarget` (D5 và thẻ cabin, story 6.5 phần
 *  B; UX-DR19): chữ đích đã dịch "Làn xe · STS" (`queue.loadTarget`) cho lệnh xếp tàu (`kind` LOAD), vốn
 *  không có ô đích trong bãi: lệnh `LOAD` chưa có `target` thì đích là chữ này thay cho `dash`. Không truyền
 *  thì `dash`. */
export function routeParts(
  item: Pick<WorkOrderQueueItemOut, 'source' | 'target'> & { kind?: OrderKind },
  dash: string,
  loadTarget?: string,
): { from: string; to: string } {
  const fallback = item.kind === 'LOAD' && loadTarget !== undefined ? loadTarget : dash
  return { from: item.source?.code ?? dash, to: item.target?.code ?? fallback }
}

// ---------------------------------------------------------------------------------------
// So sánh hai danh sách và bản chụp đang hiện
// ---------------------------------------------------------------------------------------

export interface QueueDiff {
  /** Id có ở danh sách mới mà chưa có ở danh sách đang hiện, theo thứ tự danh sách mới. */
  added: number[]
  /** Id có ở danh sách đang hiện mà không còn ở danh sách mới. */
  removed: number[]
  /** Có gì khác không: thêm, bớt, đổi thứ tự hay đổi nội dung một dòng (trạng thái, RTG, lý do…). */
  changed: boolean
}

/** So sánh danh sách đang hiện (`previous`) với danh sách vừa về (`next`). */
export function diffQueue<T extends { id: number }>(previous: readonly T[], next: readonly T[]): QueueDiff {
  const before = new Set(previous.map((row) => row.id))
  const after = new Set(next.map((row) => row.id))
  const added = next.filter((row) => !before.has(row.id)).map((row) => row.id)
  const removed = previous.filter((row) => !after.has(row.id)).map((row) => row.id)
  const changed =
    added.length > 0 ||
    removed.length > 0 ||
    previous.length !== next.length ||
    previous.some((row, index) => JSON.stringify(row) !== JSON.stringify(next[index]))
  return { added, removed, changed }
}

/** Cùng các id theo cùng thứ tự: chỉ có thể khác nội dung dòng. */
export function sameOrder<T extends { id: number }>(previous: readonly T[], next: readonly T[]): boolean {
  return previous.length === next.length && previous.every((row, index) => row.id === next[index].id)
}

/** Một danh sách của máy chủ: các dòng (đúng thứ tự), tổng số lệnh sau lọc, giờ máy chủ (ms) lúc nhận. */
export interface QueueSnapshot<T> {
  rows: readonly T[]
  count: number
  updatedAt?: number
}

/** Câu của vùng `aria-live`: lần áp có lệnh mới hoặc lệnh rời hàng đợi, hoặc (`pending`) lần đầu có danh
 *  sách đang chờ. `seq` tăng mỗi lần như vậy. */
export interface QueueAnnouncement {
  added: number
  removed: number
  pending?: boolean
  seq: number
}

export interface QueueView<T> {
  /** Khóa lọc của bản chụp (`queueFilterKey`). */
  key: string
  /** Bản chụp đang hiện (lần áp gần nhất). */
  snapshot: QueueSnapshot<T>
  /** Id các dòng "Mới" của lần áp gần nhất có lệnh mới hoặc lệnh rời hàng đợi. */
  newIds: readonly number[]
  /** Danh sách đổi thành phần hay thứ tự, đang chờ áp (người dùng đang thao tác trong vùng bảng); null
   *  là không có gì chờ. */
  pending: QueueSnapshot<T> | null
  announcement: QueueAnnouncement | null
}

/** Nhận một danh sách vừa về của khóa lọc `key`. `holding`: người dùng đang thao tác trong vùng bảng. */
export function receiveQueue<T extends { id: number }>(
  view: QueueView<T> | null,
  key: string,
  snapshot: QueueSnapshot<T>,
  holding: boolean,
): QueueView<T> {
  // Lần tải đầu, đổi lọc: thay thẳng, không "Mới", không đọc câu nào (giữ câu cũ để vùng live không
  // đổi chữ; câu "… đang chờ." của lọc cũ thì bỏ).
  if (view === null || view.key !== key) {
    const announcement = view?.announcement?.pending ? null : (view?.announcement ?? null)
    return { key, snapshot, newIds: [], pending: null, announcement }
  }
  // Đang thao tác và thành phần hay thứ tự đổi: chờ. Lần đầu có danh sách chờ thì đọc một câu.
  if (holding && !sameOrder(view.snapshot.rows, snapshot.rows)) {
    if (view.pending !== null) return { ...view, pending: snapshot }
    const diff = diffQueue(view.snapshot.rows, snapshot.rows)
    return {
      ...view,
      pending: snapshot,
      announcement: {
        added: diff.added.length,
        removed: diff.removed.length,
        pending: true,
        seq: (view.announcement?.seq ?? 0) + 1,
      },
    }
  }
  // Không thao tác, hoặc chỉ đổi nội dung dòng hay tổng số: áp ngay.
  return applyQueue(view, snapshot)
}

/** Áp một danh sách lên bản chụp đang hiện. Không có gì khác thì giữ bản chụp như cũ. Nhãn "Mới" chỉ
 *  đổi khi có lệnh mới hoặc lệnh rời hàng đợi. */
export function applyQueue<T extends { id: number }>(view: QueueView<T>, snapshot: QueueSnapshot<T>): QueueView<T> {
  const diff = diffQueue(view.snapshot.rows, snapshot.rows)
  if (!diff.changed && view.snapshot.count === snapshot.count && view.pending === null) return view
  const membership = diff.added.length > 0 || diff.removed.length > 0
  return {
    key: view.key,
    snapshot,
    newIds: membership ? diff.added : view.newIds,
    pending: null,
    announcement: membership
      ? { added: diff.added.length, removed: diff.removed.length, seq: (view.announcement?.seq ?? 0) + 1 }
      : // Câu "… đang chờ." không còn đúng sau khi áp: bỏ (không đọc gì).
        view.announcement?.pending
        ? null
        : view.announcement,
  }
}

/** Người dùng rời vùng bảng hay bấm nút cập nhật: áp danh sách đang chờ (nếu có). */
export function releaseQueue<T extends { id: number }>(view: QueueView<T>): QueueView<T> {
  return view.pending ? applyQueue(view, view.pending) : view
}

/** Nút đặt trên bảng khi có danh sách chờ: "{n} lệnh mới" khi có lệnh mới, không thì "Cập nhật bảng". */
export type PendingButton = { kind: 'new'; count: number } | { kind: 'update' }

export function pendingButton<T extends { id: number }>(view: QueueView<T> | null): PendingButton | null {
  if (!view?.pending) return null
  const added = diffQueue(view.snapshot.rows, view.pending.rows).added.length
  return added > 0 ? { kind: 'new', count: added } : { kind: 'update' }
}

export interface AnnouncementWords {
  added: (count: number) => string
  removed: (count: number) => string
  /** Danh sách chờ có lệnh mới: "2 lệnh mới đang chờ". */
  pendingNew: (count: number) => string
  /** Danh sách chờ không có lệnh mới (lệnh rời hàng đợi, đổi thứ tự): "Có thay đổi đang chờ". */
  pendingUpdate: () => string
}

/** Câu của vùng `aria-live`, ví dụ "2 lệnh mới, 1 lệnh rời hàng đợi." hay "2 lệnh mới đang chờ.". Không
 *  có gì thì chuỗi rỗng. `words` soạn từng vế từ file dịch. */
export function queueAnnouncement(
  counts: Pick<QueueAnnouncement, 'added' | 'removed' | 'pending'>,
  words: AnnouncementWords,
): string {
  if (counts.pending) return `${counts.added > 0 ? words.pendingNew(counts.added) : words.pendingUpdate()}.`
  const parts: string[] = []
  if (counts.added > 0) parts.push(words.added(counts.added))
  if (counts.removed > 0) parts.push(words.removed(counts.removed))
  return parts.length > 0 ? `${parts.join(', ')}.` : ''
}
