import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type {
  AlertAttentionItemOut,
  AlertKind,
  AttentionAction,
  AttentionItemOut,
  AttentionKind,
  LaneAttemptKind,
  LaneAttentionItemOut,
  ReplacementAttentionItemOut,
  SlotSchema,
} from '../../src/client/types.gen.ts'
import {
  alertAction,
  alertAttentionRows,
  alertChipVariant,
  attentionAnnouncement,
  attentionEmpty,
  attentionLink,
  attentionRows,
  canDismissLaneAttempt,
  kindChip,
  laneAttentionRows,
  laneKindChip,
  orderRoute,
  orderTitle,
  pendingLabel,
  planAttentionRows,
  replacementAttentionRows,
  type Translate,
} from '../../src/features/yard-overview/attention.ts'
import { pendingButton, receiveQueue, type QueueSnapshot } from '../../src/features/work-orders/queue.ts'

// Story 4.7 phần C: cột "Cần xử lý" của D1: hành động → link, dòng xem của thẻ, chip loại, câu thông báo
// và nút của danh sách chờ (luật cập nhật trực tiếp dùng lại của D5). Story 5.5 phần B: hai nhóm "Ở làn
// cổng" và "Cảnh báo mở" (khóa dòng có tiền tố, chip, hành động theo quyền).

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<
  string,
  unknown
>

/** `t` giả: đọc khóa có dấu chấm trong common.json, thay `{{x}}`. */
const t: Translate = (key, options = {}) => {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], common)
  assert.equal(typeof value, 'string', `thiếu khóa dịch ${key}`)
  return (value as string).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(options[name]))
}

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

function item(id: number, kind: AttentionKind, action: AttentionAction, extra: Partial<AttentionItemOut['order']> = {}): AttentionItemOut {
  return {
    action,
    kind,
    cascade_count: 0,
    reason: 'Ô đích đã có container.',
    order: {
      id,
      code: `L-${String(id).padStart(6, '0')}`,
      kind: 'TRANSFER',
      kind_label: 'Dời container',
      container: { id: 10 + id, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: 'RTG-07',
      source: slot('F5-31-2-1'),
      target: slot('F6-12-3-1'),
      status: 'SUSPENDED',
      status_label: 'Tạm dừng',
      version: 3,
      target_version: 1,
      ...extra,
    },
  }
}

describe('attentionLink', () => {
  test('CHOOSE_SLOT: "Chọn ô mới" chỉ khi có quyền; Quản lý không có hành động', () => {
    const choose = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    assert.deepEqual(attentionLink(choose, true), { kind: 'choose', code: 'L-000001' })
    assert.equal(attentionLink(choose, false), null)
  })

  test('OPEN_MAP: mặt cắt bay của ô nguồn, `o=` row-tier; nguồn rỗng thì ô đích; cả hai rỗng thì không link', () => {
    assert.deepEqual(attentionLink(item(2, 'SUSPENDED', 'OPEN_MAP'), false), { kind: 'map', block: 'F5', bay: '31', o: '2-1' })
    assert.deepEqual(attentionLink(item(3, 'SUSPENDED', 'OPEN_MAP', { source: null }), true), {
      kind: 'map',
      block: 'F6',
      bay: '12',
      o: '3-1',
    })
    assert.equal(attentionLink(item(4, 'SUSPENDED', 'OPEN_MAP', { source: null, target: null }), true), null)
  })

  test('OPEN_QUEUE: /hang-doi; mục "Chưa có RTG" lọc `rtg=none`, mục "Bị chặn" không lọc', () => {
    assert.deepEqual(attentionLink(item(5, 'NO_RTG', 'OPEN_QUEUE'), false), { kind: 'queue', rtg: 'none' })
    assert.deepEqual(attentionLink(item(6, 'BLOCKED', 'OPEN_QUEUE'), true), { kind: 'queue', rtg: undefined })
  })
})

describe('dòng xem của thẻ', () => {
  test('"mã · loại", từ → đến (thiếu thì —), chip loại có chữ trong file dịch', () => {
    const one = item(931, 'SUSPENDED', 'CHOOSE_SLOT')
    assert.equal(orderTitle(one.order), 'L-000931 · Dời container')
    assert.deepEqual(orderRoute(one.order, '—'), { from: 'F5-31-2-1', to: 'F6-12-3-1' })
    assert.deepEqual(orderRoute({ source: null, target: null }, '—'), { from: '—', to: '—' })
    assert.equal(kindChip('SUSPENDED').variant, 'paused')
    assert.deepEqual(
      (['SUSPENDED', 'BLOCKED', 'NO_RTG'] as const).map((kind) => t(kindChip(kind).labelKey)),
      ['Tạm dừng', 'Bị chặn', 'Chưa có RTG'],
    )
  })

  test('id của dòng là id lệnh, giữ đúng thứ tự máy chủ', () => {
    const rows = attentionRows([item(9, 'NO_RTG', 'OPEN_QUEUE'), item(2, 'SUSPENDED', 'CHOOSE_SLOT')])
    assert.deepEqual(
      rows.map((row) => row.id),
      [9, 2],
    )
  })
})

describe('cập nhật trực tiếp', () => {
  const snap = (items: AttentionItemOut[]): QueueSnapshot<ReturnType<typeof attentionRows>[number]> => ({
    rows: attentionRows(items),
    count: items.length,
  })

  test('câu thông báo: "2 mục cần xử lý mới.", "1 mục rời danh sách.", "1 mục mới đang chờ."', () => {
    assert.equal(attentionAnnouncement({ added: 2, removed: 0 }, t), '2 mục cần xử lý mới.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 1 }, t), '1 mục rời danh sách.')
    assert.equal(attentionAnnouncement({ added: 1, removed: 0, pending: true }, t), '1 mục mới đang chờ.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 1, pending: true }, t), 'Có thay đổi đang chờ.')
    assert.equal(attentionAnnouncement({ added: 0, removed: 0 }, t), '')
  })

  test('đang focus trong cột: danh sách giữ nguyên, nút "1 mục mới"; rời cột thì áp, mục mới mang "Mới"', () => {
    const a = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    const b = item(2, 'NO_RTG', 'OPEN_QUEUE')
    const first = receiveQueue(null, '', snap([a]), false)
    const held = receiveQueue(first, '', snap([b, a]), true)
    assert.deepEqual(
      held.snapshot.rows.map((row) => row.id),
      [1],
    )
    const button = pendingButton(held)
    assert.deepEqual(button, { kind: 'new', count: 1 })
    assert.equal(pendingLabel(button!, t), '1 mục mới')
    const applied = receiveQueue(held, '', snap([b, a]), false)
    assert.deepEqual(applied.newIds, [2])
    assert.equal(attentionAnnouncement(applied.announcement!, t), '1 mục cần xử lý mới.')
  })

  test('chỉ đổi thứ tự khi đang focus: nút "Cập nhật danh sách"', () => {
    const a = item(1, 'SUSPENDED', 'CHOOSE_SLOT')
    const b = item(2, 'BLOCKED', 'OPEN_QUEUE')
    const first = receiveQueue(null, '', snap([a, b]), false)
    const held = receiveQueue(first, '', snap([b, a]), true)
    assert.equal(pendingLabel(pendingButton(held)!, t), 'Cập nhật danh sách')
  })
})

function laneItem(id: number, kind: LaneAttemptKind = 'NO_FEASIBLE_SLOT'): LaneAttentionItemOut {
  return {
    id,
    kind,
    lane: 'IN-3',
    lane_direction: 'IN',
    lane_label: 'Làn IN 3',
    created_at: '2026-12-05T03:38:00Z',
    truck_visit_code: 'LX-000457',
    container_number: 'TCXU0759543',
    container_number_display: 'TCXU 075954 3',
    order_code: null,
  }
}

function alertItem(id: number, kind: AlertKind, resolvable = kind !== 'HC_VIOLATION'): AlertAttentionItemOut {
  return {
    id,
    kind,
    kind_label: kind === 'HC_VIOLATION' ? 'Vi phạm ràng buộc cứng' : 'Sai seal',
    container_id: 70 + id,
    container_number: 'TCXU0759543',
    container_number_display: 'TCXU 075954 3',
    detail: 'Sai seal ở làn IN 3 (LX-000457)',
    opened_at: '2026-12-05T03:40:00Z',
    resolvable,
  }
}

describe('Ở làn cổng, Cảnh báo mở (story 5.5 phần B)', () => {
  test('khóa dòng có tiền tố lane-/alert-, không trùng id lệnh; giữ thứ tự máy chủ', () => {
    const lanes = laneAttentionRows([laneItem(931), laneItem(5)])
    const alerts = alertAttentionRows([alertItem(931, 'SEAL_MISMATCH'), alertItem(2, 'HC_VIOLATION')])
    assert.deepEqual(
      lanes.map((row) => row.key),
      ['lane-931', 'lane-5'],
    )
    assert.deepEqual(
      alerts.map((row) => row.key),
      ['alert-931', 'alert-2'],
    )
    const orderIds = attentionRows([item(931, 'SUSPENDED', 'CHOOSE_SLOT')]).map((row) => String(row.id))
    const keys = new Set([...orderIds, ...lanes.map((row) => row.key), ...alerts.map((row) => row.key)])
    assert.equal(keys.size, 5)
  })

  test('chip của mục ở làn: nhãn như "Xe đang chờ" của G2', () => {
    const chip = laneKindChip(laneItem(1, 'NO_FEASIBLE_SLOT'))
    assert.equal(t(chip.labelKey), 'Không còn ô')
    assert.equal(chip.variant, 'blocked')
    assert.equal(t(laneKindChip(laneItem(2, 'SEAL_MISMATCH')).labelKey), 'Sai seal')
  })

  test('chip cảnh báo: vi phạm ràng buộc cứng là chặn, còn lại cảnh báo', () => {
    assert.equal(alertChipVariant('HC_VIOLATION'), 'blocked')
    assert.equal(alertChipVariant('SEAL_MISMATCH'), 'warning')
  })

  test('Điều độ: SEAL_MISMATCH gỡ được thì "Gỡ cảnh báo"; HC_VIOLATION thì "Mở container"', () => {
    const dispatcher = ['list_lane_and_alert_attention', 'resolve_container_alert']
    assert.equal(alertAction(alertItem(1, 'SEAL_MISMATCH'), dispatcher), 'resolve')
    assert.equal(alertAction(alertItem(2, 'HC_VIOLATION'), dispatcher), 'open')
    // Máy chủ báo không gỡ được: không có nút gỡ dù có quyền.
    assert.equal(alertAction(alertItem(3, 'SEAL_MISMATCH', false), dispatcher), 'open')
  })

  test('Quản lý (không có quyền gỡ): cả hai "Mở container"', () => {
    const manager = ['list_lane_and_alert_attention']
    assert.equal(alertAction(alertItem(1, 'SEAL_MISMATCH'), manager), 'open')
    assert.equal(alertAction(alertItem(2, 'HC_VIOLATION'), manager), 'open')
  })

  test('"Bỏ khỏi danh sách" trên thẻ "Ở làn cổng" (retro Epic 5 A1): Điều độ/Quản trị có, Quản lý không', () => {
    assert.equal(canDismissLaneAttempt(['list_lane_and_alert_attention', 'dismiss_lane_attempt']), true)
    assert.equal(canDismissLaneAttempt(['list_lane_and_alert_attention']), false)
    assert.deepEqual(
      ['dismiss', 'dismissing', 'dismissRetry'].map((key) => t(`yardOverview.attention.${key}`)),
      ['Bỏ khỏi danh sách', 'Đang bỏ…', 'Thử lại'],
    )
  })

  test('cột trống chỉ khi cả năm nhóm không có mục; chữ nhóm và hành động trong file dịch', () => {
    assert.equal(attentionEmpty(0, 0, 0, 0, 0), true)
    assert.equal(attentionEmpty(0, 1, 0, 0, 0), false)
    assert.equal(attentionEmpty(0, 0, 1, 0, 0), false)
    assert.equal(attentionEmpty(2, 0, 0, 0, 0), false)
    assert.equal(attentionEmpty(0, 0, 0, 1, 0), false)
    // Story 6.6 phần C: chỉ có mục "Kế hoạch thay thế không có kết quả" thì cột không trống.
    assert.equal(attentionEmpty(0, 0, 0, 0, 1), false)
    assert.deepEqual(
      ['laneGroup', 'alertGroup', 'openContainer', 'viewVisit', 'planGroup', 'viewPlan'].map((key) => t(`yardOverview.attention.${key}`)),
      ['Ở làn cổng', 'Cảnh báo mở', 'Mở container', 'Xem lượt xe', 'Kế hoạch chờ duyệt', 'Xem kế hoạch'],
    )
  })

  test('"Kế hoạch chờ duyệt" (story 6.2 phần B): giữ thứ tự máy chủ, khóa dòng plan-{mã} không trùng nhóm khác', () => {
    const rows = planAttentionRows([
      { code: 'KH-000003', visit_code: 'MSC ANNA / 245N', order_count: 12, updated_at: '2026-12-05T01:00:00Z', supersedes_code: null },
      { code: 'KH-000007', visit_code: 'VAM CO / 1903N', order_count: 3, updated_at: '2026-12-05T02:00:00Z', supersedes_code: 'KH-000002' },
    ])
    assert.deepEqual(
      rows.map((row) => [row.key, row.code, row.order_count]),
      [
        ['plan-KH-000003', 'KH-000003', 12],
        ['plan-KH-000007', 'KH-000007', 3],
      ],
    )
    assert.deepEqual(planAttentionRows([]), [])
    assert.equal(t('yardOverview.attention.planSupersedes', { code: 'KH-000002' }), 'Thay thế KH-000002')
  })

  test('"Kế hoạch thay thế không có kết quả" (story 6.6 phần C): giữ thứ tự máy chủ, khóa dòng replacement-{mã}', () => {
    const rows = replacementAttentionRows([
      replacementItem('KH-000002', 'KH-000001', 'EXPIRED'),
      replacementItem('KH-000009', 'KH-000004', 'NO_RESULT'),
    ])
    assert.deepEqual(
      rows.map((row) => [row.key, row.code, row.supersedes_code, row.failure_code]),
      [
        ['replacement-KH-000002', 'KH-000002', 'KH-000001', 'EXPIRED'],
        ['replacement-KH-000009', 'KH-000009', 'KH-000004', 'NO_RESULT'],
      ],
    )
    // Không trùng khóa của "Kế hoạch chờ duyệt" cùng mã.
    assert.notEqual(rows[0].key, planAttentionRows([{ ...rows[0], order_count: 1, supersedes_code: null }])[0].key)
    assert.deepEqual(replacementAttentionRows([]), [])
    assert.deepEqual(
      ['replacementGroup', 'replacementViewOld'].map((key) => t(`yardOverview.attention.${key}`)),
      ['Kế hoạch thay thế không có kết quả', 'Xem kế hoạch cũ'],
    )
    assert.equal(t('yardOverview.attention.replacementKept', { code: 'KH-000001' }), 'KH-000001 giữ nguyên')
  })
})

function replacementItem(
  code: string,
  supersedes: string,
  failure: ReplacementAttentionItemOut['failure_code'],
): ReplacementAttentionItemOut {
  return {
    code,
    supersedes_code: supersedes,
    vessel_visit_id: 7,
    visit_code: 'MSC ANNA / 245N',
    failure_code: failure,
    message: 'Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên.',
    updated_at: '2026-12-05T03:00:00Z',
  }
}
