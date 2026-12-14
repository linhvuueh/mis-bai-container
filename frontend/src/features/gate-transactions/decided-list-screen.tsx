import { useNavigate } from '@tanstack/react-router'
import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { listGateTransactions, type TransactionOut, type TransactionPageOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { CardSkeleton } from '@/features/gate-transactions/approval-list-screen'
import { MINE_FILTER } from '@/features/gate-transactions/decided'
import { KIND_KEYS, STATUS_CHIPS } from '@/features/gate-transactions/labels'
import { DECIDED_LIST_LIMIT, gateTransactionKeys } from '@/features/gate-transactions/queries'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { unwrap } from '@/lib/api'
import { formatMinuteDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { cn } from '@/lib/utils'

// Đã xử lý (/da-xu-ly; story 3.2 phần D), mục ngay sau "Chờ duyệt" của GATE. Bề mặt: Màn GATE ·
// Chế độ: Hiện trường (điện thoại, núm 1/1/4) hoặc Vận hành (máy tính ≥ 1024px, khung top bar, núm
// 2/2/7) · Theme: theo nút Sáng/Tối. Câu hỏi chính: giao dịch nào vừa được xử lý, ai xử lý, kết quả
// ra sao? Khối lớn nhất là danh sách giao dịch đã duyệt hoặc từ chối của mọi doanh nghiệp, mới xử lý
// trước như máy chủ trả (GET /api/gate-transactions?status=APPROVED&status=REJECTED&status=CLOSED
// &ordering=-decided_at&limit=200, thêm `mine=true` khi lọc "Của tôi"; `CLOSED` là giao dịch đã duyệt
// mà lượt bị Điều độ đóng, retro Epic 5 A5, vẫn hiện với chip "Đã đóng"), tự cập nhật qua
// `usePolledQuery` kèm dòng độ mới. Màn chỉ đọc: không có thao tác sửa hay hoàn tác.
//
// Mỗi dòng: lúc xử lý (`HH:mm dd/MM/yyyy`, giờ Việt Nam), kết quả (`chip-success` "Đã duyệt" /
// `chip-blocked` "Từ chối"), loại, số container (mono), doanh nghiệp, mã GD và mã LX khi duyệt hoặc
// lý do khi từ chối, người xử lý (`decided_by.label` của máy chủ; Khách hàng không mở được màn này).
// Giá trị thiếu (mã, lý do, người xử lý, lúc xử lý) là "—" ở cả bảng lẫn thẻ.
//
// Bộ lọc hai lựa chọn "Tất cả" (mặc định) / "Của tôi" là nhóm nút `aria-pressed`, giữ trong search
// param `?loc=cua-toi` (decided.ts). Trống: "Chưa có giao dịch nào đã xử lý."; lọc "Của tôi" mà trống:
// "Bạn chưa xử lý giao dịch nào.". Lần tải đầu: khung thẻ (điện thoại) hoặc skeleton của bảng (máy
// tính); lỗi tải lần đầu: câu lỗi kèm "Thử lại"; poll lỗi thì giữ dòng cũ, dòng độ mới báo dữ liệu
// có thể đã cũ. `count` lớn hơn số dòng thì ghi "Đang hiện n/m". Đổi bộ lọc: `usePolledQuery` giữ
// dòng của bộ lọc cũ (`switching`) tới khi dòng mới về; lúc đó dòng trạng thái ghi "Đang tải theo bộ
// lọc mới…", bảng/danh sách mang `aria-busy`, không hiện câu trống, "Đang hiện n/m" hay dòng độ mới
// của bộ lọc cũ.
//
// Điện thoại (khung hiện trường): danh sách thẻ, chữ ≥ 15px, nút lọc cao 48px. Máy tính: bảng
// data-table trong khung `page` (tối đa 1240px), cột "Xử lý lúc" mang `aria-sort="descending"`.

export function DecidedListScreen({ me, mine }: { me: Me; mine: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate({ from: '/da-xu-ly' })

  const decided = usePolledQuery<TransactionPageOut>({
    queryKey: gateTransactionKeys.decided(mine),
    queryFn: (request) =>
      unwrap(
        listGateTransactions({
          query: {
            status: ['APPROVED', 'REJECTED', 'CLOSED'],
            ordering: '-decided_at',
            limit: DECIDED_LIST_LIMIT,
            ...(mine ? { mine: true } : {}),
          },
          ...request,
        }),
      ),
  })

  const page = decided.data
  const shown = page?.items.length ?? 0
  // Đổi bộ lọc: `page` vẫn là dòng của bộ lọc cũ tới khi dòng mới về.
  const switching = decided.switching
  // Chưa có dòng nào để giữ (lần tải đầu, hoặc bộ lọc cũ trống) thì hiện khung tải.
  const waiting = page === undefined || (switching && page.items.length === 0)
  const field = useFrame(me.role) === 'field'
  const emptyText = mine ? t('gateTransactions.decided.emptyMine') : t('gateTransactions.decided.empty')

  const changeFilter = (next: boolean) => {
    if (next === mine) return
    void navigate({ to: '/da-xu-ly', search: { loc: next ? MINE_FILTER : undefined }, replace: true })
  }

  return (
    <AppShell me={me} heading={t(SCREENS['/da-xu-ly'].titleKey)} width={screenWidth('/da-xu-ly')}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <div
          role="group"
          aria-label={t('gateTransactions.decided.filter.label')}
          className={cn('flex flex-wrap gap-2', field && 'w-full')}
        >
          <FilterButton pressed={!mine} field={field} onClick={() => changeFilter(false)}>
            {t('gateTransactions.decided.filter.all')}
          </FilterButton>
          <FilterButton pressed={mine} field={field} onClick={() => changeFilter(true)}>
            {t('gateTransactions.decided.filter.mine')}
          </FilterButton>
        </div>
        <p role="status" className={cn(field ? 'label-field' : 'label', 'text-muted-foreground')}>
          {decided.loading
            ? t('gateTransactions.decided.loading')
            : switching
              ? t('gateTransactions.decided.switching')
              : ''}
        </p>
        {page && !switching && page.count > shown && (
          <p className={cn(field ? 'label-field' : 'body-sm', 'text-slate')}>
            {t('gateTransactions.decided.partial', { shown, count: page.count })}
          </p>
        )}
        {page && !switching && (
          <Freshness
            size={field ? 'field' : 'default'}
            updatedAt={decided.updatedAt}
            stale={decided.stale}
            refreshing={decided.refreshing}
            onRefresh={decided.refresh}
          />
        )}
      </div>

      {decided.error ? (
        <LoadError
          message={t('gateTransactions.decided.error')}
          error={decided.error}
          retrying={decided.refreshing}
          onRetry={decided.refresh}
          field={field}
        />
      ) : !field ? (
        !waiting && page.items.length === 0 ? (
          <div role="status" className="rounded-xl bg-panel p-4 sm:p-6">
            <p className="body text-pretty text-slate">{emptyText}</p>
          </div>
        ) : (
          <DecidedTable items={waiting ? [] : page.items} loading={waiting} busy={switching} />
        )
      ) : waiting ? (
        <CardSkeleton />
      ) : page.items.length === 0 ? (
        <p role="status" className="body-field text-pretty text-slate">
          {emptyText}
        </p>
      ) : (
        <ul
          aria-label={t('gateTransactions.decided.listLabel')}
          aria-busy={switching || undefined}
          className="flex flex-col gap-3 aria-busy:cursor-progress"
        >
          {page.items.map((transaction) => (
            <li key={transaction.id}>
              <DecidedCard transaction={transaction} />
            </li>
          ))}
        </ul>
      )}
    </AppShell>
  )
}

/** Một lựa chọn của bộ lọc (cùng hình chip lọc bật/tắt của D8): đang chọn thì nền mực chữ panel và
 *  icon check, có `aria-pressed` (không chỉ đổi màu). `field`: cao 48px, chữ 15px. */
function FilterButton({
  pressed,
  field,
  onClick,
  children,
}: {
  pressed: boolean
  field: boolean
  onClick: () => void
  children: string
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-input bg-panel py-1 pr-3 pl-3',
        'text-left leading-[1.25] text-slate',
        field ? 'label-field min-h-12 pr-4 pl-4' : 'body-sm min-h-9',
        'transition-[background-color,color,border-color] duration-(--m-out) ease-control motion-reduce:transition-none',
        'not-aria-pressed:hover:bg-mist not-aria-pressed:hover:text-ink hover:duration-(--m-in)',
        'aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:font-medium aria-pressed:text-primary-foreground',
        field ? 'aria-pressed:pl-3' : 'aria-pressed:pl-2',
      )}
    >
      {pressed && <Check aria-hidden="true" className={cn('shrink-0', field ? 'size-5' : 'size-4')} />}
      {children}
    </button>
  )
}

/** Ô không có giá trị (dữ liệu thiếu người xử lý hay lúc xử lý). */
const NO_VALUE = '—'

/** Lúc xử lý dạng `HH:mm dd/MM` (giờ Việt Nam), trong thẻ `<time>`. */
function DecidedAt({ value, className }: { value: string | null; className?: string }) {
  if (!value) return <span className={className}>{NO_VALUE}</span>
  return (
    <time dateTime={value} className={cn('tabular-nums', className)}>
      {formatMinuteDateTime(value)}
    </time>
  )
}

/** Thẻ một giao dịch đã xử lý (điện thoại). Chỉ đọc: không phải link. */
function DecidedCard({ transaction }: { transaction: TransactionOut }) {
  const { t } = useTranslation()
  const chip = STATUS_CHIPS[transaction.status]
  const approved = transaction.status === 'APPROVED'

  return (
    <article
      data-slot="decided-card"
      data-status={transaction.status}
      className="flex flex-col gap-1 rounded-xl border border-line bg-panel p-4 text-ink"
    >
      <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <Chip variant={chip.variant} size="field">
          {t(chip.labelKey)}
        </Chip>
        <span className="label-field text-slate">
          {transaction.decided_at ? (
            <>
              {t('gateTransactions.decided.columns.decidedAt')} <DecidedAt value={transaction.decided_at} />
            </>
          ) : (
            NO_VALUE
          )}
        </span>
      </span>
      <span className="body-field mt-1 min-w-0 font-semibold">{t(KIND_KEYS[transaction.kind])}</span>
      <span data-slot="container-number" className="font-mono text-[17px] leading-[1.3] font-medium tracking-[0.01em]">
        {transaction.container_number_display}
      </span>
      <span className="label-field min-w-0 break-words text-slate">{transaction.company.name}</span>
      {approved ? (
        <span className="mt-1 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[17px] leading-[1.3] font-medium tracking-[0.01em]">
          <span data-slot="transaction-code">{transaction.code ?? NO_VALUE}</span>
          <span data-slot="truck-visit-code">{transaction.truck_visit_code ?? NO_VALUE}</span>
        </span>
      ) : (
        <span data-slot="reject-reason" className="body-field mt-1 min-w-0 break-words">
          {t('gateTransactions.decided.reason', { reason: transaction.reject_reason ?? NO_VALUE })}
        </span>
      )}
      <span data-slot="decided-by" className="label-field mt-1 min-w-0 break-words text-slate">
        {t('gateTransactions.decided.decidedBy', { name: transaction.decided_by?.label ?? NO_VALUE })}
      </span>
    </article>
  )
}

/** Bảng giao dịch đã xử lý (máy tính), mới xử lý trước. Chỉ đọc. */
function DecidedTable({ items, loading, busy }: { items: readonly TransactionOut[]; loading: boolean; busy: boolean }) {
  const { t } = useTranslation()

  const columns: DataTableColumn<TransactionOut>[] = [
    {
      id: 'decided-at',
      header: t('gateTransactions.decided.columns.decidedAt'),
      sort: 'descending',
      className: 'whitespace-nowrap',
      cell: (row) => <DecidedAt value={row.decided_at} />,
    },
    {
      id: 'result',
      header: t('gateTransactions.decided.columns.result'),
      className: '[overflow-wrap:normal]',
      cell: (row) => {
        const chip = STATUS_CHIPS[row.status]
        return <Chip variant={chip.variant}>{t(chip.labelKey)}</Chip>
      },
    },
    {
      id: 'kind',
      header: t('gateTransactions.columns.kind'),
      cell: (row) => t(KIND_KEYS[row.kind]),
    },
    {
      id: 'container',
      header: t('gateTransactions.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="container-number" className="mono-id text-ink">
          {row.container_number_display}
        </span>
      ),
    },
    {
      id: 'company',
      header: t('gateTransactions.approval.detail.company'),
      cell: (row) => <span className="break-words">{row.company.name}</span>,
    },
    {
      id: 'outcome',
      header: t('gateTransactions.decided.columns.outcome'),
      cell: (row) =>
        row.status === 'APPROVED' ? (
          <span className="flex flex-col items-start gap-0.5 whitespace-nowrap">
            <span data-slot="transaction-code" className="mono-id text-ink">
              {row.code ?? NO_VALUE}
            </span>
            <span data-slot="truck-visit-code" className="mono-id text-ink">
              {row.truck_visit_code ?? NO_VALUE}
            </span>
          </span>
        ) : (
          <span data-slot="reject-reason" className="break-words">
            {row.reject_reason ?? NO_VALUE}
          </span>
        ),
    },
    {
      id: 'decided-by',
      header: t('gateTransactions.decided.columns.decidedBy'),
      cell: (row) => (
        <span data-slot="decided-by" className="break-words">
          {row.decided_by?.label ?? NO_VALUE}
        </span>
      ),
    },
  ]

  return (
    <DataTable
      label={t('gateTransactions.decided.listLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-200"
    />
  )
}
