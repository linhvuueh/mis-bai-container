import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, mock, test } from 'node:test'

import {
  clearDecision,
  DECISION_NOTICE_TTL_MS,
  handOverDecision,
  peekDecision,
  type DecisionNotice,
} from '../../src/features/gate-transactions/decision-notice.ts'

// Kết quả vừa quyết ở hồ sơ G1 chuyển về danh sách (story 3.2 phần B): chỉ đúng GATE vừa quyết nhận,
// tự xóa sau DECISION_NOTICE_TTL_MS hoặc khi danh sách đã nhận.

const APPROVED: DecisionNotice = { kind: 'approved', code: 'GD-000123', truckVisitCode: 'LX-000456' }

describe('decision-notice', () => {
  beforeEach(() => {
    mock.timers.enable({ apis: ['setTimeout'] })
  })

  afterEach(() => {
    clearDecision()
    mock.timers.reset()
  })

  test('đúng người vừa quyết thì nhận được (đọc lại vẫn còn)', () => {
    handOverDecision(APPROVED, 'miko')
    assert.deepEqual(peekDecision('miko'), APPROVED)
    assert.deepEqual(peekDecision('miko'), APPROVED)
  })

  test('tài khoản khác trên cùng tab thì không nhận', () => {
    handOverDecision(APPROVED, 'miko')
    assert.equal(peekDecision('e2e-vao-thang'), null)
  })

  test('hết DECISION_NOTICE_TTL_MS mà chưa ai nhận thì tự xóa', () => {
    handOverDecision(APPROVED, 'miko')
    mock.timers.tick(DECISION_NOTICE_TTL_MS - 1)
    assert.deepEqual(peekDecision('miko'), APPROVED)
    mock.timers.tick(1)
    assert.equal(peekDecision('miko'), null)
  })

  test('clearDecision xóa ngay', () => {
    handOverDecision({ kind: 'rejected', containerNumber: 'TCXU 075954 3' }, 'miko')
    clearDecision()
    assert.equal(peekDecision('miko'), null)
  })
})
