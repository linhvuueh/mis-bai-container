import { clamp01, ease, lerp, scene0Q, seg } from './timeline.ts'

// Dòng thời gian khối cảnh 4–7 (story 9.4): toán thuần, không import `three`, để test đơn vị
// (`node --test`) đọc được và để thẻ cảnh (ha-cards.tsx, không tải lazy) dùng chung với renderer.
// Mọi giá trị chép y từ mockup `.working/scene0/index.html` dòng 1346–1635 (`update4`–`update7`,
// `renderHa`, `readScroll4`): không "cải tiến" số nào.

/* ---------- khối và tiến độ Q ---------- */

/** Chiều cao bốn section cảnh 4, 5, 6, 7 (svh). Tổng 1680svh như `.ha` của mockup. Mép section ở
 *  50 + 395k svh (k = 1..3): cảnh theo mốc giữa khung nhìn (scroll.ts, dùng cho `inert`) trùng
 *  phần tư Q mà mockup dùng để đổi thẻ (xem `haScene`). */
export const HA_SECTION_SVH: readonly number[] = [445, 395, 395, 445]
export const HA_BLOCK_SVH = 1680

/** Q của khối 4–7 như `readScroll4` của mockup: phần đã cuộn kể từ lúc pin bắt đầu dính, trên
 *  phần cuộn được của khối (cao khối − cao pin). Cùng công thức với cảnh 0. */
export const haQ = scene0Q

export type HaScene = 4 | 5 | 6 | 7

/** Cảnh theo phần tư của Q và q con 0..1 của cảnh đó (`renderHa`). */
export function haScene(Q: number): { scene: HaScene; q: number } {
  const scene: HaScene = Q < 0.25 ? 4 : Q < 0.5 ? 5 : Q < 0.75 ? 6 : 7
  return { scene, q: Q * 4 - (scene - 4) }
}

/** q con của một cảnh cho trước, kẹp [0, 1] (thẻ không hiện giữ trạng thái gần nhất). */
export function haSubQ(Q: number, scene: HaScene): number {
  return clamp01(Q * 4 - (scene - 4))
}

/* ---------- dòng nhật ký, vết ---------- */

/** Ngưỡng `data-at` của từng dòng log/trace. */
export const LOG4_AT: readonly number[] = [0, 0, 0, 0.62, 0.8]
export const LOG5_AT: readonly number[] = [0.3, 0.66, 0.8]
export const LOG6_AT: readonly number[] = [0.12, 0.37, 0.95]
export const TRACE7_AT: readonly number[] = [0.03, 0.05, 0.08, 0.25, 0.38, 0.44, 0.5, 0.56, 0.7, 0.9]

export interface LogLine {
  /** Dòng đã hiện (`q ≥ at`); chưa thì mờ hẳn nhưng vẫn giữ chỗ. */
  shown: boolean
  /** Dòng vừa thêm (nền sáng trong 0,12 sau mốc; dòng có sẵn từ đầu cảnh thì không). */
  fresh: boolean
}

export function logLines(at: readonly number[], q: number): LogLine[] {
  return at.map((a) => ({ shown: q >= a, fresh: a > 0 && q >= a && q < a + 0.12 }))
}

export type StepState = 'done' | 'now' | 'todo'

const stepStates = (count: number, step: number): StepState[] =>
  Array.from({ length: count }, (_, index) => (index < step ? 'done' : index === step ? 'now' : 'todo'))

export interface TraceLine {
  state: StepState
  /** Đã qua hơn hai dòng: điện thoại thu gọn. */
  old: boolean
}

/** Mười dòng nhật ký cảnh 7: dòng cuối đã tới mốc là "đang", trước đó "xong". */
export function traceLines(q: number): TraceLine[] {
  let cur = -1
  TRACE7_AT.forEach((a, index) => {
    if (q >= a) cur = index
  })
  return TRACE7_AT.map((_, index) => ({
    state: index < cur ? 'done' : index === cur ? 'now' : 'todo',
    old: index < cur - 2,
  }))
}

/* ---------- cảnh 4: cabin RTG-07 ---------- */

/** Bước cabin: 0 Đã phát hành, 1 Đang làm, 2 Xong. */
export const cabinStep = (q: number): 0 | 1 | 2 => (q < 0.05 ? 0 : q < 0.8 ? 1 : 2)

export const cabinStates = (q: number): StepState[] => stepStates(3, cabinStep(q))

/** Dòng phụ thẻ ô F5-31-2-3 trên HUD. */
export type SlotMeta = 'lowering' | 'placed' | 'done'
export const slotMeta = (q: number): SlotMeta => (q < 0.62 ? 'lowering' : q < 0.8 ? 'placed' : 'done')

/* ---------- cảnh 5: kiểm chuyến, bị giữ ---------- */

/** Số container của chuyến Sông Hậu 2611W, và số container cùng chuyến sáng lên trên bãi. */
export const VOYAGE_TOTAL = 42
export const VOYAGE_PICK = 41

export type HoldState = 'checking' | 'held' | 'cleared'
export const holdState = (q: number): HoldState => (q < 0.3 ? 'checking' : q < 0.66 ? 'held' : 'cleared')

/** Số container cùng chuyến đã sáng lên (kiểm dần trong .16–.3). */
export const voyageRevealed = (q: number, pick: number = VOYAGE_PICK): number => Math.round(pick * seg(q, 0.16, 0.3))

export type VoyageUnit = 'checking' | 'eligible' | 'eligibleHeld'

/** Bộ đếm chuyến "n / 42" và chữ đi kèm. */
export function voyageCount(q: number): { count: number; unit: VoyageUnit } {
  const hold = holdState(q)
  if (q < 0.16) return { count: 0, unit: 'checking' }
  if (hold === 'checking') return { count: Math.min(voyageRevealed(q), VOYAGE_PICK), unit: 'eligible' }
  if (hold === 'held') return { count: VOYAGE_PICK, unit: 'eligibleHeld' }
  return { count: VOYAGE_TOTAL, unit: 'eligible' }
}

/** Độ hiện viền "bị giữ" và chip HUD (lên trong .3–.36). */
export const holdAlpha = (q: number): number => (q >= 0.3 ? ease(seg(q, 0.3, 0.36)) : 0)

/** Bãi ngả xám để 41 container cùng chuyến nổi lên, rồi trả màu ở cuối cảnh. */
export const desat5 = (q: number): number => ease(seg(q, 0.08, 0.18)) * (1 - ease(seg(q, 0.9, 1)))

/* ---------- cảnh 6: duyệt kế hoạch, xếp tàu ---------- */

export const planApproved = (q: number): boolean => q >= 0.12

/** Bước đường đi F5-31-2-3 → Cầu tàu → QC17 → Tàu. */
export const routeStep = (q: number): 0 | 1 | 2 | 3 => (q < 0.37 ? 0 : q < 0.68 ? 1 : q < 0.95 ? 2 : 3)

export const routeStates = (q: number): StepState[] => stepStates(4, routeStep(q))

/* ---------- cảnh 7: vết ---------- */

export const desat7 = (q: number): number => 0.9 * ease(seg(q, 0.04, 0.14))

/** Phần đường đã vẽ theo q: dừng ở cổng, tới làn F5, tới ô, đứng ở ô qua lúc bị giữ, ra cầu tàu,
 *  lên tàu. `f3`, `f6`, `f9` là phần đường tại điểm 3, 6, 9 của vết (world.fracAt). */
export function drawAt(q: number, f3: number, f6: number, f9: number): number {
  const DRAW: [number, number][] = [[0, 0], [0.08, 0], [0.25, f3], [0.38, f6], [0.58, f6], [0.7, f9], [0.9, 1], [1, 1]]
  for (let i = 1; i < DRAW.length; i++) {
    if (q <= DRAW[i][0]) {
      const [q0, f0] = DRAW[i - 1]
      const [q1, f1] = DRAW[i]
      return lerp(f0, f1, q1 > q0 ? ease((q - q0) / (q1 - q0)) : 1)
    }
  }
  return 1
}

/** Nhãn nút trên vết hiện khi đường đã vẽ tới nút và q > .06. */
export const nodeShown = (q: number, drawn: number, nodeFrac: number): boolean => drawn >= nodeFrac - 1e-4 && q > 0.06

/* ---------- HUD ---------- */

/** Thẻ ô F5-31-2-3 (cảnh 4): lên trong .45–.55, không có trên điện thoại. */
export const slotAlpha = (q: number, mobile: boolean): number => (mobile ? 0 : seg(q, 0.45, 0.55))

/* ---------- camera ---------- */

export type HaTarget = 'box' | 'slot' | 'block' | 'lane' | 'agv' | 'sts' | 'ship' | 'port'

export interface HaKey {
  q: number
  d: number
  az: number
  el: number
  tgt: HaTarget
  /** Hệ số khoảng cách trên điện thoại (cảnh 6), mặc định 1,7. */
  dm?: number
}

/** Cảnh 4: nhìn từ phía đông, nâng dần để nhìn qua đỉnh các chồng bay bên cạnh, dưới dầm cẩu. */
export const K4: readonly HaKey[] = [
  { q: 0.0, d: 54, az: 72, el: 20, tgt: 'box' },
  { q: 0.42, d: 47, az: 62, el: 24, tgt: 'box' },
  { q: 0.64, d: 38, az: 56, el: 32, tgt: 'slot' },
  { q: 1.0, d: 32, az: 66, el: 41, tgt: 'slot' },
]

export const K5: readonly HaKey[] = [
  { q: 0.0, d: 32, az: 66, el: 41, tgt: 'slot' },
  { q: 0.16, d: 128, az: 48, el: 56, tgt: 'block' },
  { q: 0.34, d: 128, az: 42, el: 56, tgt: 'block' },
  { q: 0.52, d: 30, az: 36, el: 44, tgt: 'slot' },
  { q: 0.74, d: 28, az: 30, el: 46, tgt: 'slot' },
  { q: 1.0, d: 64, az: 26, el: 52, tgt: 'slot' },
]

export const K6: readonly HaKey[] = [
  { q: 0.0, d: 64, az: 26, el: 52, tgt: 'slot' },
  { q: 0.16, d: 50, az: 68, el: 26, tgt: 'box' },
  { q: 0.34, d: 50, az: 72, el: 24, tgt: 'box' },
  { q: 0.42, d: 180, az: 30, el: 55, tgt: 'agv', dm: 1.1 },
  { q: 0.66, d: 180, az: -10, el: 55, tgt: 'agv', dm: 1.1 },
  { q: 0.74, d: 120, az: -55, el: 22, tgt: 'sts' },
  { q: 1.0, d: 112, az: -40, el: 24, tgt: 'ship' },
]

export const K7: readonly HaKey[] = [
  { q: 0.0, d: 112, az: -40, el: 24, tgt: 'ship' },
  { q: 0.1, d: 1560, az: 8, el: 63, tgt: 'port' },
  { q: 1.0, d: 1500, az: 2, el: 65, tgt: 'port' },
]

const KEYS: Record<HaScene, readonly HaKey[]> = { 4: K4, 5: K5, 6: K6, 7: K7 }

export interface HaPose {
  d: number
  az: number
  el: number
  /** Lệch đích trên khung (phần rộng / phần cao). */
  ox: number
  oy: number
  from: HaTarget
  to: HaTarget
  t: number
}

/** Tư thế camera cảnh 4–7 theo q con: chọn đoạn, khoảng cách nội suy theo log. Máy tính lệch đích
 *  sang phải (ox .2, chừa chỗ thẻ bên trái); điện thoại xa hơn và đẩy đích lên trên thẻ ở đáy. */
export function haCameraPose(scene: HaScene, q: number, mobile: boolean): HaPose {
  const keys = KEYS[scene]
  let k = 0
  while (k < keys.length - 2 && q > keys[k + 1].q) k++
  const A = keys[k]
  const B = keys[k + 1]
  const t = ease(seg(q, A.q, B.q))
  let m = 1
  if (mobile) {
    if (scene === 6) m = lerp(A.dm ?? 1.7, B.dm ?? 1.7, t)
    else if (scene === 7) m = lerp(1.6, 1.85, ease(seg(q, 0, 0.1)))
    else m = 1.7
  }
  const d = Math.exp(lerp(Math.log(A.d), Math.log(B.d), t)) * m
  const ox = mobile ? 0 : 0.2
  const oy = mobile ? (scene === 7 ? lerp(-0.2, -0.07, ease(seg(q, 0, 0.1))) : -0.2) : 0
  return { d, az: lerp(A.az, B.az, t), el: lerp(A.el, B.el, t), ox, oy, from: A.tgt, to: B.tgt, t }
}

/** Sương cảnh 4–7 (cố định theo khoảng cách). */
export const haFog = (d: number): { near: number; far: number } => ({ near: d * 3.2, far: d * 16 + 200 })

/* ---------- trạng thái thẻ cảnh ---------- */

export interface Scene4Card {
  cabin: StepState[]
  done: boolean
  log: LogLine[]
}
export interface Scene5Card {
  hold: HoldState
  count: number
  unit: VoyageUnit
  log: LogLine[]
}
export interface Scene6Card {
  approved: boolean
  route: StepState[]
  log: LogLine[]
}
export interface Scene7Card {
  trace: TraceLine[]
}
export interface HaCards {
  4: Scene4Card
  5: Scene5Card
  6: Scene6Card
  7: Scene7Card
}

/** Trạng thái widget của thẻ cảnh `scene` theo q con (bản tĩnh dùng q = 1: trạng thái cuối). */
export function haCard<S extends HaScene>(scene: S, q: number): HaCards[S] {
  const cards: { [K in HaScene]: () => HaCards[K] } = {
    4: () => ({ cabin: cabinStates(q), done: cabinStep(q) === 2, log: logLines(LOG4_AT, q) }),
    5: () => ({ hold: holdState(q), ...voyageCount(q), log: logLines(LOG5_AT, q) }),
    6: () => ({ approved: planApproved(q), route: routeStates(q), log: logLines(LOG6_AT, q) }),
    7: () => ({ trace: traceLines(q) }),
  }
  return cards[scene]()
}
