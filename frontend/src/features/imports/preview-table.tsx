import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

import type { ImportKindColumnOut, ImportRowOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { errorHeaders, errorLines, rowContent } from '@/features/imports/rules'
import { formatInteger } from '@/lib/format'

// Bảng kết quả kiểm từng dòng của D8 (data-table): mỗi dòng file một dòng bảng. Cột: Dòng (số
// trong file, căn phải, tabular), Trạng thái (chip "Hợp lệ"/"Lỗi" có icon), Kết quả ("Thêm mới",
// "Cập nhật", "Không đổi", "—"), Nội dung (hai cột đầu của mẫu, vd. "MSC ANNA · 245N"), Trường
// (tiêu đề cột có lỗi), Lỗi (mỗi lỗi một dòng: "Tiêu đề cột: câu"). Bảng dòng bị bỏ khi nhập
// (`variant="skipped"`) bỏ hai cột Trạng thái và Kết quả.

interface PreviewTableProps {
  label: string
  rows: readonly ImportRowOut[]
  columns: readonly ImportKindColumnOut[]
  variant?: 'preview' | 'skipped'
  busy?: boolean
  ref?: Ref<HTMLDivElement>
}

export function PreviewTable({ label, rows, columns, variant = 'preview', busy = false, ref }: PreviewTableProps) {
  const { t } = useTranslation()
  const dash = <span className="text-muted-foreground">{t('imports.dash')}</span>
  const lines = (items: readonly string[]) =>
    items.length === 0 ? (
      dash
    ) : (
      <ul className="flex flex-col gap-0.5">
        {items.map((item, index) => (
          <li key={index}>{item}</li>
        ))}
      </ul>
    )

  const tableColumns: DataTableColumn<ImportRowOut>[] = [
    {
      id: 'row',
      header: t('imports.columns.row'),
      className: 'w-16 text-right whitespace-nowrap tabular-nums',
      cell: (row) => formatInteger(row.row),
    },
  ]
  if (variant === 'preview') {
    tableColumns.push(
      {
        id: 'status',
        header: t('imports.columns.status'),
        className: 'whitespace-nowrap',
        cell: (row) =>
          row.status === 'VALID' ? (
            <Chip variant="success">{t('imports.status.VALID')}</Chip>
          ) : (
            <Chip variant="blocked">{t('imports.status.ERROR')}</Chip>
          ),
      },
      {
        id: 'action',
        header: t('imports.columns.action'),
        className: 'whitespace-nowrap',
        cell: (row) => (row.action ? t(`imports.action.${row.action}`) : dash),
      },
    )
  }
  tableColumns.push(
    {
      id: 'content',
      header: t('imports.columns.content'),
      className: 'max-lg:min-w-48',
      cell: (row) => {
        const content = rowContent(row, columns)
        return content.length > 0 ? <span className="font-medium">{content.join(' · ')}</span> : dash
      },
    },
    {
      id: 'field',
      header: t('imports.columns.field'),
      className: 'max-lg:min-w-32',
      cell: (row) => lines(errorHeaders(row, columns)),
    },
    {
      id: 'errors',
      header: t('imports.columns.errors'),
      className: 'max-lg:min-w-72',
      cell: (row) => lines(errorLines(row, columns)),
    },
  )

  return (
    <DataTable
      ref={ref}
      label={label}
      columns={tableColumns}
      rows={rows}
      rowKey={(row) => row.row}
      busy={busy}
      minWidthClassName={variant === 'preview' ? 'min-w-240' : 'min-w-180'}
    />
  )
}
