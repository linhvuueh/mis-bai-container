// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/gate-out.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type {
  GateOutBlockerCode,
  GateOutConfirmIn,
  GateOutStatusOut,
  TransactionKind,
  TruckVisitStatus,
} from '../../client/types.gen.ts'
import { isValidContainerNumber } from '../../lib/container-number.ts'
import { containerMatches, isPickupKind, normalizeSeal } from '../gate-in/rules.ts'
import { PLATE_OVERRIDE_FIELD } from '../gate-photos/rules.ts'

// Luật thuần của G4 · Ra cổng (story 5.8 phần B; FR-07, FR-08, UX-DR47, UX-DR48; EXPERIENCE.md G4, "Lỗi ở
// làn cổng", UJ-2b). Không gọi API, không đọc i18n: trả khóa dịch, tham số và hành động; màn dịch. Câu của
// máy chủ (409 TRUCK_VISIT_NOT_OPEN, điều chặn `blocker`) hiện nguyên văn.
//
// - Tra mã lượt (GET …/gate-out): lượt `GATED_IN` vào bước Đối chiếu; lượt `GATED_OUT` là dải "đã
//   gate-out lúc HH:MM" (`lookupOutcome`, `gatedOutBanner`); 409 `TRUCK_VISIT_NOT_OPEN` ("chưa gate-in")
//   là dải với câu máy chủ, kèm "Lượt xe tiếp theo" và "Đổi làn" (`notGatedInBanner`).
// - Hồ sơ: "Gate-in 09:38 · làn IN 3" (`gatedInLine`), chip điều kiện giao (`deliverChip`), lệnh lấy ra
//   (`orderLine`).
// - Đối chiếu: biển số so với lúc gate-in như máy chủ (mis/gate/rules/gate_out.py `_plate_key`: bỏ khoảng
//   trắng, `-`, `.`, viết hoa); lượt lấy hàng thêm số container (so với giao dịch) và seal (so với seal
//   của container; container không có seal thì nhận mọi seal) (`checkChips`, `checkProblems`).
// - Điều chặn (`blocker` của GET, hoặc 409 `PICKUP_NOT_DONE`/`CONTAINER_HELD` lúc xác nhận): dải theo mã
//   (`blockerBanner`), nút chính chờ.
// - Xác nhận: body theo loại (`confirmBody`), lỗi máy chủ đưa về bước nào (`confirmErrorRoute`).

/** Route của G4 (cũng là route của nháp form và nháp ảnh). */
export const GATE_OUT_PATH = '/ra-cong'

// --- Tra mã lượt --------------------------------------------------------------------------------

/** Lượt tra được: `GATED_IN` thì gate-out được; `GATED_OUT` thì đã ra cổng (máy chủ trả 200). */
export function lookupOutcome(status: TruckVisitStatus): 'ok' | 'gatedOut' {
  return status === 'GATED_OUT' ? 'gatedOut' : 'ok'
}

/** Hành động trong dải tra lượt của G4. */
export type GateOutLookupAction = 'nextVisit' | 'changeLane'

export const GATE_OUT_LOOKUP_ACTION_KEYS = {
  nextVisit: 'gateIn.lookup.actions.next',
  changeLane: 'gateLane.change',
} as const satisfies Record<GateOutLookupAction, string>

/** Dải cảnh báo của bước Mã lượt: câu theo khóa (`key`) hoặc câu máy chủ nguyên văn (`message`). */
export type GateOutLookupBanner =
  | {
      key: 'gateIn.lookup.gatedOutAt' | 'gateIn.lookup.gatedOut'
      params: Record<string, string>
      message: null
      actions: GateOutLookupAction[]
    }
  | { key: null; params: null; message: string; actions: GateOutLookupAction[] }

/** Lượt đã gate-out (GET trả 200 `GATED_OUT`): "LX-0457 đã gate-out lúc 11:52." (giờ Việt Nam qua
 *  `formatTime`; câu chung với G2, `gateIn.lookup.*`); thiếu giờ ra thì không ghi giờ. */
export function gatedOutBanner(code: string, gatedOutAt: string | null, formatTime: (iso: string) => string): GateOutLookupBanner {
  return gatedOutAt
    ? { key: 'gateIn.lookup.gatedOutAt', params: { code, time: formatTime(gatedOutAt) }, message: null, actions: ['nextVisit'] }
    : { key: 'gateIn.lookup.gatedOut', params: { code }, message: null, actions: ['nextVisit'] }
}

/** Lượt chưa vào cổng (GET 409 `TRUCK_VISIT_NOT_OPEN`, "LX-… chưa gate-in. Xe cần vào làn IN trước."):
 *  câu máy chủ nguyên văn, kèm "Lượt xe tiếp theo" và "Đổi làn" (GATE chọn nhầm làn đầu ca). GET của G4 chỉ
 *  trả 409 này cho lượt chưa gate-in (lượt đã ra cổng vẫn 200). */
export function notGatedInBanner(message: string): GateOutLookupBanner {
  return { key: null, params: null, message, actions: ['nextVisit', 'changeLane'] }
}

// --- Hồ sơ --------------------------------------------------------------------------------------

/** "IN-3" → "IN 3" (đứng sau chữ "làn" của câu dịch). Mã lạ thì giữ nguyên. */
export function laneCodeLabel(code: string): string {
  const trimmed = code.trim()
  return /^[A-Z]+-\d+$/.test(trimmed) ? trimmed.replace('-', ' ') : trimmed
}

export type GatedInLine =
  | { key: 'gateOut.profile.gatedInAtLane'; params: { time: string; lane: string } }
  | { key: 'gateOut.profile.gatedInAt'; params: { time: string } }
  | { key: 'gateOut.profile.gatedInLane'; params: { lane: string } }

/** Dòng "Gate-in 09:38 · làn IN 3" của hồ sơ (giờ Việt Nam qua `formatTime`); thiếu phần nào thì bỏ phần
 *  đó, thiếu cả hai thì null. */
export function gatedInLine(
  facts: Pick<GateOutStatusOut, 'gated_in_at' | 'lane_in'>,
  formatTime: (iso: string) => string,
): GatedInLine | null {
  const time = facts.gated_in_at ? formatTime(facts.gated_in_at) : null
  const lane = facts.lane_in ? laneCodeLabel(facts.lane_in) : ''
  if (time && lane) return { key: 'gateOut.profile.gatedInAtLane', params: { time, lane } }
  if (time) return { key: 'gateOut.profile.gatedInAt', params: { time } }
  if (lane) return { key: 'gateOut.profile.gatedInLane', params: { lane } }
  return null
}

export type DeliverChip =
  | { variant: 'success'; labelKey: 'gateOut.profile.deliverOk'; reasons: null }
  | { variant: 'blocked'; labelKey: 'gateOut.profile.held'; reasons: string | null }

/** Chip điều kiện giao của container (xe lấy hàng): "Đủ điều kiện giao", hoặc "Bị giữ" kèm các lý do của
 *  máy chủ (nối bằng dấu cách). Xe hạ hàng không chở container ra: null (không có chip). */
export function deliverChip(facts: Pick<GateOutStatusOut, 'kind' | 'deliver_ok' | 'deliver_reasons'>): DeliverChip | null {
  if (!isPickupKind(facts.kind)) return null
  if (facts.deliver_ok) return { variant: 'success', labelKey: 'gateOut.profile.deliverOk', reasons: null }
  const reasons = facts.deliver_reasons.map((reason) => reason.trim()).filter((reason) => reason !== '')
  return { variant: 'blocked', labelKey: 'gateOut.profile.held', reasons: reasons.length > 0 ? reasons.join(' ') : null }
}

export type OrderLine =
  | { key: 'gateOut.profile.orderDone' | 'gateOut.profile.orderNotDone'; params: { order: string } }
  | { key: 'gateOut.profile.noOrder'; params: null }

/** Dòng lệnh lấy ra của xe lấy hàng: "Lệnh lấy ra L-1302 · Xong" / "… · Chưa xong"; chưa có lệnh thì
 *  "Chưa có lệnh lấy ra". Xe hạ hàng: null. */
export function orderLine(facts: Pick<GateOutStatusOut, 'kind' | 'order_code' | 'order_done'>): OrderLine | null {
  if (!isPickupKind(facts.kind)) return null
  if (!facts.order_code) return { key: 'gateOut.profile.noOrder', params: null }
  return { key: facts.order_done ? 'gateOut.profile.orderDone' : 'gateOut.profile.orderNotDone', params: { order: facts.order_code } }
}

// --- Đối chiếu ----------------------------------------------------------------------------------

/** Các ô của bước Đối chiếu (seal tách hai ô hay một ô như G2: gate-in/rules.ts `sealMode`). */
export interface GateOutEntry {
  plate: string
  /** Số container đã chuẩn hóa (giá trị của `ContainerNumberInput`). */
  container: string
  sealPrefix: string
  sealNumber: string
  sealText: string
}

export const EMPTY_GATE_OUT_ENTRY: GateOutEntry = { plate: '', container: '', sealPrefix: '', sealNumber: '', sealText: '' }

/** Trường của bước Đối chiếu, theo tên trường của body xác nhận (lỗi `fields` của máy chủ dùng tên này). */
export type GateOutField = 'plate_no' | 'container_number' | 'seal_no'

export const GATE_OUT_FIELDS: readonly GateOutField[] = ['plate_no', 'container_number', 'seal_no']

/** Biển số để so, như máy chủ: NFC, viết hoa, bỏ khoảng trắng, `-`, `.` ("51C-123.45", "51c 12345" là một
 *  biển). Chỉ để so; dạng gửi đi giữ nguyên chữ đã nhập. */
export function plateKey(raw: string): string {
  return raw.normalize('NFC').toUpperCase().replace(/[\s.-]+/g, '')
}

/** Biển số nhập khớp biển số lúc gate-in; ô trống không khớp. */
export function plateMatches(entered: string, plateIn: string): boolean {
  const key = plateKey(entered)
  return key !== '' && key === plateKey(plateIn)
}

/** Seal nhập được nhận: container không có seal thì mọi seal (kể cả trống); có seal thì phải khớp (bỏ khoảng
 *  trắng, viết hoa), như máy chủ. */
export function sealAccepted(entered: string, expectedSeal: string): boolean {
  const expected = normalizeSeal(expectedSeal)
  return expected === '' || normalizeSeal(entered) === expected
}

/** Phần hồ sơ mà phần đối chiếu đọc. */
export type CheckFacts = Pick<GateOutStatusOut, 'kind' | 'plate_no_in' | 'container_number' | 'expected_seal'>

export type CheckChip = 'match' | 'mismatch'

/** Chip cạnh từng ô: "Khớp" hay lệch, chỉ khi ô đã có giá trị so được (biển số không trống, số container đủ
 *  11 ký tự đúng chữ số kiểm tra, seal không trống và container có seal). Xe hạ hàng chỉ có biển số. */
export function checkChips(entry: Pick<GateOutEntry, 'plate' | 'container'>, seal: string, facts: CheckFacts): Partial<Record<GateOutField, CheckChip>> {
  const chips: Partial<Record<GateOutField, CheckChip>> = {}
  if (plateKey(entry.plate) !== '') chips.plate_no = plateMatches(entry.plate, facts.plate_no_in) ? 'match' : 'mismatch'
  if (!isPickupKind(facts.kind)) return chips
  if (isValidContainerNumber(entry.container)) {
    chips.container_number = containerMatches(entry.container, facts.container_number) ? 'match' : 'mismatch'
  }
  if (normalizeSeal(seal) !== '' && normalizeSeal(facts.expected_seal) !== '') {
    chips.seal_no = sealAccepted(seal, facts.expected_seal) ? 'match' : 'mismatch'
  }
  return chips
}

/** Các ô đang lệch hồ sơ (theo thứ tự `GATE_OUT_FIELDS`). */
export function mismatchedFields(chips: Partial<Record<GateOutField, CheckChip>>): GateOutField[] {
  return GATE_OUT_FIELDS.filter((field) => chips[field] === 'mismatch')
}

/** Lỗi ở máy khách của bước Đối chiếu: ô bắt buộc trống, số container sai dạng. */
export type CheckProblem = 'required' | 'containerInvalid'

/** Lỗi theo ô; rỗng thì chỉ còn xét lệch. Biển số bắt buộc (chỉ có dấu phân cách cũng là trống). Xe lấy hàng: số container bắt buộc, đủ 11 ký
 *  tự đúng chữ số kiểm tra; seal bắt buộc khi container có seal (máy chủ so seal với seal của container). */
export function checkProblems(entry: Pick<GateOutEntry, 'plate' | 'container'>, seal: string, facts: Pick<CheckFacts, 'kind' | 'expected_seal'>): Partial<Record<GateOutField, CheckProblem>> {
  const problems: Partial<Record<GateOutField, CheckProblem>> = {}
  if (plateKey(entry.plate) === '') problems.plate_no = 'required'
  if (!isPickupKind(facts.kind)) return problems
  if (entry.container === '') problems.container_number = 'required'
  else if (!isValidContainerNumber(entry.container)) problems.container_number = 'containerInvalid'
  if (normalizeSeal(facts.expected_seal) !== '' && normalizeSeal(seal) === '') problems.seal_no = 'required'
  return problems
}

/** Bước Đối chiếu đi tiếp được: không lỗi ô, không ô nào lệch. */
export function canLeaveCheck(entry: Pick<GateOutEntry, 'plate' | 'container'>, seal: string, facts: CheckFacts): boolean {
  return Object.keys(checkProblems(entry, seal, facts)).length === 0 && mismatchedFields(checkChips(entry, seal, facts)).length === 0
}

/** Body của "Xác nhận gate-out". Hạ hàng: biển số và ảnh (máy chủ bỏ qua số container, seal; không gửi).
 *  Lấy hàng: thêm số container và seal (trống: null). */
export function confirmBody(
  kind: TransactionKind,
  entry: Pick<GateOutEntry, 'plate' | 'container'>,
  seal: string,
  photoIds: readonly number[],
): GateOutConfirmIn {
  const common = { plate_no: entry.plate.trim(), photo_ids: [...photoIds] }
  if (!isPickupKind(kind)) return common
  return { ...common, container_number: entry.container, seal_no: seal === '' ? null : seal }
}

/** Lỗi theo trường của máy chủ (`fields` của 409/422) gắn vào ô của bước Đối chiếu; trường khác bỏ qua. */
export function serverCheckErrors(fields: Record<string, string[]>): Partial<Record<GateOutField, string>> {
  const errors: Partial<Record<GateOutField, string>> = {}
  for (const field of GATE_OUT_FIELDS) {
    const messages = fields[field]
    if (messages && messages.length > 0) errors[field] = messages.join(' ')
  }
  return errors
}

// --- Điều chặn ----------------------------------------------------------------------------------

const BLOCKER_CODES: readonly string[] = ['PICKUP_NOT_DONE', 'CONTAINER_HELD'] satisfies GateOutBlockerCode[]

/** Mã lỗi 409 lúc xác nhận là một điều chặn (cùng mã với `blocker.code` của GET). */
export function isBlockerCode(code: string): code is GateOutBlockerCode {
  return BLOCKER_CODES.includes(code)
}

/** Hành động của dải chặn: "Cho xe chờ" (POST …/gate-out/hold), "Lượt xe tiếp theo", "Mở container" (G5). */
export type BlockerAction = 'waitAtLane' | 'nextVisit' | 'openContainer'

export const BLOCKER_ACTION_KEYS = {
  waitAtLane: 'gateIn.held.wait',
  nextVisit: 'gateIn.lookup.actions.next',
  openContainer: 'gateIn.held.openContainer',
} as const satisfies Record<BlockerAction, string>

export interface BlockerBanner {
  variant: 'warning' | 'blocked'
  actions: BlockerAction[]
  /** Lý do nút chính chưa bấm được khi dải đang hiện. */
  blockedKey: 'gateOut.blocker.pickupBlocked' | 'gateOut.blocker.heldBlocked'
}

/** Dải chặn theo mã (UX-DR47, câu là câu máy chủ): lệnh lấy ra chưa xong là cảnh báo kèm "Cho xe chờ" và
 *  "Lượt xe tiếp theo"; bị giữ là dải chặn kèm "Cho xe chờ" và "Mở container". */
export function blockerBanner(code: GateOutBlockerCode): BlockerBanner {
  return code === 'PICKUP_NOT_DONE'
    ? { variant: 'warning', actions: ['waitAtLane', 'nextVisit'], blockedKey: 'gateOut.blocker.pickupBlocked' }
    : { variant: 'blocked', actions: ['waitAtLane', 'openContainer'], blockedKey: 'gateOut.blocker.heldBlocked' }
}

// --- Xác nhận -----------------------------------------------------------------------------------

/** Lỗi xác nhận đưa màn về đâu: điều chặn (dải chặn, ở lại bước); bước Đối chiếu (lệch hay sai dạng ở ô);
 *  bước Ảnh (thiếu ảnh mới, ảnh không cho thấy biển số đã nhập, lý do cho qua không được nhận); còn lại dải lỗi chung ở bước hiện tại. */
export type ConfirmErrorRoute = 'blocker' | 'check' | 'photos' | 'banner'

export function confirmErrorRoute(error: { code: string; fields: Record<string, string[]> }): ConfirmErrorRoute {
  if (isBlockerCode(error.code)) return 'blocker'
  if (error.code === 'GATE_OUT_MISMATCH') return 'check'
  if (error.code === 'PHOTO_REQUIRED' || error.code === 'PLATE_NOT_VERIFIED' || PLATE_OVERRIDE_FIELD in error.fields) return 'photos'
  if (error.code === 'VALIDATION_ERROR' && Object.keys(serverCheckErrors(error.fields)).length > 0) return 'check'
  return 'banner'
}

/** Tiêu đề dải thành công: "Đã gate-out · LX-0512 · 10:52" (giờ ra cổng, giờ Việt Nam). */
export function successTitle(result: { code: string; gated_out_at: string }, formatTime: (iso: string) => string): {
  key: 'gateOut.result.title'
  params: { code: string; time: string }
} {
  return { key: 'gateOut.result.title', params: { code: result.code, time: formatTime(result.gated_out_at) } }
}
