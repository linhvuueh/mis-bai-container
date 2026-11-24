import { Check } from 'lucide-react'
import { useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { cellAt, cellLabel, serialOf, type Section, type SectionCell } from '@/features/yard-block/rules'
import { cellParam, type CellPosition } from '@/features/yard-block/search'
import { cn } from '@/lib/utils'

// Mặt cắt bay của cấp 3 D2 (UX-DR22, DESIGN.md bay-cell-*, cell-badge-*): lưới row × tier theo bố
// cục, tier 1 ở dưới, row 1 bên trái, một hướng nhìn cố định ("Nhìn từ phía cầu tàu") cho mọi mặt
// cắt. Cột trục 36px, mỗi row 64–96px, cách 6px; ô cao 58px, bo 8px.
//
// ARIA `grid`: hàng đầu là nhãn R1…R6 (`columnheader`, đứng trước các ô trong DOM), mỗi hàng sau
// mở đầu bằng nhãn tier (`rowheader`), T4 trên cùng tới T1 dưới cùng. Một điểm dừng Tab (roving
// tabindex): mũi tên di chuyển, Home/End về row đầu/cuối của tier, Ctrl+Home/End về ô đầu/cuối,
// Enter/Space chọn ô (`aria-selected`). Tên đọc của ô ở rules.ts `cellLabel`.
//
// Trạng thái container chỉ hiện ở huy hiệu góc ô (bát giác "Bị giữ", tam giác "Cảnh báo"); đang
// chọn là viền trong 3px + tab dấu tích (focus là outline ngoài, nên thấy được cả hai). Lưới dựng
// sẵn từ rules.ts `buildSection`, nên không có container lơ lửng hay hai container một ô.

interface BaySectionProps {
  section: Section
  code: string
  bay: number
  selected: CellPosition | null
  onSelect: (position: CellPosition) => void
  busy?: boolean
}

export function BaySection({ section, code, bay, selected, onSelect, busy = false }: BaySectionProps) {
  const { t } = useTranslation()
  const hintId = useId()
  const cells = useRef(new Map<string, HTMLDivElement>())
  const [cursor, setCursor] = useState<CellPosition>(() => selected ?? { row: 1, tier: 1 })
  // Bố cục đổi giữa hai lần poll: giữ con trỏ trong lưới.
  const focus = {
    row: Math.min(Math.max(cursor.row, 1), section.rows),
    tier: Math.min(Math.max(cursor.tier, 1), section.tiers),
  }
  const columns = { gridTemplateColumns: `36px repeat(${section.rows}, minmax(64px, 96px))` }
  const rowNumbers = Array.from({ length: section.rows }, (_, index) => index + 1)
  const tierNumbers = Array.from({ length: section.tiers }, (_, index) => section.tiers - index)

  function moveTo(position: CellPosition) {
    const next = {
      row: Math.min(Math.max(position.row, 1), section.rows),
      tier: Math.min(Math.max(position.tier, 1), section.tiers),
    }
    setCursor(next)
    cells.current.get(cellParam(next))?.focus()
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const ctrl = event.ctrlKey || event.metaKey
    // Phím có bổ trợ ngoài Ctrl+Home/End (vd. Alt+mũi tên là Back/Forward) để trình duyệt xử lý.
    if (event.altKey || event.shiftKey || (ctrl && event.key !== 'Home' && event.key !== 'End')) return
    switch (event.key) {
      case 'ArrowUp':
        moveTo({ ...focus, tier: focus.tier + 1 })
        break
      case 'ArrowDown':
        moveTo({ ...focus, tier: focus.tier - 1 })
        break
      case 'ArrowLeft':
        moveTo({ ...focus, row: focus.row - 1 })
        break
      case 'ArrowRight':
        moveTo({ ...focus, row: focus.row + 1 })
        break
      case 'Home':
        moveTo(ctrl ? { row: 1, tier: section.tiers } : { ...focus, row: 1 })
        break
      case 'End':
        moveTo(ctrl ? { row: section.rows, tier: 1 } : { ...focus, row: section.rows })
        break
      case 'Enter':
      case ' ':
        onSelect(focus)
        break
      default:
        return
    }
    event.preventDefault()
  }

  return (
    <div className="flex flex-col gap-2">
      <p className="label font-medium text-slate" data-slot="section-view">
        {t('yardBlock.section.viewNote')}
      </p>
      {/* Khung cuộn riêng khi hẹp hơn lưới (cột tối thiểu 64px); đệm trên chừa chỗ cho huy hiệu
          lệch −8px của hàng trên cùng. */}
      <div data-slot="bay-section-frame" data-scroll-restoration-id="d2-bay-section" className="max-w-full overflow-x-auto rounded-xl bg-panel">
        <div
          role="grid"
          aria-label={t('yardBlock.section.label', { bay, code, view: t('yardBlock.section.view') })}
          aria-describedby={hintId}
          aria-busy={busy || undefined}
          aria-rowcount={section.tiers + 1}
          aria-colcount={section.rows + 1}
          onKeyDown={onKeyDown}
          className="flex w-max min-w-full flex-col gap-1.5 p-4 pt-5"
        >
          <div role="row" aria-rowindex={1} className="grid gap-1.5" style={columns}>
            <div role="columnheader" aria-colindex={1}>
              <span className="sr-only">{t('yardBlock.section.tierAxis')}</span>
            </div>
            {rowNumbers.map((row) => (
              <div
                key={row}
                role="columnheader"
                aria-colindex={row + 1}
                className="label text-center text-muted-foreground tabular-nums"
              >
                {t('yardBlock.section.row', { row })}
              </div>
            ))}
          </div>
          {tierNumbers.map((tier, index) => (
            <div key={tier} role="row" aria-rowindex={index + 2} className="grid gap-1.5" style={columns}>
              <div
                role="rowheader"
                aria-colindex={1}
                className="label flex items-center text-muted-foreground tabular-nums"
              >
                {t('yardBlock.section.tier', { tier })}
              </div>
              {rowNumbers.map((row) => {
                const cell = cellAt(section, { row, tier })
                const isSelected = selected !== null && selected.row === row && selected.tier === tier
                const key = cellParam({ row, tier })
                return (
                  <CellView
                    key={key}
                    ref={(element) => {
                      if (element) cells.current.set(key, element)
                      else cells.current.delete(key)
                    }}
                    cell={cell}
                    colIndex={row + 1}
                    selected={isSelected}
                    tabStop={focus.row === row && focus.tier === tier}
                    label={cellLabel(t, cell, isSelected)}
                    onFocus={() => setCursor({ row, tier })}
                    onClick={() => onSelect({ row, tier })}
                  />
                )
              })}
            </div>
          ))}
        </div>
      </div>
      <p id={hintId} className="label text-muted-foreground">
        {t('yardBlock.section.hint')}
      </p>
    </div>
  )
}

interface CellViewProps {
  cell: SectionCell
  colIndex: number
  selected: boolean
  tabStop: boolean
  label: string
  onFocus: () => void
  onClick: () => void
  ref: (element: HTMLDivElement | null) => void
}

const CELL_STATE_CLASSES: Record<SectionCell['state'], string> = {
  // Theme tối thêm viền 1px muted (nền ô chỉ hơn panel 1,50:1).
  occupied: 'border border-transparent bg-slot-occupied text-on-dark-fill dark:border-muted-foreground dark:text-ink',
  empty: 'label border border-muted-foreground bg-mist text-muted-foreground',
  reserved: 'label slot-hatch border-[1.5px] border-dashed border-slot-reserved-border text-ink',
}

function CellView({ cell, colIndex, selected, tabStop, label, onFocus, onClick, ref }: CellViewProps) {
  const { t } = useTranslation()
  const container = cell.state === 'occupied' ? cell.container : null
  const held = container?.held ?? false
  const warned = (container?.open_alerts.length ?? 0) > 0

  return (
    <div
      ref={ref}
      role="gridcell"
      aria-colindex={colIndex}
      aria-selected={selected}
      aria-label={label}
      tabIndex={tabStop ? 0 : -1}
      data-cell={cellParam(cell.at)}
      data-state={cell.state}
      data-selected={selected || undefined}
      onFocus={onFocus}
      onClick={onClick}
      className={cn(
        'relative flex h-[58px] min-w-0 cursor-pointer items-center justify-center rounded-md px-1 select-none',
        CELL_STATE_CLASSES[cell.state],
      )}
    >
      <span aria-hidden="true" className="min-w-0 truncate">
        {cell.state === 'occupied'
          ? container && <span className="mono-id">{serialOf(container)}</span>
          : cell.state === 'empty'
            ? t('yardBlock.section.empty')
            : // Nền panel sau chữ để đọc rõ trên gạch chéo.
              <span className="rounded-sm bg-panel px-1">{t('yardBlock.section.reserved')}</span>}
      </span>
      {selected && <SelectedMark onOccupied={cell.state === 'occupied'} />}
      {(held || warned) && (
        <span aria-hidden="true" className="absolute -top-2 -right-2 flex gap-0.5">
          {warned && <CellBadge kind="warning" />}
          {held && <CellBadge kind="blocked" />}
        </span>
      )}
    </div>
  )
}

/** Đang chọn: viền trong 3px và tab vuông 18px ở góc trên trái có dấu tích 14px. Viền mực; trên ô
 *  có container ở theme sáng là mint (12,03:1); theme tối luôn mực tối. */
function SelectedMark({ onOccupied }: { onOccupied: boolean }) {
  return (
    <>
      <span
        aria-hidden="true"
        data-slot="cell-selected"
        className={cn(
          'pointer-events-none absolute inset-0 rounded-md border-[3px]',
          onOccupied ? 'border-mint dark:border-ink' : 'border-ink',
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute top-0 left-0 flex size-[18px] items-center justify-center rounded-tl-md rounded-br-sm',
          onOccupied ? 'bg-mint text-ink dark:bg-ink dark:text-canvas' : 'bg-ink text-panel dark:text-canvas',
        )}
      >
        <Check className="size-3.5" strokeWidth={3} />
      </span>
    </>
  )
}

/** Huy hiệu góc ô 28px (DESIGN.md cell-badge-blocked, cell-badge-warning): bát giác đặc nền
 *  status-blocked có dấu x, hoặc tam giác đặc đỉnh lên nền status-warning có dấu !, vòng tách 2px
 *  màu panel (theme tối: mực). Hai hình khác nhau để không chỉ dựa vào màu. Chữ đọc nằm trong tên
 *  đọc của ô. */
export function CellBadge({ kind }: { kind: 'blocked' | 'warning' }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 28 28"
      data-slot={`cell-badge-${kind}`}
      className="size-7 shrink-0 overflow-visible"
      strokeLinejoin="round"
    >
      {kind === 'blocked' ? (
        <>
          <polygon
            points="9.2,1 18.8,1 27,9.2 27,18.8 18.8,27 9.2,27 1,18.8 1,9.2"
            className="fill-status-blocked stroke-panel dark:stroke-ink"
            strokeWidth={2}
          />
          <path d="M9.5 9.5 18.5 18.5 M18.5 9.5 9.5 18.5" className="stroke-on-dark-fill" strokeWidth={2.4} strokeLinecap="round" />
        </>
      ) : (
        <>
          <polygon
            points="14,1.5 27,25.5 1,25.5"
            className="fill-status-warning stroke-panel dark:stroke-ink"
            strokeWidth={2}
          />
          <path d="M14 10v7.5" className="stroke-on-status" strokeWidth={2.4} strokeLinecap="round" />
          <circle cx="14" cy="21.3" r="1.4" className="fill-on-status" />
        </>
      )}
    </svg>
  )
}
