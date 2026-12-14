// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/truck-visits.test.ts, tsconfig.node.json
// không có alias `@/`) import file này.
import type {
  TransactionKind,
  TransactionOut,
  TransactionVisitOut,
  TruckVisitStatus,
} from '../../client/types.gen.ts'
import { appDay } from '../../lib/app-time.ts'
import { dwellText, type DwellText } from '../../lib/dwell.ts'

// Luật hiển thị của K3 · Lượt xe (FR-08, story 3.3, story 5.8 phần C), hàm thuần. "Bị giữ" và lý do chỉ
// đọc từ `container_condition` của máy chủ (`containers.rules`); ở đây chỉ chọn dòng nào hiện chip đó.
// Trạng thái gate (đã vào cổng, đã ra cổng, block–bay cần tới) đọc từ dữ liệu lượt của máy chủ
// (`TransactionOut.visit`, hoặc chính `TruckVisitOut` ở trang một lượt). Không đọc i18n: trả khóa dịch và
// tham số, màn dịch.

/** Loại giao dịch lấy container ra khỏi bãi: "Bị giữ" cản xe lấy được hàng. */
const PICKUP_KINDS: readonly TransactionKind[] = ['IMPORT_PICKUP', 'EMPTY_PICKUP']

/** Dòng hiện `chip-blocked` "Bị giữ" kèm lý do: lấy hàng nhập hoặc lấy rỗng, chưa bị từ chối, và máy
 *  chủ báo container đang bị giữ. Hạ hàng (container chưa vào bãi) và giao dịch đã từ chối không
 *  hiện. Xe đã gate-in vẫn hiện (xe chờ ở cổng vì container bị giữ); xe đã gate-out thì không
 *  (container đã rời cảng). */
export function showsHold(
  transaction: Pick<TransactionOut, 'kind' | 'status' | 'container_condition'>,
  visitStatus?: TruckVisitStatus | null,
): boolean {
  return (
    PICKUP_KINDS.includes(transaction.kind) &&
    transaction.status !== 'REJECTED' &&
    transaction.status !== 'CLOSED' &&
    visitStatus !== 'GATED_OUT' &&
    visitStatus !== 'CLOSED' &&
    transaction.container_condition.held
  )
}

/** Dữ liệu lượt mà khối trạng thái cần (cùng hình `TransactionVisitOut`). */
export type GateFacts = Pick<TransactionVisitOut, 'status' | 'gated_in_at' | 'gated_out_at' | 'slot'>

/** Định dạng giờ theo giờ Việt Nam (src/lib/format.ts), truyền vào để test được. */
export interface GateFormatters {
  /** "14:05" (`formatTime`). */
  time: (iso: string) => string
  /** "14:05 15/11" (`formatShortDateTime`). */
  shortDateTime: (iso: string) => string
}

/** Chữ của chip gate: kèm giờ ("Đã gate-in · 09:38"), hoặc không giờ khi máy chủ thiếu giờ (`values` rỗng). */
export interface GateChipText {
  key: 'truckVisits.gate.gatedInAt' | 'truckVisits.gate.gatedOutAt' | 'truckVisits.gate.gatedIn' | 'truckVisits.gate.gatedOut'
  values: { time?: string }
}

export type GateView =
  /** Chưa vào cổng (chưa có lượt, APPROVED, GATE_IN_PENDING): giữ chip giao dịch như story 3.3. */
  | { state: 'none' }
  | {
      state: 'gatedIn'
      /** `chip-in-progress` "Đã gate-in · 09:38". */
      chip: GateChipText
      /** "F5 – bay 31", cỡ `field-key`; null khi máy chủ không báo ô. */
      blockBay: { key: 'truckVisits.gate.blockBay'; values: { block: string; bay: number } } | null
      /** Lượt lấy hàng không còn ô (container đã nhấc lên xe), không bị giữ: "Container đã lên xe, xe chờ
       *  ra cổng.". */
      note: { key: 'truckVisits.gate.onTruck' } | null
    }
  | {
      state: 'gatedOut'
      /** `chip-success` "Đã gate-out · 10:52". */
      chip: GateChipText
      /** "Thời gian trong cảng: …" (khóa dùng chung với G4); null khi không tính được (thiếu giờ vào). */
      dwell: { key: 'gateOut.result.dwell'; duration: DwellText } | null
    }

/** Giờ của chip: "14:05" nếu cùng ngày (giờ Việt Nam) với `now`, khác ngày thì "14:05 15/11". */
export function gateTime(iso: string, now: number, format: GateFormatters): string | null {
  const day = appDay(Date.parse(iso))
  if (day === null) return null
  return day === appDay(now) ? format.time(iso) : format.shortDateTime(iso)
}

function chipText(
  iso: string | null,
  now: number,
  format: GateFormatters,
  withTime: 'truckVisits.gate.gatedInAt' | 'truckVisits.gate.gatedOutAt',
  without: 'truckVisits.gate.gatedIn' | 'truckVisits.gate.gatedOut',
): GateChipText {
  const time = iso ? gateTime(iso, now, format) : null
  return time === null ? { key: without, values: {} } : { key: withTime, values: { time } }
}

/** Trạng thái gate của một dòng K3 (story 5.8 phần C). `visit` null hoặc thiếu (chưa có lượt): `none`.
 *  `held` là `showsHold` của dòng: container bị giữ thì không báo "đã lên xe" cạnh chip "Bị giữ". */
export function gateView(
  kind: TransactionKind,
  visit: GateFacts | null | undefined,
  now: number,
  format: GateFormatters,
  held = false,
): GateView {
  if (!visit) return { state: 'none' }

  if (visit.status === 'GATED_IN') {
    const slot = visit.slot ?? null
    return {
      state: 'gatedIn',
      chip: chipText(visit.gated_in_at, now, format, 'truckVisits.gate.gatedInAt', 'truckVisits.gate.gatedIn'),
      blockBay: slot ? { key: 'truckVisits.gate.blockBay', values: { block: slot.block_code, bay: slot.bay } } : null,
      note: !slot && !held && PICKUP_KINDS.includes(kind) ? { key: 'truckVisits.gate.onTruck' } : null,
    }
  }

  if (visit.status === 'GATED_OUT') {
    const duration = dwellText(visit.gated_in_at, visit.gated_out_at)
    return {
      state: 'gatedOut',
      chip: chipText(visit.gated_out_at, now, format, 'truckVisits.gate.gatedOutAt', 'truckVisits.gate.gatedOut'),
      dwell: duration ? { key: 'gateOut.result.dwell', duration } : null,
    }
  }

  return { state: 'none' }
}
