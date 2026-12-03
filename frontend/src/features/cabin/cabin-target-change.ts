// Đường dẫn tương đối, chỉ nhập kiểu hoặc file không dùng alias `@/`: test đơn vị
// (tests/unit/cabin-target-change.test.ts, tsconfig.node.json không có alias) import file này.
import type { CabinOrderOut, CabinOrdersOut } from '../../client/types.gen.ts'
import type { CabinLiveView } from './cabin-live.ts'
import { actionErrorView, type ActionErrorLike, type ActionErrorView } from './cabin-orders.ts'

// Luật thuần của R1 · Cabin RTG, phần "Ô đích đổi" (story 4.8 phần C; UX-DR19, AD-9): dòng "Ô đích đổi:
// {from} → {ô hiện tại} · {by}" của thẻ lệnh, khi nào vùng `aria-live="assertive"` đọc câu báo (đúng một lần
// cho mỗi cặp lệnh + `target_version` mới có `target_change`, không đọc ở lần tải đầu), ánh xạ lỗi của "Đã xem"
// (POST /api/work-orders/{id}/ack-target), và dữ liệu ngay sau khi "Đã xem" được (xóa `target_change`).
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.

// ---------------------------------------------------------------------------------------
// Dòng "Ô đích đổi"
// ---------------------------------------------------------------------------------------

export interface TargetChangeLine {
  /** Ô Lái RTG đã biết (máy chủ giữ ô này qua nhiều lần đổi liên tiếp chưa xem). */
  from: string
  /** Ô đích hiện tại; chưa có thì `dash`. */
  to: string
  /** Tên hiển thị của người đổi gần nhất. */
  by: string
}

/** Dòng "Ô đích đổi" của một lệnh; `target_change` null thì null (thẻ và dòng xem trước như trước 4.8C). */
export function targetChangeLine(
  order: Pick<CabinOrderOut, 'target' | 'target_change'>,
  dash: string,
): TargetChangeLine | null {
  const change = order.target_change
  if (change === null) return null
  return { from: change.from, to: order.target?.code ?? dash, by: change.by }
}

// ---------------------------------------------------------------------------------------
// Khi nào báo
// ---------------------------------------------------------------------------------------

/** Các cặp (lệnh, `target_version`) có `target_change` mà màn đã thấy, theo RTG đang hiện. */
export interface TargetChangeWatch {
  /** Khóa của bản chụp (`rtg_code`): đổi RTG là lần tải đầu. */
  key: string
  seen: ReadonlySet<string>
}

export type TargetChangeAlert = {
  code: string
  from: string
  to: string
}

/** Khóa của một lần đổi: lệnh + `target_version`. Ô đích đổi tiếp (`target_version` tăng) là cặp mới. */
export function targetChangeKey(order: Pick<CabinOrderOut, 'id' | 'target_version'>): string {
  return `${order.id}:${order.target_version}`
}

/** Xét các dòng đang hiện (`[current, ...next]`). Lần tải đầu (`watch` null hoặc khác RTG): ghi nhận mọi cặp
 *  đang có `target_change`, không báo gì. Sau đó: mỗi cặp mới có `target_change` báo đúng một lần. Các cặp đã
 *  thấy được giữ cả khi `target_change` về null (đã xem): một lần đọc cũ trả lại `target_change` cùng
 *  `target_version` thì không báo lại. */
export function watchTargetChanges(
  watch: TargetChangeWatch | null,
  key: string,
  rows: readonly CabinOrderOut[],
  dash: string,
): { watch: TargetChangeWatch; alerts: TargetChangeAlert[] } {
  const first = watch === null || watch.key !== key
  const seen = new Set(first ? [] : watch.seen)
  const alerts: TargetChangeAlert[] = []
  for (const row of rows) {
    const line = targetChangeLine(row, dash)
    if (line === null) continue
    const pair = targetChangeKey(row)
    if (seen.has(pair)) continue
    seen.add(pair)
    if (!first) alerts.push({ code: row.code, from: line.from, to: line.to })
  }
  // Không có cặp mới (mọi cặp mới đều được báo): giữ nguyên `watch`.
  if (!first && alerts.length === 0) return { watch, alerts }
  return { watch: { key, seen }, alerts }
}

/** Câu của vùng `assertive` cho một lần đổi: "Ô đích L-0931 đổi: F5-31-2-3 → F6-12-3-1.". */
export function targetChangeAnnouncement(alert: TargetChangeAlert): {
  key: 'cabin.targetChange.announce'
  values: TargetChangeAlert
} {
  return { key: 'cabin.targetChange.announce', values: alert }
}

// ---------------------------------------------------------------------------------------
// "Đã xem": lỗi và dữ liệu ngay sau khi được
// ---------------------------------------------------------------------------------------

/** Dòng lỗi `role="alert"` trong thẻ sau "Đã xem". 401 thì null (luồng phiên).
 *  - 409 `TARGET_CHANGED`: câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh.", đọc lại lệnh.
 *  - 403, 409 khác và mọi lỗi máy chủ đã kết luận (4xx): câu máy chủ, đọc lại lệnh.
 *  - Lỗi mạng, 5xx: câu lỗi kèm "Thử lại" (cùng Idempotency-Key), không đọc lại. */
export function ackErrorView(error: ActionErrorLike, retryable: boolean): ActionErrorView | null {
  const view = actionErrorView(error, retryable)
  if (!view) return null
  return retryable ? view : { ...view, reload: true }
}

/** Xóa `target_change` của lệnh vừa "Đã xem" trong các dòng, chỉ khi `target_version` vẫn là bản đã xem (một
 *  lần đọc mới hơn mang lần đổi khác thì giữ). Không có gì đổi thì trả lại đúng mảng cũ. */
export function clearTargetChangeRows<T extends Pick<CabinOrderOut, 'id' | 'target_version' | 'target_change'>>(
  rows: readonly T[],
  orderId: number,
  targetVersion: number,
): readonly T[] {
  let changed = false
  const next = rows.map((row) => {
    if (row.id !== orderId || row.target_version !== targetVersion || row.target_change === null) return row
    changed = true
    return { ...row, target_change: null }
  })
  return changed ? next : rows
}

/** Như `clearTargetChangeRows`, trên dữ liệu của GET /api/cabin/orders (dữ liệu của query). */
export function clearTargetChange(data: CabinOrdersOut, orderId: number, targetVersion: number): CabinOrdersOut {
  const rows = data.current ? [data.current, ...data.next] : data.next
  const cleared = clearTargetChangeRows(rows, orderId, targetVersion)
  if (cleared === rows) return data
  return data.current ? { ...data, current: cleared[0], next: cleared.slice(1) } : { ...data, next: [...cleared] }
}

/** Như `clearTargetChangeRows`, trên bản chụp đang hiện (cabin-live.ts) và danh sách đang chờ (nếu có). Chỉ đổi
 *  nội dung dòng: không phải lệnh mới, dải và chip "Mới" giữ nguyên. */
export function ackCabin(view: CabinLiveView, orderId: number, targetVersion: number): CabinLiveView {
  const { snapshot, pending } = view.queue
  const rows = clearTargetChangeRows(snapshot.rows, orderId, targetVersion)
  const pendingRows = pending ? clearTargetChangeRows(pending.rows, orderId, targetVersion) : null
  if (rows === snapshot.rows && (pending === null || pendingRows === pending.rows)) return view
  return {
    ...view,
    queue: {
      ...view.queue,
      snapshot: rows === snapshot.rows ? snapshot : { ...snapshot, rows },
      pending: pending && pendingRows !== pending.rows ? { ...pending, rows: pendingRows! } : pending,
    },
  }
}
