import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { CabinActionOut, CabinOrderOut, CabinOrdersOut, OrderStatus } from '../../src/client/types.gen.ts'
import {
  actionErrorView,
  applyOutcome,
  currentOrder,
  cutoffChip,
  cutoffWarned,
  type CutoffChip,
  outcomeAnnouncement,
  previewLine,
  primaryButton,
  reshuffledLine,
  reshuffleLine,
  startsCooldown,
  statusLabel,
} from '../../src/features/cabin/cabin-orders.ts'

// Story 4.5 phần B: R1 · Cabin RTG, phần lệnh: nhãn và trạng thái nút chính, câu thông báo sau một thao
// tác, dữ liệu ngay sau kết quả, nội dung dòng xem trước, chip cut-off, ánh xạ lỗi.

const LABELS = { IN_PROGRESS: 'Đang làm', SUSPENDED: 'Tạm dừng' }
const STATUS_LABELS: Record<OrderStatus, string> = {
  PLANNING: 'Đang lập',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
  DONE: 'Hoàn thành',
  CANCELLED: 'Đã hủy',
}

function order(id: number, status: OrderStatus = 'RELEASED', extra: Partial<CabinOrderOut> = {}): CabinOrderOut {
  return {
    id,
    code: `L-${String(id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: { id: id + 100, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    source: { code: 'F5-31-2-3', block_code: 'F5', bay: 31, row: 2, tier: 3 },
    target: { code: 'F5-31-2-1', block_code: 'F5', bay: 31, row: 2, tier: 1 },
    target_source: 'MANUAL',
    target_version: 1,
    rtg_id: 7,
    priority_reason: 'Theo thời điểm tạo',
    issue: null,
    cut_off: null,
    sts: null,
    started_by_me: false,
    version: 3,
    target_change: null,
    reshuffle: null,
    reshuffled: null,
    ...extra,
  }
}

function orders(current: CabinOrderOut | null, next: CabinOrderOut[] = [], count?: number): CabinOrdersOut {
  return { rtg_code: 'RTG-07', current, next, count: count ?? (current ? 1 + next.length : 0) }
}

function result(outcome: CabinActionOut['outcome'], of: CabinOrderOut, extra: Partial<CabinActionOut> = {}): CabinActionOut {
  return {
    outcome,
    order: {
      id: of.id,
      code: of.code,
      kind: of.kind,
      container: of.container,
      rtg_code: 'RTG-07',
      status: outcome === 'STARTED' ? 'IN_PROGRESS' : outcome === 'DONE' ? 'DONE' : 'SUSPENDED',
      target: of.target,
      target_source: of.target_source,
      version: of.version + 1,
      target_change: null,
    },
    reason: null,
    ...extra,
  }
}

describe('currentOrder: lệnh hiện tại của cabin', () => {
  test('chưa có dữ liệu, hoặc count 0: không có lệnh (màn hiện "chưa có lệnh")', () => {
    assert.equal(currentOrder(undefined), null)
    assert.equal(currentOrder(orders(null)), null)
    assert.equal(currentOrder({ current: order(1), count: 0 }), null)
  })

  test('có lệnh: đúng `current` máy chủ chọn', () => {
    const first = order(1)
    assert.equal(currentOrder(orders(first, [order(2)])), first)
  })
})

describe('primaryButton: nhãn và trạng thái nút chính', () => {
  const idle = { sending: null, cooling: false }

  test('Đã phát hành → "Bắt đầu", bấm được', () => {
    assert.deepEqual(primaryButton(order(1, 'RELEASED'), idle), {
      action: 'start',
      labelKey: 'cabin.action.start',
      pending: false,
      blocked: null,
    })
  })

  test('Đang làm → "Hoàn thành", bấm được', () => {
    assert.deepEqual(primaryButton(order(1, 'IN_PROGRESS'), idle), {
      action: 'complete',
      labelKey: 'cabin.action.complete',
      pending: false,
      blocked: null,
    })
  })

  test('Tạm dừng → "Bắt đầu" aria-disabled kèm lý do, kể cả trong lúc khóa 1 giây', () => {
    for (const cooling of [false, true]) {
      assert.deepEqual(primaryButton(order(1, 'SUSPENDED'), { sending: null, cooling }), {
        action: 'start',
        labelKey: 'cabin.action.start',
        pending: false,
        blocked: 'suspended',
      })
    }
  })

  test('đang gửi: chữ chờ của thao tác đang gửi, pending (dù trạng thái lệnh vừa đổi qua poll)', () => {
    assert.deepEqual(primaryButton(order(1, 'RELEASED'), { sending: 'start', cooling: false }), {
      action: 'start',
      labelKey: 'cabin.action.starting',
      pending: true,
      blocked: null,
    })
    assert.deepEqual(primaryButton(order(1, 'RELEASED'), { sending: 'complete', cooling: false }), {
      action: 'complete',
      labelKey: 'cabin.action.completing',
      pending: true,
      blocked: null,
    })
  })

  test('trong 1 giây sau khi đổi trạng thái: nút mới khóa (cooldown)', () => {
    assert.deepEqual(primaryButton(order(1, 'IN_PROGRESS'), { sending: null, cooling: true }), {
      action: 'complete',
      labelKey: 'cabin.action.complete',
      pending: false,
      blocked: 'cooldown',
    })
    assert.equal(primaryButton(order(2, 'RELEASED'), { sending: null, cooling: true })?.blocked, 'cooldown')
  })

  test('mất kết nối (story 4.6 phần A): "Bắt đầu"/"Hoàn thành" aria-disabled vì offline, ưu tiên trên khóa 1 giây', () => {
    for (const cooling of [false, true]) {
      assert.deepEqual(primaryButton(order(1, 'RELEASED'), { sending: null, cooling, offline: true }), {
        action: 'start',
        labelKey: 'cabin.action.start',
        pending: false,
        blocked: 'offline',
      })
      assert.equal(primaryButton(order(1, 'IN_PROGRESS'), { sending: null, cooling, offline: true })?.blocked, 'offline')
    }
    // Có mạng (offline false hoặc không truyền): như cũ.
    assert.equal(primaryButton(order(1, 'RELEASED'), { sending: null, cooling: false, offline: false })?.blocked, null)
    assert.equal(primaryButton(order(1, 'RELEASED'), { sending: null, cooling: true, offline: false })?.blocked, 'cooldown')
  })

  test('tạm dừng + mất kết nối: lý do tạm dừng được ưu tiên', () => {
    assert.equal(primaryButton(order(1, 'SUSPENDED'), { sending: null, cooling: false, offline: true })?.blocked, 'suspended')
    assert.equal(primaryButton(order(1, 'SUSPENDED'), { sending: null, cooling: true, offline: true })?.blocked, 'suspended')
  })

  test('đang gửi rồi mất kết nối: vẫn chữ chờ, pending (yêu cầu đang bay tự xong hoặc lỗi)', () => {
    assert.deepEqual(primaryButton(order(1, 'IN_PROGRESS'), { sending: 'complete', cooling: false, offline: true }), {
      action: 'complete',
      labelKey: 'cabin.action.completing',
      pending: true,
      blocked: null,
    })
  })

  test('ô đích đổi chưa "Đã xem" (story 4.8 phần C): "Hoàn thành" aria-disabled (target-changed); "Bắt đầu" không bị khóa', () => {
    const change = { from: 'F5-31-2-3', by: 'Misu', at: '2026-12-02T08:00:00Z' }
    assert.deepEqual(primaryButton(order(1, 'IN_PROGRESS', { target_change: change }), idle), {
      action: 'complete',
      labelKey: 'cabin.action.complete',
      pending: false,
      blocked: 'target-changed',
    })
    assert.equal(primaryButton(order(1, 'RELEASED', { target_change: change }), idle)?.blocked, null)
    assert.equal(primaryButton(order(1, 'RELEASED', { target_change: change }), { ...idle, cooling: true })?.blocked, 'cooldown')
    // Không còn `target_change`: bấm được.
    assert.equal(primaryButton(order(1, 'IN_PROGRESS', { target_change: null }), idle)?.blocked, null)
  })

  test('thứ tự khóa: suspended > offline > target-changed > cooldown', () => {
    const change = { from: 'F5-31-2-3', by: 'Misu', at: '2026-12-02T08:00:00Z' }
    const changed = order(1, 'IN_PROGRESS', { target_change: change })
    const blocked = (ui: { cooling: boolean; offline: boolean }) => primaryButton(changed, { sending: null, ...ui })?.blocked
    assert.equal(blocked({ cooling: true, offline: false }), 'target-changed')
    assert.equal(blocked({ cooling: false, offline: false }), 'target-changed')
    assert.equal(blocked({ cooling: true, offline: true }), 'offline')
    assert.equal(blocked({ cooling: false, offline: true }), 'offline')
    // Lệnh Tạm dừng có `target_change`: nút là "Bắt đầu", lý do tạm dừng thắng.
    assert.equal(
      primaryButton(order(1, 'SUSPENDED', { target_change: change }), { sending: null, cooling: true, offline: true })?.blocked,
      'suspended',
    )
    // Đang gửi: chữ chờ, không khóa thêm.
    assert.equal(primaryButton(changed, { sending: 'complete', cooling: false })?.pending, true)
    assert.equal(primaryButton(changed, { sending: 'complete', cooling: false })?.blocked, null)
  })

  test('không có lệnh, hoặc trạng thái khác: không có nút', () => {
    assert.equal(primaryButton(null, idle), null)
    assert.equal(primaryButton(null, { ...idle, offline: true }), null)
    for (const status of ['PLANNING', 'PENDING_APPROVAL', 'DONE', 'CANCELLED'] as const) {
      assert.equal(primaryButton(order(1, status), idle), null, status)
    }
  })

  test('khóa 1 giây chỉ sau STARTED và DONE; SUSPENDED thì nút đã aria-disabled vì tạm dừng', () => {
    assert.equal(startsCooldown({ outcome: 'STARTED' }), true)
    assert.equal(startsCooldown({ outcome: 'DONE' }), true)
    assert.equal(startsCooldown({ outcome: 'SUSPENDED' }), false)
  })
})

describe('outcomeAnnouncement: câu aria-live sau một thao tác', () => {
  const current = order(931)

  test('STARTED và DONE nêu mã lệnh', () => {
    assert.deepEqual(outcomeAnnouncement(result('STARTED', current)), {
      key: 'cabin.announce.started',
      values: { code: 'L-0931' },
    })
    assert.deepEqual(outcomeAnnouncement(result('DONE', current)), { key: 'cabin.announce.done', values: { code: 'L-0931' } })
  })

  test('SUSPENDED nêu mã lệnh và câu lý do của máy chủ', () => {
    const suspended = result('SUSPENDED', current, {
      reason: { code: 'BURIED', message: 'Container đang bị đè.' },
    })
    assert.deepEqual(outcomeAnnouncement(suspended), {
      key: 'cabin.announce.suspended',
      values: { code: 'L-0931', reason: 'Container đang bị đè.' },
    })
    assert.deepEqual(outcomeAnnouncement(result('SUSPENDED', current), 'Lý do khác'), {
      key: 'cabin.announce.suspended',
      values: { code: 'L-0931', reason: 'Lý do khác' },
    })
  })
})

describe('applyOutcome: dữ liệu ngay sau kết quả, trước lần đọc lại', () => {
  test('STARTED: lệnh hiện tại thành Đang làm, started_by_me, version theo order trả về; lệnh kế tiếp giữ nguyên', () => {
    const current = order(1)
    const next = [order(2), order(3)]
    const after = applyOutcome(orders(current, next), result('STARTED', current), LABELS)
    assert.equal(after.current?.status, 'IN_PROGRESS')
    assert.equal(after.current?.status_label, 'Đang làm')
    assert.equal(after.current?.started_by_me, true)
    assert.equal(after.current?.version, 4)
    assert.equal(after.current?.target_version, 1)
    assert.deepEqual(after.next, next)
    assert.equal(after.count, 3)
  })

  test('SUSPENDED: chip Tạm dừng, dòng sự cố là câu lý do cho tới khi máy chủ trả issue', () => {
    const current = order(1)
    const suspended = result('SUSPENDED', current, { reason: { code: 'BURIED', message: 'Container đang bị đè.' } })
    const after = applyOutcome(orders(current), suspended, LABELS)
    assert.equal(after.current?.status, 'SUSPENDED')
    assert.equal(after.current?.status_label, 'Tạm dừng')
    assert.equal(after.current?.issue, 'Container đang bị đè.')
    // Đã có issue của máy chủ thì giữ.
    const withIssue = applyOutcome(orders({ ...current, issue: 'Câu của máy chủ' }), suspended, LABELS)
    assert.equal(withIssue.current?.issue, 'Câu của máy chủ')
  })

  test('DONE: lệnh rời danh sách, lệnh kế tiếp đầu tiên lên đầu, count giảm 1', () => {
    const current = order(1, 'IN_PROGRESS')
    const after = applyOutcome(orders(current, [order(2), order(3), order(4)], 6), result('DONE', current), LABELS)
    assert.equal(after.current?.id, 2)
    assert.deepEqual(
      after.next.map((item) => item.id),
      [3, 4],
    )
    assert.equal(after.count, 5)
  })

  test('DONE lệnh cuối: không còn lệnh, count 0', () => {
    const current = order(1, 'IN_PROGRESS')
    const after = applyOutcome(orders(current), result('DONE', current), LABELS)
    assert.equal(after.current, null)
    assert.equal(after.count, 0)
    assert.equal(currentOrder(after), null)
  })

  test('lệnh của kết quả không còn là lệnh hiện tại (poll vừa đổi): giữ nguyên', () => {
    const data = orders(order(2), [order(3)])
    assert.equal(applyOutcome(data, result('DONE', order(1, 'IN_PROGRESS')), LABELS), data)
    assert.equal(applyOutcome(orders(null), result('STARTED', order(1)), LABELS).current, null)
  })
})

describe('previewLine: dòng xem trước của lệnh kế tiếp', () => {
  test('loại, mã, số container, ô đích; Đã phát hành thì không chip', () => {
    assert.deepEqual(previewLine(order(932), '—'), {
      kind: 'Dời container',
      code: 'L-0932',
      container: 'TCXU 075954 3',
      target: 'F5-31-2-1',
      chip: null,
    })
  })

  test('khác Đã phát hành thì chip trạng thái (Tạm dừng: paused)', () => {
    assert.deepEqual(previewLine(order(933, 'SUSPENDED'), '—').chip, { variant: 'paused', label: 'Tạm dừng' })
    assert.deepEqual(previewLine(order(934, 'IN_PROGRESS'), '—').chip, { variant: 'in-progress', label: 'Đang làm' })
  })

  test('chưa có ô đích: dấu gạch', () => {
    assert.equal(previewLine(order(935, 'RELEASED', { target: null }), '—').target, '—')
  })

  test('story 6.5 phần B: lệnh xếp tàu chưa có ô đích ghi "Làn xe · STS"; lệnh khác vẫn dấu gạch', () => {
    const load = order(936, 'RELEASED', { kind: 'LOAD', kind_label: 'Xếp tàu', target: null })
    assert.equal(previewLine(load, '—', { loadTarget: 'Làn xe · STS' }).target, 'Làn xe · STS')
    assert.equal(previewLine(load, '—').target, '—')
    const other = order(937, 'RELEASED', { target: null })
    assert.equal(previewLine(other, '—', { loadTarget: 'Làn xe · STS' }).target, '—')
  })

  test('story 4.7 phần B: có chữ chip-paused thì lệnh Tạm dừng mang chữ đó; trạng thái khác giữ nhãn máy chủ', () => {
    const paused = 'Tạm dừng · chờ Điều độ chọn ô mới'
    assert.deepEqual(previewLine(order(933, 'SUSPENDED'), '—', { pausedLabel: paused }).chip, { variant: 'paused', label: paused })
    assert.deepEqual(previewLine(order(934, 'IN_PROGRESS'), '—', { pausedLabel: paused }).chip, { variant: 'in-progress', label: 'Đang làm' })
    assert.equal(previewLine(order(935), '—', { pausedLabel: paused }).chip, null)
  })
})

describe('story 5.6 phần B: dòng chuỗi đảo', () => {
  const chain = { step: 1, total: 2, serves_code: 'L-0931' }

  test('reshuffleLine: lệnh đảo có `reshuffle` thì khóa kèm bước, tổng và mã lệnh được phục vụ', () => {
    assert.deepEqual(reshuffleLine(order(941, 'RELEASED', { kind: 'RESHUFFLE', reshuffle: chain })), {
      key: 'cabin.card.reshuffle',
      values: { step: 1, total: 2, code: 'L-0931' },
    })
    assert.deepEqual(reshuffleLine(order(942, 'RELEASED', { reshuffle: { ...chain, step: 2 } }))?.values, {
      step: 2,
      total: 2,
      code: 'L-0931',
    })
  })

  test('reshuffleLine: không có `reshuffle` (lệnh thường, lệnh được phục vụ) thì null', () => {
    assert.equal(reshuffleLine(order(1)), null)
    assert.equal(reshuffleLine(order(931, 'RELEASED', { reshuffled: { total: 2 } })), null)
  })

  test('reshuffledLine: chuỗi đã xong (`reshuffled`) thì khóa kèm tổng', () => {
    assert.deepEqual(reshuffledLine(order(931, 'RELEASED', { reshuffled: { total: 2 } })), {
      key: 'cabin.card.reshuffled',
      values: { total: 2 },
    })
    assert.deepEqual(reshuffledLine(order(931, 'IN_PROGRESS', { reshuffled: { total: 1 } }))?.values, { total: 1 })
  })

  test('reshuffledLine: không có `reshuffled` (lệnh thường, lệnh đảo) thì null', () => {
    assert.equal(reshuffledLine(order(1)), null)
    assert.equal(reshuffledLine(order(941, 'RELEASED', { reshuffle: chain })), null)
  })

  test('chuỗi i18n: "Đảo 1/2 cho L-0931", "Đã đảo 2/2 · container ở tier trên cùng"', () => {
    const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
      cabin: { card: Record<'reshuffle' | 'reshuffled', string> }
    }
    const fill = (template: string, values: Record<string, string | number>) =>
      template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name]))
    const line = reshuffleLine(order(941, 'RELEASED', { reshuffle: chain }))
    const done = reshuffledLine(order(931, 'RELEASED', { reshuffled: { total: 2 } }))
    assert.ok(line && done)
    assert.equal(fill(common.cabin.card.reshuffle, line.values), 'Đảo 1/2 cho L-0931')
    assert.equal(fill(common.cabin.card.reshuffled, done.values), 'Đã đảo 2/2 · container ở tier trên cùng')
  })

  test('previewLine: lệnh đảo có chữ chuỗi thì chữ đó thay nhãn loại; lệnh khác giữ nhãn loại', () => {
    const reshuffle = order(942, 'RELEASED', { kind: 'RESHUFFLE', kind_label: 'Đảo chuyển', reshuffle: { ...chain, step: 2 } })
    assert.equal(previewLine(reshuffle, '—', { chainLabel: 'Đảo 2/2 cho L-0931' }).kind, 'Đảo 2/2 cho L-0931')
    assert.equal(previewLine(reshuffle, '—').kind, 'Đảo chuyển')
    assert.equal(previewLine(reshuffle, '—', { chainLabel: null }).kind, 'Đảo chuyển')
    assert.equal(previewLine(order(932), '—', { chainLabel: 'Đảo 2/2 cho L-0931' }).kind, 'Dời container')
  })
})

describe('statusLabel: chữ chip trạng thái trên thẻ và dòng xem trước', () => {
  const paused = 'Tạm dừng · chờ Điều độ chọn ô mới'
  test('Tạm dừng: chữ chip-paused; thiếu chữ đó thì nhãn máy chủ', () => {
    assert.equal(statusLabel(order(1, 'SUSPENDED'), paused), paused)
    assert.equal(statusLabel(order(1, 'SUSPENDED')), 'Tạm dừng')
  })

  test('trạng thái khác: nhãn máy chủ', () => {
    assert.equal(statusLabel(order(1, 'RELEASED'), paused), 'Đã phát hành')
    assert.equal(statusLabel(order(1, 'IN_PROGRESS'), paused), 'Đang làm')
  })
})

describe('cutoffWarned: chip cut-off cảnh báo khi còn ≤ ngưỡng giờ', () => {
  const now = Date.parse('2026-11-30T03:00:00Z')

  test('còn đúng 6 giờ hoặc ít hơn, kể cả đã qua: cảnh báo; còn hơn 6 giờ: không', () => {
    assert.equal(cutoffWarned('2026-11-30T09:00:00Z', now, 6), true)
    assert.equal(cutoffWarned('2026-11-30T09:01:00Z', now, 6), false)
    assert.equal(cutoffWarned('2026-11-30T02:00:00Z', now, 6), true)
  })

  test('chưa có ngưỡng (meta chưa về): không cảnh báo', () => {
    assert.equal(cutoffWarned('2026-11-30T04:00:00Z', now, undefined), false)
  })
})

describe('cutoffChip: biến thể, icon và chữ của chip cut-off', () => {
  const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
    format: { cutoff: { passed: string } }
    cabin: { card: { cutoff: string } }
  }
  const TEMPLATES: Record<CutoffChip['label']['key'], string> = {
    'format.cutoff.passed': common.format.cutoff.passed,
    'cabin.card.cutoff': common.cabin.card.cutoff,
  }
  /** Chữ của chip như màn dịch (thay `{{tên}}` trong mẫu của file dịch). */
  const text = (chip: CutoffChip) =>
    TEMPLATES[chip.label.key].replace(/\{\{(\w+)\}\}/g, (_, key: string) => (chip.label.values as Record<string, string>)[key])
  const now = Date.parse('2026-11-30T03:00:00Z')
  // Định dạng giả: giờ là chuỗi cố định, còn lại tính theo giờ nguyên; hết hạn thì null (như formatRemaining).
  const format = {
    time: () => '14:00 30/11',
    remaining: (ms: number) => (ms > 0 ? `còn ${Math.ceil(ms / 3_600_000)} giờ` : null),
  }

  test('đã qua: chip cảnh báo, "Đã qua cut-off · …" không có chữ "Cut-off" ở đầu', () => {
    const chip = cutoffChip('2026-11-30T02:00:00Z', now, 6, format)
    assert.equal(chip.variant, 'warning')
    assert.equal(chip.icon, null)
    assert.deepEqual(chip.label, { key: 'format.cutoff.passed', values: { time: '14:00 30/11' } })
    assert.equal(text(chip), 'Đã qua cut-off · 14:00 30/11')
    // Chưa có ngưỡng vẫn cảnh báo khi đã qua.
    assert.equal(cutoffChip('2026-11-30T02:00:00Z', now, undefined, format).variant, 'warning')
  })

  test('còn ≤ ngưỡng: chip cảnh báo, "Cut-off còn … · …"', () => {
    const chip = cutoffChip('2026-11-30T07:00:00Z', now, 6, format)
    assert.equal(chip.variant, 'warning')
    assert.equal(chip.icon, null)
    assert.deepEqual(chip.label, { key: 'cabin.card.cutoff', values: { remaining: 'còn 4 giờ', time: '14:00 30/11' } })
    assert.equal(text(chip), 'Cut-off còn 4 giờ · 14:00 30/11')
  })

  test('còn hơn ngưỡng (hoặc chưa có ngưỡng): chip trung tính (source) kèm icon đồng hồ', () => {
    for (const hours of [6, undefined]) {
      const chip = cutoffChip('2026-12-01T09:00:00Z', now, hours, format)
      assert.equal(chip.variant, 'source', String(hours))
      assert.equal(chip.icon, 'clock', String(hours))
      assert.equal(text(chip), 'Cut-off còn 30 giờ · 14:00 30/11')
    }
  })
})

describe('actionErrorView: dòng lỗi cạnh nút', () => {
  test('TARGET_CHANGED: câu máy chủ + câu "đã tải lại", đọc lại lệnh, không "Thử lại"', () => {
    assert.deepEqual(
      actionErrorView({ code: 'TARGET_CHANGED', status: 409, message: 'Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.' }, false),
      {
        message: 'Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.',
        extraKey: 'cabin.action.targetChanged',
        reload: true,
        retry: false,
      },
    )
  })

  test('TARGET_NOT_ACKED (story 4.8 phần C): câu máy chủ, đọc lại lệnh, không câu thêm, không "Thử lại"', () => {
    const message = 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.'
    assert.deepEqual(actionErrorView({ code: 'TARGET_NOT_ACKED', status: 409, message }, false), {
      message,
      extraKey: null,
      reload: true,
      retry: false,
    })
  })

  test('ORDER_WAITING, INVALID_TRANSITION, 403: chỉ câu máy chủ', () => {
    for (const [code, status, message] of [
      ['ORDER_WAITING', 409, 'Chờ lệnh L-0930 hoàn thành trước.'],
      ['INVALID_TRANSITION', 409, 'Trạng thái hiện tại không cho phép thao tác này.'],
      ['FORBIDDEN', 403, 'Lệnh này không thuộc RTG của bạn trong ca hiện tại.'],
    ] as const) {
      assert.deepEqual(actionErrorView({ code, status, message }, false), { message, extraKey: null, reload: false, retry: false }, code)
    }
  })

  test('lỗi mạng, 5xx: câu lỗi kèm "Thử lại"', () => {
    assert.deepEqual(actionErrorView({ code: 'NETWORK_ERROR', status: null, message: 'Mất kết nối' }, true), {
      message: 'Mất kết nối',
      extraKey: null,
      reload: false,
      retry: true,
    })
    assert.equal(actionErrorView({ code: 'SERVER_ERROR', status: 503, message: 'Lỗi máy chủ' }, true)?.retry, true)
  })

  test('401: không hiện (luồng phiên đưa về đăng nhập)', () => {
    assert.equal(actionErrorView({ code: 'NOT_AUTHENTICATED', status: 401, message: 'Hết phiên' }, false), null)
  })
})
