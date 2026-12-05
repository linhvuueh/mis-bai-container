import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { CabinActionOut, CabinOrderOut, CabinOrdersOut, OrderStatus } from '../../src/client/types.gen.ts'
import {
  cabinData,
  cabinRows,
  dismissBanner,
  freshIds,
  HOLD_RELEASE_MS,
  keepInProgress,
  newOrdersMessage,
  orderPosition,
  outcomeCabin,
  receiveCabin,
  receiveOwnCabin,
  refreshShown,
  releaseCabin,
  resolveBanner,
  type CabinLiveView,
} from '../../src/features/cabin/cabin-live.ts'

// Story 4.6 phần B: R1 · Cabin RTG, lệnh mới tự hiện: adapter bản chụp cabin trên bản chụp D5, giữ khi
// chạm, lệnh Đang làm không bị thay, dải và câu "Lệnh mới", vị trí, kết quả của chính mình.

const LABELS = { IN_PROGRESS: 'Đang làm', SUSPENDED: 'Tạm dừng' }
const STATUS_LABELS: Record<OrderStatus, string> = {
  PLANNING: 'Đang lập',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
  DONE: 'Hoàn thành',
  CANCELLED: 'Đã hủy',
}

function order(id: number, status: OrderStatus = 'RELEASED', extra: Partial<CabinOrderOut> = {}): CabinOrderOut {
  return {
    id,
    code: `L-${String(id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: { id: id + 100, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    source: { code: 'F5-31-2-3', block_code: 'F5', bay: 31, row: 2, tier: 3 },
    target: { code: 'F5-31-2-1', block_code: 'F5', bay: 31, row: 2, tier: 1 },
    target_source: 'MANUAL',
    target_version: 1,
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

function orders(current: CabinOrderOut | null, next: CabinOrderOut[] = [], count?: number, rtg = 'RTG-07'): CabinOrdersOut {
  return { rtg_code: rtg, current, next, count: count ?? (current ? 1 + next.length : 0) }
}

function outcome(kind: CabinActionOut['outcome'], of: CabinOrderOut): CabinActionOut {
  return {
    outcome: kind,
    order: {
      id: of.id,
      code: of.code,
      kind: of.kind,
      container: of.container,
      rtg_code: 'RTG-07',
      status: kind === 'STARTED' ? 'IN_PROGRESS' : kind === 'DONE' ? 'DONE' : 'SUSPENDED',
      target: of.target,
      target_source: of.target_source,
      version: of.version + 1,
      target_change: null,
    },
    reason: null,
  }
}

const ids = (view: CabinLiveView) => view.queue.snapshot.rows.map((row) => row.id)

describe('adapter', () => {
  test('dòng là [current, ...next]; count 0 hoặc không có lệnh hiện tại thì rỗng', () => {
    assert.deepEqual(
      cabinRows(orders(order(1), [order(2), order(3)]), null).map((row) => row.id),
      [1, 2, 3],
    )
    assert.deepEqual(cabinRows(orders(null), null), [])
    assert.deepEqual(cabinRows({ current: order(1), next: [], count: 0 }, null), [])
  })

  test('cabinData dựng lại dữ liệu cabin từ bản chụp (cùng RTG, cùng count)', () => {
    const data = orders(order(1, 'IN_PROGRESS'), [order(2), order(3)], 6)
    const view = receiveCabin(null, data, false)
    assert.deepEqual(cabinData(view), data)
    const empty = receiveCabin(null, orders(null), false)
    assert.deepEqual(cabinData(empty), orders(null))
  })

  test('HOLD_RELEASE_MS là 1 giây', () => {
    assert.equal(HOLD_RELEASE_MS, 1_000)
  })
})

describe('lần tải đầu, đổi RTG', () => {
  test('lần tải đầu: thay thẳng, không "Mới", không dải, seq 0', () => {
    const view = receiveCabin(null, orders(order(1), [order(2)]), true)
    assert.deepEqual(ids(view), [1, 2])
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
    assert.equal(view.queue.pending, null)
  })

  test('đổi RTG: thay thẳng kể cả khi đang giữ, bỏ chip và dải, seq không tăng', () => {
    let view = receiveCabin(null, orders(order(1)), false)
    view = receiveCabin(view, orders(order(1), [order(2)]), false)
    assert.equal(view.seq, 1)
    view = receiveCabin(view, orders(order(9), [order(8)], undefined, 'RTG-08'), true)
    assert.deepEqual(ids(view), [9, 8])
    assert.equal(view.queue.key, 'RTG-08')
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 1)
  })
})

describe('lệnh mới', () => {
  test('lệnh mới ở next[0]: dải "Lệnh mới: L-1215, ở vị trí Tiếp theo", chip, seq tăng', () => {
    const current = order(1200, 'IN_PROGRESS')
    let view = receiveCabin(null, orders(current, [order(1210)]), false)
    view = receiveCabin(view, orders(current, [order(1215), order(1210)]), false)
    assert.deepEqual(ids(view), [1200, 1215, 1210])
    assert.deepEqual(view.newIds, [1215])
    assert.equal(view.seq, 1)
    assert.deepEqual(view.banner, { ids: [1215], codes: ['L-1215'], enteredCurrent: null })
    assert.deepEqual(newOrdersMessage(view.banner!, view.queue.snapshot.rows), {
      key: 'cabin.live.one',
      values: { code: 'L-1215' },
      positionKey: 'cabin.live.position.next',
    })
  })

  test('nhiều lệnh mới: "2 lệnh mới: L-1215, L-1216"', () => {
    let view = receiveCabin(null, orders(order(1200, 'IN_PROGRESS')), false)
    view = receiveCabin(view, orders(order(1200, 'IN_PROGRESS'), [order(1215), order(1216)]), false)
    assert.deepEqual(view.newIds, [1215, 1216])
    assert.deepEqual(newOrdersMessage(view.banner!, view.queue.snapshot.rows), {
      key: 'cabin.live.many',
      values: { count: 2, codes: 'L-1215, L-1216' },
    })
  })

  test('vị trí: hiện tại, Tiếp theo, thứ 2, thứ 3, ngoài phần xem trước "trong hàng đợi"', () => {
    assert.deepEqual([0, 1, 2, 3, 4, -1].map(orderPosition), ['current', 'next', 'second', 'third', 'queue', 'queue'])
    let view = receiveCabin(null, orders(order(1), [order(2), order(3)]), false)
    view = receiveCabin(view, orders(order(1), [order(2), order(3), order(4)]), false)
    assert.equal(newOrdersMessage(view.banner!, view.queue.snapshot.rows).key, 'cabin.live.one')
    assert.deepEqual(newOrdersMessage(view.banner!, view.queue.snapshot.rows), {
      key: 'cabin.live.one',
      values: { code: 'L-0004' },
      positionKey: 'cabin.live.position.third',
    })
  })

  test('vị trí của dải theo bản đang hiện: lệnh bị đẩy xuống thì câu đổi theo', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS'), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(5), order(2)]), false)
    // Máy chủ đổi thứ tự (không lệnh mới): L-0005 xuống thứ 2.
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(2), order(5)]), false)
    assert.deepEqual(view.newIds, [5])
    assert.equal(view.seq, 1)
    const message = newOrdersMessage(view.banner!, view.queue.snapshot.rows)
    assert.equal(message.key === 'cabin.live.one' && message.positionKey, 'cabin.live.position.second')
  })

  test('lệnh chen lên đầu: lệnh hiện tại còn Đã phát hành thì theo máy chủ, lệnh mới ở vị trí hiện tại', () => {
    let view = receiveCabin(null, orders(order(1201), [order(1202)]), false)
    view = receiveCabin(view, orders(order(1220), [order(1201), order(1202)]), false)
    assert.deepEqual(ids(view), [1220, 1201, 1202])
    assert.deepEqual(view.banner, { ids: [1220], codes: ['L-1220'], enteredCurrent: 1220 })
    assert.deepEqual(newOrdersMessage(view.banner!, view.queue.snapshot.rows), {
      key: 'cabin.live.one',
      values: { code: 'L-1220' },
      positionKey: 'cabin.live.position.current',
    })
    // Lần áp sau (chỉ đổi nội dung): lệnh vào thẳng vị trí hiện tại không làm dải mất.
    view = receiveCabin(view, orders(order(1220, 'RELEASED', { priority_reason: 'Khác' }), [order(1201), order(1202)]), false)
    assert.notEqual(view.banner, null)
  })

  test('chưa có lệnh nào rồi có lệnh đầu: là lệnh mới ở vị trí hiện tại', () => {
    let view = receiveCabin(null, orders(null), false)
    view = receiveCabin(view, orders(order(7)), false)
    assert.deepEqual(view.newIds, [7])
    assert.equal(view.seq, 1)
    assert.equal(view.banner?.enteredCurrent, 7)
  })

  test('lệnh cũ đang khuất lộ ra khi lệnh trên rời đi: không phải lệnh mới', () => {
    // count 5: lệnh hiện tại, 3 lệnh kế tiếp, 1 lệnh khuất (L-0005).
    let view = receiveCabin(null, orders(order(1), [order(2), order(3), order(4)], 5), false)
    view = receiveCabin(view, orders(order(2), [order(3), order(4), order(5)], 4), false)
    assert.deepEqual(ids(view), [2, 3, 4, 5])
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
  })

  test('freshIds: tối đa phần count tăng cộng số dòng đã rời', () => {
    assert.deepEqual(freshIds({ count: 5 }, { count: 6 }, [9], 1), [9])
    assert.deepEqual(freshIds({ count: 5 }, { count: 4 }, [9], 1), [])
    assert.deepEqual(freshIds({ count: 4 }, { count: 4 }, [9], 0), [])
    assert.deepEqual(freshIds({ count: 5 }, { count: 5 }, [9], 1), [9])
    assert.deepEqual(freshIds({ count: 4 }, { count: 5 }, [8, 9], 1), [8, 9])
    assert.deepEqual(freshIds({ count: 5 }, { count: 6 }, [8, 9], 1), [8, 9])
    assert.deepEqual(freshIds({ count: 6 }, { count: 6 }, [8, 9], 1), [8])
  })

  test('chip giữ tới lần áp kế tiếp có lệnh mới hoặc lệnh rời; chỉ đổi nội dung thì giữ', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS'), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(3), order(2)]), false)
    assert.deepEqual(view.newIds, [3])
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS', { issue: 'x' }), [order(3), order(2)]), false)
    assert.deepEqual(view.newIds, [3])
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS', { issue: 'x' }), [order(3)]), false)
    assert.deepEqual(view.newIds, [])
  })
})

describe('dải mất', () => {
  test('lệnh trong dải lên vị trí hiện tại (lệnh trước xong): dải mất', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS'), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(5), order(2)]), false)
    assert.notEqual(view.banner, null)
    view = receiveCabin(view, orders(order(5), [order(2)]), false)
    assert.equal(view.banner, null)
    assert.equal(view.seq, 1)
  })

  test('mọi lệnh trong dải rời danh sách: dải mất; còn một lệnh chưa lên thì dải giữ', () => {
    const banner = { ids: [5, 6], codes: ['L-0005', 'L-0006'], enteredCurrent: null }
    assert.equal(resolveBanner(banner, [order(1), order(2)]), null)
    assert.equal(resolveBanner(banner, [order(5), order(2)]), null)
    assert.equal(resolveBanner(banner, [order(5), order(6)]), banner)
    assert.equal(resolveBanner(banner, [order(1), order(6)]), banner)
    assert.equal(resolveBanner(null, [order(1)]), null)
    assert.equal(resolveBanner({ ids: [1], codes: ['L-0001'], enteredCurrent: 1 }, [order(1)])?.ids[0], 1)
  })

  test('dismissBanner (chạm ngoài vùng): dải mất, chip giữ, seq không đổi', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS')), false)
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(2)]), false)
    const dismissed = dismissBanner(view)
    assert.equal(dismissed.banner, null)
    assert.deepEqual(dismissed.newIds, [2])
    assert.equal(dismissed.seq, 1)
    assert.equal(dismissBanner(dismissed), dismissed)
  })
})

describe('giữ khi chạm', () => {
  test('đang giữ: lệnh mới chờ, danh sách không dịch; bỏ giữ thì áp kèm dải và seq', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS'), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(9), order(2)]), true)
    assert.deepEqual(ids(view), [1, 2])
    assert.notEqual(view.queue.pending, null)
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
    // Poll lại trong lúc giữ: vẫn chờ.
    view = receiveCabin(view, orders(order(1, 'IN_PROGRESS'), [order(9), order(2)]), true)
    assert.deepEqual(ids(view), [1, 2])
    view = releaseCabin(view)
    assert.deepEqual(ids(view), [1, 9, 2])
    assert.equal(view.queue.pending, null)
    assert.deepEqual(view.newIds, [9])
    assert.equal(view.seq, 1)
    assert.notEqual(view.banner, null)
    assert.equal(releaseCabin(view), view)
  })

  test('đang giữ: chỉ đổi nội dung dòng thì áp ngay, không dải', () => {
    let view = receiveCabin(null, orders(order(1), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'RELEASED', { issue: 'Ô đích đã có container.' }), [order(2, 'SUSPENDED')]), true)
    assert.equal(view.queue.pending, null)
    assert.equal(view.queue.snapshot.rows[0].issue, 'Ô đích đã có container.')
    assert.equal(view.queue.snapshot.rows[1].status, 'SUSPENDED')
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
  })

  test('đang giữ + thành phần đổi + nội dung lệnh hiện tại đổi: nội dung áp ngay, thứ tự và thành phần chờ', () => {
    let view = receiveCabin(null, orders(order(1), [order(2)]), false)
    const changed = order(1, 'SUSPENDED', { issue: 'Ô đích đã có container.', target: { code: 'F6-12-3-1', block_code: 'F6', bay: 12, row: 3, tier: 1 } })
    view = receiveCabin(view, orders(order(9), [changed, order(2)]), true)
    assert.deepEqual(ids(view), [1, 2])
    assert.notEqual(view.queue.pending, null)
    assert.equal(view.queue.snapshot.rows[0].status, 'SUSPENDED')
    assert.equal(view.queue.snapshot.rows[0].issue, 'Ô đích đã có container.')
    assert.equal(view.queue.snapshot.rows[0].target?.code, 'F6-12-3-1')
    assert.equal(view.queue.snapshot.count, 2)
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
    // Poll giống hệt trong lúc giữ: không đổi bản đang hiện.
    const again = receiveCabin(view, orders(order(9), [changed, order(2)]), true)
    assert.equal(again.queue.snapshot, view.queue.snapshot)
    // Bỏ giữ: áp thứ tự máy chủ, L-0009 là lệnh mới.
    view = releaseCabin(again)
    assert.deepEqual(ids(view), [9, 1, 2])
    assert.equal(view.queue.pending, null)
    assert.deepEqual(view.newIds, [9])
    assert.equal(view.seq, 1)
  })

  test('refreshShown: không có danh sách chờ hoặc nội dung không đổi thì giữ nguyên', () => {
    const view = receiveCabin(null, orders(order(1), [order(2)]), false)
    assert.equal(refreshShown(view.queue), view.queue)
    const held = receiveCabin(view, orders(order(1), [order(3), order(2)]), true)
    assert.equal(held.queue.snapshot, view.queue.snapshot)
    assert.equal(refreshShown(held.queue), held.queue)
  })

  test('đổi nội dung khi không giữ: áp ngay, không dải, không "Mới"', () => {
    let view = receiveCabin(null, orders(order(1), [order(2)]), false)
    view = receiveCabin(view, orders(order(1, 'RELEASED', { priority_reason: 'Khác' }), [order(2)]), false)
    assert.equal(view.queue.snapshot.rows[0].priority_reason, 'Khác')
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
  })

  test('dữ liệu giống hệt: giữ nguyên bản chụp (cùng tham chiếu)', () => {
    const view = receiveCabin(null, orders(order(1), [order(2)]), false)
    assert.equal(receiveCabin(view, orders(order(1), [order(2)]), false), view)
  })
})

describe('lệnh Đang làm không bị thay', () => {
  test('keepInProgress: lệnh Đang làm đang hiện mà vẫn Đang làm thì giữ ở đầu', () => {
    const rows = [order(2, 'IN_PROGRESS'), order(1, 'IN_PROGRESS'), order(3)]
    assert.deepEqual(keepInProgress(order(1, 'IN_PROGRESS'), rows).map((row) => row.id), [1, 2, 3])
    // Không còn Đang làm (vd. Điều độ tạm dừng): theo máy chủ.
    const suspended = [order(2), order(1, 'SUSPENDED'), order(3)]
    assert.deepEqual(keepInProgress(order(1, 'IN_PROGRESS'), suspended).map((row) => row.id), [2, 1, 3])
    // Lệnh đang hiện còn Đã phát hành: theo máy chủ.
    assert.deepEqual(keepInProgress(order(1), [order(2), order(1)]).map((row) => row.id), [2, 1])
    // Đã ở đầu, hoặc đã rời danh sách: không đổi.
    assert.deepEqual(keepInProgress(order(1, 'IN_PROGRESS'), [order(1, 'IN_PROGRESS'), order(2)]).map((row) => row.id), [1, 2])
    assert.deepEqual(keepInProgress(order(1, 'IN_PROGRESS'), [order(2)]).map((row) => row.id), [2])
    assert.deepEqual(keepInProgress(null, [order(2)]).map((row) => row.id), [2])
  })

  test('máy chủ đổi thứ tự lệnh kế tiếp: thẻ hiện tại Đang làm giữ nguyên (cả khi giữ và khi không giữ)', () => {
    const current = order(1, 'IN_PROGRESS')
    let view = receiveCabin(null, orders(current, [order(2), order(3)]), false)
    view = receiveCabin(view, orders(current, [order(3), order(2)]), false)
    assert.deepEqual(ids(view), [1, 3, 2])
    view = receiveCabin(view, orders(current, [order(2), order(3)]), true)
    assert.deepEqual(ids(view), [1, 3, 2])
    view = releaseCabin(view)
    assert.deepEqual(ids(view), [1, 2, 3])
  })

  test('máy chủ đưa lệnh Đang làm khác lên đầu: lệnh Đang làm đang hiện vẫn ở vị trí hiện tại', () => {
    let view = receiveCabin(null, orders(order(1, 'IN_PROGRESS'), [order(3)]), false)
    view = receiveCabin(view, orders(order(2, 'IN_PROGRESS'), [order(1, 'IN_PROGRESS'), order(3)]), false)
    assert.deepEqual(ids(view), [1, 2, 3])
    assert.equal(cabinData(view).current?.id, 1)
  })
})

describe('kết quả của chính mình (applyOutcome)', () => {
  test('DONE: lệnh kế tiếp lên ngay, không lệnh mới, không dải, seq không tăng; lần nhận sau không khác gì', () => {
    const current = order(1, 'IN_PROGRESS', { started_by_me: true })
    const next = [order(2), order(3), order(4)]
    let view = receiveCabin(null, orders(current, next, 5), false)
    view = outcomeCabin(view, outcome('DONE', current), LABELS)
    assert.deepEqual(ids(view), [2, 3, 4])
    assert.equal(view.queue.snapshot.count, 4)
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
    // Lần đọc lại: lệnh khuất L-0005 lộ ra, không phải lệnh mới.
    view = receiveCabin(view, orders(order(2), [order(3), order(4), order(5)], 4), false)
    assert.deepEqual(ids(view), [2, 3, 4, 5])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
  })

  test('đang giữ: kết quả vẫn áp ngay và bỏ danh sách đang chờ', () => {
    const current = order(1, 'IN_PROGRESS', { started_by_me: true })
    let view = receiveCabin(null, orders(current, [order(2)]), false)
    view = receiveCabin(view, orders(current, [order(9), order(2)]), true)
    assert.notEqual(view.queue.pending, null)
    view = outcomeCabin(view, outcome('DONE', current), LABELS)
    assert.deepEqual(ids(view), [2])
    assert.equal(view.queue.pending, null)
    assert.equal(view.seq, 0)
  })

  test('STARTED: lệnh thành Đang làm tại chỗ, chip "Mới" giữ, không dải', () => {
    let view = receiveCabin(null, orders(order(1), [order(2)]), false)
    view = receiveCabin(view, orders(order(1), [order(2), order(3)]), false)
    assert.deepEqual(view.newIds, [3])
    const before = view.seq
    view = outcomeCabin(view, outcome('STARTED', order(1)), LABELS)
    assert.equal(view.queue.snapshot.rows[0].status, 'IN_PROGRESS')
    assert.equal(view.queue.snapshot.rows[0].started_by_me, true)
    assert.deepEqual(view.newIds, [3])
    assert.equal(view.seq, before)
  })

  test('DONE đưa lệnh trong dải lên vị trí hiện tại: dải mất', () => {
    const current = order(1, 'IN_PROGRESS')
    let view = receiveCabin(null, orders(current), false)
    view = receiveCabin(view, orders(current, [order(1215)]), false)
    assert.notEqual(view.banner, null)
    view = outcomeCabin(view, outcome('DONE', current), LABELS)
    assert.equal(cabinData(view).current?.id, 1215)
    assert.equal(view.banner, null)
  })

  test('kết quả của lệnh không còn là lệnh hiện tại: giữ nguyên', () => {
    const view = receiveCabin(null, orders(order(1), [order(2)]), false)
    assert.equal(outcomeCabin(view, outcome('DONE', order(2)), LABELS), view)
  })
})

describe('báo sự cố của chính mình (story 4.7 phần B)', () => {
  test('kết quả áp ngay (lệnh sang Tạm dừng); lần đọc lại đưa lệnh độc lập kế tiếp lên đầu ngay cả khi đang giữ, không lệnh mới, không dải', () => {
    const current = order(1)
    let view = receiveCabin(null, orders(current, [order(2), order(3)]), false)
    view = outcomeCabin(view, outcome('SUSPENDED', current), LABELS)
    assert.equal(view.queue.snapshot.rows[0].status, 'SUSPENDED')
    // Ngón tay đang giữ: một lần nhận thường sẽ chờ; lần đọc lại của chính mình thì áp ngay.
    const reread = orders(order(2), [order(1, 'SUSPENDED'), order(3)])
    assert.notEqual(receiveCabin(view, reread, true).queue.pending, null)
    view = receiveOwnCabin(view, reread)
    assert.deepEqual(ids(view), [2, 1, 3])
    assert.equal(view.queue.pending, null)
    assert.deepEqual(view.newIds, [])
    assert.equal(view.banner, null)
    assert.equal(view.seq, 0)
  })

  test('lần đọc lại có thêm lệnh lạ cũng không tính là lệnh mới; có danh sách chờ thì bỏ', () => {
    let view = receiveCabin(null, orders(order(1), [order(2)]), false)
    view = receiveCabin(view, orders(order(9), [order(1), order(2)]), true)
    assert.notEqual(view.queue.pending, null)
    view = receiveOwnCabin(view, orders(order(2), [order(1, 'SUSPENDED'), order(7)]))
    assert.deepEqual(ids(view), [2, 1, 7])
    assert.equal(view.queue.pending, null)
    assert.deepEqual(view.newIds, [])
    assert.equal(view.seq, 0)
  })

  test('chưa có bản chụp hoặc đổi RTG: như lần tải đầu', () => {
    const view = receiveOwnCabin(null, orders(order(1), [order(2)]))
    assert.deepEqual(ids(view), [1, 2])
    assert.equal(view.banner, null)
    const other = receiveOwnCabin(view, orders(order(5), [], 1, 'RTG-09'))
    assert.equal(other.queue.key, 'RTG-09')
    assert.deepEqual(other.newIds, [])
  })
})
