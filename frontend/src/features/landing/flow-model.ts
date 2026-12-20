import { clamp01, scene0Q } from './stage3d/timeline.ts'

// Cảnh 1–3 của landing (story 9.2): toán thuần chuyển từ mockup `.working/scene0/index.html`
// (script dòng 1648–1809), không DOM, không React, không alias `@/`, để test đơn vị (`node --test`)
// đọc được. Mọi số liệu chép y mockup: `H`, `IDS`, `COLORS`, `check`, cách sinh `stacks` (seed 7),
// `count`, `paintStrip`, `render`, `stage` 0..9. Chữ (tên 8 ràng buộc, đơn vị đếm, nhãn) nằm ở
// src/i18n/vi/landing.json (`scene1..3.device`); ở đây chỉ có khóa.

/* ---------- khối cảnh 1–3 và tiến độ F ---------- */

/** Chiều cao ba section cảnh 1, 2, 3 ở chế độ `stage` từ 900px (svh). Tổng 330svh như `.flow` của
 *  mockup. Mockup đổi cảnh ở F = k/3 với F = s / (330 − 100)svh, tức s = 76,67k; mép section đặt ở
 *  50 + 76,67k svh để cảnh theo mốc giữa khung nhìn (scroll.ts, dùng cho `inert`) trùng phần ba
 *  của F khi không có nav. */
export const FLOW_SECTION_SVH: readonly number[] = [126.67, 76.66, 126.67]
export const FLOW_BLOCK_SVH = 330

/** F của khối cảnh 1–3: phần đã cuộn kể từ lúc pin dính, trên phần cuộn được của khối (cao khối −
 *  cao pin), kẹp [0, 1]. Cùng công thức với Q của khối 4–7. */
export const flowF = scene0Q

/** Cảnh 1..3 theo F, như `show(Math.floor(f * 3))` của mockup (f kẹp ≤ 0,999). */
export function flowScene(F: number): 1 | 2 | 3 {
  return (Math.floor(Math.min(0.999, clamp01(F)) * 3) + 1) as 1 | 2 | 3
}

/** Lượt quét cảnh 3 theo F (máy tính): `__sweepScroll(s3 − 2)` của mockup, tức
 *  stage = clamp(floor((min(.999, F)·3 − 2)·11), 0, 9). */
export function sweepStage(F: number): number {
  const local = Math.min(0.999, clamp01(F)) * 3 - 2
  if (local < 0) return 0
  return Math.min(FINAL, Math.max(0, Math.floor(local * 11)))
}

/* ---------- cảnh 1: cổng khách hàng ---------- */

export type LaptopCase = 'ok' | 'err'
export const LAPTOP_CASES: readonly LaptopCase[] = ['ok', 'err']

export interface LaptopState {
  /** Số container hiện trong ô (chữ số kiểm tra cuối là 3 khi đúng, 8 khi sai). */
  container: string
  /** Ô số container viền đỏ, gợi ý lỗi, chip "Chưa gửi được", nút Gửi mờ. */
  err: boolean
}

/** `setLp` của mockup. */
export function laptopState(value: LaptopCase): LaptopState {
  const err = value === 'err'
  return { container: err ? 'TCXU 075954 8' : 'TCXU 075954 3', err }
}

/* ---------- cảnh 2: GATE ngoài làn ---------- */

export type GateCase = 'ok' | 'seal' | 'after'
export const GATE_CASES: readonly GateCase[] = ['ok', 'seal', 'after']

export interface GateState {
  /** Màn sau gate-in ("F5 – bay 31") thay cho màn đối chiếu. */
  after: boolean
  /** Seal lệch hồ sơ: dòng Seal "Lệch", cảnh báo hiện, nút xác nhận mờ. */
  sealMismatch: boolean
}

/** `setGate` của mockup. */
export function gateState(value: GateCase): GateState {
  return { after: value === 'after', sealMismatch: value === 'seal' }
}

/* ---------- cảnh 3: mặt cắt F5 bay 31, 8 ràng buộc ---------- */

/** Số container đang có ở row 1..6 của bay 31. */
export const H: readonly number[] = [4, 2, 3, 1, 2, 0]
export const IDS: readonly string[] = ['0721', '1180', '3349', '5512', '0098', '7731', '2264', '4410', '6603', '9127', '3385', '5056']
/** Màu sơn container (dữ liệu minh họa, không phải màu trạng thái). */
export const COLORS: readonly string[] = [
  '#7e3a30',
  '#2f4a63',
  '#3d6248',
  '#9a5530',
  '#2d5873',
  '#a78537',
  '#c0392b',
  '#1f6fb2',
  '#2e8b57',
  '#663131',
  '#e08a1e',
  '#5a666d',
]
/** Số ràng buộc cứng (tên ở `scene3.device.constraints`). */
export const HC_COUNT = 8

export const BAYS = 38
export const ROWS = 6
export const TIERS = 4
/** Bay được phóng to. */
export const FOCUS_BAY = 31
/** stage 0 = trước khi quét, 1..8 = sau lượt quét ràng buộc thứ k, 9 = MIP chọn ô. */
export const FINAL = 9

export type CargoType = 'gp' | 'rf' | 'dg'
export const CARGO_TYPES: readonly CargoType[] = ['gp', 'rf', 'dg']

export type HcResult = 'pass' | 'fail' | 'na'
export type HcState = HcResult | 'now' | 'wait'

export interface Slot {
  r: number
  t: number
}

/** Ô MIP chọn (F5-31-2-3), cũng là ô đang xem khi chưa quét xong. */
export const MIP_SLOT: Slot = { r: 2, t: 3 }

export interface Check {
  res: HcResult[]
  occupied: boolean
  ok: boolean
}

/** `check(r, t)` của mockup với loại container `type`. */
export function check(r: number, t: number, type: CargoType): Check {
  const h = H[r - 1]
  const occupied = t <= h
  const floating = t > h + 1
  const res: HcResult[] = Array.from({ length: HC_COUNT }, () => 'pass')
  if (occupied) res[0] = 'fail'
  if (floating) res[1] = 'fail'
  if (type === 'gp') res[4] = res[5] = res[6] = 'na'
  if (type === 'rf') {
    res[3] = 'fail'
    res[4] = 'fail'
    res[5] = res[6] = 'na'
  }
  if (type === 'dg') {
    res[3] = 'fail'
    res[5] = 'fail'
    res[4] = 'na'
    res[6] = 'na'
  }
  return { res, occupied, ok: !res.includes('fail') }
}

export interface Stack {
  b: number
  r: number
  /** Số container trong chồng 0..4. */
  h: number
  /** Ô đã giữ chỗ (không phải ứng viên). */
  reserved: boolean
  color: string
}

/** Cả block F5 (38 bay × 6 row) như mockup: số giả ngẫu nhiên seed 7, bay 31 lấy theo `H`. Thứ tự
 *  gọi `rnd()` giữ y mockup (kể cả nhánh rút gọn của `&&`), nên dải luôn giống mockup. */
export function buildStacks(): Stack[] {
  let seed = 7
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
  const stacks: Stack[] = []
  for (let b = 1; b <= BAYS; b++) {
    const base = Math.round(1 + 2.6 * (Math.sin(b * 0.23) * 0.5 + 0.5))
    for (let r = 1; r <= ROWS; r++) {
      let h = Math.max(0, Math.min(4, base + (rnd() < 0.3 ? (rnd() < 0.5 ? -1 : 1) : 0)))
      if (b === FOCUS_BAY) h = H[r - 1]
      const reserved = b !== FOCUS_BAY && h < 4 && rnd() < 0.06
      const color = b === FOCUS_BAY ? COLORS[(r * 3 + h) % COLORS.length] : COLORS[(b * 7 + r * 3 + h) % COLORS.length]
      stacks.push({ b, r, h, reserved, color })
    }
  }
  return stacks
}

/** Chồng còn nhận được container: chưa đủ 4 tier và không giữ chỗ. */
export const isCandidate = (stack: Stack): boolean => stack.h < 4 && !stack.reserved

const zoneFail = (type: CargoType): boolean => type !== 'gp'

/** Khóa đơn vị của bộ đếm (`scene3.device.units`). */
export type CountUnit = 'block' | 'free' | 'tops' | 'zone' | 'pass' | 'mip' | 'rf' | 'dg'

/** `count()` của mockup: số ô còn lại sau lượt quét `stage` và đơn vị. */
export function countFor(stage: number, type: CargoType, stacks: readonly Stack[]): { n: number; unit: CountUnit } {
  const candidates = stacks.filter(isCandidate)
  if (stage === 0) return { n: BAYS * ROWS * TIERS, unit: 'block' }
  if (stage === 1) return { n: candidates.reduce((sum, stack) => sum + (4 - stack.h), 0), unit: 'free' }
  if (stage < 4) return { n: candidates.length, unit: 'tops' }
  if (stage < FINAL) return zoneFail(type) ? { n: 0, unit: 'zone' } : { n: candidates.length, unit: 'pass' }
  return type === 'gp' ? { n: 1, unit: 'mip' } : { n: 0, unit: type }
}

/** Số đếm định dạng vi-VN (1.800). */
export const formatCount = (n: number): string => n.toLocaleString('vi-VN')

/** Cách tô một chồng trên dải: màu sơn, ô trống, gạch chéo (loại), hay "đặt được" (viền xanh). */
export type StripFill = 'paint' | 'empty' | 'hatch' | 'ok'

/** `paintStrip()` của mockup cho một chồng. `dim`: ô ứng viên khác ô MIP chọn mờ 0,4 ở lượt cuối. */
export function stripCell(stack: Stack, stage: number, type: CargoType): { fill: StripFill; dim: boolean } {
  let fill: StripFill
  if (stage === 0) fill = stack.h ? 'paint' : 'empty'
  else if (!isCandidate(stack)) fill = stack.h >= 4 ? 'paint' : 'hatch'
  else if (stage >= 4 && zoneFail(type)) fill = 'hatch'
  else fill = 'ok'
  const dim =
    stage === FINAL && type === 'gp' && isCandidate(stack) && !(stack.b === FOCUS_BAY && stack.r === MIP_SLOT.r)
  return { fill, dim }
}

/** Vòng đánh dấu ô MIP chọn trên dải: chỉ ở lượt cuối với hàng khô. */
export const stripRingShown = (stage: number, type: CargoType): boolean => stage === FINAL && type === 'gp'

export type BayKind = 'full' | 'empty' | 'no' | 'ok'

export interface BayCell {
  kind: BayKind
  /** Màu sơn (ô đã có container). */
  color?: string
  /** Chữ trong ô: số container, "MIP" (ô MIP chọn ở lượt cuối) hay "+" (ô đặt được). */
  label?: string
  /** Ô đang xem ở lượt cuối (viền đậm). */
  selected: boolean
}

/** Một ô của mặt cắt bay 31 (`render()` của mockup). */
export function bayCell(r: number, t: number, stage: number, type: CargoType, sel: Slot): BayCell {
  const occupied = t <= H[r - 1]
  const floating = t > H[r - 1] + 1
  const selected = stage === FINAL && r === sel.r && t === sel.t
  if (occupied) {
    return { kind: 'full', color: COLORS[(r * 3 + t) % COLORS.length], label: IDS[(r * 5 + t) % IDS.length], selected }
  }
  if (stage === 0) return { kind: 'empty', selected }
  if ((stage >= 2 && floating) || (stage >= 4 && zoneFail(type))) return { kind: 'no', selected }
  return { kind: 'ok', label: stage === FINAL && r === MIP_SLOT.r && t === MIP_SLOT.t ? 'MIP' : '+', selected }
}

/** Thứ tự ô của lưới bay: tier 4 → 1 (trên xuống), row 1 → 6. */
export const BAY_ORDER: readonly Slot[] = [4, 3, 2, 1].flatMap((t) => [1, 2, 3, 4, 5, 6].map((r) => ({ r, t })))

/** Ô đang xem: ô đã chọn ở lượt cuối, ngược lại ô MIP chọn. */
export const focusSlot = (stage: number, sel: Slot): Slot => (stage === FINAL ? sel : MIP_SLOT)

/** Danh sách 8 ràng buộc là thanh tiến độ: lượt cuối hiện kết quả `check` của ô đang xem; trước
 *  đó ràng buộc đã quét hiện kết quả, ràng buộc đang quét "now", còn lại "wait". */
export function hcStates(stage: number, type: CargoType, focus: Slot): HcState[] {
  const { res } = check(focus.r, focus.t, type)
  if (stage >= FINAL) return res
  return res.map((value, index) => (index + 1 < stage ? value : index + 1 === stage ? 'now' : 'wait'))
}

/** Khóa nguồn/lý do bên cạnh mã ô (`scene3.device.source`). */
export type SlotSource = 'unscanned' | 'checking' | 'occupied' | 'blocked' | 'mip' | 'manual'

/** Dòng nguồn/lý do của ô đang xem (`hcSrc` của mockup). */
export function slotSource(stage: number, type: CargoType, focus: Slot): SlotSource {
  if (stage < FINAL) return stage === 0 ? 'unscanned' : 'checking'
  const { occupied, ok } = check(focus.r, focus.t, type)
  if (occupied) return 'occupied'
  if (!ok) return 'blocked'
  return focus.r === MIP_SLOT.r && focus.t === MIP_SLOT.t ? 'mip' : 'manual'
}

/** Mã ô theo vị trí (F5-31-r-t). */
export const slotCode = (slot: Slot): string => `F5-${FOCUS_BAY}-${slot.r}-${slot.t}`

/* ---------- trạng thái quét (máy tính theo cuộn, điện thoại tự quét) ---------- */

export interface SweepState {
  stage: number
  /** Ô người xem bấm (chỉ giữ ở lượt cuối); null là ô MIP chọn. */
  pick: Slot | null
}

export type SweepAction = { type: 'set'; stage: number } | { type: 'pick'; slot: Slot } | { type: 'restart' }

/** `setStage`, bấm ô và `play()` của mockup: đặt lượt khác lượt hiện tại thì về lượt đó (lượt chưa
 *  cuối thì bỏ ô đã bấm); bấm ô thì nhảy lượt cuối và chọn ô đó; quét lại thì về lượt 0. */
export function sweepReducer(state: SweepState, action: SweepAction): SweepState {
  if (action.type === 'pick') return { stage: FINAL, pick: action.slot }
  if (action.type === 'restart') return { stage: 0, pick: null }
  const stage = Math.max(0, Math.min(FINAL, action.stage))
  if (stage === state.stage) return state
  return { stage, pick: stage < FINAL ? null : state.pick }
}

/** Nhịp tự quét trên điện thoại và bản tĩnh: 600ms mỗi lượt. */
export const SWEEP_STEP_MS = 600

/** Mốc cuộn của nút bước thứ `position` (0..2) như `goStep` của mockup: giữa phần ba tương ứng của
 *  phần cuộn được. `stickStart` = mép khối − nav (lúc pin bắt đầu dính). */
export function flowStepTop(stickStart: number, blockH: number, pinH: number, position: number): number {
  return stickStart + (Math.max(1, blockH - pinH) * (position + 0.5)) / 3
}
