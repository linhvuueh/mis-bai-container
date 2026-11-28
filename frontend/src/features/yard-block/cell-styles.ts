import type { SectionCell } from '@/features/yard-block/rules'

// Dáng ô theo trạng thái (DESIGN.md bay-cell-occupied, bay-cell-empty, bay-cell-reserved), dùng chung
// cho mặt cắt bay (bay-section.tsx) và bộ chọn ô (transfer-picker.tsx: ô có container và ô giữ chỗ giữ
// dáng này, DESIGN.md slot-picker-cell).
export const CELL_STATE_CLASSES: Record<SectionCell['state'], string> = {
  // Theme tối thêm viền 1px muted (nền ô chỉ hơn panel 1,50:1).
  occupied: 'border border-transparent bg-slot-occupied text-on-dark-fill dark:border-muted-foreground dark:text-ink',
  empty: 'label border border-muted-foreground bg-mist text-muted-foreground',
  reserved: 'label slot-hatch border-[1.5px] border-dashed border-slot-reserved-border text-ink',
}
