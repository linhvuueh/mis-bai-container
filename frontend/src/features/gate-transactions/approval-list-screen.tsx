import { Link } from '@tanstack/react-router'
import { ChevronRight, OctagonX } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { listGateTransactions, type TransactionOut, type TransactionPageOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { clearDecision, peekDecision, type DecisionNotice } from '@/features/gate-transactions/decision-notice'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys, PENDING_LIST_LIMIT } from '@/features/gate-transactions/queries'
import { displayDate } from '@/features/gate-transactions/rules'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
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

  return (
    <AppShell me={me} heading={t(SCREENS['/cho-duyet'].titleKey)}>
      {notice && <DecisionBanner notice={notice} />}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p role="status" className="label-field text-muted-foreground">
          {pending.loading ? t('gateTransactions.approval.loading') : ''}
        </p>
        {page && page.count > shown && (
          <p className="label-field text-slate">{t('gateTransactions.approval.partial', { shown, count: page.count })}</p>
        )}
        {page && (
          <Freshness
            size="field"
            updatedAt={pending.updatedAt}
            stale={pending.stale}
            refreshing={pending.refreshing}
            onRefresh={pending.refresh}
          />
        )}
      </div>

      {pending.error ? (
        <LoadError error={pending.error} retrying={pending.refreshing} onRetry={pending.refresh} />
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

/** Lần tải đầu: ba khung thẻ nền mist. */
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
    <div role="alert" className="flex flex-col items-stretch gap-3">
      <div className="flex flex-col gap-1">
        <p className="body-field flex items-start gap-2 font-semibold text-destructive">
          <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
          <span>{t('gateTransactions.approval.error')}</span>
        </p>
        <p className="label-field text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" className="h-12" pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  )
}
