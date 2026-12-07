import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { ChipFilter, ChipFilterOption, ChipFilterOptions } from '@/components/ui/chip-filter'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { BLOCK_CODES } from '@/features/blocks/rules'
import { useVesselOptions } from '@/features/containers/queries'
import {
  DATE_PRESETS,
  hasFilters,
  isCalendarDate,
  matchingPreset,
  presetRange,
  type DatePreset,
  type KpiReportSearch,
  type Zone,
  zonePatch,
} from '@/features/kpi-report/search'
import type { FieldErrors } from '@/lib/errors'

// Thanh lọc của S2 · Báo cáo KPI (story 8.3 phần A; UX-DR65): một hàng trên các khối số liệu, gồm khoảng
// ngày (mốc có sẵn kèm hai ô ngày gốc của trình duyệt), khu F/H, block (chip lọc nhiều giá trị, mã từ
// src/features/blocks/rules.ts) và chuyến tàu (mã chuyến, từ GET /api/vessel-visits). Mỗi lần đổi là một
// lần đổi URL (màn bỏ `trang`). Lỗi 422 của máy chủ hiện ngay dưới ô tương ứng (`fields` theo tên trường
// API: `start`, `end`, `zone`, `block_codes`, `vessel_visit_id`). "Xóa lọc" về mặc định (hôm nay, không
// lọc).

interface ReportFiltersProps {
  search: KpiReportSearch
  /** Khoảng ngày đang xem (đã điền mặc định hôm nay). */
  range: { tu: string; den: string }
  today: string
  fieldErrors: FieldErrors
  onChange: (patch: Partial<KpiReportSearch>) => void
}

const CUSTOM = 'custom'

export function ReportFilters({ search, range, today, fieldErrors, onChange }: ReportFiltersProps) {
  const { t } = useTranslation()
  const blockLabelId = useId()
  const vessels = useVesselOptions()
  const preset = matchingPreset(range, today)
  const firstError = (field: string) => fieldErrors[field]?.[0]
  const selectedBlocks = search.block ?? []
  const remainingBlocks = BLOCK_CODES.filter(
    (code) => !selectedBlocks.includes(code) && (search.khu === undefined || code.startsWith(search.khu)),
  )
  const vesselKnown = search.chuyen === undefined || vessels.data?.some((visit) => visit.id === search.chuyen)

  // Bấm xóa chip block hay thêm block cuối: chip vừa bấm biến mất, đưa focus về chip "Thêm block" (hết
  // block để thêm thì về nhóm block) thay vì để rơi về <body>.
  const blockGroupRef = useRef<HTMLDivElement>(null)
  const refocusBlocks = useRef(false)
  const blockKey = selectedBlocks.join(',')
  useEffect(() => {
    if (!refocusBlocks.current) return
    refocusBlocks.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    const add = blockGroupRef.current?.querySelector<HTMLElement>('[data-slot="add-block"] button')
    ;(add ?? blockGroupRef.current)?.focus()
  }, [blockKey])

  function applyRange(next: { tu: string; den: string }) {
    // Hôm nay là mặc định: không ghi vào URL.
    onChange(next.tu === today && next.den === today ? { tu: undefined, den: undefined } : next)
  }

  function setBlocks(codes: string[]) {
    refocusBlocks.current = true
    const ordered = BLOCK_CODES.filter((code) => codes.includes(code))
    onChange({ block: ordered.length > 0 ? ordered : undefined })
  }

  return (
    <div data-slot="report-filters" className="flex flex-col gap-3 rounded-xl bg-panel p-4">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-3">
        <SelectField
          className="w-44"
          label={t('kpiReport.filters.period')}
          value={preset ?? CUSTOM}
          onChange={(event) => {
            const value = event.target.value
            if (value !== CUSTOM) applyRange(presetRange(value as DatePreset, today))
          }}
        >
          {DATE_PRESETS.map((item) => (
            <option key={item} value={item}>
              {t(`kpiReport.filters.presets.${item}`)}
            </option>
          ))}
          <option value={CUSTOM} disabled>
            {t('kpiReport.filters.presets.custom')}
          </option>
        </SelectField>
        <DateInput
          label={t('kpiReport.filters.from')}
          value={range.tu}
          today={today}
          error={firstError('start')}
          onApply={(value) => applyRange({ tu: value, den: range.den < value ? value : range.den })}
        />
        <DateInput
          label={t('kpiReport.filters.to')}
          value={range.den}
          today={today}
          error={firstError('end')}
          onApply={(value) => applyRange({ tu: range.tu > value ? value : range.tu, den: value })}
        />
        <SelectField
          className="w-36"
          label={t('kpiReport.filters.zone')}
          value={search.khu ?? ''}
          onChange={(event) => onChange(zonePatch(search, (event.target.value || undefined) as Zone | undefined))}
          error={firstError('zone')}
        >
          <option value="">{t('kpiReport.filters.allZones')}</option>
          <option value="F">{t('kpiReport.filters.zoneValue', { zone: 'F' })}</option>
          <option value="H">{t('kpiReport.filters.zoneValue', { zone: 'H' })}</option>
        </SelectField>
        <SelectField
          className="w-56"
          label={t('kpiReport.filters.vessel')}
          value={search.chuyen === undefined ? '' : String(search.chuyen)}
          onChange={(event) => onChange({ chuyen: event.target.value ? Number(event.target.value) : undefined })}
          error={firstError('vessel_visit_id')}
          hint={vessels.isError ? t('kpiReport.filters.vesselsError') : undefined}
        >
          <option value="">{t('kpiReport.filters.allVessels')}</option>
          {!vesselKnown && search.chuyen !== undefined && (
            <option value={String(search.chuyen)}>{t('kpiReport.filters.vesselId', { id: search.chuyen })}</option>
          )}
          {(vessels.data ?? []).map((visit) => (
            <option key={visit.id} value={String(visit.id)}>
              {visit.label}
            </option>
          ))}
        </SelectField>
      </div>

      <div
        ref={blockGroupRef}
        tabIndex={-1}
        className="flex flex-wrap items-center gap-2 rounded-sm"
        role="group"
        aria-labelledby={blockLabelId}
      >
        <span id={blockLabelId} className="label text-slate">
          {t('kpiReport.filters.blocks')}
        </span>
        {selectedBlocks.map((code) => (
          <ChipFilter
            key={code}
            label={t('kpiReport.filters.block')}
            value={code}
            onClear={() => setBlocks(selectedBlocks.filter((item) => item !== code))}
          >
            {null}
          </ChipFilter>
        ))}
        {remainingBlocks.length > 0 && (
          // Chip chưa có giá trị chỉ là nút mở popover (ChipFilter không vẽ nút xóa khi không có `value`),
          // nên `onClear` không bao giờ được gọi.
          <span data-slot="add-block" className="contents">
          <ChipFilter label={t('kpiReport.filters.addBlock')} onClear={() => {}}>
            <div className="max-h-72 overflow-y-auto">
              <ChipFilterOptions>
                {remainingBlocks.map((code) => (
                  <ChipFilterOption key={code} onSelect={() => setBlocks([...selectedBlocks, code])}>
                    <span className="mono-id">{code}</span>
                  </ChipFilterOption>
                ))}
              </ChipFilterOptions>
            </div>
          </ChipFilter>
          </span>
        )}
        {hasFilters(search) && (
          <Button variant="secondary" size="row" className="ml-auto" onClick={() => onChange(CLEARED)}>
            {t('kpiReport.filters.clear')}
          </Button>
        )}
      </div>
      {firstError('block_codes') && (
        <p className="body-sm flex items-start gap-1.5 text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>{firstError('block_codes')}</span>
        </p>
      )}
    </div>
  )
}

/** Ô ngày gốc của trình duyệt có bản nháp: gõ năm từng chữ số thì giá trị trung gian (năm 0002…) không bị
 *  ô điều khiển trả về; chỉ ngày có thật, từ năm 2000 tới hôm nay, mới được áp dụng. Rời ô với giá trị dở
 *  thì về lại ngày đang xem. */
function DateInput({
  label,
  value,
  today,
  error,
  onApply,
}: {
  label: string
  value: string
  today: string
  error?: string
  onApply: (value: string) => void
}) {
  const [draft, setDraft] = useState(value)
  // Ngày đang xem đổi từ ngoài (mốc có sẵn, Back, "Xóa lọc"): bản nháp theo ngày mới.
  const [shown, setShown] = useState(value)
  if (shown !== value) {
    setShown(value)
    setDraft(value)
  }
  const usable = (text: string) => isCalendarDate(text) && text >= MIN_DATE && text <= today

  return (
    <InputField
      className="w-44"
      type="date"
      label={label}
      value={draft}
      min={MIN_DATE}
      max={today}
      onChange={(event) => {
        const next = event.target.value
        setDraft(next)
        if (usable(next) && next !== value) onApply(next)
      }}
      onBlur={() => {
        if (!usable(draft)) setDraft(value)
      }}
      error={error}
    />
  )
}

const MIN_DATE = '2000-01-01'

const CLEARED: Partial<KpiReportSearch> = {
  tu: undefined,
  den: undefined,
  khu: undefined,
  block: undefined,
  chuyen: undefined,
}
