import { Info } from 'lucide-react'
import { Popover } from 'radix-ui'

import { cn } from '@/lib/utils'

// Nút "Định nghĩa" mở popover chứa câu định nghĩa của một số liệu (S1, sau này S2; UX-DR64: định nghĩa
// xem được bằng cả chuột lẫn bàn phím). Dựa trên Radix Popover như chip-filter.tsx: nút là phần tử
// <button> thật (Enter/Space mở, aria-haspopup, aria-expanded), Esc hoặc bấm ra ngoài thì đóng và focus
// về nút. Popover phẳng: nền panel, viền 1px ash, không bóng (DESIGN.md Elevation); chữ `body-sm`, dòng
// tối đa ~65 ký tự.

interface DefinitionPopoverProps {
  /** Chữ của nút, ví dụ "Định nghĩa". */
  label: string
  /** Tên số liệu, ghép vào tên đọc của nút và của popover ("Định nghĩa: Tỷ lệ đảo chuyển"). */
  subject: string
  /** Câu định nghĩa (của máy chủ). */
  definition: string
  className?: string
}

export function DefinitionPopover({ label, subject, definition, className }: DefinitionPopoverProps) {
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          aria-label={`${label}: ${subject}`}
          data-slot="definition-trigger"
          className={cn(
            'label inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-sm px-1.5 text-slate',
            'underline decoration-1 underline-offset-3 hover:text-ink hover:decoration-2',
            'transition-[color] duration-(--m-out) ease-control hover:duration-(--m-in) motion-reduce:transition-none',
            'data-[state=open]:text-ink',
            className,
          )}
        >
          <Info aria-hidden="true" className="size-3.5 shrink-0" />
          {label}
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="start"
          sideOffset={6}
          collisionPadding={16}
          aria-label={`${label}: ${subject}`}
          data-slot="definition-popover"
          className="body-sm z-30 w-80 max-w-[calc(100vw-2rem)] rounded-md border border-ash bg-panel p-3 text-pretty text-ink outline-none"
        >
          <p className="label mb-1 font-semibold text-slate">{subject}</p>
          <p>{definition}</p>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
