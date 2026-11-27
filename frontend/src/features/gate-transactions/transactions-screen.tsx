import { Link } from '@tanstack/react-router'
import { OctagonX, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { listGateTransactions, type TransactionOut, type TransactionPageOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { CopyCodeButton } from '@/features/gate-transactions/copy-code-button'
import { KIND_KEYS, STATUS_CHIPS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys, TRANSACTION_LIST_LIMIT } from '@/features/gate-transactions/queries'
import { CREATE_GATE_TRANSACTION } from '@/features/gate-transactions/rules'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { containerNumberParts } from '@/lib/container-number'
import { toApiError } from '@/lib/errors'
import { formatCalendarDate } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'

// K1 · Giao dịch (FR-04, UX-DR42), màn đầu của Khách hàng. Bề mặt: Cổng khách hàng, máy tính · Chế
// độ: Vận hành · Núm 3/2/5 · Theme: theo nút Sáng/Tối. Câu hỏi chính: giao dịch của tôi đang ở bước
// nào? Khối lớn nhất là bảng giao dịch (data-table, mới nhất trước như máy chủ trả): loại, số
// container (tách nhóm bằng khoảng cách CSS, sao chép ra chuỗi liền), chuyến (nhãn hoặc "—"), ngày
// dự kiến (dd/mm/yyyy), trạng thái (`chip-pending` "Chờ duyệt", `chip-success` "Đã duyệt",
// `chip-blocked` "Từ chối"; chip luôn có icon và chữ), mã lượt (dòng đã duyệt: `LX-…` cỡ `mono-key`
// kèm nút "Sao chép mã lượt", copy-code-button.tsx, story 3.3; chưa có thì "—").
//
// Dữ liệu từ GET /api/gate-transactions?limit=200, tự cập nhật qua `usePolledQuery` (3 giây; GATE
// duyệt thì dòng đổi trong ≤ 5 giây) kèm dòng độ mới "Cập nhật n giây trước" + "Làm mới". Máy chủ
// chỉ trả giao dịch của doanh nghiệp đang đăng nhập; màn không lọc gì thêm. Trạng thái: lần tải đầu
// là skeleton của bảng; lỗi tải lần đầu là thông điệp kèm "Thử lại"; poll lỗi thì giữ dòng cũ và dòng
// độ mới báo dữ liệu có thể đã cũ. Chưa có giao dịch: "Chưa có giao dịch nào. Đăng ký giao dịch đầu
// tiên." kèm nút. Tổng lớn hơn số dòng thì ghi "Đang hiện n/tổng giao dịch".
//
// Nút chính "Đăng ký giao dịch" (quyền `create_gate_transaction`) mở K2 /giao-dich/dang-ky. Theo dõi
// lượt xe và "Đăng ký lại" ở K3 · Lượt xe (/luot-xe, story 3.3).

export function TransactionsScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const canCreate = me.permissions.includes(CREATE_GATE_TRANSACTION)

  const transactions = usePolledQuery<TransactionPageOut>({
    queryKey: gateTransactionKeys.list,
    queryFn: (request) => unwrap(listGateTransactions({ query: { limit: TRANSACTION_LIST_LIMIT }, ...request })),
  })

  const page = transactions.data
  const shown = page?.items.length ?? 0
  const empty = page !== undefined && page.items.length === 0

  return (
    <AppShell me={me} heading={t(SCREENS['/giao-dich'].titleKey)} width={screenWidth('/giao-dich')}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {/* Chỉ khi đã có dòng: đang tải lần đầu chưa biết danh sách có trống không (trống thì nút nằm
              trong khối trống). */}
          {canCreate && page && page.items.length > 0 && <CreateButton />}
          {page && page.count > shown && (
            <p className="body-sm text-slate">{t('gateTransactions.partial', { shown, count: page.count })}</p>
          )}
          <p role="status" className="label text-muted-foreground">
            {transactions.loading ? t('gateTransactions.loading') : ''}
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
          <p className="body text-pretty text-slate">{t('gateTransactions.empty')}</p>
          {canCreate && <CreateButton />}
        </div>
      ) : (
        <TransactionsTable items={page?.items ?? []} loading={transactions.loading} />
      )}
    </AppShell>
  )
}

function CreateButton() {
  const { t } = useTranslation()

  return (
    <Button asChild>
      <Link to="/giao-dich/dang-ky">
        <Plus aria-hidden="true" />
        {t('gateTransactions.create')}
      </Link>
    </Button>
  )
}

/** Ô không có giá trị (chưa có chuyến, chưa có mã lượt). */
const NO_VALUE = '—'

function TransactionsTable({ items, loading }: { items: readonly TransactionOut[]; loading: boolean }) {
  const { t } = useTranslation()

  const columns: DataTableColumn<TransactionOut>[] = [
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
      cell: (row) => <ContainerNumber number={row.container_number} display={row.container_number_display} />,
    },
    {
      id: 'vessel',
      header: t('gateTransactions.columns.vessel'),
      className: 'max-lg:min-w-40',
      cell: (row) => row.vessel_visit?.label ?? NO_VALUE,
    },
    {
      id: 'expected-date',
      header: t('gateTransactions.columns.expectedDate'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <time dateTime={row.expected_date} className="tabular-nums">
          {formatCalendarDate(row.expected_date)}
        </time>
      ),
    },
    {
      id: 'status',
      header: t('gateTransactions.columns.status'),
      className: 'max-lg:min-w-32 [overflow-wrap:normal]',
      cell: (row) => {
        const chip = STATUS_CHIPS[row.status]
        return <Chip variant={chip.variant}>{t(chip.labelKey)}</Chip>
      },
    },
    {
      id: 'truck-visit',
      header: t('gateTransactions.columns.truckVisit'),
      className: 'whitespace-nowrap',
      cell: (row) => (row.truck_visit_code ? <TruckVisitCode id={row.id} code={row.truck_visit_code} /> : NO_VALUE),
    },
  ]

  return (
    <DataTable
      label={t('gateTransactions.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      loading={loading}
      minWidthClassName="min-w-200"
    />
  )
}

/** Mã lượt của dòng đã duyệt: `LX-…` cỡ `mono-key` (giá trị Khách hàng gửi tài xế) kèm "Sao chép mã
 *  lượt"; không chép được thì mã này được bôi chọn sẵn. */
function TruckVisitCode({ id, code }: { id: number; code: string }) {
  const elementId = `k1-ma-luot-${id}`

  return (
    <div className="flex flex-col items-start gap-2 py-1">
      <span id={elementId} data-slot="truck-visit-code" className="mono-key text-ink">
        {code}
      </span>
      <CopyCodeButton code={code} targetId={elementId} size="row" />
    </div>
  )
}

/** Số container: tách nhóm bằng khoảng cách CSS, không phải ký tự, nên sao chép ra chuỗi liền
 *  (như src/features/yard-block/cell-panel.tsx); số không đúng dạng thì hiện nguyên dạng máy chủ
 *  trả. */
function ContainerNumber({ number, display }: { number: string; display: string }) {
  const parts = containerNumberParts(number)

  return (
    <span className="mono-id text-ink" data-slot="container-number">
      {parts ? (
        <>
          {/* Trình đọc màn hình đọc dạng tách nhóm; phần này không vào bản sao chép. */}
          <span className="sr-only select-none">{display}</span>
          <span aria-hidden="true">
            {parts[0]}
            <span className="ml-[0.5ch]">{parts[1]}</span>
            <span className="ml-[0.5ch]">{parts[2]}</span>
          </span>
        </>
      ) : (
        display
      )}
    </span>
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
          <span>{t('gateTransactions.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  )
}
