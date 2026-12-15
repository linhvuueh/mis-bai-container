// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/vessel-plans.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type {
  OrderKind,
  OrderStatus,
  PlanStatus,
  SlotSchema,
  TargetSource,
  VesselPlanFailureOut,
  VesselPlanIssueOut,
} from '../../client/types.gen.ts'
import type { ActionFailure } from '../work-orders/queue-actions.ts'

// Luật thuần của D3 · Kế hoạch tàu (/ke-hoach-tau; story 6.2 phần B; UX-DR52/53/54) và của phần tô ô giữ
// chỗ ở D2 (`?ke-hoach=`): bộ lọc trạng thái trong URL, số dòng nạp ("Xem thêm"), chip theo trạng thái
// kế hoạch, lúc thôi poll, chọn block cho "Xem trên sơ đồ bãi", tập bay và ô cần tô. Story 6.3 phần B
// thêm luật của "Sửa dòng", bản nháp sửa dòng và số dòng thiếu lý do, "Yêu cầu tính lại", "Hủy kế
// hoạch", cách xử lý lỗi của ba thao tác đó. Story 6.4 phần B thêm luật của "Duyệt N lệnh" / "Phát
// hành N lệnh còn lại", câu kết quả duyệt và cột RTG; "Sửa dòng" mở thêm cho kế hoạch đã duyệt. Story 6.5
// phần B thêm cách hiện cột "Vấn đề" của dòng bị giữ ("Bị giữ" kèm lý do). Story 6.6 phần C thêm luật của
// kế hoạch thay thế (tàu đổi lịch): nhận biết, khóa trước thao tác máy chủ sẽ từ chối, banner dự phòng, ô
// đề xuất, nhãn lỗi. Không gọi API, không đọc i18n.

// ---------------------------------------------------------------------------------------
// Bộ lọc trạng thái (`?trang-thai=`)
// ---------------------------------------------------------------------------------------

/** Giá trị search param của từng bộ lọc và trạng thái kế hoạch máy chủ lọc (`status`). */
export const STATUS_FILTERS = {
  'dang-tao': 'COMPUTING',
  'cho-duyet': 'PENDING_APPROVAL',
  'da-duyet': 'APPROVED',
  'da-huy': 'CANCELLED',
  'da-thay': 'SUPERSEDED',
} as const satisfies Record<string, PlanStatus>

export type PlanStatusFilter = keyof typeof STATUS_FILTERS

export interface VesselPlanSearch {
  /** Không có là "Tất cả". */
  'trang-thai'?: PlanStatusFilter
}

/** `validateSearch` của /ke-hoach-tau và /ke-hoach-tau/<mã>: giá trị lạ coi như "Tất cả". Khóa luôn được
 *  ghi rõ, kể cả undefined. */
export function validateVesselPlanSearch(search: Record<string, unknown>): VesselPlanSearch {
  const value = search['trang-thai']
  return {
    'trang-thai': typeof value === 'string' && Object.hasOwn(STATUS_FILTERS, value) ? (value as PlanStatusFilter) : undefined,
  }
}

/** Trạng thái gửi lên máy chủ (`status`); "Tất cả" thì undefined. */
export function filterStatus(filter: PlanStatusFilter | undefined): PlanStatus | undefined {
  return filter === undefined ? undefined : STATUS_FILTERS[filter]
}

/** Các lựa chọn của bộ lọc theo thứ tự hiện: Tất cả · Đang tạo gợi ý · Chờ duyệt · Đã duyệt · Đã hủy · Đã
 *  thay thế. */
export const FILTER_OPTIONS = [
  { value: undefined, key: 'vesselPlans.filter.all' },
  { value: 'dang-tao', key: 'vesselPlans.filter.dang-tao' },
  { value: 'cho-duyet', key: 'vesselPlans.filter.cho-duyet' },
  { value: 'da-duyet', key: 'vesselPlans.filter.da-duyet' },
  { value: 'da-huy', key: 'vesselPlans.filter.da-huy' },
  { value: 'da-thay', key: 'vesselPlans.filter.da-thay' },
] as const satisfies readonly { value: PlanStatusFilter | undefined; key: string }[]

// ---------------------------------------------------------------------------------------
// Số dòng nạp ("Xem thêm"), như D6
// ---------------------------------------------------------------------------------------

/** Lần đầu nạp 50 kế hoạch; mỗi lần "Xem thêm" nạp thêm 50. */
export const PLAN_PAGE_SIZE = 50
/** Trần `limit` của API (MAX_LIMIT). */
export const PLAN_MAX_LIMIT = 200

export function nextLimit(limit: number): number {
  return Math.min(limit + PLAN_PAGE_SIZE, PLAN_MAX_LIMIT)
}

/** Có nút "Xem thêm": còn dòng chưa hiện, trang hiện tại đã đầy (máy chủ trả đủ `limit` dòng; ít hơn thì
 *  tăng `limit` cũng không hiện thêm) và chưa tới trần. */
export function canShowMore(limit: number, shown: number, count: number): boolean {
  return count > shown && shown >= limit && limit < PLAN_MAX_LIMIT
}

// ---------------------------------------------------------------------------------------
// Trạng thái kế hoạch
// ---------------------------------------------------------------------------------------

export type PlanChipVariant = 'in-progress' | 'pending' | 'success' | 'cancelled'

const STATUS_CHIPS: Record<PlanStatus, PlanChipVariant> = {
  COMPUTING: 'in-progress',
  PENDING_APPROVAL: 'pending',
  APPROVED: 'success',
  CANCELLED: 'cancelled',
  SUPERSEDED: 'cancelled',
}

/** Biến thể chip theo trạng thái kế hoạch; chữ của chip là `status_label` của máy chủ. */
export function planStatusChip(status: PlanStatus): PlanChipVariant {
  return STATUS_CHIPS[status]
}

/** Kế hoạch có ô giữ chỗ để tô và mở trên sơ đồ bãi: chờ duyệt hay đã duyệt. Đang tạo gợi ý thì chưa có
 *  ô; đã hủy hay đã bị thay thì ô đã được nhả. */
export function isPlanHighlightable(status: PlanStatus): boolean {
  return status === 'PENDING_APPROVAL' || status === 'APPROVED'
}

/** Kế hoạch không đổi nữa (đã hủy, đã bị thay): trang chi tiết thôi poll. */
export function isPlanFinal(status: PlanStatus): boolean {
  return status === 'CANCELLED' || status === 'SUPERSEDED'
}

// ---------------------------------------------------------------------------------------
// Mã kế hoạch trong URL của D2 (`?ke-hoach=`)
// ---------------------------------------------------------------------------------------

const PLAN_CODE_PATTERN = /^KH-\d{1,12}$/

/** Mã kế hoạch `KH-…` từ search param: bỏ khoảng trắng hai đầu, đổi chữ hoa; sai dạng thì undefined. */
export function parsePlanCode(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const code = value.trim().toUpperCase()
  return PLAN_CODE_PATTERN.test(code) ? code : undefined
}

// ---------------------------------------------------------------------------------------
// Ô đích của kế hoạch trên sơ đồ bãi
// ---------------------------------------------------------------------------------------

/** Dòng kế hoạch chỉ cần mã lệnh và ô đích (null: chưa có ô, hay lệnh xếp). */
export interface PlanTargetRow {
  code: string
  target: Pick<SlotSchema, 'block_code' | 'bay' | 'code'> | null
}

export interface PlanBlockCount {
  block: string
  count: number
}

/** Các block có ô đích của kế hoạch kèm số ô đích, theo thứ tự block xuất hiện lần đầu trong kế hoạch. */
export function planBlocks(items: readonly PlanTargetRow[]): PlanBlockCount[] {
  const counts = new Map<string, number>()
  for (const item of items) {
    if (!item.target) continue
    counts.set(item.target.block_code, (counts.get(item.target.block_code) ?? 0) + 1)
  }
  return [...counts].map(([block, count]) => ({ block, count }))
}

/** Block mở bằng "Xem trên sơ đồ bãi": block có nhiều ô đích nhất; hòa thì block xuất hiện trước theo
 *  thứ tự lệnh. Không lệnh nào có ô đích thì null (không hiện nút). */
export function mapBlock(items: readonly PlanTargetRow[]): string | null {
  let best: PlanBlockCount | null = null
  for (const entry of planBlocks(items)) {
    if (best === null || entry.count > best.count) best = entry
  }
  return best?.block ?? null
}

/** Các bay của `block` có ô đích của kế hoạch (tô ở dải bay và bảng bay). */
export function planBays(items: readonly PlanTargetRow[], block: string): Set<number> {
  const bays = new Set<number>()
  for (const item of items) if (item.target?.block_code === block) bays.add(item.target.bay)
  return bays
}

/** Bay được tô ở dải bay và bảng bay: có ô đích của kế hoạch và máy chủ còn đếm ô giữ chỗ ở bay đó. */
export function isPlanBay(bay: { bay: number; reserved: number }, bays: ReadonlySet<number>): boolean {
  return bays.has(bay.bay) && bay.reserved > 0
}

/** Mã lệnh của kế hoạch (ô giữ chỗ được tô khi lệnh giữ ô là một trong các lệnh này). */
export function planOrderCodes(items: readonly PlanTargetRow[]): Set<string> {
  return new Set(items.map((item) => item.code))
}

/** Ô được tô ở mặt cắt: là ô đích của kế hoạch, đang là ô giữ chỗ, và lệnh giữ ô thuộc kế hoạch (ô đã có
 *  container, đã nhả, hay đang giữ cho lệnh khác thì không tô). */
export function isPlanCell(
  cell: { code: string; state: string; holderOrderCode?: string | null },
  slots: ReadonlySet<string>,
  orders: ReadonlySet<string>,
): boolean {
  if (!slots.has(cell.code) || cell.state !== 'reserved') return false
  return typeof cell.holderOrderCode === 'string' && orders.has(cell.holderOrderCode)
}

/** Mã các ô đích của kế hoạch nằm ở `block`–`bay` (tô ở mặt cắt). */
export function planSlotCodes(items: readonly PlanTargetRow[], block: string, bay: number): Set<string> {
  const codes = new Set<string>()
  for (const item of items) {
    if (item.target?.block_code === block && item.target.bay === bay) codes.add(item.target.code)
  }
  return codes
}

/** Các block khác `block` còn ô đích của kế hoạch (link ở dòng chú thích), theo thứ tự kế hoạch. */
export function otherPlanBlocks(items: readonly PlanTargetRow[], block: string): string[] {
  return planBlocks(items)
    .map((entry) => entry.block)
    .filter((code) => code !== block)
}

// ---------------------------------------------------------------------------------------
// Thao tác trên kế hoạch (story 6.3 phần B): quyền, điều kiện hiện nút
// ---------------------------------------------------------------------------------------

/** operation id của ma trận quyền (`me.permissions`) cho các thao tác của D3. */
export const RETARGET_VESSEL_PLAN_ITEM = 'retarget_vessel_plan_item'
export const RECOMPUTE_VESSEL_PLAN = 'recompute_vessel_plan'
export const CANCEL_VESSEL_PLAN = 'cancel_vessel_plan'
export const APPROVE_VESSEL_PLAN = 'approve_vessel_plan'

export type PlanActionKind = 'retarget' | 'recompute' | 'cancel' | 'approve'

/** Quyền của từng thao tác; nút chỉ hiện khi `me.permissions` có đúng operation id này. */
export const PLAN_ACTION_PERMISSIONS: Record<PlanActionKind, string> = {
  retarget: RETARGET_VESSEL_PLAN_ITEM,
  recompute: RECOMPUTE_VESSEL_PLAN,
  cancel: CANCEL_VESSEL_PLAN,
  approve: APPROVE_VESSEL_PLAN,
}

/** Người dùng được làm thao tác `kind` (theo quyền). */
export function canDo(permissions: readonly string[], kind: PlanActionKind): boolean {
  return permissions.includes(PLAN_ACTION_PERMISSIONS[kind])
}

/** Dòng kế hoạch, phần các luật dưới đây đọc. */
export interface PlanActionRow {
  kind: OrderKind
  status: OrderStatus
  target_source: TargetSource | null
}

/** "Sửa dòng" có ở dòng này: dòng dỡ còn chờ duyệt (chưa phát hành) của kế hoạch đang chờ duyệt hay đã
 *  duyệt (story 6.4: dòng ở lại sau khi duyệt được sửa rồi "Phát hành N lệnh còn lại"; máy chủ cũng chỉ
 *  nhận như vậy), và kế hoạch không bị khóa vì kế hoạch thay thế (`planLocked`, story 6.6). */
export function canEditRow(plan: PlanLockInfo, row: Pick<PlanActionRow, 'kind' | 'status'>): boolean {
  return (
    (plan.status === 'PENDING_APPROVAL' || plan.status === 'APPROVED') &&
    !planLocked(plan) &&
    row.kind === 'DISCHARGE' &&
    row.status === 'PENDING_APPROVAL'
  )
}

/** Dòng được tính lại: dòng dỡ chờ duyệt chưa sửa tay (kể cả dòng chưa có ô, như "không còn ô hợp lệ"). */
export function isRecomputeRow(row: PlanActionRow): boolean {
  return row.kind === 'DISCHARGE' && row.status === 'PENDING_APPROVAL' && row.target_source !== 'MANUAL'
}

/** Nút "Yêu cầu tính lại" hiện khi kế hoạch đang chờ duyệt và không bị khóa vì kế hoạch thay thế
 *  (`planLocked`, story 6.6). */
export function canRecomputePlan(plan: PlanLockInfo): boolean {
  return plan.status === 'PENDING_APPROVAL' && !planLocked(plan)
}

/** Vì sao "Yêu cầu tính lại" chưa bấm được (`aria-disabled` kèm câu): không có dòng nào để tính lại
 *  (mọi dòng dỡ chờ duyệt đã sửa tay, hay không có dòng dỡ), hay còn dòng đang sửa (bản nháp đang mở).
 *  Bấm được thì null. */
export type RecomputeBlock = 'manualOnly' | 'drafts' | null

export function recomputeBlock(items: readonly PlanActionRow[], draftCount: number): RecomputeBlock {
  if (!items.some(isRecomputeRow)) return 'manualOnly'
  if (draftCount > 0) return 'drafts'
  return null
}

/** Nút "Hủy kế hoạch" hiện khi kế hoạch đang tạo gợi ý hay đang chờ duyệt (bảng chuyển trạng thái). */
export function canCancelPlan(planStatus: PlanStatus): boolean {
  return planStatus === 'COMPUTING' || planStatus === 'PENDING_APPROVAL'
}

/** Các câu của panel "Hủy kế hoạch", đã dịch: câu hỏi thường, vế "kế hoạch thay thế cũng bị hủy", câu hỏi
 *  khi hủy chính một kế hoạch thay thế đang mở. */
export interface CancelQuestionWords {
  question: (code: string, count: number) => string
  replacement: (code: string) => string
  openReplacement: (code: string, count: number, old: string) => string
}

/** Câu hỏi của panel "Hủy kế hoạch": "Hủy kế hoạch {{code}}? {{count}} lệnh sẽ bị hủy và các ô giữ chỗ
 *  được nhả." `count` là `cancel_count` của máy chủ (client không có `suspended_from` để tự đếm). Story 6.6:
 *  - kế hoạch có kế hoạch thay thế đang mở (máy chủ hủy luôn kế hoạch thay thế) thì thêm vế "Kế hoạch thay
 *    thế {{code}} cũng bị hủy.";
 *  - hủy chính một kế hoạch thay thế đang mở (ô đề xuất chưa giữ chỗ, kế hoạch cũ chạy tiếp) thì câu riêng:
 *    "Hủy kế hoạch thay thế {{code}}? {{count}} lệnh đề xuất bị hủy; kế hoạch cũ {{old}} giữ nguyên.". */
export function cancelPlanQuestion(
  plan: {
    code: string
    cancel_count: number
    open_replacement: boolean
    supersedes_code: string | null
    replacement_code: string | null
  },
  words: CancelQuestionWords,
): string {
  if (plan.supersedes_code != null && plan.open_replacement) {
    return words.openReplacement(plan.code, plan.cancel_count, plan.supersedes_code)
  }
  const question = words.question(plan.code, plan.cancel_count)
  return plan.replacement_code === null ? question : `${question} ${words.replacement(plan.replacement_code)}`
}

// ---------------------------------------------------------------------------------------
// Duyệt kế hoạch (story 6.4 phần B)
// ---------------------------------------------------------------------------------------

/** Nút duyệt của vùng thao tác đầu trang: `approve` là nút chính "Duyệt {{count}} lệnh" (kế hoạch chờ
 *  duyệt), `reapprove` là nút phụ "Phát hành {{count}} lệnh còn lại" (kế hoạch đã duyệt còn dòng chưa phát
 *  hành). `count` là `approve_count` của máy chủ: số dòng lần duyệt này sẽ xét (dòng bị chặn vẫn ở lại). */
export interface ApproveActionInfo {
  kind: 'approve' | 'reapprove'
  count: number
}

/** Nút duyệt hiện khi người dùng có `approve_vessel_plan` và còn dòng để xét (`approve_count > 0`): kế
 *  hoạch chờ duyệt thì "Duyệt", đã duyệt thì "Phát hành … còn lại"; trạng thái khác không có nút. */
export function approveAction(
  plan: { status: PlanStatus; approve_count: number },
  permissions: readonly string[],
): ApproveActionInfo | null {
  if (!canDo(permissions, 'approve') || !(plan.approve_count > 0)) return null
  if (plan.status === 'PENDING_APPROVAL') return { kind: 'approve', count: plan.approve_count }
  if (plan.status === 'APPROVED') return { kind: 'reapprove', count: plan.approve_count }
  return null
}

/** Vì sao nút duyệt chưa bấm được (`aria-disabled` kèm câu), theo thứ tự: còn dòng sửa thiếu lý do (bản
 *  nháp đã chọn ô mà lý do trống; câu nêu số dòng, `missingReasonCount`), rồi còn dòng đang sửa (bản nháp
 *  đang mở, đã chọn ô hay chưa). Bấm được thì null. Cờ "đang ghi" của màn khóa nút riêng (không có câu). */
export type ApproveBlock = 'missingReason' | 'drafts' | null

export function approveBlock(drafts: readonly PlanDraft[]): ApproveBlock {
  if (missingReasonCount(drafts) > 0) return 'missingReason'
  if (drafts.length > 0) return 'drafts'
  return null
}

/** Câu toast sau khi duyệt, theo số máy chủ trả: không phát hành được lệnh nào (`none`), phát hành hết
 *  (`all`), phát hành một phần, còn dòng ở lại (`partial`). Lần đầu ("Đã duyệt…") hay duyệt lại ("Đã phát
 *  hành thêm…") do `kind` của nút. */
export type ApproveOutcome = 'none' | 'all' | 'partial'

export function approveOutcome(result: { released_count: number; kept_count: number }): ApproveOutcome {
  if (result.released_count === 0) return 'none'
  return result.kept_count > 0 ? 'partial' : 'all'
}

/** Cột "RTG" (RTG nhận lệnh) có khi ít nhất một dòng đã có RTG, hay kế hoạch đã duyệt. */
export function showRtgColumn(planStatus: PlanStatus, items: readonly { rtg_code: string | null }[]): boolean {
  return planStatus === 'APPROVED' || items.some((item) => item.rtg_code !== null && item.rtg_code !== '')
}

// ---------------------------------------------------------------------------------------
// Cột "Vấn đề" (story 6.5 phần B)
// ---------------------------------------------------------------------------------------

/** Cách hiện vấn đề của một dòng: chữ trong chip đỏ (`chipText`) và câu chữ thường cạnh chip (`detail`). */
export interface IssueDisplay {
  held: boolean
  chipText: string
  detail: string | null
}

/** Dòng bị giữ (`reason_code` HELD, vd. lệnh xếp tàu của container chưa vào bãi hay chưa thông quan): chip
 *  ghi `heldLabel` ("Bị giữ", màn dịch sẵn) và câu lý do của máy chủ thành chữ thường cạnh chip (câu rỗng
 *  thì không có câu cạnh chip). Mã khác: như trước, câu của máy chủ nằm trong chip, không có câu cạnh chip.
 *  `held` thành `data-held` của chip. */
export function issueDisplay(issue: VesselPlanIssueOut, heldLabel: string): IssueDisplay {
  if (issue.reason_code === 'HELD') return { held: true, chipText: heldLabel, detail: issue.message.trim() || null }
  return { held: false, chipText: issue.message, detail: null }
}

// ---------------------------------------------------------------------------------------
// Kế hoạch thay thế (story 6.6 phần C)
// ---------------------------------------------------------------------------------------

/** Phần của chi tiết kế hoạch mà luật khóa đọc: trạng thái, chính nó là kế hoạch thay thế chưa duyệt
 *  (`open_replacement`, máy chủ tính), mã kế hoạch thay thế đang mở của kế hoạch này (`replacement_code`). */
export interface PlanLockInfo {
  status: PlanStatus
  open_replacement: boolean
  replacement_code: string | null
}

/** Kế hoạch thay thế (sinh khi tàu đổi lịch): có mã kế hoạch cũ mà nó thay. */
export function isReplacement(plan: { supersedes_code: string | null }): boolean {
  return plan.supersedes_code != null
}

/** Kế hoạch cũ đang có kế hoạch thay thế mở: máy chủ từ chối sửa dòng, tính lại và duyệt (409) tới khi kế
 *  hoạch thay thế được duyệt hay hủy. */
export function hasOpenReplacement(plan: { replacement_code: string | null }): boolean {
  return plan.replacement_code != null
}

/** Sửa dòng và tính lại bị khóa trước (không chờ máy chủ trả 409): kế hoạch thay thế chưa duyệt (dòng của nó
 *  chỉ có ô đề xuất, chưa giữ chỗ), hay kế hoạch cũ có kế hoạch thay thế mở. Kế hoạch thay thế đã duyệt mà
 *  chưa phát hành được dòng nào vẫn "Chờ duyệt" nhưng là kế hoạch thường: không khóa. Duyệt dựa vào
 *  `approve_count` của máy chủ (0 trên kế hoạch cũ có kế hoạch thay thế mở); hủy vẫn được trên cả hai. */
export function planLocked(plan: PlanLockInfo): boolean {
  return plan.open_replacement || hasOpenReplacement(plan)
}

/** Dòng dưới chip của kế hoạch `COMPUTING`:
 *  - `gaveUp`: MIS đã thôi áp dụng kết quả (`gave_up`), không còn gì chạy;
 *  - `limit`: còn trong hạn;
 *  - `overdue`: quá hạn job, MIS sắp dùng luật dự phòng; `replacementOverdue` với kế hoạch thay thế chưa
 *    duyệt (không dùng luật dự phòng). Kế hoạch thay thế đã duyệt rồi tính lại là kế hoạch thường.
 *  `jobDeadline`: `job_deadline` của máy chủ; `now`: giờ máy chủ (ms). */
export type ComputingNote = 'gaveUp' | 'limit' | 'overdue' | 'replacementOverdue'

export function computingNote(
  plan: { gave_up: boolean; job_deadline: string | null; open_replacement: boolean },
  now: number,
): ComputingNote {
  if (plan.gave_up) return 'gaveUp'
  const deadline = plan.job_deadline ? Date.parse(plan.job_deadline) : Number.NaN
  if (!(Number.isFinite(deadline) && deadline < now)) return 'limit'
  return plan.open_replacement ? 'replacementOverdue' : 'overdue'
}

/** Hạn của job gợi ý vị trí theo lô (giây) để ghi vào câu, theo `job_deadline_vessel_batch_seconds` của GET
 *  /api/meta (AD-19, không viết số cứng). Chưa có meta hay số không hợp lệ: null, câu bỏ con số. */
export function planJobLimit(seconds: number | undefined): number | null {
  return seconds !== undefined && Number.isFinite(seconds) && seconds > 0 ? seconds : null
}

export type ItemTargetDisplay =
  | { kind: 'target'; code: string }
  | { kind: 'proposed'; code: string }
  | { kind: 'refused'; code: string }
  | { kind: 'none' }

/** Cột "Ô đích" của một dòng:
 *  - `none` (gạch ngang): dòng đã hủy, hay kế hoạch đã hủy/đã bị thay (ô đề xuất không còn nghĩa gì);
 *  - `target`: ô đích thật (đã giữ chỗ);
 *  - `refused`: kế hoạch không còn là kế hoạch thay thế chưa duyệt mà dòng còn ô đề xuất, không có ô đích (ô
 *    đề xuất không giữ được lúc duyệt; chip vấn đề nói lý do);
 *  - `proposed`: ô đề xuất của kế hoạch thay thế chưa duyệt (chưa giữ chỗ);
 *  - còn lại `none`. */
export function itemTargetDisplay(
  row: { status: OrderStatus; target: Pick<SlotSchema, 'code'> | null; proposed_target: string | null },
  plan: Pick<PlanLockInfo, 'status' | 'open_replacement'>,
): ItemTargetDisplay {
  if (row.status === 'CANCELLED' || plan.status === 'CANCELLED' || plan.status === 'SUPERSEDED') return { kind: 'none' }
  if (row.target) return { kind: 'target', code: row.target.code }
  if (row.proposed_target) {
    return { kind: plan.open_replacement ? 'proposed' : 'refused', code: row.proposed_target }
  }
  return { kind: 'none' }
}

/** Mã lý do kế hoạch thay thế không có kết quả. */
export type FailureCode = VesselPlanFailureOut['code']

const FAILURE_LABEL_KEYS = {
  EXPIRED: 'vesselPlans.replacement.failures.EXPIRED',
  FAILED: 'vesselPlans.replacement.failures.FAILED',
  NO_RESULT: 'vesselPlans.replacement.failures.NO_RESULT',
} as const satisfies Record<FailureCode, string>

/** Khóa dịch của nhãn lỗi kế hoạch thay thế không có kết quả: quá hạn, bộ tối ưu báo lỗi, không gợi ý nào
 *  dùng được. Dùng ở banner lỗi của D3 và thẻ "Kế hoạch thay thế không có kết quả" của D1. */
export function failureLabelKey(code: FailureCode): (typeof FAILURE_LABEL_KEYS)[FailureCode] {
  return FAILURE_LABEL_KEYS[code]
}

// ---------------------------------------------------------------------------------------
// Bản nháp sửa dòng
// ---------------------------------------------------------------------------------------

/** Một panel "Sửa dòng" đang mở: ô đã chọn (null: chưa chọn ô đạt), lý do đang gõ, và `version` của dòng
 *  lúc mở panel (gửi kèm khi lưu; poll không đổi số này, nên dòng bị người khác sửa trong lúc panel mở thì
 *  máy chủ trả 409 STALE_VERSION thay vì ghi đè; "Tải lại" mới nhận `version` mới). Giữ ở màn chi tiết;
 *  poll không xóa, rời màn thì mất. Story 6.4 ("Duyệt N lệnh") đọc lại các bản nháp này. */
export interface PlanDraft {
  orderId: number
  target: string | null
  reason: string
  version: number
}

/** Số dòng sửa thiếu lý do: bản nháp đã chọn ô mà lý do rỗng hay chỉ khoảng trắng. Dòng đã lưu luôn có lý
 *  do (máy chủ trả 422 khi thiếu), nên chỉ bản nháp mới thiếu được. */
export function missingReasonCount(drafts: readonly PlanDraft[]): number {
  return drafts.filter((draft) => draft.target !== null && draft.reason.trim() === '').length
}

/** Bản nháp mới khi mở "Sửa dòng" (chưa chọn ô, chưa có lý do), ghi `version` của dòng lúc mở. */
export function newDraft(orderId: number, version: number): PlanDraft {
  return { orderId, target: null, reason: '', version }
}

/** Panel báo ô đã chọn và lý do: đổi hai trường đó, giữ nguyên `version` đã ghi lúc mở. Không đổi gì (hay
 *  không có bản nháp của dòng) thì trả lại đúng mảng cũ. */
export function updateDraft(drafts: readonly PlanDraft[], next: Omit<PlanDraft, 'version'>): readonly PlanDraft[] {
  const index = drafts.findIndex((draft) => draft.orderId === next.orderId)
  if (index < 0) return drafts
  const current = drafts[index]
  if (current.target === next.target && current.reason === next.reason) return drafts
  return drafts.map((draft, at) => (at === index ? { ...current, target: next.target, reason: next.reason } : draft))
}

/** "Tải lại" sau 409: bản nháp nhận `version` mới đọc được. Không đổi thì trả lại đúng mảng cũ. */
export function adoptVersion(drafts: readonly PlanDraft[], orderId: number, version: number): readonly PlanDraft[] {
  const index = drafts.findIndex((draft) => draft.orderId === orderId)
  if (index < 0 || drafts[index].version === version) return drafts
  return drafts.map((draft, at) => (at === index ? { ...draft, version } : draft))
}

/** Bỏ các bản nháp của dòng không còn sửa được theo `canEditRow` (dòng đã rời kế hoạch, kế hoạch không còn
 *  chờ duyệt hay đã duyệt, kế hoạch vừa có kế hoạch thay thế, lệnh đã đổi trạng thái, vd. vừa phát hành), trừ dòng đang gửi (phản hồi phải về
 *  tới panel). Bản nháp giữ lại không đổi (kể cả `version`). Không bỏ gì thì trả lại đúng mảng cũ. */
export function keepEditableDrafts(
  drafts: readonly PlanDraft[],
  plan: PlanLockInfo,
  items: readonly (Pick<PlanActionRow, 'kind' | 'status'> & { id: number })[],
  pending: ReadonlySet<number>,
): readonly PlanDraft[] {
  const kept = drafts.filter((draft) => {
    if (pending.has(draft.orderId)) return true
    const row = items.find((item) => item.id === draft.orderId)
    return row !== undefined && canEditRow(plan, row)
  })
  return kept.length === drafts.length ? drafts : kept
}

/** Dòng phụ dưới "Đã sửa tay" của thanh tóm tắt: còn dòng thiếu lý do thì cảnh báo kèm số; không thiếu mà
 *  đã có dòng sửa tay thì "Đã đủ lý do"; còn lại không có dòng phụ. */
export type ReasonNote = { kind: 'missing'; count: number } | { kind: 'complete' } | null

export function reasonNote(editedCount: number, missing: number): ReasonNote {
  if (missing > 0) return { kind: 'missing', count: missing }
  if (editedCount > 0) return { kind: 'complete' }
  return null
}

// ---------------------------------------------------------------------------------------
// Bộ chọn ô của "Sửa dòng"
// ---------------------------------------------------------------------------------------

/** Block và bay mở sẵn của bộ chọn ô: ô đích của chính dòng; dòng chưa có ô thì ô đích của dòng đầu tiên
 *  khác có ô; không dòng nào có ô thì block đầu tiên của bãi (`firstBlock`) và bay 1; bãi chưa có block
 *  (hay chưa tải xong danh sách block) thì null. */
export function pickerStartOf(
  row: { id: number; target: Pick<SlotSchema, 'block_code' | 'bay'> | null },
  items: readonly { id: number; target: Pick<SlotSchema, 'block_code' | 'bay'> | null }[],
  firstBlock: string | null,
): { block: string; bay: number } | null {
  const slot = row.target ?? items.find((item) => item.id !== row.id && item.target !== null)?.target ?? null
  if (slot) return { block: slot.block_code, bay: slot.bay }
  return firstBlock === null ? null : { block: firstBlock, bay: 1 }
}

/** Bộ chọn ô cần danh sách block để tìm chỗ mở (không dòng nào của kế hoạch có ô đích). */
export function needsBlockList(items: readonly { target: unknown }[]): boolean {
  return items.every((item) => item.target === null)
}

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

/** Phần của ApiError (src/lib/errors.ts) mà luật dưới đây đọc. */
export interface PlanActionError {
  status: number | null
  code: string
  fields: Record<string, string[]>
}

/** Cách xử lý một lỗi của POST …/items/{id}/retarget, …/recompute, …/cancel (cùng tên với `actionFailure`
 *  của D5, để dùng chung bộ gửi của khối):
 *  - `signIn`: 401, về đăng nhập;
 *  - `retry`: mạng, 5xx; alert kèm "Thử lại" gửi lại cùng key;
 *  - `reason`: `REASON_REQUIRED` hay 422 tại `reason`: câu dưới ô lý do;
 *  - `target`: 422 tại `target`: câu của máy chủ, bỏ ô đã chọn;
 *  - `slot`: 409 `SLOT_TAKEN`/`HC_VIOLATION`: bỏ ô đã chọn, đánh giá lại bay, câu của máy chủ;
 *  - `blocked`: 409 `ORDER_BLOCKED`: như `slot`;
 *  - `stale`: 409 `STALE_VERSION`/`INVALID_TRANSITION` (dòng hay kế hoạch đã khác); với thao tác trên cả
 *    kế hoạch (`plan`: tính lại, hủy) là mọi 409: câu của máy chủ kèm "Tải lại";
 *  - `other`: còn lại (404: dòng hay kế hoạch không còn; 403…): câu trong alert. */
export type PlanActionFailure = ActionFailure

export function planActionFailure(error: PlanActionError, scope: 'item' | 'plan'): PlanActionFailure {
  if (error.status === 401) return 'signIn'
  if (error.code === 'NETWORK_ERROR' || (error.status !== null && error.status >= 500)) return 'retry'
  if (error.code === 'REASON_REQUIRED' || (error.status === 422 && error.fields.reason)) return 'reason'
  if (error.status === 422 && error.fields.target) return 'target'
  if (error.status === 409) {
    if (scope === 'plan') return 'stale'
    switch (error.code) {
      case 'SLOT_TAKEN':
      case 'HC_VIOLATION':
        return 'slot'
      case 'ORDER_BLOCKED':
        return 'blocked'
      case 'STALE_VERSION':
      case 'INVALID_TRANSITION':
        return 'stale'
    }
  }
  return 'other'
}

/** Lỗi lúc đọc hay kiểm ô làm bộ chọn của dòng không dùng được nữa: dòng không còn (404) hay không còn sửa
 *  được (409 `INVALID_TRANSITION`: kế hoạch hết chờ duyệt, lệnh đã đổi trạng thái). */
export function isPlanItemGone(error: Pick<PlanActionError, 'status' | 'code'>): boolean {
  return error.status === 404 || (error.status === 409 && error.code === 'INVALID_TRANSITION')
}
