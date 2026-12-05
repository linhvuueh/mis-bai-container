import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { PlanStatus } from '../../src/client/types.gen.ts'
import {
  canShowMore,
  FILTER_OPTIONS,
  filterStatus,
  isPlanBay,
  isPlanCell,
  isPlanFinal,
  isPlanHighlightable,
  mapBlock,
  nextLimit,
  otherPlanBlocks,
  PLAN_MAX_LIMIT,
  PLAN_PAGE_SIZE,
  parsePlanCode,
  planBays,
  planBlocks,
  planOrderCodes,
  planSlotCodes,
  planStatusChip,
  validateVesselPlanSearch,
  type PlanTargetRow,
} from '../../src/features/vessel-plans/rules.ts'

// D3 · Kế hoạch tàu (story 6.2 phần B): lọc trạng thái từ URL, "Xem thêm", chip theo trạng thái kế hoạch,
// lúc thôi poll, mã kế hoạch trong `?ke-hoach=` của D2, chọn block cho "Xem trên sơ đồ bãi", tập bay và ô
// cần tô.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<string, unknown>

/** Đọc một khóa dịch có dấu chấm; thiếu khóa thì test fail. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown> | undefined)?.[part]
  assert.equal(typeof node, 'string', `thiếu khóa dịch ${key}`)
  return node as string
}

let nextOrder = 900

/** Dòng kế hoạch có ô đích `F5-31-2-3` (hay không có ô khi `slot` null); mã lệnh L-000901, L-000902… */
function row(slot: string | null, code = `L-${String(++nextOrder).padStart(6, '0')}`): PlanTargetRow {
  if (slot === null) return { code, target: null }
  const [block, bay] = slot.split('-')
  return { code, target: { block_code: block, bay: Number(bay), code: slot } }
}

describe('bộ lọc trạng thái', () => {
  test('giá trị hợp lệ giữ nguyên và đổi đúng trạng thái máy chủ; giá trị lạ là "Tất cả"', () => {
    assert.deepEqual(validateVesselPlanSearch({ 'trang-thai': 'cho-duyet' }), { 'trang-thai': 'cho-duyet' })
    assert.deepEqual(validateVesselPlanSearch({ 'trang-thai': 'PENDING_APPROVAL' }), { 'trang-thai': undefined })
    assert.deepEqual(validateVesselPlanSearch({ 'trang-thai': 3 }), { 'trang-thai': undefined })
    assert.deepEqual(validateVesselPlanSearch({}), { 'trang-thai': undefined })
    assert.deepEqual(validateVesselPlanSearch({ 'trang-thai': 'toString' }), { 'trang-thai': undefined })
    assert.equal(filterStatus(undefined), undefined)
    assert.equal(filterStatus('dang-tao'), 'COMPUTING')
    assert.equal(filterStatus('cho-duyet'), 'PENDING_APPROVAL')
    assert.equal(filterStatus('da-duyet'), 'APPROVED')
    assert.equal(filterStatus('da-huy'), 'CANCELLED')
    assert.equal(filterStatus('da-thay'), 'SUPERSEDED')
  })

  test('các lựa chọn theo thứ tự hiện, chữ có trong file dịch', () => {
    assert.deepEqual(
      FILTER_OPTIONS.map((option) => text(option.key)),
      ['Tất cả', 'Đang tạo gợi ý', 'Chờ duyệt', 'Đã duyệt', 'Đã hủy', 'Đã thay thế'],
    )
  })
})

describe('"Xem thêm"', () => {
  test('50 dòng mỗi lần, trần 200', () => {
    assert.equal(nextLimit(PLAN_PAGE_SIZE), 100)
    assert.equal(nextLimit(180), PLAN_MAX_LIMIT)
    assert.equal(canShowMore(50, 50, 51), true)
    assert.equal(canShowMore(50, 50, 50), false)
    assert.equal(canShowMore(PLAN_MAX_LIMIT, 200, 300), false)
  })

  test('máy chủ trả ít hơn limit (tổng vừa tăng giữa hai lần poll): không có "Xem thêm"', () => {
    assert.equal(canShowMore(100, 60, 120), false)
    assert.equal(canShowMore(100, 100, 120), true)
  })
})

describe('trạng thái kế hoạch', () => {
  test('chip: đang tạo gợi ý là in-progress, chờ duyệt pending, đã duyệt success, đã hủy và đã thay cancelled', () => {
    const statuses: PlanStatus[] = ['COMPUTING', 'PENDING_APPROVAL', 'APPROVED', 'CANCELLED', 'SUPERSEDED']
    assert.deepEqual(statuses.map(planStatusChip), ['in-progress', 'pending', 'success', 'cancelled', 'cancelled'])
  })

  test('chỉ kế hoạch chờ duyệt hay đã duyệt có ô giữ chỗ để tô và mở trên sơ đồ bãi', () => {
    assert.deepEqual(
      (['COMPUTING', 'PENDING_APPROVAL', 'APPROVED', 'CANCELLED', 'SUPERSEDED'] as PlanStatus[]).map(isPlanHighlightable),
      [false, true, true, false, false],
    )
  })

  test('thôi poll khi kế hoạch đã hủy hay đã bị thay', () => {
    assert.deepEqual(
      (['COMPUTING', 'PENDING_APPROVAL', 'APPROVED', 'CANCELLED', 'SUPERSEDED'] as PlanStatus[]).map(isPlanFinal),
      [false, false, false, true, true],
    )
  })

  test('câu banner dự phòng và chip đang tạo đúng chữ của story', () => {
    assert.equal(text('vesselPlans.detail.fallback'), 'Bộ tối ưu không trả kết quả trong 120 giây. Kế hoạch dùng luật dự phòng.')
    assert.equal(text('vesselPlans.detail.computing'), 'Đang tạo gợi ý vị trí…')
    assert.equal(text('vesselPlans.detail.computingLimit'), 'Tối đa 120 giây')
    assert.equal(text('shell.screens.ke-hoach-tau'), 'Kế hoạch tàu')
    assert.equal(text('audit.planStatuses.PENDING_APPROVAL'), 'Chờ duyệt')
    assert.equal(text('vesselPlans.detail.computingOverdue'), 'Đã quá 120 giây, MIS đang áp dụng luật dự phòng…')
    for (const key of ['forbidden', 'notFound', 'error', 'computing', 'cancelled', 'superseded', 'noTargets', 'legend']) {
      assert.match(text(`yardBlock.plan.${key}`), /{{code}}/, key)
    }
  })
})

describe('mã kế hoạch trong ?ke-hoach=', () => {
  test('đổi chữ hoa, bỏ khoảng trắng; sai dạng thì bỏ', () => {
    assert.equal(parsePlanCode('KH-000012'), 'KH-000012')
    assert.equal(parsePlanCode(' kh-000012 '), 'KH-000012')
    assert.equal(parsePlanCode('KH-'), undefined)
    assert.equal(parsePlanCode('L-000012'), undefined)
    assert.equal(parsePlanCode('KH-12a'), undefined)
    assert.equal(parsePlanCode(12), undefined)
    assert.equal(parsePlanCode(undefined), undefined)
  })
})

describe('ô đích của kế hoạch trên sơ đồ bãi', () => {
  const items = [row('F6-2-1-1'), row('F5-31-2-3'), row(null), row('F5-31-3-1'), row('F5-40-1-1')]

  test('block có nhiều ô đích nhất (F5: 3, F6: 1)', () => {
    assert.deepEqual(planBlocks(items), [
      { block: 'F6', count: 1 },
      { block: 'F5', count: 3 },
    ])
    assert.equal(mapBlock(items), 'F5')
  })

  test('hòa thì block xuất hiện trước theo thứ tự lệnh', () => {
    assert.equal(mapBlock([row('H3-1-1-1'), row('F5-1-1-1'), row('F5-2-1-1'), row('H3-2-1-1')]), 'H3')
  })

  test('không lệnh nào có ô đích: không có block (không hiện nút)', () => {
    assert.equal(mapBlock([row(null), row(null)]), null)
    assert.equal(mapBlock([]), null)
  })

  test('bay cần tô trong một block, ô cần tô trong một bay', () => {
    assert.deepEqual([...planBays(items, 'F5')].sort((a, b) => a - b), [31, 40])
    assert.deepEqual([...planBays(items, 'F6')], [2])
    assert.equal(planBays(items, 'H3').size, 0)
    assert.deepEqual([...planSlotCodes(items, 'F5', 31)].sort(), ['F5-31-2-3', 'F5-31-3-1'])
    assert.equal(planSlotCodes(items, 'F5', 32).size, 0)
  })

  test('bay chỉ được tô khi có ô đích của kế hoạch và máy chủ còn đếm ô giữ chỗ', () => {
    const bays = planBays(items, 'F5')
    assert.equal(isPlanBay({ bay: 31, reserved: 2 }, bays), true)
    assert.equal(isPlanBay({ bay: 31, reserved: 0 }, bays), false)
    assert.equal(isPlanBay({ bay: 32, reserved: 3 }, bays), false)
  })

  test('ô chỉ được tô khi là ô đích, đang giữ chỗ, và lệnh giữ ô thuộc kế hoạch', () => {
    const plan = [row('F5-31-5-4', 'L-000932'), row('F5-31-6-4', 'L-000933'), row('F5-31-1-1', 'L-000934')]
    const slots = planSlotCodes(plan, 'F5', 31)
    const orders = planOrderCodes(plan)
    assert.equal(isPlanCell({ code: 'F5-31-5-4', state: 'reserved', holderOrderCode: 'L-000932' }, slots, orders), true)
    // Ô đích đã có container (lệnh xong, hay sửa tồn bãi): không tô.
    assert.equal(isPlanCell({ code: 'F5-31-6-4', state: 'occupied' }, slots, orders), false)
    // Ô đích đang giữ cho lệnh khác: không tô.
    assert.equal(isPlanCell({ code: 'F5-31-1-1', state: 'reserved', holderOrderCode: 'L-000801' }, slots, orders), false)
    // Ô đích đã nhả: không tô.
    assert.equal(isPlanCell({ code: 'F5-31-5-4', state: 'empty' }, slots, orders), false)
    // Ô giữ chỗ cho lệnh của kế hoạch nhưng không phải ô đích (lệnh vừa đổi ô): không tô.
    assert.equal(isPlanCell({ code: 'F5-31-2-2', state: 'reserved', holderOrderCode: 'L-000932' }, slots, orders), false)
    assert.equal(isPlanCell({ code: 'F5-31-5-4', state: 'reserved', holderOrderCode: null }, slots, orders), false)
  })

  test('block khác còn ô đích (link ở dòng chú thích), theo thứ tự kế hoạch', () => {
    assert.deepEqual(otherPlanBlocks(items, 'F5'), ['F6'])
    assert.deepEqual(otherPlanBlocks(items, 'F6'), ['F5'])
    assert.deepEqual(otherPlanBlocks(items, 'H3'), ['F6', 'F5'])
  })
})
