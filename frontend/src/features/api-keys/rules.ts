// Luật thuần của D12 · API key (story 7.1 phần B): nhãn hệ thống, chip trạng thái, nút "Cấp key" theo
// hệ thống, kết quả cấp (có key hay phản hồi gửi lại), lời gọi cấp và thu hồi. Đường dẫn tương đối, chỉ
// nhập kiểu: test đơn vị (tests/unit/api-keys.test.ts, chạy bằng node) import file này. Lời gọi client
// sinh truyền vào từ màn (`issueCall`, `revokeCall`), vì src/client không import được bằng node.
//
// Chuỗi key không bao giờ đi qua đây vào cache hay storage: `issueOutcome` chỉ trả key cho màn giữ trong
// state của component.

import type { ApiKeyIssuedOut, ApiKeyOut, ExtScope } from '../../client/types.gen.ts'

/** Ba hệ thống của nhóm, theo thứ tự hiện ở khu "Cấp key". */
export const API_KEY_SCOPES = ['optimizer', 'ai', 'unity'] as const satisfies readonly ExtScope[]

/** Khóa i18n của tên hệ thống theo phạm vi ("Bộ tối ưu MIP", "AI dự báo", "Unity 3D"). */
export const SYSTEM_LABEL_KEYS = {
  optimizer: 'apiKeys.systems.optimizer',
  ai: 'apiKeys.systems.ai',
  unity: 'apiKeys.systems.unity',
} as const satisfies Record<ExtScope, `apiKeys.systems.${string}`>

/** Chip của trạng thái: ACTIVE là chip-success "Đang hoạt động", REVOKED là chip-cancelled "Đã thu hồi". */
export const STATUS_CHIPS = {
  ACTIVE: { variant: 'success', labelKey: 'apiKeys.status.ACTIVE' },
  REVOKED: { variant: 'cancelled', labelKey: 'apiKeys.status.REVOKED' },
} as const satisfies Record<ApiKeyOut['status'], { variant: 'success' | 'cancelled'; labelKey: `apiKeys.status.${string}` }>

/** Ô "Lần dùng cuối": "Chưa dùng" khi máy chủ trả null. */
export function lastUsedOf(key: Pick<ApiKeyOut, 'last_used_at'>): { kind: 'never' } | { kind: 'at'; at: string } {
  return key.last_used_at === null ? { kind: 'never' } : { kind: 'at', at: key.last_used_at }
}

/** Nút "Cấp key" của một hệ thống. `blocked`: hệ thống đã có key đang hoạt động (nút `aria-disabled`, kèm
 *  dòng "Thu hồi key hiện tại trước"; bấm không gọi API). */
export interface IssueSlot {
  scope: ExtScope
  blocked: boolean
  /** Key đang hoạt động của hệ thống, nếu có. */
  active: ApiKeyOut | null
}

export function issueSlots(keys: readonly ApiKeyOut[]): IssueSlot[] {
  return API_KEY_SCOPES.map((scope) => {
    const active = keys.find((key) => key.scope === scope && key.status === 'ACTIVE') ?? null
    return { scope, blocked: active !== null, active }
  })
}

/** Kết quả cấp key cho màn: `shown` có chuỗi key (banner-info, chỉ một lần); `replayed` là phản hồi gửi
 *  lại cùng Idempotency-Key (`key: null`), không hiện lại được: banner-warning hướng dẫn thu hồi rồi cấp
 *  lại. */
export type IssueOutcome =
  | { kind: 'shown'; scope: ExtScope; prefix: string; key: string }
  | { kind: 'replayed'; scope: ExtScope; prefix: string }

/** Nút "Cấp key" của một hệ thống: khóa (`aria-disabled`, bấm không gọi API) khi hệ thống đã có key đang
 *  hoạt động, hoặc khi dải key vừa cấp (chưa ẩn) đang hiện: cấp tiếp sẽ thay mất key một lần chưa sao chép.
 *  `noteKey`: dòng lý do dưới nút. */
export function issueButtonState(
  slot: IssueSlot,
  outcome: IssueOutcome | null,
): { blocked: boolean; noteKey: 'apiKeys.issueBlocked' | 'apiKeys.issueSaveFirst' | null } {
  if (slot.blocked) return { blocked: true, noteKey: 'apiKeys.issueBlocked' }
  if (outcome?.kind === 'shown') return { blocked: true, noteKey: 'apiKeys.issueSaveFirst' }
  return { blocked: false, noteKey: null }
}

/** Bấm nút "Cấp key" có gọi API không: không, khi nút đang khóa hoặc đang gửi. */
export function canIssue(slot: IssueSlot, pending: boolean, outcome: IssueOutcome | null = null): boolean {
  return !issueButtonState(slot, outcome).blocked && !pending
}

/** Lần bấm "Cấp key": gửi lại cùng Idempotency-Key (`retry`) khi lần trước của chính hệ thống này lỗi
 *  mạng hay 5xx (có thể máy chủ đã cấp xong; gửi lại thì nhận phản hồi đã lưu); không thì yêu cầu mới. */
export function issueAttempt(retryable: boolean, lastScope: ExtScope | null, scope: ExtScope): 'retry' | 'run' {
  return retryable && lastScope === scope ? 'retry' : 'run'
}

/** Hệ thống mà câu lỗi cấp key nêu tên: hệ thống của lần bấm gần nhất (null: chưa bấm, không nêu). */
export function issueErrorScope(lastScope: ExtScope | null): ExtScope | null {
  return lastScope
}

/** Sau lỗi cấp key gửi lại được (mạng, 5xx) và danh sách đã nạp lại: nếu hệ thống đó giờ đã có key đang
 *  hoạt động thì máy chủ đã cấp xong mà phản hồi bị mất. Nút cấp đã khóa nên không gửi lại được nữa: trả kết
 *  quả `replayed` (key không hiện lại được, hướng dẫn thu hồi rồi cấp lại) để màn bỏ lỗi và hiện cảnh báo.
 *  Không thì null (giữ lỗi, bấm lại là gửi lại cùng key). */
export function recoverLostIssue(
  retryable: boolean,
  scope: ExtScope | null,
  keys: readonly ApiKeyOut[],
): IssueOutcome | null {
  if (!retryable || scope === null) return null
  const active = issueSlots(keys).find((slot) => slot.scope === scope)?.active
  return active ? { kind: 'replayed', scope, prefix: active.prefix } : null
}

export function issueOutcome(result: Pick<ApiKeyIssuedOut, 'scope' | 'prefix' | 'key'>): IssueOutcome {
  return result.key === null
    ? { kind: 'replayed', scope: result.scope, prefix: result.prefix }
    : { kind: 'shown', scope: result.scope, prefix: result.prefix, key: result.key }
}

/** Tham số của câu xác nhận thu hồi và nhãn nút "Thu hồi key" của hàng (tên hệ thống đã dịch). */
export function revokeParams(
  key: Pick<ApiKeyOut, 'prefix' | 'scope'>,
  t: (labelKey: (typeof SYSTEM_LABEL_KEYS)[ExtScope]) => string,
) {
  return { prefix: key.prefix, system: t(SYSTEM_LABEL_KEYS[key.scope]) }
}

/** Tùy chọn của bộ gửi hành động (src/lib/actions.ts `ActionOptions`), nhắc lại ở đây để file thuần. */
interface CallOptions {
  headers: { 'Idempotency-Key': string }
  signal: AbortSignal
}

/** Lời gọi cấp key qua bộ gửi hành động: body `{scope}`, Idempotency-Key của lần bấm. */
export function issueCall<Result>(
  issue: (options: { body: { scope: ExtScope } } & CallOptions) => Result,
): (vars: { scope: ExtScope }, options: CallOptions) => Result {
  return ({ scope }, options) => issue({ body: { scope }, ...options })
}

/** Lời gọi thu hồi key `id` qua bộ gửi hành động. */
export function revokeCall<Result>(
  revoke: (options: { path: { api_key_id: number } } & CallOptions) => Result,
  id: number,
): (vars: void, options: CallOptions) => Result {
  return (_vars, options) => revoke({ path: { api_key_id: id }, ...options })
}

/** Lỗi thu hồi đã là kết luận (409 key đã thu hồi, 404 không còn key): bấm lại cũng lỗi, nên màn đóng hộp,
 *  nạp lại danh sách và hiện câu của máy chủ cạnh bảng. Lỗi khác (mạng, 5xx…) giữ hộp mở để thử lại. */
export function isFinalRevokeError(status: number | null): boolean {
  return status === 409 || status === 404
}
