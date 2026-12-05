import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  applyQueue,
  diffQueue,
  NO_RTG,
  pendingButton,
  queueAnnouncement,
  queueFilterKey,
  receiveQueue,
  releaseQueue,
  routeParts,
  sourceChip,
  statusChip,
  validateQueueSearch,
  type QueueSnapshot,
  type QueueView,
} from '../../src/features/work-orders/queue.ts'

// D5 · Hàng đợi (story 4.4 phần B): đọc lọc RTG trong URL, chip trạng thái và chip nguồn, so sánh hai
// danh sách, bản chụp đang hiện (giữ thứ tự khi đang thao tác, "Mới", câu aria-live).

interface Row {
  id: number
  status: string
}

const row = (id: number, status = 'RELEASED'): Row => ({ id, status })
const snap = (rows: Row[], count = rows.length, updatedAt?: number): QueueSnapshot<Row> => ({ rows, count, updatedAt })
const WORDS = {
  added: (n: number) => `${n} lệnh mới`,
  removed: (n: number) => `${n} lệnh rời hàng đợi`,
  pendingNew: (n: number) => `${n} lệnh mới đang chờ`,
  pendingUpdate: () => 'Có thay đổi đang chờ',
}

function first(rows: Row[], key = ''): QueueView<Row> {
  return receiveQueue<Row>(null, key, snap(rows), false)
}

describe('validateQueueSearch', () => {
  test('mã RTG giữ nguyên; chữ thường, khoảng trắng hai đầu được chuẩn hóa', () => {
    assert.deepEqual(validateQueueSearch({ rtg: 'RTG-07' }), { rtg: 'RTG-07' })
    assert.deepEqual(validateQueueSearch({ rtg: ' rtg-07 ' }), { rtg: 'RTG-07' })
    assert.deepEqual(validateQueueSearch({ rtg: 15 }), { rtg: '15' })
  })

  test('none là lọc "Chưa có RTG"', () => {
    assert.deepEqual(validateQueueSearch({ rtg: 'none' }), { rtg: NO_RTG })
    assert.deepEqual(validateQueueSearch({ rtg: 'NONE' }), { rtg: NO_RTG })
  })

  test('giá trị lạ thì bỏ, khóa vẫn được ghi rõ', () => {
    for (const rtg of [undefined, '', 'R', 'RTG 07', 'RTG_07', 'A'.repeat(21), ['RTG-07'], {}, true, 1.5]) {
      const result = validateQueueSearch({ rtg })
      assert.deepEqual(result, { rtg: undefined }, String(rtg))
      assert.equal(Object.hasOwn(result, 'rtg'), true)
    }
  })

  test('khóa lọc: "Tất cả" là chuỗi rỗng', () => {
    assert.equal(queueFilterKey({}), '')
    assert.equal(queueFilterKey({ rtg: 'RTG-07' }), 'RTG-07')
  })
})

describe('chip', () => {
  test('trạng thái: Lập kế hoạch, Chờ duyệt → pending; Đã phát hành → released; Đang làm → in-progress; Tạm dừng → paused', () => {
    assert.equal(statusChip('PLANNING'), 'pending')
    assert.equal(statusChip('PENDING_APPROVAL'), 'pending')
    assert.equal(statusChip('RELEASED'), 'released')
    assert.equal(statusChip('IN_PROGRESS'), 'in-progress')
    assert.equal(statusChip('SUSPENDED'), 'paused')
  })

  test('nguồn: Thủ công (bút), MIP, Dự phòng; không có nguồn thì null', () => {
    assert.deepEqual(sourceChip('MANUAL'), { labelKey: 'queue.source.MANUAL', icon: 'pen' })
    assert.deepEqual(sourceChip('SUGGESTION'), { labelKey: 'queue.source.SUGGESTION', icon: 'mip' })
    assert.deepEqual(sourceChip('FALLBACK'), { labelKey: 'queue.source.FALLBACK', icon: 'fallback' })
    assert.equal(sourceChip(null), null)
  })

  test('từ → đến: mã ô, thiếu thì dấu gạch', () => {
    const slot = (code: string) => ({ code, block_code: code.split('-')[0], bay: 1, row: 1, tier: 1 })
    assert.deepEqual(routeParts({ source: slot('F5-31-2-1'), target: slot('F6-12-3-1') }, '—'), {
      from: 'F5-31-2-1',
      to: 'F6-12-3-1',
    })
    assert.deepEqual(routeParts({ source: null, target: null }, '—'), { from: '—', to: '—' })
  })

  test('story 6.5 phần B: lệnh xếp tàu không có ô đích thì đích là chữ "Làn xe · STS" (D5 và thẻ cabin)', () => {
    const slot = (code: string) => ({ code, block_code: code.split('-')[0], bay: 1, row: 1, tier: 1 })
    const lane = 'Làn xe · STS'
    assert.deepEqual(routeParts({ kind: 'LOAD', source: slot('F6-20-1-1'), target: null }, '—', lane), {
      from: 'F6-20-1-1',
      to: lane,
    })
    // Không truyền chữ: dấu gạch.
    assert.deepEqual(routeParts({ kind: 'LOAD', source: slot('F6-20-1-1'), target: null }, '—'), {
      from: 'F6-20-1-1',
      to: '—',
    })
    // Lệnh khác không có ô đích vẫn là dấu gạch; lệnh LOAD có ô đích (không xảy ra) giữ mã ô.
    assert.equal(routeParts({ kind: 'TRANSFER', source: null, target: null }, '—', lane).to, '—')
    assert.equal(routeParts({ kind: 'LOAD', source: null, target: slot('F6-12-3-1') }, '—', lane).to, 'F6-12-3-1')
  })
})

describe('diffQueue', () => {
  test('lệnh mới theo thứ tự danh sách mới, lệnh rời hàng đợi', () => {
    assert.deepEqual(diffQueue([row(1), row(2), row(3)], [row(4), row(1), row(3), row(5)]), {
      added: [4, 5],
      removed: [2],
      changed: true,
    })
  })

  test('giống hệt: không có thay đổi', () => {
    assert.deepEqual(diffQueue([row(1), row(2)], [row(1), row(2)]), { added: [], removed: [], changed: false })
  })

  test('chỉ đổi thứ tự hay nội dung một dòng: có thay đổi, không có lệnh mới', () => {
    assert.deepEqual(diffQueue([row(1), row(2)], [row(2), row(1)]), { added: [], removed: [], changed: true })
    assert.deepEqual(diffQueue([row(1), row(2)], [row(1), row(2, 'SUSPENDED')]), { added: [], removed: [], changed: true })
  })
})

describe('bản chụp đang hiện', () => {
  test('lần tải đầu: không có "Mới", không có câu', () => {
    const view = first([row(1), row(2), row(3)])
    assert.deepEqual(view.newIds, [])
    assert.equal(view.announcement, null)
    assert.equal(view.pending, null)
  })

  test('không thao tác: áp ngay, dòng mới là "Mới", câu đếm lệnh mới và lệnh rời', () => {
    const view = receiveQueue(first([row(1), row(2), row(3)]), '', snap([row(1), row(4), row(3), row(5)]), false)
    assert.deepEqual(view.snapshot.rows.map((item) => item.id), [1, 4, 3, 5])
    assert.deepEqual(view.newIds, [4, 5])
    assert.deepEqual(view.announcement, { added: 2, removed: 1, seq: 1 })
  })

  test('đang thao tác: thứ tự giữ nguyên, danh sách mới chờ (đọc một câu "đang chờ"); rời bảng thì áp', () => {
    const shown = first([row(1), row(2), row(3)])
    const held = receiveQueue(shown, '', snap([row(4), row(1), row(2), row(3), row(5)]), true)
    assert.deepEqual(held.snapshot.rows.map((item) => item.id), [1, 2, 3])
    assert.deepEqual(held.newIds, [])
    assert.deepEqual(held.announcement, { added: 2, removed: 0, pending: true, seq: 1 })
    assert.deepEqual(pendingButton(held), { kind: 'new', count: 2 })

    // Lần poll sau, danh sách chờ đổi: không đọc lại.
    const again = receiveQueue(held, '', snap([row(4), row(1), row(2), row(3), row(5), row(6)]), true)
    assert.deepEqual(again.announcement, held.announcement)
    assert.deepEqual(pendingButton(again), { kind: 'new', count: 3 })

    const released = releaseQueue(held)
    assert.deepEqual(released.snapshot.rows.map((item) => item.id), [4, 1, 2, 3, 5])
    assert.deepEqual(released.newIds, [4, 5])
    assert.equal(released.pending, null)
    assert.deepEqual(released.announcement, { added: 2, removed: 0, seq: 2 })
    assert.equal(pendingButton(released), null)
  })

  test('đang thao tác, chỉ đổi nội dung dòng: áp ngay tại chỗ, không có gì chờ, giữ nhãn "Mới"', () => {
    const shown = receiveQueue(first([row(1)]), '', snap([row(1), row(2)]), false)
    const next = receiveQueue(shown, '', snap([row(1), row(2, 'IN_PROGRESS')], 2, 9_000), true)
    assert.equal(next.pending, null)
    assert.equal(pendingButton(next), null)
    assert.equal(next.snapshot.rows[1].status, 'IN_PROGRESS')
    assert.equal(next.snapshot.updatedAt, 9_000)
    assert.deepEqual(next.newIds, [2])
    // Không có lệnh mới hay lệnh rời: không đọc câu mới.
    assert.deepEqual(next.announcement, shown.announcement)
  })

  test('đang thao tác, chỉ tổng số đổi: cập nhật số ngay, không có gì chờ', () => {
    const shown = first([row(1), row(2)])
    const next = receiveQueue(shown, '', snap([row(1), row(2)], 250), true)
    assert.equal(next.pending, null)
    assert.equal(next.snapshot.count, 250)
    assert.deepEqual(next.newIds, [])
  })

  test('đang thao tác, chỉ đổi thứ tự hay có lệnh rời: chờ ở nút "Cập nhật bảng", câu "Có thay đổi đang chờ."', () => {
    const shown = first([row(1), row(2), row(3)])
    const reordered = receiveQueue(shown, '', snap([row(2), row(1), row(3)]), true)
    assert.deepEqual(reordered.snapshot.rows.map((item) => item.id), [1, 2, 3])
    assert.deepEqual(pendingButton(reordered), { kind: 'update' })
    const removed = receiveQueue(shown, '', snap([row(1), row(3)]), true)
    assert.deepEqual(pendingButton(removed), { kind: 'update' })
    assert.equal(queueAnnouncement(removed.announcement!, WORDS), 'Có thay đổi đang chờ.')
    // Áp chỉ đổi thứ tự: câu "đang chờ" bỏ, không đọc câu nào.
    assert.equal(releaseQueue(reordered).announcement, null)
  })

  test('đang thao tác, danh sách về giống hệt: không có gì chờ', () => {
    const shown = first([row(1), row(2)])
    const held = receiveQueue(shown, '', snap([row(4)]), true)
    assert.notEqual(held.pending, null)
    assert.equal(receiveQueue(held, '', snap([row(1), row(2)]), true).pending, null)
  })

  test('đổi lọc: thay thẳng, không "Mới", không câu mới, bỏ danh sách chờ', () => {
    const shown = receiveQueue(first([row(1)]), '', snap([row(1), row(2)]), false)
    const held = receiveQueue(shown, '', snap([row(1), row(2), row(9)]), true)
    const switched = receiveQueue(held, 'RTG-07', snap([row(7), row(8)]), true)
    assert.equal(switched.key, 'RTG-07')
    assert.deepEqual(switched.snapshot.rows.map((item) => item.id), [7, 8])
    assert.deepEqual(switched.newIds, [])
    assert.equal(switched.pending, null)
    // Câu "… đang chờ." của lọc cũ bỏ, không có câu mới.
    assert.equal(held.announcement?.pending, true)
    assert.equal(switched.announcement, null)
    // Đổi lọc khi không có gì chờ: giữ nguyên câu cũ (không đọc lại).
    assert.deepEqual(receiveQueue(shown, 'RTG-07', snap([row(7)]), false).announcement, shown.announcement)
  })

  test('"Mới" giữ tới lần áp kế tiếp có lệnh mới hay lệnh rời; lần về giống hệt thì giữ nguyên bản chụp', () => {
    const shown = receiveQueue(first([row(1)]), '', snap([row(1), row(2)]), false)
    assert.equal(receiveQueue(shown, '', snap([row(1), row(2)]), false), shown)
    const content = applyQueue(shown, snap([row(1), row(2, 'IN_PROGRESS')]))
    assert.deepEqual(content.newIds, [2])
    const reordered = applyQueue(content, snap([row(2, 'IN_PROGRESS'), row(1)]))
    assert.deepEqual(reordered.newIds, [2])
    const removed = applyQueue(reordered, snap([row(2, 'IN_PROGRESS')]))
    assert.deepEqual(removed.newIds, [])
  })

  test('mỗi lần áp có lệnh mới hay lệnh rời thì seq tăng (câu giống nhau vẫn được đọc lại)', () => {
    const one = receiveQueue(first([row(1)]), '', snap([row(1), row(2)]), false)
    const two = receiveQueue(one, '', snap([row(1), row(2), row(3)]), false)
    assert.deepEqual(two.announcement, { added: 1, removed: 0, seq: 2 })
  })

  test('chỉ tổng số đổi (cắt 200 dòng): cập nhật số, không tính là thay đổi dòng', () => {
    const shown = first([row(1)])
    const next = receiveQueue(shown, '', snap([row(1)], 250), false)
    assert.equal(next.snapshot.count, 250)
    assert.deepEqual(next.newIds, [])
  })
})

describe('queueAnnouncement', () => {
  test('một câu, kết bằng dấu chấm', () => {
    assert.equal(queueAnnouncement({ added: 2, removed: 1 }, WORDS), '2 lệnh mới, 1 lệnh rời hàng đợi.')
    assert.equal(queueAnnouncement({ added: 2, removed: 0 }, WORDS), '2 lệnh mới.')
    assert.equal(queueAnnouncement({ added: 0, removed: 3 }, WORDS), '3 lệnh rời hàng đợi.')
  })

  test('danh sách chờ: "2 lệnh mới đang chờ." hoặc "Có thay đổi đang chờ."', () => {
    assert.equal(queueAnnouncement({ added: 2, removed: 1, pending: true }, WORDS), '2 lệnh mới đang chờ.')
    assert.equal(queueAnnouncement({ added: 0, removed: 1, pending: true }, WORDS), 'Có thay đổi đang chờ.')
  })

  test('không có gì thì im lặng', () => {
    assert.equal(queueAnnouncement({ added: 0, removed: 0 }, WORDS), '')
  })
})
