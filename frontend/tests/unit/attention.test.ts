import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { AttentionAction, AttentionItemOut, AttentionKind, SlotSchema } from '../../src/client/types.gen.ts'
import {
  attentionAnnouncement,
  attentionLink,
  attentionRows,
  kindChip,
  orderRoute,
  orderTitle,
  pendingLabel,
  type Translate,
} from '../../src/features/yard-overview/attention.ts'
import { pendingButton, receiveQueue, type QueueSnapshot } from '../../src/features/work-orders/queue.ts'

// Story 4.7 phần C: cột "Cần xử lý" của D1: hành động → link, dòng xem của thẻ, chip loại, câu thông báo
// và nút của danh sách chờ (luật cập nhật trực tiếp dùng lại của D5).

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<
  string,
  unknown
>

/** `t` giả: đọc khóa có dấu chấm trong common.json, thay `{{x}}`. */
const t: Translate = (key, options = {}) => {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], common)
  assert.equal(typeof value, 'string', `thiếu khóa dịch ${key}`)
  return (value as string).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(options[name]))
}

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

function item(id: number, kind: AttentionKind, action: AttentionAction, extra: Partial<AttentionItemOut['order']> = {}): AttentionItemOut {
  return {
    action,
    kind,
    cascade_count: 0,
    reason: 'Ô đích đã có container.',
    order: {
      id,
      code: `L-${String(id).padStart(6, '0')}`,
      kind: 'TRANSFER',
      kind_label: 'Dời container',
      container: { id: 10 + id, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: 'RTG-07',
      source: slot('F5-31-2-1'),
      target: slot('F6-12-3-1'),
      status: 'SUSPENDED',
      status_label: 'Tạm dừng',
      version: 3,
      target_version: 1,
      ...extra,
    },
  }
}

describe('attentionLink', () => {
  test('CHOOSE_SLOT: "Chọn ô mới" chỉ khi có quyền; Quản lý không có hành động', () => {
    const choose = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    assert.deepEqual(attentionLink(choose, true), { kind: 'choose', code: 'L-000001' })
    assert.equal(attentionLink(choose, false), null)
  })

  test('OPEN_MAP: mặt cắt bay của ô nguồn, `o=` row-tier; nguồn rỗng thì ô đích; cả hai rỗng thì không link', () => {
    assert.deepEqual(attentionLink(item(2, 'SUSPENDED', 'OPEN_MAP'), false), { kind: 'map', block: 'F5', bay: '31', o: '2-1' })
    assert.deepEqual(attentionLink(item(3, 'SUSPENDED', 'OPEN_MAP', { source: null }), true), {
      kind: 'map',
      block: 'F6',
      bay: '12',
      o: '3-1',
    })
    assert.equal(attentionLink(item(4, 'SUSPENDED', 'OPEN_MAP', { source: null, target: null }), true), null)
  })

  test('OPEN_QUEUE: /hang-doi; mục "Chưa có RTG" lọc `rtg=none`, mục "Bị chặn" không lọc', () => {
    assert.deepEqual(attentionLink(item(5, 'NO_RTG', 'OPEN_QUEUE'), false), { kind: 'queue', rtg: 'none' })
    assert.deepEqual(attentionLink(item(6, 'BLOCKED', 'OPEN_QUEUE'), true), { kind: 'queue', rtg: undefined })
  })
})

describe('dòng xem của thẻ', () => {
  test('"mã · loại", từ → đến (thiếu thì —), chip loại có chữ trong file dịch', () => {
    const one = item(931, 'SUSPENDED', 'CHOOSE_SLOT')
    assert.equal(orderTitle(one.order), 'L-000931 · Dời container')
    assert.deepEqual(orderRoute(one.order, '—'), { from: 'F5-31-2-1', to: 'F6-12-3-1' })
    assert.deepEqual(orderRoute({ source: null, target: null }, '—'), { from: '—', to: '—' })
    assert.equal(kindChip('SUSPENDED').variant, 'paused')
    assert.deepEqual(
      (['SUSPENDED', 'BLOCKED', 'NO_RTG'] as const).map((kind) => t(kindChip(kind).labelKey)),
      ['Tạm dừng', 'Bị chặn', 'Chưa có RTG'],
    )
  })

  test('id của dòng là id lệnh, giữ đúng thứ tự máy chủ', () => {
    const rows = attentionRows([item(9, 'NO_RTG', 'OPEN_QUEUE'), item(2, 'SUSPENDED', 'CHOOSE_SLOT')])
    assert.deepEqual(
      rows.map((row) => row.id),
      [9, 2],
    )
  })
})

describe('cập nhật trực tiếp', () => {
  const snap = (items: AttentionItemOut[]): QueueSnapshot<ReturnType<typeof attentionRows>[number]> => ({
    rows: attentionRows(items),
    count: items.length,
  })

  test('câu thông báo: "2 mục cần xử lý mới.", "1 mục rời danh sách.", "1 mục mới đang chờ."', () => {
    assert.equal(attentionAnnouncement({ added: 2, removed: 0 }, t), '2 mục cần xử lý mới.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 1 }, t), '1 mục rời danh sách.')
    assert.equal(attentionAnnouncement({ added: 1, removed: 0, pending: true }, t), '1 mục mới đang chờ.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 1, pending: true }, t), 'Có thay đổi đang chờ.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 0 }, t), '')
  })

  test('đang focus trong cột: danh sách giữ nguyên, nút "1 mục mới"; rời cột thì áp, mục mới mang "Mới"', () => {
    const a = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    const b = item(2, 'NO_RTG', 'OPEN_QUEUE')
    const first = receiveQueue(null, '', snap([a]), false)
    const held = receiveQueue(first, '', snap([b, a]), true)
    assert.deepEqual(
      held.snapshot.rows.map((row) => row.id),
      [1],
    )
    const button = pendingButton(held)
    assert.deepEqual(button, { kind: 'new', count: 1 })
    assert.equal(pendingLabel(button!, t), '1 mục mới')
    const applied = receiveQueue(held, '', snap([b, a]), false)
    assert.deepEqual(applied.newIds, [2])
    assert.equal(attentionAnnouncement(applied.announcement!, t), '1 mục cần xử lý mới.')
  })

  test('chỉ đổi thứ tự khi đang focus: nút "Cập nhật danh sách"', () => {
    const a = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    const b = item(2, 'BLOCKED', 'OPEN_QUEUE')
    const first = receiveQueue(null, '', snap([a, b]), false)
    const held = receiveQueue(first, '', snap([b, a]), true)
    assert.equal(pendingLabel(pendingButton(held)!, t), 'Cập nhật danh sách')
  })
})
