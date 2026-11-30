import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  dismissReconnected,
  INITIAL_CONNECTION,
  nextConnection,
  type ConnectionInput,
  type ConnectionState,
} from '../../src/lib/connection-state.ts'

// Story 4.6 phần A: trạng thái kết nối của màn hiện trường (cabin R1): `lost = !online || stale`;
// "Đã kết nối lại" bật khi `lost` true → false, tắt khi mất kết nối lần nữa hoặc khi màn bỏ dải.

const ONLINE: ConnectionInput = { online: true, stale: false }
const OFFLINE: ConnectionInput = { online: false, stale: false }
const STALE: ConnectionInput = { online: true, stale: true }

/** Chạy lần lượt các đầu vào từ trạng thái ban đầu. */
function run(...inputs: ConnectionInput[]): ConnectionState {
  return inputs.reduce(nextConnection, INITIAL_CONNECTION)
}

describe('nextConnection', () => {
  test('lần mở màn đầu khi đang có mạng: không mất kết nối, không có gì để báo; trả lại đúng prev', () => {
    assert.deepEqual(INITIAL_CONNECTION, { lost: false, reconnected: false })
    assert.equal(nextConnection(INITIAL_CONNECTION, ONLINE), INITIAL_CONNECTION)
  })

  test('offline, hoặc dữ liệu cũ, hoặc cả hai: mất kết nối', () => {
    assert.deepEqual(run(OFFLINE), { lost: true, reconnected: false })
    assert.deepEqual(run(STALE), { lost: true, reconnected: false })
    assert.deepEqual(run({ online: false, stale: true }), { lost: true, reconnected: false })
  })

  test('mở màn khi đang offline: mất kết nối, có mạng thì "Đã kết nối lại"', () => {
    assert.deepEqual(run(OFFLINE, ONLINE), { lost: false, reconnected: true })
  })

  test('mất kết nối → có lại: "Đã kết nối lại" bật, giữ qua các lần render sau', () => {
    const back = run(ONLINE, OFFLINE, ONLINE)
    assert.deepEqual(back, { lost: false, reconnected: true })
    assert.equal(nextConnection(back, ONLINE), back)
  })

  test('dữ liệu cũ hết cũ (poll lại được): cũng là kết nối lại', () => {
    assert.deepEqual(run(STALE, ONLINE), { lost: false, reconnected: true })
  })

  test('có mạng nhưng dữ liệu còn cũ: vẫn mất kết nối, chưa báo kết nối lại', () => {
    assert.deepEqual(run(OFFLINE, STALE), { lost: true, reconnected: false })
  })

  test('mất kết nối lần nữa trong lúc "Đã kết nối lại" đang hiện: dải kết nối lại tắt', () => {
    assert.deepEqual(run(OFFLINE, ONLINE, OFFLINE), { lost: true, reconnected: false })
    assert.deepEqual(run(OFFLINE, ONLINE, OFFLINE, ONLINE), { lost: false, reconnected: true })
  })
})

describe('dismissReconnected', () => {
  test('bỏ dải "Đã kết nối lại"; lần render sau không bật lại', () => {
    const dismissed = dismissReconnected(run(OFFLINE, ONLINE))
    assert.deepEqual(dismissed, { lost: false, reconnected: false })
    assert.equal(nextConnection(dismissed, ONLINE), dismissed)
  })

  test('dải không đang hiện: trả lại đúng prev', () => {
    const lost = run(OFFLINE)
    assert.equal(dismissReconnected(lost), lost)
    assert.equal(dismissReconnected(INITIAL_CONNECTION), INITIAL_CONNECTION)
  })
})
