import {
  Ban,
  Box,
  CircleArrowRight,
  CircleCheck,
  CirclePause,
  CirclePlay,
  Clock,
  Cpu,
  Diamond,
  OctagonX,
  Snowflake,
  TriangleAlert,
  type LucideIcon,
} from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'

import { cn } from '@/lib/utils'

// Chip trạng thái dùng chung (DESIGN.md Components › Chip, UX-DR9). Hình học ở ba cỡ:
// `default` (chip, máy tính), `field` (chip-field, hiện trường), `compact` (chip-compact, trong
// ô heatmap, có vòng tách 1px màu panel; chỉ dùng với chip nền đặc). Biến thể chỉ mang màu và
// icon; icon lucide luôn ở bên trái chữ. Chữ xuống dòng khi hẹp (min-height, không cắt). Chip
// không phải nút: không hover, không đổi con trỏ. Màu không là tín hiệu duy nhất: luôn có
// chữ và icon.

export type ChipVariant =
  | 'blocked'
  | 'warning'
  | 'success'
  | 'released'
  | 'in-progress'
  | 'pending'
  | 'paused'
  | 'cancelled'
  | 'dg'
  | 'reefer'
  | 'empty'
  | 'source'

export type ChipSize = 'default' | 'field' | 'compact'

interface VariantStyle {
  /** Nền, viền, chữ (viền trong suốt với chip đặc). */
  className: string
  icon: LucideIcon
  /** Màu riêng của icon (hình thoi viền cam của DG). */
  iconClassName?: string
}

const VARIANTS: Record<ChipVariant, VariantStyle> = {
  blocked: { className: 'border-transparent bg-status-blocked text-on-dark-fill', icon: OctagonX },
  warning: { className: 'border-transparent bg-status-warning text-on-status', icon: TriangleAlert },
  success: { className: 'border-transparent bg-status-success text-on-status', icon: CircleCheck },
  released: { className: 'border-status-info bg-transparent text-status-info', icon: CircleArrowRight },
  'in-progress': { className: 'border-transparent bg-status-info text-on-status', icon: CirclePlay },
  pending: { className: 'border-dashed border-status-info bg-transparent text-status-info', icon: Clock },
  // Theme sáng: viền status-warning trùng giá trị status-warning-text; theme tối: viền và chữ
  // cùng status-warning-text-dark (DESIGN.md chip-paused).
  paused: { className: 'border-status-warning-text bg-transparent text-status-warning-text', icon: CirclePause },
  cancelled: { className: 'border-transparent bg-mist text-muted-foreground', icon: Ban },
  dg: {
    className: 'border-cargo-dg-edge bg-cargo-dg text-on-dark-fill',
    icon: Diamond,
    iconClassName: 'text-cargo-dg-mark',
  },
  reefer: { className: 'border-transparent bg-cargo-reefer text-on-status', icon: Snowflake },
  empty: { className: 'border-slate bg-panel text-ink', icon: Box },
  // Icon mặc định là MIP (cpu); Dự phòng (life-buoy) và Thủ công (pen) truyền qua `icon`.
  source: { className: 'border-transparent bg-mist text-slate', icon: Cpu },
}

const SIZES: Record<ChipSize, { chip: string; icon: string }> = {
  // chip: cao tối thiểu 28px, đệm 3px 10px 3px 8px, viền 1,5px, chữ label, icon 15px, cách 6px.
  default: { chip: 'label min-h-7 gap-1.5 border-[1.5px] py-[3px] pr-2.5 pl-2', icon: 'size-[15px]' },
  // chip-field: cao tối thiểu 36px, đệm 4px 12px 4px 10px, chữ label-field, icon 18px.
  field: { chip: 'label-field min-h-9 gap-1.5 border-[1.5px] py-1 pr-3 pl-2.5', icon: 'size-[18px]' },
  // chip-compact: cao tối thiểu 20px, đệm 0 6px, viền 1px, vòng tách 1px panel, icon 13px.
  compact: { chip: 'label min-h-5 gap-1 border px-1.5 ring-1 ring-panel', icon: 'size-[13px]' },
}

type ChipProps = Omit<ComponentProps<'span'>, 'children'> & {
  variant: ChipVariant
  size?: ChipSize
  /** Icon thay cho icon mặc định của biến thể, ví dụ `Check` cho "Xong", `LifeBuoy` cho
   *  nguồn "Dự phòng". */
  icon?: LucideIcon
  children: ReactNode
}

function Chip({ variant, size = 'default', icon, className, children, ...props }: ChipProps) {
  const style = VARIANTS[variant]
  const geometry = SIZES[size]
  const Icon = icon ?? style.icon

  return (
    <span
      data-slot="chip"
      data-variant={variant}
      className={cn(
        'inline-flex max-w-full min-w-0 items-center rounded-full text-left leading-[1.25] [overflow-wrap:anywhere]',
        geometry.chip,
        style.className,
        className,
      )}
      {...props}
    >
      <Icon aria-hidden="true" className={cn('shrink-0', geometry.icon, style.iconClassName)} />
      <span className="min-w-0">{children}</span>
    </span>
  )
}

export { Chip }
export type { ChipProps }
