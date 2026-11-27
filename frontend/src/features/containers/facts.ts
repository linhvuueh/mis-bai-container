// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/container-facts.test.ts,
// tsconfig.node.json không có alias `@/`) import file này.
import type { AlertKind, CustomsStatus, Stage } from '../../client/types.gen.ts'

// Luật hiển thị của khối thao tác "Cập nhật cờ hải quan" và "Gỡ cảnh báo" (story 3.4 phần B; G5 và
// D7), hàm thuần. Chỉ quyết định hiện nút nào và lượt nào; "Bị giữ" và lý do luôn là dữ liệu máy chủ
// trả (không tính ở đây).

/** operation_id của API đổi cờ hải quan (`me.permissions`). */
export const SET_CUSTOMS_STATUS = 'set_customs_status'
/** operation_id của API gỡ cảnh báo (`me.permissions`). */
export const RESOLVE_CONTAINER_ALERT = 'resolve_container_alert'

/** Giai đoạn mà máy chủ còn nhận đổi cờ hải quan (lượt khác: 409 `INVALID_TRANSITION`). Phải khớp
 *  `CUSTOMS_EDITABLE_STAGES` ở backend (mis/gate/rules/facts.py). */
const CUSTOMS_STAGES: readonly Stage[] = ['EXPECTED', 'IN_YARD']

/** Lượt còn mở: chưa rời cảng, chưa hủy (rules.ts `isClosedStage` là phủ định của hàm này). */
export function isOpenStage(stage: Stage): boolean {
  return stage !== 'DEPARTED' && stage !== 'VOID'
}

/** Lượt đang mở mới nhất: lượt đầu tiên còn mở theo thứ tự máy chủ trả (mới nhất trước); không có
 *  thì null. */
export function openVisitOf<Visit extends { stage: Stage }>(visits: readonly Visit[]): Visit | null {
  return visits.find((visit) => isOpenStage(visit.stage)) ?? null
}

/** Hiện nút "Cập nhật cờ hải quan": vai trò có quyền và lượt ở `EXPECTED`/`IN_YARD`. */
export function canSetCustoms(permissions: readonly string[], stage: Stage): boolean {
  return permissions.includes(SET_CUSTOMS_STATUS) && CUSTOMS_STAGES.includes(stage)
}

/** Hiện thao tác gỡ ở các cảnh báo mở của lượt đang mở: vai trò có quyền. */
export function canResolveAlerts(permissions: readonly string[], stage: Stage): boolean {
  return permissions.includes(RESOLVE_CONTAINER_ALERT) && isOpenStage(stage)
}

/** Người dùng gỡ được loại cảnh báo này. `HC_VIOLATION` thì không: còn vi phạm thì máy chủ trả 409,
 *  hết vi phạm thì hệ thống tự gỡ (story 3.4 phần A); màn hiện gợi ý dời container thay cho nút. */
export function isUserResolvable(kind: AlertKind): boolean {
  return kind !== 'HC_VIOLATION'
}

/** Giá trị chọn sẵn khi mở khối đổi cờ: khác với cờ hiện tại. */
export function otherCustomsStatus(status: CustomsStatus): CustomsStatus {
  return status === 'CLEARED' ? 'NOT_CLEARED' : 'CLEARED'
}

/** Dải trên trang sau thao tác: `success` khi đổi cờ / gỡ cảnh báo xong, `info` khi cảnh báo đã được
 *  người khác gỡ (câu của máy chủ). `id` tăng mỗi lần để dải nhận focus lại. */
export interface FactsNotice {
  id: number
  tone: 'success' | 'info'
  text: string
}

/** Dải mới (id tăng so với dải đang hiện). */
export function nextNotice(current: FactsNotice | null, text: string, tone: FactsNotice['tone'] = 'success'): FactsNotice {
  return { id: (current?.id ?? 0) + 1, tone, text }
}

/** Câu lỗi của khối (không thuộc ô lý do): lỗi theo trường của máy chủ (trừ `reason`, hiện dưới ô lý
 *  do) nếu có, không thì câu chung của lỗi. */
export function blockMessagesOf(error: { message: string; fields: Record<string, readonly string[] | undefined> }): string[] {
  const messages = Object.entries(error.fields)
    .filter(([field]) => field !== 'reason')
    .flatMap(([, list]) => list ?? [])
  return messages.length > 0 ? messages : [error.message]
}
