import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { CabinOrderOut, CabinOrdersOut, OrderStatus, TargetChangeOut } from '../../src/client/types.gen.ts'
import { cabinData, receiveCabin } from '../../src/features/cabin/cabin-live.ts'
import {
  ackCabin,
  ackErrorView,
  clearTargetChange,
  clearTargetChangeRows,
  targetChangeAnnouncement,
  targetChangeKey,
  targetChangeLine,
  watchTargetChanges,
} from '../../src/features/cabin/cabin-target-change.ts'

// Story 4.8 phần C: R1 · Cabin RTG, "Ô đích đổi": dòng thay đổi, khi nào vùng assertive báo (khóa theo lệnh
// và `target_version`, không báo ở lần tải đầu), ánh xạ lỗi của "Đã xem", xóa `target_change` sau khi xem.

const DASH = '—'
const STATUS_LABELS: Record<OrderStatus, string> = {
  PLANNING: 'Đang lập',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
  DONE: 'Hoàn thành',
  CANCELLED: 'Đã hủy',
}

const CHANGE: TargetChangeOut = { from: 'F5-31-2-3', by: 'Misu', at: '2026-12-02T08:00:00Z' }

function slot(code: string) {
  const [block_code, bay, row, tier] = code.split('-')
  return { code, block_code, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

function order(id: number, extra: Partial<CabinOrderOut> = {}, status: OrderStatus = 'IN_PROGRESS'): CabinOrderOut {
  return {
    id,
    code: `L-${String(id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: { id: id + 100, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    source: slot('F5-30-1-1'),
    target: slot('F6-12-3-1'),
    target_source: 'MANUAL',
    target_version: 2,
    rtg_id: 7,
    priority_reason: 'Theo thời điểm tạo',
    issue: null,
    cut_off: null,
    sts: null,
    started_by_me: false,
    version: 3,
    target_change: null,
    reshuffle: null,
    reshuffled: null,
    ...extra,
  }
}

function orders(current: CabinOrderOut | null, next: CabinOrderOut[] = []): CabinOrdersOut {
  return { rtg_code: 'RTG-07', current, next, count: current ? 1 + next.length : 0 }
}

describe('targetChangeLine: dòng "Ô đích đổi"', () => {
  test('có target_change: ô đã biết → ô đích hiện tại · người đổi', () => {
    assert.deepEqual(targetChangeLine(order(1, { target_change: CHANGE }), DASH), {
      from: 'F5-31-2-3',
      to: 'F6-12-3-1',
      by: 'Misu',
    })
  })

  test('không có target_change: null (thẻ như trước)', () => {
    assert.equal(targetChangeLine(order(1), DASH), null)
  })

  test('ô đích hiện tại rỗng: gạch ngang', () => {
    assert.equal(targetChangeLine(order(1, { target: null, target_change: CHANGE }), DASH)?.to, DASH)
  })
})

describe('watchTargetChanges: khi nào phải báo', () => {
  test('lần tải đầu: ghi nhận cặp đang có, không báo', () => {
    const rows = [order(1, { target_change: CHANGE }), order(2)]
    const { watch, alerts } = watchTargetChanges(null, 'RTG-07', rows, DASH)
    assert.deepEqual(alerts, [])
    assert.deepEqual([...watch.seen], ['1:2'])
    assert.equal(watch.key, 'RTG-07')
  })

  test('cặp mới có target_change: báo đúng một lần; lần sau cùng cặp không báo, giữ nguyên watch', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1)], DASH)
    const changed = [order(1, { target_change: CHANGE })]
    const second = watchTargetChanges(first.watch, 'RTG-07', changed, DASH)
    assert.deepEqual(second.alerts, [{ code: 'L-0001', from: 'F5-31-2-3', to: 'F6-12-3-1' }])
    const third = watchTargetChanges(second.watch, 'RTG-07', changed, DASH)
    assert.deepEqual(third.alerts, [])
    assert.equal(third.watch, second.watch)
  })

  test('đổi tiếp (target_version +1, ô mới): báo lần nữa với ô mới', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1, { target_change: CHANGE })], DASH)
    const again = watchTargetChanges(
      first.watch,
      'RTG-07',
      [order(1, { target_change: { ...CHANGE, by: 'Mina' }, target: slot('F6-40-4-1'), target_version: 3 })],
      DASH,
    )
    assert.deepEqual(again.alerts, [{ code: 'L-0001', from: 'F5-31-2-3', to: 'F6-40-4-1' }])
  })

  test('đã xem (target_change về null) rồi lần đọc cũ trả lại cùng cặp: không báo lại', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1)], DASH)
    const changed = watchTargetChanges(first.watch, 'RTG-07', [order(1, { target_change: CHANGE })], DASH)
    const acked = watchTargetChanges(changed.watch, 'RTG-07', [order(1)], DASH)
    assert.deepEqual(acked.alerts, [])
    const stale = watchTargetChanges(acked.watch, 'RTG-07', [order(1, { target_change: CHANGE })], DASH)
    assert.deepEqual(stale.alerts, [])
  })

  test('dòng xem trước cũng được xét; lệnh đã báo lên vị trí hiện tại thì không báo lại', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1), order(2, {}, 'RELEASED')], DASH)
    const preview = watchTargetChanges(
      first.watch,
      'RTG-07',
      [order(1), order(2, { target_change: CHANGE }, 'RELEASED')],
      DASH,
    )
    assert.deepEqual(preview.alerts, [{ code: 'L-0002', from: 'F5-31-2-3', to: 'F6-12-3-1' }])
    const promoted = watchTargetChanges(preview.watch, 'RTG-07', [order(2, { target_change: CHANGE }, 'RELEASED')], DASH)
    assert.deepEqual(promoted.alerts, [])
  })

  test('hai lệnh cùng đổi trong một lần: hai câu theo thứ tự dòng', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1), order(2)], DASH)
    const both = watchTargetChanges(
      first.watch,
      'RTG-07',
      [order(1, { target_change: CHANGE }), order(2, { target_change: { ...CHANGE, from: 'F5-31-2-4' } })],
      DASH,
    )
    assert.deepEqual(
      both.alerts.map((alert) => alert.code),
      ['L-0001', 'L-0002'],
    )
  })

  test('đổi RTG: như lần tải đầu, không báo', () => {
    const first = watchTargetChanges(null, 'RTG-07', [order(1)], DASH)
    const other = watchTargetChanges(first.watch, 'RTG-09', [order(5, { target_change: CHANGE })], DASH)
    assert.deepEqual(other.alerts, [])
    assert.equal(other.watch.key, 'RTG-09')
    assert.deepEqual([...other.watch.seen], ['5:2'])
  })

  test('khóa là lệnh + target_version; câu báo dùng khóa dịch kèm giá trị', () => {
    assert.equal(targetChangeKey(order(9, { target_version: 4 })), '9:4')
    assert.deepEqual(targetChangeAnnouncement({ code: 'L-0931', from: 'F5-31-2-3', to: 'F6-12-3-1' }), {
      key: 'cabin.targetChange.announce',
      values: { code: 'L-0931', from: 'F5-31-2-3', to: 'F6-12-3-1' },
    })
  })
})

describe('ackErrorView: lỗi của "Đã xem"', () => {
  test('TARGET_CHANGED: câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh.", đọc lại', () => {
    assert.deepEqual(ackErrorView({ code: 'TARGET_CHANGED', status: 409, message: 'Ô đích vừa đổi.' }, false), {
      message: 'Ô đích vừa đổi.',
      extraKey: 'cabin.action.targetChanged',
      reload: true,
      retry: false,
    })
  })

  test('403, 409 khác: câu máy chủ, đọc lại, không "Thử lại"', () => {
    for (const [code, status] of [
      ['PERMISSION_DENIED', 403],
      ['INVALID_TRANSITION', 409],
    ] as const) {
      assert.deepEqual(
        ackErrorView({ code, status, message: 'Câu máy chủ' }, false),
        { message: 'Câu máy chủ', extraKey: null, reload: true, retry: false },
        code,
      )
    }
  })

  test('mạng, 5xx: "Thử lại", không đọc lại', () => {
    assert.deepEqual(ackErrorView({ code: 'NETWORK_ERROR', status: null, message: 'Mất kết nối' }, true), {
      message: 'Mất kết nối',
      extraKey: null,
      reload: false,
      retry: true,
    })
    assert.equal(ackErrorView({ code: 'SERVER_ERROR', status: 503, message: 'Lỗi máy chủ' }, true)?.retry, true)
  })

  test('401: không hiện', () => {
    assert.equal(ackErrorView({ code: 'NOT_AUTHENTICATED', status: 401, message: 'Hết phiên' }, false), null)
  })
})

describe('xóa target_change sau khi "Đã xem"', () => {
  test('clearTargetChangeRows: chỉ lệnh đó, đúng target_version; không đổi gì thì trả lại đúng mảng', () => {
    const rows = [order(1, { target_change: CHANGE }), order(2, { target_change: CHANGE })]
    const cleared = clearTargetChangeRows(rows, 1, 2)
    assert.equal(cleared[0].target_change, null)
    assert.equal(cleared[1], rows[1])
    // `target_version` khác (lần đọc mới hơn mang lần đổi khác): giữ.
    assert.equal(clearTargetChangeRows(rows, 1, 1), rows)
    assert.equal(clearTargetChangeRows(rows, 3, 2), rows)
    const plain = [order(1)]
    assert.equal(clearTargetChangeRows(plain, 1, 2), plain)
  })

  test('clearTargetChange: dữ liệu GET /api/cabin/orders (lệnh hiện tại và lệnh kế tiếp)', () => {
    const data = orders(order(1, { target_change: CHANGE }), [order(2, { target_change: CHANGE }, 'RELEASED')])
    const current = clearTargetChange(data, 1, 2)
    assert.equal(current.current?.target_change, null)
    assert.equal(current.next[0], data.next[0])
    assert.equal(current.count, 2)
    const next = clearTargetChange(data, 2, 2)
    assert.equal(next.current, data.current)
    assert.equal(next.next[0].target_change, null)
    assert.equal(clearTargetChange(data, 1, 5), data)
  })

  test('ackCabin: bản chụp đang hiện và danh sách đang chờ; dải, chip "Mới" giữ nguyên', () => {
    const changed = order(1, { target_change: CHANGE })
    const view = receiveCabin(null, orders(changed, [order(2, {}, 'RELEASED')]), false)
    const after = ackCabin(view, 1, 2)
    assert.equal(cabinData(after).current?.target_change, null)
    assert.equal(after.seq, view.seq)
    assert.equal(after.banner, view.banner)
    assert.equal(after.newIds, view.newIds)
    // Không có gì để xóa: giữ nguyên.
    assert.equal(ackCabin(after, 1, 2), after)
    assert.equal(ackCabin(view, 1, 9), view)

    // Đang giữ, có danh sách chờ (thứ tự đổi): cả hai đều xóa.
    const held = receiveCabin(view, orders(changed, [order(3, {}, 'RELEASED'), order(2, {}, 'RELEASED')]), true)
    assert.notEqual(held.queue.pending, null)
    const heldAfter = ackCabin(held, 1, 2)
    assert.equal(heldAfter.queue.snapshot.rows[0].target_change, null)
    assert.equal(heldAfter.queue.pending?.rows[0].target_change, null)
  })
})
