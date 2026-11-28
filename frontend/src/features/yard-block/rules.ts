import type { TFunction } from 'i18next'

import type { BayCellOut, BayFillOut, CellContainerOut, CellOrderOut, PositionOut, YardBayOut } from '@/client'
import type { CellPosition } from '@/features/yard-block/search'
import { formatInteger, formatPercent } from '@/lib/format'

// Luật hiển thị của D2 (UX-DR21, UX-DR22, UX-DR53), hàm thuần: tên đọc của bay và của ô, dựng
// lưới mặt cắt từ các claim máy chủ trả (kèm chốt phòng thủ: không vẽ container lơ lửng hay hai
// container một ô), điều kiện xếp/giao cần hiện cho một container. Số liệu do máy chủ tính; ở
// đây chỉ sắp chỗ và soạn chữ.

/** Tên đọc của một bay trên dải: "Bay 31, lấp đầy 91,6%, 2 ô giữ chỗ" (không có ô giữ chỗ thì
 *  bỏ vế sau). */
export function bayLabel(t: TFunction, bay: BayFillOut): string {
  const label = t('yardBlock.strip.bay', { bay: bay.bay, percent: formatPercent(bay.fill_percent) })
  return bay.reserved > 0 ? t('yardBlock.strip.withReserved', { label, count: formatInteger(bay.reserved) }) : label
}

/** Mã ô block-bay-row-tier, ví dụ F5-31-2-3, cho ô không có claim (ô có claim dùng `slot.code`
 *  máy chủ trả). Cùng dạng với `common.Slot` của máy chủ. */
export function slotCode(block: string, bay: number, { row, tier }: CellPosition): string {
  return `${block}-${bay}-${row}-${tier}`
}

interface CellBase {
  at: CellPosition
  /** Mã ô, ví dụ F5-31-2-3. */
  code: string
}

/** Một ô của lưới mặt cắt, theo trạng thái sẽ vẽ. */
export type SectionCell =
  | (CellBase & { state: 'empty' })
  | (CellBase & {
      state: 'occupied'
      container: CellContainerOut | null
      source: PositionOut | null
      /** Có container ở tier cao hơn cùng row: chưa dời được (máy chủ tính). */
      buried: boolean
      /** Lệnh đang hoạt động của container trong ô; không có thì null. */
      activeOrder: CellOrderOut | null
    })
  | (CellBase & {
      state: 'reserved'
      holderOrderId: number | null
      /** Mã lệnh giữ ô (vd. L-000012); không có thì null. */
      holderOrderCode: string | null
      container: CellContainerOut | null
    })

/** Một claim bị bỏ khi dựng lưới: trùng ô đã có claim, nằm ngoài lưới (hoặc khác block/bay), hay
 *  container lơ lửng (ô ngay dưới không có container). */
export interface SectionProblem {
  kind: 'duplicate' | 'outside' | 'floating'
  code: string
}

export interface Section {
  rows: number
  /** Số tier vẽ: giới hạn tier của bố cục. */
  tiers: number
  /** `grid[tier - 1][row - 1]`. */
  grid: SectionCell[][]
  problems: SectionProblem[]
}

/** Dựng lưới `rows` × `tier_limit` từ `cells`. Claim trùng ô (giữ claim đầu), ngoài lưới hay
 *  khác block/bay thì bỏ qua. Container OCCUPIED mà ô ngay dưới không có container OCCUPIED (đã
 *  dựng, nên cả chồng phía trên một ô trống đều lơ lửng) thì không vẽ: ô hiện "Trống". Mỗi claim
 *  bị bỏ là một mục trong `problems` (màn ghi lỗi console và hiện banner). API vốn không trả dữ
 *  liệu như vậy; đây là chốt phòng thủ. */
export function buildSection(bay: YardBayOut): Section {
  const rows = bay.rows
  const tiers = bay.tier_limit
  const problems: SectionProblem[] = []
  const claims = new Map<string, BayCellOut>()

  for (const cell of bay.cells) {
    const { slot } = cell
    const inside =
      slot.block_code === bay.block.code &&
      slot.bay === bay.bay &&
      slot.row >= 1 &&
      slot.row <= rows &&
      slot.tier >= 1 &&
      slot.tier <= tiers
    if (!inside) {
      problems.push({ kind: 'outside', code: slot.code })
      continue
    }
    const key = `${slot.row}-${slot.tier}`
    if (claims.has(key)) {
      problems.push({ kind: 'duplicate', code: slot.code })
      continue
    }
    claims.set(key, cell)
  }

  const grid: SectionCell[][] = Array.from({ length: tiers }, () => [])
  for (let row = 1; row <= rows; row += 1) {
    for (let tier = 1; tier <= tiers; tier += 1) {
      const at = { row, tier }
      const claim = claims.get(`${row}-${tier}`)
      const code = claim?.slot.code ?? slotCode(bay.block.code, bay.bay, at)
      let cell: SectionCell = { state: 'empty', at, code }
      if (claim?.kind === 'RESERVED') {
        cell = {
          state: 'reserved',
          at,
          code,
          holderOrderId: claim.holder_order_id,
          holderOrderCode: claim.holder_order_code,
          container: claim.container,
        }
      } else if (claim?.kind === 'OCCUPIED') {
        const below = tier === 1 ? null : grid[tier - 2][row - 1]
        if (below && below.state !== 'occupied') {
          problems.push({ kind: 'floating', code })
        } else {
          cell = {
            state: 'occupied',
            at,
            code,
            container: claim.container,
            source: claim.position,
            buried: claim.buried,
            activeOrder: claim.active_order,
          }
        }
      }
      grid[tier - 1][row - 1] = cell
    }
  }

  return { rows, tiers, grid, problems }
}

export function cellAt(section: Section, { row, tier }: CellPosition): SectionCell {
  return section.grid[tier - 1][row - 1]
}

/** Số ô có container và số ô giữ chỗ của lưới đã dựng. */
export function sectionCounts(section: Section): { occupied: number; reserved: number; capacity: number } {
  let occupied = 0
  let reserved = 0
  for (const line of section.grid) {
    for (const cell of line) {
      if (cell.state === 'occupied') occupied += 1
      if (cell.state === 'reserved') reserved += 1
    }
  }
  return { occupied, reserved, capacity: section.rows * section.tiers }
}

/** Tên đọc của ô: "F5-31-2-3, TCXU 075954 3, Bị giữ, Cảnh báo: Sai seal, đang chọn"; ô trống
 *  "F5-31-2-3, Trống"; ô giữ chỗ "F5-31-2-3, Giữ chỗ" (có lượt được giữ chỗ thì thêm số container). */
export function cellLabel(t: TFunction, cell: SectionCell, selected: boolean): string {
  const parts = [cell.code]
  if (cell.state === 'empty') parts.push(t('yardBlock.section.empty'))
  if (cell.state === 'reserved') {
    parts.push(t('yardBlock.section.reserved'))
    if (cell.container) parts.push(cell.container.number_display)
  }
  if (cell.state === 'occupied') {
    const container = cell.container
    if (container) {
      parts.push(container.number_display)
      if (container.held) parts.push(t('yardBlock.section.held'))
      for (const alert of container.open_alerts) {
        parts.push(
          t('yardBlock.section.alert', { name: t(`yardBlock.alertKinds.${alert.kind}`, { defaultValue: alert.kind }) }),
        )
      }
    } else {
      parts.push(t('yardBlock.section.occupied'))
    }
  }
  if (selected) parts.push(t('yardBlock.section.selected'))
  return parts.join(', ')
}

/** Sáu chữ số sê-ri hiện trên ô (máy chủ trả `serial`; thiếu thì cắt từ số container). */
export function serialOf(container: CellContainerOut): string {
  return container.serial ?? container.number.slice(4, 10)
}

/** Điều kiện cần hiện của container: hàng xuất xét "xếp", hàng nhập và rỗng xét "giao" (cùng luật
 *  "bị giữ" của máy chủ, `held`). */
export function conditionOf(container: CellContainerOut): { kind: 'load' | 'deliver'; ok: boolean } {
  return container.direction === 'EXPORT'
    ? { kind: 'load', ok: container.load_eligible }
    : { kind: 'deliver', ok: container.deliver_eligible }
}
