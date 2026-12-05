import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { LaneOut } from '../../src/client/types.gen.ts'
import {
  GATE_LANE_HOMES,
  gateHeaderTitle,
  LANE_PICKER_PATH,
  laneHome,
  laneMenuLine,
  laneAllowsScreen,
  laneNextAfterPick,
  laneRedirectNext,
  lanesByDirection,
  needsLane,
  preselectedLane,
} from '../../src/features/gate-lane/rules.ts'

// Làn cổng phía giao diện (story 5.1 phần B): GATE trên điện thoại phải chọn làn trước; màn đầu theo
// chiều làn (làn IN mở G2 · Vào cổng từ story 5.4 phần B; làn OUT mở G4 · Ra cổng từ story 5.8 phần B);
// nhóm làn trên trang chọn làn; chữ header và menu.

function lane(code: string): LaneOut {
  const [direction, number] = code.split('-') as ['IN' | 'OUT', string]
  return { code, direction, label: `Làn ${direction} ${number}` }
}

const LANES = ['IN-1', 'IN-2', 'IN-3', 'IN-4', 'OUT-1', 'OUT-2', 'OUT-3', 'OUT-4'].map(lane)
const ROLES = ['CUSTOMER', 'GATE', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'] as const

describe('needsLane', () => {
  test('GATE ở cửa sổ hẹp chưa có làn: cần chọn', () => {
    assert.equal(needsLane({ role: 'GATE', lane: null }, false), true)
  })

  test('GATE đã có làn, hoặc GATE trên máy tính: không cần', () => {
    assert.equal(needsLane({ role: 'GATE', lane: lane('IN-3') }, false), false)
    assert.equal(needsLane({ role: 'GATE', lane: null }, true), false)
  })

  test('vai trò khác không bao giờ cần làn', () => {
    for (const role of ROLES.filter((role) => role !== 'GATE')) {
      for (const wide of [true, false]) assert.equal(needsLane({ role, lane: null }, wide), false, `${role} ${wide}`)
    }
  })
})

describe('màn theo chiều làn', () => {
  test('IN mở G2 · Vào cổng; OUT mở G4 · Ra cổng', () => {
    assert.deepEqual(GATE_LANE_HOMES, { IN: '/vao-cong', OUT: '/ra-cong' })
    assert.equal(laneHome('IN'), '/vao-cong')
    assert.equal(laneHome('OUT'), '/ra-cong')
  })
})

describe('laneRedirectNext', () => {
  test('link sâu giữ cả query', () => {
    assert.equal(laneRedirectNext('/tra-cuu-container', '/tra-cuu-container'), '/tra-cuu-container')
    assert.equal(laneRedirectNext('/da-xu-ly', '/da-xu-ly?loc=cua-toi'), '/da-xu-ly?loc=cua-toi')
    assert.equal(laneRedirectNext('/cho-duyet/12', '/cho-duyet/12'), '/cho-duyet/12')
  })

  test('màn đầu của một chiều làn vẫn giữ (chưa biết làn sắp chọn); chính trang chọn làn: không có next', () => {
    assert.equal(laneRedirectNext('/cho-duyet', '/cho-duyet'), '/cho-duyet')
    assert.equal(laneRedirectNext('/vao-cong', '/vao-cong'), '/vao-cong')
    assert.equal(laneRedirectNext('/ra-cong', '/ra-cong'), '/ra-cong')
    assert.equal(laneRedirectNext(LANE_PICKER_PATH, `${LANE_PICKER_PATH}?next=/da-xu-ly`), undefined)
  })
})

describe('laneNextAfterPick', () => {
  test('next đúng là màn đầu của chiều vừa chọn: bỏ (về màn đầu)', () => {
    assert.equal(laneNextAfterPick('/vao-cong', 'IN'), undefined)
    assert.equal(laneNextAfterPick('/ra-cong', 'OUT'), undefined)
    assert.equal(laneNextAfterPick('/ra-cong?x=1', 'OUT'), undefined)
  })

  test('màn đầu của chiều kia, link sâu khác hay không có next: giữ nguyên', () => {
    assert.equal(laneNextAfterPick('/cho-duyet', 'IN'), '/cho-duyet')
    assert.equal(laneNextAfterPick('/vao-cong', 'OUT'), '/vao-cong')
    assert.equal(laneNextAfterPick('/ra-cong', 'IN'), '/ra-cong')
    assert.equal(laneNextAfterPick('/cho-duyet', 'OUT'), '/cho-duyet')
    assert.equal(laneNextAfterPick('/da-xu-ly?loc=cua-toi', 'IN'), '/da-xu-ly?loc=cua-toi')
    assert.equal(laneNextAfterPick(undefined, 'IN'), undefined)
  })
})

describe('laneAllowsScreen', () => {
  test('G2 · Vào cổng chỉ ở làn IN', () => {
    assert.equal(laneAllowsScreen('/vao-cong', lane('IN-2')), true)
    assert.equal(laneAllowsScreen('/vao-cong', lane('OUT-1')), false)
    assert.equal(laneAllowsScreen('/vao-cong', null), false)
  })

  test('G4 · Ra cổng chỉ ở làn OUT', () => {
    assert.equal(laneAllowsScreen('/ra-cong', lane('OUT-3')), true)
    assert.equal(laneAllowsScreen('/ra-cong', lane('IN-1')), false)
    assert.equal(laneAllowsScreen('/ra-cong', null), false)
  })

  test('màn không gắn chiều làn: luôn được', () => {
    for (const current of [lane('IN-1'), lane('OUT-1'), null]) {
      assert.equal(laneAllowsScreen('/cho-duyet', current), true)
      assert.equal(laneAllowsScreen('/tra-cuu-container', current), true)
    }
  })
})

describe('lanesByDirection', () => {
  test('hai nhóm theo chiều, giữ thứ tự máy chủ', () => {
    const groups = lanesByDirection(LANES)
    assert.deepEqual(groups.IN.map((item) => item.code), ['IN-1', 'IN-2', 'IN-3', 'IN-4'])
    assert.deepEqual(groups.OUT.map((item) => item.code), ['OUT-1', 'OUT-2', 'OUT-3', 'OUT-4'])
  })

  test('danh sách rỗng: hai nhóm rỗng', () => {
    assert.deepEqual(lanesByDirection([]), { IN: [], OUT: [] })
  })
})

describe('preselectedLane', () => {
  test('làn đang chọn có trong danh sách thì chọn sẵn', () => {
    assert.equal(preselectedLane(LANES, lane('IN-3')), 'IN-3')
  })

  test('chưa có làn, hoặc làn không còn trong danh sách: chưa chọn', () => {
    assert.equal(preselectedLane(LANES, null), '')
    assert.equal(preselectedLane(LANES.slice(0, 2), lane('OUT-2')), '')
  })
})

describe('chữ header và menu', () => {
  test('header: tên làn; chưa có làn thì tên vai trò', () => {
    assert.equal(gateHeaderTitle(lane('IN-3'), 'Cổng'), 'Làn IN 3')
    assert.equal(gateHeaderTitle(null, 'Cổng'), 'Cổng')
  })

  test('menu: "Làn cổng · Làn IN 3", chưa có làn thì "Làn cổng · Chưa chọn"', () => {
    const labels = { title: 'Làn cổng', none: 'Chưa chọn' }
    assert.equal(laneMenuLine(lane('IN-3'), labels), 'Làn cổng · Làn IN 3')
    assert.equal(laneMenuLine(null, labels), 'Làn cổng · Chưa chọn')
  })
})
