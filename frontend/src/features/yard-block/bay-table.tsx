import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import type { BayFillOut } from '@/client'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { isPlanBay } from '@/features/vessel-plans/rules'
import { PLAN_ROW_CLASS } from '@/features/yard-block/plan-highlight'
import { blockSearchOf, type BlockSearch } from '@/features/yard-block/search'
import { formatInteger, formatPercent } from '@/lib/format'

// Dạng bảng của dải bay ("Xem dạng bảng", UX-DR21): cùng số liệu, mỗi bay một hàng theo thứ tự
// 1..bays. Ô bay là link sang mặt cắt, giữ bộ lọc và cách xem. `?ke-hoach=` (story 6.2 phần B): hàng của
// bay có ô đích của kế hoạch và còn ô giữ chỗ mang `data-plan`, viền tô và chữ "Kế hoạch KH-…" cạnh số
// bay.

interface BayTableProps {
  code: string
  bays: readonly BayFillOut[]
  search: BlockSearch
  loading?: boolean
  busy?: boolean
  /** Kế hoạch đang tô (`?ke-hoach=`): mã và các bay có ô đích của kế hoạch trong block. */
  plan?: { code: string; bays: ReadonlySet<number> }
}

export function BayTable({ code, bays, search, loading = false, busy = false, plan }: BayTableProps) {
  const { t } = useTranslation()
  const planned = (bay: BayFillOut) => plan !== undefined && isPlanBay(bay, plan.bays)

  const columns: DataTableColumn<BayFillOut>[] = [
    {
      id: 'bay',
      header: t('yardBlock.table.columns.bay'),
      cell: (bay) => (
        <span className="flex flex-wrap items-baseline gap-x-2">
          <Link
            to="/bai/$code/$bay"
            params={{ code, bay: String(bay.bay) }}
            search={blockSearchOf(search)}
            className="rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
          >
            {t('yardBlock.table.bay', { bay: bay.bay })}
          </Link>
          {plan && planned(bay) && (
            <span data-slot="bay-plan-mark" className="label text-slate">
              {t('yardBlock.plan.tableMark', { code: plan.code })}
            </span>
          )}
        </span>
      ),
    },
    {
      id: 'slots',
      header: t('yardBlock.table.columns.slots'),
      className: 'text-right tabular-nums',
      cell: (bay) =>
        t('yardBlock.table.slots', { occupied: formatInteger(bay.occupied), capacity: formatInteger(bay.capacity) }),
    },
    {
      id: 'percent',
      header: t('yardBlock.table.columns.percent'),
      className: 'text-right tabular-nums',
      cell: (bay) => formatPercent(bay.fill_percent),
    },
    {
      id: 'reserved',
      header: t('yardBlock.table.columns.reserved'),
      className: 'text-right tabular-nums',
      cell: (bay) => formatInteger(bay.reserved),
    },
  ]

  return (
    <DataTable
      label={t('yardBlock.table.label', { code, bays: bays.length })}
      columns={columns}
      rows={bays}
      rowKey={(bay) => bay.bay}
      loading={loading}
      busy={busy}
      skeletonRows={12}
      minWidthClassName="min-w-120"
      rowProps={(bay) =>
        planned(bay)
          ? { className: PLAN_ROW_CLASS, 'data-plan': 'true', 'data-bay': String(bay.bay) }
          : { 'data-bay': String(bay.bay) }
      }
    />
  )
}
