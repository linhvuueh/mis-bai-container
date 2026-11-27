// Đường dẫn tương đối, chỉ hàm thuần: test đơn vị (tests/unit/decided.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.

// Màn "Đã xử lý" của GATE (/da-xu-ly, story 3.2 phần D): bộ lọc "Tất cả" (mặc định) / "Của tôi" nằm
// trong search param `?loc=cua-toi`. Giá trị khác của `loc` coi như "Tất cả" (bỏ khỏi URL).

/** Giá trị search param của lọc "Của tôi". */
export const MINE_FILTER = 'cua-toi'

export interface DecidedSearch {
  loc?: typeof MINE_FILTER
}

/** `validateSearch` của route /da-xu-ly. */
export function validateDecidedSearch(search: Record<string, unknown>): DecidedSearch {
  return { loc: search.loc === MINE_FILTER ? MINE_FILTER : undefined }
}
