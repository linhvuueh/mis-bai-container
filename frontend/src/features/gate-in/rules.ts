// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/gate-in.test.ts, tsconfig.node.json
// không có alias `@/`) import file này. types.gen.ts, container-number.ts và poll-interval.ts không import gì.
import type {
  GateInConfirmIn,
  GateInStage,
  PlacementSource,
  SlotSchema,
  TransactionKind,
  TransactionStatus,
  TruckVisitStatus,
} from '../../client/types.gen.ts'
import { isValidContainerNumber, normalizeContainerNumber } from '../../lib/container-number.ts'
import type { FastPoll } from '../../lib/poll-interval.ts'

// Luật thuần của G2 · gate-in hạ hàng và G3 · gate-in thành công (story 5.4 phần B; FR-07, FR-10,
// NFR-11; EXPERIENCE.md G2, G3, "Lỗi ở làn cổng", "Chờ gợi ý"). Không gọi API, không đọc i18n: trả khóa
// dịch và tham số, màn dịch.
//
// - Mã lượt: tiền tố "LX-" cố định, phần sau chỉ chữ số, không đệm số 0 (`visitDigits`, `visitCodeOf`).
// - Lượt hợp lệ cho G2: lượt `APPROVED`, giao dịch `APPROVED`, hạ hàng hoặc lấy hàng (`visitOutcome`;
//   lấy hàng từ story 5.7 phần B). Lượt `GATE_IN_PENDING` (đã xác nhận, đang chờ ô) vào thẳng trạng
//   thái chờ.
// - Lấy hàng (story 5.7 phần B): xe vào rỗng, bước Đối chiếu chỉ có biển số và tên tài xế
//   (`checkProblems(…, true)`), body xác nhận chỉ biển số, tài xế, ảnh (`confirmBody`). `stage = HELD`
//   (container chưa đủ điều kiện giao) là pha `held`: dừng hỏi lặp, dải "Bị giữ" ở bước Xác nhận. G3
//   của lấy hàng: ô container đang nằm, dòng lệnh lấy ra (`pickupRtgLine`), không chip nguồn.
// - Đối chiếu: so số container và seal với hồ sơ như máy chủ (mis/gate/rules/gate_in.py `normalize_seal`,
//   `mismatched_fields`); seal tách "Tiền tố" + "Số seal" khi seal hồ sơ có dạng chữ rồi số, hoặc hồ sơ
//   không có seal.
// - Bước: 4 bước "Mã lượt · Đối chiếu · Ảnh · Xác nhận"; chỉ bước đã qua (trước bước đang làm) chạm được,
//   xác nhận xong thì khóa cả bốn.
// - Chờ kết quả: nhịp 1 giây trong 30 giây kể từ lúc xác nhận (`gateInFastPoll`), "Đang dùng luật dự
//   phòng…" sau hạn job SINGLE của meta hoặc khi `stage = FALLBACK` (`waitingKey`); `stage` cuối quyết định màn (`stagePhase`).
// - G3: block–bay ("F5 – bay 31"), dòng RTG, chip nguồn (`PlacementSource`, khác `TargetSource` của hàng đợi).

/** Route của G2 (cũng là route của nháp form và nháp ảnh). */
export const GATE_IN_PATH = '/vao-cong'

/** Tiền tố cố định của mã lượt. */
export const VISIT_PREFIX = 'LX-'

/** Số chữ số tối đa sau "LX-" (mã thật có 6 chữ số, `LX-000457`; chừa chỗ khi số lượt lớn lên). */
export const VISIT_DIGITS_MAX = 12

/** Phần chữ số của ô mã lượt từ chữ người dùng gõ hay dán: bỏ tiền tố "LX-" nếu dán cả mã (không phân
 *  biệt hoa thường), bỏ mọi ký tự không phải chữ số, tối đa `VISIT_DIGITS_MAX`. Không đệm số 0. */
export function visitDigits(raw: string): string {
  const withoutPrefix = raw.replace(/^\s*lx\s*-?/i, '')
  return withoutPrefix.replace(/\D/g, '').slice(0, VISIT_DIGITS_MAX)
}

/** Mã lượt gửi máy chủ: "LX-" + đúng các chữ số đã gõ. */
export function visitCodeOf(digits: string): string {
  return `${VISIT_PREFIX}${digits}`
}

/** Loại giao dịch lấy hàng: gate-in ở G2 chỉ với biển số, tài xế và ảnh (story 5.7 phần B). */
export const PICKUP_KINDS: readonly TransactionKind[] = ['IMPORT_PICKUP', 'EMPTY_PICKUP']

export function isPickupKind(kind: TransactionKind): boolean {
  return PICKUP_KINDS.includes(kind)
}

/** Lý do lượt không gate-in được ở G2 (câu, dải và hành động: lane-errors.ts `lookupBanner`). */
export type VisitProblem = 'notApproved' | 'rejected' | 'gatedIn' | 'gatedOut' | 'closed'

export type VisitOutcome =
  | { kind: 'ok' }
  /** Đã xác nhận gate-in, đang chờ ô: vào thẳng trạng thái chờ kết quả. */
  | { kind: 'pending' }
  | { kind: 'problem'; problem: VisitProblem }

/** Phần của lượt xe mà luật đọc (để test dựng dữ liệu gọn). */
export interface VisitFacts {
  status: TruckVisitStatus
  transaction: { kind: TransactionKind; status: TransactionStatus }
}

/** Lượt tra được có gate-in ở G2 được không (hạ hàng và lấy hàng như nhau): lượt đã được Điều độ đóng
 *  (retro Epic 5 A5) → `closed`; giao dịch chưa duyệt → `notApproved`; bị từ chối → `rejected`; đã
 *  gate-in → `gatedIn`; đã ra → `gatedOut`; đang chờ ô → `pending`; còn lại hợp lệ. */
export function visitOutcome(visit: VisitFacts): VisitOutcome {
  if (visit.status === 'CLOSED' || visit.transaction.status === 'CLOSED') return { kind: 'problem', problem: 'closed' }
  if (visit.transaction.status === 'PENDING') return { kind: 'problem', problem: 'notApproved' }
  if (visit.transaction.status === 'REJECTED') return { kind: 'problem', problem: 'rejected' }
  if (visit.status === 'GATED_IN') return { kind: 'problem', problem: 'gatedIn' }
  if (visit.status === 'GATED_OUT') return { kind: 'problem', problem: 'gatedOut' }
  if (visit.status === 'GATE_IN_PENDING') return { kind: 'pending' }
  return { kind: 'ok' }
}

// --- Đối chiếu ----------------------------------------------------------------------------------

/** Seal để so, như máy chủ: NFC, bỏ mọi khoảng trắng, viết hoa khi toàn ASCII; null là chuỗi trống. */
export function normalizeSeal(raw: string | null | undefined): string {
  if (raw === null || raw === undefined) return ''
  const joined = raw.normalize('NFC').replace(/\s+/g, '')
  return isAscii(joined) ? joined.toUpperCase() : joined
}

function isAscii(text: string): boolean {
  return Array.from(text).every((character) => character.charCodeAt(0) < 128)
}

/** Seal hồ sơ dạng chữ cái rồi chữ số (sau khi bỏ khoảng trắng), ví dụ "VN 88421". */
const SPLIT_SEAL = /^[A-Z]+[0-9]+$/

/** Cách nhập seal: hai ô ("Tiền tố" chữ + "Số seal" bàn phím số) khi seal hồ sơ dạng chữ rồi số hoặc hồ
 *  sơ không có seal; dạng khác thì một ô chữ, để không chặn nhập. */
export type SealMode = 'split' | 'single'

export function sealMode(dossierSeal: string | null): SealMode {
  const seal = normalizeSeal(dossierSeal)
  return seal === '' || SPLIT_SEAL.test(seal) ? 'split' : 'single'
}

/** Ô "Tiền tố" của seal: chỉ chữ cái Latin, tự viết hoa. */
export function sealPrefixInput(raw: string): string {
  return raw.toUpperCase().replace(/[^A-Z]/g, '')
}

/** Ô "Số seal": chỉ chữ số. */
export function sealNumberInput(raw: string): string {
  return raw.replace(/\D/g, '')
}

/** Ô seal một phần (seal hồ sơ dạng khác): viết hoa khi toàn ASCII, như máy chủ. */
export function sealTextInput(raw: string): string {
  return isAscii(raw) ? raw.toUpperCase() : raw
}

/** Ô biển số: tự viết hoa. */
export function plateInput(raw: string): string {
  return raw.toUpperCase()
}

/** Các ô của bước Đối chiếu. */
export interface CheckEntry {
  plate: string
  driver: string
  /** Số container đã chuẩn hóa (giá trị của `ContainerNumberInput`). */
  container: string
  sealPrefix: string
  sealNumber: string
  sealText: string
}

export const EMPTY_CHECK_ENTRY: CheckEntry = {
  plate: '',
  driver: '',
  container: '',
  sealPrefix: '',
  sealNumber: '',
  sealText: '',
}

/** Seal gửi máy chủ: hai ô thì `"<tiền tố> <số>"` đã cắt khoảng trắng; một ô thì chữ đã cắt khoảng trắng. */
export function composeSeal(entry: Pick<CheckEntry, 'sealPrefix' | 'sealNumber' | 'sealText'>, mode: SealMode): string {
  if (mode === 'single') return entry.sealText.trim()
  return `${entry.sealPrefix.trim()} ${entry.sealNumber.trim()}`.trim()
}

/** Số container nhập khớp hồ sơ (sau chuẩn hóa); ô trống không khớp. */
export function containerMatches(entered: string, dossier: string): boolean {
  const number = normalizeContainerNumber(entered)
  return number !== '' && number === normalizeContainerNumber(dossier)
}

/** Seal nhập khớp hồ sơ (bỏ mọi khoảng trắng, viết hoa); hồ sơ không có seal thì khớp khi ô trống. */
export function sealMatches(entered: string, dossier: string | null): boolean {
  return normalizeSeal(entered) === normalizeSeal(dossier)
}

/** Trường của bước Đối chiếu, theo tên trường của body xác nhận (lỗi `fields` của máy chủ dùng tên này). */
export type CheckField = 'plate_no' | 'driver_name' | 'container_number' | 'seal_no'

export const CHECK_FIELDS: readonly CheckField[] = ['plate_no', 'driver_name', 'container_number', 'seal_no']

/** Lỗi ở máy khách của bước Đối chiếu: ô bắt buộc trống, số container sai dạng hoặc sai chữ số kiểm tra. */
export type CheckProblem = 'required' | 'containerInvalid'

/** Lỗi theo ô (thứ tự của `CHECK_FIELDS`); rỗng thì "Tiếp tục" đi tiếp được. Seal không bắt buộc. Lượt
 *  lấy hàng (`pickup`): xe vào rỗng, không có ô số container, chỉ biển số và tên tài xế. */
export function checkProblems(
  entry: Pick<CheckEntry, 'plate' | 'driver' | 'container'>,
  pickup = false,
): Partial<Record<CheckField, CheckProblem>> {
  const problems: Partial<Record<CheckField, CheckProblem>> = {}
  if (entry.plate.trim() === '') problems.plate_no = 'required'
  if (entry.driver.trim() === '') problems.driver_name = 'required'
  if (pickup) return problems
  if (entry.container === '') problems.container_number = 'required'
  else if (!isValidContainerNumber(entry.container)) problems.container_number = 'containerInvalid'
  return problems
}

export function canLeaveCheck(entry: Pick<CheckEntry, 'plate' | 'driver' | 'container'>, pickup = false): boolean {
  return Object.keys(checkProblems(entry, pickup)).length === 0
}

/** Body của "Xác nhận gate-in" theo loại giao dịch. Hạ hàng: số container, seal (trống: null), biển số,
 *  tài xế, ảnh, lý do gỡ cảnh báo sai seal. Lấy hàng: chỉ biển số, tài xế, ảnh (máy chủ bỏ qua số
 *  container và seal; không gửi để body khớp đúng việc xảy ra). */
export function confirmBody(
  kind: TransactionKind,
  entry: Pick<CheckEntry, 'plate' | 'driver' | 'container'>,
  seal: string,
  photoIds: readonly number[],
  sealOverrideReason: string | null,
): GateInConfirmIn {
  const common = { plate_no: entry.plate.trim(), driver_name: entry.driver.trim(), photo_ids: [...photoIds] }
  if (isPickupKind(kind)) return common
  return {
    container_number: entry.container,
    seal_no: seal === '' ? null : seal,
    ...common,
    seal_override_reason: sealOverrideReason,
  }
}

/** Lỗi theo trường của máy chủ (`fields` của 409/422) gắn vào ô của bước Đối chiếu; trường khác bỏ qua. */
export function serverCheckErrors(fields: Record<string, string[]>): Partial<Record<CheckField, string>> {
  const errors: Partial<Record<CheckField, string>> = {}
  for (const field of CHECK_FIELDS) {
    const messages = fields[field]
    if (messages && messages.length > 0) errors[field] = messages.join(' ')
  }
  return errors
}

/** Bước Ảnh xong khi có ít nhất một ảnh. */
export function canLeavePhotos(photoIds: readonly number[]): boolean {
  return photoIds.length > 0
}

// --- Bước ---------------------------------------------------------------------------------------

/** Bốn bước của G2, theo thứ tự. */
export const GATE_IN_STEPS = ['code', 'check', 'photos', 'confirm'] as const

export type GateInStep = (typeof GATE_IN_STEPS)[number]

export const STEP_KEYS = {
  code: 'gateIn.steps.code',
  check: 'gateIn.steps.check',
  photos: 'gateIn.steps.photos',
  confirm: 'gateIn.steps.confirm',
} as const satisfies Record<GateInStep, `gateIn.steps.${string}`>

export const LAST_STEP = GATE_IN_STEPS.length - 1

export type StepState = 'done' | 'current' | 'todo'

/** Trạng thái hiện của bước `index` khi đang ở bước `current` (0-based). */
export function stepState(index: number, current: number): StepState {
  if (index < current) return 'done'
  return index === current ? 'current' : 'todo'
}

/** Bước `index` chạm được để quay lại: bước đã xong, và các bước chưa bị khóa (đã xác nhận). */
export function canSelectStep(index: number, current: number, locked: boolean): boolean {
  return !locked && index < current
}

/** Bước hợp lệ (0…3) đọc từ nháp; sai thì bước đầu. */
export function clampStep(value: unknown): number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= LAST_STEP ? value : 0
}

// --- Chờ kết quả --------------------------------------------------------------------------------

/** Nhịp hỏi trạng thái ngay sau khi xác nhận. */
export const GATE_IN_FAST_POLL_MS = 1_000

/** Trần của nhịp nhanh, tính từ lúc xác nhận: phủ ngưỡng xấu nhất 11 giây của NFR-11, dư cho mạng chậm. */
export const GATE_IN_FAST_WINDOW_MS = 30_000

/** Sau bao lâu (ms, từ lúc xác nhận) mà chưa có ô thì báo "Đang dùng luật dự phòng…": theo hạn job
 *  SINGLE `job_deadline_single_seconds` của GET /api/meta, đo từ lúc máy khách xác nhận nên chỉ xấp xỉ mốc
 *  hạn job trên máy chủ (AD-19, không viết số cứng). Chưa có meta, hoặc
 *  số không hợp lệ, thì null: không đổi chữ theo thời gian, chỉ đổi khi máy chủ báo `stage = FALLBACK`. */
export function fallbackHintAfterMs(jobDeadlineSingleSeconds: number | undefined): number | null {
  if (jobDeadlineSingleSeconds === undefined || !Number.isFinite(jobDeadlineSingleSeconds) || jobDeadlineSingleSeconds < 0) {
    return null
  }
  return jobDeadlineSingleSeconds * 1_000
}

/** Nhịp nhanh có trần của `usePolledQuery` cho lần xác nhận lúc `confirmedAt` (ms, `Date.now()`). */
export function gateInFastPoll(confirmedAt: number): FastPoll {
  return { intervalMs: GATE_IN_FAST_POLL_MS, untilMs: confirmedAt + GATE_IN_FAST_WINDOW_MS }
}

/** Chữ trong lúc chờ: "Đang xác nhận…" tới ngưỡng `hintAfterMs` (`fallbackHintAfterMs`); từ ngưỡng, hoặc
 *  khi `stage = FALLBACK`, "Đang dùng luật dự phòng…". `hintAfterMs` null: chỉ theo `stage`. */
export function waitingKey(
  elapsedMs: number,
  stage: GateInStage | null,
  hintAfterMs: number | null,
): 'gateIn.waiting.confirming' | 'gateIn.waiting.fallback' {
  if (stage === 'FALLBACK') return 'gateIn.waiting.fallback'
  return hintAfterMs !== null && elapsedMs >= hintAfterMs ? 'gateIn.waiting.fallback' : 'gateIn.waiting.confirming'
}

/** Màn theo `stage`: chưa có kết quả (chờ tiếp), đã có ô hay lệnh lấy ra (G3), không còn ô (về bước
 *  Xác nhận), xe lấy hàng bị giữ (`HELD`: về bước Xác nhận với dải "Bị giữ"). `placed`, `noSlot`, `held`
 *  là pha cuối: dừng hỏi lặp. */
export type StagePhase = 'waiting' | 'placed' | 'noSlot' | 'held'

export function stagePhase(stage: GateInStage): StagePhase {
  if (stage === 'PLACED') return 'placed'
  if (stage === 'NO_FEASIBLE_SLOT') return 'noSlot'
  if (stage === 'HELD') return 'held'
  return 'waiting'
}

/** Lỗi của vòng hỏi lặp trạng thái lúc chờ kết quả: lượt chưa từng xác nhận (409
 *  `GATE_IN_NOT_STARTED`: về bước Xác nhận), không còn lượt (404: về bước Mã lượt), lượt vừa bị Điều độ
 *  đóng (409 `TRUCK_VISIT_NOT_OPEN`, retro Epic 5 A5: thôi chờ, dải chặn `closed` ở bước Mã lượt); lỗi
 *  khác (mạng, 5xx) thì chờ tiếp. */
export type StatusErrorOutcome = 'notStarted' | 'notFound' | 'closed' | null

export function statusErrorOutcome(error: { code: string; status: number | null }): StatusErrorOutcome {
  if (error.code === 'GATE_IN_NOT_STARTED') return 'notStarted'
  if (error.status === 404) return 'notFound'
  if (error.code === 'TRUCK_VISIT_NOT_OPEN') return 'closed'
  return null
}

// --- G3 -----------------------------------------------------------------------------------------

/** Tham số của "F5 – bay 31"; chưa có ô thì null. */
export function blockBayParams(slot: Pick<SlotSchema, 'block_code' | 'bay'> | null): { block: string; bay: number } | null {
  return slot ? { block: slot.block_code, bay: slot.bay } : null
}

/** Dòng lệnh hạ bãi: tới cabin RTG nào, hoặc chưa gán RTG. */
export function rtgLine(rtgCode: string | null):
  | { key: 'gateIn.result.rtg'; params: { rtg: string } }
  | { key: 'gateIn.result.noRtg'; params: null } {
  return rtgCode ? { key: 'gateIn.result.rtg', params: { rtg: rtgCode } } : { key: 'gateIn.result.noRtg', params: null }
}

/** Dòng lệnh lấy ra của G3 lấy hàng: tới cabin RTG nào; chưa có RTG (container bị đè chờ đảo chuyển,
 *  hoặc chưa gán RTG) thì nêu mã lệnh đã tạo. */
export type PickupRtgLine =
  | { key: 'gateIn.result.pickupRtg'; params: { rtg: string } }
  | { key: 'gateIn.result.pickupNoRtg'; params: { order: string } }
  | { key: 'gateIn.result.pickupNoRtgNoOrder'; params: null }

export function pickupRtgLine(rtgCode: string | null, orderCode: string | null): PickupRtgLine {
  if (rtgCode) return { key: 'gateIn.result.pickupRtg', params: { rtg: rtgCode } }
  if (orderCode) return { key: 'gateIn.result.pickupNoRtg', params: { order: orderCode } }
  return { key: 'gateIn.result.pickupNoRtgNoOrder', params: null }
}

/** Nhãn trên block–bay của G3: hạ hàng "Báo tài xế chạy tới", lấy hàng "Lấy hàng tại". */
export function blockBayLabelKey(kind: TransactionKind): 'gateIn.result.blockBayLabel' | 'gateIn.result.pickupBlockBayLabel' {
  return isPickupKind(kind) ? 'gateIn.result.pickupBlockBayLabel' : 'gateIn.result.blockBayLabel'
}

/** Chip nguồn ô của G3: nhãn và icon (cùng tên icon với `SOURCE_ICONS` của hàng đợi). */
export interface PlacementSourceChip {
  labelKey: `gateIn.result.source.${PlacementSource}`
  icon: 'mip' | 'fallback' | 'pen'
}

const PLACEMENT_SOURCE_CHIPS: Record<PlacementSource, PlacementSourceChip> = {
  MIP: { labelKey: 'gateIn.result.source.MIP', icon: 'mip' },
  FALLBACK: { labelKey: 'gateIn.result.source.FALLBACK', icon: 'fallback' },
  MANUAL: { labelKey: 'gateIn.result.source.MANUAL', icon: 'pen' },
}

export function placementSourceChip(source: PlacementSource | null): PlacementSourceChip | null {
  return source === null ? null : PLACEMENT_SOURCE_CHIPS[source]
}

/** Nguồn Dự phòng: G3 thêm dải thông tin gọn "Đã dùng luật dự phòng". */
export function usedFallback(source: PlacementSource | null): boolean {
  return source === 'FALLBACK'
}
