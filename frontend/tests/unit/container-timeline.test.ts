import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { TFunction } from 'i18next'

import type { ContainerEventOut, ContainerVisitOut, SlotSchema } from '../../src/client/types.gen.ts'
import { loadOrderBlock, removedByCorrection, timelineOf } from '../../src/features/containers/rules.ts'

// D7 · Container (story 2.9, story 4.9 phần B): dòng thời gian của một lượt. Sự kiện REMOVE do sửa tồn bãi
// (nguồn CORRECTION) ghi "Gỡ khỏi bãi", và lượt đó không có mốc "Ra cổng"; lượt rời qua cổng thường vẫn có.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  containers: { dash: string; detail: { timeline: Record<string, string> } }
  yardBlock: { panel: { causes: Record<string, string> } }
}

/** `t` giả: đọc file dịch tiếng Việt, thay `{{biến}}`. */
const t = ((key: string, options: Record<string, unknown> = {}) => {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown> | undefined)?.[part]
  const text = typeof node === 'string' ? node : String(options.defaultValue ?? key)
  return text.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(options[name] ?? ''))
}) as unknown as TFunction

const words = common.containers.detail.timeline
const causes = common.yardBlock.panel.causes

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

function event(id: number, extra: Partial<ContainerEventOut>): ContainerEventOut {
  return {
    id,
    kind: 'PLACE',
    cause: 'SEED',
    src: null,
    dst: null,
    exit_via: null,
    occurred_at: `2026-12-0${id}T03:00:00Z`,
    reverses_id: null,
    suggestion_source: null,
    ...extra,
  }
}

function visit(events: ContainerEventOut[], extra: Partial<ContainerVisitOut> = {}): ContainerVisitOut {
  return {
    id: 1,
    number: 'TCXU0759543',
    number_display: 'TCXU 075954 3',
    created_at: '2026-12-01T01:00:00Z',
    customs_status: 'CLEARED',
    deliver_eligible: true,
    load_eligible: false,
    direction: 'IMPORT',
    kind: 'GP',
    events,
    exit_via: 'GATE',
    held: false,
    held_reasons: [],
    imdg_class: null,
    open_alerts: [],
    pod: null,
    set_temperature_c: null,
    slot: null,
    stage: 'DEPARTED',
    vessel_visit: null,
    vgm_kg: null,
    ...extra,
  }
}

const PLACED = event(1, { kind: 'PLACE', dst: slot('F5-31-2-3') })

describe('timelineOf', () => {
  test('gỡ khỏi bãi do sửa tồn bãi: mốc "Gỡ khỏi bãi · Sửa tồn bãi", không có "Ra cổng"', () => {
    const milestones = timelineOf(
      t,
      visit([PLACED, event(2, { kind: 'REMOVE', cause: 'CORRECTION', src: slot('F5-31-2-3'), exit_via: 'TRUCK' })]),
    )
    assert.deepEqual(
      milestones.map((item) => item.label),
      [words.created, 'Vào bãi tại F5-31-2-3', words.removeCorrection],
    )
    assert.equal(words.removeCorrection, 'Gỡ khỏi bãi')
    assert.equal(milestones[2].source, causes.CORRECTION)
    assert.equal(milestones[2].source, 'Sửa tồn bãi')
    assert.ok(!milestones.some((item) => item.key === 'gate-out'))
  })

  test('lượt rời qua cổng thường (REMOVE lên xe do lệnh): vẫn có "Ra cổng" ở cuối, không giờ', () => {
    const milestones = timelineOf(
      t,
      visit([PLACED, event(2, { kind: 'REMOVE', cause: 'ORDER', src: slot('F5-31-2-3'), exit_via: 'TRUCK' })]),
    )
    assert.deepEqual(
      milestones.map((item) => item.label),
      [words.created, 'Vào bãi tại F5-31-2-3', words.removeTRUCK, words.gateOut],
    )
    assert.equal(milestones[3].time, null)
    assert.equal(milestones[3].source, null)
  })

  test('có sự kiện GATE_OUT (story 5.8 phần A): "Ra cổng" có giờ, không thêm mốc "Ra cổng" không giờ', () => {
    const milestones = timelineOf(
      t,
      visit([
        PLACED,
        event(2, { kind: 'REMOVE', cause: 'ORDER', src: slot('F5-31-2-3'), exit_via: 'TRUCK' }),
        event(3, { kind: 'GATE_OUT', cause: 'ORDER' }),
      ]),
    )
    assert.deepEqual(
      milestones.map((item) => item.label),
      [words.created, 'Vào bãi tại F5-31-2-3', words.removeTRUCK, words.gateOut],
    )
    assert.equal(milestones[3].time, '2026-12-03T03:00:00Z')
    assert.ok(!milestones.some((item) => item.key === 'gate-out'))
  })

  test('chỉ xét REMOVE cuối: dời do sửa tồn bãi rồi rời qua cổng bằng lệnh vẫn có "Ra cổng"', () => {
    const milestones = timelineOf(
      t,
      visit([
        PLACED,
        event(2, { kind: 'MOVE', cause: 'CORRECTION', src: slot('F5-31-2-3'), dst: slot('F6-12-3-1') }),
        event(3, { kind: 'REMOVE', cause: 'ORDER', src: slot('F6-12-3-1'), exit_via: 'TRUCK' }),
      ]),
    )
    assert.equal(milestones[2].label, 'Dời F5-31-2-3 → F6-12-3-1')
    assert.equal(milestones[2].source, causes.CORRECTION)
    assert.equal(milestones.at(-1)?.label, words.gateOut)
  })

  test('REMOVE lên tàu không qua cổng: không có "Ra cổng"; lượt còn trong bãi: không có "Ra cổng"', () => {
    const vessel = timelineOf(
      t,
      visit([PLACED, event(2, { kind: 'REMOVE', cause: 'ORDER', exit_via: 'VESSEL' })], { exit_via: 'VESSEL' }),
    )
    assert.deepEqual(vessel.map((item) => item.label).slice(2), [words.removeVESSEL])
    const inYard = timelineOf(t, visit([PLACED], { stage: 'IN_YARD', exit_via: null, slot: slot('F5-31-2-3') }))
    assert.deepEqual(inYard.map((item) => item.key), ['created', 'event-1'])
  })

  test('xe vào cổng (GATE_IN, story 5.4) rồi vào bãi: mốc "Vào cổng" không ô, rồi "Vào bãi tại …"', () => {
    const milestones = timelineOf(
      t,
      visit(
        [event(1, { kind: 'GATE_IN', cause: 'ORDER' }), event(2, { kind: 'PLACE', cause: 'ORDER', dst: slot('F5-41-1-1') })],
        { stage: 'IN_YARD', exit_via: null, slot: slot('F5-41-1-1') },
      ),
    )
    assert.deepEqual(
      milestones.map((item) => item.label),
      [words.created, 'Vào cổng', 'Vào bãi tại F5-41-1-1'],
    )
    assert.equal(words.gateIn, 'Vào cổng')
    assert.equal(milestones[1].source, causes.ORDER)
  })
})

describe('removedByCorrection', () => {
  const corrected = event(2, { kind: 'REMOVE', cause: 'CORRECTION', src: slot('F5-31-2-3'), exit_via: 'TRUCK' })
  const byOrder = event(2, { kind: 'REMOVE', cause: 'ORDER', src: slot('F5-31-2-3'), exit_via: 'TRUCK' })

  test('đã rời cảng và REMOVE cuối có nguồn CORRECTION', () => {
    assert.equal(removedByCorrection(visit([PLACED, corrected])), true)
  })

  test('REMOVE do lệnh, chưa có REMOVE, hay lượt chưa rời cảng: không', () => {
    assert.equal(removedByCorrection(visit([PLACED, byOrder])), false)
    assert.equal(removedByCorrection(visit([PLACED])), false)
    assert.equal(removedByCorrection(visit([PLACED, corrected], { stage: 'ON_TRUCK' })), false)
  })

  test('chỉ xét REMOVE cuối: dời do sửa tồn bãi rồi rời bằng lệnh thì không', () => {
    const moved = event(2, { kind: 'MOVE', cause: 'CORRECTION', src: slot('F5-31-2-3'), dst: slot('F6-12-3-1') })
    assert.equal(removedByCorrection(visit([PLACED, moved, event(3, { kind: 'REMOVE', cause: 'ORDER', exit_via: 'TRUCK' })])), false)
  })
})

describe('story 6.5 phần B: khối "Lệnh xếp tàu"', () => {
  test('lệnh xếp bị giữ: mã, trạng thái, bị giữ và các câu lý do', () => {
    const block = loadOrderBlock({
      load_order: {
        code: 'L-0931',
        status: 'PENDING_APPROVAL',
        status_label: 'Chờ duyệt',
        held: true,
        reasons: ['Container chưa vào bãi.', 'Chưa thông quan.'],
      },
    })
    assert.deepEqual(block, {
      code: 'L-0931',
      statusLabel: 'Chờ duyệt',
      held: true,
      reasons: ['Container chưa vào bãi.', 'Chưa thông quan.'],
    })
  })

  test('đã phát hành rồi tạm dừng vì container bị giữ: máy chủ trả held, khối có chip và câu', () => {
    const block = loadOrderBlock({
      load_order: {
        code: 'L-0931',
        status: 'SUSPENDED',
        status_label: 'Tạm dừng',
        held: true,
        reasons: ['Chưa đủ điều kiện qua khu vực giám sát.'],
      },
    })
    assert.equal(block?.held, true)
    assert.deepEqual(block?.reasons, ['Chưa đủ điều kiện qua khu vực giám sát.'])
  })

  test('đã phát hành, chưa tạm dừng: không bị giữ (không chip), không lý do', () => {
    const block = loadOrderBlock({
      load_order: { code: 'L-0931', status: 'RELEASED', status_label: 'Đã phát hành', held: false, reasons: [] },
    })
    assert.equal(block?.held, false)
    assert.deepEqual(block?.reasons, [])
  })

  test('null hay thiếu: không khối', () => {
    assert.equal(loadOrderBlock({ load_order: null }), null)
    assert.equal(loadOrderBlock({}), null)
  })
})
