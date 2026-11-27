import { useNavigate } from '@tanstack/react-router'
import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { ContainerVisitOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import {
  AlertResolveAction,
  CustomsStatusAction,
  FactsNoticeBanner,
} from '@/features/containers/container-facts-actions'
import { canResolveAlerts, canSetCustoms, openVisitOf } from '@/features/containers/facts'
import { useContainerLookup } from '@/features/containers/queries'
import { conditionKind } from '@/features/containers/rules'
import { useFactsBlocks } from '@/features/containers/use-facts-blocks'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { checkContainerNumber, formatContainerNumber, normalizeContainerNumber } from '@/lib/container-number'
import { toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// G5 · Container (/tra-cuu-container, /tra-cuu-container/<số>; FR-05, FR-06, UX-DR49, UX-DR58; story
// 3.4 phần B), mục ngay sau "Đã xử lý" của GATE. Bề mặt: Màn GATE · Chế độ: Hiện trường (điện thoại,
// núm 1/1/4) hoặc Vận hành (máy tính ≥ 1024px, khung top bar, núm 2/2/7) · Theme: theo nút Sáng/Tối.
// Câu hỏi chính: container này có được xếp/giao không, vướng gì, và gỡ được ngay không?
//
// - Đầu trang luôn có ô số container dùng chung (container-number-input.tsx) và nút "Tra cứu" (Enter
//   cũng tra). Đủ 11 ký tự, đúng chữ số kiểm tra thì mở /tra-cuu-container/<số> (trang con); sai thì
//   báo dưới ô, không điều hướng, không gọi API. Mở xong thì ô trống lại để tra số khác.
// - Trang con đọc GET /api/containers/{number} (`useContainerLookup`, poll 3 giây) kèm dòng độ mới, và
//   hiện lượt đang mở mới nhất (facts.ts `openVisitOf`): số container (`mono-key` ở hiện trường, mono
//   22px ở máy tính), giai đoạn, cờ hải quan (`chip-success` "Đủ" / `chip-blocked` "Chưa đủ"), điều kiện
//   xếp/giao (`chip-blocked` "Bị giữ" kèm từng lý do của máy chủ, hoặc `chip-success` "Đủ điều kiện"),
//   cảnh báo mở (loại + câu). Mọi chip và lý do là dữ liệu máy chủ trả; sau thao tác thì đọc lại.
// - Không có lượt mở: "Container này không có lượt đang mở." (không nút). 404: "Không tìm thấy container
//   <số>.". Số trên URL sai: câu lỗi của ô số, không gọi API. Lỗi tải: câu lỗi kèm "Thử lại".
// - Thao tác (container-facts-actions.tsx) theo `me.permissions`: "Cập nhật cờ hải quan" khi lượt ở
//   `EXPECTED`/`IN_YARD`, "Gỡ cảnh báo" ở từng cảnh báo. Thành công: dải `banner-success` ngay trên kết
//   quả (không toast).
// - Hiện trường: chữ ≥ 15px, vùng chạm ≥ 48px, nút của khối đang mở là nút hiện trường của 3.2B. Máy
//   tính: một khối panel trong khung `page`, chữ và nút cỡ app như D7.

export function ContainerLookupScreen({ me, number }: { me: Me; number?: string }) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'

  return (
    <AppShell me={me} heading={t(SCREENS['/tra-cuu-container'].titleKey)} width={screenWidth('/tra-cuu-container')}>
      <LookupForm field={field} />
      {number !== undefined && <LookupResult key={normalizeContainerNumber(number)} me={me} field={field} raw={number} />}
    </AppShell>
  )
}

function useNumberMessages() {
  const { t } = useTranslation()
  return {
    required: t('containers.number.required'),
    format: t('containers.number.format'),
    checkDigit: t('containers.number.checkDigit'),
  }
}

/** Ô số container và nút "Tra cứu" (đầu trang, cả trang danh sách lẫn trang con). */
function LookupForm({ field }: { field: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const messages = useNumberMessages()
  const inputId = useId()
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | undefined>(undefined)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const problem = checkContainerNumber(value, messages)
    if (problem) {
      setError(problem)
      document.getElementById(inputId)?.focus()
      return
    }
    setError(undefined)
    setValue('')
    void navigate({ to: '/tra-cuu-container/$number', params: { number: value } })
  }

  return (
    <form
      role="search"
      noValidate
      onSubmit={submit}
      aria-label={t('containers.lookup.formLabel')}
      data-slot="lookup-form"
      className={cn('flex gap-3', field ? 'flex-col items-stretch' : 'flex-wrap items-start rounded-xl bg-panel p-4 sm:p-6')}
    >
      <ContainerNumberInput
        id={inputId}
        label={t('containers.lookup.numberLabel')}
        value={value}
        onValueChange={(next) => {
          setValue(next)
          setError(undefined)
        }}
        error={error}
        size={field ? 'field' : 'default'}
        enterKeyHint="search"
        className={field ? undefined : 'w-72 max-w-full'}
      />
      {field ? (
        <Button type="submit" className="h-12 w-full">
          {t('containers.lookup.submit')}
        </Button>
      ) : (
        // Nút thẳng hàng với ô nhập: phía trên có một dòng trống cùng kiểu chữ và khoảng cách với nhãn
        // của ô (không đặt số đo cứng), dòng kết quả của ô nằm dưới nên không căn đáy được.
        <div className="flex flex-col">
          <span aria-hidden="true" className="label invisible mb-2">
            {t('containers.lookup.submit')}
          </span>
          <Button type="submit">{t('containers.lookup.submit')}</Button>
        </div>
      )}
    </form>
  )
}

/** Kết quả tra một số (trang con): số sai, không tìm thấy, lỗi tải, hoặc lượt đang mở. */
function LookupResult({ me, field, raw }: { me: Me; field: boolean; raw: string }) {
  const { t } = useTranslation()
  const messages = useNumberMessages()
  const number = normalizeContainerNumber(raw)
  const problem = checkContainerNumber(number, messages)
  const display = formatContainerNumber(number)
  const lookup = useContainerLookup(number, problem === null)
  const apiError = lookup.error ? toApiError(lookup.error) : null
  const status = apiError?.status ?? null
  // Máy chủ cũng kiểm: 422 thì hiện đúng lý do máy chủ trả (ở `number`), không đoán.
  const invalid = problem ?? (apiError && status === 422 ? (apiError.fields.number?.[0] ?? apiError.message) : null)

  if (invalid) return <Notice field={field} tone="error" text={invalid} />
  if (status === 404) return <Notice field={field} tone="info" text={t('containers.lookup.notFound', { number: display })} />
  if (lookup.error) {
    return (
      <LoadError
        message={t('containers.detail.error')}
        error={lookup.error}
        retrying={lookup.refreshing}
        onRetry={lookup.refresh}
        field={field}
      />
    )
  }

  const data = lookup.data && lookup.data.number === number ? lookup.data : null
  const visit = data ? openVisitOf(data.visits) : null

  return (
    <>
      <div className="flex min-h-8 flex-wrap items-center justify-end gap-x-4 gap-y-2">
        {data && (
          <Freshness
            size={field ? 'field' : 'default'}
            updatedAt={lookup.updatedAt}
            stale={lookup.stale}
            refreshing={lookup.refreshing}
            onRefresh={lookup.refresh}
          />
        )}
      </div>
      <p role="status" className="sr-only">
        {lookup.loading ? t('containers.detail.loading') : ''}
      </p>
      {!data ? (
        <ResultSkeleton field={field} />
      ) : visit ? (
        <OpenVisit key={visit.id} me={me} field={field} visit={visit} />
      ) : (
        <Notice field={field} tone="info" text={t('containers.lookup.noOpenVisit')} />
      )}
    </>
  )
}

/** Câu báo trong vùng kết quả (vùng status/alert chỉ chứa câu). */
function Notice({ field, tone, text }: { field: boolean; tone: 'error' | 'info'; text: string }) {
  return (
    <div className={cn(!field && 'rounded-xl bg-panel p-4 sm:p-6')} data-slot="lookup-notice">
      <p
        role={tone === 'error' ? 'alert' : 'status'}
        className={cn(
          field ? 'body-field' : 'body',
          'text-pretty',
          tone === 'error' ? 'font-medium text-destructive' : 'text-slate',
        )}
      >
        {text}
      </p>
    </div>
  )
}

function ResultSkeleton({ field }: { field: boolean }) {
  return (
    <div aria-hidden="true" data-slot="lookup-skeleton" className={cn('flex flex-col gap-3', !field && 'rounded-xl bg-panel p-4 sm:p-6')}>
      <span className="block h-8 w-56 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      <span className="block h-5 w-40 rounded-sm bg-mist motion-safe:animate-pulse" />
      <span className="block h-9 w-32 rounded-sm bg-mist motion-safe:animate-pulse" />
      <span className="block h-9 w-44 rounded-sm bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Lượt đang mở: số, giai đoạn, cờ hải quan, điều kiện, cảnh báo mở, kèm thao tác theo quyền. */
function OpenVisit({ me, field, visit }: { me: Me; field: boolean; visit: ContainerVisitOut }) {
  const { t } = useTranslation()
  const headingId = useId()
  // Mỗi lúc một khối mở (đổi cờ hoặc gỡ một cảnh báo) và dải trên trang (use-facts-blocks.ts).
  const blocks = useFactsBlocks()
  const kind = conditionKind(visit.direction)
  const chipSize = field ? 'field' : 'default'
  const canCustoms = canSetCustoms(me.permissions, visit.stage)
  const canResolve = canResolveAlerts(me.permissions, visit.stage)
  const labelClass = field ? 'label-field text-slate' : 'label text-muted-foreground'
  const textClass = field ? 'body-field' : 'body-sm'

  return (
    <div className="flex flex-col gap-4">
      <FactsNoticeBanner notice={blocks.notice} />
      <article
        aria-labelledby={headingId}
        data-slot="open-visit"
        data-visit-id={visit.id}
        className={cn('flex flex-col gap-5', !field && 'rounded-xl bg-panel p-4 sm:p-6')}
      >
        <div className="flex flex-col gap-1">
          <h2
            id={headingId}
            data-slot="container-number"
            className={cn(
              'break-words text-ink',
              // Máy tính: mã định danh (JetBrains Mono) cỡ đọc được, không phải mono-key hiện trường.
              field ? 'mono-key' : 'font-mono text-[22px] leading-[1.25] font-medium tracking-[0.01em]',
            )}
          >
            {visit.number_display}
          </h2>
          <p className={cn(textClass, 'text-slate')}>
            <span>{t('containers.detail.fields.stage')}: </span>
            <span data-field="stage" className="text-ink">
              {t(`containers.stages.${visit.stage}`)}
            </span>
          </p>
        </div>

        <Section heading={t('containerFacts.customs.legend')} labelClass={labelClass} slot="customs">
          <span>
            {visit.customs_status === 'CLEARED' ? (
              <Chip variant="success" size={chipSize}>
                {t('containerFacts.customs.CLEARED')}
              </Chip>
            ) : (
              <Chip variant="blocked" size={chipSize}>
                {t('containerFacts.customs.NOT_CLEARED')}
              </Chip>
            )}
          </span>
          {canCustoms && <CustomsStatusAction visit={visit} field={field} control={blocks.control('customs')} />}
        </Section>

        <Section heading={t(`containers.detail.condition.${kind}`)} labelClass={labelClass} slot="condition">
          <span>
            {visit.held ? (
              <Chip variant="blocked" size={chipSize}>
                {t('containers.detail.held')}
              </Chip>
            ) : (
              <Chip variant="success" size={chipSize}>
                {t('containers.lookup.eligible')}
              </Chip>
            )}
          </span>
          {visit.held_reasons.length > 0 && (
            <ul className="flex list-disc flex-col gap-1 pl-6" data-slot="held-reasons">
              {/* Nhiều cảnh báo mở cùng mã OPEN_ALERT: khóa theo mã và vị trí. */}
              {visit.held_reasons.map((reason, index) => (
                <li key={`${reason.code}-${index}`} className={cn(textClass, 'text-pretty text-ink')}>
                  {reason.message}
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section heading={t('containers.detail.fields.alerts')} labelClass={labelClass} slot="alerts">
          {visit.open_alerts.length === 0 ? (
            <p className={cn(textClass, 'text-slate')}>{t('containers.lookup.noAlerts')}</p>
          ) : (
            <ul className="flex flex-col gap-4">
              {visit.open_alerts.map((alert) => {
                const kindLabel = t(`yardBlock.alertKinds.${alert.kind}`, { defaultValue: alert.kind })
                return (
                  <li
                    key={alert.id}
                    data-slot="alert"
                    data-alert-id={alert.id}
                    className={cn('flex flex-col gap-2', field ? 'items-stretch' : 'items-start')}
                  >
                    <span>
                      <Chip variant="warning" size={chipSize}>
                        {kindLabel}
                      </Chip>
                    </span>
                    <span className={cn(textClass, 'text-pretty text-ink')}>{alert.detail}</span>
                    {canResolve && (
                      <AlertResolveAction
                        containerId={visit.id}
                        alert={alert}
                        kindLabel={kindLabel}
                        field={field}
                        control={blocks.control(`alert-${alert.id}`)}
                      />
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </Section>
      </article>
    </div>
  )
}

function Section({
  heading,
  labelClass,
  slot,
  children,
}: {
  heading: string
  labelClass: string
  slot: string
  children: ReactNode
}) {
  const headingId = useId()

  return (
    <section aria-labelledby={headingId} data-slot={slot} className="flex flex-col items-stretch gap-2">
      <h3 id={headingId} className={labelClass}>
        {heading}
      </h3>
      {children}
    </section>
  )
}
