import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { frameFor, WIDE_MIN_WIDTH, WIDE_QUERY } from '../../src/features/shell/frame.ts'

// Khung theo vai trò và độ rộng (UX-DR8, story 3.2 phần C, R1 máy tính ngày 01/12/2026): GATE và Lái RTG
// ≥ 1024px dùng top bar, hẹp hơn dùng header hiện trường; các vai trò máy tính luôn top bar.

describe('frameFor', () => {
  test('GATE: top bar khi rộng, hiện trường khi hẹp', () => {
    assert.equal(frameFor('GATE', true), 'top-bar')
    assert.equal(frameFor('GATE', false), 'field')
  })

  test('Lái RTG: top bar khi rộng, hiện trường khi hẹp', () => {
    assert.equal(frameFor('RTG_OPERATOR', true), 'top-bar')
    assert.equal(frameFor('RTG_OPERATOR', false), 'field')
  })

  test('Khách hàng, Điều độ/Quản trị, Quản lý: top bar ở mọi độ rộng', () => {
    for (const role of ['CUSTOMER', 'DISPATCHER_ADMIN', 'MANAGER'] as const) {
      assert.equal(frameFor(role, true), 'top-bar', role)
      assert.equal(frameFor(role, false), 'top-bar', role)
    }
  })

  test('mốc độ rộng 1024px, cùng media query', () => {
    assert.equal(WIDE_MIN_WIDTH, 1024)
    assert.equal(WIDE_QUERY, '(min-width: 1024px)')
  })
})
