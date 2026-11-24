import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import type { BlockOverviewOut } from '@/client'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { slotsText } from '@/features/yard-overview/rules'
import type { YardSearch } from '@/features/yard-overview/search'
import { formatInteger, formatPercent } from '@/lib/format'

// Dạng bảng của D1 ("Xem dạng bảng", UX-DR20): cùng số liệu với heatmap, mỗi block một hàng
// theo vị trí F1…F12 rồi H1…H12 như máy chủ trả. Có lọc thì thêm cột "Khớp lọc". Mã block là
// link sang trang block, giữ bộ lọc và cách xem.

interface OverviewTableProps {
  blocks: readonly BlockOverviewOut[]
  search: YardSearch
  filtered: boolean
  loading?: boolean
  busy?: boolean
}

export function OverviewTable({ blocks, search, filtered, loading = false, busy = false }: OverviewTableProps) {
  const { t } = useTranslation()
  const empty = <span className="text-muted-foreground">{t('yardOverview.table.none')}</span>

  const columns: DataTableColumn<BlockOverviewOut>[] = [
    {
      id: 'block',
      header: t('yardOverview.table.columns.block'),
      cell: (block) => (
        <Link
          to="/bai/$code"
          params={{ code: block.code }}
          search={search}
          className="mono-id rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {block.code}
        </Link>
      ),
    },
    {
      id: 'zone',
      header: t('yardOverview.table.columns.zone'),
      cell: (block) =>
        block.special_zone === 'NONE'
          ? t(`blocks.directions.${block.direction}`)
          : t('yardOverview.table.zoneWithSpecial', {
              direction: t(`blocks.directions.${block.direction}`),
              zone: t(`blocks.zones.${block.special_zone}`),
            }),
    },
    {
      id: 'slots',
      header: t('yardOverview.table.columns.slots'),
      className: 'text-right tabular-nums',
      cell: (block) => slotsText(t, block),
    },
    {
      id: 'percent',
      header: t('yardOverview.table.columns.percent'),
      className: 'text-right tabular-nums',
      cell: (block) => formatPercent(block.fill_percent),
    },
    {
      id: 'max-bay',
      header: t('yardOverview.table.columns.maxBay'),
      className: 'tabular-nums',
      cell: (block) =>
        block.max_bay === null
          ? empty
          : t('yardOverview.table.maxBay', {
              bay: block.max_bay,
              percent: formatPercent(block.max_bay_percent),
              occupied: formatInteger(block.max_bay_occupied),
            }),
    },
  ]
  if (filtered) {
    columns.push({
      id: 'matching',
      header: t('yardOverview.table.columns.matching'),
      className: 'text-right tabular-nums',
      cell: (block) => formatInteger(block.matching ?? 0),
    })
  }

  return (
    <DataTable
      label={t('yardOverview.table.label')}
      columns={columns}
      rows={blocks}
      rowKey={(block) => block.code}
      loading={loading}
      busy={busy}
      skeletonRows={24}
      minWidthClassName="min-w-160"
    />
  )
}
