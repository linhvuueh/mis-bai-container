import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  CANCEL_VESSEL_VISIT,
  canCancelVisit,
  cancelVisitBlock,
  cancelVisitPrompt,
  isCancelled,
  type CancelVisitWords,
} from '../../src/features/vessel-visits/cancel-rules.ts'

// D4 · Tàu/chuyến, "Hủy chuyến" (story 6.6 phần B): ai thấy nút, câu hỏi xác nhận một bước dựng từ xem
// trước, lúc nút gửi bị khóa.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<string, unknown>

/** Đọc một khóa dịch có dấu chấm; thiếu khóa thì test fail. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown> | undefined)?.[part]
  assert.equal(typeof node, 'string', `thiếu khóa dịch ${key}`)
  return node as string
}

/** Điền `{{tên}}` của câu dịch như i18next (không định dạng số). */
function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]))
}

const WORDS: CancelVisitWords = {
  question: (counts) => fill(text('vesselVisits.cancel.question'), { ...counts }),
  questionEmpty: (code) => fill(text('vesselVisits.cancel.questionEmpty'), { code }),
  kept: (count) => fill(text('vesselVisits.cancel.kept'), { count }),
  keptContainers: (count) => fill(text('vesselVisits.cancel.keptContainers'), { count }),
  blocked: (count) => fill(text('vesselVisits.cancel.blocked'), { count }),
}

const DISPATCHER = { permissions: ['list_vessel_visits', 'update_vessel_visit', CANCEL_VESSEL_VISIT] }
const MANAGER = { permissions: ['list_vessel_visits'] }

interface Impact {
  plan_count: number
  cancel_order_count: number
  kept_order_count: number
  container_count: number
  kept_container_count: number
  open_gate_count: number
}

function impact(overrides: Partial<Impact> = {}): Impact {
  return {
    plan_count: 2,
    cancel_order_count: 41,
    kept_order_count: 0,
    container_count: 12,
    kept_container_count: 0,
    open_gate_count: 0,
    ...overrides,
  }
}

describe('canCancelVisit', () => {
  test('Điều độ thấy nút ở chuyến chưa hủy', () => {
    assert.equal(canCancelVisit({ cancelled_at: null }, DISPATCHER), true)
  })

  test('chuyến đã hủy thì không có nút, kể cả với Điều độ', () => {
    assert.equal(canCancelVisit({ cancelled_at: '2026-12-05T02:00:00Z' }, DISPATCHER), false)
  })

  test('Quản lý không có quyền nên không thấy nút', () => {
    assert.equal(canCancelVisit({ cancelled_at: null }, MANAGER), false)
  })

  test('isCancelled theo `cancelled_at`', () => {
    assert.equal(isCancelled({ cancelled_at: null }), false)
    assert.equal(isCancelled({}), false)
    assert.equal(isCancelled({ cancelled_at: '2026-12-05T02:00:00Z' }), true)
  })
})

describe('cancelVisitPrompt', () => {
  test('câu hỏi nêu mã, số kế hoạch, số lệnh và số container', () => {
    const prompt = cancelVisitPrompt('MSC ANNA / 245N', impact(), WORDS)
    assert.equal(
      prompt.question,
      'Hủy chuyến MSC ANNA / 245N? 2 kế hoạch và 41 lệnh sẽ bị hủy, 12 container chờ vào bị hủy lượt.',
    )
    assert.equal(prompt.kept, null)
    assert.equal(prompt.keptContainers, null)
    assert.equal(prompt.blocked, null)
  })

  test('có container chờ vào được giữ lượt thì thêm dòng giữ container', () => {
    const prompt = cancelVisitPrompt('MSC ANNA / 245N', impact({ kept_container_count: 2 }), WORDS)
    assert.equal(prompt.keptContainers, '2 container chờ vào được giữ vì còn lệnh chưa xong.')
  })

  test('có lệnh đang làm thì thêm dòng giữ lệnh', () => {
    const prompt = cancelVisitPrompt('MSC ANNA / 245N', impact({ kept_order_count: 3 }), WORDS)
    assert.equal(prompt.kept, '3 lệnh đang làm được giữ.')
  })

  test('còn giao dịch cổng mở thì có câu chặn', () => {
    const prompt = cancelVisitPrompt('MSC ANNA / 245N', impact({ open_gate_count: 1 }), WORDS)
    assert.equal(prompt.blocked, 'Còn 1 giao dịch cổng chưa xong: từ chối hoặc chờ xe vào trước khi hủy chuyến.')
  })

  test('không có kế hoạch, lệnh hay container nào: câu ngắn, không nêu số 0', () => {
    const prompt = cancelVisitPrompt(
      'EVER GIVEN / 001S',
      impact({ plan_count: 0, cancel_order_count: 0, container_count: 0 }),
      WORDS,
    )
    assert.equal(prompt.question, 'Hủy chuyến EVER GIVEN / 001S? Chuyến chưa có kế hoạch, lệnh hay container chờ vào nào.')
  })

  test('chỉ một trong ba số khác 0 thì vẫn câu đầy đủ', () => {
    const prompt = cancelVisitPrompt(
      'EVER GIVEN / 001S',
      impact({ plan_count: 0, cancel_order_count: 0, container_count: 1 }),
      WORDS,
    )
    assert.equal(prompt.question, 'Hủy chuyến EVER GIVEN / 001S? 0 kế hoạch và 0 lệnh sẽ bị hủy, 1 container chờ vào bị hủy lượt.')
  })
})

describe('cancelVisitBlock', () => {
  test('chưa có lý do (rỗng hay chỉ khoảng trắng) thì khóa vì lý do', () => {
    assert.equal(cancelVisitBlock(impact(), ''), 'reason')
    assert.equal(cancelVisitBlock(impact(), '   '), 'reason')
  })

  test('có lý do thì bấm được', () => {
    assert.equal(cancelVisitBlock(impact(), 'Tàu bỏ chuyến'), null)
  })

  test('còn giao dịch cổng mở thì khóa, xét trước lý do', () => {
    assert.equal(cancelVisitBlock(impact({ open_gate_count: 2 }), 'Tàu bỏ chuyến'), 'gate')
    assert.equal(cancelVisitBlock(impact({ open_gate_count: 2 }), ''), 'gate')
  })
})

describe('câu dịch', () => {
  test('nút, badge, câu cần lý do và nhật ký', () => {
    assert.equal(text('vesselVisits.cancel.open'), 'Hủy chuyến')
    assert.equal(text('vesselVisits.cancelled'), 'Đã hủy')
    assert.equal(text('vesselVisits.cancel.needReason'), 'Cần lý do để hủy chuyến')
    assert.match(text('vesselVisits.cancel.reasonPlaceholder'), /^Ví dụ: /)
    assert.equal(text('audit.actions.VESSEL_VISIT_CANCEL'), 'Hủy chuyến')
    assert.equal(text('audit.actions.CONTAINER_VISIT_VOID'), 'Hủy lượt container')
    for (const field of ['cancelled_at', 'plan_count', 'cancelled_count', 'voided_count', 'kept_container_count']) {
      text(`audit.fields.${field}`)
    }
  })
})
