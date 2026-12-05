import { MAX_DIMENSION } from '@/features/blocks/rules'
import { parsePlanCode } from '@/features/vessel-plans/rules'
import { validateYardSearch, type YardSearch } from '@/features/yard-overview/search'

// Luật URL của D2 · Block → bay → mặt cắt (một chỗ duy nhất), hàm thuần. Hai cấp `/bai/<mã>` và
// `/bai/<mã>/<bay>` mang theo bộ lọc và cách xem của D1 (search.ts của yard-overview, cùng
// `validateYardSearch`), để breadcrumb "Bãi" quay về D1 vẫn giữ lọc. Thêm hai tham số riêng:
//
// - `xem-bay=bang`: cấp 2 đang xem dạng bảng thay cho dải bay. Tách khỏi `xem` của D1 (cách xem
//   heatmap/bảng của D1), để D1 vẫn mở đúng cách xem cũ khi quay về.
// - `o=<row>-<tier>`: ô đang chọn ở cấp 3, ví dụ `o=2-3`. Sai dạng thì bỏ; ngoài lưới thì màn bỏ
//   qua sau khi biết bố cục (`cellInGrid`).
// - `ke-hoach=KH-…` (story 6.2 phần B): "Xem trên sơ đồ bãi" của D3 mở D2 kèm mã kế hoạch để tô các bay
//   và ô giữ chỗ của kế hoạch. Mã viết thường được đổi chữ hoa; sai dạng thì bỏ. Giữ khi đổi bay hay
//   quay về block; link "Bãi" về D1 thì bỏ.

export interface BlockSearch extends YardSearch {
  /** Cấp 2: `bang` là bảng bay; không có là dải bay. */
  'xem-bay'?: 'bang'
  /** Cấp 3: ô đang chọn, dạng `row-tier` (đánh số từ 1). */
  o?: string
  /** Mã kế hoạch tàu (`KH-…`, chữ hoa) có ô giữ chỗ cần tô. */
  'ke-hoach'?: string
}

/** Vị trí một ô trong mặt cắt (đánh số từ 1). */
export interface CellPosition {
  row: number
  tier: number
}

const CELL_PATTERN = /^([1-9]\d?)-([1-9]\d?)$/
const BAY_PATTERN = /^[1-9]\d?$/

/** `validateSearch` của `/bai/$code` và `/bai/$code/$bay`. Mọi khóa đều được ghi rõ, kể cả
 *  undefined, như `validateYardSearch`. */
export function validateBlockSearch(search: Record<string, unknown>): BlockSearch {
  return {
    ...validateYardSearch(search),
    'xem-bay': search['xem-bay'] === 'bang' ? 'bang' : undefined,
    o: typeof search.o === 'string' && parseCell(search.o) ? search.o : undefined,
    'ke-hoach': parsePlanCode(search['ke-hoach']),
  }
}

/** Search của D1 (bỏ tham số riêng của D2) cho link "Bãi" của breadcrumb. */
export function yardSearchOf(search: BlockSearch): YardSearch {
  return { chuyen: search.chuyen, pod: search.pod, 'loai-hang': search['loai-hang'], xem: search.xem }
}

/** Search của cấp 2 (bỏ ô đang chọn) cho link block của breadcrumb và từ cấp 2 sang cấp 3; giữ mã kế
 *  hoạch đang tô. */
export function blockSearchOf(search: BlockSearch): BlockSearch {
  return { ...yardSearchOf(search), 'xem-bay': search['xem-bay'], 'ke-hoach': search['ke-hoach'] }
}

/** Ô từ giá trị `o`; sai dạng thì null. */
export function parseCell(value: string | undefined): CellPosition | null {
  const match = value === undefined ? null : CELL_PATTERN.exec(value)
  if (!match) return null
  return { row: Number(match[1]), tier: Number(match[2]) }
}

/** Giá trị `o` của một ô. */
export function cellParam(position: CellPosition): string {
  return `${position.row}-${position.tier}`
}

/** Ô nằm trong lưới `rows` × `tierLimit`. */
export function cellInGrid(position: CellPosition, rows: number, tierLimit: number): boolean {
  return position.row >= 1 && position.row <= rows && position.tier >= 1 && position.tier <= tierLimit
}

/** Số bay từ tham số đường dẫn: số nguyên 1..99 viết thường (không số 0 đứng đầu); sai thì null.
 *  Bay vượt số bay của block thì máy chủ trả 404 và màn hiện X1 "không tìm thấy". */
export function parseBay(value: string): number | null {
  if (!BAY_PATTERN.test(value)) return null
  const bay = Number(value)
  return bay <= MAX_DIMENSION ? bay : null
}
