import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { AttentionAction, AttentionItemOut, SlotSchema } from '../../src/client/types.gen.ts'
import {
  isOrderGone,
  pickerStart,
  retargetFailure,
  retargetItem,
  retargetToast,
  submitBlock,
  type RetargetError,
} from '../../src/features/retarget/retarget.ts'

// Story 4.7 phần C: trang "Chọn ô mới": tìm mục của lệnh, block/bay mở sẵn, nút "Chọn ô này", câu toast
// và cách xử lý từng lỗi của POST …/retarget.

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

function item(code: string, action: AttentionAction): AttentionItemOut {
  return {
    action,
    kind: 'SUSPENDED',
    cascade_count: 0,
    reason: 'Ô đích đã có container.',
    order: {
      id: 1,
      code,
      kind: 'TRANSFER',
      kind_label: 'Dời container',
      container: { id: 3, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: null,
      source: slot('F5-31-2-1'),
      target: slot('F6-12-3-1'),
      status: 'SUSPENDED',
      status_label: 'Tạm dừng',
      version: 2,
      target_version: 1,
    },
  }
}

const error = (status: number | null, code: string, fields: Record<string, string[]> = {}): RetargetError => ({ status, code, fields })

describe('retargetItem', () => {
  test('mục CHOOSE_SLOT của đúng mã (không phân biệt hoa thường); mục khác hành động hay mã khác thì null', () => {
    const items = [item('L-000001', 'OPEN_MAP'), item('L-000002', 'CHOOSE_SLOT')]
    assert.equal(retargetItem(items, 'l-000002')?.order.code, 'L-000002')
    assert.equal(retargetItem(items, 'L-000001'), null)
    assert.equal(retargetItem(items, 'L-000009'), null)
  })
})

describe('pickerStart', () => {
  test('ô đích cũ trước, không có thì ô nguồn, cả hai rỗng thì null', () => {
    assert.deepEqual(pickerStart({ target: slot('F6-12-3-1'), source: slot('F5-31-2-1') }), { block: 'F6', bay: 12 })
    assert.deepEqual(pickerStart({ target: null, source: slot('F5-31-2-1') }), { block: 'F5', bay: 31 })
    assert.equal(pickerStart({ target: null, source: null }), null)
  })
})

describe('submitBlock', () => {
  test('chưa chọn ô: "target"; có ô mà lý do rỗng hay chỉ khoảng trắng: "reason"; đủ: null', () => {
    assert.equal(submitBlock(null, 'có lý do'), 'target')
    assert.equal(submitBlock(null, ''), 'target')
    assert.equal(submitBlock('F6-12-3-1', '   '), 'reason')
    assert.equal(submitBlock('F6-12-3-1', 'Ô cũ đã có container'), null)
  })
})

describe('retargetToast', () => {
  const words = { done: (cell: string, code: string) => `Đã chọn ô ${cell} cho ${code}.`, stillPaused: 'Lệnh vẫn tạm dừng.' }

  test('lệnh chạy tiếp: một câu; còn tạm dừng vì lý do khác: thêm "Lệnh vẫn tạm dừng."', () => {
    assert.equal(
      retargetToast({ code: 'L-000002', status: 'RELEASED', target: { code: 'F6-12-2-1' } }, 'F6-12-2-1', words),
      'Đã chọn ô F6-12-2-1 cho L-000002.',
    )
    assert.equal(
      retargetToast({ code: 'L-000002', status: 'SUSPENDED', target: null }, 'F6-12-2-1', words),
      'Đã chọn ô F6-12-2-1 cho L-000002. Lệnh vẫn tạm dừng.',
    )
  })
})

describe('retargetFailure', () => {
  test('mỗi lỗi một cách xử lý', () => {
    assert.equal(retargetFailure(error(401, 'NOT_AUTHENTICATED')), 'signIn')
    assert.equal(retargetFailure(error(null, 'NETWORK_ERROR')), 'retry')
    assert.equal(retargetFailure(error(503, 'SERVER_ERROR')), 'retry')
    assert.equal(retargetFailure(error(404, 'NOT_FOUND')), 'gone')
    assert.equal(retargetFailure(error(409, 'INVALID_TRANSITION')), 'gone')
    assert.equal(retargetFailure(error(409, 'SLOT_TAKEN')), 'slot')
    assert.equal(retargetFailure(error(409, 'HC_VIOLATION')), 'slot')
    assert.equal(retargetFailure(error(409, 'ORDER_BLOCKED')), 'blocked')
    assert.equal(retargetFailure(error(409, 'STALE_VERSION')), 'stale')
    assert.equal(retargetFailure(error(422, 'REASON_REQUIRED')), 'reason')
    assert.equal(retargetFailure(error(422, 'VALIDATION_ERROR', { reason: ['Tối đa 500 ký tự.'] })), 'reason')
    assert.equal(retargetFailure(error(422, 'VALIDATION_ERROR', { target: ['Mã ô sai dạng.'] })), 'target')
    assert.equal(retargetFailure(error(403, 'PERMISSION_DENIED')), 'other')
  })

  test('isOrderGone: 404 và 409 INVALID_TRANSITION lúc đọc hay kiểm ô', () => {
    assert.equal(isOrderGone(error(404, 'NOT_FOUND')), true)
    assert.equal(isOrderGone(error(409, 'INVALID_TRANSITION')), true)
    assert.equal(isOrderGone(error(409, 'SLOT_TAKEN')), false)
    assert.equal(isOrderGone(error(422, 'VALIDATION_ERROR')), false)
  })
})
