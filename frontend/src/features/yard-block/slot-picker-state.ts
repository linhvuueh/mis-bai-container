import { keepPreviousData, useQuery, type QueryKey } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { listBlocks, type TransferSlotOut } from '@/client'
import { blockKeys } from '@/features/blocks/queries'
import type { GridPosition } from '@/features/yard-block/grid-nav'
import {
  buildPickerGrid,
  pickerCellOf,
  reasonLines,
  type PickerBay,
  type PickerCell,
  type PickerGrid,
  type PickerView,
} from '@/features/yard-block/transfer-picker-rules'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'

// Trạng thái của lõi bộ chọn ô dùng chung (`useSlotPicker`): block/bay đang xem, ô đang chọn, con trỏ
// lưới, ô đang hiện lý do, ô gõ mã ô và lần "Kiểm". Giao diện và mô tả đầy đủ (phần cắm vào của nơi
// dùng) ở slot-picker.tsx; tách file để Fast Refresh chỉ thấy component ở đó.

/** Phần cắm vào của nơi dùng. */
export interface SlotPickerSource {
  /** Khóa react-query của một bay. */
  slotsKey: (view: PickerView) => QueryKey
  /** Đọc một bay qua client sinh. */
  loadSlots: (view: PickerView, signal: AbortSignal) => Promise<PickerBay>
  /** Kiểm một mã ô gõ tay qua client sinh. */
  checkSlot: (slot: string) => Promise<TransferSlotOut>
}

interface UseSlotPickerOptions extends SlotPickerSource {
  /** Block và bay mở mặc định. */
  initial: PickerView
  /** Nơi dùng đang gửi: không đổi ô, không "Kiểm". */
  busy: boolean
  /** Lỗi làm bộ chọn không dùng được nữa (lúc mở hay lúc "Kiểm"). */
  isGone: (error: ApiError) => boolean
  /** Lúc "Kiểm" gặp lỗi `isGone`. */
  onGone: (message: string) => void
  /** Người dùng vừa chọn ô (bấm ô hay "Kiểm" đạt). */
  onPicked: () => void
}

export interface SlotPicker {
  view: PickerView
  /** Ô đang chọn (mã ô); có thể ở bay khác bay đang xem. */
  target: string | null
  setTarget: (target: string | null) => void
  /** Cảnh báo của ô đang chọn (theo ô, không theo bay đang xem); không có thì null. */
  targetWarning: string | null
  setTypedError: (error: string | null) => void
  /** Lỗi tải bay đang xem; null là không lỗi. */
  loadError: ApiError | null
  /** Lần "Kiểm" đang chờ không còn được ghi đè ô hay bay. */
  dropPendingCheck: () => void
  /** Select block (focus lúc mở ở D2). */
  blockRef: RefObject<HTMLSelectElement | null>
  /** Dùng nội bộ ở `SlotPickerFields`. */
  internal: PickerInternal
}

interface PickerInternal {
  busy: boolean
  blocks: ReturnType<typeof useBlocks>
  slots: ReturnType<typeof useSlots>
  grid: PickerGrid | null
  cursor: GridPosition
  shown: string | null
  typed: string
  typedError: string | null
  checking: boolean
  loadUnauthorized: boolean
  setTyped: (value: string) => void
  pickView: (next: PickerView) => void
  changeBlock: (code: string) => void
  choose: (cell: PickerCell) => void
  moveCursor: (position: GridPosition, cell: PickerCell) => void
  check: (event: FormEvent<HTMLFormElement>) => Promise<void>
}

function useBlocks() {
  return useQuery({
    queryKey: blockKeys.list,
    queryFn: () => unwrap(listBlocks()),
    retry: false,
    refetchOnWindowFocus: false,
  })
}

function useSlots(source: SlotPickerSource, view: PickerView) {
  return useQuery({
    queryKey: source.slotsKey(view),
    queryFn: ({ signal }) => source.loadSlots(view, signal),
    // Đổi block/bay: giữ dữ liệu cũ trong lúc tải (lưới chỉ vẽ dữ liệu khớp block/bay đang chọn).
    placeholderData: keepPreviousData,
    // Mỗi lần mở là một lần đánh giá mới; không dùng lại kết quả của lần mở trước.
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
}

/** Trạng thái của bộ chọn ô. Nơi dùng giữ phần gửi và đọc/đổi ô đang chọn qua kết quả. */
export function useSlotPicker(options: UseSlotPickerOptions): SlotPicker {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const blockRef = useRef<HTMLSelectElement>(null)
  /** Số thứ tự lần "Kiểm" mới nhất: kết quả về muộn của lần cũ (hay sau khi người dùng đã chọn ô,
   *  đổi block/bay) bị bỏ. */
  const checkSeq = useRef(0)

  const [view, setView] = useState<PickerView>({ block: options.initial.block.toUpperCase(), bay: options.initial.bay })
  const [target, setTarget] = useState<string | null>(null)
  const [warning, setWarning] = useState<string | null>(null)
  const [cursor, setCursor] = useState<GridPosition>({ row: 1, tier: 1 })
  /** Ô không đạt đang hiện lý do (mã ô). */
  const [shown, setShown] = useState<string | null>(null)
  const [typed, setTyped] = useState('')
  const [typedError, setTypedError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)

  const blocks = useBlocks()
  const slots = useSlots(options, view)
  const loadError = slots.isError ? toApiError(slots.error) : null
  const grid = slots.data ? buildPickerGrid(slots.data, view) : null
  const { busy } = options

  const loadUnauthorized = loadError?.status === 401
  useEffect(() => {
    if (loadUnauthorized) void navigate(loginTarget(router.state.location))
  }, [loadUnauthorized, navigate, router])

  function changeView(next: PickerView) {
    setView(next)
    setShown(null)
    setCursor({ row: 1, tier: 1 })
  }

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
    // Đang gửi: không đổi ô giữa chừng.
    if (busy) return
    dropPendingCheck()
    setShown(null)
    setTarget(cell.code)
    setWarning(cell.warning)
    setTypedError(null)
    options.onPicked()
  }

  function moveCursor(position: GridPosition, cell: PickerCell) {
    setCursor(position)
    setShown(cell.eligible ? null : cell.code)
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
      const item = await options.checkSlot(value)
      if (seq !== checkSeq.current) return
      const result = pickerCellOf(item)
      if (!result.eligible) {
        setTypedError(reasonLines(result, t('yardBlock.transfer.noReason')).join(' '))
        return
      }
      changeView({ block: item.slot.block_code, bay: item.slot.bay })
      setCursor(result.at)
      setTarget(result.code)
      setWarning(result.warning)
      options.onPicked()
    } catch (caught) {
      if (seq !== checkSeq.current) return
      const error = toApiError(caught)
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      if (options.isGone(error)) {
        options.onGone(error.message)
        return
      }
      setTypedError(error.fields.slot?.join(' ') ?? error.message)
    } finally {
      if (seq === checkSeq.current) setChecking(false)
    }
  }

  return {
    view,
    target,
    setTarget,
    targetWarning: target === null ? null : warning,
    setTypedError,
    loadError,
    dropPendingCheck,
    blockRef,
    internal: {
      busy,
      blocks,
      slots,
      grid,
      cursor,
      shown,
      typed,
      typedError,
      checking,
      loadUnauthorized,
      setTyped: (value) => {
        setTyped(value)
        setTypedError(null)
      },
      pickView,
      changeBlock,
      choose,
      moveCursor,
      check,
    },
  }
}
