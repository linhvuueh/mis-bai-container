import type { BlockLayoutPatchIn, BlockOut } from '@/client'
import { isDirection, isSpecialZone } from '@/features/blocks/labels'

// Luật phía máy khách của cấu hình bãi (D9, story 2.1), hàm thuần. Chép từ luật gốc ở máy chủ
// (mis/catalog/rules/layout.py): máy chủ vẫn kết luận (kể cả 409 khi bố cục mới vi phạm claim
// đang có, từ story 2.5); máy khách chỉ chặn sớm để lỗi hiện dưới đúng ô mà không phải gửi.
//
// Tên trường là tên của API (lỗi theo trường của máy chủ dùng cùng tên).

/** operation_id trong `me.permissions` (ma trận quyền ở máy chủ): Quản lý không có hai quyền
 *  này nên không thấy nút nạp, link "Sửa" và trang sửa. */
export const LOAD_DEFAULT_BLOCKS = 'load_default_blocks'
export const UPDATE_BLOCK_LAYOUT = 'update_block_layout'

// ---------------------------------------------------------------------------------------
// Mã block: đúng 24 mã F1-F12 (cột trái của sơ đồ) và H1-H12 (cột phải), F1/H1 sát cầu tàu.
// ---------------------------------------------------------------------------------------

export const BLOCKS_PER_SIDE = 12
export const BLOCK_SIDES = ['F', 'H'] as const
export type BlockSide = (typeof BLOCK_SIDES)[number]

/** Mã của một cột theo thứ tự từ cầu tàu xuống cổng, ví dụ F1…F12. */
export function sideCodes(side: BlockSide): string[] {
  return Array.from({ length: BLOCKS_PER_SIDE }, (_, index) => `${side}${index + 1}`)
}

/** 24 mã theo vị trí: F1…F12 rồi H1…H12 (cũng là thứ tự máy chủ trả). */
export const BLOCK_CODES: readonly string[] = BLOCK_SIDES.flatMap(sideCodes)

/** `value` là một trong 24 mã block (đúng chữ hoa, không số 0 đầu). */
export function isBlockCode(value: string): boolean {
  return BLOCK_CODES.includes(value)
}

// ---------------------------------------------------------------------------------------
// Form sửa bố cục một block.
// ---------------------------------------------------------------------------------------

export type BlockField = 'rows' | 'bays' | 'tiers' | 'tier_limit' | 'direction' | 'special_zone' | 'reefer_plugs'

/** Các ô của form theo thứ tự hiện (cũng là thứ tự link trong dòng tổng lỗi). */
export const BLOCK_FIELDS: readonly BlockField[] = [
  'rows',
  'bays',
  'tiers',
  'tier_limit',
  'direction',
  'special_zone',
  'reefer_plugs',
]

type NumberField = 'rows' | 'bays' | 'tiers' | 'tier_limit' | 'reefer_plugs'
const SIZE_FIELDS = ['rows', 'bays', 'tiers'] as const satisfies readonly NumberField[]
const NUMBER_FIELDS = [...SIZE_FIELDS, 'tier_limit', 'reefer_plugs'] as const satisfies readonly NumberField[]

/** Giá trị đang nhập: số là chuỗi trong ô, hướng hàng và khu đặc biệt là giá trị enum. */
export type BlockFormValues = Record<BlockField, string>

// [GIẢ ĐỊNH] cận của row, bay, tier (story 2.1), khớp MIN_DIMENSION, MAX_DIMENSION ở máy chủ.
export const MIN_DIMENSION = 1
export const MAX_DIMENSION = 99

export type FieldProblem =
  | { kind: 'required' }
  | { kind: 'notInteger' }
  | { kind: 'notInList' }
  | { kind: 'dimensionRange' }
  | { kind: 'tierLimitRange'; tiers: number }
  | { kind: 'reeferPlugsNegative' }
  | { kind: 'reeferPlugsRange'; max: number }
  | { kind: 'reeferPlugsNotReefer' }

/** Số nguyên của ô (đã bỏ khoảng trắng đầu/cuối): chữ số, có thể có dấu trừ. Không thì null
 *  (chữ, số thập phân, rỗng). */
export function parseInteger(value: string): number | null {
  const text = value.trim()
  return /^-?\d+$/.test(text) ? Number(text) : null
}

function inDimensionRange(value: number | null): value is number {
  return value !== null && value >= MIN_DIMENSION && value <= MAX_DIMENSION
}

/** Lỗi theo ô của cả bố cục (máy chủ kiểm bố cục sau khi sửa, nên máy khách kiểm mọi ô, không
 *  chỉ ô đã đổi). Cùng luật với `check_layout` của máy chủ:
 *  - row, bay, tier: số nguyên từ 1 đến 99;
 *  - giới hạn tier: số nguyên từ 1 đến số tier; số tier đang sai thì từ 1 đến 99;
 *  - số ổ cắm reefer: bằng 0 khi khu đặc biệt khác Reefer; với Reefer không âm và không quá
 *    row × bay × giới hạn tier (cận trên chỉ xét khi bốn số kia đều hợp lệ). */
export function checkValues(values: BlockFormValues): Partial<Record<BlockField, FieldProblem>> {
  const problems: Partial<Record<BlockField, FieldProblem>> = {}
  const sizes: Partial<Record<(typeof SIZE_FIELDS)[number], number>> = {}

  for (const field of SIZE_FIELDS) {
    if (values[field].trim() === '') {
      problems[field] = { kind: 'required' }
      continue
    }
    const value = parseInteger(values[field])
    if (inDimensionRange(value)) sizes[field] = value
    else problems[field] = { kind: 'dimensionRange' }
  }

  let tierLimit: number | undefined
  if (values.tier_limit.trim() === '') {
    problems.tier_limit = { kind: 'required' }
  } else {
    const value = parseInteger(values.tier_limit)
    const tiers = sizes.tiers
    if (value === null) {
      problems.tier_limit = { kind: 'notInteger' }
    } else if (tiers === undefined) {
      if (inDimensionRange(value)) tierLimit = value
      else problems.tier_limit = { kind: 'dimensionRange' }
    } else if (value >= 1 && value <= tiers) {
      tierLimit = value
    } else {
      problems.tier_limit = { kind: 'tierLimitRange', tiers }
    }
  }

  if (!isDirection(values.direction)) problems.direction = { kind: 'notInList' }
  if (!isSpecialZone(values.special_zone)) problems.special_zone = { kind: 'notInList' }

  const sizesValid = SIZE_FIELDS.every((field) => sizes[field] !== undefined) && tierLimit !== undefined
  const plugs = values.reefer_plugs.trim() === '' ? undefined : parseInteger(values.reefer_plugs)
  if (plugs === undefined) {
    problems.reefer_plugs = { kind: 'required' }
  } else if (plugs === null) {
    problems.reefer_plugs = { kind: 'notInteger' }
  } else if (values.special_zone !== 'REEFER') {
    if (plugs !== 0) problems.reefer_plugs = { kind: 'reeferPlugsNotReefer' }
  } else if (plugs < 0) {
    problems.reefer_plugs = { kind: 'reeferPlugsNegative' }
  } else if (sizesValid) {
    const max = sizes.rows! * sizes.bays! * tierLimit!
    if (plugs > max) problems.reefer_plugs = { kind: 'reeferPlugsRange', max }
  }

  return problems
}

/** Số ổ cắm reefer tối đa theo các ô đang nhập (row × bay × giới hạn tier), hoặc null khi một
 *  trong bốn ô đó đang sai. */
export function maxReeferPlugs(values: BlockFormValues): number | null {
  const problems = checkValues(values)
  if (SIZE_FIELDS.some((field) => problems[field]) || problems.tier_limit) return null
  return parseInteger(values.rows)! * parseInteger(values.bays)! * parseInteger(values.tier_limit)!
}

/** Giá trị ban đầu của form, từ block đọc được. */
export function valuesOf(block: BlockOut): BlockFormValues {
  return {
    rows: String(block.rows),
    bays: String(block.bays),
    tiers: String(block.tiers),
    tier_limit: String(block.tier_limit),
    direction: block.direction,
    special_zone: block.special_zone,
    reefer_plugs: String(block.reefer_plugs),
  }
}

/** Thân PATCH /api/blocks/{code}: `layout_version` đọc được lần trước và chỉ các trường đã
 *  đổi. Số gửi dạng số JSON (máy chủ chặt kiểu: `"4"` là 422). Chỉ gọi khi `checkValues` rỗng. */
export function updatePayload(block: BlockOut, values: BlockFormValues): BlockLayoutPatchIn {
  const body: BlockLayoutPatchIn = { layout_version: block.layout_version }
  for (const field of NUMBER_FIELDS) {
    const value = parseInteger(values[field])
    if (value !== null && value !== block[field]) body[field] = value
  }
  if (isDirection(values.direction) && values.direction !== block.direction) body.direction = values.direction
  if (isSpecialZone(values.special_zone) && values.special_zone !== block.special_zone) {
    body.special_zone = values.special_zone
  }
  return body
}
