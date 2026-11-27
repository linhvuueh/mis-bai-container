import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  blockMessagesOf,
  canResolveAlerts,
  canSetCustoms,
  isOpenStage,
  isUserResolvable,
  nextNotice,
  openVisitOf,
  otherCustomsStatus,
  RESOLVE_CONTAINER_ALERT,
  SET_CUSTOMS_STATUS,
} from '../../src/features/containers/facts.ts'
import type { Stage } from '../../src/client/types.gen.ts'

// Khối "Cập nhật cờ hải quan" và "Gỡ cảnh báo" (story 3.4 phần B): lượt nào hiện, nút nào hiện, giá
// trị chọn sẵn.

const STAGES: Stage[] = ['EXPECTED', 'IN_YARD', 'ON_TRUCK', 'DEPARTED', 'VOID']
const WRITER = [SET_CUSTOMS_STATUS, RESOLVE_CONTAINER_ALERT, 'get_container']
const READER = ['get_container', 'list_containers']

describe('isOpenStage', () => {
  test('chỉ DEPARTED và VOID là đã đóng', () => {
    assert.deepEqual(
      STAGES.filter((stage) => isOpenStage(stage)),
      ['EXPECTED', 'IN_YARD', 'ON_TRUCK'],
    )
  })
})

describe('openVisitOf', () => {
  test('lượt mở đầu tiên theo thứ tự máy chủ trả (mới nhất trước)', () => {
    const visits = [
      { id: 3, stage: 'DEPARTED' as Stage },
      { id: 2, stage: 'IN_YARD' as Stage },
      { id: 1, stage: 'EXPECTED' as Stage },
    ]
    assert.equal(openVisitOf(visits)?.id, 2)
  })

  test('mọi lượt đã rời hoặc đã hủy, hoặc không có lượt: null', () => {
    assert.equal(openVisitOf([{ stage: 'DEPARTED' as Stage }, { stage: 'VOID' as Stage }]), null)
    assert.equal(openVisitOf([]), null)
  })
})

describe('canSetCustoms', () => {
  test('có quyền: chỉ lượt EXPECTED và IN_YARD', () => {
    assert.deepEqual(
      STAGES.filter((stage) => canSetCustoms(WRITER, stage)),
      ['EXPECTED', 'IN_YARD'],
    )
  })

  test('không có quyền (Quản lý): không lượt nào', () => {
    assert.deepEqual(
      STAGES.filter((stage) => canSetCustoms(READER, stage)),
      [],
    )
  })
})

describe('canResolveAlerts', () => {
  test('có quyền: mọi lượt đang mở', () => {
    assert.deepEqual(
      STAGES.filter((stage) => canResolveAlerts(WRITER, stage)),
      ['EXPECTED', 'IN_YARD', 'ON_TRUCK'],
    )
  })

  test('không có quyền: không lượt nào', () => {
    assert.deepEqual(
      STAGES.filter((stage) => canResolveAlerts(READER, stage)),
      [],
    )
  })
})

describe('otherCustomsStatus', () => {
  test('chọn sẵn giá trị khác cờ hiện tại', () => {
    assert.equal(otherCustomsStatus('NOT_CLEARED'), 'CLEARED')
    assert.equal(otherCustomsStatus('CLEARED'), 'NOT_CLEARED')
  })
})

describe('nextNotice', () => {
  test('id tăng mỗi lần (dải nhận focus lại kể cả khi câu không đổi)', () => {
    const first = nextNotice(null, 'Đã gỡ cảnh báo: Sai seal.')
    assert.deepEqual(first, { id: 1, tone: 'success', text: 'Đã gỡ cảnh báo: Sai seal.' })
    assert.deepEqual(nextNotice(first, 'Đã gỡ cảnh báo: Sai seal.'), { id: 2, tone: 'success', text: 'Đã gỡ cảnh báo: Sai seal.' })
    assert.deepEqual(nextNotice(first, 'Cảnh báo này đã được gỡ.', 'info'), { id: 2, tone: 'info', text: 'Cảnh báo này đã được gỡ.' })
  })
})

describe('isUserResolvable', () => {
  test('HC_VIOLATION do hệ thống tự gỡ, các loại khác người dùng gỡ được', () => {
    assert.equal(isUserResolvable('HC_VIOLATION'), false)
    for (const kind of ['ATTRIBUTE_MISMATCH', 'VGM_EXCEEDED', 'SEAL_MISMATCH', 'CONTAINER_MISMATCH'] as const) {
      assert.equal(isUserResolvable(kind), true, kind)
    }
  })
})

describe('blockMessagesOf', () => {
  test('lỗi theo trường khác reason: câu của từng trường', () => {
    const error = { message: 'Dữ liệu không hợp lệ.', fields: { status: ['Giá trị cờ không hợp lệ.'], reason: ['x'] } }
    assert.deepEqual(blockMessagesOf(error), ['Giá trị cờ không hợp lệ.'])
  })

  test('không có lỗi trường (hoặc chỉ reason): câu chung', () => {
    assert.deepEqual(blockMessagesOf({ message: 'Cảnh báo này đã được gỡ.', fields: {} }), ['Cảnh báo này đã được gỡ.'])
    assert.deepEqual(blockMessagesOf({ message: 'Dữ liệu không hợp lệ.', fields: { reason: ['x'] } }), ['Dữ liệu không hợp lệ.'])
  })
})
