import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { clampPosition, gridKeyAction, type GridKey } from '../../src/features/yard-block/grid-nav.ts'

// Di chuyển bàn phím trong lưới row × tier (mặt cắt D2 và bộ chọn ô, story 4.3 phần B): tier 1 ở dưới,
// row 1 bên trái, không ra ngoài lưới.

const SIZE = { rows: 6, tiers: 4 }

function key(name: string, extra: Partial<GridKey> = {}): GridKey {
  return { key: name, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...extra }
}

describe('gridKeyAction', () => {
  test('mũi tên: ↑ lên tier trên, ↓ xuống tier dưới, ← → sang row bên cạnh', () => {
    const from = { row: 3, tier: 2 }
    assert.deepEqual(gridKeyAction(key('ArrowUp'), from, SIZE), { kind: 'move', to: { row: 3, tier: 3 } })
    assert.deepEqual(gridKeyAction(key('ArrowDown'), from, SIZE), { kind: 'move', to: { row: 3, tier: 1 } })
    assert.deepEqual(gridKeyAction(key('ArrowLeft'), from, SIZE), { kind: 'move', to: { row: 2, tier: 2 } })
    assert.deepEqual(gridKeyAction(key('ArrowRight'), from, SIZE), { kind: 'move', to: { row: 4, tier: 2 } })
  })

  test('biên lưới: đứng yên ở ô biên', () => {
    assert.deepEqual(gridKeyAction(key('ArrowLeft'), { row: 1, tier: 1 }, SIZE), { kind: 'move', to: { row: 1, tier: 1 } })
    assert.deepEqual(gridKeyAction(key('ArrowDown'), { row: 1, tier: 1 }, SIZE), { kind: 'move', to: { row: 1, tier: 1 } })
    assert.deepEqual(gridKeyAction(key('ArrowRight'), { row: 6, tier: 4 }, SIZE), { kind: 'move', to: { row: 6, tier: 4 } })
    assert.deepEqual(gridKeyAction(key('ArrowUp'), { row: 6, tier: 4 }, SIZE), { kind: 'move', to: { row: 6, tier: 4 } })
  })

  test('Home/End về row đầu/cuối của tier; Ctrl+Home về R1 tier trên cùng, Ctrl+End về row cuối tier 1', () => {
    const from = { row: 3, tier: 2 }
    assert.deepEqual(gridKeyAction(key('Home'), from, SIZE), { kind: 'move', to: { row: 1, tier: 2 } })
    assert.deepEqual(gridKeyAction(key('End'), from, SIZE), { kind: 'move', to: { row: 6, tier: 2 } })
    assert.deepEqual(gridKeyAction(key('Home', { ctrlKey: true }), from, SIZE), { kind: 'move', to: { row: 1, tier: 4 } })
    assert.deepEqual(gridKeyAction(key('End', { metaKey: true }), from, SIZE), { kind: 'move', to: { row: 6, tier: 1 } })
  })

  test('Enter và Space là chọn', () => {
    assert.deepEqual(gridKeyAction(key('Enter'), { row: 1, tier: 1 }, SIZE), { kind: 'select' })
    assert.deepEqual(gridKeyAction(key(' '), { row: 1, tier: 1 }, SIZE), { kind: 'select' })
  })

  test('phím khác, phím có Alt/Shift, Ctrl+mũi tên: không xử lý (để trình duyệt)', () => {
    const from = { row: 1, tier: 1 }
    assert.equal(gridKeyAction(key('a'), from, SIZE), null)
    assert.equal(gridKeyAction(key('Tab'), from, SIZE), null)
    assert.equal(gridKeyAction(key('ArrowLeft', { altKey: true }), from, SIZE), null)
    assert.equal(gridKeyAction(key('ArrowUp', { shiftKey: true }), from, SIZE), null)
    assert.equal(gridKeyAction(key('ArrowUp', { ctrlKey: true }), from, SIZE), null)
    assert.equal(gridKeyAction(key('Enter', { ctrlKey: true }), from, SIZE), null)
  })

  test('con trỏ ngoài lưới (bố cục vừa thu nhỏ): tính từ ô đã kẹp', () => {
    assert.deepEqual(gridKeyAction(key('ArrowLeft'), { row: 9, tier: 7 }, SIZE), { kind: 'move', to: { row: 5, tier: 4 } })
  })
})

describe('clampPosition', () => {
  test('kẹp row và tier vào 1..rows, 1..tiers', () => {
    assert.deepEqual(clampPosition({ row: 0, tier: 9 }, SIZE), { row: 1, tier: 4 })
    assert.deepEqual(clampPosition({ row: 8, tier: -1 }, SIZE), { row: 6, tier: 1 })
    assert.deepEqual(clampPosition({ row: 2, tier: 3 }, SIZE), { row: 2, tier: 3 })
  })
})
