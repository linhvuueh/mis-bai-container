import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  checkContainerNumber,
  containerCheckDigit,
  containerNumberParts,
  formatContainerNumber,
  groupContainerNumber,
  isContainerSearch,
  isValidContainerNumber,
  normalizeContainerNumber,
} from '../../src/lib/container-number.ts'

// Test đơn vị của src/lib/container-number.ts (story 2.9 phần B), chạy bằng `node --test` (npm run
// test, bước frontend của scripts/check.sh). Số mẫu chép từ test của máy chủ
// (mis/containers/tests/test_iso6346.py), để hai bên cùng một thuật toán.

const MESSAGES = { required: 'required', format: 'format', checkDigit: 'checkDigit' }

describe('checkContainerNumber', () => {
  for (const number of ['TCXU0759543', 'MSCU1234566', 'CSQU3054383', 'TCXU0000080', 'ABCJ0000010', 'ABCZ0000010']) {
    test(`${number} hợp lệ`, () => {
      assert.equal(checkContainerNumber(number, MESSAGES), null)
      assert.equal(isValidContainerNumber(number), true)
    })
  }

  const invalid: [string, string][] = [
    ['TCXU0759544', 'checkDigit'],
    ['MSCU1234565', 'checkDigit'],
    ['', 'required'],
    ['   ', 'required'],
    ['TCXU075954', 'format'],
    ['TCXU07595431', 'format'],
    ['TCXA0759543', 'format'],
    ['TC1U0759543', 'format'],
    ['TCXU07595A3', 'format'],
    ['TCXU-0759543', 'format'],
    // Chữ số Unicode (không phải ASCII) không lọt qua.
    ['TCXU075954٣', 'format'],
    ['TCXß0759543', 'format'],
  ]
  for (const [number, message] of invalid) {
    test(`${JSON.stringify(number)} sai (${message})`, () => {
      assert.equal(checkContainerNumber(number, MESSAGES), message)
      assert.equal(isValidContainerNumber(number), false)
    })
  }

  test('chuẩn hóa trước khi kiểm: khoảng trắng và chữ thường vẫn hợp lệ', () => {
    for (const raw of [' tcxu 075954 3 ', 'TCXU\t075954\n3', 'tcxu0759543']) {
      assert.equal(checkContainerNumber(raw, MESSAGES), null)
    }
  })
})

test('chữ số kiểm tra của số mẫu, và tổng mod 11 bằng 10 thì tính là 0', () => {
  assert.equal(containerCheckDigit('TCXU075954'), 3)
  assert.equal(containerCheckDigit('TCXU000008'), 0)
  assert.equal(containerCheckDigit('ABCJ000001'), 0)
  assert.equal(containerCheckDigit('TCXU07595'), null)
  assert.equal(containerCheckDigit('TCXU07595-'), null)
})

test('normalizeContainerNumber bỏ mọi khoảng trắng và viết hoa (chỉ khi toàn ASCII)', () => {
  assert.equal(normalizeContainerNumber(' tcxu 075954 3 '), 'TCXU0759543')
  assert.equal(normalizeContainerNumber('TCXU\t075954\n3'), 'TCXU0759543')
  assert.equal(normalizeContainerNumber('tcxu 0759543'), 'TCXU0759543')
  assert.equal(normalizeContainerNumber('tcxß'), 'tcxß')
})

test('formatContainerNumber tách nhóm số đúng dạng; số sai dạng giữ dạng đã chuẩn hóa', () => {
  assert.equal(formatContainerNumber(' tcxu 075954 3 '), 'TCXU 075954 3')
  assert.equal(formatContainerNumber('abc 12'), 'ABC12')
  assert.deepEqual(containerNumberParts('TCXU0759543'), ['TCXU', '075954', '3'])
  assert.equal(containerNumberParts('TCXU075954'), null)
})

test('groupContainerNumber tách nhóm số đang gõ dở', () => {
  assert.equal(groupContainerNumber('TCX'), 'TCX')
  assert.equal(groupContainerNumber('TCXU'), 'TCXU')
  assert.equal(groupContainerNumber('TCXU07'), 'TCXU 07')
  assert.equal(groupContainerNumber('TCXU075954'), 'TCXU 075954')
  assert.equal(groupContainerNumber('TCXU0759543'), 'TCXU 075954 3')
})

test('isContainerSearch: 1-11 chữ cái không dấu hoặc chữ số sau khi chuẩn hóa', () => {
  for (const text of ['0759', 'tcxu 07', ' T ', 'TCXU0759543', 'x\t1\n2']) assert.equal(isContainerSearch(text), true, text)
  for (const text of ['', '   ', 'TC-X', 'TCXU07595431', 'Đ12', 'ß', 'TCX%', '0759_']) {
    assert.equal(isContainerSearch(text), false, text)
  }
})
