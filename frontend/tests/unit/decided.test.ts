import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { MINE_FILTER, validateDecidedSearch } from '../../src/features/gate-transactions/decided.ts'

// Màn "Đã xử lý" của GATE (story 3.2 phần D): search param của bộ lọc "Của tôi / Tất cả".

describe('validateDecidedSearch', () => {
  test('?loc=cua-toi là lọc "Của tôi"', () => {
    assert.deepEqual(validateDecidedSearch({ loc: 'cua-toi' }), { loc: MINE_FILTER })
  })

  test('không có hoặc giá trị lạ là "Tất cả" (bỏ khỏi URL)', () => {
    for (const loc of [undefined, '', 'tat-ca', 'CUA-TOI', 1, ['cua-toi']]) {
      assert.deepEqual(validateDecidedSearch({ loc }), { loc: undefined }, String(loc))
    }
  })
})
