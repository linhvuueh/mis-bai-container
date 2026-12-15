// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/transfer-picker.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type { SlotIssueOut, SlotState, TransferSlotOut, TransferSlotsOut } from '../../client/types.gen.ts'
import type { GridPosition } from './grid-nav.ts'

// Luật hiển thị của bộ chọn ô "Dời container" ở D2 (FR-10, UX-DR23, UX-DR30; story 4.3 phần B), hàm
// thuần: dựng lưới một bay từ GET /api/work-orders/transfer-slots, nhãn ngắn của ô không đạt, tên đọc
// của ô, dòng lý do. Ô nào đạt, vì sao không đạt là việc của máy chủ (`eligible`, `violations`); client
// không tự tính HC, ở đây chỉ sắp chỗ và soạn chữ. Máy chủ kiểm lại lúc tạo lệnh.

/** Block và bay đang xem trong bộ chọn. */
export interface PickerView {
  block: string
  bay: number
}

/** Một ô của lưới bộ chọn. `MISSING`: máy chủ không trả ô này (chốt phòng thủ), coi như không đạt. */
export interface PickerCell {
  at: GridPosition
  /** Mã ô, ví dụ F6-12-3-1. */
  code: string
  state: SlotState | 'MISSING'
  eligible: boolean
  violations: SlotIssueOut[]
  /** Câu cảnh báo của máy chủ khi chọn ô này (vẫn chọn được); không có thì null. */
  warning: string | null
}

export interface PickerGrid {
  block: string
  bay: number
  rows: number
  /** Số tier vẽ: số tier của bố cục (`tiers`), không phải giới hạn tier; ô vượt giới hạn không đạt
   *  (HC-3) theo máy chủ. */
  tiers: number
  /** `grid[tier - 1][row - 1]`. */
  grid: PickerCell[][]
}

const HC_CODE = /^HC-\d+$/

/** Một bay đã đánh giá, phần lưới đọc (không cần container): TransferSlotsOut của D2, TargetSlotsOut của D5 hay
 *  PlanItemSlotsOut của dòng kế hoạch tàu (D3). */
export type PickerBay = Omit<TransferSlotsOut, 'container'>

/** Lưới `rows` × `tiers` của bay đang xem. Dữ liệu của block/bay khác (lần tải trước còn hiện trong
 *  lúc tải khóa mới) thì null: không vẽ. Ô dựng theo row-tier của từng mục, không theo thứ tự mảng;
 *  mục khác block/bay hay ngoài lưới bị bỏ, trùng ô thì giữ mục đầu; ô không có mục nào là `MISSING`. */
export function buildPickerGrid(data: PickerBay, view: PickerView): PickerGrid | null {
  const block = data.block_code
  if (block.toUpperCase() !== view.block.toUpperCase() || data.bay !== view.bay) return null
  const { rows, tiers } = data
  const slots = new Map<string, TransferSlotOut>()
  for (const item of data.slots) {
    const { slot } = item
    const inside =
      slot.block_code === block &&
      slot.bay === data.bay &&
      slot.row >= 1 &&
      slot.row <= rows &&
      slot.tier >= 1 &&
      slot.tier <= tiers
    const key = `${slot.row}-${slot.tier}`
    if (inside && !slots.has(key)) slots.set(key, item)
  }

  const grid: PickerCell[][] = Array.from({ length: tiers }, () => [])
  for (let tier = 1; tier <= tiers; tier += 1) {
    for (let row = 1; row <= rows; row += 1) {
      const at = { row, tier }
      const item = slots.get(`${row}-${tier}`)
      grid[tier - 1][row - 1] = item
        ? pickerCellOf(item)
        : { at, code: `${block}-${data.bay}-${row}-${tier}`, state: 'MISSING', eligible: false, violations: [], warning: null }
    }
  }
  return { block, bay: data.bay, rows, tiers, grid }
}

/** Ô của bộ chọn từ một đánh giá của máy chủ (một ô của bay, hay kết quả "Kiểm" mã ô gõ tay). */
export function pickerCellOf(item: TransferSlotOut): PickerCell {
  const { slot } = item
  return {
    at: { row: slot.row, tier: slot.tier },
    code: slot.code,
    state: item.state,
    eligible: item.eligible,
    violations: item.violations,
    warning: item.warning ?? null,
  }
}

export function pickerCellAt(grid: PickerGrid, { row, tier }: GridPosition): PickerCell {
  return grid.grid[tier - 1][row - 1]
}

/** Chữ ngắn cho ô không đạt (chữ trên ô; lý do đầy đủ hiện trong panel). */
export interface ShortLabels {
  /** Ô container đang nằm (`SOURCE`), ví dụ "Nguồn". */
  source: string
  /** Ô phía dưới giữ chỗ cho lệnh đang tạm dừng (`ORDER_BLOCKED`), ví dụ "Chặn". */
  orderBlocked: string
  /** Không có lý do đọc được (ô thiếu, mã lạ), ví dụ "—". */
  unknown: string
}

/** Nhãn ngắn của ô không đạt: ô nguồn và `ORDER_BLOCKED` có nhãn riêng, còn lại là mã HC đầu tiên
 *  (máy chủ sắp theo số tăng), vd. `HC-4`. Ô đạt thì null. */
export function shortLabel(cell: PickerCell, labels: ShortLabels): string | null {
  if (cell.eligible) return null
  if (cell.state === 'SOURCE' || cell.violations.some((issue) => issue.code === 'SOURCE')) return labels.source
  const hc = cell.violations.find((issue) => HC_CODE.test(issue.code))
  if (hc) return hc.code
  if (cell.violations.some((issue) => issue.code === 'ORDER_BLOCKED')) return labels.orderBlocked
  return labels.unknown
}

/** Một dòng của danh sách vi phạm (409 `HC_VIOLATION`, lý do của ô): gồm mã và câu. Câu của nhân HC
 *  đã có mã ("Vi phạm HC-5: …") thì giữ nguyên; thiếu mã thì thêm "HC-5: " phía trước. */
export function violationLine(issue: SlotIssueOut): string {
  if (!HC_CODE.test(issue.code) || issue.message.includes(issue.code)) return issue.message
  return `${issue.code}: ${issue.message}`
}

/** Chữ dùng trong tên đọc của ô. */
export interface NameWords {
  empty: string
  occupied: string
  reserved: string
  ineligible: string
  selected: string
  /** Lý do khi máy chủ không trả lý do (ô thiếu, ô không đạt mà danh sách rỗng); dùng ở `reasonLines`. */
  noReason: string
}

/** Các dòng lý do đầy đủ của ô không đạt (hiện trong panel khi ô được focus hoặc bấm). */
export function reasonLines(cell: PickerCell, noReason: string): string[] {
  if (cell.eligible) return []
  return cell.violations.length > 0 ? cell.violations.map(violationLine) : [noReason]
}

/** Tên đọc ngắn của ô: "F6-12-3-1, Trống"; "F6-12-3-2, không đạt HC-2"; ô có container, ô giữ chỗ
 *  thêm trạng thái ("F6-12-1-1, Có container, không đạt HC-1"); ô nguồn, ô phụ thuộc lệnh tạm dừng dùng
 *  nhãn ngắn ("không đạt Nguồn", "không đạt Chặn"). Lý do đầy đủ không nằm trong tên: chúng ở dòng lý do
 *  của panel, nối bằng `aria-describedby` (không đọc hai lần). Đang chọn thì thêm ", đang chọn". */
export function pickerCellName(cell: PickerCell, words: NameWords, labels: ShortLabels, selected: boolean): string {
  const parts = [cell.code]
  if (cell.state === 'OCCUPIED') parts.push(words.occupied)
  if (cell.state === 'RESERVED') parts.push(words.reserved)
  if (cell.eligible) {
    if (cell.state === 'EMPTY') parts.push(words.empty)
  } else {
    const short = shortLabel(cell, labels)
    parts.push(short && short !== labels.unknown ? `${words.ineligible} ${short}` : words.ineligible)
  }
  if (selected) parts.push(words.selected)
  return parts.join(', ')
}
