import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  BAY_ORDER,
  bayCell,
  buildStacks,
  check,
  COLORS,
  countFor,
  FINAL,
  FLOW_BLOCK_SVH,
  FLOW_SECTION_SVH,
  flowF,
  flowScene,
  flowStepTop,
  focusSlot,
  formatCount,
  gateState,
  H,
  HC_COUNT,
  hcStates,
  IDS,
  isCandidate,
  laptopState,
  MIP_SLOT,
  slotCode,
  slotSource,
  stripCell,
  stripRingShown,
  sweepReducer,
  sweepStage,
  type CargoType,
} from '../../src/features/landing/flow-model.ts'
import { FLOW_SECTION_CLASS } from '../../src/features/landing/layout.ts'
import { sceneProgress, type SectionBox } from '../../src/features/landing/scroll.ts'

// Story 9.2: toán thuần cảnh 1–3 (src/features/landing/flow-model.ts), giá trị y như mockup
// `.working/scene0/index.html` (script dòng 1648–1809). Phần DOM (figure, aria-pressed, role=status,
// cuộn) nằm ở e2e/landing-stage.spec.ts và e2e/landing.spec.ts.

const landing = JSON.parse(readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8')) as {
  flow: { count: string; stepsLabel: string }
  scene1: { device: Record<string, unknown> & { status: Record<'ok' | 'err', string>; hint: Record<'ok' | 'err', string> } }
  scene2: { device: Record<string, unknown> & { status: Record<'ok' | 'seal' | 'after', string> } }
  scene3: {
    device: Record<string, unknown> & {
      constraints: string[]
      units: Record<string, string>
      source: Record<string, string>
      types: Record<CargoType, string>
      status: string
    }
  }
}

const STACKS = buildStacks()

describe('cảnh 3: dữ liệu và check(r, t) như mockup', () => {
  test('H, IDS, COLORS và 8 ràng buộc', () => {
    assert.deepEqual([...H], [4, 2, 3, 1, 2, 0])
    assert.equal(IDS.length, 12)
    assert.equal(IDS[0], '0721')
    assert.equal(COLORS.length, 12)
    assert.equal(HC_COUNT, 8)
    assert.deepEqual(landing.scene3.device.constraints, [
      'Một ô, một container',
      'Không lơ lửng',
      'Không vượt 4 tier',
      'Đúng loại khu',
      'Reefer: khu có ổ cắm',
      'DG: chỉ ở khu DG',
      'DG khác lớp không chồng, không kề',
      'VGM không vượt 30.480 kg',
    ])
  })

  test('hàng khô: ô F5-31-2-3 qua đủ, ràng buộc 5–7 không áp dụng', () => {
    assert.deepEqual(check(2, 3, 'gp'), {
      res: ['pass', 'pass', 'pass', 'pass', 'na', 'na', 'na', 'pass'],
      occupied: false,
      ok: true,
    })
  })

  test('ô đã có container trượt ràng buộc 1, ô lơ lửng trượt ràng buộc 2', () => {
    const occupied = check(1, 2, 'gp')
    assert.equal(occupied.occupied, true)
    assert.equal(occupied.res[0], 'fail')
    assert.equal(occupied.ok, false)
    const floating = check(6, 3, 'gp')
    assert.equal(floating.occupied, false)
    assert.equal(floating.res[1], 'fail')
    assert.equal(floating.ok, false)
    // Row 6 trống: tier 1 đặt được.
    assert.equal(check(6, 1, 'gp').ok, true)
  })

  test('reefer: trượt 4 và 5, 6–7 không áp dụng', () => {
    assert.deepEqual(check(2, 3, 'rf').res, ['pass', 'pass', 'pass', 'fail', 'fail', 'na', 'na', 'pass'])
    assert.equal(check(2, 3, 'rf').ok, false)
  })

  test('DG lớp 3: trượt 4 và 6, 5 và 7 không áp dụng', () => {
    assert.deepEqual(check(2, 3, 'dg').res, ['pass', 'pass', 'pass', 'fail', 'na', 'fail', 'na', 'pass'])
    assert.equal(check(2, 3, 'dg').ok, false)
  })
})

describe('cảnh 3: block F5 (seed 7) và bộ đếm', () => {
  test('450 chồng (75 bay × 6 row), bay 31 theo H, chồng đầu như mockup', () => {
    assert.equal(STACKS.length, 450)
    assert.deepEqual(
      STACKS.filter((stack) => stack.b === 31).map((stack) => stack.h),
      [...H],
    )
    assert.ok(STACKS.filter((stack) => stack.b === 31).every((stack) => !stack.reserved))
    assert.deepEqual(STACKS.slice(0, 2), [
      { b: 1, r: 1, h: 4, reserved: false, color: '#3d6248' },
      { b: 1, r: 2, h: 2, reserved: false, color: '#9a5530' },
    ])
    assert.equal(STACKS.filter((stack) => stack.reserved).length, 32)
    assert.equal(STACKS.filter((stack) => stack.h === 4).length, 77)
    // Lần sinh thứ hai giống hệt (seed cố định).
    assert.deepEqual(buildStacks(), STACKS)
  })

  test('đếm mọi lượt: 1.800 → 691 → 341 → … → 1 ô MIP chọn (hàng khô)', () => {
    const counts = Array.from({ length: FINAL + 1 }, (_, stage) => countFor(stage, 'gp', STACKS))
    assert.deepEqual(counts, [
      { n: 1800, unit: 'block' },
      { n: 691, unit: 'free' },
      { n: 341, unit: 'tops' },
      { n: 341, unit: 'tops' },
      { n: 341, unit: 'pass' },
      { n: 341, unit: 'pass' },
      { n: 341, unit: 'pass' },
      { n: 341, unit: 'pass' },
      { n: 341, unit: 'pass' },
      { n: 1, unit: 'mip' },
    ])
    assert.equal(formatCount(1800), '1.800')
    assert.equal(formatCount(1), '1')
  })

  test('reefer, DG: từ lượt 4 không ô nào đúng loại khu, lượt cuối 0 kèm lý do', () => {
    for (const type of ['rf', 'dg'] as const) {
      assert.deepEqual(countFor(3, type, STACKS), { n: 341, unit: 'tops' })
      for (let stage = 4; stage < FINAL; stage++) assert.deepEqual(countFor(stage, type, STACKS), { n: 0, unit: 'zone' })
      assert.deepEqual(countFor(FINAL, type, STACKS), { n: 0, unit: type })
    }
    assert.equal(landing.scene3.device.units.rf, 'ô ở F5 · reefer chỉ ở H11–H12')
    assert.equal(landing.scene3.device.units.dg, 'ô ở F5 · DG chỉ ở khu DG')
    assert.equal(landing.scene3.device.units.mip, 'ô MIP chọn')
  })

  test('dải: lượt 0 tô màu/ô trống; sau đó ô loại gạch chéo, ứng viên viền xanh; lượt cuối chỉ F5-31-2 sáng', () => {
    const focus = STACKS.find((stack) => stack.b === 31 && stack.r === 2)!
    const other = STACKS.find((stack) => isCandidate(stack) && stack.b !== 31)!
    const full = STACKS.find((stack) => stack.h === 4)!
    const reserved = STACKS.find((stack) => stack.reserved)!
    const empty = STACKS.find((stack) => stack.h === 0)!
    assert.deepEqual(stripCell(full, 0, 'gp'), { fill: 'paint', dim: false })
    assert.deepEqual(stripCell(empty, 0, 'gp'), { fill: 'empty', dim: false })
    assert.deepEqual(stripCell(reserved, 1, 'gp'), { fill: reserved.h >= 4 ? 'paint' : 'hatch', dim: false })
    assert.deepEqual(stripCell(full, 1, 'gp'), { fill: 'paint', dim: false })
    assert.deepEqual(stripCell(other, 1, 'gp'), { fill: 'ok', dim: false })
    assert.deepEqual(stripCell(other, 4, 'rf'), { fill: 'hatch', dim: false })
    assert.deepEqual(stripCell(other, FINAL, 'gp'), { fill: 'ok', dim: true })
    assert.deepEqual(stripCell(focus, FINAL, 'gp'), { fill: 'ok', dim: false })
    assert.equal(stripRingShown(FINAL, 'gp'), true)
    assert.equal(stripRingShown(FINAL, 'rf'), false)
    assert.equal(stripRingShown(8, 'gp'), false)
  })
})

describe('cảnh 3: mặt cắt bay 31 và 8 ràng buộc', () => {
  test('24 ô theo thứ tự tier 4 → 1, row 1 → 6', () => {
    assert.equal(BAY_ORDER.length, 24)
    assert.deepEqual(BAY_ORDER[0], { r: 1, t: 4 })
    assert.deepEqual(BAY_ORDER[23], { r: 6, t: 1 })
  })

  test('ô đã có container: số và màu như mockup; lượt 0 ô trống; lơ lửng loại từ lượt 2; khu sai loại từ lượt 4', () => {
    assert.deepEqual(bayCell(1, 1, 0, 'gp', MIP_SLOT), { kind: 'full', color: COLORS[4], label: IDS[6], selected: false })
    assert.deepEqual(bayCell(6, 1, 0, 'gp', MIP_SLOT), { kind: 'empty', selected: false })
    assert.equal(bayCell(6, 3, 1, 'gp', MIP_SLOT).kind, 'ok')
    assert.equal(bayCell(6, 3, 2, 'gp', MIP_SLOT).kind, 'no')
    assert.equal(bayCell(6, 1, 3, 'rf', MIP_SLOT).kind, 'ok')
    assert.equal(bayCell(6, 1, 4, 'rf', MIP_SLOT).kind, 'no')
    assert.deepEqual(bayCell(2, 3, 8, 'gp', MIP_SLOT), { kind: 'ok', label: '+', selected: false })
    assert.deepEqual(bayCell(2, 3, FINAL, 'gp', MIP_SLOT), { kind: 'ok', label: 'MIP', selected: true })
    assert.equal(bayCell(6, 1, FINAL, 'gp', { r: 6, t: 1 }).selected, true)
  })

  test('danh sách 8 ràng buộc là thanh tiến độ: đã kiểm, đang kiểm, chờ', () => {
    assert.deepEqual(hcStates(0, 'gp', MIP_SLOT), Array(8).fill('wait'))
    assert.deepEqual(hcStates(1, 'gp', MIP_SLOT), ['now', ...Array(7).fill('wait')])
    assert.deepEqual(hcStates(5, 'rf', MIP_SLOT), ['pass', 'pass', 'pass', 'fail', 'now', 'wait', 'wait', 'wait'])
    assert.deepEqual(hcStates(8, 'gp', MIP_SLOT), ['pass', 'pass', 'pass', 'pass', 'na', 'na', 'na', 'now'])
    assert.deepEqual(hcStates(FINAL, 'dg', MIP_SLOT), check(2, 3, 'dg').res)
  })

  test('ô đang xem, mã ô và nguồn/lý do', () => {
    assert.deepEqual(focusSlot(5, { r: 6, t: 1 }), MIP_SLOT)
    assert.deepEqual(focusSlot(FINAL, { r: 6, t: 1 }), { r: 6, t: 1 })
    assert.equal(slotCode(MIP_SLOT), 'F5-31-2-3')
    assert.equal(slotSource(0, 'gp', MIP_SLOT), 'unscanned')
    assert.equal(slotSource(3, 'gp', MIP_SLOT), 'checking')
    assert.equal(slotSource(FINAL, 'gp', MIP_SLOT), 'mip')
    assert.equal(slotSource(FINAL, 'gp', { r: 6, t: 1 }), 'manual')
    assert.equal(slotSource(FINAL, 'gp', { r: 1, t: 1 }), 'occupied')
    assert.equal(slotSource(FINAL, 'rf', MIP_SLOT), 'blocked')
    assert.equal(landing.scene3.device.source.checking, 'đang kiểm ràng buộc {{n}}/8')
  })
})

describe('cảnh 3: lượt quét theo cuộn, bấm ô, quét lại', () => {
  test('stage = clamp(floor((min(.999, F)·3 − 2)·11), 0, 9)', () => {
    assert.equal(sweepStage(0), 0)
    assert.equal(sweepStage(0.5), 0)
    assert.equal(sweepStage(2 / 3), 0)
    assert.equal(sweepStage(2 / 3 + 0.5 / 33), 0)
    assert.equal(sweepStage(2 / 3 + 1.01 / 33), 1)
    assert.equal(sweepStage(2 / 3 + 5.5 / 33), 5)
    assert.equal(sweepStage(2 / 3 + 9.01 / 33), 9)
    assert.equal(sweepStage(0.98), 9)
    assert.equal(sweepStage(1), 9)
    // Như __sweepScroll: tăng dần, đủ 10 lượt 0..9.
    const seen = new Set<number>()
    let last = 0
    for (let F = 0; F <= 1; F += 0.001) {
      const stage = sweepStage(F)
      assert.ok(stage >= last)
      last = stage
      seen.add(stage)
    }
    assert.deepEqual([...seen], [0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
  })

  test('cảnh theo phần ba của F như show(floor(f·3))', () => {
    assert.equal(flowScene(0), 1)
    assert.equal(flowScene(0.33), 1)
    assert.equal(flowScene(0.34), 2)
    assert.equal(flowScene(0.7), 3)
    assert.equal(flowScene(1), 3)
  })

  test('setStage: đặt lượt khác thì về lượt đó, chưa cuối bỏ ô đã bấm; bấm ô nhảy lượt cuối; quét lại về 0', () => {
    let state = { stage: 0, pick: null as { r: number; t: number } | null }
    state = sweepReducer(state, { type: 'set', stage: 3 })
    assert.deepEqual(state, { stage: 3, pick: null })
    state = sweepReducer(state, { type: 'pick', slot: { r: 6, t: 1 } })
    assert.deepEqual(state, { stage: FINAL, pick: { r: 6, t: 1 } })
    // Cuộn tiếp trong lượt 3 (khác lượt hiện tại 9): về lượt 3, bỏ ô đã bấm.
    assert.deepEqual(sweepReducer(state, { type: 'set', stage: 3 }), { stage: 3, pick: null })
    // Đang ở lượt cuối theo cuộn: giữ ô đã bấm.
    assert.equal(sweepReducer(state, { type: 'set', stage: FINAL }), state)
    assert.deepEqual(sweepReducer(state, { type: 'restart' }), { stage: 0, pick: null })
    assert.deepEqual(sweepReducer(state, { type: 'set', stage: 42 }), state)
  })

  test('nút bước cuộn tới giữa phần ba tương ứng (goStep)', () => {
    assert.equal(flowStepTop(1000, 3000, 900, 0), 1000 + 2100 / 6)
    assert.equal(flowStepTop(1000, 3000, 900, 1), 1000 + 2100 / 2)
    assert.equal(flowStepTop(1000, 3000, 900, 2), 1000 + (2100 * 5) / 6)
    assert.equal(flowF(flowStepTop(1000, 3000, 900, 1), 1000, 3000, 900), 0.5)
  })
})

describe('khối cảnh 1–3: chiều cao section và F', () => {
  test('126.67/76.66/126.67svh, tổng 330svh; mép section ở 50 + 76,67k svh', () => {
    assert.deepEqual([...FLOW_SECTION_SVH], [126.67, 76.66, 126.67])
    assert.ok(Math.abs(FLOW_SECTION_SVH.reduce((sum, h) => sum + h, 0) - FLOW_BLOCK_SVH) < 1e-9)
    let edge = 0
    for (let k = 1; k <= 2; k++) {
      edge += FLOW_SECTION_SVH[k - 1]
      assert.ok(Math.abs(edge - (50 + (230 / 3) * k)) < 0.01, `mép ${k}: ${edge}`)
    }
    assert.deepEqual(
      FLOW_SECTION_CLASS.map((name) => Number(/^h-\[([\d.]+)svh\]$/.exec(name)?.[1])),
      [...FLOW_SECTION_SVH],
    )
  })

  test('cảnh theo mốc giữa khung nhìn (scroll.ts, cho inert) trùng phần ba của F khi không có nav', () => {
    const H_ = 900
    const svh = H_ / 100
    const top = 5000
    const boxes: SectionBox[] = []
    let y = top
    for (const h of FLOW_SECTION_SVH) {
      boxes.push({ top: y, height: h * svh })
      y += h * svh
    }
    const blockH = FLOW_BLOCK_SVH * svh
    for (let scrollY = top; scrollY < top + blockH - H_; scrollY += 3) {
      const byProbe = sceneProgress(scrollY, H_, boxes).active + 1
      const byF = flowScene(flowF(scrollY, top, blockH, H_))
      const nearEdge = [1, 2].some((k) => Math.abs(scrollY - top - (230 / 3) * k * svh) <= 2)
      if (!nearEdge) assert.equal(byProbe, byF, `scrollY ${scrollY}`)
    }
  })

  test('có nav dính: hai cách chọn cảnh lệch nhau không quá cao nav', () => {
    const H_ = 900
    const nav = 96
    const svh = H_ / 100
    const top = 5000
    const boxes: SectionBox[] = []
    let y = top
    for (const h of FLOW_SECTION_SVH) {
      boxes.push({ top: y, height: h * svh })
      y += h * svh
    }
    const blockH = FLOW_BLOCK_SVH * svh
    for (let scrollY = top - nav; scrollY < top + blockH - H_; scrollY += 5) {
      const byProbe = sceneProgress(scrollY, H_, boxes).active + 1
      const byF = flowScene(flowF(scrollY, top - nav, blockH, H_ - nav))
      if (byProbe === byF) continue
      const edge = Math.min(...[1, 2].map((k) => Math.abs(scrollY - top - (230 / 3) * k * svh)))
      assert.ok(edge <= nav, `scrollY ${scrollY}: lệch ${edge}px`)
    }
  })
})

describe('cảnh 1–2: trạng thái theo tình huống', () => {
  test('cổng khách hàng: nhập đúng / sai chữ số kiểm tra', () => {
    assert.deepEqual(laptopState('ok'), { container: 'TCXU 075954 3', err: false })
    assert.deepEqual(laptopState('err'), { container: 'TCXU 075954 8', err: true })
    assert.equal(landing.scene1.device.hint.err, 'Sai chữ số kiểm tra. Kiểm tra lại 4 chữ cái và 7 chữ số.')
    assert.equal(
      landing.scene1.device.status.err.replace('{{container}}', laptopState('err').container),
      'Sai chữ số kiểm tra: TCXU 075954 8, chưa gửi được',
    )
  })

  test('số container minh họa theo ISO 6346: "Nhập đúng" đúng chữ số kiểm tra, "Sai" thì không', () => {
    // Giá trị chữ A=10…Z=38, bỏ bội số của 11; trọng số 2^i; tổng % 11 % 10.
    const letterValues = new Map<string, number>()
    let value = 10
    for (const letter of 'ABCDEFGHIJKLMNOPQRSTUVWXYZ') {
      if (value % 11 === 0) value++
      letterValues.set(letter, value++)
    }
    const checkDigit = (code: string) =>
      ([...code].reduce((sum, char, i) => sum + (letterValues.get(char) ?? Number(char)) * 2 ** i, 0) % 11) % 10
    assert.equal(checkDigit('TCXU075954'), 3)
    const digitOf = (container: string) => Number(container.replace(/\s/g, '').slice(-1))
    assert.equal(digitOf(laptopState('ok').container), checkDigit('TCXU075954'))
    assert.notEqual(digitOf(laptopState('err').container), checkDigit('TCXU075954'))
  })

  test('GATE: hồ sơ khớp / sai seal / sau gate-in', () => {
    assert.deepEqual(gateState('ok'), { after: false, sealMismatch: false })
    assert.deepEqual(gateState('seal'), { after: false, sealMismatch: true })
    assert.deepEqual(gateState('after'), { after: true, sealMismatch: false })
    assert.ok(landing.scene2.device.status.after.startsWith('Sau gate-in: báo tài xế vào F5 – bay 31'))
  })
})

describe('chữ thiết bị cảnh 1–3', () => {
  test('không ký tự ✓ ✕ › hay chấm màu: trạng thái dùng icon lucide', () => {
    const text = JSON.stringify([landing.flow, landing.scene1.device, landing.scene2.device, landing.scene3.device])
    assert.ok(!/[✓✕✗›●•]/.test(text))
  })

  test('status cảnh 3 theo mẫu "Hàng khô 20\': 1 ô MIP chọn, F5-31-2-3"', () => {
    const device = landing.scene3.device
    const status = device.status
      .replace('{{type}}', device.types.gp)
      .replace('{{n}}', formatCount(countFor(FINAL, 'gp', STACKS).n))
      .replace('{{unit}}', device.units.mip)
      .replace('{{slot}}', slotCode(MIP_SLOT))
      .replace('{{source}}', device.source.mip)
    assert.ok(status.startsWith("Hàng khô 20': 1 ô MIP chọn, F5-31-2-3"), status)
  })

  test('dòng đếm "Bước {{n}} / 3" ở flow', () => {
    assert.equal(landing.flow.count, 'Bước {{n}} / 3')
  })
})
