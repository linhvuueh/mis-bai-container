import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import { EMPTY_GATE_IN_DRAFT, parseGateInDraft, serializeGateInDraft, type GateInDraft } from '../../src/features/gate-in/draft.ts'
import {
  g3Dismissed,
  g3Expired,
  g3Failed,
  g3Primary,
  g3Sending,
  g3Shown,
  gateUndoAnnouncement,
  NO_G3_UNDO,
  nextStartsCooling,
  reopenedDraft,
  type G3UndoState,
} from '../../src/features/gate-in/gate-in-undo.ts'
import { LAST_STEP } from '../../src/features/gate-in/rules.ts'

// Story 5.11 phần B: nút "Hoàn tác" ở G3 — lời mời khi G3 hiện, nút chính, lỗi, mở lại G2 giữ nháp.

const T0 = Date.parse('2026-12-18T03:00:00Z')
const PLACED = { code: 'LX-1042', stage: 'PLACED' } as const
const LIVE: G3UndoState = { offer: { code: 'LX-1042', expiresAt: T0 + 5_000 }, failure: null }
const IDLE = { sending: false, offline: false, cooling: false, nextCooling: false }

describe('g3Shown: lời mời khi G3 hiện', () => {
  test('PLACED, gate_undo_seconds = 5: hạn là lúc G3 hiện + 5 giây, định danh là mã lượt', () => {
    assert.deepEqual(g3Shown(PLACED, 5, T0), LIVE)
  })

  test('meta chưa về: không có lời mời (không có nút)', () => {
    assert.deepEqual(g3Shown(PLACED, undefined, T0), NO_G3_UNDO)
  })

  test('kết quả không phải PLACED: không có lời mời', () => {
    assert.deepEqual(g3Shown({ code: 'LX-1042', stage: 'HELD' }, 5, T0), NO_G3_UNDO)
    assert.deepEqual(g3Shown({ code: 'LX-1042', stage: 'NO_FEASIBLE_SLOT' }, 5, T0), NO_G3_UNDO)
  })

  test('tải lại trang mà G3 hiện lại: lời mời tính từ lúc hiện lại', () => {
    assert.equal(g3Shown(PLACED, 5, T0 + 60_000).offer?.expiresAt, T0 + 65_000)
  })
})

describe('g3Primary: nút chính của G3', () => {
  test('còn lời mời: "Hoàn tác" ở chỗ nút chính, phụ đề mã lượt', () => {
    assert.deepEqual(g3Primary(LIVE, IDLE), {
      kind: 'undo',
      button: {
        labelKey: 'gateIn.undo.action',
        hint: { key: 'gateIn.undo.hint', values: { code: 'LX-1042' } },
        pending: false,
        blocked: null,
      },
    })
  })

  test('1 giây đầu: "Hoàn tác" khóa (cooldown)', () => {
    const primary = g3Primary(LIVE, { ...IDLE, cooling: true })
    assert.equal(primary.kind === 'undo' && primary.button.blocked, 'cooldown')
  })

  test('mất kết nối: "Hoàn tác" aria-disabled vì offline', () => {
    const primary = g3Primary(LIVE, { ...IDLE, offline: true })
    assert.equal(primary.kind === 'undo' && primary.button.blocked, 'offline')
  })

  test('đang gửi: "Đang hoàn tác…", pending', () => {
    const primary = g3Primary(LIVE, { ...IDLE, sending: true })
    assert.equal(primary.kind === 'undo' && primary.button.labelKey, 'gateIn.undo.undoing')
    assert.equal(primary.kind === 'undo' && primary.button.pending, true)
  })

  test('không có lời mời: "Lượt xe tiếp theo" (khóa 1 giây khi vừa quay lại)', () => {
    assert.deepEqual(g3Primary(NO_G3_UNDO, IDLE), { kind: 'next', cooling: false })
    assert.deepEqual(g3Primary(NO_G3_UNDO, { ...IDLE, nextCooling: true }), { kind: 'next', cooling: true })
  })

  test('"Lượt xe tiếp theo" khóa 1 giây chỉ khi thay chỗ nút "Hoàn tác"', () => {
    assert.equal(nextStartsCooling('undo', 'next'), true)
    assert.equal(nextStartsCooling('next', 'next'), false)
    assert.equal(nextStartsCooling('next', 'undo'), false)
  })
})

describe('hạn', () => {
  test('hẹn giờ tới hạn: "Lượt xe tiếp theo" quay lại', () => {
    const state = g3Expired(LIVE, T0 + 5_000)
    assert.equal(state.offer, null)
    assert.deepEqual(g3Primary(state, IDLE).kind, 'next')
  })

  test('trang ẩn quá hạn rồi hiện lại: lời mời bỏ, bấm không gửi', () => {
    assert.equal(g3Expired(LIVE, T0 + 60_000).offer, null)
  })

  test('còn hạn: giữ nguyên trạng thái', () => {
    assert.equal(g3Expired(LIVE, T0 + 4_999), LIVE)
  })

  test('hết hạn giữ dải lỗi đang hiện', () => {
    const failure = { code: 'LX-1042', message: 'x', retry: true, endsOffer: false }
    assert.equal(g3Expired({ ...LIVE, failure }, T0 + 9_000).failure, failure)
  })
})

describe('lỗi hoàn tác', () => {
  test('409 UNDO_NOT_ALLOWED: dải câu máy chủ, lời mời kết thúc, G3 giữ "Lượt xe tiếp theo"', () => {
    const error = { code: 'UNDO_NOT_ALLOWED', status: 409, message: 'Lệnh cổng đã bắt đầu, không hoàn tác được.' }
    const state = g3Failed(LIVE, error, false, 'LX-1042')
    assert.deepEqual(state, {
      offer: null,
      failure: { code: 'LX-1042', message: 'Lệnh cổng đã bắt đầu, không hoàn tác được.', retry: false, endsOffer: true },
    })
    assert.equal(g3Primary(state, IDLE).kind, 'next')
  })

  test('403, CONFLICT_RETRY (máy chủ đã kết luận): lời mời kết thúc', () => {
    for (const error of [
      { code: 'PERMISSION_DENIED', status: 403, message: 'Không có quyền.' },
      { code: 'CONFLICT_RETRY', status: 409, message: 'Thử lại sau.' },
    ]) {
      assert.equal(g3Failed(LIVE, error, false, 'LX-1042').offer, null)
    }
  })

  test('lỗi mạng/5xx: dải + "Thử lại", lời mời giữ tới hạn', () => {
    const error = { code: 'NETWORK_ERROR', status: null, message: 'Không kết nối được máy chủ.' }
    const state = g3Failed(LIVE, error, true, 'LX-1042')
    assert.equal(state.offer, LIVE.offer)
    assert.equal(state.failure?.retry, true)
    assert.equal(g3Primary(state, IDLE).kind, 'undo')
  })

  test('401: không dải (luồng phiên), lời mời kết thúc', () => {
    const state = g3Failed(LIVE, { code: 'SESSION_EXPIRED', status: 401, message: 'x' }, false, 'LX-1042')
    assert.deepEqual(state, NO_G3_UNDO)
  })

  test('bấm "Hoàn tác" lần mới bỏ dải cũ; "Đóng" bỏ dải', () => {
    const failure = { code: 'LX-1042', message: 'x', retry: true, endsOffer: false }
    assert.equal(g3Sending({ ...LIVE, failure }).failure, null)
    assert.equal(g3Sending(LIVE), LIVE)
    assert.deepEqual(g3Dismissed({ ...LIVE, failure }), LIVE)
  })
})

describe('hoàn tác được: mở lại G2 giữ nháp', () => {
  const confirmed: GateInDraft = {
    ...EMPTY_GATE_IN_DRAFT,
    digits: '1042',
    step: LAST_STEP,
    plate: '51C-123.45',
    driver: 'Nguyễn Văn A',
    container: 'TCXU0759543',
    sealPrefix: 'VN',
    sealNumber: '88421',
    confirmed: true,
    confirmedAt: T0 - 8_000,
    sealOverrideReason: 'Seal thay tại cảng trước',
  }

  test('bước Xác nhận, chưa xác nhận; mọi ô đã nhập còn nguyên', () => {
    assert.deepEqual(reopenedDraft(confirmed), { ...confirmed, step: LAST_STEP, confirmed: false, confirmedAt: null })
  })

  test('nháp mở lại lưu rồi đọc lại (tải lại trang) vẫn ở bước Xác nhận với các ô', () => {
    const reopened = reopenedDraft(confirmed)
    assert.deepEqual(parseGateInDraft(serializeGateInDraft(reopened)), reopened)
  })

  test('câu aria-live', () => {
    assert.deepEqual(gateUndoAnnouncement('LX-1042'), { key: 'gateIn.undo.done', values: { code: 'LX-1042' } })
  })
})

describe('chữ của file dịch', () => {
  const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
    gateIn: { undo: Record<'action' | 'undoing' | 'hint' | 'offline' | 'done' | 'failed' | 'retry' | 'retrying' | 'dismiss', string> }
  }
  const fill = (template: string, values: Record<string, string>) =>
    template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => values[name])

  test('nhãn, phụ đề, mất kết nối, câu thông báo', () => {
    const undo = common.gateIn.undo
    assert.equal(undo.action, 'Hoàn tác')
    assert.equal(undo.undoing, 'Đang hoàn tác…')
    assert.equal(undo.offline, 'Mất kết nối, chưa gửi được.')
    const primary = g3Primary(LIVE, IDLE)
    assert.ok(primary.kind === 'undo')
    assert.equal(fill(undo.hint, primary.button.hint.values), 'Hoàn tác xác nhận gate-in lượt LX-1042')
    const sentence = gateUndoAnnouncement('LX-1042')
    assert.equal(fill(undo.done, sentence.values), 'Đã hoàn tác gate-in lượt LX-1042. Sửa và xác nhận lại.')
    assert.equal(fill(undo.failed, { code: 'LX-1042' }), 'Chưa hoàn tác được gate-in lượt LX-1042')
    for (const key of ['retry', 'retrying', 'dismiss'] as const) assert.ok(undo[key].length > 0)
  })
})
