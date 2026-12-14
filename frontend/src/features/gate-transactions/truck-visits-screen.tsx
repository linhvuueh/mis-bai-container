import { Link, useNavigate } from '@tanstack/react-router'
import { OctagonX, RotateCcw } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { listGateTransactions, type TransactionOut, type TransactionPageOut } from '@/client'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { CopyCodeButton } from '@/features/gate-transactions/copy-code-button'
import { draftFromTransaction, writeDraft } from '@/features/gate-transactions/draft'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys, TRANSACTION_LIST_LIMIT } from '@/features/gate-transactions/queries'
import { CREATE_GATE_TRANSACTION, displayDate } from '@/features/gate-transactions/rules'
import { VisitStatus } from '@/features/gate-transactions/visit-status'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { SM_QUERY, useMediaQuery } from '@/lib/media-query'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'

// K3 · Lượt xe, danh sách (/luot-xe; FR-08, FR-04, UX-DR42–44, story 3.3), mục thứ hai của Khách
// hàng. Bề mặt: Cổng khách hàng, máy tính và điện thoại · Chế độ: Vận hành · Núm 3/2/5 · Theme: theo
// nút Sáng/Tối. Câu hỏi chính: xe của tôi đi được chưa, cần đọc mã nào ở cổng? Khối lớn nhất là danh
// sách giao dịch của doanh nghiệp, mới nhất trước, mỗi giao dịch một dòng:
//
// - Mã lượt (`mono-id`) là link mở /luot-xe/<mã>; chưa có mã (chờ duyệt, từ chối) thì "—".
// - Trạng thái (visit-status.tsx): Chờ duyệt; Đã duyệt kèm "Chưa có block–bay. Hiện sau khi xe
//   gate-in."; Đã gate-in kèm block–bay cần tới (hoặc "Container đã lên xe…"); Đã gate-out kèm thời
//   gian trong cảng; Từ chối kèm lý do; "Bị giữ" kèm lý do cho lấy hàng chưa bị từ chối, xe chưa ra
//   cổng (theo máy chủ). Dữ liệu lượt lấy từ `transaction.visit` (story 5.8 phần C).
// - Hành động: "Sao chép mã lượt" (đã duyệt; copy-code-button.tsx) và "Đăng ký lại" (từ chối): ghi đè
//   nháp K2 bằng dữ liệu cũ, ngày dự kiến để trống (draft.ts `draftFromTransaction`), rồi mở K2.
//
// Dữ liệu từ GET /api/gate-transactions?limit=200, cùng khóa và cùng request với K1, tự cập nhật qua
// `usePolledQuery` (3 giây; GATE duyệt thì dòng đổi trong ≤ 5 giây) kèm dòng độ mới; poll lỗi thì giữ
// dòng cũ và dòng độ mới báo dữ liệu có thể đã cũ. Máy chủ chỉ trả giao dịch của doanh nghiệp đang
// đăng nhập; màn không lọc gì thêm.
//
// Từ 640px là bảng (data-table); hẹp hơn (điện thoại, 320–639px) là danh sách thẻ cùng nội dung, không
// cuộn ngang. Trống: "Chưa có lượt xe nào." kèm link tới K2.

/** Ô không có giá trị (chưa có chuyến, chưa có mã lượt). */
const NO_VALUE = '—'

/** id của phần tử hiện mã lượt của một dòng: nút sao chép bôi chọn phần tử này khi không chép được. */
function codeElementId(transaction: TransactionOut): string {
  return `k3-ma-luot-${transaction.id}`
}

export function TruckVisitsScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const wide = useMediaQuery(SM_QUERY)
  const canCreate = me.permissions.includes(CREATE_GATE_TRANSACTION)

  const transactions = usePolledQuery<TransactionPageOut>({
    queryKey: gateTransactionKeys.list,
    queryFn: (request) => unwrap(listGateTransactions({ query: { limit: TRANSACTION_LIST_LIMIT }, ...request })),
  })

  const page = transactions.data
  const shown = page?.items.length ?? 0
  const empty = page !== undefined && page.items.length === 0

  /** "Đăng ký lại": ghi đè nháp K2 bằng dữ liệu của giao dịch bị từ chối hay đã đóng, rồi mở K2. */
  function reregister(transaction: TransactionOut) {
    writeDraft(me.username, draftFromTransaction(transaction))
    void navigate({ to: '/giao-dich/dang-ky' })
  }

  const actions = (transaction: TransactionOut, size: 'row' | 'default') => (
    <RowActions transaction={transaction} size={size} canCreate={canCreate} onReregister={reregister} />
  )

  return (
    <AppShell me={me} heading={t(SCREENS['/luot-xe'].titleKey)} width={screenWidth('/luot-xe')}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {page && page.count > shown && (
            <p className="body-sm text-slate">{t('truckVisits.partial', { shown, count: page.count })}</p>
          )}
          <p role="status" className="label text-muted-foreground">
            {transactions.loading ? t('truckVisits.loading') : ''}
          </p>
        </div>
        {page && (
          <Freshness
            updatedAt={transactions.updatedAt}
            stale={transactions.stale}
            refreshing={transactions.refreshing}
            onRefresh={transactions.refresh}
          />
        )}
      </div>

      {transactions.error ? (
        <LoadError error={transactions.error} retrying={transactions.refreshing} onRetry={transactions.refresh} />
      ) : empty ? (
        <div role="status" className="flex flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-slate">{t('truckVisits.empty')}</p>
          {canCreate && (
            <Link
              to="/giao-dich/dang-ky"
              className="body rounded-sm font-medium text-ink underline decoration-1 underline-offset-3 hover:decoration-2"
            >
              {t('truckVisits.emptyAction')}
            </Link>
          )}
        </div>
      ) : wide ? (
        <VisitsTable items={page?.items ?? []} loading={transactions.loading} actions={actions} />
      ) : page === undefined ? (
        <CardSkeleton />
      ) : (
        <ul aria-label={t('truckVisits.listLabel')} className="flex flex-col gap-3">
          {page.items.map((transaction) => (
            <li key={transaction.id}>
              <VisitCard transaction={transaction} actions={actions(transaction, 'default')} />
            </li>
          ))}
        </ul>
      )}
    </AppShell>
  )
}

/** Mã lượt của một dòng: link mở /luot-xe/<mã> (`mono-id`), hoặc "—". */
function VisitCode({ transaction }: { transaction: TransactionOut }) {
  const code = transaction.truck_visit_code
  if (!code) return <span data-slot="truck-visit-code">{NO_VALUE}</span>

  return (
    <Link
      id={codeElementId(transaction)}
      to="/luot-xe/$code"
      params={{ code }}
      data-slot="truck-visit-code"
      className="mono-id rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
    >
      {code}
    </Link>
  )
}

interface RowActionsProps {
  transaction: TransactionOut
  size: 'row' | 'default'
  canCreate: boolean
  onReregister: (transaction: TransactionOut) => void
}

/** Hành động của một dòng: "Sao chép mã lượt" (đã duyệt) hoặc "Đăng ký lại" (từ chối, hay lượt bị Điều
 *  độ đóng: retro Epic 5 A5, khách cần đăng ký giao dịch mới). */
function RowActions({ transaction, size, canCreate, onReregister }: RowActionsProps) {
  const { t } = useTranslation()
  const code = transaction.truck_visit_code

  if (transaction.status === 'APPROVED' && code) {
    return <CopyCodeButton code={code} targetId={codeElementId(transaction)} size={size} />
  }
  if ((transaction.status === 'REJECTED' || transaction.status === 'CLOSED') && canCreate) {
    return (
      <Button type="button" variant="secondary" size={size} onClick={() => onReregister(transaction)}>
        <RotateCcw aria-hidden="true" />
        {t('truckVisits.reregister')}
      </Button>
    )
  }
  return null
}

function ContainerNumber({ transaction }: { transaction: TransactionOut }) {
  return (
    <span data-slot="container-number" className="mono-id whitespace-nowrap text-ink">
      {transaction.container_number_display}
    </span>
  )
}

interface VisitsTableProps {
  items: readonly TransactionOut[]
  loading: boolean
  actions: (transaction: TransactionOut, size: 'row' | 'default') => ReactNode
}

/** Bảng lượt xe (từ 640px). */
function VisitsTable({ items, loading, actions }: VisitsTableProps) {
  const { t } = useTranslation()

  const columns: DataTableColumn<TransactionOut>[] = [
    {
      id: 'truck-visit',
      header: t('truckVisits.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => <VisitCode transaction={row} />,
    },
    {
      id: 'kind',
      header: t('gateTransactions.columns.kind'),
      className: 'max-lg:min-w-32',
      cell: (row) => t(KIND_KEYS[row.kind]),
    },
    {
      id: 'container',
      header: t('gateTransactions.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => <ContainerNumber transaction={row} />,
    },
    {
      id: 'vessel',
      header: t('gateTransactions.columns.vessel'),
      className: 'max-lg:min-w-36',
      cell: (row) => row.vessel_visit?.label ?? NO_VALUE,
    },
    {
      id: 'expected-date',
      header: t('gateTransactions.columns.expectedDate'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <time dateTime={row.expected_date} className="tabular-nums">
          {displayDate(row.expected_date)}
        </time>
      ),
    },
    {
      id: 'status',
      header: t('gateTransactions.columns.status'),
      className: 'max-lg:min-w-56 lg:w-72 [overflow-wrap:normal]',
      cell: (row) => <VisitStatus transaction={row} gate={row.visit} />,
    },
    {
      id: 'actions',
      header: t('truckVisits.columns.actions'),
      className: 'whitespace-nowrap',
      cell: (row) => actions(row, 'row'),
    },
  ]

  return (
    <DataTable
      label={t('truckVisits.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      loading={loading}
      minWidthClassName="min-w-240"
    />
  )
}

/** Thẻ một lượt xe (dưới 640px): cùng nội dung với một dòng của bảng. */
function VisitCard({ transaction, actions }: { transaction: TransactionOut; actions: ReactNode }) {
  const { t } = useTranslation()

  return (
    <article
      aria-label={`${t(KIND_KEYS[transaction.kind])} ${transaction.container_number_display}`}
      data-slot="truck-visit-card"
      className="flex min-w-0 flex-col gap-3 rounded-xl border border-line bg-panel p-4"
    >
      <div className="flex flex-col gap-1">
        <p className="body font-semibold text-ink">{t(KIND_KEYS[transaction.kind])}</p>
        <ContainerNumber transaction={transaction} />
      </div>
      <VisitStatus transaction={transaction} gate={transaction.visit} />
      <dl className="flex flex-col border-t border-line">
        <CardRow label={t('truckVisits.columns.code')}>
          <VisitCode transaction={transaction} />
        </CardRow>
        <CardRow label={t('gateTransactions.columns.vessel')}>{transaction.vessel_visit?.label ?? NO_VALUE}</CardRow>
        <CardRow label={t('gateTransactions.columns.expectedDate')}>
          <time dateTime={transaction.expected_date} className="tabular-nums">
            {displayDate(transaction.expected_date)}
          </time>
        </CardRow>
      </dl>
      {actions}
    </article>
  )
}

function CardRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-h-10 flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line py-2">
      <dt className="label text-muted-foreground">{label}</dt>
      <dd className="body-sm min-w-0 break-words text-right text-ink">{children}</dd>
    </div>
  )
}

/** Lần tải đầu trên điện thoại: ba khung thẻ nền mist. */
function CardSkeleton() {
  return (
    <div aria-hidden="true" className="flex flex-col gap-3">
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="flex flex-col gap-2 rounded-xl border border-line p-4">
          <span className="block h-5 w-32 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-5 w-44 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-4 w-40 rounded-sm bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
    </div>
  )
}

/** Lỗi tải lần đầu: câu chung, câu của máy chủ (hoặc lỗi mạng), nút "Thử lại". */
function LoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()

  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('truckVisits.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  )
}
