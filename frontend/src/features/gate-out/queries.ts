import { confirmGateOut, getGateOutStatus, holdAtGateOut, type GateOutConfirmIn } from '@/client'
import type { ActionOptions } from '@/lib/actions'
import { unwrap } from '@/lib/api'

// Khóa react-query và lời gọi API của G4 (story 5.8 phần B; API của phần A):
// - GET /api/gate/truck-visits/{code}/gate-out: dữ liệu G4 của lượt ở bước "Mã lượt" (một lần mỗi lần tra,
//   không poll): biển số lúc gate-in, điều kiện giao, lệnh lấy ra, điều chặn.
// - POST cùng đường (Idempotency-Key, qua `useAction`): xác nhận gate-out; trả kết quả ngay.
// - POST …/gate-out/hold (Idempotency-Key, qua `useAction`, không body): "Cho xe chờ" ở làn OUT.
// "Xe đang chờ" dùng khóa và lời gọi chung của G2 (src/features/gate-in/queries.ts `gateInKeys.waiting`).

export const gateOutKeys = {
  all: ['gate-out'] as const,
  /** Dữ liệu G4 của lượt tra ở bước "Mã lượt". */
  status: (code: string) => ['gate-out', 'status', code] as const,
}

/** Đọc dữ liệu G4 của một lượt; ném ApiError (404 khi không có mã, 409 khi lượt chưa gate-in). */
export function fetchGateOutStatus(code: string, signal?: AbortSignal) {
  return unwrap(getGateOutStatus({ path: { code }, signal }))
}

/** Một lần xác nhận gate-out. */
export interface ConfirmOutVars {
  code: string
  body: GateOutConfirmIn
}

/** Lời gọi xác nhận cho `useAction` (key của lần bấm và signal hết giờ đi trong `options`). */
export function confirmOutCall(vars: ConfirmOutVars, options: ActionOptions) {
  return confirmGateOut({ path: { code: vars.code }, body: vars.body, ...options })
}

/** Một lần "Cho xe chờ" ở làn OUT (mã lượt). */
export function holdOutCall(code: string, options: ActionOptions) {
  return holdAtGateOut({ path: { code }, ...options })
}
