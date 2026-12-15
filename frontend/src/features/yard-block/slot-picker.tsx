import { Ban, OctagonX } from 'lucide-react'
import { useId, useRef, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { SelectedMark } from '@/features/yard-block/bay-section'
import { CELL_STATE_CLASSES } from '@/features/yard-block/cell-styles'
import { clampPosition, gridKeyAction, type GridPosition } from '@/features/yard-block/grid-nav'
import { cellParam } from '@/features/yard-block/search'
import type { SlotPicker } from '@/features/yard-block/slot-picker-state'
import {
  pickerCellAt,
  pickerCellName,
  reasonLines,
  shortLabel,
  type NameWords,
  type PickerCell,
  type PickerGrid,
  type ShortLabels,
} from '@/features/yard-block/transfer-picker-rules'
import { toApiError } from '@/lib/errors'
import { cn } from '@/lib/utils'

// Lõi bộ chọn ô dùng chung (UX-DR23, UX-DR30): rút từ bộ chọn "Dời container" của D2
// (transfer-picker.tsx, story 4.3 phần B), dùng thêm ở trang "Chọn ô mới" (/lenh/<mã>/chon-o, story 4.7
// phần C). Lõi giữ: select block/bay, lưới một bay (ô đạt/không đạt, bàn phím, dòng lý do, chú giải,
// skeleton), ô gõ mã ô kèm "Kiểm", dòng tóm tắt ô đang chọn. Nơi dùng cắm vào:
//
// - hàm đọc một bay (`loadSlots`), hàm kiểm một mã ô (`checkSlot`) và khóa query của một bay
//   (`slotsKey`): D2 đọc …/transfer-slots theo container, "Chọn ô mới" đọc …/{id}/target-slots theo lệnh;
// - chữ riêng (`SlotPickerWords`): dòng tóm tắt và câu lỗi tải; các chữ chung của bộ chọn (block, bay,
//   ô, chú giải…) đọc từ `yardBlock.transfer.*`;
// - lỗi "không dùng được nữa" (`isGone`/`onGone`): 409/404 của chính container hay chính lệnh;
// - `busy` (đang gửi) và `onPicked` (người dùng vừa đổi ô: lần gửi lỗi trước không còn đúng).
//
// Trạng thái (hook `useSlotPicker`) ở slot-picker-state.ts. Phần gửi (nút chính, alert lỗi, "Hủy")
// thuộc nơi dùng. Lõi không poll: tải khi mở, khi đổi block/bay, và khi nơi dùng invalidate khóa sau
// 409. Client không tự tính HC.

/** Chữ riêng của nơi dùng (chữ chung của bộ chọn đọc từ `yardBlock.transfer.*`). */
export interface SlotPickerWords {
  /** Dòng tóm tắt khi đã chọn ô, ví dụ "Ô đích: F6-12-3-1". */
  target: (slot: string) => string
  /** Dòng tóm tắt khi chưa chọn ô. */
  noTarget: string
  /** Câu đầu của lỗi tải bay (câu của máy chủ nối sau). */
  loadError: string
}

/** Phần thân của bộ chọn: select block/bay, lỗi tải danh sách block, lưới (hoặc lỗi tải, skeleton),
 *  ô gõ mã ô, dòng tóm tắt ô đang chọn, cảnh báo của ô đó (không chặn lưu). */
export function SlotPickerFields({ picker, words }: { picker: SlotPicker; words: SlotPickerWords }) {
  const { t } = useTranslation()
  const id = useId()
  const { view, target, targetWarning, loadError, blockRef } = picker
  const { blocks, slots, grid, cursor, shown, typed, typedError, checking, loadUnauthorized } = picker.internal
  const { setTyped, pickView, changeBlock, choose, moveCursor, check } = picker.internal

  const blockItems = blocks.data?.items ?? []
  const blockCodes = blockItems.some((item) => item.code === view.block)
    ? blockItems.map((item) => item.code)
    : [view.block, ...blockItems.map((item) => item.code)]
  const bayCount = blockItems.find((item) => item.code === view.block)?.bays ?? view.bay
  const bays = Array.from({ length: Math.max(bayCount, view.bay) }, (_, index) => index + 1)

  return (
    <>
      <div className="grid grid-cols-2 gap-3">
        <SelectField
          ref={blockRef}
          id={`${id}-block`}
          label={t('yardBlock.transfer.block')}
          value={view.block}
          onChange={(event) => changeBlock(event.target.value)}
          hint={blocks.isPending ? t('yardBlock.transfer.blocksLoading') : undefined}
          aria-busy={blocks.isPending || undefined}
        >
          {blockCodes.map((code) => (
            <option key={code} value={code}>
              {code}
            </option>
          ))}
        </SelectField>
        <SelectField
          id={`${id}-bay`}
          label={t('yardBlock.transfer.bay')}
          value={String(view.bay)}
          onChange={(event) => pickView({ block: view.block, bay: Number(event.target.value) })}
        >
          {bays.map((number) => (
            <option key={number} value={number}>
              {t('yardBlock.transfer.bayOption', { bay: number })}
            </option>
          ))}
        </SelectField>
      </div>

      {blocks.isError && (
        <div role="alert" className="flex flex-col items-start gap-2">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">
              {t('yardBlock.transfer.blocksError')} {toApiError(blocks.error).message}
            </span>
          </p>
          <Button type="button" variant="secondary" pending={blocks.isFetching} onClick={() => void blocks.refetch()}>
            {blocks.isFetching ? t('yardBlock.transfer.retrying') : t('yardBlock.transfer.retry')}
          </Button>
        </div>
      )}

      {loadError && !loadUnauthorized ? (
        <div role="alert" data-slot="transfer-load-error" className="flex flex-col items-start gap-2">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">
              {words.loadError} {loadError.message}
            </span>
          </p>
          <Button type="button" variant="secondary" pending={slots.isFetching} onClick={() => void slots.refetch()}>
            {slots.isFetching ? t('yardBlock.transfer.retrying') : t('yardBlock.transfer.retry')}
          </Button>
        </div>
      ) : grid ? (
        <SlotGrid
          grid={grid}
          target={target}
          shown={shown}
          cursor={cursor}
          busy={slots.isFetching}
          onCursor={moveCursor}
          onChoose={choose}
        />
      ) : (
        <GridSkeleton rows={slots.data?.rows ?? 6} tiers={slots.data?.tiers ?? 4} />
      )}

      <form noValidate onSubmit={(event) => void check(event)} data-slot="transfer-typed" className="flex items-start gap-3">
        <InputField
          id={`${id}-ma-o`}
          label={t('yardBlock.transfer.typed')}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          error={typedError ?? undefined}
          placeholder={t('yardBlock.transfer.typedPlaceholder')}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          className="min-w-0 flex-1"
          inputClassName="font-mono"
        />
        {/* Nút thẳng hàng với ô nhập: dòng trống cùng kiểu chữ với nhãn (như tra cứu container). */}
        <div className="flex flex-col">
          <span aria-hidden="true" className="label invisible mb-2">
            {t('yardBlock.transfer.check')}
          </span>
          <Button type="submit" variant="secondary" pending={checking}>
            {checking ? t('yardBlock.transfer.checking') : t('yardBlock.transfer.check')}
          </Button>
        </div>
      </form>

      <p data-slot="transfer-target" className="body font-medium text-ink [overflow-wrap:anywhere]">
        {target === null ? words.noTarget : words.target(target)}
      </p>
      {targetWarning !== null && (
        <Banner variant="warning" data-slot="target-warning">
          {targetWarning}
        </Banner>
      )}
    </>
  )
}

interface SlotGridProps {
  grid: PickerGrid
  target: string | null
  shown: string | null
  cursor: GridPosition
  busy: boolean
  onCursor: (position: GridPosition, cell: PickerCell) => void
  onChoose: (cell: PickerCell) => void
}

/** Lưới ARIA một bay của bộ chọn: hàng đầu là nhãn R1…, mỗi hàng sau mở đầu bằng nhãn tier (tier cao
 *  nhất ở trên). Cột trục 28px, mỗi row 40–96px theo bề rộng panel (panel 380px từ 1280px vẫn đủ 6
 *  row), nên lưới mặc định không cuộn ngang; bố cục nhiều row hơn thì cuộn trong khung riêng. */
function SlotGrid({ grid, target, shown, cursor, busy, onCursor, onChoose }: SlotGridProps) {
  const { t } = useTranslation()
  const hintId = useId()
  const reasonId = useId()
  const cells = useRef(new Map<string, HTMLDivElement>())
  const focus = clampPosition(cursor, grid)
  const columns = { gridTemplateColumns: `28px repeat(${grid.rows}, minmax(40px, 96px))` }
  const rowNumbers = Array.from({ length: grid.rows }, (_, index) => index + 1)
  const tierNumbers = Array.from({ length: grid.tiers }, (_, index) => grid.tiers - index)
  const words: NameWords = {
    empty: t('yardBlock.transfer.empty'),
    occupied: t('yardBlock.transfer.occupied'),
    reserved: t('yardBlock.transfer.reserved'),
    ineligible: t('yardBlock.transfer.ineligible'),
    selected: t('yardBlock.transfer.selected'),
    noReason: t('yardBlock.transfer.noReason'),
  }
  const labels: ShortLabels = {
    source: t('yardBlock.transfer.short.source'),
    orderBlocked: t('yardBlock.transfer.short.orderBlocked'),
    unknown: t('yardBlock.transfer.short.unknown'),
  }
  const shownCell = shown === null ? null : (grid.grid.flat().find((cell) => cell.code === shown && !cell.eligible) ?? null)

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const action = gridKeyAction(event, focus, grid)
    if (action === null) return
    if (action.kind === 'select') {
      onChoose(pickerCellAt(grid, focus))
    } else {
      cells.current.get(cellParam(action.to))?.focus()
      onCursor(action.to, pickerCellAt(grid, action.to))
    }
    event.preventDefault()
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div data-slot="transfer-grid-frame" className="max-w-full overflow-x-auto">
        <div
          role="grid"
          aria-label={t('yardBlock.transfer.gridLabel', { bay: grid.bay, code: grid.block })}
          aria-describedby={hintId}
          aria-busy={busy || undefined}
          aria-rowcount={grid.tiers + 1}
          aria-colcount={grid.rows + 1}
          onKeyDown={onKeyDown}
          className="flex min-w-full flex-col gap-1 pt-1"
        >
          <div role="row" aria-rowindex={1} className="grid gap-1" style={columns}>
            <div role="columnheader" aria-colindex={1}>
              <span className="sr-only">{t('yardBlock.section.tierAxis')}</span>
            </div>
            {rowNumbers.map((row) => (
              <div key={row} role="columnheader" aria-colindex={row + 1} className="label text-center text-muted-foreground tabular-nums">
                {t('yardBlock.section.row', { row })}
              </div>
            ))}
          </div>
          {tierNumbers.map((tier, index) => (
            <div key={tier} role="row" aria-rowindex={index + 2} className="grid gap-1" style={columns}>
              <div role="rowheader" aria-colindex={1} className="label flex items-center text-muted-foreground tabular-nums">
                {t('yardBlock.section.tier', { tier })}
              </div>
              {rowNumbers.map((row) => {
                const cell = pickerCellAt(grid, { row, tier })
                const key = cellParam({ row, tier })
                const selected = cell.code === target
                return (
                  <SlotCell
                    key={key}
                    ref={(element) => {
                      if (element) cells.current.set(key, element)
                      else cells.current.delete(key)
                    }}
                    cell={cell}
                    colIndex={row + 1}
                    selected={selected}
                    tabStop={focus.row === row && focus.tier === tier}
                    label={pickerCellName(cell, words, labels, selected)}
                    short={shortLabel(cell, labels)}
                    describedBy={shownCell?.code === cell.code ? reasonId : undefined}
                    onFocus={() => onCursor({ row, tier }, cell)}
                    onClick={() => onChoose(cell)}
                  />
                )
              })}
            </div>
          ))}
        </div>
      </div>
      <p id={hintId} className="label text-muted-foreground">
        {t('yardBlock.transfer.gridHint')}
      </p>
      {shownCell && (
        <div id={reasonId} data-slot="slot-reason" className="flex flex-col gap-1 rounded-md bg-mist px-3 py-2">
          <p className="label text-slate">{t('yardBlock.transfer.reasonHeading', { slot: shownCell.code })}</p>
          <ul className="body-sm flex flex-col gap-1 text-ink">
            {reasonLines(shownCell, words.noReason).map((line, index) => (
              <li key={index} className="text-pretty break-words">
                {line}
              </li>
            ))}
          </ul>
        </div>
      )}
      <PickerLegend />
    </div>
  )
}

interface SlotCellProps {
  cell: PickerCell
  colIndex: number
  selected: boolean
  tabStop: boolean
  label: string
  /** Nhãn ngắn của ô không đạt; ô đạt là null. */
  short: string | null
  describedBy: string | undefined
  onFocus: () => void
  onClick: () => void
  ref: (element: HTMLDivElement | null) => void
}

/** Dáng ô (DESIGN.md slot-picker-cell): ô đạt nền panel viền 1,5px slate; ô không đạt nền mist, không
 *  viền; ô có container và ô giữ chỗ giữ dáng của mặt cắt. */
function slotCellClass(cell: PickerCell): string {
  if (cell.eligible) {
    return cn(
      'label cursor-pointer border-[1.5px] border-slate bg-panel text-ink',
      'transition-[background-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in) motion-reduce:transition-none',
    )
  }
  if (cell.state === 'OCCUPIED') return cn('label', CELL_STATE_CLASSES.occupied)
  if (cell.state === 'RESERVED') return CELL_STATE_CLASSES.reserved
  return 'label bg-mist text-slate'
}

function SlotCell({ cell, colIndex, selected, tabStop, label, short, describedBy, onFocus, onClick, ref }: SlotCellProps) {
  const { t } = useTranslation()

  return (
    <div
      ref={ref}
      role="gridcell"
      aria-colindex={colIndex}
      aria-selected={selected}
      aria-disabled={!cell.eligible || undefined}
      aria-label={label}
      aria-describedby={describedBy}
      tabIndex={tabStop ? 0 : -1}
      data-slot="slot-picker-cell"
      data-cell={cellParam(cell.at)}
      data-state={cell.state}
      data-eligible={cell.eligible}
      data-selected={selected || undefined}
      onFocus={onFocus}
      onClick={onClick}
      className={cn(
        'relative flex h-[58px] min-w-0 items-center justify-center rounded-md px-0.5 select-none',
        slotCellClass(cell),
      )}
    >
      {short === null ? (
        <span aria-hidden="true" className="min-w-0 truncate">
          {t('yardBlock.transfer.empty')}
        </span>
      ) : (
        <span
          aria-hidden="true"
          className={cn(
            'flex min-w-0 flex-col items-center gap-0.5',
            // Nền panel sau chữ để đọc rõ trên gạch chéo của ô giữ chỗ.
            cell.state === 'RESERVED' && 'rounded-sm bg-panel px-1',
          )}
        >
          <Ban className="size-3.5 shrink-0" />
          <span className="max-w-full truncate tabular-nums">{short}</span>
        </span>
      )}
      {selected && <SelectedMark onOccupied={false} />}
    </div>
  )
}

/** Chú giải ô của bộ chọn, luôn hiện cùng lưới. */
function PickerLegend() {
  const { t } = useTranslation()
  const swatch = 'flex h-5 w-7 shrink-0 items-center justify-center rounded-sm'

  return (
    <ul aria-label={t('yardBlock.transfer.legend.label')} className="flex flex-wrap items-center gap-x-4 gap-y-2" data-slot="transfer-legend">
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} border-[1.5px] border-slate bg-panel`} />
        {t('yardBlock.transfer.legend.eligible')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} bg-mist text-slate`}>
          <Ban className="size-3.5" />
        </span>
        {t('yardBlock.transfer.legend.ineligible')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} bg-slot-occupied dark:border dark:border-muted-foreground`} />
        {t('yardBlock.transfer.legend.occupied')}
      </li>
      <li className="label flex items-center gap-1.5 text-slate">
        <span aria-hidden="true" className={`${swatch} slot-hatch border-[1.5px] border-dashed border-slot-reserved-border`} />
        {t('yardBlock.transfer.legend.reserved')}
      </li>
    </ul>
  )
}

/** Skeleton đúng hình lưới cho lần tải đầu và lúc đổi block/bay. */
function GridSkeleton({ rows, tiers }: { rows: number; tiers: number }) {
  const { t } = useTranslation()
  const columns = { gridTemplateColumns: `28px repeat(${rows}, minmax(40px, 96px))` }

  return (
    <div className="flex flex-col gap-1 pt-1" data-slot="transfer-grid-skeleton">
      <p role="status" className="sr-only">
        {t('yardBlock.transfer.loading')}
      </p>
      {Array.from({ length: tiers }, (_, tier) => (
        <div key={tier} aria-hidden="true" className="grid gap-1" style={columns}>
          <span />
          {Array.from({ length: rows }, (_, row) => (
            <span key={row} className="h-[58px] rounded-md bg-mist motion-safe:animate-pulse" />
          ))}
        </div>
      ))}
    </div>
  )
}
