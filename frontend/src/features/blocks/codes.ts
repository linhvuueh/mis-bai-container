// Mã block (file thuần, không import gì): src/features/blocks/rules.ts xuất lại; luật thuần dùng được trong
// test đơn vị (vd. src/features/kpi-report/search.ts) import thẳng file này bằng đường dẫn tương đối.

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
