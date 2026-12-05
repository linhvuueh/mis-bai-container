import { Link } from '@tanstack/react-router'
import { ChevronLeft, OctagonX } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { getTruckVisit, type TruckVisitOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Freshness } from '@/components/ui/freshness'
import { CopyCodeButton } from '@/features/gate-transactions/copy-code-button'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { truckVisitKeys } from '@/features/gate-transactions/queries'
import { displayDate } from '@/features/gate-transactions/rules'
import { VisitStatus } from '@/features/gate-transactions/visit-status'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatMinuteDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'

// K3 · một lượt xe (/luot-xe/<mã LX>; FR-08, story 3.3), trang con của K3. Bề mặt: Cổng khách hàng,
// máy tính và điện thoại · Chế độ: Vận hành · Núm 3/2/5 · Theme: theo nút Sáng/Tối. Câu hỏi chính:
// tài xế cần đọc mã nào, xe đi được chưa? Giá trị to nhất của màn là mã lượt cỡ `mono-key`, ngay dưới
// là "Sao chép mã lượt" (copy-code-button.tsx). Sau đó là trạng thái (visit-status.tsx: chip, "Chưa có
// block–bay. Hiện sau khi xe gate-in.", hoặc chip gate kèm block–bay / thời gian trong cảng, "Bị giữ"
// kèm lý do theo máy chủ) và các dòng loại, container, chuyến, ngày dự kiến, doanh nghiệp, giờ vào cổng
// và giờ ra cổng (story 5.8 phần C). Trạng thái gate đọc từ chính `TruckVisitOut` (`status`,
// `gated_in_at`, `gated_out_at`, `slot`), không từ `transaction.visit` lồng bên trong. Không hiện làn
// hay biển số.
//
// Đọc GET /api/truck-visits/{code} qua `usePolledQuery` (3 giây) kèm dòng độ mới. Máy chủ bỏ khoảng
// trắng và không phân biệt hoa thường; lượt của doanh nghiệp khác là 404 như mã không có, nên màn chỉ
// hiện "Không tìm thấy lượt xe này." kèm link về danh sách, không lộ gì thêm. Lỗi khác khi tải lần đầu:
// câu lỗi kèm "Thử lại".

const CODE_ID = 'k3-ma-luot'
/** Dòng không có giá trị (chưa có chuyến: loại khác hạ hàng xuất; chưa vào hoặc chưa ra cổng). */
const NO_VALUE = '—'

export function TruckVisitScreen({ me, code }: { me: Me; code: string }) {
  const { t } = useTranslation()
  const visit = usePolledQuery<TruckVisitOut>({
    queryKey: truckVisitKeys.detail(code),
    queryFn: (request) => unwrap(getTruckVisit({ path: { code }, ...request })),
  })
  const loadError = visit.error ? toApiError(visit.error) : null
  const notFound = loadError?.status === 404

  return (
    <AppShell
      me={me}
      heading={t('shell.screens.luot-xe-chi-tiet')}
      width={screenWidth('/luot-xe')}
      breadcrumb={<BackLink />}
    >
      {notFound ? (
        <div role="status" className="flex flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-ink">{t('truckVisits.detail.notFound')}</p>
          <Button asChild variant="secondary">
            <Link to="/luot-xe">{t('truckVisits.detail.backToList')}</Link>
          </Button>
        </div>
      ) : visit.data ? (
        <>
          <div className="flex justify-end">
            <Freshness
              updatedAt={visit.updatedAt}
              stale={visit.stale}
              refreshing={visit.refreshing}
              onRefresh={visit.refresh}
            />
          </div>
          <VisitDetail visit={visit.data} />
        </>
      ) : loadError ? (
        <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
          <div className="flex flex-col gap-1">
            <p className="body flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
              <span>{t('truckVisits.detail.loadError')}</span>
            </p>
            <p className="body-sm text-pretty text-slate">{loadError.message}</p>
          </div>
          <Button variant="secondary" pending={visit.refreshing} onClick={visit.refresh}>
            {visit.refreshing ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
          </Button>
        </div>
      ) : (
        <DetailSkeleton />
      )}
    </AppShell>
  )
}

/** Link nhỏ trên h1 về danh sách lượt xe. */
function BackLink() {
  const { t } = useTranslation()

  return (
    <Link
      to="/luot-xe"
      className="body-sm -ml-1 inline-flex min-h-11 items-center gap-1 self-start rounded-md pr-2 font-medium text-slate no-underline hover:text-ink"
    >
      <ChevronLeft aria-hidden="true" className="size-5" />
      {t(SCREENS['/luot-xe'].titleKey)}
    </Link>
  )
}

function VisitDetail({ visit }: { visit: TruckVisitOut }) {
  const { t } = useTranslation()
  const transaction = visit.transaction

  return (
    <div className="flex min-w-0 flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <section aria-labelledby={`${CODE_ID}-nhan`} className="flex flex-col items-start gap-3">
        <h2 id={`${CODE_ID}-nhan`} className="label text-muted-foreground">
          {t('truckVisits.detail.code')}
        </h2>
        <p id={CODE_ID} data-slot="truck-visit-code" className="mono-key break-all text-ink">
          {visit.code}
        </p>
        <CopyCodeButton code={visit.code} targetId={CODE_ID} />
      </section>

      <VisitStatus
        transaction={transaction}
        gate={{ status: visit.status, gated_in_at: visit.gated_in_at, gated_out_at: visit.gated_out_at, slot: visit.slot }}
      />

      <section aria-labelledby="k3-giao-dich" className="flex flex-col gap-2">
        <h2 id="k3-giao-dich" className="label text-muted-foreground">
          {t('truckVisits.detail.transaction')}
        </h2>
        <dl data-slot="visit-rows" className="flex flex-col border-t border-line">
          <Row label={t('gateTransactions.columns.kind')}>{t(KIND_KEYS[transaction.kind])}</Row>
          <Row label={t('gateTransactions.columns.container')}>
            <span data-slot="container-number" className="mono-id">
              {transaction.container_number_display}
            </span>
          </Row>
          <Row label={t('gateTransactions.columns.vessel')}>{transaction.vessel_visit?.label ?? NO_VALUE}</Row>
          <Row label={t('gateTransactions.columns.expectedDate')}>
            <time dateTime={transaction.expected_date} className="tabular-nums">
              {displayDate(transaction.expected_date)}
            </time>
          </Row>
          <Row label={t('truckVisits.detail.company')}>{transaction.company.name}</Row>
          <Row label={t('truckVisits.gate.gatedInRow')}>
            <GateTime value={visit.gated_in_at} slot="gated-in-at" />
          </Row>
          <Row label={t('truckVisits.gate.gatedOutRow')}>
            <GateTime value={visit.gated_out_at} slot="gated-out-at" />
          </Row>
        </dl>
      </section>
    </div>
  )
}

/** Giờ vào hoặc ra cổng đủ ngày ("14:00 15/11/2026"), hoặc "—" khi chưa có hay không đọc được (như
 *  truck-visits.ts `gateView`). */
function GateTime({ value, slot }: { value: string | null | undefined; slot: string }) {
  if (!value || !Number.isFinite(Date.parse(value))) return <span data-slot={slot}>{NO_VALUE}</span>

  return (
    <time data-slot={slot} dateTime={value} className="tabular-nums">
      {formatMinuteDateTime(value)}
    </time>
  )
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-h-10 flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-line py-2 sm:flex-nowrap">
      <dt className="label text-muted-foreground sm:w-48 sm:shrink-0">{label}</dt>
      <dd className="body-sm min-w-0 break-words text-ink">{children}</dd>
    </div>
  )
}

/** Đang tải: khung đúng hình nền mist, kèm chữ trạng thái. */
function DetailSkeleton() {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('truckVisits.detail.loading')}
      </p>
      <span aria-hidden="true" className="block h-8 w-48 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      <span aria-hidden="true" className="block h-11 w-44 rounded-sm bg-mist motion-safe:animate-pulse" />
      {Array.from({ length: 4 }, (_, index) => (
        <span key={index} aria-hidden="true" className="block h-5 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      ))}
    </div>
  )
}
