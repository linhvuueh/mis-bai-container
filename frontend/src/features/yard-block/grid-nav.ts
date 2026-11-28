// Di chuyển bằng bàn phím trong một lưới ARIA row × tier (roving tabindex), hàm thuần dùng chung
// cho mặt cắt bay của D2 (bay-section.tsx) và bộ chọn ô (transfer-picker.tsx). Tier 1 ở dưới, row 1
// bên trái: ↑ lên tier trên, ↓ xuống tier dưới, ←/→ sang row bên cạnh; Home/End về row đầu/cuối của
// tier; Ctrl+Home về ô trên cùng bên trái (row 1, tier cao nhất), Ctrl+End về ô dưới cùng bên phải;
// Enter/Space là chọn. Không ra ngoài lưới. File không import gì (test đơn vị
// tests/unit/grid-nav.test.ts import bằng đường dẫn tương đối).

/** Vị trí một ô (đánh số từ 1). Cùng dạng `CellPosition` của search.ts. */
export interface GridPosition {
  row: number
  tier: number
}

export interface GridSize {
  rows: number
  tiers: number
}

/** Phần của sự kiện phím cần cho việc di chuyển (KeyboardEvent của React có đủ các trường). */
export interface GridKey {
  key: string
  ctrlKey: boolean
  metaKey: boolean
  altKey: boolean
  shiftKey: boolean
}

/** Kết quả của một phím: đi tới ô khác (đã kẹp trong lưới), chọn ô đang đứng, hay không xử lý (để
 *  trình duyệt lo, không `preventDefault`). */
export type GridAction = { kind: 'move'; to: GridPosition } | { kind: 'select' } | null

/** Kẹp vị trí vào lưới (bố cục đổi giữa hai lần tải: con trỏ vẫn ở trong lưới). */
export function clampPosition(position: GridPosition, size: GridSize): GridPosition {
  return {
    row: Math.min(Math.max(position.row, 1), Math.max(size.rows, 1)),
    tier: Math.min(Math.max(position.tier, 1), Math.max(size.tiers, 1)),
  }
}

/** Việc cần làm với phím `event` khi con trỏ đang ở `from`. */
export function gridKeyAction(event: GridKey, from: GridPosition, size: GridSize): GridAction {
  const ctrl = event.ctrlKey || event.metaKey
  // Phím có bổ trợ ngoài Ctrl+Home/End (vd. Alt+mũi tên là Back/Forward) để trình duyệt xử lý.
  if (event.altKey || event.shiftKey || (ctrl && event.key !== 'Home' && event.key !== 'End')) return null
  const at = clampPosition(from, size)
  const move = (to: GridPosition): GridAction => ({ kind: 'move', to: clampPosition(to, size) })
  switch (event.key) {
    case 'ArrowUp':
      return move({ ...at, tier: at.tier + 1 })
    case 'ArrowDown':
      return move({ ...at, tier: at.tier - 1 })
    case 'ArrowLeft':
      return move({ ...at, row: at.row - 1 })
    case 'ArrowRight':
      return move({ ...at, row: at.row + 1 })
    case 'Home':
      return move(ctrl ? { row: 1, tier: size.tiers } : { ...at, row: 1 })
    case 'End':
      return move(ctrl ? { row: size.rows, tier: 1 } : { ...at, row: size.rows })
    case 'Enter':
    case ' ':
      return { kind: 'select' }
    default:
      return null
  }
}
