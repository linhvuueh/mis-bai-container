import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  offerExpiry,
  offerLive,
  offerRemaining,
  showsRetry,
  undoButton,
  undoErrorView,
  UNDO_COOLDOWN_MS,
  type ExpiringOffer,
} from '../../src/lib/undo-offer.ts'

// Luật chung của nút "Hoàn tác" (cabin 4.11, G3 5.11): hạn, nút ở chỗ nút chính, dải lỗi.

const T0 = Date.parse('2026-12-18T03:00:00Z')
const OFFER: ExpiringOffer = { code: 'LX-1042', expiresAt: T0 + 5_000 }
const KEYS = { action: 'x.undo.action', undoing: 'x.undo.undoing', hint: 'x.undo.hint' } as const

describe('offerExpiry: hạn từ thời lượng của /api/meta', () => {
  test('thời lượng dương: mốc = lúc bắt đầu + thời lượng', () => {
    assert.equal(offerExpiry(5, T0), T0 + 5_000)
  })

  test('meta chưa về, 0 hay âm: không có lời mời', () => {
    assert.equal(offerExpiry(undefined, T0), null)
    assert.equal(offerExpiry(0, T0), null)
    assert.equal(offerExpiry(-1, T0), null)
    assert.equal(offerExpiry(Number.NaN, T0), null)
  })
})

describe('hạn', () => {
  test('còn hạn trước mốc, hết hạn đúng mốc', () => {
    assert.equal(offerLive(OFFER, T0 + 4_999), true)
    assert.equal(offerLive(OFFER, T0 + 5_000), false)
    assert.equal(offerLive(null, T0), false)
  })

  test('thời gian còn lại không âm', () => {
    assert.equal(offerRemaining(OFFER, T0 + 1_000), 4_000)
    assert.equal(offerRemaining(OFFER, T0 + 9_000), 0)
    assert.equal(offerRemaining(null, T0), 0)
  })

  test('khóa 1 giây như nút chính cabin', () => {
    assert.equal(UNDO_COOLDOWN_MS, 1_000)
  })
})

describe('undoButton: khóa dịch theo màn', () => {
  test('còn hạn: nhãn, phụ đề có mã theo khóa của màn', () => {
    assert.deepEqual(undoButton(OFFER, { sending: false, offline: false }, KEYS), {
      labelKey: 'x.undo.action',
      hint: { key: 'x.undo.hint', values: { code: 'LX-1042' } },
      pending: false,
      blocked: null,
    })
  })

  test('mất kết nối ưu tiên hơn khóa 1 giây; khóa 1 giây', () => {
    assert.equal(undoButton(OFFER, { sending: false, offline: true, cooling: true }, KEYS)?.blocked, 'offline')
    assert.equal(undoButton(OFFER, { sending: false, offline: false, cooling: true }, KEYS)?.blocked, 'cooldown')
  })

  test('đang gửi: nhãn đang gửi, giữ nút cả khi vừa quá hạn', () => {
    const button = undoButton(OFFER, { sending: true, offline: true, expired: true }, KEYS)
    assert.equal(button?.labelKey, 'x.undo.undoing')
    assert.equal(button?.pending, true)
    assert.equal(button?.blocked, null)
  })

  test('hết hạn hoặc không có lời mời: không có nút', () => {
    assert.equal(undoButton(OFFER, { sending: false, offline: false, expired: true }, KEYS), null)
    assert.equal(undoButton(null, { sending: false, offline: false }, KEYS), null)
  })
})

describe('undoErrorView, showsRetry', () => {
  test('409 kết thúc lời mời, mạng/5xx thử lại, 401 không dải', () => {
    const conflict = { code: 'UNDO_NOT_ALLOWED', status: 409, message: 'Đã quá thời gian hoàn tác.' }
    assert.deepEqual(undoErrorView(conflict, false, 'LX-1042'), {
      code: 'LX-1042',
      message: 'Đã quá thời gian hoàn tác.',
      retry: false,
      endsOffer: true,
    })
    const network = { code: 'NETWORK_ERROR', status: null, message: 'Không kết nối được máy chủ.' }
    assert.equal(undoErrorView(network, true, 'LX-1042')?.endsOffer, false)
    assert.equal(undoErrorView({ code: 'SESSION_EXPIRED', status: 401, message: 'x' }, false, 'LX-1042'), null)
  })

  test('"Thử lại" chỉ khi lỗi gửi lại được và nút còn hiện', () => {
    const view = { code: 'LX-1042', message: 'x', retry: true, endsOffer: false }
    assert.equal(showsRetry(view, true), true)
    assert.equal(showsRetry(view, false), false)
    assert.equal(showsRetry(null, true), false)
  })
})
