// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/kpi-report.test.ts, tsconfig.node.json không
// có alias `@/`) import file này.
import type { BreakdownRowOut, Dimension, KpiOut, ReportEventOut } from '../../client/types.gen.ts'

// Luật hiển thị thuần của S2 · Báo cáo KPI (story 8.3 phần A; FR-20, UX-DR65). Không tính KPI: giá trị,
// mẫu, breakdown là của máy chủ (`reporting.services.kpi_report`, cùng hàm với S1). Ở đây chỉ chọn dòng
// breakdown để vẽ, dựng dòng bảng tồn bãi từ breakdown YARD_FILL, ghép chuỗi "từ → đến" và quyết định
// trạng thái "không có dữ liệu". Không đọc i18n: trả khóa và tham số, màn dịch.

/** Chiều được vẽ khi một KPI có nhiều chiều (YARD_FILL có cả khu và block): chiều chi tiết nhất. */
const DIMENSION_ORDER: readonly Dimension[] = ['BLOCK', 'RTG', 'STATUS', 'ZONE']

export interface ChartRow {
  key: string
  label: string
  /** Giá trị của máy chủ; null khi dòng không có mẫu (cột cao 0, nhãn "–"). */
  value: number | null
  /** Chiều cao cột: `value`, hoặc 0 khi null. */
  bar: number
  numerator: number
  denominator: number
}

/** Dòng breakdown để vẽ biểu đồ cột một chuỗi của một KPI: chỉ một chiều (chiều chi tiết nhất có mặt),
 *  giữ thứ tự máy chủ trả. Không có breakdown thì rỗng (KPI không có biểu đồ). */
export function chartRows(kpi: KpiOut): ChartRow[] {
  const dimension = DIMENSION_ORDER.find((item) => kpi.breakdown.some((row) => row.dimension === item))
  if (!dimension) return []
  return kpi.breakdown
    .filter((row) => row.dimension === dimension)
    .map((row) => ({
      key: row.key,
      label: row.label,
      value: row.value,
      bar: row.value ?? 0,
      numerator: row.numerator,
      denominator: row.denominator,
    }))
}

/** Chiều đang vẽ của KPI (để màn ghi tên cột của bảng), null khi không có breakdown. */
export function chartDimension(kpi: KpiOut): Dimension | null {
  return DIMENSION_ORDER.find((item) => kpi.breakdown.some((row) => row.dimension === item)) ?? null
}

export interface StockRow {
  zone: string
  block: string
  occupied: number
  capacity: number
  /** Lấp đầy % của máy chủ (làm tròn xuống); null khi block không có sức chứa. */
  percent: number | null
}

export interface StockZone {
  zone: string
  occupied: number
  capacity: number
  percent: number | null
}

/** Tồn bãi theo block và theo khu: breakdown của KPI YARD_FILL (tại cuối khoảng, máy chủ đếm). Không có
 *  KPI đó thì rỗng. */
export function yardStock(kpis: readonly KpiOut[]): { blocks: StockRow[]; zones: StockZone[] } {
  const fill = kpis.find((kpi) => kpi.code === 'YARD_FILL')
  const rows: readonly BreakdownRowOut[] = fill?.breakdown ?? []
  return {
    blocks: rows
      .filter((row) => row.dimension === 'BLOCK')
      .map((row) => ({
        zone: row.key.slice(0, 1),
        block: row.key,
        occupied: row.numerator,
        capacity: row.denominator,
        percent: row.value,
      })),
    zones: rows
      .filter((row) => row.dimension === 'ZONE')
      .map((row) => ({ zone: row.key, occupied: row.numerator, capacity: row.denominator, percent: row.value })),
  }
}

/** Mọi KPI không có mẫu nào trong khoảng. */
export function kpisEmpty(kpis: readonly KpiOut[]): boolean {
  return kpis.every((kpi) => kpi.sample_size === 0)
}

/** Cả màn không có dữ liệu trong khoảng đã chọn: mọi KPI không có mẫu và trang nhật ký đầu rỗng. */
export function reportEmpty(kpis: readonly KpiOut[], events: readonly ReportEventOut[], firstPage: boolean): boolean {
  return kpisEmpty(kpis) && firstPage && events.length === 0
}

/** Ô "Từ → Đến" của nhật ký: mã ô nguồn và đích; thiếu một bên thì `missing` (vd. "—"). */
export function moveText(event: Pick<ReportEventOut, 'src' | 'dst'>, missing: string): string {
  return `${event.src ?? missing} → ${event.dst ?? missing}`
}

/** Khóa i18n của tên bộ lọc mà KPI bỏ qua (`ignored_filters` của máy chủ là tên trường API). */
export type FilterNameKey = `kpiReport.filterNames.${'period' | 'block_codes' | 'zone' | 'vessel_visit_id'}`

const FILTER_KEYS: Record<string, FilterNameKey> = {
  start: 'kpiReport.filterNames.period',
  end: 'kpiReport.filterNames.period',
  block_codes: 'kpiReport.filterNames.block_codes',
  zone: 'kpiReport.filterNames.zone',
  vessel_visit_id: 'kpiReport.filterNames.vessel_visit_id',
}

/** Bộ lọc không áp dụng, theo thứ tự máy chủ, gộp `start` và `end` thành một mục "khoảng thời gian".
 *  Tên lạ (máy chủ thêm bộ lọc mới) giữ nguyên tên để màn hiện thẳng. */
export function ignoredFilters(names: readonly string[]): ({ key: FilterNameKey } | { name: string })[] {
  const items: ({ key: FilterNameKey } | { name: string })[] = []
  const seen = new Set<string>()
  for (const name of names) {
    const key = FILTER_KEYS[name]
    const id = key ?? name
    if (seen.has(id)) continue
    seen.add(id)
    items.push(key ? { key } : { name })
  }
  return items
}
