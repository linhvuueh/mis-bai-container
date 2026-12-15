import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { SlotIssueOut, SlotState, TransferSlotOut, TransferSlotsOut } from '../../src/client/types.gen.ts'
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
} from '../../src/features/yard-block/transfer-picker-rules.ts'

// Bộ chọn ô "Dời container" của D2 (story 4.3 phần B): dựng lưới theo row-tier (không theo thứ tự
// mảng), chỉ vẽ dữ liệu khớp block/bay đang chọn, nhãn ngắn của ô không đạt, tên đọc và dòng lý do.

const LABELS = { source: 'Nguồn', orderBlocked: 'Chặn', unknown: '—' }
const WORDS: NameWords = {
  empty: 'Trống',
  occupied: 'Có container',
  reserved: 'Giữ chỗ',
  ineligible: 'không đạt',
  selected: 'đang chọn',
  noReason: 'Máy chủ không trả lý do cho ô này.',
}

const HC2: SlotIssueOut = { code: 'HC-2', message: 'Vi phạm HC-2: ô dưới F6-12-3-1 đang trống, ô F6-12-3-2 sẽ lơ lửng.' }
const HC4: SlotIssueOut = { code: 'HC-4', message: 'Vi phạm HC-4: block H2 là khu hàng nhập, không nhận hàng xuất.' }

function slot(
  row: number,
  tier: number,
  state: SlotState = 'EMPTY',
  violations: SlotIssueOut[] = [],
  block = 'F6',
  bay = 12,
): TransferSlotOut {
  return {
    slot: { block_code: block, bay, row, tier, code: `${block}-${bay}-${row}-${tier}` },
    state,
    eligible: violations.length === 0,
    violations,
    rests_on: null,
  }
}

function bay(slots: TransferSlotOut[], extra: Partial<TransferSlotsOut> = {}): TransferSlotsOut {
  return {
    container: {
      id: 16,
      number: 'EZEU0000016',
      number_display: 'EZEU 000001 6',
      slot: { block_code: 'F5', bay: 31, row: 2, tier: 1, code: 'F5-31-2-1' },
    },
    block_code: 'F6',
    bay: 12,
    rows: 2,
    tiers: 3,
    tier_limit: 2,
    slots,
    ...extra,
  }
}

function cell(state: PickerCell['state'], violations: SlotIssueOut[], eligible = state !== 'MISSING' && violations.length === 0): PickerCell {
  return { at: { row: 3, tier: 2 }, code: 'F6-12-3-2', state, eligible, violations, warning: null }
}

describe('buildPickerGrid', () => {
  test('lưới rows × tiers (tiers của bố cục, không phải giới hạn tier), dựng theo row-tier dù mảng lộn thứ tự', () => {
    const tierThree: SlotIssueOut = { code: 'HC-3', message: 'Vi phạm HC-3: tier 3 vượt giới hạn tier 2 của block F6.' }
    const slots = [
      slot(2, 3, 'EMPTY', [tierThree]),
      slot(1, 1, 'OCCUPIED', [{ code: 'HC-1', message: 'Vi phạm HC-1: ô F6-12-1-1 đã có container.' }]),
      slot(2, 1),
      slot(1, 3, 'EMPTY', [tierThree]),
      slot(1, 2),
      slot(2, 2, 'EMPTY', [HC2]),
    ]
    const grid = buildPickerGrid(bay(slots), { block: 'F6', bay: 12 })
    assert.ok(grid)
    assert.equal(grid.rows, 2)
    assert.equal(grid.tiers, 3)
    assert.equal(grid.grid.length, 3)
    assert.equal(pickerCellAt(grid, { row: 1, tier: 1 }).state, 'OCCUPIED')
    assert.equal(pickerCellAt(grid, { row: 1, tier: 2 }).eligible, true)
    assert.equal(pickerCellAt(grid, { row: 2, tier: 2 }).code, 'F6-12-2-2')
    assert.equal(pickerCellAt(grid, { row: 2, tier: 3 }).violations[0].code, 'HC-3')
  })

  test('dữ liệu của block/bay khác (lần tải trước còn hiện) thì không vẽ; mã block không phân biệt hoa thường', () => {
    const data = bay([slot(1, 1)])
    assert.equal(buildPickerGrid(data, { block: 'F6', bay: 13 }), null)
    assert.equal(buildPickerGrid(data, { block: 'H2', bay: 12 }), null)
    assert.ok(buildPickerGrid(data, { block: 'f6', bay: 12 }))
  })

  test('mục khác bay hay ngoài lưới bị bỏ, trùng ô giữ mục đầu, ô thiếu là MISSING không đạt', () => {
    const slots = [
      slot(1, 1),
      slot(1, 1, 'OCCUPIED', [{ code: 'HC-1', message: 'Vi phạm HC-1: trùng.' }]),
      slot(3, 1),
      slot(2, 1, 'EMPTY', [], 'F6', 13),
    ]
    const grid = buildPickerGrid(bay(slots, { tiers: 1 }), { block: 'F6', bay: 12 })
    assert.ok(grid)
    assert.equal(pickerCellAt(grid, { row: 1, tier: 1 }).eligible, true)
    const missing = pickerCellAt(grid, { row: 2, tier: 1 })
    assert.equal(missing.state, 'MISSING')
    assert.equal(missing.eligible, false)
    assert.equal(missing.code, 'F6-12-2-1')
  })
})

describe('pickerCellOf', () => {
  test('cảnh báo của máy chủ đi theo ô; không có trường đó (bộ chọn của D2, D3) thì null', () => {
    const item = slot(3, 1, 'EMPTY', [], 'H2', 5)
    assert.equal(pickerCellOf(item).warning, null)
    const cell = pickerCellOf({ ...item, warning: 'RTG-07 không phụ trách block H2.' })
    assert.equal(cell.warning, 'RTG-07 không phụ trách block H2.')
    assert.equal(cell.eligible, true)
  })

  test('kết quả "Kiểm" một ô: vị trí và mã từ ô máy chủ trả', () => {
    const result = pickerCellOf(slot(3, 1, 'EMPTY', [], 'H2', 5))
    assert.deepEqual(result.at, { row: 3, tier: 1 })
    assert.equal(result.code, 'H2-5-3-1')
    assert.equal(result.eligible, true)
  })
})

describe('shortLabel', () => {
  test('ô đạt: không có nhãn ngắn', () => {
    assert.equal(shortLabel(cell('EMPTY', []), LABELS), null)
  })

  test('mã HC đầu tiên', () => {
    assert.equal(shortLabel(cell('EMPTY', [HC2, HC4]), LABELS), 'HC-2')
    assert.equal(shortLabel(cell('OCCUPIED', [{ code: 'HC-1', message: 'Vi phạm HC-1: ô đã có container.' }]), LABELS), 'HC-1')
  })

  test('ô nguồn và ORDER_BLOCKED có nhãn riêng; HC đứng trước ORDER_BLOCKED', () => {
    assert.equal(shortLabel(cell('SOURCE', [{ code: 'SOURCE', message: 'Container đang ở ô này.' }]), LABELS), 'Nguồn')
    const blocked: SlotIssueOut = { code: 'ORDER_BLOCKED', message: 'Ô phía dưới đang giữ chỗ cho lệnh L-000007 đang tạm dừng.' }
    assert.equal(shortLabel(cell('EMPTY', [blocked]), LABELS), 'Chặn')
    assert.equal(shortLabel(cell('EMPTY', [blocked, HC4]), LABELS), 'HC-4')
  })

  test('không đạt mà không có lý do đọc được: nhãn chung', () => {
    assert.equal(shortLabel(cell('MISSING', []), LABELS), '—')
    assert.equal(shortLabel(cell('EMPTY', [{ code: 'FUTURE', message: 'Lý do mới.' }]), LABELS), '—')
  })
})

describe('tên đọc và lý do', () => {
  test('ô đạt: "F6-12-3-2, Trống", đang chọn thì thêm', () => {
    assert.equal(pickerCellName(cell('EMPTY', []), WORDS, LABELS, false), 'F6-12-3-2, Trống')
    assert.equal(pickerCellName(cell('EMPTY', []), WORDS, LABELS, true), 'F6-12-3-2, Trống, đang chọn')
  })

  test('ô không đạt: tên ngắn "F6-12-3-2, không đạt HC-2" (mã HC đầu), không chứa câu lý do', () => {
    assert.equal(pickerCellName(cell('EMPTY', [HC2, HC4]), WORDS, LABELS, false), 'F6-12-3-2, không đạt HC-2')
    assert.equal(
      pickerCellName(cell('OCCUPIED', [{ code: 'HC-1', message: 'Vi phạm HC-1: ô F6-12-3-2 đã có container.' }, HC4]), WORDS, LABELS, false),
      'F6-12-3-2, Có container, không đạt HC-1',
    )
    assert.equal(
      pickerCellName(cell('RESERVED', [{ code: 'HC-1', message: 'Vi phạm HC-1: ô F6-12-3-2 đang giữ chỗ cho lệnh khác.' }]), WORDS, LABELS, false),
      'F6-12-3-2, Giữ chỗ, không đạt HC-1',
    )
  })

  test('ô nguồn, ô phụ thuộc lệnh tạm dừng: nhãn ngắn riêng; ô thiếu hay mã lạ: chỉ "không đạt"', () => {
    assert.equal(
      pickerCellName(cell('SOURCE', [{ code: 'SOURCE', message: 'Container đang ở ô này.' }]), WORDS, LABELS, false),
      'F6-12-3-2, không đạt Nguồn',
    )
    const blocked: SlotIssueOut = { code: 'ORDER_BLOCKED', message: 'Ô phía dưới đang giữ chỗ cho lệnh L-000007 đang tạm dừng.' }
    assert.equal(pickerCellName(cell('EMPTY', [blocked]), WORDS, LABELS, false), 'F6-12-3-2, không đạt Chặn')
    assert.equal(pickerCellName(cell('MISSING', []), WORDS, LABELS, false), 'F6-12-3-2, không đạt')
    assert.equal(pickerCellName(cell('EMPTY', [{ code: 'FUTURE', message: 'Lý do mới.' }]), WORDS, LABELS, false), 'F6-12-3-2, không đạt')
  })

  test('dòng lý do đầy đủ: câu nguyên văn của máy chủ; ô đạt không có dòng nào', () => {
    assert.deepEqual(reasonLines(cell('EMPTY', [HC2, HC4]), WORDS.noReason), [HC2.message, HC4.message])
    assert.deepEqual(reasonLines(cell('EMPTY', []), WORDS.noReason), [])
    assert.deepEqual(reasonLines(cell('MISSING', []), WORDS.noReason), [WORDS.noReason])
  })

  test('violationLine: câu có mã giữ nguyên; câu HC thiếu mã thì thêm mã phía trước; mã khác HC giữ câu', () => {
    assert.equal(violationLine(HC4), HC4.message)
    assert.equal(violationLine({ code: 'HC-5', message: 'block F5 không phải khu reefer.' }), 'HC-5: block F5 không phải khu reefer.')
    assert.equal(violationLine({ code: 'SOURCE', message: 'Container đang ở ô này.' }), 'Container đang ở ô này.')
  })
})
