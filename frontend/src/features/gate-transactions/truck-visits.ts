// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/truck-visits.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type { TransactionKind, TransactionOut } from '../../client/types.gen.ts'

// Luật hiển thị của K3 · Lượt xe (FR-08, story 3.3), hàm thuần. "Bị giữ" và lý do chỉ đọc từ
// `container_condition` của máy chủ (`containers.rules`); ở đây chỉ chọn dòng nào hiện chip đó.

/** Loại giao dịch lấy container ra khỏi bãi: "Bị giữ" cản xe lấy được hàng. */
const PICKUP_KINDS: readonly TransactionKind[] = ['IMPORT_PICKUP', 'EMPTY_PICKUP']

/** Dòng hiện `chip-blocked` "Bị giữ" kèm lý do: lấy hàng nhập hoặc lấy rỗng, chưa bị từ chối, và máy
 *  chủ báo container đang bị giữ. Hạ hàng (container chưa vào bãi) và giao dịch đã từ chối không
 *  hiện. */
export function showsHold(transaction: Pick<TransactionOut, 'kind' | 'status' | 'container_condition'>): boolean {
  return (
    PICKUP_KINDS.includes(transaction.kind) &&
    transaction.status !== 'REJECTED' &&
    transaction.container_condition.held
  )
}
