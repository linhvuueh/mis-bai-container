// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/gate-in.test.ts,
// tests/unit/attention.test.ts) import file này.
import type { LaneAttemptKind, LaneAttemptStatus, LaneDirection, LaneRefOut, TruckVisitStatus } from '../../client/types.gen.ts'
import { isValidContainerNumber } from '../../lib/container-number.ts'
import { containerMatches, sealMatches, type VisitProblem } from './rules.ts'

// Luật thuần của "Lỗi ở làn cổng" trên G2 (story 5.5 phần B; UX-DR47, UX-DR28; EXPERIENCE.md G2 "Lỗi ở
// làn cổng", "Xe đang chờ"). Không gọi API, không đọc i18n: trả khóa dịch, tham số và hành động; màn dịch.
//
// - Tra lượt không gate-in được: một dải (`lookupBanner`) với câu theo lý do, loại dải (cảnh báo/chặn) và
//   các hành động ("Mở Chờ duyệt", "Xem lượt", "Lượt xe tiếp theo"). Lượt đã gate-in ghi giờ và làn vào
//   (`lanePhrase`: "Làn IN 3" → "làn IN 3"), thiếu phần nào thì bỏ phần đó. Lượt đã gate-out ghi giờ ra
//   khi có (story 5.8 phần B, câu chung với G4).
// - Đối chiếu lệch hồ sơ (`checkMismatch`): container hợp lệ mà khác hồ sơ (ưu tiên), hoặc seal khác hồ
//   sơ. Dải lệch (`mismatchBanner`) kèm chip ("Sai số container"/"Sai seal") và lối ra: "Cho xe chờ" (cả
//   hai), "Gỡ cảnh báo" có lý do (chỉ khi chỉ seal lệch). Lý do gỡ lưu trong nháp, gửi khi xác nhận
//   (`sealOverrideToSend`).
// - "Xe đang chờ": chip theo loại lần thử (`attemptKindChip`, dùng lại ở D1), thứ tự ổn định khi focus
//   đang ở trong danh sách (`stableWaitingOrder`). Dòng `RESOLVED` (xe lấy hàng bị giữ vừa vào cổng,
//   story 5.7 phần B; UX-DR50) là dòng thành công: chip "Đã gate-in" (làn OUT: "Đã gate-out", story 5.8
//   phần B), dòng phụ lệnh lấy ra, không có nút bỏ (`waitingRowView`). Dòng còn mở loại `PICKUP_NOT_DONE`
//   (làn OUT) cũng có dòng phụ lệnh lấy ra.
// - Xe lấy hàng bị giữ (`stage = HELD`, story 5.7 phần B; UX-DR47): dải chặn "Bị giữ · …" kèm "Cho xe
//   chờ" và "Mở container" (`heldBanner`).

// --- Tra lượt -----------------------------------------------------------------------------------

/** Hành động trong dải tra lượt. */
export type LookupAction = 'openPending' | 'viewVisit' | 'nextVisit'

export const LOOKUP_ACTION_KEYS = {
  openPending: 'gateIn.lookup.actions.openPending',
  viewVisit: 'gateIn.lookup.actions.viewVisit',
  nextVisit: 'gateIn.lookup.actions.next',
} as const satisfies Record<LookupAction, `gateIn.lookup.actions.${string}`>

/** Phần của lượt xe mà câu của dải đọc. */
export interface LookupFacts {
  code: string
  gated_in_at: string | null
  /** Giờ ra cổng (story 5.8 phần B); không có thì câu "đã gate-out" không ghi giờ. */
  gated_out_at?: string | null
  lane_in: Pick<LaneRefOut, 'label'> | null
  transaction: { reject_reason: string | null }
}

export interface LookupBanner {
  variant: 'warning' | 'blocked'
  key: `gateIn.lookup.${string}`
  params: Record<string, string>
  actions: LookupAction[]
}

/** "Làn IN 3" → "làn IN 3" (đứng giữa câu): chỉ viết thường chữ đầu. */
export function lanePhrase(label: string): string {
  const trimmed = label.trim()
  return trimmed === '' ? '' : trimmed.charAt(0).toLocaleLowerCase('vi') + trimmed.slice(1)
}

/** Câu kết thúc bằng một dấu chấm (lý do từ chối do người gõ, có thể đã có dấu câu). */
function sentence(text: string): string {
  const trimmed = text.trim()
  return /[.!?…]$/.test(trimmed) ? trimmed : `${trimmed}.`
}

/** Dải của bước Mã lượt khi lượt tra được mà không gate-in được ở G2 (UX-DR47). `formatTime` đổi giờ
 *  ISO thành "HH:MM" giờ Việt Nam (màn truyền `formatTime` của src/lib/format.ts). */
export function lookupBanner(problem: VisitProblem, visit: LookupFacts, formatTime: (iso: string) => string): LookupBanner {
  const code = visit.code
  switch (problem) {
    case 'closed':
      return { variant: 'blocked', key: 'gateIn.lookup.closed', params: { code }, actions: ['nextVisit'] }
    case 'notApproved':
      return { variant: 'warning', key: 'gateIn.lookup.notApproved', params: { code }, actions: ['openPending', 'nextVisit'] }
    case 'rejected': {
      const reason = visit.transaction.reject_reason?.trim() ?? ''
      return reason === ''
        ? { variant: 'blocked', key: 'gateIn.lookup.rejectedNoReason', params: { code }, actions: ['nextVisit'] }
        : { variant: 'blocked', key: 'gateIn.lookup.rejected', params: { code, reason: sentence(reason) }, actions: ['nextVisit'] }
    }
    case 'gatedIn': {
      const time = visit.gated_in_at ? formatTime(visit.gated_in_at) : null
      const lane = visit.lane_in ? lanePhrase(visit.lane_in.label) : ''
      const actions: LookupAction[] = ['viewVisit', 'nextVisit']
      if (time && lane) return { variant: 'warning', key: 'gateIn.lookup.gatedInAtLane', params: { code, time, lane }, actions }
      if (time) return { variant: 'warning', key: 'gateIn.lookup.gatedInAt', params: { code, time }, actions }
      if (lane) return { variant: 'warning', key: 'gateIn.lookup.gatedInLane', params: { code, lane }, actions }
      return { variant: 'warning', key: 'gateIn.lookup.gatedIn', params: { code }, actions }
    }
    case 'gatedOut': {
      // Câu chung với G4 ("LX-0457 đã gate-out lúc 11:52.", EXPERIENCE.md "Mã lượt đã dùng").
      const actions: LookupAction[] = ['viewVisit', 'nextVisit']
      if (visit.gated_out_at) {
        return { variant: 'warning', key: 'gateIn.lookup.gatedOutAt', params: { code, time: formatTime(visit.gated_out_at) }, actions }
      }
      return { variant: 'warning', key: 'gateIn.lookup.gatedOut', params: { code }, actions }
    }
  }
}

/** Có lỗi tra lượt (dải lượt không hợp lệ, hoặc mã không có) thì "Tra mã lượt" chờ tới khi mã đổi. Lỗi
 *  mạng/máy chủ thì tra lại được ngay; ô trống đã có câu riêng dưới ô. */
export function lookupBlocked(state: { problem: boolean; lookupError: 'required' | 'notFound' | 'error' | null }): boolean {
  return state.problem || state.lookupError === 'notFound'
}

/** Chip trạng thái lượt trong khối "Xem lượt" (nhãn `audit.truckVisitStatuses.*` như nhật ký, K3). */
export interface VisitStatusChip {
  variant: 'success' | 'pending' | 'in-progress' | 'released' | 'cancelled'
  labelKey: `audit.truckVisitStatuses.${TruckVisitStatus}`
}

const VISIT_STATUS_CHIPS: Record<TruckVisitStatus, VisitStatusChip> = {
  APPROVED: { variant: 'success', labelKey: 'audit.truckVisitStatuses.APPROVED' },
  GATE_IN_PENDING: { variant: 'pending', labelKey: 'audit.truckVisitStatuses.GATE_IN_PENDING' },
  GATED_IN: { variant: 'in-progress', labelKey: 'audit.truckVisitStatuses.GATED_IN' },
  GATED_OUT: { variant: 'released', labelKey: 'audit.truckVisitStatuses.GATED_OUT' },
  CLOSED: { variant: 'cancelled', labelKey: 'audit.truckVisitStatuses.CLOSED' },
}

export function visitStatusChip(status: TruckVisitStatus): VisitStatusChip {
  return VISIT_STATUS_CHIPS[status]
}

// --- Xe lấy hàng bị giữ ----------------------------------------------------------------------------

/** Hành động của dải "Bị giữ": "Cho xe chờ" (phía máy khách: lần thử HELD đã mở lúc xác nhận, chỉ về
 *  bước Mã lượt cho xe kế tiếp) và "Mở container" (G5 với số container của giao dịch). */
export type HeldAction = 'waitAtLane' | 'openContainer'

export interface HeldBanner {
  variant: 'blocked'
  key: 'gateIn.held.title'
  actions: HeldAction[]
  actionKeys: Record<HeldAction, 'gateIn.held.wait' | 'gateIn.held.openContainer'>
  /** Lý do nút chính chưa bấm được khi dải đang hiện. */
  blockedKey: 'gateIn.held.blocked'
  /** Tham số route G5 `/tra-cuu-container/$number`. */
  containerParams: { number: string }
}

/** Dải của bước Xác nhận khi xe lấy hàng bị giữ (`stage = HELD`): container chưa đủ điều kiện giao,
 *  chưa có lệnh lấy ra. */
export function heldBanner(containerNumber: string): HeldBanner {
  return {
    variant: 'blocked',
    key: 'gateIn.held.title',
    actions: ['waitAtLane', 'openContainer'],
    actionKeys: { waitAtLane: 'gateIn.held.wait', openContainer: 'gateIn.held.openContainer' },
    blockedKey: 'gateIn.held.blocked',
    containerParams: { number: containerNumber },
  }
}

// --- Đối chiếu lệch hồ sơ -------------------------------------------------------------------------

/** Lệch hồ sơ ở bước Đối chiếu. */
export type CheckMismatch = 'container' | 'seal'

/** Lệch nào chặn "Tiếp tục": số container đủ 11 ký tự đúng chữ số kiểm tra mà khác hồ sơ (ưu tiên khi cả
 *  hai cùng lệch), rồi seal khác hồ sơ (cùng luật "Khớp" của 5.4B). Không lệch: null. */
export function checkMismatch(
  entered: { container: string; seal: string },
  dossier: { container_number: string; seal_no: string | null },
): CheckMismatch | null {
  if (isValidContainerNumber(entered.container) && !containerMatches(entered.container, dossier.container_number)) return 'container'
  if (!sealMatches(entered.seal, dossier.seal_no)) return 'seal'
  return null
}

/** Lối ra của dải lệch (ngoài sửa ô). */
export type MismatchAction = 'hold' | 'override'

export interface MismatchBanner {
  key: 'gateIn.mismatch.container' | 'gateIn.mismatch.seal' | 'gateIn.mismatch.sealNone'
  params: Record<string, string>
  /** Chip cạnh ô lệch. */
  chipKey: 'gateIn.mismatch.containerChip' | 'gateIn.mismatch.sealChip'
  actions: MismatchAction[]
  /** Lý do "Tiếp tục" chưa đi được. */
  blockedKey: 'gateIn.mismatch.blocked' | 'gateIn.mismatch.blockedContainer'
}

export function mismatchBanner(
  mismatch: CheckMismatch,
  dossier: { container_number_display: string; seal_no: string | null },
): MismatchBanner {
  if (mismatch === 'container') {
    return {
      key: 'gateIn.mismatch.container',
      params: { container: dossier.container_number_display },
      chipKey: 'gateIn.mismatch.containerChip',
      actions: ['hold'],
      blockedKey: 'gateIn.mismatch.blockedContainer',
    }
  }
  const seal = dossier.seal_no?.trim() ?? ''
  return {
    key: seal === '' ? 'gateIn.mismatch.sealNone' : 'gateIn.mismatch.seal',
    params: seal === '' ? {} : { seal },
    chipKey: 'gateIn.mismatch.sealChip',
    actions: ['hold', 'override'],
    blockedKey: 'gateIn.mismatch.blocked',
  }
}

/** Đã gỡ cảnh báo sai seal (có lý do trong nháp) và lệch hiện tại đúng là chỉ seal. */
export function sealOverridden(mismatch: CheckMismatch | null, reason: string | null): boolean {
  return mismatch === 'seal' && reason !== null && reason.trim() !== ''
}

/** "Tiếp tục" của bước Đối chiếu bị lệch chặn: có lệch, trừ khi sai seal đã được gỡ cảnh báo. */
export function mismatchBlocks(mismatch: CheckMismatch | null, reason: string | null): boolean {
  return mismatch !== null && !sealOverridden(mismatch, reason)
}

/** `seal_override_reason` gửi khi xác nhận: lý do đã cắt khoảng trắng khi chỉ seal lệch, không thì null. */
export function sealOverrideToSend(mismatch: CheckMismatch | null, reason: string | null): string | null {
  return sealOverridden(mismatch, reason) ? reason!.trim() : null
}

// --- Lần thử ở làn ("Xe đang chờ", D1) ----------------------------------------------------------

/** Chip loại lần thử: mã lệch là cảnh báo; không còn ô, bị giữ là chặn; lệnh lấy ra chưa xong là chờ. */
export interface AttemptKindChip {
  variant: 'warning' | 'blocked' | 'pending'
  labelKey: `gateIn.attemptKinds.${LaneAttemptKind}`
}

const ATTEMPT_KIND_CHIPS: Record<LaneAttemptKind, AttemptKindChip> = {
  SEAL_MISMATCH: { variant: 'warning', labelKey: 'gateIn.attemptKinds.SEAL_MISMATCH' },
  CONTAINER_MISMATCH: { variant: 'warning', labelKey: 'gateIn.attemptKinds.CONTAINER_MISMATCH' },
  NO_FEASIBLE_SLOT: { variant: 'blocked', labelKey: 'gateIn.attemptKinds.NO_FEASIBLE_SLOT' },
  HELD: { variant: 'blocked', labelKey: 'gateIn.attemptKinds.HELD' },
  PICKUP_NOT_DONE: { variant: 'pending', labelKey: 'gateIn.attemptKinds.PICKUP_NOT_DONE' },
}

export function attemptKindChip(kind: LaneAttemptKind): AttemptKindChip {
  return ATTEMPT_KIND_CHIPS[kind]
}

/** Chip của một dòng "Xe đang chờ": theo loại lần thử, hoặc thành công khi lần thử đã `RESOLVED`. */
export interface WaitingChip {
  variant: AttemptKindChip['variant'] | 'success'
  labelKey: AttemptKindChip['labelKey'] | 'gateIn.waitingList.resolved' | 'gateOut.waitingList.resolved'
}

export interface WaitingRowView {
  chip: WaitingChip
  /** Dòng phụ "Lệnh lấy ra L-…" của dòng đã xong, hoặc dòng còn mở chờ lệnh lấy ra (`PICKUP_NOT_DONE`);
   *  không có lệnh hay dòng khác: null. */
  orderLine: { key: 'gateIn.waitingList.order'; params: { order: string } } | null
  /** Có nút "Bỏ khỏi danh sách" (chỉ dòng còn mở). */
  dismissible: boolean
  /** Có nút "Mở lượt" (chỉ dòng còn mở: dòng đã vào cổng mà mở lại chỉ ra dải "đã gate-in"). */
  openable: boolean
}

/** Cách hiện một dòng "Xe đang chờ". Dòng `RESOLVED` (UX-DR50: xe bị giữ vừa vào cổng khi container đủ
 *  điều kiện; làn OUT: xe vừa ra cổng, story 5.8 phần B): chip thành công "Đã gate-in" (`lane_direction`
 *  OUT: "Đã gate-out"; thiếu chiều làn thì như làn IN), dòng phụ lệnh lấy ra khi có `order_code`, không
 *  nút bỏ, không "Mở lượt". Dòng còn mở: chip theo loại lần thử ("Bị giữ" là chặn), có nút bỏ và "Mở
 *  lượt"; loại `PICKUP_NOT_DONE` có `order_code` thì thêm dòng phụ lệnh lấy ra. */
export function waitingRowView(row: {
  kind: LaneAttemptKind
  status: LaneAttemptStatus
  order_code: string | null
  lane_direction?: LaneDirection
}): WaitingRowView {
  const orderLine = row.order_code ? ({ key: 'gateIn.waitingList.order', params: { order: row.order_code } } as const) : null
  if (row.status === 'RESOLVED') {
    return {
      chip: {
        variant: 'success',
        labelKey: row.lane_direction === 'OUT' ? 'gateOut.waitingList.resolved' : 'gateIn.waitingList.resolved',
      },
      orderLine,
      dismissible: false,
      openable: false,
    }
  }
  return {
    chip: attemptKindChip(row.kind),
    orderLine: row.kind === 'PICKUP_NOT_DONE' ? orderLine : null,
    dismissible: true,
    openable: true,
  }
}

/** Thứ tự dòng của "Xe đang chờ" (UX-DR28). Không giữ (`holding` false): đúng thứ tự máy chủ. Đang giữ
 *  (focus ở trong danh sách): dòng đang hiện giữ nguyên chỗ, dòng đã đi bị bỏ, dòng mới thêm vào cuối
 *  (theo thứ tự máy chủ). */
export function stableWaitingOrder<T extends { id: number }>(shownIds: readonly number[], incoming: readonly T[], holding: boolean): T[] {
  if (!holding) return [...incoming]
  const byId = new Map(incoming.map((row) => [row.id, row]))
  const kept = shownIds.flatMap((id) => {
    const row = byId.get(id)
    return row ? [row] : []
  })
  const shown = new Set(shownIds)
  return [...kept, ...incoming.filter((row) => !shown.has(row.id))]
}

/** Cùng các id theo cùng thứ tự. */
export function sameIds(a: readonly number[], b: readonly number[]): boolean {
  return a.length === b.length && a.every((id, index) => id === b[index])
}
