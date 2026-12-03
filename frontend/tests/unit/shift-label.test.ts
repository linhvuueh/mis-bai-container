import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { EquipmentOut } from '../../src/client/types.gen.ts'
import {
  addDays,
  assignmentLine,
  cabinHeaderTitle,
  cabinState,
  cabinStateKey,
  currentShift,
  rtgOptionLabel,
  rtgOptions,
} from '../../src/features/cabin/shift-label.ts'

// Story 4.1 phần B: nhãn header cabin R1, trạng thái màn R1, ca hiện tại theo giờ cảng (mặc định và
// `min` của ô ngày ở D11), nhãn RTG trong ô chọn, dòng một phân công.

/** Mốc theo giờ Việt Nam (UTC+7), ví dụ `vn('2026-11-29T02:00')`. */
const vn = (local: string) => Date.parse(`${local}:00+07:00`)

describe('currentShift: ca đang diễn ra theo giờ cảng', () => {
  test('06:00 là đầu ca ngày, cùng ngày', () => {
    assert.deepEqual(currentShift(vn('2026-11-29T06:00')), { date: '2026-11-29', shift: 'DAY' })
  })

  test('17:59 vẫn ca ngày; 18:00 sang ca đêm cùng ngày', () => {
    assert.deepEqual(currentShift(vn('2026-11-29T17:59')), { date: '2026-11-29', shift: 'DAY' })
    assert.deepEqual(currentShift(vn('2026-11-29T18:00')), { date: '2026-11-29', shift: 'NIGHT' })
  })

  test('ca đêm qua nửa đêm thuộc ngày bắt đầu ca: 00:00 và 05:59 là ca đêm hôm trước', () => {
    assert.deepEqual(currentShift(vn('2026-11-30T00:00')), { date: '2026-11-29', shift: 'NIGHT' })
    assert.deepEqual(currentShift(vn('2026-11-30T05:59')), { date: '2026-11-29', shift: 'NIGHT' })
  })

  test('đầu tháng, đầu năm: lùi về ngày cuối của tháng, năm trước', () => {
    assert.deepEqual(currentShift(vn('2026-12-01T03:00')), { date: '2026-11-30', shift: 'NIGHT' })
    assert.deepEqual(currentShift(vn('2027-01-01T01:00')), { date: '2026-12-31', shift: 'NIGHT' })
  })

  test('không theo múi giờ của máy: 23:30 UTC ngày 28 là 06:30 ngày 29 ở cảng', () => {
    assert.deepEqual(currentShift(Date.parse('2026-11-28T23:30:00Z')), { date: '2026-11-29', shift: 'DAY' })
  })

  test('giờ bắt đầu ca theo cấu hình truyền vào', () => {
    const config = { timeZone: 'Asia/Ho_Chi_Minh', dayStart: '07:00', nightStart: '19:00' }
    assert.deepEqual(currentShift(vn('2026-11-29T06:30'), config), { date: '2026-11-28', shift: 'NIGHT' })
    assert.deepEqual(currentShift(vn('2026-11-29T18:30'), config), { date: '2026-11-29', shift: 'DAY' })
  })
})

test('addDays: qua tháng, năm nhuận', () => {
  assert.equal(addDays('2026-11-30', 1), '2026-12-01')
  assert.equal(addDays('2028-03-01', -1), '2028-02-29')
})

describe('cabinHeaderTitle: header hiện trường của Lái RTG', () => {
  test('có phân công: "RTG-07 · F5–F6 · Ca ngày"', () => {
    assert.equal(
      cabinHeaderTitle({ rtg_code: 'RTG-07', blocks_label: 'F5–F6', shift_label: 'Ca ngày' }, 'Lái RTG'),
      'RTG-07 · F5–F6 · Ca ngày',
    )
  })

  test('RTG chưa phụ trách block nào: bỏ đoạn giữa', () => {
    assert.equal(
      cabinHeaderTitle({ rtg_code: 'RTG-07', blocks_label: '', shift_label: 'Ca đêm' }, 'Lái RTG'),
      'RTG-07 · Ca đêm',
    )
  })

  test('chưa có phân công: tên vai trò', () => {
    assert.equal(cabinHeaderTitle(null, 'Lái RTG'), 'Lái RTG')
  })
})

describe('cabinState: trạng thái màn R1 theo me.shift', () => {
  test('null là chưa gán', () => {
    assert.deepEqual(cabinState(null), { kind: 'unassigned' })
  })

  test('RTG hoạt động: chưa có lệnh; RTG bảo trì: dải bảo trì', () => {
    assert.deepEqual(cabinState({ rtg_code: 'RTG-07', rtg_status: 'ACTIVE' }), { kind: 'idle', rtgCode: 'RTG-07' })
    assert.deepEqual(cabinState({ rtg_code: 'RTG-07', rtg_status: 'MAINTENANCE' }), {
      kind: 'maintenance',
      rtgCode: 'RTG-07',
    })
  })

  test('khóa đổi khi trạng thái hoặc RTG đổi', () => {
    assert.equal(cabinStateKey({ kind: 'unassigned' }), 'unassigned')
    assert.notEqual(cabinStateKey({ kind: 'idle', rtgCode: 'RTG-07' }), cabinStateKey({ kind: 'idle', rtgCode: 'RTG-08' }))
    assert.notEqual(
      cabinStateKey({ kind: 'idle', rtgCode: 'RTG-07' }),
      cabinStateKey({ kind: 'maintenance', rtgCode: 'RTG-07' }),
    )
  })
})

describe('ô chọn RTG của D11', () => {
  const item = (code: string, type: 'RTG' | 'STS', status: 'ACTIVE' | 'MAINTENANCE'): EquipmentOut => ({
    // Id riêng cho mỗi mã (QC15 → 15, RTG-07 → 7).
    id: Number(code.replace(/\D/g, '')),
    code,
    type,
    status,
    blocks: [],
    version: 1,
  })

  test('chỉ RTG, giữ thứ tự máy chủ, RTG bảo trì vẫn có', () => {
    const list = [item('QC15', 'STS', 'ACTIVE'), item('RTG-07', 'RTG', 'MAINTENANCE'), item('RTG-01', 'RTG', 'ACTIVE')]
    assert.deepEqual(
      rtgOptions(list).map((rtg) => rtg.code),
      ['RTG-07', 'RTG-01'],
    )
  })

  test('nhãn: RTG bảo trì kèm "· Bảo trì"', () => {
    assert.equal(rtgOptionLabel({ code: 'RTG-07', status: 'MAINTENANCE' }, 'Bảo trì'), 'RTG-07 · Bảo trì')
    assert.equal(rtgOptionLabel({ code: 'RTG-01', status: 'ACTIVE' }, 'Bảo trì'), 'RTG-01')
  })
})

test('dòng một phân công: "29/11/2026 · Ca ngày · RTG-07"', () => {
  assert.equal(assignmentLine('29/11/2026', 'Ca ngày', 'RTG-07'), '29/11/2026 · Ca ngày · RTG-07')
})
