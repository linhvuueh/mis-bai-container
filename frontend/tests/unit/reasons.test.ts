import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import { canonicalReason } from '../../src/lib/reasons.ts'

const PRESETS = ['Nghỉ việc', 'Đã cấp lại thẻ nhân viên', 'Ô cũ nằm dưới lối xe']

describe('canonicalReason', () => {
  test('giống một câu có sẵn (hoa/thường, khoảng trắng, dấu chấm cuối, không dấu, Unicode tổ hợp) thì ghi câu có sẵn', () => {
    for (const typed of ['nghỉ việc', '  Nghỉ   việc. ', 'NGHI VIEC', 'Nghỉ việc'.normalize('NFD'), 'nghỉ việc …']) {
      assert.equal(canonicalReason(typed, PRESETS), 'Nghỉ việc', typed)
    }
    assert.equal(canonicalReason('da cap lai the nhan vien', PRESETS), 'Đã cấp lại thẻ nhân viên')
  })

  test('khác ý thì giữ nguyên chữ đã gõ, kể cả khoảng trắng', () => {
    for (const typed of ['Nghỉ việc từ 20/11', 'nghỉ', '  ', '', '...']) {
      assert.equal(canonicalReason(typed, PRESETS), typed, JSON.stringify(typed))
    }
  })
})

describe('reasonField.presets', () => {
  const { reasonField } = JSON.parse(
    readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8'),
  ) as { reasonField: { other: string; presets: Record<string, string[]> } }

  for (const [action, presets] of Object.entries(reasonField.presets)) {
    test(`${action}: 3 đến 7 lý do, không câu nào trùng nhau hay trùng "Khác", không quá 100 ký tự`, () => {
      assert.ok(presets.length >= 3 && presets.length <= 7, String(presets.length))
      presets.forEach((preset, index) => {
        assert.equal(canonicalReason(preset, presets), preset)
        assert.ok(!presets.slice(0, index).includes(preset), `trùng câu trước: ${preset}`)
        assert.equal(canonicalReason(preset, presets.slice(0, index)), preset, `trùng câu trước: ${preset}`)
        assert.equal(preset, preset.trim())
        assert.ok(preset.length > 0 && preset.length <= 100, preset)
        assert.notEqual(canonicalReason(preset, [reasonField.other]), reasonField.other)
      })
    })
  }

  test('cùng một ý ở hai thao tác thì viết y hệt nhau', () => {
    const all = [...new Set(Object.values(reasonField.presets).flat())]
    for (const preset of all) {
      assert.deepEqual(all.filter((other) => canonicalReason(other, [preset]) === preset), [preset])
    }
  })
})
