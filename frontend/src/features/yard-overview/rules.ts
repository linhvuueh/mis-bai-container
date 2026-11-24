import type { TFunction } from 'i18next'

import type { BlockOverviewOut } from '@/client'
import { formatInteger, formatPercent } from '@/lib/format'

// Luật hiển thị của heatmap D1 (UX-DR20, DESIGN.md heatmap-block), hàm thuần: bậc màu theo mức
// lấp đầy, chip loại khu, tên đọc của block. Số liệu do máy chủ tính (GET /api/yard/overview);
// ở đây chỉ chọn bậc và soạn chữ.

/** Ngưỡng dưới (%) của 6 bậc thang xanh thép: 0–20, 20–40, 40–60, 60–80, 80–95, 95–100%
 *  `[GIẢ ĐỊNH: ngưỡng cấu hình được]` (EXPERIENCE.md "Sơ đồ bãi"). */
export const FILL_STEP_FLOORS = [0, 20, 40, 60, 80, 95] as const

export type FillStep = 0 | 1 | 2 | 3 | 4 | 5

export const FILL_STEPS: readonly FillStep[] = [0, 1, 2, 3, 4, 5]

/** Bậc của một mức lấp đầy (%): bậc cao nhất có ngưỡng dưới ≤ mức đó, ví dụ 19,9 → 0, 80 → 4,
 *  95 → 5. */
export function fillStep(percent: number): FillStep {
  let step: FillStep = 0
  for (const candidate of FILL_STEPS) {
    if (percent >= FILL_STEP_FLOORS[candidate]) step = candidate
  }
  return step
}

/** Khoảng % của một bậc (cho chú giải): từ ngưỡng của bậc tới ngưỡng bậc sau, bậc cuối tới 100. */
export function stepRange(step: FillStep): { from: number; to: number } {
  return { from: FILL_STEP_FLOORS[step], to: step === 5 ? 100 : FILL_STEP_FLOORS[step + 1] }
}

/** Lớp màu của ô theo bậc (DESIGN.md heatmap-block): nền bậc; chữ tối ở bậc 0–2, sáng ở bậc 3–5
 *  (theme tối đảo, token ở index.css); bậc 0–2 viền 1px muted; bậc 5 phủ gạch chéo. Chuỗi đầy
 *  đủ để Tailwind thấy lớp. */
export const STEP_CLASSES: Record<FillStep, string> = {
  0: 'border-muted-foreground bg-heatmap-0 text-heatmap-ink-low',
  1: 'border-muted-foreground bg-heatmap-1 text-heatmap-ink-low',
  2: 'border-muted-foreground bg-heatmap-2 text-heatmap-ink-low',
  3: 'border-transparent bg-heatmap-3 text-heatmap-ink-high',
  4: 'border-transparent bg-heatmap-4 text-heatmap-ink-high',
  5: 'heatmap-hatch border-transparent bg-heatmap-5 text-heatmap-ink-high',
}

/** Nhãn loại khu trên ô: khu đặc biệt (Reefer, DG), và "Rỗng" với khu hướng hàng EMPTY. */
export type ZoneChip = 'REEFER' | 'DG' | 'EMPTY'

export function zoneChips(block: Pick<BlockOverviewOut, 'direction' | 'special_zone'>): ZoneChip[] {
  const chips: ZoneChip[] = []
  if (block.special_zone !== 'NONE') chips.push(block.special_zone)
  if (block.direction === 'EMPTY') chips.push('EMPTY')
  return chips
}

/** Có lọc thì block không có container nào khớp bị làm mờ. */
export function isDimmed(block: Pick<BlockOverviewOut, 'matching'>): boolean {
  return block.matching === 0
}

/** Tên đọc của nút block (UX-DR20): "Block F5, lấp đầy 14%, 252/1.800 ô, khu xuất", thêm khu
 *  đặc biệt ("…, khu xuất, Reefer"), có lọc thì thêm "…, 12 container khớp lọc". */
export function blockLabel(t: TFunction, block: BlockOverviewOut): string {
  let label = t('yardOverview.block.name', {
    code: block.code,
    percent: formatPercent(block.fill_percent),
    occupied: formatInteger(block.occupied),
    capacity: formatInteger(block.capacity),
    direction: t(`yardOverview.directionsLower.${block.direction}`),
  })
  if (block.special_zone !== 'NONE') {
    label = t('yardOverview.block.withZone', { label, zone: t(`blocks.zones.${block.special_zone}`) })
  }
  if (block.matching !== null) {
    label = t('yardOverview.block.withMatching', { label, count: formatInteger(block.matching) })
  }
  return label
}

/** Số ô đã dùng trên tổng, ví dụ "252/1.800 ô". */
export function slotsText(t: TFunction, block: Pick<BlockOverviewOut, 'occupied' | 'capacity'>): string {
  return t('yardOverview.block.slots', {
    occupied: formatInteger(block.occupied),
    capacity: formatInteger(block.capacity),
  })
}
