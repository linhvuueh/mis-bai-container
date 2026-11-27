import { Link } from '@tanstack/react-router'
import { ChevronRight, OctagonX } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { listGateTransactions, type TransactionOut, type TransactionPageOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { clearDecision, peekDecision, type DecisionNotice } from '@/features/gate-transactions/decision-notice'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys, PENDING_LIST_LIMIT } from '@/features/gate-transactions/queries'
import { displayDate } from '@/features/gate-transactions/rules'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { cn } from '@/lib/utils'

// G1 · Chờ duyệt (/cho-duyet; FR-04, story 3.2 phần B), màn đầu của GATE trên điện thoại cho tới
// Epic 5. Bề mặt: Màn GATE, điện thoại · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo nút Sáng/Tối.
// Câu hỏi chính: hồ sơ nào đang chờ tôi duyệt? Khối lớn nhất là danh sách thẻ giao dịch `PENDING`
// của mọi doanh nghiệp, cũ nhất trước (GET /api/gate-transactions?status=PENDING&ordering=created_at
// &limit=200), tự cập nhật qua `usePolledQuery` kèm dòng độ mới.
//
// Mỗi thẻ là một link (cao ≥ 48px) mở hồ sơ /cho-duyet/<id>: loại giao dịch, số container (mono),
// doanh nghiệp, ngày dự kiến, và `chip-blocked` "Bị giữ" khi máy chủ báo `container_condition.held`
// (màn không tự tính). Chữ không dưới 15px. Trống: "Không có giao dịch chờ duyệt.". Lần tải đầu là
// khung thẻ nền mist; lỗi tải lần đầu là câu lỗi kèm "Thử lại"; poll lỗi thì giữ thẻ cũ và dòng độ
// mới báo dữ liệu có thể đã cũ.
//
// Vừa duyệt hoặc từ chối ở hồ sơ thì đầu danh sách có `banner-success` ("Đã duyệt GD-… Mã lượt
// LX-…", "Đã từ chối giao dịch của …"), không tự ẩn, không toast (decision-notice.ts).
//
// Máy tính (≥ 1024px, story 3.2 phần C; khung top bar, use-frame.ts): cùng dữ liệu và poll, trình bày
// theo chế độ Vận hành trong khung `page` (tối đa 1240px) như K1. Danh sách là bảng (data-table, cũ
// nhất trước, cột "Đăng ký lúc" mang `aria-sort`): loại, số container (`mono-id`, link mở hồ sơ),
// doanh nghiệp, ngày dự kiến, điều kiện (`chip-blocked` "Bị giữ" hoặc `chip-success` "Đủ điều kiện"),
// đăng ký lúc. Dải xác nhận, câu trống, dòng độ mới, "Đang hiện n/m" và lỗi tải như bản điện thoại, ở
// cỡ chữ máy tính. Đổi cỡ cửa sổ qua 1024px thì chỉ đổi cách trình bày (dải vừa quyết vẫn còn).

export function ApprovalListScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Kết quả vừa quyết, nhận một lần lúc mở màn rồi giữ trong state (rời màn là mất).
  const [notice] = useState(() => peekDecision(me.username))
  useEffect(() => clearDecision(), [])

  const pending = usePolledQuery<TransactionPageOut>({
    queryKey: gateTransactionKeys.pending,
    queryFn: (request) =>
      unwrap(
        listGateTransactions({
          query: { status: ['PENDING'], ordering: 'created_at', limit: PENDING_LIST_LIMIT },
          ...request,
        }),
      ),
  })

  const page = pending.data
  const shown = page?.items.length ?? 0
  const field = useFrame(me.role) === 'field'

  return (
    <AppShell me={me} heading={t(SCREENS['/cho-duyet'].titleKey)} width={screenWidth('/cho-duyet')}>
      {notice && <DecisionBanner notice={notice} />}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p role="status" className={cn(field ? 'label-field' : 'label', 'text-muted-foreground')}>
          {pending.loading ? t('gateTransactions.approval.loading') : ''}
        </p>
        {page && page.count > shown && (
          <p className={cn(field ? 'label-field' : 'body-sm', 'text-slate')}>
            {t('gateTransactions.approval.partial', { shown, count: page.count })}
          </p>
        )}
        {page && (
          <Freshness
            size={field ? 'field' : 'default'}
            updatedAt={pending.updatedAt}
            stale={pending.stale}
            refreshing={pending.refreshing}
            onRefresh={pending.refresh}
          />
        )}
      </div>

      {pending.error ? (
        <LoadError
          message={t('gateTransactions.approval.error')}
          error={pending.error}
          retrying={pending.refreshing}
          onRetry={pending.refresh}
          field={field}
        />
      ) : !field ? (
        page !== undefined && page.items.length === 0 ? (
          <div role="status" className="rounded-xl bg-panel p-4 sm:p-6">
            <p className="body text-pretty text-slate">{t('gateTransactions.approval.empty')}</p>
          </div>
        ) : (
          <PendingTable items={page?.items ?? []} loading={page === undefined} />
        )
      ) : page === undefined ? (
        <CardSkeleton />
      ) : page.items.length === 0 ? (
        <p role="status" className="body-field text-pretty text-slate">
          {t('gateTransactions.approval.empty')}
        </p>
      ) : (
        <ul aria-label={t('gateTransactions.approval.listLabel')} className="flex flex-col gap-3">
          {page.items.map((transaction) => (
            <li key={transaction.id}>
              <PendingCard transaction={transaction} />
            </li>
          ))}
        </ul>
      )}
    </AppShell>
  )
}

/** Dải kết quả vừa quyết, đầu danh sách. */
function DecisionBanner({ notice }: { notice: DecisionNotice }) {
  const { t } = useTranslation()

  return (
    <Banner
      variant="success"
      data-decision={notice.kind}
      title={
        notice.kind === 'approved'
          ? t('gateTransactions.approval.approved', { code: notice.code, truckVisit: notice.truckVisitCode })
          : t('gateTransactions.approval.rejected', { container: notice.containerNumber })
      }
    />
  )
}

/** Thẻ một giao dịch chờ duyệt: link mở hồ sơ. */
function PendingCard({ transaction }: { transaction: TransactionOut }) {
  const { t } = useTranslation()
  const held = transaction.container_condition.held

  return (
    <Link
      to="/cho-duyet/$id"
      params={{ id: String(transaction.id) }}
      data-slot="approval-card"
      className={cn(
        'flex min-h-12 flex-col gap-1 rounded-xl border border-line bg-panel p-4 text-ink no-underline',
        'transition-[border-color] duration-(--m-out) ease-control hover:border-ink hover:duration-(--m-in)',
        'motion-reduce:transition-none',
      )}
    >
      <span className="flex items-start justify-between gap-3">
        <span className="body-field min-w-0 font-semibold">{t(KIND_KEYS[transaction.kind])}</span>
        <ChevronRight aria-hidden="true" className="mt-1 size-5 shrink-0 text-slate" />
      </span>
      <span data-slot="container-number" className="font-mono text-[17px] leading-[1.3] font-medium tracking-[0.01em]">
        {transaction.container_number_display}
      </span>
      <span className="label-field min-w-0 break-words text-slate">{transaction.company.name}</span>
      <span className="label-field text-slate">
        {t('gateTransactions.approval.expectedDate', { date: displayDate(transaction.expected_date) })}
      </span>
      {held && (
        <span className="mt-2">
          <Chip variant="blocked" size="field">
            {t('gateTransactions.approval.held')}
          </Chip>
        </span>
      )}
    </Link>
  )
}

/** Bảng giao dịch chờ duyệt (máy tính): số container là link mở hồ sơ. */
function PendingTable({ items, loading }: { items: readonly TransactionOut[]; loading: boolean }) {
  const { t } = useTranslation()

  const columns: DataTableColumn<TransactionOut>[] = [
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
        <Link
          to="/cho-duyet/$id"
          params={{ id: String(row.id) }}
          data-slot="container-number"
          className="mono-id rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {row.container_number_display}
        </Link>
      ),
    },
    {
      id: 'company',
      header: t('gateTransactions.approval.detail.company'),
      cell: (row) => <span className="break-words">{row.company.name}</span>,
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
      id: 'condition',
      header: t('gateTransactions.approval.columns.condition'),
      className: '[overflow-wrap:normal]',
      cell: (row) =>
        row.container_condition.held ? (
          <Chip variant="blocked">{t('gateTransactions.approval.held')}</Chip>
        ) : (
          <Chip variant="success">{t('gateTransactions.approval.detail.eligible')}</Chip>
        ),
    },
    {
      id: 'created-at',
      header: t('gateTransactions.approval.columns.createdAt'),
      sort: 'ascending',
      className: 'whitespace-nowrap',
      cell: (row) => (
        <time dateTime={row.created_at} className="tabular-nums">
          {formatShortDateTime(row.created_at)}
        </time>
      ),
    },
  ]

  return (
    <DataTable
      label={t('gateTransactions.approval.listLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      loading={loading}
      minWidthClassName="min-w-200"
    />
  )
}

/** Lần tải đầu: ba khung thẻ nền mist (cũng dùng ở màn "Đã xử lý"). */
export function CardSkeleton() {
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

/** Lỗi tải lần đầu: câu chung (`message`), câu của máy chủ (hoặc lỗi mạng), nút "Thử lại".
 *  `field`: cỡ hiện trường (nút rộng hết khung, cao 48px); không thì cỡ máy tính như K1. Cũng dùng ở
 *  màn "Đã xử lý". */
export function LoadError({
  message,
  error,
  retrying,
  onRetry,
  field,
}: {
  message: string
  error: unknown
  retrying: boolean
  onRetry: () => void
  field: boolean
}) {
  const { t } = useTranslation()

  return (
    <div
      role="alert"
      className={cn('flex flex-col gap-3', field ? 'items-stretch' : 'items-start rounded-xl bg-panel p-4 sm:p-6')}
    >
      <div className="flex flex-col gap-1">
        <p className={cn('flex items-start gap-2 text-destructive', field ? 'body-field font-semibold' : 'body font-medium')}>
          <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-0.5')} />
          <span>{message}</span>
        </p>
        <p className={cn(field ? 'label-field' : 'body-sm', 'text-pretty text-slate')}>{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" className={field ? 'h-12' : undefined} pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  )
}
