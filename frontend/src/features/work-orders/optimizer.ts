// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/optimizer.test.ts) import file này.
import type {
  JobStatus,
  JobViolationOut,
  OptimizerInfoOut,
  ReasonKind,
  SuggestionSource,
  TargetSource,
} from '../../client/types.gen.ts'
import { sourceChip, type SourceChip } from './queue.ts'

// Luật thuần của "Chi tiết tối ưu" (story 7.3 phần B): D5 (hàng đợi, vùng mở rộng theo dòng) và D3 (chi
// tiết kế hoạch tàu, dòng phụ cạnh chip nguồn và dòng job ở đầu trang). Máy chủ phân loại lý do
// (`reason_kind`, mis/optimization/rules/outcome.py); ở đây chỉ chọn câu theo loại, ghép danh sách HC và
// ánh xạ nguồn cuối cùng sang chip nguồn sẵn có của D5.

/** Khóa dịch của câu lý do. `MIP_REJECTED` không có vi phạm (bị loại lúc áp dụng) dùng câu riêng. */
export type ReasonSentenceKey = `optimizer.reasons.${ReasonKind}` | 'optimizer.reasons.MIP_REJECTED_AT_APPLY'

export interface ReasonSentence {
  key: ReasonSentenceKey
  /** Tham số của câu (`FAILED`: lý do của bộ tối ưu); null khi câu không có tham số. */
  params: { reason: string } | null
}

/** Câu lý do theo `reason_kind`. `noReason`: chữ thay cho lý do khi bộ tối ưu báo lỗi mà không có lý do. */
export function reasonSentence(
  info: Pick<OptimizerInfoOut, 'reason_kind' | 'hc_violations' | 'fail_reason'>,
  noReason: string,
): ReasonSentence {
  if (info.reason_kind === 'MIP_REJECTED' && info.hc_violations.length === 0) {
    return { key: 'optimizer.reasons.MIP_REJECTED_AT_APPLY', params: null }
  }
  if (info.reason_kind === 'FAILED') {
    const reason = info.fail_reason?.trim()
    return { key: 'optimizer.reasons.FAILED', params: { reason: reason ? reason : noReason } }
  }
  return { key: `optimizer.reasons.${info.reason_kind}`, params: null }
}

/** Mỗi vi phạm một dòng "HC-1 — câu", đúng thứ tự máy chủ trả. */
export function violationLines(violations: readonly JobViolationOut[]): string[] {
  return violations.map((violation) => `${violation.code} — ${violation.message}`)
}

/** Nguồn cuối cùng (nguồn gợi ý) -> nguồn ô đích, để dùng chip nguồn sẵn có (`sourceChip` của queue.ts). */
const TARGET_SOURCES: Record<SuggestionSource, TargetSource> = {
  MIP: 'SUGGESTION',
  FALLBACK: 'FALLBACK',
  MANUAL: 'MANUAL',
}

/** Chip "Nguồn cuối cùng": cùng nhãn và icon với chip nguồn của D5 (MIP · Dự phòng · Thủ công); null
 *  khi chưa có nguồn. */
export function finalSourceChip(source: SuggestionSource | null): SourceChip | null {
  return source === null ? null : sourceChip(TARGET_SOURCES[source])
}

/** Lý do có dòng phụ ở D3 (cạnh chip nguồn): bộ tối ưu không đóng góp ô cho dòng này. */
const ROW_NOTE_KINDS: ReadonlySet<ReasonKind> = new Set(['MIP_REJECTED', 'NO_MIP_RESULT', 'LATE', 'FAILED', 'EXPIRED'])

export type RowNote =
  | { kind: 'rejected'; codes: string; lines: string[] }
  | {
      kind: 'text'
      key: `optimizer.short.${Exclude<ReasonKind, 'MIP_ACCEPTED' | 'PENDING' | 'MIP_REJECTED' | 'MANUAL_OVERRIDE'>}` | 'optimizer.short.MIP_REJECTED_AT_APPLY'
    }

/** Dòng phụ của một dòng D3: null khi không cần (`MIP_ACCEPTED`, `PENDING`, `MANUAL_OVERRIDE` — chip nguồn
 *  đã ghi Thủ công —, dòng không qua bộ tối ưu).
 *  `MIP_REJECTED` có vi phạm: các mã HC (không trùng, theo thứ tự) và câu đầy đủ từng dòng. */
export function rowNote(info: OptimizerInfoOut | null | undefined): RowNote | null {
  if (!info || !ROW_NOTE_KINDS.has(info.reason_kind)) return null
  if (info.reason_kind === 'MIP_REJECTED') {
    if (info.hc_violations.length === 0) return { kind: 'text', key: 'optimizer.short.MIP_REJECTED_AT_APPLY' }
    const codes = [...new Set(info.hc_violations.map((violation) => violation.code))].join(', ')
    return { kind: 'rejected', codes, lines: violationLines(info.hc_violations) }
  }
  return { kind: 'text', key: `optimizer.short.${info.reason_kind as 'NO_MIP_RESULT' | 'LATE' | 'FAILED' | 'EXPIRED'}` }
}

/** Khóa dịch nhãn trạng thái job ("Đã có kết quả", "Hết hạn"…). */
export function jobStatusKey(status: JobStatus): `optimizer.status.${JobStatus}` {
  return `optimizer.status.${status}`
}

/** id của vùng "Chi tiết tối ưu" dưới một dòng D5 (`aria-controls`) và của nút mở nó. */
export function optimizerPanelId(orderId: number): string {
  return `lenh-${orderId}-toi-uu`
}

export function optimizerOpenerId(orderId: number): string {
  return `lenh-${orderId}-toi-uu-nut`
}

/** Bật/tắt một dòng trong tập các dòng đang mở "Chi tiết tối ưu" (trả tập mới). */
export function toggleExpanded(open: ReadonlySet<number>, orderId: number): Set<number> {
  const next = new Set(open)
  if (next.has(orderId)) next.delete(orderId)
  else next.add(orderId)
  return next
}
