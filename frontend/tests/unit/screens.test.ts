import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { LaneOut } from '../../src/client/types.gen.ts'
import {
  canOpen,
  canView,
  groupScreensFor,
  homePathFor,
  homeTitle,
  isUnder,
  navItemsFor,
  ROLE_HOMES,
  screenForPath,
  type HomePath,
  type ScreenPath,
} from '../../src/features/shell/screens.ts'

// Mục menu và màn đầu theo vai trò và độ rộng (UX-DR8, story 3.5 phần B): GATE trên máy tính (≥ 1024px)
// có thêm "Import cờ hải quan"; đang trực làn thì ở mọi độ rộng "Vào cổng" (làn IN) hay "Ra cổng" (làn OUT)
// đứng đầu menu và là màn đầu (story 5.4, 5.8 phần B); chưa có làn thì điện thoại vào trang chọn làn, máy tính
// vào G6. Các vai trò khác không đổi theo độ rộng.

const ROLES = ['CUSTOMER', 'GATE', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'] as const

const IN_3: LaneOut = { code: 'IN-3', direction: 'IN', label: 'Làn IN 3' }
const OUT_2: LaneOut = { code: 'OUT-2', direction: 'OUT', label: 'Làn OUT 2' }

/** Người dùng của vai trò, GATE đã chọn làn IN 3 (trừ khi truyền `lane`). */
function user(role: (typeof ROLES)[number], lane: LaneOut | null = role === 'GATE' ? IN_3 : null) {
  return { role, lane }
}

function navPaths(role: (typeof ROLES)[number], wide: boolean, lane: LaneOut | null = user(role).lane): string[] {
  return navItemsFor(role, wide, lane).map((item) => item.to)
}

describe('navItemsFor', () => {
  test('GATE rộng chưa có làn: Import cờ hải quan · Chờ duyệt · Đã xử lý · Container', () => {
    assert.deepEqual(navPaths('GATE', true, null), ['/import-co-hai-quan', '/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
    assert.equal(navItemsFor('GATE', true, null)[0].labelKey, 'shell.screens.import-co-hai-quan')
  })

  test('GATE hẹp ở làn OUT: Ra cổng đứng đầu, không có mục Vào cổng (G2 chỉ ở làn IN)', () => {
    assert.deepEqual(navPaths('GATE', false, OUT_2), ['/ra-cong', '/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
    assert.equal(navItemsFor('GATE', false, OUT_2)[0].labelKey, 'shell.screens.ra-cong')
  })

  test('GATE hẹp chưa có làn: không có Vào cổng hay Ra cổng', () => {
    assert.deepEqual(navPaths('GATE', false, null), ['/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
  })

  test('GATE hẹp ở làn IN: không có mục Import; Vào cổng đứng đầu, rồi Chờ duyệt · Đã xử lý · Container', () => {
    assert.deepEqual(navPaths('GATE', false), ['/vao-cong', '/cho-duyet', '/da-xu-ly', '/tra-cuu-container'])
    assert.equal(navItemsFor('GATE', false, IN_3)[0].labelKey, 'shell.screens.vao-cong')
  })

  test('GATE rộng đang trực làn: mục của làn đứng đầu, rồi Import và các mục như cũ; không có mục của chiều kia', () => {
    const rest = ['/import-co-hai-quan', '/cho-duyet', '/da-xu-ly', '/tra-cuu-container']
    assert.deepEqual(navPaths('GATE', true, IN_3), ['/vao-cong', ...rest])
    assert.deepEqual(navPaths('GATE', true, OUT_2), ['/ra-cong', ...rest])
  })

  test('mục Chờ duyệt vẫn là /cho-duyet (số "Chờ duyệt (n)" gắn theo mục, không theo vị trí)', () => {
    const wide = navItemsFor('GATE', true).find((item) => item.to === '/cho-duyet')
    const narrow = navItemsFor('GATE', false, IN_3).find((item) => item.to === '/cho-duyet')
    assert.equal(wide?.labelKey, 'shell.screens.cho-duyet')
    assert.equal(narrow?.labelKey, 'shell.screens.cho-duyet')
  })

  test('vai trò khác: cùng mục ở mọi độ rộng, không có G6', () => {
    for (const role of ROLES.filter((role) => role !== 'GATE')) {
      assert.deepEqual(navPaths(role, true), navPaths(role, false), role)
      assert.equal(navPaths(role, true).includes('/import-co-hai-quan'), false, role)
    }
  })

  test('Điều độ/Quản trị: "Kế hoạch tàu" (D3) ngay sau "Tổng quan bãi", rồi "Hàng đợi", "Lượt xe" (D6), nhóm "Báo cáo" (S1); mục Quản trị (gồm D8) như cũ', () => {
    assert.deepEqual(navPaths('DISPATCHER_ADMIN', true), ['/bai', '/ke-hoach-tau', '/hang-doi', '/luot-xe-cong', '/container', '/bao-cao', '/nhat-ky', '/quan-tri/tau-chuyen'])
    assert.equal(navItemsFor('DISPATCHER_ADMIN', true)[7].prefix, '/quan-tri')
  })

  test('Lái RTG: một mục "Cabin RTG" ở mọi độ rộng (nav-pill của top bar khi rộng)', () => {
    for (const wide of [true, false]) {
      const items = navItemsFor('RTG_OPERATOR', wide)
      assert.deepEqual(items.map((item) => item.to), ['/cabin'], String(wide))
      assert.equal(items[0].labelKey, 'shell.screens.cabin')
    }
  })

  test('Quản lý: nhóm "Báo cáo" (màn đầu S1) đứng đầu, rồi "Tổng quan bãi", "Hàng đợi", "Lượt xe" (D6)', () => {
    for (const wide of [true, false]) {
      assert.deepEqual(
        navPaths('MANAGER', wide).slice(0, 4),
        ['/bao-cao', '/bai', '/hang-doi', '/luot-xe-cong'],
        String(wide),
      )
    }
    assert.deepEqual(navPaths('MANAGER', true), ['/bao-cao', '/bai', '/hang-doi', '/luot-xe-cong', '/container', '/nhat-ky', '/quan-tri/tau-chuyen'])
  })

  test('mọi vai trò trừ GATE: mục đầu menu chứa màn đầu của vai trò (ROLE_HOMES)', () => {
    for (const role of ['CUSTOMER', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'] as const) {
      for (const wide of [true, false]) {
        const first = navItemsFor(role, wide)[0]
        const home = ROLE_HOMES[role][wide ? 'wide' : 'narrow']
        assert.ok(first.to === home || (first.prefix !== undefined && isUnder(home, first.prefix)), `${role} ${wide}`)
      }
    }
  })
})

describe('homePathFor', () => {
  test('GATE đang trực làn: theo chiều làn ở mọi độ rộng, IN vào G2, OUT vào G4', () => {
    for (const wide of [true, false]) {
      assert.equal(homePathFor(user('GATE', IN_3), wide), '/vao-cong')
      assert.equal(homePathFor(user('GATE', OUT_2), wide), '/ra-cong')
    }
    assert.deepEqual(homeTitle('/vao-cong'), { titleKey: 'shell.screens.vao-cong', width: 'page' })
    assert.deepEqual(homeTitle('/ra-cong'), { titleKey: 'shell.screens.ra-cong', width: 'page' })
  })

  test('GATE chưa có làn: G6 khi rộng, trang chọn làn khi hẹp', () => {
    assert.equal(homePathFor(user('GATE', null), true), '/import-co-hai-quan')
    assert.equal(homePathFor(user('GATE', null), false), '/chon-lan')
    assert.deepEqual(homeTitle('/chon-lan'), { titleKey: 'shell.screens.chon-lan', width: 'page' })
  })

  test('vai trò khác: cùng màn đầu ở mọi độ rộng', () => {
    const expected = { CUSTOMER: '/giao-dich', RTG_OPERATOR: '/cabin', DISPATCHER_ADMIN: '/bai', MANAGER: '/bao-cao' }
    for (const [role, home] of Object.entries(expected) as [keyof typeof expected, string][]) {
      assert.equal(homePathFor(user(role), true), home, role)
      assert.equal(homePathFor(user(role), false), home, role)
    }
  })

  test('màn đầu (đã có làn) là màn vai trò xem được', () => {
    for (const role of ROLES) {
      for (const wide of [true, false]) {
        const home: HomePath = homePathFor(user(role), wide)
        assert.notEqual(home, '/chon-lan', `${role} ${wide}`)
        assert.equal(canView(home as ScreenPath, role), true, `${role} ${wide}`)
      }
    }
  })
})

describe('trang riêng "Chọn làn trực" (story 5.1 phần B)', () => {
  test('chỉ GATE mở được; không thành mục menu, không là màn của đường dẫn nào', () => {
    for (const role of ROLES) assert.equal(canOpen('gateLane', role), role === 'GATE', role)
    assert.equal(screenForPath('/chon-lan'), null)
    for (const wide of [true, false]) assert.equal(navPaths('GATE', wide).includes('/chon-lan' as ScreenPath), false)
  })
})

describe('G6 /import-co-hai-quan', () => {
  test('chỉ GATE xem được; D8 không mở cho GATE', () => {
    for (const role of ROLES) assert.equal(canView('/import-co-hai-quan', role), role === 'GATE', role)
    for (const role of ROLES) assert.equal(canView('/ra-cong', role), role === 'GATE', role)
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
      for (const wide of [true, false]) assert.notEqual(homePathFor(user(role), wide), '/hang-doi', `${role} ${wide}`)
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
    assert.deepEqual(navPaths('DISPATCHER_ADMIN', true), ['/bai', '/ke-hoach-tau', '/hang-doi', '/luot-xe-cong', '/container', '/bao-cao', '/nhat-ky', '/quan-tri/tau-chuyen'])
  })
})

describe('D6 /luot-xe-cong (story 5.10 phần B)', () => {
  test('chỉ Điều độ/Quản trị và Quản lý xem được; Khách hàng, GATE, Lái RTG thì không', () => {
    for (const role of ROLES) {
      assert.equal(canView('/luot-xe-cong', role), role === 'DISPATCHER_ADMIN' || role === 'MANAGER', role)
      assert.equal(canOpen('/luot-xe-cong', role), canView('/luot-xe-cong', role), role)
      for (const wide of [true, false]) {
        assert.equal(navPaths(role, wide).includes('/luot-xe-cong'), canView('/luot-xe-cong', role), `${role} ${wide}`)
      }
    }
  })

  test('mục "Lượt xe" mang nhãn riêng; K3 /luot-xe của Khách hàng giữ nguyên', () => {
    const item = navItemsFor('DISPATCHER_ADMIN', true).find((entry) => entry.to === '/luot-xe-cong')
    assert.equal(item?.labelKey, 'shell.screens.luot-xe-cong')
    assert.equal(item?.prefix, '/luot-xe-cong')
    for (const role of ROLES) assert.equal(canView('/luot-xe', role), role === 'CUSTOMER', role)
  })

  test('chi tiết /luot-xe-cong/<mã> thuộc D6, không thuộc K3 (và ngược lại)', () => {
    assert.equal(screenForPath('/luot-xe-cong'), '/luot-xe-cong')
    assert.equal(screenForPath('/luot-xe-cong/LX-000457'), '/luot-xe-cong')
    assert.equal(screenForPath('/luot-xe/LX-000457'), '/luot-xe')
  })

  test('không phải màn đầu của vai trò nào', () => {
    for (const role of ROLES) {
      for (const wide of [true, false]) assert.notEqual(homePathFor(user(role), wide), '/luot-xe-cong', `${role} ${wide}`)
    }
  })
})

describe('D3 /ke-hoach-tau (story 6.2 phần B)', () => {
  test('chỉ Điều độ/Quản trị xem được và có mục menu; Quản lý và vai trò khác thì không', () => {
    for (const role of ROLES) {
      assert.equal(canView('/ke-hoach-tau', role), role === 'DISPATCHER_ADMIN', role)
      assert.equal(canOpen('/ke-hoach-tau', role), canView('/ke-hoach-tau', role), role)
      for (const wide of [true, false]) {
        assert.equal(navPaths(role, wide).includes('/ke-hoach-tau'), role === 'DISPATCHER_ADMIN', `${role} ${wide}`)
      }
    }
  })

  test('mục "Kế hoạch tàu" mang nhãn riêng; chi tiết /ke-hoach-tau/<mã> thuộc D3; không phải màn đầu', () => {
    const item = navItemsFor('DISPATCHER_ADMIN', true).find((entry) => entry.to === '/ke-hoach-tau')
    assert.equal(item?.labelKey, 'shell.screens.ke-hoach-tau')
    assert.equal(item?.prefix, '/ke-hoach-tau')
    assert.equal(screenForPath('/ke-hoach-tau'), '/ke-hoach-tau')
    assert.equal(screenForPath('/ke-hoach-tau/KH-000012'), '/ke-hoach-tau')
    for (const role of ROLES) {
      for (const wide of [true, false]) assert.notEqual(homePathFor(user(role), wide), '/ke-hoach-tau', `${role} ${wide}`)
    }
  })
})

describe('S1 · Dashboard vận hành và nhóm "Báo cáo" (story 8.2)', () => {
  test('chỉ Điều độ/Quản trị và Quản lý xem được S1 và S2 (/bao-cao/kpi là màn riêng của nhóm)', () => {
    for (const role of ROLES) {
      const reader = role === 'DISPATCHER_ADMIN' || role === 'MANAGER'
      assert.equal(canView('/bao-cao', role), reader, role)
      assert.equal(canView('/bao-cao/kpi', role), reader, role)
      assert.deepEqual(groupScreensFor('bao-cao', role), reader ? ['/bao-cao', '/bao-cao/kpi'] : [], role)
    }
    assert.equal(screenForPath('/bao-cao/kpi'), '/bao-cao/kpi')
    assert.equal(screenForPath('/bao-cao'), '/bao-cao')
  })

  test('mục menu là nhóm "Báo cáo" (nhãn nhóm), đang chọn ở cả /bao-cao/kpi; S2 là mục subnav, không phải mục menu riêng', () => {
    for (const role of ['DISPATCHER_ADMIN', 'MANAGER'] as const) {
      const items = navItemsFor(role, true)
      const item = items.find((entry) => entry.to === '/bao-cao')
      assert.equal(item?.key, 'bao-cao', role)
      assert.equal(item?.labelKey, 'shell.groups.bao-cao', role)
      assert.equal(item?.prefix, '/bao-cao', role)
      assert.equal(items.filter((entry) => entry.prefix === '/bao-cao').length, 1, role)
    }
  })

  test('màn đầu: Quản lý vào S1 ở mọi độ rộng; Điều độ/Quản trị vẫn vào D1', () => {
    for (const wide of [true, false]) {
      assert.equal(homePathFor(user('MANAGER'), wide), '/bao-cao')
      assert.equal(homePathFor(user('DISPATCHER_ADMIN'), wide), '/bai')
    }
    assert.deepEqual(homeTitle('/bao-cao'), { titleKey: 'shell.screens.bao-cao', width: 'full' })
  })
})
