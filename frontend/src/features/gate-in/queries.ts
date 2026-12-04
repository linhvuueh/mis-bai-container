import {
  confirmGateIn,
  dismissLaneAttempt,
  getGateInStatus,
  getTruckVisit,
  holdAtLane,
  listWaitingLaneAttempts,
  type GateInConfirmIn,
  type LaneHoldIn,
} from '@/client'
import type { ActionOptions } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import type { PollRequest } from '@/lib/polled-query'

// Khóa react-query và lời gọi API của G2 (story 5.4 phần B; API của phần A):
// - GET /api/truck-visits/{code}: tra lượt theo mã ở bước "Mã lượt" (một lần mỗi lần tra, không poll).
// - POST /api/gate/truck-visits/{code}/gate-in (Idempotency-Key, qua `useAction`): xác nhận; phản hồi 200
//   đã là trạng thái gate-in (`GateInStatusOut`), dùng làm dữ liệu đầu của vòng hỏi lặp.
// - GET cùng đường: trạng thái gate-in, hỏi lặp qua `usePolledQuery` tới khi `stage` cuối.
// - POST /api/gate/truck-visits/{code}/hold (story 5.5 phần B, qua `useAction`): "Cho xe chờ" khi số
//   container hay seal lệch hồ sơ.
// - GET /api/gate/lane-attempts/waiting: "Xe đang chờ" của làn trong ca, poll 3 giây (`usePolledQuery`).
//   Khóa riêng ngoài `gate-in` để "Lượt xe tiếp theo" (xóa cache `gate-in`) không làm danh sách nháy.
// - POST /api/gate/lane-attempts/{id}/dismiss (qua `useAction`): "Bỏ khỏi danh sách".

export const gateInKeys = {
  all: ['gate-in'] as const,
  /** Lượt xe tra ở bước "Mã lượt". */
  visit: (code: string) => ['gate-in', 'visit', code] as const,
  /** Trạng thái gate-in của lượt (hỏi lặp). */
  status: (code: string) => ['gate-in', 'status', code] as const,
  /** "Xe đang chờ" của mọi làn (tiền tố để invalidate sau "Cho xe chờ"). */
  waitingAll: ['gate-lane-attempts', 'waiting'] as const,
  /** "Xe đang chờ" của làn đang chọn (poll); khóa theo làn để đổi làn không hiện dòng của làn trước. */
  waiting: (lane: string) => ['gate-lane-attempts', 'waiting', lane] as const,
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

/** Một lần "Cho xe chờ". */
export interface HoldVars {
  code: string
  body: LaneHoldIn
}

export function holdCall(vars: HoldVars, options: ActionOptions) {
  return holdAtLane({ path: { code: vars.code }, body: vars.body, ...options })
}

/** `queryFn` của `usePolledQuery` cho "Xe đang chờ". */
export function waitingFn(request: PollRequest) {
  return unwrap(listWaitingLaneAttempts(request))
}

/** Một lần "Bỏ khỏi danh sách" (id lần thử). */
export function dismissCall(attemptId: number, options: ActionOptions) {
  return dismissLaneAttempt({ path: { attempt_id: attemptId }, ...options })
}
