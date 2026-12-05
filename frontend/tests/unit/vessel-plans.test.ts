import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { OrderKind, OrderStatus, PlanStatus, TargetSource } from '../../src/client/types.gen.ts'
import {
  adoptVersion,
  APPROVE_VESSEL_PLAN,
  approveAction,
  approveBlock,
  approveOutcome,
  CANCEL_VESSEL_PLAN,
  canCancelPlan,
  canDo,
  canEditRow,
  cancelPlanQuestion,
  canRecomputePlan,
  canShowMore,
  FILTER_OPTIONS,
  filterStatus,
  isPlanBay,
  isPlanCell,
  isPlanFinal,
  isPlanHighlightable,
  isPlanItemGone,
  isRecomputeRow,
  issueDisplay,
  keepEditableDrafts,
  mapBlock,
  missingReasonCount,
  needsBlockList,
  newDraft,
  nextLimit,
  pickerStartOf,
  planActionFailure,
  otherPlanBlocks,
  PLAN_MAX_LIMIT,
  PLAN_PAGE_SIZE,
  parsePlanCode,
  planBays,
  planBlocks,
  planOrderCodes,
  planSlotCodes,
  planStatusChip,
  reasonNote,
  RECOMPUTE_VESSEL_PLAN,
  recomputeBlock,
  RETARGET_VESSEL_PLAN_ITEM,
  showRtgColumn,
  updateDraft,
  validateVesselPlanSearch,
  type PlanActionRow,
  type PlanDraft,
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

// ---------------------------------------------------------------------------------------
// Story 6.3 phần B: sửa dòng, tính lại, hủy kế hoạch
// ---------------------------------------------------------------------------------------

function actionRow(kind: OrderKind, status: OrderStatus, source: TargetSource | null): PlanActionRow {
  return { kind, status, target_source: source }
}

const ALL_PLAN_STATUSES: PlanStatus[] = ['COMPUTING', 'PENDING_APPROVAL', 'APPROVED', 'CANCELLED', 'SUPERSEDED']

describe('quyền và điều kiện hiện nút', () => {
  test('mỗi nút cần đúng operation id của nó', () => {
    assert.equal(RETARGET_VESSEL_PLAN_ITEM, 'retarget_vessel_plan_item')
    assert.equal(RECOMPUTE_VESSEL_PLAN, 'recompute_vessel_plan')
    assert.equal(CANCEL_VESSEL_PLAN, 'cancel_vessel_plan')
    const permissions = ['get_vessel_plan', 'recompute_vessel_plan']
    assert.equal(canDo(permissions, 'recompute'), true)
    assert.equal(canDo(permissions, 'retarget'), false)
    assert.equal(canDo(permissions, 'cancel'), false)
    // Quyền của D5 không mở nút của D3.
    assert.equal(canDo(['retarget_work_order', 'cancel_work_order'], 'retarget'), false)
  })

  test('"Sửa dòng" chỉ ở dòng dỡ chờ duyệt của kế hoạch chờ duyệt hay đã duyệt (story 6.4: dòng ở lại sau khi duyệt)', () => {
    const discharge = actionRow('DISCHARGE', 'PENDING_APPROVAL', 'SUGGESTION')
    for (const status of ALL_PLAN_STATUSES) {
      assert.equal(canEditRow(status, discharge), status === 'PENDING_APPROVAL' || status === 'APPROVED', status)
    }
    // Kế hoạch đã duyệt: dòng đã phát hành, lệnh xếp còn lại không sửa được.
    assert.equal(canEditRow('APPROVED', actionRow('DISCHARGE', 'RELEASED', 'SUGGESTION')), false)
    assert.equal(canEditRow('APPROVED', actionRow('LOAD', 'PENDING_APPROVAL', null)), false)
    assert.equal(canEditRow('APPROVED', actionRow('DISCHARGE', 'PENDING_APPROVAL', null)), true)
    assert.equal(canEditRow('PENDING_APPROVAL', actionRow('LOAD', 'PENDING_APPROVAL', null)), false)
    assert.equal(canEditRow('PENDING_APPROVAL', actionRow('DISCHARGE', 'PLANNING', null)), false)
    assert.equal(canEditRow('PENDING_APPROVAL', actionRow('DISCHARGE', 'CANCELLED', 'MANUAL')), false)
    // Dòng chưa có ô và dòng đã sửa tay vẫn sửa được.
    assert.equal(canEditRow('PENDING_APPROVAL', actionRow('DISCHARGE', 'PENDING_APPROVAL', null)), true)
    assert.equal(canEditRow('PENDING_APPROVAL', actionRow('DISCHARGE', 'PENDING_APPROVAL', 'MANUAL')), true)
  })

  test('"Yêu cầu tính lại" chỉ khi chờ duyệt; "Hủy kế hoạch" khi đang tạo gợi ý hay chờ duyệt', () => {
    assert.deepEqual(ALL_PLAN_STATUSES.filter(canRecomputePlan), ['PENDING_APPROVAL'])
    assert.deepEqual(ALL_PLAN_STATUSES.filter(canCancelPlan), ['COMPUTING', 'PENDING_APPROVAL'])
  })
})

describe('"Yêu cầu tính lại"', () => {
  test('dòng tính lại được: dòng dỡ chờ duyệt chưa sửa tay, kể cả dòng chưa có ô', () => {
    assert.equal(isRecomputeRow(actionRow('DISCHARGE', 'PENDING_APPROVAL', 'SUGGESTION')), true)
    assert.equal(isRecomputeRow(actionRow('DISCHARGE', 'PENDING_APPROVAL', 'FALLBACK')), true)
    assert.equal(isRecomputeRow(actionRow('DISCHARGE', 'PENDING_APPROVAL', null)), true)
    assert.equal(isRecomputeRow(actionRow('DISCHARGE', 'PENDING_APPROVAL', 'MANUAL')), false)
    assert.equal(isRecomputeRow(actionRow('LOAD', 'PENDING_APPROVAL', null)), false)
    assert.equal(isRecomputeRow(actionRow('DISCHARGE', 'RELEASED', 'SUGGESTION')), false)
  })

  test('bị chặn khi mọi dòng dỡ đã sửa tay hay không có dòng dỡ; rồi khi còn bản nháp', () => {
    const manual = [actionRow('DISCHARGE', 'PENDING_APPROVAL', 'MANUAL'), actionRow('LOAD', 'PENDING_APPROVAL', null)]
    assert.equal(recomputeBlock(manual, 0), 'manualOnly')
    assert.equal(recomputeBlock([actionRow('LOAD', 'PENDING_APPROVAL', null)], 0), 'manualOnly')
    assert.equal(recomputeBlock([], 0), 'manualOnly')
    const mixed = [...manual, actionRow('DISCHARGE', 'PENDING_APPROVAL', 'SUGGESTION')]
    assert.equal(recomputeBlock(mixed, 0), null)
    assert.equal(recomputeBlock(mixed, 2), 'drafts')
    // Không có gì để tính lại thì câu đó đứng trước (đóng bản nháp cũng không giúp gì).
    assert.equal(recomputeBlock(manual, 1), 'manualOnly')
    assert.match(text('vesselPlans.actions.recompute.manualOnly'), /^Mọi dòng dỡ đã sửa tay/)
    assert.equal(text('vesselPlans.actions.recompute.drafts'), 'Lưu hoặc bỏ các dòng đang sửa trước khi tính lại.')
  })
})

describe('"Hủy kế hoạch"', () => {
  test('câu hỏi nêu mã và số lệnh (cancel_count của máy chủ)', () => {
    const template = text('vesselPlans.actions.cancel.question')
    const question = cancelPlanQuestion({ code: 'KH-000012', cancel_count: 3 }, (code, count) =>
      template.replace('{{code}}', code).replace('{{count}}', String(count)),
    )
    assert.equal(question, 'Hủy kế hoạch KH-000012? 3 lệnh sẽ bị hủy và các ô giữ chỗ được nhả.')
  })
})

describe('bản nháp sửa dòng và "thiếu lý do"', () => {
  const draft = (orderId: number, target: string | null, reason: string, version = 1): PlanDraft => ({
    orderId,
    target,
    reason,
    version,
  })

  test('đếm bản nháp đã chọn ô mà lý do rỗng hay chỉ khoảng trắng', () => {
    assert.equal(missingReasonCount([]), 0)
    assert.equal(
      missingReasonCount([
        draft(1, 'F5-31-2-1', ''),
        draft(2, 'F5-31-3-1', '   '),
        draft(3, 'F5-31-4-1', 'Ô gợi ý nằm dưới lối xe'),
        // Chưa chọn ô: chưa phải dòng sửa.
        draft(4, null, ''),
      ]),
      2,
    )
    assert.deepEqual(newDraft(7, 4), { orderId: 7, target: null, reason: '', version: 4 })
  })

  test('dòng phụ dưới "Đã sửa tay": thiếu lý do trước, rồi "đủ lý do" khi đã có dòng sửa tay', () => {
    assert.deepEqual(reasonNote(1, 2), { kind: 'missing', count: 2 })
    assert.deepEqual(reasonNote(0, 1), { kind: 'missing', count: 1 })
    assert.deepEqual(reasonNote(3, 0), { kind: 'complete' })
    assert.equal(reasonNote(0, 0), null)
    assert.equal(text('vesselPlans.summary.missingReason'), 'Còn {{count}} dòng sửa thiếu lý do')
    assert.equal(text('vesselPlans.summary.reasonsComplete'), 'Đã đủ lý do')
  })

  test('bỏ bản nháp của dòng không còn sửa được, giữ dòng đang gửi; không bỏ gì thì giữ đúng mảng cũ', () => {
    const items = [
      { id: 1, ...actionRow('DISCHARGE', 'PENDING_APPROVAL', 'SUGGESTION') },
      { id: 2, ...actionRow('DISCHARGE', 'RELEASED', 'SUGGESTION') },
    ]
    const drafts = [draft(1, null, ''), draft(2, null, ''), draft(3, null, '')]
    assert.deepEqual(keepEditableDrafts(drafts, 'PENDING_APPROVAL', items, new Set()), [drafts[0]])
    assert.deepEqual(keepEditableDrafts(drafts, 'PENDING_APPROVAL', items, new Set([3])), [drafts[0], drafts[2]])
    assert.deepEqual(keepEditableDrafts(drafts, 'COMPUTING', items, new Set()), [])
    // Kế hoạch vừa duyệt: bản nháp của dòng còn chờ duyệt giữ lại; dòng vừa phát hành thì bỏ.
    assert.deepEqual(keepEditableDrafts(drafts, 'APPROVED', items, new Set()), [drafts[0]])
    assert.deepEqual(keepEditableDrafts(drafts, 'CANCELLED', items, new Set()), [])
    const kept = [drafts[0]]
    assert.equal(keepEditableDrafts(kept, 'PENDING_APPROVAL', items, new Set()), kept)
  })

  test('bản nháp giữ version lúc mở qua poll (dòng đổi version), qua prune và qua lần panel báo ô/lý do; "Tải lại" mới nhận version mới', () => {
    const opened = [newDraft(1, 3)]
    // Poll trả dòng đã bị người khác sửa (version 5): prune giữ nguyên bản nháp, version vẫn 3.
    const polled = [{ id: 1, version: 5, ...actionRow('DISCHARGE', 'PENDING_APPROVAL', 'MANUAL') }]
    const pruned = keepEditableDrafts(opened, 'PENDING_APPROVAL', polled, new Set())
    assert.equal(pruned, opened)
    assert.equal(pruned[0].version, 3)
    // Panel báo ô và lý do: version vẫn 3 (lần lưu gửi 3, máy chủ trả 409 STALE_VERSION thay vì ghi đè).
    const updated = updateDraft(pruned, { orderId: 1, target: 'F5-31-2-1', reason: 'Sát lối đi' })
    assert.deepEqual(updated, [{ orderId: 1, target: 'F5-31-2-1', reason: 'Sát lối đi', version: 3 }])
    assert.equal(updateDraft(updated, { orderId: 1, target: 'F5-31-2-1', reason: 'Sát lối đi' }), updated)
    assert.equal(updateDraft(updated, { orderId: 9, target: null, reason: '' }), updated)
    // "Tải lại": nhận version mới, giữ ô và lý do.
    const reloaded = adoptVersion(updated, 1, 5)
    assert.deepEqual(reloaded, [{ orderId: 1, target: 'F5-31-2-1', reason: 'Sát lối đi', version: 5 }])
    assert.equal(adoptVersion(reloaded, 1, 5), reloaded)
    assert.equal(adoptVersion(reloaded, 9, 7), reloaded)
  })
})

describe('bộ chọn ô của "Sửa dòng"', () => {
  const slotOf = (block_code: string, bay: number) => ({ block_code, bay })

  test('mở ở ô đích của dòng; chưa có ô thì ô đích của dòng khác; không dòng nào có ô thì block đầu tiên, bay 1', () => {
    const own = { id: 1, target: slotOf('F6', 12) }
    const none = { id: 2, target: null }
    const other = { id: 3, target: slotOf('F5', 31) }
    assert.deepEqual(pickerStartOf(own, [own, none, other], 'A1'), { block: 'F6', bay: 12 })
    assert.deepEqual(pickerStartOf(none, [none, other, own], 'A1'), { block: 'F5', bay: 31 })
    assert.deepEqual(pickerStartOf(none, [none], 'A1'), { block: 'A1', bay: 1 })
    assert.equal(pickerStartOf(none, [none], null), null)
    assert.equal(needsBlockList([none]), true)
    assert.equal(needsBlockList([none, other]), false)
  })
})

describe('lỗi của sửa dòng, tính lại, hủy', () => {
  const error = (status: number | null, code: string, fields: Record<string, string[]> = {}) => ({ status, code, fields })

  test('sửa dòng: ô, dữ liệu cũ, lý do, mã ô sai, dòng không còn', () => {
    assert.equal(planActionFailure(error(401, 'NOT_AUTHENTICATED'), 'item'), 'signIn')
    assert.equal(planActionFailure(error(null, 'NETWORK_ERROR'), 'item'), 'retry')
    assert.equal(planActionFailure(error(503, 'SERVER_ERROR'), 'item'), 'retry')
    assert.equal(planActionFailure(error(422, 'REASON_REQUIRED'), 'item'), 'reason')
    assert.equal(planActionFailure(error(422, 'VALIDATION_ERROR', { reason: ['Tối đa 500 ký tự.'] }), 'item'), 'reason')
    assert.equal(planActionFailure(error(422, 'VALIDATION_ERROR', { target: ['Mã ô sai dạng.'] }), 'item'), 'target')
    assert.equal(planActionFailure(error(409, 'SLOT_TAKEN'), 'item'), 'slot')
    assert.equal(planActionFailure(error(409, 'HC_VIOLATION'), 'item'), 'slot')
    assert.equal(planActionFailure(error(409, 'ORDER_BLOCKED'), 'item'), 'blocked')
    assert.equal(planActionFailure(error(409, 'STALE_VERSION'), 'item'), 'stale')
    assert.equal(planActionFailure(error(409, 'INVALID_TRANSITION'), 'item'), 'stale')
    assert.equal(planActionFailure(error(404, 'NOT_FOUND'), 'item'), 'other')
    assert.equal(planActionFailure(error(403, 'FORBIDDEN'), 'item'), 'other')
  })

  test('tính lại và hủy: mọi 409 là dữ liệu cũ (kèm "Tải lại"); thiếu lý do hủy hiện ở ô lý do', () => {
    assert.equal(planActionFailure(error(409, 'INVALID_TRANSITION'), 'plan'), 'stale')
    assert.equal(planActionFailure(error(409, 'CONFLICT_RETRY'), 'plan'), 'stale')
    assert.equal(planActionFailure(error(422, 'REASON_REQUIRED'), 'plan'), 'reason')
    assert.equal(planActionFailure(error(404, 'NOT_FOUND'), 'plan'), 'other')
  })

  test('bộ chọn ô của dòng không dùng được nữa: 404 hay 409 INVALID_TRANSITION', () => {
    assert.equal(isPlanItemGone({ status: 404, code: 'NOT_FOUND' }), true)
    assert.equal(isPlanItemGone({ status: 409, code: 'INVALID_TRANSITION' }), true)
    assert.equal(isPlanItemGone({ status: 422, code: 'VALIDATION_ERROR' }), false)
  })
})

// ---------------------------------------------------------------------------------------
// Story 6.4 phần B: duyệt kế hoạch, cột RTG
// ---------------------------------------------------------------------------------------

describe('"Duyệt N lệnh" / "Phát hành N lệnh còn lại"', () => {
  const perms = ['get_vessel_plan', 'approve_vessel_plan']
  const draft = (orderId: number, target: string | null, reason: string): PlanDraft => ({ orderId, target, reason, version: 1 })

  test('nút cần approve_vessel_plan; chờ duyệt là "approve", đã duyệt là "reapprove"; approve_count 0 hay trạng thái khác thì không có nút', () => {
    assert.equal(APPROVE_VESSEL_PLAN, 'approve_vessel_plan')
    assert.equal(canDo(perms, 'approve'), true)
    assert.deepEqual(approveAction({ status: 'PENDING_APPROVAL', approve_count: 3 }, perms), { kind: 'approve', count: 3 })
    assert.deepEqual(approveAction({ status: 'APPROVED', approve_count: 1 }, perms), { kind: 'reapprove', count: 1 })
    assert.equal(approveAction({ status: 'APPROVED', approve_count: 0 }, perms), null)
    assert.equal(approveAction({ status: 'PENDING_APPROVAL', approve_count: 0 }, perms), null)
    for (const status of ['COMPUTING', 'CANCELLED', 'SUPERSEDED'] as PlanStatus[]) {
      assert.equal(approveAction({ status, approve_count: 4 }, perms), null, status)
    }
    // Không quyền (vd. quyền tính lại, hủy) thì không có nút.
    assert.equal(approveAction({ status: 'PENDING_APPROVAL', approve_count: 3 }, ['recompute_vessel_plan', 'cancel_vessel_plan']), null)
  })

  test('bị chặn khi còn dòng sửa thiếu lý do (trước), rồi khi còn bản nháp đang mở; không bản nháp thì bấm được', () => {
    assert.equal(approveBlock([]), null)
    assert.equal(approveBlock([draft(1, 'F5-31-2-1', '  ')]), 'missingReason')
    assert.equal(approveBlock([draft(1, 'F5-31-2-1', 'Sát lối đi'), draft(2, 'F5-31-3-1', '')]), 'missingReason')
    // Panel mở chưa chọn ô, hay đã đủ lý do mà chưa lưu.
    assert.equal(approveBlock([draft(1, null, '')]), 'drafts')
    assert.equal(approveBlock([draft(1, 'F5-31-2-1', 'Sát lối đi')]), 'drafts')
    assert.equal(text('vesselPlans.actions.approve.missingReason'), 'Còn {{count}} dòng sửa thiếu lý do')
    assert.equal(text('vesselPlans.actions.approve.drafts'), 'Lưu hoặc bỏ các dòng đang sửa trước khi duyệt.')
  })

  test('câu kết quả theo released_count/kept_count', () => {
    assert.equal(approveOutcome({ released_count: 3, kept_count: 0 }), 'all')
    assert.equal(approveOutcome({ released_count: 2, kept_count: 1 }), 'partial')
    assert.equal(approveOutcome({ released_count: 0, kept_count: 3 }), 'none')
    assert.equal(text('vesselPlans.actions.approve.submit'), 'Duyệt {{count}} lệnh')
    assert.equal(text('vesselPlans.actions.approve.reapprove'), 'Phát hành {{count}} lệnh còn lại')
    assert.equal(text('vesselPlans.actions.approve.done'), 'Đã duyệt {{code}}: phát hành {{released}} lệnh.')
    assert.equal(
      text('vesselPlans.actions.approve.donePartial'),
      'Đã duyệt {{code}}: phát hành {{released}} lệnh, {{kept}} lệnh ở lại chờ xử lý.',
    )
    assert.equal(text('vesselPlans.actions.approve.none'), 'Chưa phát hành được lệnh nào; xem cảnh báo từng dòng.')
    assert.match(text('vesselPlans.actions.approve.reapproveDone'), /^Đã phát hành thêm {{released}} lệnh/)
    assert.match(text('vesselPlans.actions.approve.reapprovePartial'), /{{kept}} lệnh ở lại chờ xử lý\.$/)
  })

  test('cột RTG khi có dòng đã có RTG (mọi trạng thái kế hoạch) hay kế hoạch đã duyệt', () => {
    assert.equal(showRtgColumn('PENDING_APPROVAL', [{ rtg_code: null }]), false)
    assert.equal(showRtgColumn('PENDING_APPROVAL', [{ rtg_code: null }, { rtg_code: 'RTG-07' }]), true)
    assert.equal(showRtgColumn('APPROVED', [{ rtg_code: null }]), true)
    assert.equal(showRtgColumn('APPROVED', []), true)
    assert.equal(showRtgColumn('CANCELLED', [{ rtg_code: null }]), false)
    // Dòng đã phát hành giữ RTG kể cả khi kế hoạch đã hủy/đã thay: vẫn có cột.
    assert.equal(showRtgColumn('CANCELLED', [{ rtg_code: null }, { rtg_code: 'RTG-07' }]), true)
    assert.equal(showRtgColumn('SUPERSEDED', [{ rtg_code: 'RTG-07' }]), true)
    // Mã rỗng coi như chưa có RTG.
    assert.equal(showRtgColumn('PENDING_APPROVAL', [{ rtg_code: '' }, { rtg_code: null }]), false)
    assert.equal(text('vesselPlans.items.columns.rtg'), 'RTG')
  })
})

describe('nhãn nhật ký của story 6.3', () => {
  test('ba action mới có nhãn tiếng Việt', () => {
    assert.equal(text('audit.actions.VESSEL_PLAN_RECOMPUTE'), 'Yêu cầu tính lại kế hoạch tàu')
    assert.equal(text('audit.actions.VESSEL_PLAN_CANCEL'), 'Hủy kế hoạch tàu')
    assert.equal(text('audit.actions.WORK_ORDER_PLAN_TARGET'), 'Đổi ô đích theo kế hoạch')
  })

  test('story 6.4: nhãn duyệt kế hoạch', () => {
    assert.equal(text('audit.actions.VESSEL_PLAN_APPROVE'), 'Duyệt kế hoạch tàu')
  })
})

describe('story 6.5 phần B: cột "Vấn đề" của dòng bị giữ', () => {
  test('HELD: chip "Bị giữ", câu lý do cạnh chip', () => {
    const held = text('containers.detail.held')
    assert.equal(held, 'Bị giữ')
    assert.deepEqual(issueDisplay({ reason_code: 'HELD', message: 'Container chưa vào bãi.' }, held), {
      held: true,
      chipText: 'Bị giữ',
      detail: 'Container chưa vào bãi.',
    })
  })

  test('mã khác: câu của máy chủ trong chip như cũ, không câu cạnh chip', () => {
    assert.deepEqual(issueDisplay({ reason_code: 'NO_FEASIBLE_SLOT', message: 'Không còn ô hợp lệ cho container' }, 'Bị giữ'), {
      held: false,
      chipText: 'Không còn ô hợp lệ cho container',
      detail: null,
    })
    assert.equal(issueDisplay({ reason_code: 'HC_2', message: 'Ô phía dưới trống.' }, 'Bị giữ').held, false)
  })

  test('HELD mà câu rỗng hay chỉ khoảng trắng: không có câu cạnh chip', () => {
    assert.equal(issueDisplay({ reason_code: 'HELD', message: '' }, 'Bị giữ').detail, null)
    assert.equal(issueDisplay({ reason_code: 'HELD', message: '   ' }, 'Bị giữ').detail, null)
    assert.equal(issueDisplay({ reason_code: 'HELD', message: ' Chưa thông quan. ' }, 'Bị giữ').detail, 'Chưa thông quan.')
  })
})
