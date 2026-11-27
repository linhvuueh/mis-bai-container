import assert from 'node:assert/strict'
import { test } from 'node:test'

import { accountLine } from '../../src/lib/account-line.ts'

test('menu tài khoản: có tên thì "Tên | tên đăng nhập"', () => {
  assert.equal(accountLine({ display_name: 'Mina', username: 'quantri' }), 'Mina | quantri')
})

test('menu tài khoản: chưa có tên riêng thì chỉ tên đăng nhập, không lặp', () => {
  assert.equal(accountLine({ display_name: 'e2e-dieu-do', username: 'e2e-dieu-do' }), 'e2e-dieu-do')
})
