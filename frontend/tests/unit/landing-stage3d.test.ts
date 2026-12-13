import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  band,
  BLOCK_NAMES,
  cameraPose,
  clipInset,
  hudAlpha,
  K,
  LIFT_TO,
  lockA,
  lockB,
  lockChipState,
  mobileCardNow,
  mobileCardTop,
  scene0Q,
  smoothFactor,
  spreaderState,
  TRUCK_DECK,
  type StageView,
} from '../../src/features/landing/stage3d/timeline.ts'
import { HA_SECTION_CLASS } from '../../src/features/landing/layout.ts'
import { FINAL_FRAME_SCENES } from '../../src/features/landing/scenes.ts'
import { sceneProgress, type SectionBox } from '../../src/features/landing/scroll.ts'
import {
  cabinStates,
  cabinStep,
  desat5,
  desat7,
  drawAt,
  HA_BLOCK_SVH,
  HA_SECTION_SVH,
  haCameraPose,
  haCard,
  haFog,
  haQ,
  haScene,
  haSubQ,
  holdAlpha,
  holdState,
  K4,
  K5,
  K6,
  K7,
  LOG4_AT,
  LOG5_AT,
  LOG6_AT,
  logLines,
  nodeShown,
  planApproved,
  routeStates,
  routeStep,
  slotAlpha,
  slotMeta,
  TRACE7_AT,
  traceLines,
  VOYAGE_PICK,
  VOYAGE_TOTAL,
  voyageCount,
  voyageRevealed,
} from '../../src/features/landing/stage3d/timeline-ha.ts'

// Story 9.3: dòng thời gian cảnh 0 (src/features/landing/stage3d/timeline.ts), giá trị y như mockup
// `.working/scene0/index.html`. Phần three (world.ts, port-stage.ts) và component cần WebGL/DOM:
// kiểm trong e2e/landing-stage.spec.ts (chưa chạy).

const near = (actual: number, expected: number, message?: string) =>
  assert.ok(Math.abs(actual - expected) < 1e-6, `${message ?? ''} ${actual} ≠ ${expected}`)

const landing = JSON.parse(readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8')) as {
  scene0: { hud: Record<string, string> }
}

type LogRow = { time: string; text: string }
const landingHa = JSON.parse(readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8')) as {
  scene4: { log: LogRow[]; cabin: { states: string[] } }
  scene5: { log: LogRow[]; cond: { badge: Record<string, string> } }
  scene6: { log: LogRow[]; route: string[]; plan: Record<string, string> }
  scene7: { log: LogRow[]; hud: { nodes: string[] } }
}

/** Máy tính 1440×900, nav 96px: canvas cao 804px, khung ảo cao 900px. */
const DESKTOP: StageView = { w: 1440, h: 900, mobile: false, navOffset: 96 }
/** Điện thoại 390×844, nav 64px. */
const PHONE: StageView = { w: 390, h: 844, mobile: true, navOffset: 64 }

describe('scene0Q', () => {
  test('phần đã cuộn trên phần cuộn được, kẹp [0, 1]', () => {
    assert.equal(scene0Q(0, 0, 5000, 900), 0)
    assert.equal(scene0Q(2050, 0, 5000, 900), 0.5)
    assert.equal(scene0Q(4100, 0, 5000, 900), 1)
    assert.equal(scene0Q(-300, 0, 5000, 900), 0)
    assert.equal(scene0Q(9000, 0, 5000, 900), 1)
    assert.equal(scene0Q(1150, 100, 2200, 100), 0.5)
  })

  test('section ngắn hơn khung nhìn: mẫu số 1, không chia cho số âm', () => {
    assert.equal(scene0Q(50, 100, 500, 900), 0)
    assert.equal(scene0Q(100, 100, 500, 900), 0)
    assert.equal(scene0Q(101, 100, 500, 900), 1)
    assert.equal(scene0Q(100, 100, 900, 900), 0)
  })
})

describe('khung render (clip-path)', () => {
  test('máy tính, q = 0 và q = .1: nửa phải, trên 112px trừ nav, dưới 72px, bo 32px', () => {
    for (const q of [0, 0.05, 0.1]) {
      assert.deepEqual(clipInset(q, DESKTOP), { top: 16, right: 48, bottom: 72, left: 720, radius: 32 }, `q ${q}`)
    }
  })

  test('máy tính, giữa .1 và .28: nở được nửa đường; cạnh trên đã khuất sau nav', () => {
    const clip = clipInset(0.19, DESKTOP)
    near(clip.top, 0)
    near(clip.right, 24)
    near(clip.bottom, 36)
    near(clip.left, 360)
    near(clip.radius, 16)
  })

  test('q ≥ .28: tràn màn, không bo', () => {
    for (const q of [0.28, 0.5, 1]) {
      assert.deepEqual(clipInset(q, DESKTOP), { top: 0, right: 0, bottom: 0, left: 0, radius: 0 }, `q ${q}`)
      assert.deepEqual(clipInset(q, PHONE, 0), { top: 0, right: 0, bottom: 0, left: 0, radius: 0 }, `q ${q}`)
    }
  })

  test('lề phải theo bề rộng: min(48, max(16, 4%))', () => {
    assert.equal(clipInset(0, { ...DESKTOP, w: 1000 }).right, 40)
    assert.equal(clipInset(0, { ...DESKTOP, w: 300 }).right, 16)
    assert.equal(clipInset(0, { ...DESKTOP, w: 1920 }).right, 48)
  })

  test('không có nav thì cạnh trên đúng 112px như mockup', () => {
    assert.equal(clipInset(0, { ...DESKTOP, navOffset: 0 }).top, 112)
  })

  test('điện thoại: thẻ bắt đầu dưới hàng nút hero, trôi lên theo cuộn rồi nở tràn', () => {
    assert.equal(mobileCardTop(null, 844), 422)
    assert.equal(mobileCardTop(400, 844), 420)
    near(mobileCardTop(700, 844), 844 * 0.72)
    assert.equal(mobileCardNow(512, 0, 0), 512)
    assert.equal(mobileCardNow(512, 100, 0), 412)
    assert.equal(mobileCardNow(512, 900, 0), 0)
    assert.equal(mobileCardNow(512, -50, 0), 512)
    near(mobileCardNow(512, 0, 0.19), 256)
    assert.equal(mobileCardNow(512, 0, 0.28), 0)

    assert.deepEqual(clipInset(0, PHONE, 512), { top: 448, right: 16, bottom: 92, left: 16, radius: 32 })
    const half = clipInset(0.19, PHONE, mobileCardNow(512, 0, 0.19))
    near(half.top, 192)
    near(half.left, 8)
    near(half.bottom, 46)
  })
})

describe('khung chụp: hạ, khóa, nhấc', () => {
  test('q = 0: lơ lửng 1,7 m trên container đặt trên rơ-moóc, chưa khóa góc nào', () => {
    const s = spreaderState(0)
    assert.equal(s.hover, 1.7)
    assert.equal(s.lift, 0)
    assert.equal(s.boxY, TRUCK_DECK)
    assert.equal(s.locked, 0)
    assert.equal(s.landed, false)
    assert.equal(lockChipState(s.locked, s.landed), 'open')
  })

  test('hạ trong .03–.08: tới .08 thì chạm nóc, đèn vàng, chip "đang khóa 0/4"', () => {
    assert.ok(spreaderState(0.05).hover > 0.02)
    const s = spreaderState(0.08)
    assert.equal(s.hover, 0)
    assert.equal(s.landed, true)
    assert.equal(s.locked, 0)
    assert.equal(lockChipState(s.locked, s.landed), 'locking')
  })

  test('mốc khóa từng góc: lockA = .09 + .016k, lockB = .101 + .016k', () => {
    near(lockA(0), 0.09)
    near(lockB(0), 0.101)
    near(lockA(3), 0.138)
    near(lockB(3), 0.149)
  })

  test('khóa đếm 0 → 4 đúng mốc', () => {
    assert.equal(spreaderState(0.0899).locked, 0)
    for (let k = 0; k < 4; k++) {
      assert.equal(spreaderState(lockB(k) - 0.002).locked, k, `trước lockB(${k})`)
      assert.equal(spreaderState(lockB(k) + 1e-6).locked, k + 1, `sau lockB(${k})`)
      assert.equal(spreaderState(lockB(k) + 1e-6).lockedEach[k], true)
    }
    const done = spreaderState(0.15)
    assert.equal(done.locked, 4)
    assert.deepEqual(done.lockedEach, [true, true, true, true])
    assert.equal(lockChipState(done.locked, done.landed), 'locked')
  })

  test('góc đang xoay: cờ khóa quay dần (ease)', () => {
    const mid = (lockA(0) + lockB(0)) / 2
    near(spreaderState(mid).flags[0], 0.5)
    assert.equal(spreaderState(mid).flags[1], 0)
  })

  test('nhấc trong .26–.44 (easeIO) lên 11,8 m', () => {
    assert.equal(spreaderState(0.26).lift, 0)
    assert.equal(spreaderState(0.26).boxY, TRUCK_DECK)
    near(spreaderState(0.35).lift, 0.5)
    assert.equal(spreaderState(0.44).lift, 1)
    near(spreaderState(0.44).boxY, LIFT_TO)
    near(spreaderState(1).boxY, LIFT_TO)
  })
})

describe('camera', () => {
  test('keyframe K như mockup', () => {
    assert.deepEqual(
      K.map((key) => [key.q, key.d, key.az, key.el, key.ox, key.tgt]),
      [
        [0, 17, -80, 30, 0.235, 'spreader'],
        [0.2, 18.5, -74, 32, 0.235, 'spreader'],
        [0.42, 46, -52, 22, 0.14, 'box'],
        [0.62, 180, -22, 30, 0.08, 'rtg'],
        [1, 2250, 4, 60, 0.2, 'port'],
      ],
    )
  })

  test('q = 0: cận khung chụp; q = 1: toàn cảng nhìn từ trên', () => {
    const start = cameraPose(0, DESKTOP)
    near(start.d, 17)
    assert.deepEqual([start.az, start.el, start.ox, start.oy, start.from, start.t], [-80, 30, 0.235, 0, 'spreader', 0])
    const end = cameraPose(1, DESKTOP)
    near(end.d, 2250)
    near(end.az, 4)
    near(end.el, 60)
    near(end.ox, 0.2)
    assert.deepEqual([end.from, end.to, end.t], ['rtg', 'port', 1])
  })

  test('chọn đoạn: đúng mốc .42 vẫn thuộc đoạn trước (t = 1)', () => {
    const pose = cameraPose(0.42, DESKTOP)
    assert.deepEqual([pose.from, pose.to, pose.t], ['spreader', 'box', 1])
    near(pose.d, 46)
    near(pose.az, -52)
  })

  test('khoảng cách nội suy theo log', () => {
    near(cameraPose(0.81, DESKTOP).d, Math.sqrt(180 * 2250))
  })

  test('điện thoại: xa gấp đôi, không lệch ngang, vật thể giữa thẻ render', () => {
    const pose = cameraPose(0, PHONE, 512)
    near(pose.d, 34)
    assert.equal(pose.ox, 0)
    near(pose.oy, (512 + 844 - 92) / 2 / 844 - 0.5)
    near(cameraPose(1, PHONE, 0).oy, -0.2)
    near(cameraPose(1, PHONE, 0).d, 4500)
  })
})

describe('HUD', () => {
  test('dải hiện: chip khóa .02–.3, thẻ mã .3–.58, nhãn block .8–.9, Cầu tàu/Cổng .86–.95', () => {
    near(hudAlpha(0, false).lock, 1 / 3)
    assert.equal(hudAlpha(0.1, false).lock, 1)
    assert.equal(hudAlpha(0.1, false).id, 0)
    assert.equal(hudAlpha(0.45, false).id, 1)
    assert.equal(hudAlpha(0.45, false).lock, 0)
    assert.equal(hudAlpha(0.7, false).id, 0)
    near(hudAlpha(0.85, false).blocks, 0.5)
    assert.equal(hudAlpha(0.85, false).zones, 0)
    assert.deepEqual(hudAlpha(1, false), { lock: 0, id: 0, blocks: 1, zones: 1 })
    near(band(0.315, 0.02, 0.3), 0.5)
  })

  test('điện thoại không có nhãn block', () => {
    for (const q of [0.8, 0.85, 0.9, 1]) assert.equal(hudAlpha(q, true).blocks, 0, `q ${q}`)
    assert.equal(hudAlpha(1, true).zones, 1)
  })

  test('nhãn 24 block sinh từ dữ liệu: F1–F12, H1–H12', () => {
    assert.equal(BLOCK_NAMES.length, 24)
    assert.deepEqual(BLOCK_NAMES.slice(0, 2), ['F1', 'F2'])
    assert.equal(BLOCK_NAMES[11], 'F12')
    assert.equal(BLOCK_NAMES[12], 'H1')
    assert.equal(BLOCK_NAMES[23], 'H12')
  })

  test('chữ HUD qua i18n (bộ v1), kèm đoạn chữ tương đương cho trình đọc màn hình', () => {
    const { srSummary, ...hud } = landing.scene0.hud
    for (const idea of ['TCXU 075954 3', 'bốn góc', 'F5-31-2-3', 'MIP', '24 block', 'cầu tàu', 'cổng']) {
      assert.ok(srSummary.includes(idea), idea)
    }
    assert.deepEqual(hud, {
      lockOpen: 'Chưa khóa · 0/4 góc',
      locking: 'Đang khóa · {{n}}/4 góc',
      locked: 'Đã khóa đủ · 4/4 góc',
      code: 'TCXU 075954 3',
      target: 'Hạ bãi → <b>F5-31-2-3</b> · nguồn: MIP',
      quay: 'Cầu tàu · 7 STS',
      gate: 'Cổng',
    })
  })
})

describe('làm mượt và ranh giới module', () => {
  test('k = 1 - exp(-dt·7), dt kẹp 0,1 giây', () => {
    assert.equal(smoothFactor(0), 0)
    near(smoothFactor(1 / 60), 1 - Math.exp(-7 / 60))
    near(smoothFactor(5), 1 - Math.exp(-0.7))
  })

  test('timeline.ts, timeline-ha.ts không import three (test đơn vị chạy không cần WebGL)', () => {
    for (const file of ['timeline.ts', 'timeline-ha.ts']) {
      const source = readFileSync(new URL(`../../src/features/landing/stage3d/${file}`, import.meta.url), 'utf8')
      assert.ok(!/from\s+['"]three/.test(source), file)
      assert.ok(!/import\(\s*['"]three/.test(source), file)
      assert.ok(!/from\s+['"]\.\/(world|port-stage|ha-update)/.test(source), file)
    }
  })

  test('landing.tsx chỉ nạp phần 3D bằng dynamic import; import tĩnh từ stage3d chỉ là toán thuần', () => {
    const source = readFileSync(new URL('../../src/features/landing/landing.tsx', import.meta.url), 'utf8')
    assert.ok(/import\(\s*['"]\.\/stage3d\/landing-stage['"]\s*\)/.test(source))
    // Story 9.4: một chủ sở hữu renderer; scene0-stage không còn được nạp riêng.
    assert.ok(!/import\(\s*['"]\.\/stage3d\/scene0-stage/.test(source))
    const staticStage3d = [...source.matchAll(/(?:\bfrom|^import)\s+['"]\.\/stage3d\/([^'"]+)['"]/gm)].map((match) => match[1])
    assert.deepEqual(staticStage3d, ['timeline-ha.ts'])
  })
})

/* ---------- story 9.4: khối cảnh 4–7 ---------- */

describe('khối cảnh 4–7: Q, phần tư và chiều cao section', () => {
  test('cảnh theo phần tư của Q, q con = 4Q − (cảnh − 4) (renderHa)', () => {
    assert.deepEqual(haScene(0), { scene: 4, q: 0 })
    near(haScene(0.1).q, 0.4)
    assert.equal(haScene(0.1).scene, 4)
    assert.deepEqual(haScene(0.25), { scene: 5, q: 0 })
    near(haScene(0.4).q, 0.6)
    assert.equal(haScene(0.6).scene, 6)
    assert.deepEqual(haScene(0.75), { scene: 7, q: 0 })
    assert.deepEqual(haScene(1), { scene: 7, q: 1 })
    assert.equal(haSubQ(0.9, 4), 1)
    assert.equal(haSubQ(0.1, 6), 0)
    near(haSubQ(0.6, 6), 0.4)
  })

  test('Q như readScroll4: phần cuộn được kể từ lúc pin dính, kẹp [0, 1]', () => {
    assert.equal(haQ(1000, 1000, 16800, 900), 0)
    assert.equal(haQ(1000 + 15900 / 2, 1000, 16800, 900), 0.5)
    assert.equal(haQ(99999, 1000, 16800, 900), 1)
    assert.equal(haQ(0, 1000, 16800, 900), 0)
  })

  test('445/395/395/445svh, tổng 1680svh; mép section ở 50 + 395k svh', () => {
    assert.deepEqual(HA_SECTION_SVH, [445, 395, 395, 445])
    assert.equal(HA_SECTION_SVH.reduce((sum, h) => sum + h, 0), HA_BLOCK_SVH)
    let edge = 0
    for (let k = 1; k <= 3; k++) {
      edge += HA_SECTION_SVH[k - 1]
      assert.equal(edge, 50 + 395 * k)
    }
    assert.deepEqual(
      HA_SECTION_CLASS.map((name) => Number(/^h-\[(\d+)svh\]$/.exec(name)?.[1])),
      [...HA_SECTION_SVH],
    )
  })

  test('cảnh theo mốc giữa khung nhìn (scroll.ts, cho inert) trùng phần tư Q khi không có nav', () => {
    const H = 900
    const svh = H / 100
    const top = 5000
    const boxes: SectionBox[] = []
    let y = top
    for (const h of HA_SECTION_SVH) {
      boxes.push({ top: y, height: h * svh })
      y += h * svh
    }
    const blockH = HA_BLOCK_SVH * svh
    for (let scrollY = top - H / 2 + 1; scrollY < top + blockH - H; scrollY += 7) {
      const byProbe = sceneProgress(scrollY, H, boxes).active
      const byQ = haScene(haQ(scrollY, top, blockH, H)).scene - 4
      const nearEdge = [1, 2, 3].some((k) => Math.abs(scrollY - top - 395 * k * svh) <= 1)
      if (scrollY >= top && !nearEdge) assert.equal(byProbe, byQ, `scrollY ${scrollY}`)
    }
  })

  test('có nav dính: hai cách chọn cảnh lệch nhau không quá cao nav', () => {
    const H = 900
    const nav = 96
    const svh = H / 100
    const top = 5000
    const boxes: SectionBox[] = []
    let y = top
    for (const h of HA_SECTION_SVH) {
      boxes.push({ top: y, height: h * svh })
      y += h * svh
    }
    const blockH = HA_BLOCK_SVH * svh
    for (let scrollY = top; scrollY < top + blockH - H; scrollY += 5) {
      const byProbe = sceneProgress(scrollY, H, boxes).active
      const byQ = haScene(haQ(scrollY, top - nav, blockH, H - nav)).scene - 4
      if (byProbe === byQ) continue
      const edge = Math.min(...[1, 2, 3].map((k) => Math.abs(scrollY - top - 395 * k * svh)))
      assert.ok(edge <= nav, `scrollY ${scrollY}: lệch ${edge}px`)
    }
  })
})

describe('cảnh 4–7: dòng nhật ký, cabin, đường đi, đếm chuyến', () => {
  test('ngưỡng data-at như mockup', () => {
    assert.deepEqual(LOG4_AT, [0, 0, 0, 0.62, 0.8])
    assert.deepEqual(LOG5_AT, [0.3, 0.66, 0.8])
    assert.deepEqual(LOG6_AT, [0.12, 0.37, 0.95])
    assert.deepEqual(TRACE7_AT, [0.03, 0.05, 0.08, 0.25, 0.38, 0.44, 0.5, 0.56, 0.7, 0.9])
  })

  test('log: hiện khi q ≥ mốc, nền "mới" trong 0,12 sau mốc; dòng có sẵn từ đầu cảnh 4 không "mới"', () => {
    assert.deepEqual(
      logLines(LOG4_AT, 0).map((line) => line.shown),
      [true, true, true, false, false],
    )
    assert.ok(logLines(LOG4_AT, 0).every((line) => !line.fresh))
    assert.deepEqual(logLines(LOG4_AT, 0.62)[3], { shown: true, fresh: true })
    assert.deepEqual(logLines(LOG4_AT, 0.75)[3], { shown: true, fresh: false })
    assert.deepEqual(logLines(LOG4_AT, 1)[4], { shown: true, fresh: false })
    assert.deepEqual(logLines(LOG5_AT, 0.31)[0], { shown: true, fresh: true })
    assert.deepEqual(
      logLines(LOG6_AT, 0.5).map((line) => line.shown),
      [true, true, false],
    )
  })

  test('nhật ký cảnh 7: dòng cuối đã tới mốc là "đang", trước đó "xong"; quá hai dòng là "cũ"', () => {
    assert.ok(traceLines(0).every((line) => line.state === 'todo' && !line.old))
    assert.equal(traceLines(0.03)[0].state, 'now')
    const mid = traceLines(0.5)
    assert.deepEqual(
      mid.map((line) => line.state),
      ['done', 'done', 'done', 'done', 'done', 'done', 'now', 'todo', 'todo', 'todo'],
    )
    assert.deepEqual(
      mid.map((line) => line.old),
      [true, true, true, true, false, false, false, false, false, false],
    )
    assert.equal(traceLines(1)[9].state, 'now')
  })

  test('cabin RTG-07: Đã phát hành → Đang làm (.05) → Xong (.8); nút thành "Đã xong"', () => {
    assert.equal(cabinStep(0), 0)
    assert.equal(cabinStep(0.05), 1)
    assert.equal(cabinStep(0.79), 1)
    assert.equal(cabinStep(0.8), 2)
    assert.deepEqual(cabinStates(0.4), ['done', 'now', 'todo'])
    assert.deepEqual(haCard(4, 1).cabin, ['done', 'done', 'now'])
    assert.equal(haCard(4, 0.5).done, false)
    assert.equal(haCard(4, 1).done, true)
    assert.equal(slotMeta(0.61), 'lowering')
    assert.equal(slotMeta(0.62), 'placed')
    assert.equal(slotMeta(0.8), 'done')
  })

  test('kiểm chuyến: 0 / 42 đang kiểm → đếm dần (.16–.3) → 41 / 42 · 1 bị giữ (.3) → 42 / 42 (.66)', () => {
    assert.deepEqual(voyageCount(0.1), { count: 0, unit: 'checking' })
    assert.deepEqual(voyageCount(0.23), { count: Math.round(VOYAGE_PICK * 0.5), unit: 'eligible' })
    assert.deepEqual(voyageCount(0.3), { count: 41, unit: 'eligibleHeld' })
    assert.deepEqual(voyageCount(0.65), { count: 41, unit: 'eligibleHeld' })
    assert.deepEqual(voyageCount(0.66), { count: VOYAGE_TOTAL, unit: 'eligible' })
    assert.equal(VOYAGE_TOTAL, 42)
    assert.equal(holdState(0.29), 'checking')
    assert.equal(holdState(0.3), 'held')
    assert.equal(holdState(0.66), 'cleared')
    assert.equal(holdAlpha(0.29), 0)
    near(holdAlpha(0.33), 0.5)
    assert.equal(holdAlpha(0.4), 1)
    assert.equal(voyageRevealed(0.3), 41)
    assert.equal(voyageRevealed(0.16), 0)
  })

  test('bãi ngả xám ở cảnh 5 rồi trả màu; cảnh 7 ngả .9', () => {
    assert.equal(desat5(0.05), 0)
    assert.equal(desat5(0.5), 1)
    near(desat5(0.95), 0.5)
    assert.equal(desat5(1), 0)
    assert.equal(desat7(0), 0)
    near(desat7(1), 0.9)
  })

  test('kế hoạch: "Duyệt 42 lệnh" → đã duyệt ở .12; đường đi sáng dần theo mốc .37/.68/.95', () => {
    assert.equal(planApproved(0.11), false)
    assert.equal(planApproved(0.12), true)
    assert.equal(routeStep(0.36), 0)
    assert.equal(routeStep(0.37), 1)
    assert.equal(routeStep(0.68), 2)
    assert.equal(routeStep(0.95), 3)
    assert.deepEqual(routeStates(0.7), ['done', 'done', 'now', 'todo'])
    assert.deepEqual(haCard(6, 1).route, ['done', 'done', 'done', 'now'])
  })

  test('trạng thái cuối (bản tĩnh, q = 1)', () => {
    assert.deepEqual(haCard(5, 1), { hold: 'cleared', count: 42, unit: 'eligible', log: logLines(LOG5_AT, 1) })
    assert.ok(haCard(5, 1).log.every((line) => line.shown))
    assert.ok(haCard(6, 1).approved)
    assert.ok(haCard(6, 1).log.every((line) => line.shown))
    assert.ok(haCard(4, 1).log.every((line) => line.shown))
    assert.equal(haCard(7, 1).trace.length, 10)
  })
})

describe('cảnh 4–7: vết, HUD, camera', () => {
  test('đường mực: dừng ở cổng tới .08, tới làn F5 .25, tới ô .38, đứng ở ô tới .58, ra cầu tàu .7, lên tàu .9', () => {
    const [f3, f6, f9] = [0.2, 0.3, 0.6]
    assert.equal(drawAt(0, f3, f6, f9), 0)
    assert.equal(drawAt(0.08, f3, f6, f9), 0)
    near(drawAt(0.25, f3, f6, f9), f3)
    near(drawAt(0.38, f3, f6, f9), f6)
    near(drawAt(0.5, f3, f6, f9), f6)
    near(drawAt(0.7, f3, f6, f9), f9)
    assert.equal(drawAt(0.95, f3, f6, f9), 1)
    near(drawAt(0.165, f3, f6, f9), f3 / 2)
    assert.equal(nodeShown(0.05, 1, 0), false)
    assert.equal(nodeShown(0.07, 0.3, 0.3), true)
    assert.equal(nodeShown(0.5, 0.29, 0.3), false)
  })

  test('thẻ ô F5-31-2-3 hiện trong .45–.55, không có trên điện thoại', () => {
    assert.equal(slotAlpha(0.45, false), 0)
    near(slotAlpha(0.5, false), 0.5)
    assert.equal(slotAlpha(0.6, false), 1)
    assert.equal(slotAlpha(0.6, true), 0)
  })

  test('keyframe camera K4–K7 như mockup', () => {
    assert.deepEqual(K4[0], { q: 0, d: 54, az: 72, el: 20, tgt: 'box' })
    assert.deepEqual(K4[3], { q: 1, d: 32, az: 66, el: 41, tgt: 'slot' })
    assert.deepEqual(
      K5.map((k) => [k.q, k.d, k.tgt]),
      [[0, 32, 'slot'], [0.16, 128, 'block'], [0.34, 128, 'block'], [0.52, 30, 'slot'], [0.74, 28, 'slot'], [1, 64, 'slot']],
    )
    assert.deepEqual(
      K6.map((k) => [k.q, k.d, k.az, k.el, k.tgt, k.dm]),
      [
        [0, 64, 26, 52, 'slot', undefined],
        [0.16, 50, 68, 26, 'box', undefined],
        [0.34, 50, 72, 24, 'box', undefined],
        [0.42, 180, 30, 55, 'agv', 1.1],
        [0.66, 180, -10, 55, 'agv', 1.1],
        [0.74, 120, -55, 22, 'sts', undefined],
        [1, 112, -40, 24, 'ship', undefined],
      ],
    )
    assert.deepEqual(
      K7.map((k) => [k.q, k.d, k.az, k.el, k.tgt]),
      [[0, 112, -40, 24, 'ship'], [0.1, 1560, 8, 63, 'port'], [1, 1500, 2, 65, 'port']],
    )
    // Mỗi cảnh bắt đầu đúng chỗ cảnh trước dừng: không giật camera khi đổi cảnh.
    for (const [end, start] of [[K4, K5], [K5, K6], [K6, K7]] as const) {
      const a = end[end.length - 1]
      const b = start[0]
      assert.deepEqual([a.d, a.az, a.el, a.tgt], [b.d, b.az, b.el, b.tgt])
    }
  })

  test('tư thế: máy tính lệch đích sang phải .2; điện thoại xa 1,7 lần và đẩy đích lên (oy −.2)', () => {
    const desk = haCameraPose(4, 0, false)
    near(desk.d, 54)
    assert.deepEqual([desk.az, desk.el, desk.ox, desk.oy, desk.from], [72, 20, 0.2, 0, 'box'])
    const phone = haCameraPose(4, 0, true)
    near(phone.d, 54 * 1.7)
    assert.equal(phone.ox, 0)
    assert.equal(phone.oy, -0.2)
    near(haCameraPose(5, 0.25, false).d, 128)
    near(haCameraPose(6, 0.5, true).d, 180 * 1.1)
    near(haCameraPose(6, 0, true).d, 64 * 1.7)
    near(haCameraPose(7, 0, true).d, 112 * 1.6)
    near(haCameraPose(7, 0, true).oy, -0.2)
    near(haCameraPose(7, 0.5, true).oy, -0.07)
    near(haCameraPose(7, 1, true).d, 1500 * 1.85)
    near(haCameraPose(7, 1, false).d, 1500)
    // khoảng cách nội suy theo log
    near(haCameraPose(7, 0.55, false).d, Math.sqrt(1560 * 1500))
    assert.deepEqual(haFog(10), { near: 32, far: 360 })
  })
})

describe('cảnh 4–7: chữ widget, ảnh khung cuối', () => {
  test('chữ widget qua i18n: số dòng khớp ngưỡng, số liệu cảnh 6 theo AC', () => {
    const ha = landingHa
    assert.equal(ha.scene4.log.length, LOG4_AT.length)
    assert.equal(ha.scene5.log.length, LOG5_AT.length)
    assert.equal(ha.scene6.log.length, LOG6_AT.length)
    assert.equal(ha.scene7.log.length, TRACE7_AT.length)
    assert.deepEqual(ha.scene4.cabin.states, ['Đã phát hành', 'Đang làm', 'Xong'])
    assert.deepEqual(ha.scene6.route, ['F5-31-2-3', 'Cầu tàu', 'QC17', 'Tàu'])
    assert.equal(ha.scene6.plan.sourceValue, 'MIP 36 · dự phòng 3 · thủ công 3')
    assert.equal(ha.scene6.plan.editedValue, '3, đủ lý do')
    assert.equal(ha.scene6.plan.approve, 'Duyệt 42 lệnh')
    assert.ok(ha.scene6.plan.approved.startsWith('Đã duyệt · Misu'))
    assert.equal(ha.scene5.cond.badge.held, 'Bị giữ')
    assert.equal(ha.scene7.hud.nodes.length, 4)
    // Không ký tự ✓ ✕ hay chấm màu trong chữ: trạng thái dùng icon lucide.
    assert.ok(!/[✓✕✗●•]/.test(JSON.stringify(ha)))
  })

  test('ảnh khung cuối được import cho đúng 5 cảnh 0, 4, 5, 6, 7 và có trong assets', () => {
    const source = readFileSync(new URL('../../src/features/landing/final-frames.ts', import.meta.url), 'utf8')
    const imported = [...source.matchAll(/^import (\w+) from '@\/assets\/landing\/final-(\d)\.jpg'$/gm)].map((m) => [m[1], Number(m[2])] as const)
    assert.deepEqual(
      imported.map(([, scene]) => scene),
      [...FINAL_FRAME_SCENES],
    )
    for (const [name, scene] of imported) {
      assert.ok(new RegExp(`^\\s+${scene}: ${name},$`, 'm').test(source), `cảnh ${scene} dùng ${name}`)
      assert.ok(existsSync(new URL(`../../src/assets/landing/final-${scene}.jpg`, import.meta.url)), `final-${scene}.jpg`)
    }
    const scene = readFileSync(new URL('../../src/features/landing/scene.tsx', import.meta.url), 'utf8')
    for (const attr of ['alt=""', 'loading="lazy"', 'decoding="async"', 'width={FINAL_FRAME_WIDTH}', 'height={FINAL_FRAME_HEIGHT}']) {
      assert.ok(scene.includes(attr), attr)
    }
  })

  test('chỉ landing-stage (lazy) chạm vào phần có three: file landing không lazy không import world/port-stage/ha-update', () => {
    const dir = new URL('../../src/features/landing/', import.meta.url)
    for (const file of readdirSync(dir)) {
      if (!/\.tsx?$/.test(file)) continue
      const source = readFileSync(new URL(file, dir), 'utf8')
      assert.ok(!/(?:\bfrom|^import)\s+['"]\.\/stage3d\/(?!timeline)/m.test(source), file)
    }
  })
})
