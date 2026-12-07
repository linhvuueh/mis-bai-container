// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/dashboard.test.ts,
// tsconfig.node.json không có alias `@/`) import file này.
import type { HourBucketOut, KpiCode, KpiOut, OrderStatus } from '../../client/types.gen.ts'
// Luật hiển thị thuần của S1 · Dashboard vận hành (story 8.2; FR-19, UX-DR64). Không tính KPI: mọi giá
// trị KPI là của máy chủ (`reporting.services.all_kpis`, cùng hàm với S2). Ở đây chỉ ghép thẻ hôm nay
// với hôm qua, tính chênh lệch hiển thị giữa hai số máy chủ đã làm tròn 0,1, và dựng dòng cho biểu đồ
// "Nâng hạ theo giờ" và bảng của nó. Không đọc i18n: trả khóa và tham số, màn dịch.

/** KPI là ảnh chụp hiện tại, không có kỳ so sánh hôm qua. */
export const SNAPSHOT_KPIS: readonly KpiCode[] = ['ORDERS_BY_STATUS']

/** KPI đơn vị phần trăm: chênh lệch tính bằng điểm phần trăm. */
const PERCENT_KPIS: readonly KpiCode[] = ['RESHUFFLE_RATE', 'YARD_FILL']

export type DeltaDirection = 'up' | 'down' | 'same'

export interface KpiDelta {
  direction: DeltaDirection
  /** Độ lớn chênh lệch (không dấu), một chữ số thập phân. */
  amount: number
  /** Chênh lệch tính bằng điểm phần trăm (KPI tỷ lệ), không thì theo đơn vị của KPI. */
  points: boolean
}

/** Chênh lệch hôm nay so với hôm qua của một KPI; null khi một trong hai chưa có mẫu. Tính theo phần
 *  mười (hai số máy chủ đã làm tròn 0,1), nên không có sai số dấu phẩy động (1,3 − 1,1 = 0,2). */
export function kpiDelta(code: KpiCode, today: number | null, yesterday: number | null): KpiDelta | null {
  if (today === null || yesterday === null) return null
  const tenths = Math.round(today * 10) - Math.round(yesterday * 10)
  return {
    direction: tenths > 0 ? 'up' : tenths < 0 ? 'down' : 'same',
    amount: Math.abs(tenths) / 10,
    points: PERCENT_KPIS.includes(code),
  }
}

/** Mũi tên chữ của chênh lệch (đi kèm chữ, không mang màu trạng thái). */
export const DELTA_ARROWS: Record<DeltaDirection, string> = { up: '▲', down: '▼', same: '=' }

/** Dấu trước độ lớn: "+" khi tăng, "−" (dấu trừ U+2212) khi giảm, không có khi bằng. */
export function deltaSign(direction: DeltaDirection): string {
  return direction === 'up' ? '+' : direction === 'down' ? '−' : ''
}

export interface KpiCard {
  today: KpiOut
  /** KPI cùng mã của cả ngày hôm qua; null khi máy chủ không trả. */
  yesterday: KpiOut | null
  delta: KpiDelta | null
}

/** Một thẻ cho mỗi KPI hôm nay có kỳ so sánh, theo thứ tự máy chủ trả, ghép với KPI cùng mã của hôm qua.
 *  KPI ảnh chụp (`SNAPSHOT_KPIS`, số lệnh theo trạng thái) không thành thẻ: màn có khối riêng cho nó. */
export function kpiCards(today: readonly KpiOut[], yesterday: readonly KpiOut[]): KpiCard[] {
  const previous = new Map(yesterday.map((kpi) => [kpi.code, kpi]))
  return today.filter((kpi) => !SNAPSHOT_KPIS.includes(kpi.code)).map((kpi) => {
    const before = previous.get(kpi.code) ?? null
    return {
      today: kpi,
      yesterday: before,
      delta: before ? kpiDelta(kpi.code, kpi.value, before.value) : null,
    }
  })
}

/** Thứ tự trạng thái lệnh trên S1 (thứ tự vòng đời, như máy chủ). */
export const ORDER_STATUSES: readonly OrderStatus[] = [
  'PLANNING',
  'PENDING_APPROVAL',
  'RELEASED',
  'IN_PROGRESS',
  'SUSPENDED',
  'DONE',
  'CANCELLED',
]

export interface StatusRow {
  status: OrderStatus
  count: number
}

/** Số lệnh theo từng trạng thái từ breakdown STATUS của KPI `ORDERS_BY_STATUS` (đủ 7 trạng thái,
 *  thiếu là 0); không có KPI đó thì rỗng. */
export function statusRows(kpis: readonly KpiOut[]): StatusRow[] {
  const kpi = kpis.find((item) => item.code === 'ORDERS_BY_STATUS')
  if (!kpi) return []
  const counts = new Map(kpi.breakdown.filter((row) => row.dimension === 'STATUS').map((row) => [row.key, row.numerator]))
  return ORDER_STATUSES.map((status) => ({ status, count: counts.get(status) ?? 0 }))
}

const ISO_HOUR = /^\d{4}-\d{2}-\d{2}T(\d{2}):/

/** Giờ đồng hồ địa phương (0–23) của đầu khung giờ, đọc từ chính chuỗi ISO-8601: máy chủ chia khung theo
 *  múi giờ `MIS_TIME_ZONE` và trả giờ kèm độ lệch của múi đó ("2026-12-07T08:00:00+07:00" là 8), nên
 *  không giả định độ lệch cố định ở máy khách. Chuỗi không đúng dạng thì -1. */
export function appHour(start: string): number {
  const match = ISO_HOUR.exec(start)
  return match ? Number(match[1]) : -1
}

export interface HourRow {
  /** Giờ Việt Nam 0–23. */
  hour: number
  /** Nhãn "HH:00". */
  label: string
  /** null: khung giờ hôm nay chưa tới (đường hôm nay dừng ở giờ hiện tại). */
  today: number | null
  /** Khung giờ hôm nay đang chạy (khung cuối của hôm nay, chưa đủ giờ). */
  todayInProgress: boolean
  yesterday: number | null
}

/** Dòng của biểu đồ và bảng "Nâng hạ theo giờ": 24 giờ 00:00–23:00 theo giờ Việt Nam, mỗi dòng số lần
 *  nâng hạ hôm nay và hôm qua của cùng giờ. Giờ không có trong dữ liệu là null. Khung cuối của hôm nay là
 *  giờ đang chạy (máy chủ trả hôm nay tới lúc đọc, khung cuối chưa đủ giờ). */
export function hourlyRows(today: readonly HourBucketOut[], yesterday: readonly HourBucketOut[]): HourRow[] {
  const byHour = (buckets: readonly HourBucketOut[]) =>
    new Map(buckets.map((bucket) => [appHour(bucket.start), bucket.count]))
  const now = byHour(today)
  const current = today.length > 0 ? appHour(today[today.length - 1].start) : -1
  const before = byHour(yesterday)
  return Array.from({ length: 24 }, (_, hour) => ({
    hour,
    label: `${String(hour).padStart(2, '0')}:00`,
    today: now.get(hour) ?? null,
    todayInProgress: hour === current,
    yesterday: before.get(hour) ?? null,
  }))
}

/** Dòng cuối có số của một chuỗi (nơi đặt nhãn trực tiếp ở cuối đường); không có thì null. */
export function lastPoint(rows: readonly HourRow[], key: 'today' | 'yesterday'): HourRow | null {
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    if (rows[index][key] !== null) return rows[index]
  }
  return null
}

/** Tổng số lần nâng hạ của một chuỗi (dòng cuối bảng). */
export function hourlyTotal(rows: readonly HourRow[], key: 'today' | 'yesterday'): number {
  return rows.reduce((sum, row) => sum + (row[key] ?? 0), 0)
}
