import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  BACKGROUND_AFTER_LOAD_MS,
  BACKGROUND_ROOT_MARGIN,
  startDeferredBackground,
  type DeferredBackgroundEnv,
} from '../../src/features/landing/deferred-background.ts'
import {
  deepLinkTarget,
  DEVICE_SCENES,
  ENTRIES,
  ENTRY_ID,
  FINAL_FRAME_SCENES,
  LOG_LINE_COUNT,
  NAV_ITEMS,
  PORT_CARD_ID,
  SCENE_COUNT,
  SCENE_IDS,
  stepCounter,
  YARD_SCENES,
} from '../../src/features/landing/scenes.ts'
import { createSceneStore } from '../../src/features/landing/scene-store.ts'
import { isSceneInert, sceneProgress } from '../../src/features/landing/scroll.ts'
import {
  detectStageMode,
  hasWebGL,
  matchesMedia,
  REDUCED_MOTION_QUERY,
  watchMedia,
  type StageWindow,
} from '../../src/features/landing/stage-mode.ts'

// Landing C1 (story 9.1): tiến độ cuộn, chọn chế độ, tải ảnh nền trễ, cấu trúc neo và chữ (UX-DR70).
// Repo không có Vitest/Testing Library: phần hành vi của component (inert trong DOM, bấm bước, focus,
// hai link C2) nằm ở e2e/landing.spec.ts.

const landing = JSON.parse(
  readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8'),
) as Record<string, unknown> & {
  nav: Record<string, string>
  scene0: { title: string; subline: string; secondary: string; port: { tag: string; title: string; body: string } }
  scene7: { log: { time: string; text: string }[] }
  entry: { customer: { action: string; note: string }; staff: { action: string } }
}
const common = JSON.parse(
  readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as { backToLanding: string; skipToContent: string }

describe('sceneProgress', () => {
  // Ba cảnh liền nhau, mỗi cảnh 1000px, bắt đầu ở 100px; khung nhìn 800px (mốc = scrollY + 400).
  const sections = [
    { top: 100, height: 1000 },
    { top: 1100, height: 1000 },
    { top: 2100, height: 1000 },
  ]

  test('đầu trang: cảnh 0 đang hiện, tiến độ theo mốc giữa khung nhìn', () => {
    const { progress, active } = sceneProgress(0, 800, sections)
    assert.equal(active, 0)
    assert.deepEqual(progress, [0.3, 0, 0])
  })

  test('mốc nằm trong cảnh 1: tiến độ cảnh 1 trong (0,1), cảnh trước 1, cảnh sau 0', () => {
    const { progress, active } = sceneProgress(1200, 800, sections)
    assert.equal(active, 1)
    assert.equal(progress[0], 1)
    assert.equal(progress[1], 0.5)
    assert.equal(progress[2], 0)
  })

  test('biên giữa hai cảnh thuộc cảnh sau (nửa mở)', () => {
    const { progress, active } = sceneProgress(700, 800, sections)
    assert.equal(active, 1)
    assert.deepEqual(progress, [1, 0, 0])
  })

  test('tiến độ bị kẹp vào [0, 1] ở hai đầu, ngoài mọi cảnh thì không cảnh nào hiện', () => {
    const above = sceneProgress(-1000, 800, sections)
    assert.equal(above.active, -1)
    assert.deepEqual(above.progress, [0, 0, 0])
    const below = sceneProgress(10_000, 800, sections)
    assert.equal(below.active, -1)
    assert.deepEqual(below.progress, [1, 1, 1])
  })

  test('cảnh ngắn hơn khung nhìn vẫn có tiến độ và vẫn được chọn khi chứa mốc', () => {
    const short = [
      { top: 0, height: 1000 },
      { top: 1000, height: 300 },
      { top: 1300, height: 1000 },
    ]
    const { progress, active } = sceneProgress(750, 800, short)
    assert.equal(active, 1)
    assert.equal(progress[1], 0.5)
  })

  test('section cao 0 không bao giờ được chọn, tiến độ 0 hoặc 1', () => {
    const { progress, active } = sceneProgress(0, 800, [{ top: 400, height: 0 }])
    assert.equal(active, -1)
    assert.deepEqual(progress, [1])
  })

  test('danh sách rỗng', () => {
    assert.deepEqual(sceneProgress(0, 800, []), { progress: [], active: -1 })
  })

  test('NaN (khung nhìn chưa đo) thì tiến độ 0', () => {
    assert.deepEqual(sceneProgress(Number.NaN, 800, [{ top: 0, height: 1000 }]).progress, [0])
  })

  describe('section không liền nhau (khoảng cách giữa cảnh)', () => {
    // Khe 200px giữa cảnh 0 và 1, khe 100px giữa cảnh 1 và 2.
    const gapped = [
      { top: 0, height: 1000 },
      { top: 1200, height: 1000 },
      { top: 2300, height: 1000 },
    ]

    test('mốc trong khe thuộc cảnh đứng trước, không cảnh nào bị bỏ trống', () => {
      const first = sceneProgress(700, 800, gapped) // mốc 1100, khe đầu
      assert.equal(first.active, 0)
      assert.deepEqual(first.progress, [1, 0, 0])
      const second = sceneProgress(1850, 800, gapped) // mốc 2250, khe thứ hai
      assert.equal(second.active, 1)
    })

    test('mép trên của cảnh sau thuộc cảnh sau', () => {
      assert.equal(sceneProgress(800, 800, gapped).active, 1) // mốc 1200
    })

    test('chỉ -1 khi ở trên cảnh đầu hoặc đã qua mép dưới cảnh cuối', () => {
      assert.equal(sceneProgress(-500, 800, [{ top: 100, height: 500 }, { top: 800, height: 500 }]).active, -1)
      assert.equal(sceneProgress(2900, 800, gapped).active, -1) // mốc 3300 = mép dưới cảnh cuối
      assert.equal(sceneProgress(2899, 800, gapped).active, 2)
    })

    test('section cao 0 ở giữa không được chọn, mốc sau nó vẫn thuộc cảnh trước', () => {
      const withEmpty = [
        { top: 0, height: 1000 },
        { top: 1000, height: 0 },
        { top: 1500, height: 1000 },
      ]
      assert.equal(sceneProgress(800, 800, withEmpty).active, 0) // mốc 1200
    })
  })
})

describe('isSceneInert', () => {
  test('stage: mọi cảnh trừ cảnh đang hiện đều inert', () => {
    const inert = SCENE_IDS.map((_, index) => isSceneInert('stage', 4, index))
    assert.deepEqual(inert, [true, true, true, true, false, true, true, true])
  })

  test('stage: không cảnh nào hiện thì cả 8 cảnh inert', () => {
    assert.ok(SCENE_IDS.every((_, index) => isSceneInert('stage', -1, index)))
  })

  test('no-stage: không cảnh nào inert', () => {
    assert.ok(SCENE_IDS.every((_, index) => !isSceneInert('no-stage', -1, index)))
    assert.ok(SCENE_IDS.every((_, index) => !isSceneInert('no-stage', 3, index)))
  })
})

describe('createSceneStore', () => {
  test('chỉ báo người nghe khi kết quả đổi', () => {
    const store = createSceneStore(2)
    assert.deepEqual(store.get(), { progress: [0, 0], active: -1 })
    let calls = 0
    const unsubscribe = store.subscribe(() => calls++)
    store.set({ progress: [0.5, 0], active: 0 })
    store.set({ progress: [0.5, 0], active: 0 })
    assert.equal(calls, 1)
    unsubscribe()
    store.set({ progress: [1, 0.1], active: 1 })
    assert.equal(calls, 1)
    assert.equal(store.get().active, 1)
  })
})

interface FakeMediaList {
  matches: boolean
  addEventListener?: (type: 'change', listener: () => void) => void
  removeEventListener?: (type: 'change', listener: () => void) => void
  addListener?: (listener: () => void) => void
  removeListener?: (listener: () => void) => void
}

function fakeWindow({
  webgl,
  reduced,
  api = 'modern',
}: {
  webgl: 'webgl2' | 'webgl' | null | 'throws'
  reduced: boolean
  api?: 'modern' | 'legacy' | 'none' | 'missing'
}) {
  const listeners = new Set<() => void>()
  const list: FakeMediaList = { matches: reduced }
  if (api === 'modern') {
    list.addEventListener = (_type, listener) => listeners.add(listener)
    list.removeEventListener = (_type, listener) => listeners.delete(listener)
  } else if (api === 'legacy') {
    list.addListener = (listener) => listeners.add(listener)
    list.removeListener = (listener) => listeners.delete(listener)
  }
  const queries: string[] = []
  const win: StageWindow = {
    matchMedia:
      api === 'missing'
        ? undefined
        : (text: string) => {
            queries.push(text)
            return list
          },
    document: {
      createElement: () => ({
        getContext(id: string) {
          if (webgl === 'throws') throw new Error('blocked')
          return id === webgl ? {} : null
        },
      }),
    },
  }
  return { win, list, listeners, queries }
}

describe('chọn chế độ landing', () => {
  test('stage chỉ khi có WebGL và không giảm chuyển động', () => {
    assert.equal(detectStageMode(fakeWindow({ webgl: 'webgl2', reduced: false }).win), 'stage')
    assert.equal(detectStageMode(fakeWindow({ webgl: 'webgl2', reduced: true }).win), 'no-stage')
    assert.equal(detectStageMode(fakeWindow({ webgl: null, reduced: false }).win), 'no-stage')
  })

  test('WebGL đã kiểm truyền vào thì không kiểm lại', () => {
    const { win } = fakeWindow({ webgl: null, reduced: false })
    assert.equal(detectStageMode(win, true), 'stage')
    assert.equal(detectStageMode(fakeWindow({ webgl: 'webgl2', reduced: false }).win, false), 'no-stage')
  })

  test('WebGL: webgl2 hoặc webgl đều tính; null hay lỗi thì không', () => {
    assert.equal(hasWebGL(fakeWindow({ webgl: 'webgl2', reduced: false }).win.document), true)
    assert.equal(hasWebGL(fakeWindow({ webgl: 'webgl', reduced: false }).win.document), true)
    assert.equal(hasWebGL(fakeWindow({ webgl: null, reduced: false }).win.document), false)
    assert.equal(hasWebGL(fakeWindow({ webgl: 'throws', reduced: false }).win.document), false)
  })

  test('đọc đúng media query giảm chuyển động', () => {
    const plain = fakeWindow({ webgl: 'webgl2', reduced: false })
    detectStageMode(plain.win)
    assert.deepEqual(plain.queries, [REDUCED_MOTION_QUERY])
    assert.equal(matchesMedia(fakeWindow({ webgl: null, reduced: true }).win, REDUCED_MOTION_QUERY), true)
  })

  test('nghe được khi người dùng bật giảm chuyển động lúc đang xem, hủy thì thôi nghe', () => {
    const { win, list, listeners } = fakeWindow({ webgl: 'webgl2', reduced: false })
    let changes = 0
    const stop = watchMedia(win, REDUCED_MOTION_QUERY, () => changes++)
    list.matches = true
    for (const listener of listeners) listener()
    assert.equal(changes, 1)
    assert.equal(detectStageMode(win), 'no-stage')
    stop()
    assert.equal(listeners.size, 0)
  })

  test('MediaQueryList cũ chỉ có addListener/removeListener: vẫn nghe được', () => {
    const { win, listeners } = fakeWindow({ webgl: 'webgl2', reduced: false, api: 'legacy' })
    let changes = 0
    const stop = watchMedia(win, REDUCED_MOTION_QUERY, () => changes++)
    for (const listener of listeners) listener()
    assert.equal(changes, 1)
    stop()
    assert.equal(listeners.size, 0)
  })

  test('không có matchMedia, hay MediaQueryList không nghe được: không lỗi, coi như không khớp', () => {
    const missing = fakeWindow({ webgl: 'webgl2', reduced: true, api: 'missing' }).win
    assert.equal(matchesMedia(missing, REDUCED_MOTION_QUERY), false)
    assert.equal(detectStageMode(missing), 'stage')
    assert.doesNotThrow(() => watchMedia(missing, REDUCED_MOTION_QUERY, () => {})())
    const silent = fakeWindow({ webgl: 'webgl2', reduced: true, api: 'none' }).win
    assert.equal(detectStageMode(silent), 'no-stage')
    assert.doesNotThrow(() => watchMedia(silent, REDUCED_MOTION_QUERY, () => {})())
    const throwing: StageWindow = {
      matchMedia: () => {
        throw new Error('blocked')
      },
      document: missing.document,
    }
    assert.equal(matchesMedia(throwing, REDUCED_MOTION_QUERY), false)
  })
})

/** Môi trường giả: đồng hồ chạy tay, IntersectionObserver giả, sự kiện load giả. */
function fakeEnv({ readyState = 'loading', withObserver = true } = {}) {
  let now = 0
  const timers = new Map<number, { at: number; callback: () => void }>()
  let nextId = 1
  const observers: { callback: (entries: { isIntersecting: boolean }[]) => void; rootMargin: string; disconnected: boolean; target?: unknown }[] = []
  const loadListeners = new Set<() => void>()

  class FakeObserver {
    record: (typeof observers)[number]
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void, options: { rootMargin: string }) {
      this.record = { callback, rootMargin: options.rootMargin, disconnected: false }
      observers.push(this.record)
    }
    observe(target: unknown) {
      this.record.target = target
    }
    disconnect() {
      this.record.disconnected = true
    }
  }

  const env: DeferredBackgroundEnv = {
    IntersectionObserver: withObserver ? FakeObserver : undefined,
    setTimeout(callback, ms) {
      const id = nextId++
      timers.set(id, { at: now + ms, callback })
      return id
    },
    clearTimeout(handle) {
      timers.delete(handle as number)
    },
    readyState: () => readyState,
    onLoad(callback) {
      loadListeners.add(callback)
      return () => loadListeners.delete(callback)
    },
  }

  return {
    env,
    observers,
    timers,
    loadListeners,
    advance(ms: number) {
      now += ms
      for (const [id, timer] of [...timers]) {
        if (timer.at <= now) {
          timers.delete(id)
          timer.callback()
        }
      }
    },
    fireLoad() {
      for (const listener of [...loadListeners]) listener()
    },
  }
}

describe('ảnh nền khối Vào hệ thống: điều kiện đầu tiên trong ba', () => {
  const target = {}

  test('khối còn cách khoảng 1,5 màn hình (rootMargin 150%)', () => {
    const fake = fakeEnv()
    let ready = 0
    startDeferredBackground(target, () => ready++, fake.env)
    assert.equal(fake.observers[0].rootMargin, BACKGROUND_ROOT_MARGIN)
    assert.equal(BACKGROUND_ROOT_MARGIN, '150% 0px')
    assert.equal(fake.observers[0].target, target)
    fake.observers[0].callback([{ isIntersecting: false }])
    assert.equal(ready, 0)
    fake.observers[0].callback([{ isIntersecting: true }])
    assert.equal(ready, 1)
    assert.equal(fake.observers[0].disconnected, true)
    assert.equal(fake.loadListeners.size, 0)
  })

  test('2,5 giây sau sự kiện load, không cuộn', () => {
    const fake = fakeEnv()
    let ready = 0
    startDeferredBackground(target, () => ready++, fake.env)
    fake.advance(10_000)
    assert.equal(ready, 0, 'chưa load thì chưa đếm giờ')
    fake.fireLoad()
    fake.advance(BACKGROUND_AFTER_LOAD_MS - 1)
    assert.equal(ready, 0)
    fake.advance(1)
    assert.equal(ready, 1)
    assert.equal(BACKGROUND_AFTER_LOAD_MS, 2500)
  })

  test('trang đã load xong trước khi landing mở: đếm 2,5 giây từ lúc bắt đầu', () => {
    const fake = fakeEnv({ readyState: 'complete' })
    let ready = 0
    startDeferredBackground(target, () => ready++, fake.env)
    fake.advance(2500)
    assert.equal(ready, 1)
  })

  test('bấm Đăng nhập: gắn ngay, các điều kiện sau không gọi lại', () => {
    const fake = fakeEnv({ readyState: 'complete' })
    let ready = 0
    const background = startDeferredBackground(target, () => ready++, fake.env)
    background.trigger()
    assert.equal(ready, 1)
    assert.equal(fake.timers.size, 0)
    fake.observers[0].callback([{ isIntersecting: true }])
    fake.advance(5000)
    background.trigger()
    assert.equal(ready, 1)
  })

  test('dispose: thôi theo dõi, không gọi onReady nữa', () => {
    const fake = fakeEnv()
    let ready = 0
    const background = startDeferredBackground(target, () => ready++, fake.env)
    background.dispose()
    assert.equal(fake.observers[0].disconnected, true)
    assert.equal(fake.loadListeners.size, 0)
    fake.fireLoad()
    fake.advance(5000)
    assert.equal(ready, 0)
  })

  test('không có IntersectionObserver: gắn ngay', () => {
    const fake = fakeEnv({ withObserver: false })
    let ready = 0
    startDeferredBackground(target, () => ready++, fake.env)
    assert.equal(ready, 1)
  })
})

describe('cấu trúc landing', () => {
  test('8 cảnh với neo theo bảng cảnh, DOM theo thứ tự 0 → 7', () => {
    assert.equal(SCENE_COUNT, 8)
    assert.equal(SCENE_IDS[0], 'ix')
    assert.equal(SCENE_IDS[1], 'quy-trinh')
    assert.equal(SCENE_IDS[4], 'ha-bai')
    assert.equal(SCENE_IDS[7], 'nhat-ky')
    assert.equal(new Set(SCENE_IDS).size, SCENE_IDS.length)
  })

  test('nav và footer: Bãi, Quy trình, Nhật ký theo đúng thứ tự, neo có thật', () => {
    // Chữ nav theo đề xuất chuẩn hóa ngôn từ tác giả đã chốt (commit fd9462d).
    assert.deepEqual(
      NAV_ITEMS.map((item) => landing.nav[item.key]),
      ['Tổng quan bãi', 'Quy trình khai thác', 'Nhật ký vận hành'],
    )
    assert.deepEqual(
      NAV_ITEMS.map((item) => item.id),
      ['bai', 'quy-trinh', 'nhat-ky'],
    )
    const anchors = new Set<string>([...SCENE_IDS, PORT_CARD_ID, ENTRY_ID])
    for (const item of NAV_ITEMS) assert.ok(anchors.has(item.id), item.id)
    assert.equal(PORT_CARD_ID, 'bai')
    assert.equal(ENTRY_ID, 'dang-nhap')
    assert.equal(landing.nav.login, 'Truy cập hệ thống')
  })

  test('chỗ cắm: cảnh 1–3 cho thiết bị (9.2), cảnh 0 và 4–7 cho ảnh khung cuối (9.4)', () => {
    assert.deepEqual(DEVICE_SCENES, [1, 2, 3])
    assert.deepEqual(FINAL_FRAME_SCENES, [0, 4, 5, 6, 7])
  })

  test('hai lối vào C2 đúng loi-vao, không có bộ chọn vai trò', () => {
    assert.deepEqual(
      ENTRIES.map((entry) => entry.entry),
      ['khach-hang', 'noi-bo'],
    )
    assert.equal(landing.entry.customer.action, 'Đăng nhập cổng khách hàng')
    assert.equal(landing.entry.customer.note, 'Tài khoản do cảng cấp cho từng doanh nghiệp.')
    assert.equal(landing.entry.staff.action, 'Đăng nhập nội bộ')
  })

  test('cảnh 7 có đủ 10 dòng nhật ký, dòng đầu là đăng ký của Milu', () => {
    assert.equal(LOG_LINE_COUNT, 10)
    assert.equal(landing.scene7.log.length, LOG_LINE_COUNT)
    assert.equal(
      `${landing.scene7.log[0].time} ${landing.scene7.log[0].text}`,
      '14/11 15:10 Milu đăng ký hạ hàng xuất · LX-0457',
    )
  })

  test('cảnh 4–7 (YARD_SCENES) cùng cảnh 0 và 1–3 phủ đủ 8 cảnh, không trùng', () => {
    assert.deepEqual(YARD_SCENES, [4, 5, 6, 7])
    assert.deepEqual([0, ...DEVICE_SCENES, ...YARD_SCENES], SCENE_IDS.map((_, index) => index))
  })

  test('mở thẳng bằng neo: chỉ nhận neo của landing', () => {
    for (const id of ['ix', 'bai', 'quy-trinh', 'ha-bai', 'nhat-ky', 'dang-nhap']) {
      assert.equal(deepLinkTarget(`#${id}`), id)
    }
    assert.equal(deepLinkTarget('nhat-ky'), 'nhat-ky')
    assert.equal(deepLinkTarget(''), null)
    assert.equal(deepLinkTarget('#'), null)
    assert.equal(deepLinkTarget('#noi-dung'), null)
    assert.equal(deepLinkTarget('#quy-trinh-2'), null)
    assert.equal(deepLinkTarget('#%E0%A4%A'), null)
  })

  test('bộ đếm trang trí "00 / 07"', () => {
    assert.equal(stepCounter(0), '00 / 07')
    assert.equal(stepCounter(7), '07 / 07')
    assert.equal(stepCounter(-1), '00 / 07')
  })

  test('C2 có chữ "Về trang giới thiệu"; chữ cảnh 0 theo bản tác giả chốt', () => {
    // Tác giả thay câu phụ v1 bằng chữ của đề xuất chuẩn hóa ngôn từ (commit fd9462d, b8a858b).
    assert.equal(common.backToLanding, 'Về trang giới thiệu')
    assert.equal(landing.scene0.title, 'QUẢN LÝ VÀ ĐIỀU PHỐI KHAI THÁC CẢNG')
    assert.equal(landing.scene0.subline, 'Điều phối thông minh, kiểm soát toàn diện.')
    assert.equal(landing.scene0.secondary, 'Khám phá quy trình xuất container')
  })
})

describe('chữ landing theo UX-DR70', () => {
  /** Đếm từ như người đọc: mỗi cụm cách nhau bởi khoảng trắng có ít nhất một chữ hay số. */
  function words(text: string) {
    return text.split(/\s+/).filter((token) => /[\p{L}\p{N}]/u.test(token)).length
  }

  /** Chữ của cảnh: tiêu đề và đoạn văn (không tính nhãn nút, dòng số liệu, dòng nhật ký). */
  function sceneProse(index: number): string[] {
    const scene = landing[`scene${index}`] as { title: string; body?: string }
    if (index === 0) {
      const { title, subline, port } = landing.scene0
      return [title, subline, port.tag, port.title, port.body]
    }
    return [scene.title, scene.body ?? '']
  }

  // Cảnh 0 theo chữ tác giả chốt (commit fd9462d, b8a858b): tiêu đề là nhãn viết hoa toàn bộ và thẻ
  // "Bãi tham chiếu" dài hơn, nên nằm ngoài hai luật 40–60 từ và viết thường câu.
  for (let index = 1; index < SCENE_COUNT; index++) {
    test(`cảnh ${index}: 40–60 từ`, () => {
      const count = sceneProse(index).reduce((sum, text) => sum + words(text), 0)
      assert.ok(count >= 40 && count <= 60, `cảnh ${index} có ${count} từ`)
    })
  }

  test('tiêu đề viết thường câu: chỉ chữ đầu viết hoa (cảnh 1–7)', () => {
    for (let index = 1; index < SCENE_COUNT; index++) {
      const [title] = sceneProse(index)
      const rest = title.slice(1)
      assert.equal(rest, rest.toLowerCase(), `cảnh ${index}: "${title}"`)
    }
  })

  test('viết tắt nghề được giải nghĩa ở lần đầu xuất hiện', () => {
    const text = SCENE_IDS.flatMap((_, index) => sceneProse(index)).join(' ')
    for (const [abbr, gloss] of [
      ['VGM', 'VGM (khối lượng toàn bộ đã xác minh'],
      ['GATE', '(GATE)'],
      ['gate-in', 'gate-in (cho xe vào cổng)'],
      ['DG', 'DG (hàng nguy hiểm)'],
      ['RTG', 'RTG (cẩu khung bánh lốp)'],
      ['MIP', 'MIP (bộ tối ưu xếp ô)'],
    ] as const) {
      const first = text.indexOf(abbr)
      assert.ok(first >= 0, abbr)
      const glossAt = text.indexOf(gloss)
      assert.ok(glossAt >= 0 && glossAt <= first + abbr.length, `${abbr} chưa được giải nghĩa ở lần đầu`)
    }
  })

  test('không có AGV, không "STS điều khiển", không eyebrow kiểu "01 / 07" trong chữ hiển thị', () => {
    // Chữ hiển thị: mọi chuỗi của landing.json. Dòng nhật ký của cảnh 4–7 (`sceneN.log`: mốc giờ
    // "14/11" và số "42/42" là dữ liệu, không phải eyebrow) và màn thiết bị mô phỏng của cảnh 1–3
    // (`sceneN.device.values`: ngày dự kiến "15/11/2026" trên form) chỉ miễn luật eyebrow. Bộ đếm "00 / 07"
    // aria-hidden không nằm trong file dịch. Số hiệu văn bản pháp luật ở trang chính sách (`policy.basis`,
    // "Nghị định 13/2023/NĐ-CP") và ngày cập nhật (`policy.updated`) cũng chỉ miễn luật eyebrow.
    const strings: { text: string; log: boolean }[] = []
    const collect = (value: unknown, path: string) => {
      if (typeof value === 'string') strings.push({ text: value, log: /^(scene\d\.(log\b|device\.values\b)|policy\.(basis|updated)\b)/.test(path) })
      else if (value && typeof value === 'object') {
        for (const [key, child] of Object.entries(value)) collect(child, path ? `${path}.${key}` : key)
      }
    }
    collect(landing, '')
    assert.ok(strings.length > 50)
    for (const { text, log } of strings) {
      assert.ok(!/AGV/.test(text), text)
      assert.ok(!/STS\s+điều khiển/i.test(text), text)
      if (!log) assert.ok(!/\d{2}\s*\/\s*\d{2}/.test(text), text)
    }
  })
})
