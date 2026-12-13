// Cấu trúc trang landing (C1, story 9.1; bảng 8 cảnh ở epic-9-context và EXPERIENCE.md "Landing:
// câu chuyện 8 cảnh"). Chỉ dữ liệu thuần, không import React hay alias `@/`, để test đơn vị
// (`node --test`) đọc được. Chữ nằm ở src/i18n/vi/landing.json.

/** Neo của từng cảnh 0–7, theo thứ tự DOM (cũng là thứ tự nhìn). Cảnh 0 còn có neo `#bai` ở
 *  thẻ "Bãi tham chiếu"; cảnh 1 là đầu `#quy-trinh`, cảnh 4 là đầu `#ha-bai`. */
export const SCENE_IDS = [
  'ix',
  'quy-trinh',
  'quy-trinh-2',
  'quy-trinh-3',
  'ha-bai',
  'ha-bai-2',
  'ha-bai-3',
  'nhat-ky',
] as const

export const SCENE_COUNT = SCENE_IDS.length

/** Neo thẻ "Bãi tham chiếu" trong cảnh 0. */
export const PORT_CARD_ID = 'bai'

/** Neo khối "Vào hệ thống". */
export const ENTRY_ID = 'dang-nhap'

/** Mục điều hướng giữa trang, theo đúng thứ tự Bãi, Quy trình, Nhật ký. Nav trên và footer
 *  cùng đọc danh sách này. `key` là khóa dịch trong `landing.nav`. */
export const NAV_ITEMS = [
  { id: PORT_CARD_ID, key: 'bai' },
  { id: 'quy-trinh', key: 'quyTrinh' },
  { id: 'nhat-ky', key: 'nhatKy' },
] as const

/** Cảnh 1–3: thẻ chữ và thiết bị mô phỏng (story 9.2, flow-block.tsx) trong `card-top-arc`. */
export const DEVICE_SCENES: readonly number[] = [1, 2, 3]

/** Cảnh có ảnh khung cuối ở bản tĩnh `.no-stage` (story 9.4 điền ảnh). */
export const FINAL_FRAME_SCENES: readonly number[] = [0, 4, 5, 6, 7]

/** Cảnh 4–7 (hạ bãi, bị giữ, xếp tàu, nhật ký): thẻ chữ trên sân khấu. */
export const YARD_SCENES: readonly number[] = [4, 5, 6, 7]

/** Số dòng nhật ký của cảnh 7. */
export const LOG_LINE_COUNT = 10

/** Hai lối vào C2 của khối "Vào hệ thống": giá trị `loi-vao` mà /dang-nhap đọc. */
export const ENTRIES = [
  { key: 'customer', entry: 'khach-hang' },
  { key: 'staff', entry: 'noi-bo' },
] as const

/** Bộ đếm trang trí "00 / 07" (aria-hidden): cảnh đang hiện trên chỉ số cảnh cuối. Chưa có
 *  cảnh nào hiện (đầu trang hay đã qua cảnh 7) thì giữ "00". */
export function stepCounter(active: number, count: number = SCENE_COUNT): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${pad(Math.max(0, active))} / ${pad(count - 1)}`
}

/** id tiêu đề của cảnh, làm tên vùng (`aria-labelledby`) của section. */
export function sceneTitleId(index: number): string {
  return `canh-${index}-tieu-de`
}

/** Neo mở thẳng được bằng URL (`/#nhat-ky`…): khi landing mở, trang tới neo đó như bấm link. */
const DEEP_LINK_IDS: readonly string[] = [SCENE_IDS[0], PORT_CARD_ID, 'quy-trinh', 'ha-bai', 'nhat-ky', ENTRY_ID]

/** Neo landing trong `location.hash`, hoặc null nếu hash không phải neo của landing. */
export function deepLinkTarget(hash: string): string | null {
  let id = hash.startsWith('#') ? hash.slice(1) : hash
  try {
    id = decodeURIComponent(id)
  } catch {
    return null
  }
  return DEEP_LINK_IDS.includes(id) ? id : null
}
