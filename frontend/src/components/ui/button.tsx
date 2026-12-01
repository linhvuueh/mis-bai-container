import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { Slot } from 'radix-ui'

import { cn } from '@/lib/utils'

// Hai kiểu nút duy nhất của mỗi màn (DESIGN.md button-primary, button-secondary), ba cỡ:
// app 44px, landing 48px, trong hàng bảng (32px từ 1024px, 44px dưới 1024px). Màn hiện trường
// có thêm cỡ `field-primary`, `field` và kiểu `exception`, dùng qua
// src/components/ui/field-actions.tsx (UX-DR6).
// Hover của Tailwind v4 chỉ áp khi thiết bị có (hover: hover). Nhấn: lún 1px, thu 0,985.
// Vô hiệu dùng aria-disabled (vẫn nhận focus, đọc được lý do) thay cho `disabled`.
const buttonVariants = cva(
  [
    'inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 rounded-md',
    'text-base leading-[1.25] font-medium whitespace-nowrap select-none',
    'transition-[background-color,border-color,color,translate,scale] duration-(--m-out) ease-control',
    'hover:duration-(--m-in) active:translate-y-px active:scale-[0.985] active:duration-(--m-press)',
    'motion-reduce:transition-none motion-reduce:active:translate-none motion-reduce:active:scale-100',
    "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-5",
    // Chờ điều kiện (aria-disabled): không nhận bấm, không lún.
    'aria-disabled:cursor-not-allowed aria-disabled:active:translate-none aria-disabled:active:scale-100',
    // Đang gửi (aria-busy): giữ màu và cỡ, chỉ đổi chữ và con trỏ.
    'aria-busy:cursor-progress',
  ],
  {
    variants: {
      variant: {
        primary: [
          'bg-primary text-primary-foreground hover:bg-primary-hover',
          'aria-disabled:not-aria-busy:bg-ash aria-disabled:not-aria-busy:text-slate',
          'aria-busy:hover:bg-primary',
        ],
        secondary: [
          'border-[1.5px] border-slate bg-transparent text-slate hover:border-ink hover:text-ink',
          // Nút đang mở khối của nó (aria-expanded): viền và chữ màu mực.
          'aria-expanded:border-ink aria-expanded:text-ink',
          'aria-disabled:not-aria-busy:border-ash aria-disabled:not-aria-busy:text-slate',
          'aria-busy:hover:border-slate aria-busy:hover:text-slate',
        ],
        // Nút ngoại lệ hiện trường (DESIGN.md button-field-exception): nền trong, viền 2px và chữ
        // cùng màu status-blocked-text (theme tối tự đổi theo token). Dùng với cỡ `field`, qua
        // src/components/ui/field-actions.tsx; R1 máy tính (hàng nút `inline`) dùng cỡ app `default`.
        exception: [
          'border-2 border-status-blocked-text bg-transparent text-status-blocked-text',
          'aria-disabled:not-aria-busy:border-ash aria-disabled:not-aria-busy:text-slate',
        ],
      },
      size: {
        // App: cao 44px (spacing.touch-min); landing và C2: 48px (spacing.12).
        default: 'h-11 px-6',
        landing: 'h-12 px-6',
        // Nút trong hàng bảng (mockup ke-hoach-tau.html `.btn--row`): từ 1024px cao 32px, chữ
        // 14px, để nhiều nút vừa cột thao tác của hàng 40px; dưới 1024px (màn chạm) cao 44px như
        // cỡ app (spacing.touch-min).
        row: 'h-8 px-3 text-sm max-lg:h-11',
        // Hiện trường (DESIGN.md button-field-primary, button-field-exception), rộng hết khung, bo
        // 12px, chữ 600, xuống dòng khi chữ dài ở 320px: nút chính 56px chữ 17px
        // (spacing.touch-field-primary, body-field); nút ngoại lệ 48px chữ 16px (spacing.touch-field).
        'field-primary': 'h-auto min-h-14 w-full rounded-lg px-4 py-2 text-[17px] font-semibold whitespace-normal',
        field: 'h-auto min-h-12 w-full rounded-lg px-4 py-2 font-semibold whitespace-normal',
      },
    },
    compoundVariants: [{ variant: 'secondary', size: ['default', 'landing'], class: 'px-4' }],
    defaultVariants: {
      variant: 'primary',
      size: 'default',
    },
  },
)

type ButtonProps = Omit<React.ComponentProps<'button'>, 'disabled'> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean
    /** Đang chờ máy chủ: giữ nguyên cỡ nút, đặt aria-disabled + aria-busy, chặn bấm lặp.
     *  Chữ của nút (tên thao tác đang chạy, ví dụ "Đang đăng nhập…") do nơi gọi truyền. */
    pending?: boolean
  }

function Button({
  className,
  variant,
  size,
  asChild = false,
  pending = false,
  onClick,
  ...props
}: ButtonProps) {
  const Comp = asChild ? Slot.Root : 'button'
  const ariaDisabled = pending || props['aria-disabled'] === true || props['aria-disabled'] === 'true'

  return (
    <Comp
      data-slot="button"
      data-variant={variant ?? 'primary'}
      data-size={size ?? 'default'}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
      aria-disabled={ariaDisabled || undefined}
      aria-busy={pending || undefined}
      onClick={(event: React.MouseEvent<HTMLButtonElement>) => {
        // aria-disabled không chặn sự kiện như `disabled`: chặn ở đây, kể cả gửi form.
        if (ariaDisabled) {
          event.preventDefault()
          return
        }
        onClick?.(event)
      }}
    />
  )
}

export { Button, buttonVariants }
export type { ButtonProps }
