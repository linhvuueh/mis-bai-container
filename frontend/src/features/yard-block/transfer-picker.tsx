import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { Ban, OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  checkTransferSlot,
  createTransfer,
  listBlocks,
  listTransferSlots,
  type CellContainerOut,
  type TransferCreateIn,
  type WorkOrderOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { blockKeys } from '@/features/blocks/queries'
import { SelectedMark } from '@/features/yard-block/bay-section'
import { CELL_STATE_CLASSES } from '@/features/yard-block/cell-styles'
import { clampPosition, gridKeyAction, type GridPosition } from '@/features/yard-block/grid-nav'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { cellParam } from '@/features/yard-block/search'
import {
  buildPickerGrid,
  pickerCellAt,
  pickerCellName,
  pickerCellOf,
  reasonLines,
  shortLabel,
  violationLine,
  type NameWords,
  type PickerCell,
  type PickerGrid,
  type PickerView,
  type ShortLabels,
} from '@/features/yard-block/transfer-picker-rules'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Bộ chọn ô "Dời container" của D2 (FR-10, FR-11, UX-DR23, UX-DR30; story 4.3 phần B). Bề mặt: Sơ đồ
// bãi · Chế độ: Vận hành · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: container này dời sang
// ô nào được? Mở ngay trong panel ô (cell-panel.tsx), thay phần chi tiết container; "Hủy" hoặc Esc đóng
// và panel trả focus về nút "Dời container". Không kéo-thả.
//
// - Chọn vùng: select block (GET /api/blocks) và bay, mặc định block/bay đang mở; chọn được mọi block,
//   mọi bay.
// - Lưới: GET /api/work-orders/transfer-slots cho container ở block/bay đang chọn (không poll; tải lại
//   sau xung đột). Cao `tiers` tầng của bố cục; dựng theo row-tier, chỉ vẽ dữ liệu khớp block/bay đang
//   chọn (transfer-picker-rules.ts). Ô đạt (DESIGN.md slot-picker-cell): nền panel, viền 1,5px slate,
//   "Trống", hover nền mist. Ô không đạt: `aria-disabled` nhưng vẫn focus được, icon ban 14px và mã
//   ngắn (HC-4, "Nguồn", "Chặn"); nền mist, riêng ô có container và ô giữ chỗ giữ dáng `bay-cell-*`. Lý
//   do đầy đủ hiện thành dòng chữ dưới lưới khi ô được focus hoặc bấm, nối bằng `aria-describedby`.
// - Bàn phím: lưới ARIA một điểm dừng Tab (grid-nav.ts, chung với mặt cắt); Enter/Space chọn ô đạt, ở
//   ô không đạt chỉ hiện lý do.
// - Gõ mã ô (ô `font-mono`, "Kiểm" hoặc Enter): GET …/transfer-slots/check. 422 hay ô không đạt: lý do
//   dưới ô nhập. Ô đạt: chọn ô đó, lưới chuyển sang block/bay của nó.
// - "Tạo lệnh dời" (POST /api/work-orders/transfers qua `useAction`, Idempotency-Key): chưa chọn ô thì
//   `aria-disabled` kèm "Chọn ô đích trước.". Thành công: toast `role="status"` có mã lệnh, D2 đọc lại
//   (ô đích thành "Giữ chỗ", nút "Dời container" ghi mã lệnh), rồi bộ chọn đóng. 409: câu của máy chủ
//   trong alert (HC_VIOLATION: mỗi vi phạm một dòng), bỏ ô đang chọn, tải lại lưới mọi bay của
//   container. 422 ở `target`: câu trong alert, bỏ ô đang chọn. Mạng, 5xx: alert kèm "Thử lại" (bấm lại
//   "Tạo lệnh dời" cũng vậy) gửi lại cùng key; chọn ô khác thì lần gửi sau là yêu cầu mới. Đang gửi thì
//   không đổi ô, không "Kiểm"; kết quả "Kiểm" về muộn (sau khi đã chọn ô hay đổi bay) bị bỏ. 401: về
//   đăng nhập.
// - Lỗi của chính container (409 CONTAINER_BURIED, CONTAINER_HAS_ORDER, INVALID_TRANSITION, hay 404), dù
//   lúc mở, lúc "Kiểm" hay lúc tạo lệnh: bộ chọn đóng kiểu "gone" (panel hiện câu và làm mới D2). Lúc
//   mở thì câu hiện trong bộ chọn trước, không vẽ lưới; "Hủy"/Esc mới đóng.
//
// Client không tự tính HC: máy chủ kết luận lúc tạo lệnh.

/** Bộ chọn đóng vì: người dùng hủy, đã tạo lệnh, hay container không dời được nữa (câu của máy chủ). */
export type PickerClose = { kind: 'cancel' } | { kind: 'created' } | { kind: 'gone'; message: string }

/** 409 do chính container (bị đè, đã có lệnh, không còn nằm trong bãi): bộ chọn không dùng được nữa. */
const CONTAINER_GONE: ReadonlySet<string> = new Set([
  ErrorCode.CONTAINER_BURIED,
  ErrorCode.CONTAINER_HAS_ORDER,
  ErrorCode.INVALID_TRANSITION,
])

/** Lỗi do chính container (409 ở trên, hay 404: không còn lượt): đóng bộ chọn, panel hiện câu của máy
 *  chủ và D2 tải lại. Áp cho cả lúc mở (GET), lúc "Kiểm" và lúc tạo lệnh. */
function isGone(error: ApiError): boolean {
  return error.status === 404 || (error.status === 409 && CONTAINER_GONE.has(error.code))
}

interface TransferPickerProps {
  container: Pick<CellContainerOut, 'id' | 'number_display'>
  /** Ô nguồn (ô container đang nằm), ví dụ F5-31-2-1. */
  source: string
  /** Block và bay mở mặc định (của mặt cắt). */
  block: string
  bay: number
  onClose: (result: PickerClose) => void
}

export function TransferPicker({ container, source, block, bay, onClose }: TransferPickerProps) {
  const { t } = useTranslation()
  const toast = useToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const id = useId()
  const headingId = `${id}-tieu-de`
  const needId = `${id}-can-o`
  const blockRef = useRef<HTMLSelectElement>(null)
  const submitRef = useRef<HTMLButtonElement>(null)
  const goneRef = useRef<HTMLParagraphElement>(null)
  /** Số thứ tự lần "Kiểm" mới nhất: kết quả về muộn của lần cũ (hay sau khi người dùng đã chọn ô,
   *  đổi block/bay) bị bỏ. */
  const checkSeq = useRef(0)

  const [view, setView] = useState<PickerView>({ block: block.toUpperCase(), bay })
  /** Ô đích đang chọn (mã ô); có thể ở bay khác bay đang xem. */
  const [target, setTarget] = useState<string | null>(null)
  const [cursor, setCursor] = useState<GridPosition>({ row: 1, tier: 1 })
  /** Ô không đạt đang hiện lý do (mã ô). */
  const [shown, setShown] = useState<string | null>(null)
  const [typed, setTyped] = useState('')
  const [typedError, setTypedError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  const [errorLines, setErrorLines] = useState<string[] | null>(null)
  const [finishing, setFinishing] = useState(false)

  const blocks = useQuery({
    queryKey: blockKeys.list,
    queryFn: () => unwrap(listBlocks()),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const slots = useQuery({
    queryKey: yardBlockKeys.transferSlots(container.id, view.block, view.bay),
    queryFn: ({ signal }) =>
      unwrap(listTransferSlots({ query: { container_id: container.id, block: view.block, bay: view.bay }, signal })),
    // Đổi block/bay: giữ dữ liệu cũ trong lúc tải (lưới chỉ vẽ dữ liệu khớp block/bay đang chọn).
    placeholderData: keepPreviousData,
    // Mỗi lần mở là một lần đánh giá mới; không dùng lại kết quả của lần mở trước.
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })

  const loadError = slots.isError ? toApiError(slots.error) : null
  const goneMessage = loadError && isGone(loadError) ? loadError.message : null
  const grid = slots.data ? buildPickerGrid(slots.data, view) : null

  // Container không dời được nữa: select block vừa nhận focus đã biến mất, focus sang câu báo (Esc
  // vẫn đóng bộ chọn).
  useEffect(() => {
    if (goneMessage) goneRef.current?.focus()
  }, [goneMessage])

  function signIn() {
    void navigate(loginTarget(router.state.location))
  }

  useEffect(() => {
    blockRef.current?.focus()
  }, [])

  const loadUnauthorized = loadError?.status === 401
  useEffect(() => {
    if (loadUnauthorized) void navigate(loginTarget(router.state.location))
  }, [loadUnauthorized, navigate, router])

  const create = useAction<TransferCreateIn, WorkOrderOut>((body, options) => createTransfer({ body, ...options }), {
    onSuccess: (order, vars) => void finish(order, vars.target),
    onError: failed,
  })
  const busy = create.pending || finishing

  async function finish(order: WorkOrderOut, slot: string) {
    setFinishing(true)
    toast(
      t('yardBlock.transfer.created', {
        code: order.code,
        number: order.container.number_display,
        slot: order.target?.code ?? slot,
      }),
    )
    // Chờ D2 đọc lại để ô đích hiện "Giữ chỗ" và nút "Dời container" ghi mã lệnh khi focus quay về.
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays }),
      queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks }),
    ])
    onClose({ kind: 'created' })
  }

  function failed(error: ApiError) {
    if (error.status === 401) {
      signIn()
      return
    }
    if (isRetryable(error)) {
      setErrorLines([error.message])
      return
    }
    if (isGone(error)) {
      onClose({ kind: 'gone', message: error.message })
      return
    }
    if (error.status === 422 && error.fields.target) {
      // Ô đích máy chủ không nhận: câu trong alert của bộ chọn, bỏ ô đang chọn.
      setErrorLines(error.fields.target)
      setTarget(null)
      return
    }
    if (error.status === 409) {
      setErrorLines(
        error.code === ErrorCode.HC_VIOLATION && error.hcViolations.length > 0
          ? error.hcViolations.map(violationLine)
          : [error.message],
      )
      // Ô vừa bị giữ, vi phạm HC, phụ thuộc lệnh tạm dừng: bỏ ô đang chọn, đánh giá lại mọi bay của
      // container này (ô đích có thể ở bay khác bay đang xem).
      setTarget(null)
      void queryClient.invalidateQueries({ queryKey: yardBlockKeys.transferSlotsOf(container.id) })
      return
    }
    setErrorLines([...Object.values(error.fields).flat(), error.message].filter((line, index, all) => all.indexOf(line) === index))
  }

  /** Người dùng đổi lựa chọn sau lỗi: alert cũ và "Thử lại" (gửi ô cũ) không còn đúng. */
  function clearAttempt() {
    setErrorLines(null)
    if (create.retryable) create.reset()
  }

  function changeView(next: PickerView) {
    setView(next)
    setShown(null)
    setCursor({ row: 1, tier: 1 })
  }

  /** Người dùng tự đổi lựa chọn: lần "Kiểm" đang chờ không còn được ghi đè ô hay bay. */
  function dropPendingCheck() {
    checkSeq.current += 1
    setChecking(false)
  }

  function pickView(next: PickerView) {
    if (busy) return
    dropPendingCheck()
    changeView(next)
  }

  function changeBlock(code: string) {
    const bays = blocks.data?.items.find((item) => item.code === code)?.bays ?? view.bay
    pickView({ block: code, bay: view.bay <= bays ? view.bay : 1 })
  }

  function choose(cell: PickerCell) {
    if (!cell.eligible) {
      setShown(cell.code)
      return
    }
    // Đang gửi lệnh: không đổi ô đích giữa chừng.
    if (busy) return
    dropPendingCheck()
    setShown(null)
    setTarget(cell.code)
    setTypedError(null)
    clearAttempt()
  }

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (checking || busy) return
    const value = typed.trim()
    if (value === '') {
      setTypedError(t('yardBlock.transfer.typedRequired'))
      return
    }
    const seq = (checkSeq.current += 1)
    setChecking(true)
    setTypedError(null)
    try {
      const item = await unwrap(checkTransferSlot({ query: { container_id: container.id, slot: value } }))
      if (seq !== checkSeq.current) return
      const result = pickerCellOf(item)
      if (!result.eligible) {
        setTypedError(reasonLines(result, t('yardBlock.transfer.noReason')).join(' '))
        return
      }
      changeView({ block: item.slot.block_code, bay: item.slot.bay })
      setCursor(result.at)
      setTarget(result.code)
      clearAttempt()
    } catch (caught) {
      if (seq !== checkSeq.current) return
      const error = toApiError(caught)
      if (error.status === 401) {
        signIn()
        return
      }
      if (isGone(error)) {
        onClose({ kind: 'gone', message: error.message })
        return
      }
      setTypedError(error.fields.slot?.join(' ') ?? error.message)
    } finally {
      if (seq === checkSeq.current) setChecking(false)
    }
  }

  function submit() {
    if (busy || target === null) return
    // Lần "Kiểm" còn chờ không được đổi ô đích trong lúc gửi.
    dropPendingCheck()
    setErrorLines(null)
    // Vừa lỗi mạng hoặc 5xx và chưa đổi ô: gửi lại cùng key, như "Thử lại".
    if (create.retryable) {
      create.retry()
      return
    }
    setTypedError(null)
    create.run({ container_id: container.id, target })
  }

  function retry() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút "Tạo lệnh dời" (đang ghi "Đang tạo lệnh…").
    submitRef.current?.focus()
    setErrorLines(null)
    create.retry()
  }

  /** "Hủy", Esc. Container đã không dời được (lúc mở máy chủ trả lỗi của container): đóng như "gone"
   *  để panel giữ câu báo và D2 tải lại. */
  function cancel() {
    if (busy) return
    onClose(goneMessage ? { kind: 'gone', message: goneMessage } : { kind: 'cancel' })
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape' || busy) return
    event.preventDefault()
    cancel()
  }

  const blockItems = blocks.data?.items ?? []
  const blockCodes = blockItems.some((item) => item.code === view.block)
    ? blockItems.map((item) => item.code)
    : [view.block, ...blockItems.map((item) => item.code)]
  const bayCount = blockItems.find((item) => item.code === view.block)?.bays ?? view.bay
  const bays = Array.from({ length: Math.max(bayCount, view.bay) }, (_, index) => index + 1)

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      onKeyDown={onKeyDown}
      data-slot="transfer-picker"
      className="flex min-w-0 flex-col gap-4 border-t border-line pt-4"
    >
      <div className="flex flex-col gap-1">
        <h3 id={headingId} className="body font-semibold text-ink">
          {t('yardBlock.transfer.heading')}
        </h3>
        <p className="body-sm text-pretty text-slate">
          {t('yardBlock.transfer.intro', { number: container.number_display, slot: source })}
        </p>
      </div>

      {goneMessage ? (
        <p
          ref={goneRef}
          role="alert"
          tabIndex={-1}
          data-slot="transfer-gone"
          className="body-sm flex items-start gap-2 font-medium text-destructive"
        >
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 break-words">{goneMessage}</span>
        </p>
      ) : (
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
                  {t('yardBlock.transfer.loadError')} {loadError.message}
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
              onCursor={(position, cell) => {
                setCursor(position)
                setShown(cell.eligible ? null : cell.code)
              }}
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
              onChange={(event) => {
                setTyped(event.target.value)
                setTypedError(null)
              }}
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
            {target === null ? t('yardBlock.transfer.noTarget') : t('yardBlock.transfer.target', { slot: target })}
          </p>

          {errorLines && (
            <div role="alert" data-slot="transfer-error" className="flex flex-col items-start gap-2">
              {errorLines.map((line, index) => (
                <p key={index} className="body-sm flex items-start gap-2 font-medium text-destructive">
                  <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  <span className="min-w-0 break-words">{line}</span>
                </p>
              ))}
              {create.retryable && (
                <Button type="button" variant="secondary" onClick={retry}>
                  {t('yardBlock.transfer.retry')}
                </Button>
              )}
            </div>
          )}
        </>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-slot="transfer-actions">
        {!goneMessage && (
          <Button
            ref={submitRef}
            type="button"
            pending={busy}
            aria-disabled={target === null || undefined}
            aria-describedby={target === null ? needId : undefined}
            onClick={submit}
          >
            {busy ? t('yardBlock.transfer.submitting') : t('yardBlock.transfer.submit')}
          </Button>
        )}
        <Button
          type="button"
          variant="secondary"
          aria-disabled={busy || undefined}
          onClick={cancel}
        >
          {t('yardBlock.transfer.cancel')}
        </Button>
        {!goneMessage && target === null && (
          <span id={needId} data-slot="transfer-need-target" className="body-sm text-slate">
            {t('yardBlock.transfer.needTarget')}
          </span>
        )}
      </div>
    </div>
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
