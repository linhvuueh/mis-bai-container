import { Link } from '@tanstack/react-router'
import { ChevronLeft, Eye, EyeOff } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { getTruckVisitMonitor, type TruckVisitMonitorOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { attemptKindChip } from '@/features/gate-in/lane-errors'
import { photoFileUrl } from '@/features/gate-photos/rules'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { truckVisitMonitorKeys } from '@/features/truck-visit-monitor/queries'
import {
  attemptRows,
  attemptStatusKey,
  dwellFor,
  hasOpenAttempt,
  personalView,
  statusChip,
  WAITING_CHIP,
  type PersonalField,
  type PhotoRow,
  type StatusFilter,
} from '@/features/truck-visit-monitor/rules'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatMinuteDateTime, formatShortDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { usePolledQuery } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'

// D6 · Lượt xe, chi tiết (/luot-xe-cong/<mã LX>; UX-DR57, UX-DR39, AD-18; story 5.10 phần B), trang con
// của D6. Chỉ xem. Khối: mã lượt (`mono-key`) và trạng thái; "Giao dịch" (loại, container, chuyến, doanh
// nghiệp); "Cổng" (làn vào, giờ vào, làn ra, giờ ra, thời gian trong cảng, block–bay khi có ô); "Dữ liệu
// cá nhân" (biển số, tài xế, ảnh); "Các lần thử ở làn" (mới nhất trước).
//
// Đọc GET /api/truck-visits/{code}/monitor qua `usePolledQuery` (3 giây). Lần tải đầu, "Làm mới" và
// "Thử lại" không gắn header poll (thao tác của người dùng), nên mỗi lần như vậy máy chủ ghi một nhật ký
// "xem đầy đủ" (Điều độ/Quản trị); các lần poll tự động mang `X-MIS-Poll: 1` và không ghi. Màn không gọi
// thêm gì để ghi nhật ký. Lượt đã ra cổng (GATED_OUT) thì thôi poll (dữ liệu không đổi nữa, mỗi phản hồi
// lại mang đủ dữ liệu cá nhân); "Làm mới" vẫn dùng được.
//
// h1 là mã lượt (như D7 lấy số container làm h1). Bộ lọc của danh sách (`?trang-thai=`) đi theo link vào
// chi tiết và về lại danh sách. Số container mở D7, kèm mã giao dịch.
//
// Dữ liệu cá nhân (UX-DR39): máy chủ đã che theo vai trò, màn không tự che và không tự mở.
// - Biển số hiện đúng chuỗi máy chủ trả; bản che (Quản lý) kèm chú thích "Đã che theo quyền của bạn".
//   Không có `aria-label` hay chữ ẩn nào mang bản đầy đủ.
// - Quản lý (`personal_data_hidden`): tài xế và ảnh là "Ẩn với vai trò của bạn"; không có nút ảnh, không
//   gọi API ảnh.
// - Ảnh (Điều độ/Quản trị): mỗi ảnh một dòng "Ảnh 1 · LX-… · HH:MM" kèm nguồn, và nút "Xem ảnh". Không tự
//   tải ảnh thu nhỏ: chỉ khi bấm "Xem ảnh" ảnh mới mở tại chỗ (GET /api/gate/photos/{id}/file), và mỗi lần
//   tải máy chủ ghi một nhật ký. "Ẩn ảnh" chỉ ẩn ảnh đã tải (không tải lại khi mở lại). Tải lỗi (ảnh đã
//   dọn, mất quyền, mạng) thì câu lỗi kèm "Thử lại".
// - Chưa có dữ liệu (chưa nhập, hay đã dọn sau 90 ngày): "—".
//
// 404: "Không tìm thấy lượt xe này." kèm link về danh sách. Lỗi khác lần đầu: câu lỗi kèm "Thử lại".

const NO_VALUE = '—'
const CODE_ID = 'd6-ma-luot'

export function TruckVisitMonitorDetailScreen({ me, code, filter }: { me: Me; code: string; filter: StatusFilter | undefined }) {
  const { t } = useTranslation()
  // Lượt đã ra cổng thì thôi poll (không quay lại trạng thái trước); "Làm mới" vẫn tải lại.
  const [gatedOut, setGatedOut] = useState(false)
  const visit = usePolledQuery<TruckVisitMonitorOut>({
    queryKey: truckVisitMonitorKeys.detail(code),
    queryFn: (request) => unwrap(getTruckVisitMonitor({ path: { code }, ...request })),
    paused: gatedOut,
  })
  if (visit.data?.status === 'GATED_OUT' && !gatedOut) setGatedOut(true)
  const loadError = visit.error ? toApiError(visit.error) : null
  const notFound = loadError?.status === 404

  return (
    <AppShell
      me={me}
      heading={visit.data?.code ?? code}
      headingClassName="font-mono"
      width={screenWidth('/luot-xe-cong')}
      breadcrumb={<BackLink filter={filter} />}
    >
      {notFound ? (
        <div role="status" className="flex flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-ink">{t('truckVisitMonitor.detail.notFound')}</p>
          <Button asChild variant="secondary">
            <Link to="/luot-xe-cong" search={{ 'trang-thai': filter }}>
              {t('truckVisitMonitor.detail.backToList')}
            </Link>
          </Button>
        </div>
      ) : visit.data ? (
        <>
          <div className="flex justify-end">
            <Freshness updatedAt={visit.updatedAt} stale={visit.stale} refreshing={visit.refreshing} onRefresh={visit.refresh} />
          </div>
          <VisitDetail visit={visit.data} />
        </>
      ) : loadError ? (
        <LoadError
          message={t('truckVisitMonitor.detail.loadError')}
          error={visit.error}
          retrying={visit.refreshing}
          onRetry={visit.refresh}
        />
      ) : (
        <DetailSkeleton />
      )}
    </AppShell>
  )
}

/** Link nhỏ trên h1 về danh sách D6. */
function BackLink({ filter }: { filter: StatusFilter | undefined }) {
  const { t } = useTranslation()
  return (
    <Link
      to="/luot-xe-cong"
      search={{ 'trang-thai': filter }}
      className="body-sm -ml-1 inline-flex min-h-11 items-center gap-1 self-start rounded-md pr-2 font-medium text-slate no-underline hover:text-ink"
    >
      <ChevronLeft aria-hidden="true" className="size-5" />
      {t(SCREENS['/luot-xe-cong'].titleKey)}
    </Link>
  )
}

function VisitDetail({ visit }: { visit: TruckVisitMonitorOut }) {
  const { t } = useTranslation()
  const now = useServerNow()
  const transaction = visit.transaction
  const chip = statusChip(visit.status)
  const dwell = dwellFor(visit, now)
  const personal = personalView(visit)
  const attempts = attemptRows(visit.lane_attempts)

  return (
    <div className="flex min-w-0 flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <section aria-labelledby={`${CODE_ID}-nhan`} className="flex flex-col items-start gap-3">
        <h2 id={`${CODE_ID}-nhan`} className="label text-muted-foreground">
          {t('truckVisitMonitor.detail.code')}
        </h2>
        <p data-slot="monitor-code" className="mono-key break-all text-ink">
          {visit.code}
        </p>
        <span data-slot="monitor-status" data-status={visit.status} className="flex flex-wrap items-center gap-1.5">
          <Chip variant={chip.variant}>{t(chip.key)}</Chip>
          {hasOpenAttempt(visit.lane_attempts) && (
            <Chip variant={WAITING_CHIP.variant} data-slot="monitor-waiting">
              {t(WAITING_CHIP.key)}
            </Chip>
          )}
        </span>
      </section>

      <Block id="d6-giao-dich" heading={t('truckVisitMonitor.detail.transaction')}>
        <Row label={t('truckVisitMonitor.detail.transactionCode')}>
          <span data-slot="transaction-code" className="mono-id">
            {transaction.code ?? NO_VALUE}
          </span>
        </Row>
        <Row label={t('truckVisitMonitor.columns.kind')}>{t(KIND_KEYS[transaction.kind])}</Row>
        <Row label={t('truckVisitMonitor.columns.container')}>
          <Link
            to="/container/$number"
            params={{ number: transaction.container_number }}
            data-slot="container-number"
            className="mono-id rounded-sm text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
          >
            {transaction.container_number_display}
          </Link>
        </Row>
        <Row label={t('truckVisitMonitor.detail.vessel')}>{transaction.vessel_visit?.label ?? NO_VALUE}</Row>
        <Row label={t('truckVisitMonitor.columns.company')}>{transaction.company.name}</Row>
      </Block>

      <Block id="d6-cong" heading={t('truckVisitMonitor.detail.gate')}>
        <Row label={t('truckVisitMonitor.detail.laneIn')}>
          <span data-slot="lane-in">{visit.lane_in?.label ?? NO_VALUE}</span>
        </Row>
        <Row label={t('truckVisitMonitor.columns.gatedInAt')}>
          <FullTime value={visit.gated_in_at} slot="gated-in-at" />
        </Row>
        <Row label={t('truckVisitMonitor.detail.laneOut')}>
          <span data-slot="lane-out">{visit.lane_out?.label ?? NO_VALUE}</span>
        </Row>
        <Row label={t('truckVisitMonitor.detail.gatedOutAt')}>
          <FullTime value={visit.gated_out_at} slot="gated-out-at" />
        </Row>
        <Row label={t('truckVisitMonitor.columns.dwell')}>
          <span data-slot="dwell">{dwell ? t(dwell.key, dwell.values) : NO_VALUE}</span>
        </Row>
        {visit.slot && (
          <Row label={t('truckVisits.gate.blockBayLabel')}>
            <span data-slot="block-bay" className="field-key break-words">
              {t('truckVisits.gate.blockBay', { block: visit.slot.block_code, bay: visit.slot.bay })}
            </span>
          </Row>
        )}
      </Block>

      <Block id="d6-du-lieu-ca-nhan" heading={t('truckVisitMonitor.detail.personal')}>
        <Row label={t('truckVisitMonitor.detail.plate')}>
          <span className="flex flex-col gap-0.5">
            <PersonalText field={personal.plate} slot="plate" className="mono-id" />
            {personal.plateMasked && (
              <span data-slot="plate-masked" className="body-sm text-slate">
                {t('truckVisitMonitor.detail.plateMasked')}
              </span>
            )}
          </span>
        </Row>
        <Row label={t('truckVisitMonitor.detail.driver')}>
          <PersonalText field={personal.driver} slot="driver" />
        </Row>
        <Row label={t('truckVisitMonitor.detail.photos')}>
          {personal.photos.kind === 'value' ? (
            <ul aria-label={t('truckVisitMonitor.photos.listLabel')} data-slot="photos" className="flex flex-col gap-2">
              {personal.photos.value.map((photo) => (
                <PhotoItem key={photo.id} photo={photo} />
              ))}
            </ul>
          ) : (
            <PersonalText field={personal.photos} slot="photos" />
          )}
        </Row>
      </Block>

      <section aria-labelledby="d6-lan-thu" className="flex flex-col gap-2">
        <h2 id="d6-lan-thu" className="label text-muted-foreground">
          {t('truckVisitMonitor.attempts.heading')}
        </h2>
        {attempts.length === 0 ? (
          <p data-slot="attempts-empty" className="body-sm text-slate">
            {t('truckVisitMonitor.attempts.empty')}
          </p>
        ) : (
          <div className="min-w-0 overflow-x-auto">
            <table data-slot="attempts" className="body-sm w-full min-w-160 border-collapse text-left">
              <caption className="sr-only">{t('truckVisitMonitor.attempts.tableLabel')}</caption>
              <thead>
                <tr className="border-b border-line">
                  <th scope="col" className="label py-2 pr-4 font-medium text-muted-foreground">{t('truckVisitMonitor.attempts.kind')}</th>
                  <th scope="col" className="label py-2 pr-4 font-medium text-muted-foreground">{t('truckVisitMonitor.attempts.lane')}</th>
                  <th scope="col" className="label py-2 pr-4 font-medium text-muted-foreground">{t('truckVisitMonitor.attempts.status')}</th>
                  <th scope="col" className="label py-2 pr-4 font-medium text-muted-foreground">{t('truckVisitMonitor.attempts.openedAt')}</th>
                  <th scope="col" className="label py-2 font-medium text-muted-foreground">{t('truckVisitMonitor.attempts.closedAt')}</th>
                </tr>
              </thead>
              <tbody>
                {attempts.map((attempt) => {
                  const kind = attemptKindChip(attempt.kind)
                  return (
                    <tr key={attempt.id} data-slot="attempt" data-attempt-status={attempt.status} className="border-b border-line">
                      <td className="py-2 pr-4">
                        <Chip variant={kind.variant}>{t(kind.labelKey)}</Chip>
                      </td>
                      <td className="py-2 pr-4 whitespace-nowrap">{attempt.lane_label}</td>
                      <td className="py-2 pr-4">{t(attemptStatusKey(attempt.status, attempt.lane_direction))}</td>
                      <td className="py-2 pr-4 whitespace-nowrap">
                        <ShortTime value={attempt.created_at} />
                      </td>
                      <td className="py-2 whitespace-nowrap">
                        <ShortTime value={attempt.closed_at} />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

/** Một khối có tiêu đề nhỏ và các dòng nhãn/giá trị. */
function Block({ id, heading, children }: { id: string; heading: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <h2 id={id} className="label text-muted-foreground">
        {heading}
      </h2>
      <dl className="flex flex-col border-t border-line">{children}</dl>
    </section>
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

/** Giá trị cá nhân: chuỗi máy chủ trả, "—" khi chưa có, "Ẩn với vai trò của bạn" khi máy chủ ẩn. */
function PersonalText<T>({ field, slot, className }: { field: PersonalField<T>; slot: string; className?: string }) {
  const { t } = useTranslation()
  if (field.kind === 'hidden') {
    return (
      <span data-slot={slot} data-hidden="" className="text-slate">
        {t('truckVisitMonitor.detail.hidden')}
      </span>
    )
  }
  if (field.kind === 'none' || typeof field.value !== 'string') return <span data-slot={slot}>{NO_VALUE}</span>
  return (
    <span data-slot={slot} className={className}>
      {field.value}
    </span>
  )
}

/** Một ảnh: nhãn, nguồn, nút "Xem ảnh"/"Ẩn ảnh". Ảnh chỉ tải khi mở lần đầu (mỗi lần tải là một nhật
 *  ký); "Ẩn ảnh" chỉ ẩn, ảnh vẫn giữ trong trang nên mở lại không tải lại. Tải lỗi: câu lỗi kèm "Thử lại". */
function PhotoItem({ photo }: { photo: PhotoRow }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  // Đã bấm "Xem ảnh" ít nhất một lần: `<img>` được gắn và giữ tới khi rời trang.
  const [requested, setRequested] = useState(false)
  const [failed, setFailed] = useState(false)
  // Lần thử lại (đổi `key` và thêm tham số vào URL để trình duyệt tải lại thật, không dùng lỗi cũ).
  const [attempt, setAttempt] = useState(0)
  const label = t(photo.label.key, photo.label.values)
  const imageId = `d6-anh-${photo.id}`
  const src = attempt === 0 ? photoFileUrl(photo.id) : `${photoFileUrl(photo.id)}?thu-lai=${attempt}`

  function toggle() {
    setOpen((value) => !value)
    setRequested(true)
  }

  return (
    <li data-slot="photo" data-photo-id={photo.id} className="flex flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-ink">{label}</span>
        <span className="text-slate">· {t(photo.source.key)}</span>
        <Button
          variant="secondary"
          size="row"
          aria-expanded={open}
          aria-controls={requested ? imageId : undefined}
          onClick={toggle}
        >
          {open ? <EyeOff aria-hidden="true" className="size-4" /> : <Eye aria-hidden="true" className="size-4" />}
          {open ? t('truckVisitMonitor.photos.hide') : t('truckVisitMonitor.photos.view')}
        </Button>
      </div>
      {requested && (
        <div id={imageId} className={cn('flex flex-col items-start gap-2', !open && 'hidden')}>
          {failed ? (
            <div role="alert" data-slot="photo-error" className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <p className="body-sm text-destructive">{t('truckVisitMonitor.photos.loadError')}</p>
              <Button
                variant="secondary"
                size="row"
                onClick={() => {
                  setFailed(false)
                  setAttempt((value) => value + 1)
                }}
              >
                {t('loadError.retry')}
              </Button>
            </div>
          ) : (
            <img
              key={attempt}
              src={src}
              alt={label}
              onError={() => setFailed(true)}
              className="max-h-120 w-auto max-w-full rounded-md border border-line object-contain"
            />
          )}
        </div>
      )}
    </li>
  )
}

/** Giờ đủ ngày "14:00 15/11/2026", hoặc "—" khi chưa có hay không đọc được. */
function FullTime({ value, slot }: { value: string | null; slot: string }) {
  if (!value || !Number.isFinite(Date.parse(value))) return <span data-slot={slot}>{NO_VALUE}</span>
  return (
    <time data-slot={slot} dateTime={value} className="tabular-nums">
      {formatMinuteDateTime(value)}
    </time>
  )
}

/** Giờ ngắn "09:38 26/11", hoặc "—". */
function ShortTime({ value }: { value: string | null }) {
  if (!value || !Number.isFinite(Date.parse(value))) return <span>{NO_VALUE}</span>
  return (
    <time dateTime={value} className="tabular-nums">
      {formatShortDateTime(value)}
    </time>
  )
}

/** Đang tải: khung đúng hình nền mist, kèm chữ trạng thái. */
function DetailSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy="true" className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('truckVisitMonitor.detail.loading')}
      </p>
      <span aria-hidden="true" className="block h-8 w-48 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      {Array.from({ length: 6 }, (_, index) => (
        <span key={index} aria-hidden="true" className="block h-5 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      ))}
    </div>
  )
}
