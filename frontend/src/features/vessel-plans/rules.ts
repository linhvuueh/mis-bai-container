// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/vessel-plans.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type { PlanStatus, SlotSchema } from '../../client/types.gen.ts'

// Luật thuần của D3 · Kế hoạch tàu (/ke-hoach-tau; story 6.2 phần B; UX-DR52/53/54) và của phần tô ô giữ
// chỗ ở D2 (`?ke-hoach=`): bộ lọc trạng thái trong URL, số dòng nạp ("Xem thêm"), chip theo trạng thái
// kế hoạch, lúc thôi poll, chọn block cho "Xem trên sơ đồ bãi", tập bay và ô cần tô. Không gọi API,
// không đọc i18n.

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
