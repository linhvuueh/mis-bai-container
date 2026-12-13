// Dòng thời gian cảnh 0 (story 9.3): toán thuần, không import `three`, để test đơn vị (`node --test`)
// đọc được. Mọi giá trị chép y từ mockup `.working/scene0/index.html` (dòng 723–1345, 1609–1635):
// không "cải tiến" số nào. port-stage.ts dùng các hàm này trong `updateScene0(q)`; 9.4 dùng lại
// `lerp`/`seg`/`ease`/`band`, `shadowSpan`, `aoRadius` cho cảnh 4–7.
//
// Hệ tọa độ khung: mockup vẽ canvas phủ cả khung nhìn, nav nổi bên trên. Trong app, nav dính chiếm
// `navOffset` px ở đầu khung nhìn và pin cảnh 0 nằm ngay dưới nav. Các hàm ở đây tính trong "khung
// ảo" của mockup (rộng `w`, cao `h` = cả khung nhìn); `clipInset` đổi cạnh trên sang tọa độ canvas
// thật (trừ phần nav), còn camera dùng `setViewOffset` để canvas thật là phần dưới nav của khung ảo.

export const clamp01 = (x: number): number => Math.min(1, Math.max(0, x))
export const seg = (q: number, a: number, b: number): number => clamp01((q - a) / (b - a))
export const ease = (t: number): number => t * t * (3 - 2 * t)
export const easeIO = (t: number): number => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)
export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t

/** Độ hiện của nhãn HUD: lên dần trong `f` trước `a`, tắt dần trong `f` sau `b`. */
export const band = (q: number, a: number, b: number, f = 0.03): number =>
  Math.min(seg(q, a - f, a), 1 - seg(q, b, b + f))

/** Làm mượt tiến độ theo thời gian khung (giây, kẹp 0,1 s như mockup): `k = 1 - exp(-dt*7)`. */
export function smoothFactor(dtSeconds: number): number {
  return 1 - Math.exp(-Math.min(0.1, Math.max(0, dtSeconds)) * 7)
}

/** q của cảnh 0 như mockup: phần đã cuộn trên phần cuộn được của section. Section ngắn hơn khung
 *  nhìn thì mẫu số là 1 (q nhảy 0 → 1 khi qua mép trên). */
export function scene0Q(scrollY: number, top: number, height: number, viewportH: number): number {
  return clamp01((scrollY - top) / Math.max(1, height - viewportH))
}

/* ---------- khung chụp: hạ, khóa, nhấc ---------- */

/** Mặt sàn rơ-moóc và độ cao nhấc tới (mét). */
export const TRUCK_DECK = 1.45
export const LIFT_TO = 11.8

/** Mốc khóa góc thứ k (0..3): bắt đầu xoay và khóa xong. */
export const lockA = (k: number): number => 0.09 + k * 0.016
export const lockB = (k: number): number => 0.101 + k * 0.016

export interface SpreaderState {
  /** Khung chụp còn lơ lửng bao nhiêu mét trên nóc container. */
  hover: number
  /** Tiến độ nhấc 0..1 (easeIO trong .26–.44). */
  lift: number
  /** Độ cao đáy container (mét). */
  boxY: number
  /** Góc xoay khóa của từng góc 0..1 (nhân π/2). */
  flags: number[]
  /** Từng góc đã khóa xong chưa. */
  lockedEach: boolean[]
  /** Số góc đã khóa. */
  locked: number
  /** Khung chụp đã hạ chạm nóc container. */
  landed: boolean
}

export function spreaderState(q: number): SpreaderState {
  const hover = 1.7 * (1 - ease(seg(q, 0.03, 0.08)))
  const lift = easeIO(seg(q, 0.26, 0.44))
  const flags = [0, 1, 2, 3].map((k) => ease(seg(q, lockA(k), lockB(k))))
  const lockedEach = [0, 1, 2, 3].map((k) => seg(q, lockA(k), lockB(k)) >= 1)
  return {
    hover,
    lift,
    boxY: lerp(TRUCK_DECK, LIFT_TO, lift),
    flags,
    lockedEach,
    locked: flags.filter((t) => t >= 1).length,
    landed: hover < 0.02,
  }
}

export type LockChipState = 'open' | 'locking' | 'locked'

/** Trạng thái chip khóa (chữ bộ v1): đủ 4 → đã khóa; đã hạ → đang khóa n/4; chưa hạ → chưa khóa. */
export function lockChipState(locked: number, landed: boolean): LockChipState {
  return locked === 4 ? 'locked' : landed ? 'locking' : 'open'
}

/* ---------- khung render (clip-path) ---------- */

export interface StageView {
  /** Rộng khung (px CSS). */
  w: number
  /** Cao khung ảo = cả khung nhìn (cao canvas + navOffset). */
  h: number
  /** Dưới mốc `landing` 900px (port-stage đọc LANDING_WIDE_QUERY, cùng nguồn với CSS). */
  mobile: boolean
  /** Phần nav dính che đầu khung ảo (px): canvas thật bắt đầu ở đây. */
  navOffset: number
}

export interface ClipInset {
  top: number
  right: number
  bottom: number
  left: number
  radius: number
}

/** Tiến độ nở khung: ease trong q .1–.28. */
export const frameOpen = (q: number): number => ease(seg(q, 0.1, 0.28))

/** Lề phải của khung khi chưa nở: `min(48, max(16, 4% rộng))`. */
export const framePad = (w: number): number => Math.min(48, Math.max(16, w * 0.04))

/** Điện thoại: mép trên thẻ render lúc đầu cảnh, ngay dưới hàng nút hero + 20px, tối đa 72% cao
 *  khung (tọa độ khung ảo; `actionsBottom` là mép dưới hàng nút khi q = 0). */
export function mobileCardTop(actionsBottom: number | null, h: number): number {
  return actionsBottom === null ? h * 0.5 : Math.min(h * 0.72, actionsBottom + 20)
}

/** Điện thoại: thẻ trôi lên cùng chữ hero (theo cuộn thật), rồi nở ra tràn màn. */
export function mobileCardNow(cardTop: number, scrolled: number, q: number): number {
  return Math.max(0, cardTop - Math.max(0, scrolled)) * (1 - frameOpen(q))
}

/** Inset clip của khung theo q, tọa độ canvas thật (cạnh trên trừ phần nav). Máy tính: trên
 *  112→0, phải pad→0, dưới 72→0, trái nửa rộng→0, bo 32→0; điện thoại: trên theo `cardNow`,
 *  phải/trái pad→0, dưới 92→0. */
export function clipInset(q: number, view: StageView, cardNow = 0): ClipInset {
  const e = frameOpen(q)
  const pad = framePad(view.w)
  const virtualTop = view.mobile ? cardNow : lerp(112, 0, e)
  return {
    top: Math.max(0, virtualTop - view.navOffset),
    right: lerp(pad, 0, e),
    bottom: lerp(view.mobile ? 92 : 72, 0, e),
    left: view.mobile ? lerp(pad, 0, e) : lerp(view.w * 0.5, 0, e),
    radius: lerp(32, 0, e),
  }
}

/* ---------- camera ---------- */

export type CameraTarget = 'spreader' | 'box' | 'rtg' | 'port'

export interface CameraKey {
  q: number
  /** Khoảng cách camera tới đích (mét). */
  d: number
  /** Phương vị, độ cao (độ). */
  az: number
  el: number
  /** Lệch ngang của đích trên khung (phần rộng). */
  ox: number
  tgt: CameraTarget
}

/** Keyframe camera cảnh 0 (mockup `K`). */
export const K: readonly CameraKey[] = [
  { q: 0.0, d: 17, az: -80, el: 30, ox: 0.235, tgt: 'spreader' },
  { q: 0.2, d: 18.5, az: -74, el: 32, ox: 0.235, tgt: 'spreader' },
  { q: 0.42, d: 46, az: -52, el: 22, ox: 0.14, tgt: 'box' },
  { q: 0.62, d: 180, az: -22, el: 30, ox: 0.08, tgt: 'rtg' },
  { q: 1.0, d: 2250, az: 4, el: 60, ox: 0.2, tgt: 'port' },
]

export interface CameraPose {
  d: number
  az: number
  el: number
  ox: number
  oy: number
  /** Đích nội suy từ `from` sang `to` theo `t`. */
  from: CameraTarget
  to: CameraTarget
  t: number
}

/** Tư thế camera theo q: chọn đoạn keyframe, khoảng cách nội suy theo log, điện thoại xa gấp đôi
 *  và đặt vật thể giữa thẻ render (`oy`) thay vì lệch ngang. */
export function cameraPose(q: number, view: Pick<StageView, 'mobile' | 'h'>, cardNow = 0): CameraPose {
  let k = 0
  while (k < K.length - 2 && q > K[k + 1].q) k++
  const A = K[k]
  const B = K[k + 1]
  const t = ease(seg(q, A.q, B.q))
  const d = Math.exp(lerp(Math.log(A.d), Math.log(B.d), t)) * (view.mobile ? 2.0 : 1)
  let ox = lerp(A.ox, B.ox, t)
  let oy = 0
  if (view.mobile) {
    const cardMid = (cardNow + view.h - 92) / 2 / view.h
    oy = lerp(cardMid - 0.5, 0, ease(seg(q, 0.1, 0.36))) - 0.2 * ease(seg(q, 0.7, 1))
    ox = 0
  }
  return { d, az: lerp(A.az, B.az, t), el: lerp(A.el, B.el, t), ox, oy, from: A.tgt, to: B.tgt, t }
}

/** Sương kiểu phòng chụp: cảnh cận chỉ còn vật thể trên nền xám, kéo ra thì cảng hiện dần. */
export function scene0Fog(q: number, d: number): { near: number; far: number } {
  const fk = ease(seg(q, 0.24, 0.7))
  return { near: d * lerp(1.05, 3.2, fk), far: d * lerp(2.6, 16, fk) + 200 * fk }
}

/** Nửa cạnh vùng bóng nắng bám theo vùng nhìn. */
export const shadowSpan = (d: number): number => Math.min(1700, Math.max(14, d * 1.15))

/** Bán kính GTAO theo khoảng cách camera. */
export const aoRadius = (d: number): number => Math.min(30, Math.max(0.35, d * 0.05))

/* ---------- HUD ---------- */

/** Nhãn 24 block sinh từ dữ liệu: F1–F12 rồi H1–H12 (cùng thứ tự với world.ts). */
export const BLOCK_NAMES: readonly string[] = (['F', 'H'] as const).flatMap((col) =>
  Array.from({ length: 12 }, (_, index) => `${col}${index + 1}`),
)

export interface HudAlpha {
  lock: number
  id: number
  blocks: number
  zones: number
}

/** Độ hiện nhãn HUD: chip khóa .02–.3, thẻ mã .3–.58, nhãn block .8–.9 (chỉ máy tính), Cầu tàu và
 *  Cổng .86–.95. */
export function hudAlpha(q: number, mobile: boolean): HudAlpha {
  return {
    lock: band(q, 0.02, 0.3),
    id: band(q, 0.3, 0.58),
    blocks: mobile ? 0 : seg(q, 0.8, 0.9),
    zones: seg(q, 0.86, 0.95),
  }
}
