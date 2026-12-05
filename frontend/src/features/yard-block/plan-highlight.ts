import type { VesselPlanDetailOut } from '@/client'
import { usePlanForMap } from '@/features/vessel-plans/queries'
import { isPlanHighlightable } from '@/features/vessel-plans/rules'
import { toApiError } from '@/lib/errors'

// Phần dùng chung của việc tô ô giữ chỗ của kế hoạch tàu trên D2 (`?ke-hoach=KH-…`, story 6.2 phần B):
// lớp viền tô cho bay, ô, hàng bảng bay, và trạng thái đọc kế hoạch (plan-note.tsx hiện chú thích).
// Chỉ tô khi kế hoạch chờ duyệt hay đã duyệt (`isPlanHighlightable`); trạng thái khác chỉ có dòng chú
// thích.

/** Viền tô của bay (dải bay): vòng mực ngoài, nổi trên bay bên cạnh. */
export const PLAN_BAY_CLASS = 'z-10 ring-2 ring-ink ring-offset-1 ring-offset-panel'
/** Viền tô của ô (mặt cắt): vòng mực ngoài, cách 2px. */
export const PLAN_CELL_CLASS = 'ring-2 ring-ink ring-offset-2 ring-offset-panel'
/** Viền tô của hàng bảng bay. */
export const PLAN_ROW_CLASS = 'outline-2 -outline-offset-2 outline-ink'

/** Lỗi đọc kế hoạch: không có quyền (403, Quản lý), không có kế hoạch (404), lỗi khác. */
export type PlanMapError = 'forbidden' | 'notFound' | 'other'

export interface PlanMapState {
  /** Mã kế hoạch trong URL. */
  code: string
  /** Kế hoạch đã đọc; đọc lỗi thì undefined (kể cả khi cache còn bản cũ). */
  plan: VesselPlanDetailOut | undefined
  error: PlanMapError | null
}

/** Kế hoạch của `?ke-hoach=` (đọc một lần, không poll); không có mã thì null. */
export function usePlanMapState(code: string | undefined): PlanMapState | null {
  const query = usePlanForMap(code)
  if (code === undefined) return null
  if (query.isError) return { code, plan: undefined, error: planMapError(query.error) }
  return { code, plan: query.data, error: null }
}

function planMapError(error: unknown): PlanMapError {
  const status = toApiError(error).status
  return status === 403 ? 'forbidden' : status === 404 ? 'notFound' : 'other'
}

/** Kế hoạch để tô: chỉ khi đã đọc được và đang chờ duyệt hay đã duyệt. */
export function highlightedPlan(state: PlanMapState | null): VesselPlanDetailOut | undefined {
  return state?.plan && isPlanHighlightable(state.plan.status) ? state.plan : undefined
}
