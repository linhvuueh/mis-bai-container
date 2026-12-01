import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { canOpen, canView, homePathFor, navItemsFor, screenForPath } from '../../src/features/shell/screens.ts'

// Mục menu và màn đầu theo vai trò và độ rộng (UX-DR8, story 3.5 phần B): GATE trên máy tính (≥ 1024px)
// có "Import cờ hải quan" đứng đầu nav-pill và vào G6; trên điện thoại giữ "Chờ duyệt · Đã xử lý ·
// Container" và vào G1. Các vai trò khác không đổi theo độ rộng.

const ROLES = ['CUSTOMER', 'GATE', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'] as const

function navPaths(role: (typeof ROLES)[number], wide: boolean): string[] {
  return navItemsFor(role, wide).map((item) => item.to)
}

describe('navItemsFor', () => {
  test('GATE rộng: Import cờ hải quan · Chờ duyệt · Đã xử lý · Container', () => {
    assert.deepEqual(navPaths('GATE', true), ['/import-co-hai-quan', '/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
    assert.equal(navItemsFor('GATE', true)[0].labelKey, 'shell.screens.import-co-hai-quan')
  })

  test('GATE hẹp: không có mục Import, giữ Chờ duyệt · Đã xử lý · Container', () => {
    assert.deepEqual(navPaths('GATE', false), ['/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
  })

  test('mục Chờ duyệt vẫn là /cho-duyet (số "Chờ duyệt (n)" gắn theo mục, không theo vị trí)', () => {
    const wide = navItemsFor('GATE', true).find((item) => item.to === '/cho-duyet')
    const narrow = navItemsFor('GATE', false).find((item) => item.to === '/cho-duyet')
    assert.equal(wide?.labelKey, 'shell.screens.cho-duyet')
    assert.equal(narrow?.labelKey, 'shell.screens.cho-duyet')
  })

  test('vai trò khác: cùng mục ở mọi độ rộng, không có G6', () => {
    for (const role of ROLES.filter((role) => role !== 'GATE')) {
      assert.deepEqual(navPaths(role, true), navPaths(role, false), role)
      assert.equal(navPaths(role, true).includes('/import-co-hai-quan'), false, role)
    }
  })

  test('Điều độ/Quản trị: "Hàng đợi" ngay sau "Tổng quan bãi", mục Quản trị (gồm D8) như cũ', () => {
    assert.deepEqual(navPaths('DISPATCHER_ADMIN', true), ['/bai', '/hang-doi', '/container', '/nhat-ky', '/quan-tri/tau-chuyen'])
    assert.equal(navItemsFor('DISPATCHER_ADMIN', true)[4].prefix, '/quan-tri')
  })

  test('Lái RTG: một mục "Cabin RTG" ở mọi độ rộng (nav-pill của top bar khi rộng)', () => {
    for (const wide of [true, false]) {
      const items = navItemsFor('RTG_OPERATOR', wide)
      assert.deepEqual(items.map((item) => item.to), ['/cabin'], String(wide))
      assert.equal(items[0].labelKey, 'shell.screens.cabin')
    }
  })

  test('Quản lý: "Hàng đợi" ngay sau "Tổng quan bãi"', () => {
    assert.deepEqual(navPaths('MANAGER', true), ['/bai', '/hang-doi', '/container', '/bao-cao', '/nhat-ky', '/quan-tri/tau-chuyen'])
  })
})

describe('homePathFor', () => {
  test('GATE: G6 khi rộng, G1 khi hẹp', () => {
    assert.equal(homePathFor('GATE', true), '/import-co-hai-quan')
    assert.equal(homePathFor('GATE', false), '/cho-duyet')
  })

  test('vai trò khác: cùng màn đầu ở mọi độ rộng', () => {
    const expected = { CUSTOMER: '/giao-dich', RTG_OPERATOR: '/cabin', DISPATCHER_ADMIN: '/bai', MANAGER: '/bai' }
    for (const [role, home] of Object.entries(expected) as [keyof typeof expected, string][]) {
      assert.equal(homePathFor(role, true), home, role)
      assert.equal(homePathFor(role, false), home, role)
    }
  })

  test('màn đầu là màn vai trò xem được', () => {
    for (const role of ROLES) {
      for (const wide of [true, false]) assert.equal(canView(homePathFor(role, wide), role), true, `${role} ${wide}`)
    }
  })
})

describe('G6 /import-co-hai-quan', () => {
  test('chỉ GATE xem được; D8 không mở cho GATE', () => {
    for (const role of ROLES) assert.equal(canView('/import-co-hai-quan', role), role === 'GATE', role)
    assert.equal(canView('/quan-tri/import', 'GATE'), false)
  })

  test('là một màn có tên, không có trang con', () => {
    assert.equal(screenForPath('/import-co-hai-quan'), '/import-co-hai-quan')
    assert.equal(screenForPath('/import-co-hai-quan/1'), null)
  })
})

describe('D5 /hang-doi', () => {
  test('chỉ Điều độ/Quản trị và Quản lý xem được; GATE, Khách hàng, Lái RTG thì không', () => {
    for (const role of ROLES) {
      assert.equal(canView('/hang-doi', role), role === 'DISPATCHER_ADMIN' || role === 'MANAGER', role)
      assert.equal(navPaths(role, true).includes('/hang-doi'), canView('/hang-doi', role), role)
    }
  })

  test('không phải màn đầu của vai trò nào, không có trang con', () => {
    for (const role of ROLES) {
      for (const wide of [true, false]) assert.notEqual(homePathFor(role, wide), '/hang-doi', `${role} ${wide}`)
    }
    assert.equal(screenForPath('/hang-doi'), '/hang-doi')
    assert.equal(screenForPath('/hang-doi/1'), null)
  })
})

describe('trang riêng "Chọn ô mới" (story 4.7 phần C)', () => {
  test('chỉ Điều độ/Quản trị mở được; không thành mục menu, không là màn của đường dẫn nào', () => {
    for (const role of ROLES) assert.equal(canOpen('retarget', role), role === 'DISPATCHER_ADMIN', role)
    for (const role of ROLES) assert.equal(canOpen('/bai', role), canView('/bai', role), role)
    assert.equal(screenForPath('/lenh/L-000001/chon-o'), null)
    assert.deepEqual(navPaths('DISPATCHER_ADMIN', true), ['/bai', '/hang-doi', '/container', '/nhat-ky', '/quan-tri/tau-chuyen'])
  })
})
