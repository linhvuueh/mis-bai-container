import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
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

// Story 9.3: dòng thời gian cảnh 0 (src/features/landing/stage3d/timeline.ts), giá trị y như mockup
// `.working/scene0/index.html`. Phần three (world.ts, port-stage.ts) và component cần WebGL/DOM:
// kiểm trong e2e/landing-stage.spec.ts (chưa chạy).

const near = (actual: number, expected: number, message?: string) =>
  assert.ok(Math.abs(actual - expected) < 1e-6, `${message ?? ''} ${actual} ≠ ${expected}`)

const landing = JSON.parse(readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8')) as {
  scene0: { hud: Record<string, string> }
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

  test('timeline.ts không import three (test đơn vị chạy không cần WebGL)', () => {
    const source = readFileSync(new URL('../../src/features/landing/stage3d/timeline.ts', import.meta.url), 'utf8')
    assert.ok(!/from\s+['"]three/.test(source))
    assert.ok(!/import\(\s*['"]three/.test(source))
  })

  test('landing.tsx chỉ nạp stage3d bằng dynamic import', () => {
    const source = readFileSync(new URL('../../src/features/landing/landing.tsx', import.meta.url), 'utf8')
    assert.ok(/import\(\s*['"]\.\/stage3d\/scene0-stage['"]\s*\)/.test(source))
    assert.ok(!/^import[^\n]*stage3d/m.test(source))
  })
})
