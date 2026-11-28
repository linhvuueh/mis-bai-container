// Luật URL của D8 · Import (một chỗ duy nhất, hàm thuần): `?loai=<kind>&lan=<id>&loc=loi&trang=<n>`.
// - `loai`: mã loại import (vd. VESSEL_VISITS). Chỉ kiểm dạng ở đây; loại chưa đăng ký do màn báo
//   sau khi đọc GET /api/imports/kinds.
// - `lan`: id lần import (id task kiểm). Có thì màn mở đúng lần import đó; không phải lần import
//   thì máy chủ trả 404 và màn báo.
// - `loc`: chỉ nhận `loi` (chỉ dòng lỗi); không có là mọi dòng.
// - `trang`: trang của bảng xem trước (100 dòng một trang, phân trang ở máy khách), từ 2.
// Giá trị sai bị bỏ, như các màn khác.
//
// G6 · Import cờ hải quan (/import-co-hai-quan, GATE) dùng cùng luật, bỏ `loai` (loại cố định):
// `?lan=<id>&loc=loi&trang=<n>`.

export interface ImportSearch {
  loai?: string
  lan?: number
  loc?: 'loi'
  trang?: number
}

/** Số dòng một trang của bảng xem trước. */
export const PREVIEW_PAGE_SIZE = 100

const KIND_PATTERN = /^[A-Z][A-Z0-9_]{0,63}$/
const POSITIVE_INT_PATTERN = /^[1-9]\d{0,15}$/

/** `validateSearch` của `/quan-tri/import`. Mọi khóa đều được ghi rõ, kể cả undefined. */
export function validateImportSearch(search: Record<string, unknown>): ImportSearch {
  const page = asPositiveInt(search.trang)
  return {
    loai: typeof search.loai === 'string' && KIND_PATTERN.test(search.loai) ? search.loai : undefined,
    lan: asPositiveInt(search.lan),
    loc: search.loc === 'loi' ? 'loi' : undefined,
    trang: page !== undefined && page > 1 ? page : undefined,
  }
}

/** Search params của màn import một loại cố định (G6): như D8, không có `loai`. */
export type FixedKindImportSearch = Omit<ImportSearch, 'loai'>

/** `validateSearch` của `/import-co-hai-quan`: cùng luật với D8, bỏ `loai` (có trên URL cũng không
 *  dùng). Mọi khóa đều được ghi rõ, kể cả undefined. */
export function validateFixedKindImportSearch(search: Record<string, unknown>): FixedKindImportSearch {
  const { lan, loc, trang } = validateImportSearch(search)
  return { lan, loc, trang }
}

function asPositiveInt(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? value : undefined
  if (typeof value === 'string' && POSITIVE_INT_PATTERN.test(value)) {
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : undefined
  }
  return undefined
}
