// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/vessel-visits.test.ts, tsconfig.node.json
// không có alias `@/`) import file này. Tách khỏi rules.ts vì rules.ts nhập `@/lib/format` (kéo theo
// i18n), test đơn vị chạy bằng node không nạp được.
import type { VesselVisitCancelImpactOut } from '../../client/types.gen.ts'
import type { SaveBlock } from '../work-orders/queue-actions.ts'

// Luật phía máy khách của "Hủy chuyến" ở D4 (story 6.6 phần B), hàm thuần. Máy chủ vẫn kết luận
// (POST /api/vessel-visits/{id}/cancel): chuyến đã hủy hay còn giao dịch cổng mở thì 409; máy khách
// chỉ ẩn nút và khóa nút gửi sớm.

/** operation_id trong `me.permissions` (ma trận quyền ở máy chủ): Điều độ/Quản trị có, Quản lý
 *  không có nên không thấy nút "Hủy chuyến". */
export const CANCEL_VESSEL_VISIT = 'cancel_vessel_visit'

/** Chuyến đã hủy (`cancelled_at` khác null): D4 hiện badge "Đã hủy", không có "Sửa" hay "Hủy chuyến". */
export function isCancelled(visit: { cancelled_at?: string | null }): boolean {
  return visit.cancelled_at !== null && visit.cancelled_at !== undefined
}

/** Hàng có nút "Hủy chuyến": người dùng có quyền và chuyến chưa hủy. */
export function canCancelVisit(visit: { cancelled_at?: string | null }, me: { permissions: readonly string[] }): boolean {
  return me.permissions.includes(CANCEL_VESSEL_VISIT) && !isCancelled(visit)
}

/** Số liệu của câu hỏi xác nhận (đã đọc từ xem trước). */
export interface CancelVisitCounts {
  code: string
  plans: number
  orders: number
  containers: number
}

/** Cách nói của từng câu (nơi gọi truyền câu đã dịch). */
export interface CancelVisitWords {
  question: (counts: CancelVisitCounts) => string
  /** Câu hỏi khi không có kế hoạch, lệnh hay container chờ vào nào bị ảnh hưởng. */
  questionEmpty: (code: string) => string
  kept: (count: number) => string
  keptContainers: (count: number) => string
  blocked: (count: number) => string
}

/** Các câu của khối "Hủy chuyến": câu hỏi một bước (số kế hoạch, số lệnh bị hủy, số container chờ
 *  vào bị hủy lượt; cả ba bằng 0 thì câu ngắn); dòng phụ khi có lệnh đang làm được giữ, khi có
 *  container chờ vào được giữ lượt (còn lệnh chưa xong); câu chặn khi còn giao dịch cổng mở. Không
 *  có thì null. */
export function cancelVisitPrompt(
  code: string,
  impact: Pick<
    VesselVisitCancelImpactOut,
    | 'plan_count'
    | 'cancel_order_count'
    | 'kept_order_count'
    | 'container_count'
    | 'kept_container_count'
    | 'open_gate_count'
  >,
  words: CancelVisitWords,
): { question: string; kept: string | null; keptContainers: string | null; blocked: string | null } {
  const nothing = impact.plan_count === 0 && impact.cancel_order_count === 0 && impact.container_count === 0
  return {
    question: nothing
      ? words.questionEmpty(code)
      : words.question({
          code,
          plans: impact.plan_count,
          orders: impact.cancel_order_count,
          containers: impact.container_count,
        }),
    kept: impact.kept_order_count > 0 ? words.kept(impact.kept_order_count) : null,
    keptContainers: impact.kept_container_count > 0 ? words.keptContainers(impact.kept_container_count) : null,
    blocked: impact.open_gate_count > 0 ? words.blocked(impact.open_gate_count) : null,
  }
}

/** Vì sao nút "Hủy chuyến" của khối chưa bấm được: còn giao dịch cổng mở (`gate`, xét trước), chưa có
 *  lý do (`reason`). Bấm được thì null. Chưa đọc xong xem trước thì nơi gọi khóa nút riêng. */
export function cancelVisitBlock(impact: Pick<VesselVisitCancelImpactOut, 'open_gate_count'>, reason: string): SaveBlock {
  if (impact.open_gate_count > 0) return 'gate'
  return reason.trim() === '' ? 'reason' : null
}
