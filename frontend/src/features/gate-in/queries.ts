import { confirmGateIn, getGateInStatus, getTruckVisit, type GateInConfirmIn } from '@/client'
import type { ActionOptions } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import type { PollRequest } from '@/lib/polled-query'

// Khóa react-query và lời gọi API của G2 (story 5.4 phần B; API của phần A):
// - GET /api/truck-visits/{code}: tra lượt theo mã ở bước "Mã lượt" (một lần mỗi lần tra, không poll).
// - POST /api/gate/truck-visits/{code}/gate-in (Idempotency-Key, qua `useAction`): xác nhận; phản hồi 200
//   đã là trạng thái gate-in (`GateInStatusOut`), dùng làm dữ liệu đầu của vòng hỏi lặp.
// - GET cùng đường: trạng thái gate-in, hỏi lặp qua `usePolledQuery` tới khi `stage` cuối.

export const gateInKeys = {
  all: ['gate-in'] as const,
  /** Lượt xe tra ở bước "Mã lượt". */
  visit: (code: string) => ['gate-in', 'visit', code] as const,
  /** Trạng thái gate-in của lượt (hỏi lặp). */
  status: (code: string) => ['gate-in', 'status', code] as const,
}

/** Tra một lượt xe; ném ApiError (404 khi không có mã). */
export function fetchTruckVisit(code: string, signal?: AbortSignal) {
  return unwrap(getTruckVisit({ path: { code }, signal }))
}

/** `queryFn` của `usePolledQuery` cho trạng thái gate-in. */
export function gateInStatusFn(code: string) {
  return (request: PollRequest) => unwrap(getGateInStatus({ path: { code }, ...request }))
}

/** Một lần xác nhận gate-in. */
export interface ConfirmVars {
  code: string
  body: GateInConfirmIn
}

/** Lời gọi xác nhận cho `useAction` (key của lần bấm và signal hết giờ đi trong `options`). */
export function confirmCall(vars: ConfirmVars, options: ActionOptions) {
  return confirmGateIn({ path: { code: vars.code }, body: vars.body, ...options })
}
