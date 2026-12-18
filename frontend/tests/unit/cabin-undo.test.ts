import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { CabinActionOut, CabinOrderOut, OrderStatus } from '../../src/client/types.gen.ts'
import {
  offerLive,
  offerRemaining,
  orderBackInProgress,
  showsRetry,
  undoAnnouncement,
  undoButton,
  undoErrorView,
  undoOffer,
  type UndoOffer,
} from '../../src/features/cabin/cabin-undo.ts'

// Story 4.11 phần B: R1 · Cabin RTG, nút "Hoàn tác" sau "Hoàn thành": lời mời và hạn, nút chiếm chỗ nút
// chính, ánh xạ lỗi của POST /api/work-orders/{id}/undo, câu thông báo.

function result(outcome: CabinActionOut['outcome'], id = 931): CabinActionOut {
  return {
    outcome,
    order: {
      id,
      code: `L-${String(id).padStart(4, '0')}`,
      kind: 'TRANSFER',
      container: { id: 5931, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: 'RTG-07',
      status: outcome === 'DONE' ? 'DONE' : outcome === 'STARTED' ? 'IN_PROGRESS' : 'SUSPENDED',
      target: { code: 'F5-31-2-1', block_code: 'F5', bay: 31, row: 2, tier: 1 },
      target_source: 'MANUAL',
      version: 4,
      target_change: null,
    },
    reason: null,
  }
}

const T0 = Date.parse('2026-12-18T03:00:00Z')
const OFFER: UndoOffer = { orderId: 931, code: 'L-0931', expiresAt: T0 + 5_000 }

describe('undoOffer: lời mời sau "Hoàn thành"', () => {
  test('DONE + cabin_undo_seconds = 5: hạn là lúc nhận response + 5 giây', () => {
    assert.deepEqual(undoOffer(result('DONE'), 5, T0), OFFER)
  })

  test('meta chưa về (thời lượng chưa biết) thì không có lời mời: không đoán', () => {
    assert.equal(undoOffer(result('DONE'), undefined, T0), null)
  })

  test('thời lượng 0 hay âm thì không có lời mời', () => {
    assert.equal(undoOffer(result('DONE'), 0, T0), null)
    assert.equal(undoOffer(result('DONE'), -1, T0), null)
  })

  test('chỉ "Hoàn thành" ra DONE mới có lời mời; Bắt đầu, Tạm dừng thì không', () => {
    assert.equal(undoOffer(result('STARTED'), 5, T0), null)
    assert.equal(undoOffer(result('SUSPENDED'), 5, T0), null)
  })
})

describe('hạn của lời mời', () => {
  test('còn hạn trước mốc, hết hạn đúng mốc', () => {
    assert.equal(offerLive(OFFER, T0), true)
    assert.equal(offerLive(OFFER, T0 + 4_999), true)
    assert.equal(offerLive(OFFER, T0 + 5_000), false)
    assert.equal(offerLive(null, T0), false)
  })

  test('thời gian còn lại không âm', () => {
    assert.equal(offerRemaining(OFFER, T0 + 1_000), 4_000)
    assert.equal(offerRemaining(OFFER, T0 + 9_000), 0)
    assert.equal(offerRemaining(null, T0), 0)
  })
})

describe('undoButton: nút "Hoàn tác" ở chỗ nút chính', () => {
  test('còn hạn: "Hoàn tác" bấm được, phụ đề mã lệnh', () => {
    assert.deepEqual(undoButton(OFFER, { sending: false, offline: false }), {
      labelKey: 'cabin.undo.action',
      hint: { key: 'cabin.undo.hint', values: { code: 'L-0931' } },
      pending: false,
      blocked: null,
    })
  })

  test('không có lời mời hoặc hết hạn: không có nút (nút chính của lệnh hiện tại quay lại)', () => {
    assert.equal(undoButton(null, { sending: false, offline: false }), null)
    assert.equal(undoButton(OFFER, { sending: false, offline: false, expired: !offerLive(OFFER, T0 + 5_000) }), null)
  })

  test('mất kết nối: aria-disabled vì "offline" (kèm dòng "Mất kết nối, chưa gửi được.")', () => {
    assert.equal(undoButton(OFFER, { sending: false, offline: true })?.blocked, 'offline')
    // Mất kết nối được ưu tiên hơn khóa 1 giây (có dòng lý do).
    assert.equal(undoButton(OFFER, { sending: false, offline: true, cooling: true })?.blocked, 'offline')
  })

  test('1 giây khóa ngay sau khi nút hiện: aria-disabled vì "cooldown"', () => {
    assert.equal(undoButton(OFFER, { sending: false, offline: false, cooling: true })?.blocked, 'cooldown')
  })

  test('đang gửi: "Đang hoàn tác…", pending, không khóa; giữ nút cả khi vừa quá hạn hay vừa mất kết nối', () => {
    for (const ui of [
      { sending: true, offline: false },
      { sending: true, offline: true, expired: true },
    ]) {
      const button = undoButton(OFFER, ui)
      assert.deepEqual(
        button && { labelKey: button.labelKey, pending: button.pending, blocked: button.blocked },
        { labelKey: 'cabin.undo.undoing', pending: true, blocked: null },
      )
    }
  })
})

describe('undoErrorView: dải lỗi', () => {
  test('409 UNDO_NOT_ALLOWED: câu máy chủ, không thử lại, lời mời kết thúc', () => {
    const error = { code: 'UNDO_NOT_ALLOWED', status: 409, message: 'Đã quá thời gian hoàn tác.' }
    assert.deepEqual(undoErrorView(error, false, 'L-0931'), {
      code: 'L-0931',
      message: 'Đã quá thời gian hoàn tác.',
      retry: false,
      endsOffer: true,
    })
  })

  test('lỗi mạng, 5xx: "Thử lại" cùng key, lời mời giữ tới hạn', () => {
    const network = { code: 'NETWORK_ERROR', status: null, message: 'Không kết nối được máy chủ.' }
    assert.deepEqual(undoErrorView(network, true, 'L-0931'), {
      code: 'L-0931',
      message: 'Không kết nối được máy chủ.',
      retry: true,
      endsOffer: false,
    })
    const server = { code: 'SERVER_ERROR', status: 503, message: 'Máy chủ lỗi.' }
    assert.equal(undoErrorView(server, true, 'L-0931')?.retry, true)
  })

  test('403 (máy chủ đã kết luận): câu máy chủ, lời mời kết thúc', () => {
    const error = { code: 'PERMISSION_DENIED', status: 403, message: 'Không có quyền.' }
    assert.equal(undoErrorView(error, false, 'L-0931')?.endsOffer, true)
  })

  test('401: không có dải (luồng phiên đưa về trang đăng nhập)', () => {
    assert.equal(undoErrorView({ code: 'SESSION_EXPIRED', status: 401, message: 'x' }, false, 'L-0931'), null)
  })

  test('"Thử lại" chỉ khi lỗi gửi lại được và nút "Hoàn tác" còn hiện', () => {
    const retryable = { code: 'L-0931', message: 'x', retry: true, endsOffer: false }
    assert.equal(showsRetry(retryable, true), true)
    assert.equal(showsRetry(retryable, false), false)
    assert.equal(showsRetry({ ...retryable, retry: false, endsOffer: true }, true), false)
    assert.equal(showsRetry(null, true), false)
  })
})

describe('orderBackInProgress: lệnh đã quay lại Đang làm', () => {
  const row = (id: number, status: OrderStatus) => ({ id, status }) as CabinOrderOut

  test('lệnh ở vị trí hiện tại hoặc lệnh kế, Đang làm: đúng', () => {
    assert.equal(orderBackInProgress({ current: row(931, 'IN_PROGRESS'), next: [] }, 931), true)
    assert.equal(orderBackInProgress({ current: row(940, 'IN_PROGRESS'), next: [row(931, 'IN_PROGRESS')] }, 931), true)
  })

  test('không có trong danh sách, hay trạng thái khác: sai', () => {
    assert.equal(orderBackInProgress({ current: row(932, 'RELEASED'), next: [] }, 931), false)
    assert.equal(orderBackInProgress({ current: row(931, 'RELEASED'), next: [] }, 931), false)
    assert.equal(orderBackInProgress({ current: null, next: [] }, 931), false)
  })
})

describe('hạn khi hẹn giờ bị hoãn (máy khóa, tab nền)', () => {
  test('quá hạn mà lời mời còn trong state: không có nút; đang gửi thì vẫn giữ', () => {
    const late = T0 + 60_000
    assert.equal(undoButton(OFFER, { sending: false, offline: false, expired: !offerLive(OFFER, late) }), null)
    assert.equal(undoButton(OFFER, { sending: true, offline: false, expired: !offerLive(OFFER, late) })?.pending, true)
  })
})

describe('chữ của file dịch', () => {
  const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
    cabin: { undo: Record<'action' | 'undoing' | 'hint' | 'done' | 'failed' | 'dismiss', string> }
  }
  const fill = (template: string, values: Record<string, string>) =>
    template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => values[name])

  test('nhãn, phụ đề, câu thông báo', () => {
    assert.equal(common.cabin.undo.action, 'Hoàn tác')
    assert.equal(common.cabin.undo.undoing, 'Đang hoàn tác…')
    const button = undoButton(OFFER, { sending: false, offline: false })
    assert.ok(button)
    assert.equal(fill(common.cabin.undo.hint, button.hint.values), 'Hoàn tác Hoàn thành lệnh L-0931')
    const sentence = undoAnnouncement('L-0931')
    assert.equal(sentence.key, 'cabin.undo.done')
    assert.equal(fill(common.cabin.undo.done, sentence.values), 'Đã hoàn tác lệnh L-0931. Lệnh quay lại Đang làm.')
  })
})
