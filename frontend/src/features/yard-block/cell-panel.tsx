import { Link } from '@tanstack/react-router'
import { ArrowRight } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { CellContainerOut, PositionOut } from '@/client'
import { Chip } from '@/components/ui/chip'
import { conditionOf, type SectionCell } from '@/features/yard-block/rules'
import { containerNumberParts } from '@/lib/container-number'
import { formatDateTime, formatDecimal, formatInteger } from '@/lib/format'

// Panel ô của cấp 3 D2 (UX-DR53): cột 380px bên phải mặt cắt từ 1280px, hẹp hơn thì nằm dưới lưới.
// Chưa chọn ô thì chỉ đường; ô trống ghi "Ô trống"; ô giữ chỗ ghi "Ô giữ chỗ cho lệnh #<id>"; ô có
// container hiện số container, loại hàng, hướng hàng, chuyến, POD, VGM, lớp IMDG, nhiệt độ (nếu
// có), cờ hải quan, điều kiện xếp/giao (chip kèm lý do bị giữ), cảnh báo mở, nguồn vị trí và link
// "Xem container" sang D7 (/container/<số>, story 2.9; router Link, không tải lại trang).
//
// Màn chỉ đọc: không có "Sửa tồn bãi" hay "Dời container" (Epic 4).

/** `loading`: mặt cắt chưa tải xong mà URL đã có ô đang chọn (skeleton thay cho câu chỉ đường). */
export function CellPanel({ cell, loading = false }: { cell: SectionCell | null; loading?: boolean }) {
  const { t } = useTranslation()
  const headingId = useId()

  return (
    <section
      aria-labelledby={headingId}
      data-slot="cell-panel"
      className="flex min-w-0 flex-col gap-3 rounded-xl bg-panel p-4 sm:p-5"
    >
      <h2 id={headingId} className="title">
        {t('yardBlock.panel.heading')}
      </h2>
      {loading ? (
        <div aria-hidden="true" data-slot="panel-skeleton" className="flex flex-col gap-3">
          <span className="block h-4 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-6 w-44 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-4 w-36 rounded-sm bg-mist motion-safe:animate-pulse" />
        </div>
      ) : cell === null ? (
        <p className="body text-pretty text-slate">{t('yardBlock.panel.none')}</p>
      ) : (
        <CellDetails cell={cell} />
      )}
    </section>
  )
}

function CellDetails({ cell }: { cell: SectionCell }) {
  const { t } = useTranslation()

  return (
    <div className="flex flex-col gap-3" data-cell-code={cell.code}>
      <p className="flex flex-col gap-0.5">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.slot')}</span>
        <span className="font-mono text-base font-medium text-ink" data-slot="panel-slot">
          {cell.code}
        </span>
      </p>
      {cell.state === 'empty' && (
        <p className="body font-medium text-ink" data-slot="panel-state">
          {t('yardBlock.panel.empty')}
        </p>
      )}
      {cell.state === 'reserved' && (
        <p className="body font-medium text-ink" data-slot="panel-state">
          {cell.holderOrderId === null
            ? t('yardBlock.panel.reservedNoOrder')
            : t('yardBlock.panel.reserved', { id: cell.holderOrderId })}
        </p>
      )}
      {cell.state === 'reserved' && cell.container && <ContainerNumber container={cell.container} />}
      {cell.state === 'occupied' &&
        (cell.container ? (
          <ContainerDetails container={cell.container} source={cell.source} />
        ) : (
          <p className="body text-slate" data-slot="panel-state">
            {t('yardBlock.panel.occupiedUnknown')}
          </p>
        ))}
    </div>
  )
}

function ContainerDetails({ container, source }: { container: CellContainerOut; source: PositionOut | null }) {
  const { t } = useTranslation()
  const dash = t('yardBlock.panel.dash')
  const condition = conditionOf(container)

  const rows: { key: string; term: string; value: ReactNode }[] = [
    { key: 'kind', term: t('yardBlock.panel.fields.kind'), value: t(`yardOverview.kinds.${container.kind}`) },
    { key: 'direction', term: t('yardBlock.panel.fields.direction'), value: t(`blocks.directions.${container.direction}`) },
    { key: 'vessel', term: t('yardBlock.panel.fields.vessel'), value: container.vessel_visit?.label ?? dash },
    { key: 'pod', term: t('yardBlock.panel.fields.pod'), value: container.pod ?? dash },
    {
      key: 'vgm',
      term: t('yardBlock.panel.fields.vgm'),
      value: container.vgm_kg === null ? dash : t('yardBlock.panel.vgm', { value: formatInteger(container.vgm_kg) }),
    },
  ]
  if (container.kind === 'DG' || container.imdg_class !== null) {
    rows.push({ key: 'imdg', term: t('yardBlock.panel.fields.imdg'), value: container.imdg_class ?? dash })
  }
  if (container.set_temperature_c !== null) {
    rows.push({
      key: 'temperature',
      term: t('yardBlock.panel.fields.temperature'),
      value: t('yardBlock.panel.temperature', {
        value: formatDecimal(container.set_temperature_c),
      }),
    })
  }
  rows.push({
    key: 'customs',
    term: t('yardBlock.panel.fields.customs'),
    value: t(`yardBlock.panel.customs.${container.customs_status}`, { defaultValue: container.customs_status }),
  })
  rows.push({
    key: 'source',
    term: t('yardBlock.panel.fields.source'),
    value: source
      ? t('yardBlock.panel.source', {
          cause: t(`yardBlock.panel.causes.${source.cause}`, { defaultValue: source.cause }),
          time: formatDateTime(source.occurred_at),
        })
      : dash,
  })

  return (
    <>
      <ContainerNumber container={container} />

      <div className="flex flex-col gap-1.5" data-slot="panel-condition">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.condition')}</span>
        <span>
          <Chip variant={condition.ok ? 'success' : 'blocked'}>
            {t(`yardBlock.panel.condition.${condition.kind}.${condition.ok ? 'ok' : 'no'}`)}
          </Chip>
        </span>
        {container.held_reasons.length > 0 && (
          <div className="flex flex-col gap-1">
            <span className="label text-muted-foreground">{t('yardBlock.panel.fields.heldReasons')}</span>
            <ul className="body-sm flex list-disc flex-col gap-1 pl-5 text-ink" data-slot="panel-held-reasons">
              {container.held_reasons.map((reason, index) => (
                <li key={`${reason.code}-${index}`}>{reason.message}</li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <div className="flex flex-col gap-1.5" data-slot="panel-alerts">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.alerts')}</span>
        {container.open_alerts.length === 0 ? (
          <span className="body-sm text-slate">{t('yardBlock.panel.noAlerts')}</span>
        ) : (
          <ul className="flex flex-col gap-2">
            {container.open_alerts.map((alert, index) => (
              <li key={`${alert.kind}-${index}`} className="flex flex-col items-start gap-1">
                <Chip variant="warning">{t(`yardBlock.alertKinds.${alert.kind}`, { defaultValue: alert.kind })}</Chip>
                <span className="body-sm text-pretty text-ink">{alert.detail}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2" data-slot="panel-facts">
        {rows.map((row) => (
          <div key={row.key} className="contents">
            <dt className="label self-baseline text-muted-foreground">{row.term}</dt>
            <dd className="body-sm self-baseline text-ink tabular-nums [overflow-wrap:anywhere]" data-field={row.key}>
              {row.value}
            </dd>
          </div>
        ))}
      </dl>

      <Link
        to="/container/$number"
        params={{ number: container.number }}
        className="body inline-flex min-h-11 items-center gap-1.5 self-start rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
      >
        {t('yardBlock.panel.viewContainer')}
        <ArrowRight aria-hidden="true" className="size-4" />
      </Link>
    </>
  )
}

/** Số container: tách nhóm bằng khoảng cách CSS, không phải ký tự, nên sao chép ra chuỗi liền; số
 *  không đúng dạng thì hiện nguyên dạng máy chủ trả. Tách nhóm qua src/lib/container-number.ts. */
function ContainerNumber({ container }: { container: CellContainerOut }) {
  const { t } = useTranslation()
  const parts = containerNumberParts(container.number)

  return (
    <p className="flex flex-col gap-0.5">
      <span className="label text-muted-foreground">{t('yardBlock.panel.fields.container')}</span>
      <span className="font-mono text-lg font-medium text-ink" data-slot="panel-number">
        {parts ? (
          <>
            {/* Trình đọc màn hình đọc dạng tách nhóm; phần này không vào bản sao chép. */}
            <span className="sr-only select-none">{container.number_display}</span>
            <span aria-hidden="true">
              {parts[0]}
              <span className="ml-[0.5ch]">{parts[1]}</span>
              <span className="ml-[0.5ch]">{parts[2]}</span>
            </span>
          </>
        ) : (
          container.number_display
        )}
      </span>
    </p>
  )
}
