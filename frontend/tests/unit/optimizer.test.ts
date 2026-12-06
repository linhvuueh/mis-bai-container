import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { OptimizerInfoOut } from '../../src/client/types.gen.ts'
import { placementSourceChip } from '../../src/features/gate-in/rules.ts'
import {
  finalSourceChip,
  jobStatusKey,
  reasonSentence,
  rowNote,
  toggleExpanded,
  violationLines,
} from '../../src/features/work-orders/optimizer.ts'

// "Chi tiết tối ưu" (story 7.3 phần B): câu theo `reason_kind` (D5), danh sách HC, dòng phụ của D3, nhãn
// trạng thái job, và chip "MIP" của G3 khi bộ tối ưu trả đúng hạn. Mỗi câu của ma trận I/O trong
// spec-7-3b-hien-ly-do-loai-d5-d3-g3.md được kiểm cả khóa lẫn chữ tiếng Việt.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  optimizer: {
    reasons: Record<string, string>
    short: Record<string, string>
    status: Record<string, string>
    planJob: string
    planLate: string
    planFailed: string
  }
  gateIn: { result: { source: Record<string, string> } }
}

/** Chữ của một khóa `optimizer.…` trong file dịch, thay `{{x}}` bằng tham số. */
function text(key: string, params: Record<string, string> | null = null): string {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], common)
  assert.equal(typeof value, 'string', `thiếu khóa ${key}`)
  return Object.entries(params ?? {}).reduce((out, [name, v]) => out.replace(`{{${name}}}`, v), value as string)
}

const HC1 = { code: 'HC-1', message: 'Vi phạm HC-1: ô F2-5-1-1 đã có container.' }

function info(overrides: Partial<OptimizerInfoOut>): OptimizerInfoOut {
  return {
    job_code: 'J-000123',
    job_status: 'SUCCEEDED',
    final_source: 'FALLBACK',
    reason_kind: 'NO_MIP_RESULT',
    hc_violations: [],
    fail_reason: null,
    ...overrides,
  }
}

describe('câu lý do theo reason_kind (D5)', () => {
  const sentence = (value: OptimizerInfoOut) => {
    const chosen = reasonSentence(value, 'không nêu lý do')
    return text(chosen.key, chosen.params)
  }

  test('ma trận I/O của spec', () => {
    assert.equal(sentence(info({ reason_kind: 'MIP_ACCEPTED', final_source: 'MIP' })), 'Dùng đề xuất của bộ tối ưu.')
    assert.equal(sentence(info({ reason_kind: 'MIP_REJECTED', hc_violations: [HC1] })), 'Đề xuất của bộ tối ưu bị loại:')
    assert.equal(sentence(info({ reason_kind: 'LATE', job_status: 'EXPIRED' })), 'Kết quả về muộn — đã dùng luật dự phòng.')
    assert.equal(
      sentence(info({ reason_kind: 'FAILED', job_status: 'FAILED', fail_reason: 'không giải được' })),
      'Bộ tối ưu báo lỗi: không giải được',
    )
    assert.equal(
      sentence(info({ reason_kind: 'EXPIRED', job_status: 'EXPIRED' })),
      'Bộ tối ưu không trả kết quả trước hạn — đã dùng luật dự phòng.',
    )
    assert.equal(
      sentence(info({ reason_kind: 'NO_MIP_RESULT' })),
      'Bộ tối ưu không đề xuất cho container này — đã dùng luật dự phòng.',
    )
    assert.equal(sentence(info({ reason_kind: 'PENDING', job_status: 'CLAIMED', final_source: null })), 'Đang chờ bộ tối ưu.')
    assert.equal(
      sentence(info({ reason_kind: 'MANUAL_OVERRIDE', final_source: 'MANUAL' })),
      'Điều độ đã đổi vị trí bằng tay sau khi tối ưu.',
    )
  })

  test('bị loại không có vi phạm (lúc áp dụng): câu riêng', () => {
    assert.equal(
      sentence(info({ reason_kind: 'MIP_REJECTED' })),
      'Đề xuất của bộ tối ưu bị loại: vi phạm ràng buộc lúc áp dụng.',
    )
  })

  test('báo lỗi không có lý do: chữ thay thế', () => {
    assert.deepEqual(reasonSentence(info({ reason_kind: 'FAILED', fail_reason: '  ' }), 'không nêu lý do'), {
      key: 'optimizer.reasons.FAILED',
      params: { reason: 'không nêu lý do' },
    })
  })
})

describe('danh sách HC và chip nguồn cuối cùng', () => {
  test('mỗi vi phạm một dòng "HC-n — câu", đúng thứ tự', () => {
    const chain = { code: 'CHAIN_REJECTED', message: 'Cả chuỗi bị loại vì một bước khác vi phạm.' }
    assert.deepEqual(violationLines([HC1, chain]), [
      'HC-1 — Vi phạm HC-1: ô F2-5-1-1 đã có container.',
      'CHAIN_REJECTED — Cả chuỗi bị loại vì một bước khác vi phạm.',
    ])
    assert.deepEqual(violationLines([]), [])
  })

  test('nguồn cuối cùng dùng chip nguồn của D5', () => {
    assert.deepEqual(finalSourceChip('MIP'), { labelKey: 'queue.source.SUGGESTION', icon: 'mip' })
    assert.deepEqual(finalSourceChip('FALLBACK'), { labelKey: 'queue.source.FALLBACK', icon: 'fallback' })
    assert.deepEqual(finalSourceChip('MANUAL'), { labelKey: 'queue.source.MANUAL', icon: 'pen' })
    assert.equal(finalSourceChip(null), null)
  })
})

describe('dòng phụ của D3 và dòng job', () => {
  test('chỉ các lý do bộ tối ưu không đóng góp ô', () => {
    assert.equal(rowNote(null), null)
    assert.equal(rowNote(undefined), null)
    assert.equal(rowNote(info({ reason_kind: 'MIP_ACCEPTED', final_source: 'MIP' })), null)
    assert.equal(rowNote(info({ reason_kind: 'PENDING' })), null)
    assert.equal(rowNote(info({ reason_kind: 'MANUAL_OVERRIDE', final_source: 'MANUAL' })), null)
    assert.equal(text('optimizer.short.LATE'), 'Kết quả về muộn')
    assert.deepEqual(rowNote(info({ reason_kind: 'LATE' })), { kind: 'text', key: 'optimizer.short.LATE' })
    for (const kind of ['NO_MIP_RESULT', 'FAILED', 'EXPIRED'] as const) {
      const note = rowNote(info({ reason_kind: kind }))
      assert.ok(note?.kind === 'text')
      text(note.key)
    }
    const atApply = rowNote(info({ reason_kind: 'MIP_REJECTED' }))
    assert.ok(atApply?.kind === 'text')
    assert.equal(text(atApply.key), 'Bị loại lúc áp dụng')
  })

  test('bị loại: mã HC không trùng và câu đầy đủ', () => {
    const hc2 = { code: 'HC-2', message: 'Vi phạm HC-2: lơ lửng.' }
    const note = rowNote(info({ reason_kind: 'MIP_REJECTED', hc_violations: [HC1, hc2, { ...HC1, message: 'khác' }] }))
    assert.ok(note?.kind === 'rejected')
    assert.equal(note.codes, 'HC-1, HC-2')
    assert.equal(text('optimizer.short.rejected', { codes: note.codes }), 'Bị loại: HC-1, HC-2')
    assert.equal(note.lines[0], 'HC-1 — Vi phạm HC-1: ô F2-5-1-1 đã có container.')
  })

  test('nhãn trạng thái job và câu đầu trang', () => {
    for (const status of ['NEW', 'CLAIMED', 'SUCCEEDED', 'EXPIRED', 'FAILED'] as const) text(jobStatusKey(status))
    assert.equal(common.optimizer.planLate, 'Kết quả về muộn')
    assert.equal(text('optimizer.planFailed', { reason: 'không giải được' }), 'Bộ tối ưu báo lỗi: không giải được')
  })

  test('mở/đóng nhiều dòng "Chi tiết tối ưu"', () => {
    const opened = toggleExpanded(new Set(), 7)
    assert.deepEqual([...opened], [7])
    assert.deepEqual([...toggleExpanded(opened, 9)].sort(), [7, 9])
    assert.deepEqual([...toggleExpanded(opened, 7)], [])
  })
})

describe('G3: chip nguồn khi bộ tối ưu trả đúng hạn', () => {
  test('nguồn MIP hiện chip-source nhãn "MIP"', () => {
    const chip = placementSourceChip('MIP')
    assert.deepEqual(chip, { labelKey: 'gateIn.result.source.MIP', icon: 'mip' })
    assert.equal(common.gateIn.result.source.MIP, 'MIP')
  })
})
