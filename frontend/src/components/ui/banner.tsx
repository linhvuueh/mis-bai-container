import { CircleCheck, Info, OctagonX, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { ComponentProps, ReactNode, Ref } from 'react'

import { cn } from '@/lib/utils'

// Dải trạng thái dùng chung (DESIGN.md banner-blocked, banner-success, banner-warning,
// banner-info; UX-DR11). Bản đầy đủ: lưới hai cột (icon 26px nét 2,2 và chữ), đệm 14px 16px,
// bo 16px, nền màu trạng thái đặc, dòng đầu `banner-title`, lý do Inter 500 16px. Bản gọn
// (chỉ banner-info): bo 12px, đệm 8px 12px, icon 20px, chữ `body` (máy tính) hoặc
// `body-field` (hiện trường). Dải chặn (blocked) là `role="alert"`, còn lại `role="status"`.
// Không tự ẩn.
//
// Mặc định dải không chứa nút. Khi buộc phải đặt (ví dụ mật khẩu tạm của D11), dùng
// `BannerButton` trong `actions`: nút viền cùng màu chữ của dải, vòng focus hai lớp (2px
// on-status sát nút, 2px mực bên ngoài).

type BannerVariant = 'blocked' | 'success' | 'warning' | 'info'

const VARIANTS: Record<BannerVariant, { className: string; icon: LucideIcon }> = {
  // Biến --banner-bg/--banner-on cho nút trong dải (hover đảo màu, vòng focus trong).
  blocked: {
    className: '[--banner-bg:var(--c-status-blocked)] [--banner-on:var(--c-on-dark-fill)]',
    icon: OctagonX,
  },
  success: {
    className: '[--banner-bg:var(--c-status-success)] [--banner-on:var(--c-on-status)]',
    icon: CircleCheck,
  },
  warning: {
    className: '[--banner-bg:var(--c-status-warning)] [--banner-on:var(--c-on-status)]',
    icon: TriangleAlert,
  },
  info: {
    className: '[--banner-bg:var(--c-status-info)] [--banner-on:var(--c-on-status)]',
    icon: Info,
  },
}

type BannerProps = Omit<ComponentProps<'div'>, 'title' | 'role'> & {
  /** Dòng đầu (`banner-title`). */
  title?: ReactNode
  /** Nút trong dải (`BannerButton`), đặt dưới chữ. */
  actions?: ReactNode
  /** false: dải không mang `role` (không tự đọc), khi màn đã có một vùng `aria-live` riêng đọc đúng
   *  một câu cho mỗi lần đổi trạng thái (cabin R1). Mặc định true. */
  announce?: boolean
  children?: ReactNode
  ref?: Ref<HTMLDivElement>
} & (
    | {
        variant: 'info'
        /** Bản gọn của banner-info. */
        compact?: boolean
        /** Bản gọn ở màn hiện trường: chữ `body-field`. */
        field?: boolean
      }
    | { variant: Exclude<BannerVariant, 'info'>; compact?: never; field?: never }
  )

function Banner({
  variant,
  title,
  actions,
  announce = true,
  compact = false,
  field = false,
  className,
  children,
  ...props
}: BannerProps) {
  const style = VARIANTS[variant]
  const Icon = style.icon

  return (
    <div
      role={announce ? (variant === 'blocked' ? 'alert' : 'status') : undefined}
      data-slot="banner"
      data-variant={variant}
      className={cn(
        'grid grid-cols-[auto_minmax(0,1fr)] bg-(--banner-bg) text-(--banner-on)',
        compact ? 'gap-x-2 rounded-lg px-3 py-2' : 'gap-x-3 rounded-xl px-4 py-3.5',
        style.className,
        className,
      )}
      {...props}
    >
      <Icon aria-hidden="true" strokeWidth={2.2} className={compact ? 'mt-0.5 size-5' : 'size-[26px]'} />
      <div className="flex min-w-0 flex-col">
        {title && <p className="banner-title text-balance break-words">{title}</p>}
        {children && (
          <div
            className={cn(
              'text-pretty break-words',
              compact ? (field ? 'body-field' : 'body') : 'text-base leading-normal font-medium',
            )}
          >
            {children}
          </div>
        )}
        {actions && <div className="mt-3 flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  )
}

/** Nút trong dải: viền 1,5px và chữ cùng màu chữ của dải, cao 44px, bo 8px; hover đảo màu
 *  (nền màu chữ, chữ màu nền dải). Vòng focus hai lớp. */
function BannerButton({ className, type = 'button', ...props }: ComponentProps<'button'>) {
  return (
    <button
      type={type}
      data-slot="banner-button"
      className={cn(
        'inline-flex h-11 shrink-0 cursor-pointer items-center justify-center gap-2 rounded-md border-[1.5px] border-current px-4',
        'text-base leading-[1.25] font-medium whitespace-nowrap select-none',
        'transition-[background-color,color,translate,scale] duration-(--m-out) ease-control hover:duration-(--m-in)',
        'hover:bg-(--banner-on) hover:text-(--banner-bg)',
        'active:translate-y-px active:scale-[0.985] active:duration-(--m-press)',
        'motion-reduce:transition-none motion-reduce:active:translate-none motion-reduce:active:scale-100',
        // Vòng focus hai lớp: 2px on-status sát nút (vòng tách, không phải bóng), 2px mực ngoài.
        'focus-visible:shadow-[0_0_0_2px_var(--banner-on)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink',
        '[&_svg]:pointer-events-none [&_svg]:size-5 [&_svg]:shrink-0',
        className,
      )}
      {...props}
    />
  )
}

export { Banner, BannerButton }
export type { BannerProps, BannerVariant }
