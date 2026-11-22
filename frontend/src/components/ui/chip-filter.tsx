import { ChevronDown, X } from 'lucide-react'
import { Popover } from 'radix-ui'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

// Chip lọc dùng chung (DESIGN.md chip-filter): cao tối thiểu 36px, bo tròn, nền panel, viền
// 1px muted, chữ `body-sm`; nhãn màu slate, giá trị màu mực. Hẹp thì chữ xuống dòng, không
// cắt.
//
// - Chưa có giá trị: chip là nút mở popover (Radix: aria-haspopup, aria-expanded; Esc hoặc
//   bấm ra ngoài thì đóng và trả focus về chip). Nội dung popover do màn truyền vào.
// - Có giá trị: chip hiện "Nhãn: giá trị" và nút xóa riêng 24px (icon x 14px, tên đọc
//   "Xóa lọc <nhãn>: <giá trị>"). Chip lúc này không phải nút.
// Chọn xong thì focus sang nút xóa của chip; xóa xong thì focus về chip. `ChipFilterOption`
// tự đóng popover sau khi chọn; nội dung riêng (form) gọi `useChipFilterDone()`.

interface ChipFilterProps {
  /** Tên bộ lọc, ví dụ "Tác nhân". Cũng là tên đọc của popover. */
  label: string
  /** Giá trị đang lọc (chữ đã dịch); không có là chưa lọc. */
  value?: string
  onClear: () => void
  /** Nội dung popover khi chưa lọc, thường là `ChipFilterOptions`. */
  children: ReactNode
  className?: string
}

/** Đóng popover sau khi đã chọn (focus sẽ sang nút xóa khi giá trị về). */
const ChipFilterDoneContext = createContext<() => void>(() => {})

const CHIP = cn(
  'body-sm inline-flex min-h-9 max-w-full min-w-0 items-center gap-1 rounded-full border border-input bg-panel',
  'text-left leading-[1.25] [overflow-wrap:anywhere]',
)

function ChipFilter({ label, value, onClear, children, className }: ChipFilterProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const clearRef = useRef<HTMLButtonElement>(null)
  // Nơi nhận focus khi giá trị vừa đổi (sau khi router cập nhật URL).
  const focusNext = useRef<'clear' | 'trigger' | null>(null)
  const selected = value !== undefined
  // Chọn xong: đóng popover; khi giá trị về thì focus sang nút xóa.
  const done = useCallback(() => {
    focusNext.current = 'clear'
    setOpen(false)
  }, [])

  useEffect(() => {
    if (selected && focusNext.current === 'clear') {
      focusNext.current = null
      clearRef.current?.focus()
    } else if (!selected && focusNext.current === 'trigger') {
      focusNext.current = null
      triggerRef.current?.focus()
    }
  }, [selected, value])

  if (selected) {
    return (
      <span data-slot="chip-filter" className={cn(CHIP, 'py-1 pr-1 pl-3', className)}>
        <span className="min-w-0">
          <span className="text-slate">{label}:</span> <span className="font-medium text-ink">{value}</span>
        </span>
        <button
          ref={clearRef}
          type="button"
          aria-label={t('chipFilter.clear', { label, value })}
          onClick={() => {
            focusNext.current = 'trigger'
            // Chip có thể nhận giá trị lúc popover còn mở (vd. Back của trình duyệt): đóng hẳn
            // để xóa xong popover không tự mở lại.
            setOpen(false)
            onClear()
          }}
          className={cn(
            'inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-slate',
            'transition-[background-color,color] duration-(--m-out) ease-control hover:bg-mist hover:text-ink hover:duration-(--m-in)',
            'focus-visible:outline-offset-1 motion-reduce:transition-none',
          )}
        >
          <X aria-hidden="true" className="size-3.5" />
        </button>
      </span>
    )
  }

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <button
          ref={triggerRef}
          type="button"
          data-slot="chip-filter"
          className={cn(
            CHIP,
            'cursor-pointer py-1 pr-2.5 pl-3 text-slate',
            'transition-[background-color,color] duration-(--m-out) ease-control hover:bg-mist hover:text-ink hover:duration-(--m-in)',
            'data-[state=open]:bg-mist data-[state=open]:text-ink motion-reduce:transition-none',
            className,
          )}
        >
          <span className="min-w-0">{label}</span>
          <ChevronDown aria-hidden="true" className="size-4 shrink-0" />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="start"
          sideOffset={6}
          collisionPadding={16}
          aria-label={label}
          // Popover phẳng: nền panel, viền 1px ash, không bóng (DESIGN.md Elevation).
          className="z-30 w-72 max-w-[calc(100vw-2rem)] rounded-md border border-ash bg-panel p-1 text-ink outline-none"
        >
          <ChipFilterDoneContext value={done}>{children}</ChipFilterDoneContext>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

/** Danh sách lựa chọn trong popover của chip: mỗi mục là một nút cao 44px. */
function ChipFilterOptions({ children }: { children: ReactNode }) {
  return <ul className="flex flex-col">{children}</ul>
}

/** Hàm đóng popover của chip đang chứa nội dung này; gọi sau khi đã áp dụng lựa chọn. */
function useChipFilterDone(): () => void {
  return useContext(ChipFilterDoneContext)
}

/** Một lựa chọn trong popover: bấm thì gọi `onSelect` rồi đóng popover. */
function ChipFilterOption({ children, onSelect }: { children: ReactNode; onSelect: () => void }) {
  const done = useChipFilterDone()

  return (
    <li>
      <button
        type="button"
        onClick={() => {
          onSelect()
          done()
        }}
        className={cn(
          'flex min-h-11 w-full cursor-pointer items-center rounded-sm px-3 text-left text-sm leading-[1.25] font-medium',
          'transition-[background-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in)',
          // Vòng focus vẽ vào trong mục để không chạm viền popover.
          'focus-visible:-outline-offset-2 motion-reduce:transition-none',
        )}
      >
        {children}
      </button>
    </li>
  )
}

export { ChipFilter, ChipFilterOption, ChipFilterOptions, useChipFilterDone }
