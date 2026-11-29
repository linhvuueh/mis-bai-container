import { ArrowDown, ArrowUp } from 'lucide-react'
import { Fragment, type Key, type ReactNode, type Ref } from 'react'

import { cn } from '@/lib/utils'

// Bảng dữ liệu dùng chung (DESIGN.md data-table, UX-DR12). Header dính dưới top bar, nền
// panel, chữ `label` màu muted, kẻ dưới 1px ash. Dòng cao tối thiểu 40px, chữ `body-sm`, kẻ
// 1px line, ô đệm 6px 10px; hover nền mist. Không sọc vằn, không tô cả hàng. Cột đang sắp
// mang `aria-sort` (không bấm để sắp: màn tự quyết thứ tự).
//
// Vùng bảng là `role="region"` có nhãn, nhận focus (tabIndex 0) để cuộn bằng phím. Dưới
// 1024px bảng giữ độ rộng tối thiểu và cuộn ngang trong vùng này, trang không cuộn ngang.
// Từ 1024px vùng chỉ cắt (`overflow-x: clip`, không thành khung cuộn) để header dính theo
// cửa sổ; ô xuống dòng nên bảng vừa khung.
//
// Hàng mở rộng (`expandedRow`, tùy chọn): một hàng ngay dưới hàng của nó, một ô phủ hết các
// cột, không kẻ giữa hai hàng. Nội dung dính mép trái và rộng đúng khung đang thấy của vùng
// bảng (vùng là container query, đơn vị `cqw`), nên khi bảng đang cuộn ngang (dưới 1024px)
// khối vẫn đọc được trọn mà không phải cuộn.

export interface DataTableColumn<Row> {
  id: string
  header: ReactNode
  cell: (row: Row) => ReactNode
  /** Cột đang sắp theo chiều này (`aria-sort`, mũi tên cạnh tên cột). */
  sort?: 'ascending' | 'descending'
  /** Lớp thêm cho `th` và `td` của cột. Độ rộng tối thiểu chỉ đặt dưới 1024px (`max-lg:`):
   *  từ 1024px vùng bảng chỉ cắt, không cuộn, nên không cột nào được đẩy bảng rộng hơn vùng. */
  className?: string
}

interface DataTableProps<Row> {
  /** Nhãn của vùng bảng (đọc khi focus vào vùng) và caption của bảng. */
  label: string
  columns: readonly DataTableColumn<Row>[]
  rows: readonly Row[]
  rowKey: (row: Row) => Key
  /** Lần tải đầu: skeleton đúng hình bảng thay cho các dòng. */
  loading?: boolean
  /** Đang tải lại (đổi trang, đổi lọc): giữ dòng cũ, vùng bảng mang `aria-busy`. */
  busy?: boolean
  /** Số dòng skeleton. */
  skeletonRows?: number
  /** Độ rộng tối thiểu của bảng dưới 1024px (hẹp hơn thì cuộn ngang trong vùng). */
  minWidthClassName?: string
  className?: string
  /** Ref của vùng bảng, ví dụ để đưa focus về bảng khi nút vừa bấm biến mất. */
  ref?: Ref<HTMLDivElement>
  /** Hàng mở rộng ngay dưới một hàng (một ô phủ hết các cột), ví dụ khối xác nhận của một
   *  thao tác trên hàng. Trả null thì hàng không có phần mở rộng. */
  expandedRow?: (row: Row) => ReactNode
  /** Thuộc tính thêm cho `<tr>` của một hàng: lớp (vd. nền nổi của dòng mới ở D5) và `data-*`. */
  rowProps?: (row: Row) => DataTableRowProps | undefined
}

/** Thuộc tính thêm cho `<tr>` của một hàng. */
type DataTableRowProps = { className?: string } & { [key: `data-${string}`]: string | undefined }

const CELL = 'h-10 px-2.5 py-1.5 text-left align-top'

function DataTable<Row>({
  label,
  columns,
  rows,
  rowKey,
  loading = false,
  busy = false,
  skeletonRows = 6,
  minWidthClassName = 'min-w-240',
  className,
  ref,
  expandedRow,
  rowProps,
}: DataTableProps<Row>) {
  return (
    <div
      ref={ref}
      role="region"
      aria-label={label}
      aria-busy={loading || busy || undefined}
      tabIndex={0}
      data-slot="data-table"
      className={cn(
        // `relative`: chữ ẩn (sr-only, vị trí tuyệt đối) trong ô bảng nằm trong vùng cuộn này,
        // không đẩy trang rộng ra khi vùng đang cuộn ngang.
        'relative max-w-full overflow-x-auto rounded-xl bg-panel lg:overflow-x-clip',
        // Container query (inline-size): hàng mở rộng đo khung đang thấy bằng `cqw`.
        expandedRow && '@container',
        'aria-busy:cursor-progress',
        className,
      )}
    >
      <table className={cn('w-full border-separate border-spacing-0 lg:min-w-0', minWidthClassName)}>
        <caption className="sr-only">{label}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.id}
                scope="col"
                aria-sort={column.sort}
                className={cn(
                  CELL,
                  'label border-b border-ash bg-panel align-bottom text-muted-foreground first:rounded-tl-xl last:rounded-tr-xl',
                  // Dính theo cửa sổ, ngay dưới top bar (biến của src/features/shell/top-bar.tsx).
                  'lg:sticky lg:top-[var(--top-bar-height,0px)] lg:z-10',
                  column.sort && 'text-ink',
                  column.className,
                )}
              >
                {column.sort ? (
                  <span className="inline-flex items-center gap-1">
                    {column.header}
                    {column.sort === 'descending' ? (
                      <ArrowDown aria-hidden="true" className="size-3.5 shrink-0" />
                    ) : (
                      <ArrowUp aria-hidden="true" className="size-3.5 shrink-0" />
                    )}
                  </span>
                ) : (
                  column.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="body-sm text-ink">
          {loading
            ? Array.from({ length: skeletonRows }, (_, index) => (
                <tr key={index} aria-hidden="true" data-slot="skeleton-row" className="group">
                  {columns.map((column) => (
                    <td key={column.id} className={cn(CELL, 'border-b border-line', lastRowCorners, column.className)}>
                      <span className="my-1 block h-3.5 w-3/4 rounded-sm bg-mist motion-safe:animate-pulse" />
                    </td>
                  ))}
                </tr>
              ))
            : rows.map((row) => {
                const expanded = expandedRow?.(row)
                const hasExpanded = expanded !== null && expanded !== undefined && expanded !== false
                const { className: rowClassName, ...rowData } = rowProps?.(row) ?? {}
                return (
                  <Fragment key={rowKey(row)}>
                    <tr {...rowData} className={cn('group', rowClassName)}>
                      {columns.map((column) => (
                        <td
                          key={column.id}
                          className={cn(
                            CELL,
                            '[overflow-wrap:anywhere]',
                            // Có hàng mở rộng: không kẻ giữa hàng và phần mở rộng của nó.
                            hasExpanded ? 'border-b-0' : 'border-b border-line',
                            'transition-[background-color] duration-(--m-out) ease-control group-hover:bg-mist group-hover:duration-(--m-in) motion-reduce:transition-none',
                            lastRowCorners,
                            column.className,
                          )}
                        >
                          {column.cell(row)}
                        </td>
                      ))}
                    </tr>
                    {hasExpanded && (
                      <tr className="group" data-slot="expanded-row">
                        <td
                          colSpan={columns.length}
                          className="border-b border-line px-2.5 pt-1 pb-4 group-last:rounded-b-xl group-last:border-b-0"
                        >
                          {/* Dính mép trái, rộng bằng khung đang thấy của vùng bảng trừ hai lề ô. */}
                          <div className="sticky left-2.5 w-[calc(100cqw_-_1.25rem)] max-w-full">{expanded}</div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
        </tbody>
      </table>
    </div>
  )
}

/** Dòng cuối: bỏ kẻ dưới, bo hai góc dưới theo vùng bảng (nền hover không lòi góc vuông). */
const lastRowCorners =
  'group-last:border-b-0 group-last:first:rounded-bl-xl group-last:last:rounded-br-xl'

export { DataTable }
export type { DataTableProps, DataTableRowProps }
