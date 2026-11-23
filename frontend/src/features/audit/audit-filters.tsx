import type { TFunction } from 'i18next'
import { useId, useRef, useState, type FormEvent, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { ChipFilter, ChipFilterOption, ChipFilterOptions, useChipFilterDone } from '@/components/ui/chip-filter'
import { InputField } from '@/components/ui/input-field'
import { labelOf, type LabelMap } from '@/features/audit/format-change'
import {
  ACTOR_KINDS,
  DATE_PRESETS,
  isCalendarDate,
  NO_ACTOR_FILTER,
  NO_OBJECT_FILTER,
  NO_TIME_FILTER,
  presetRange,
  todayInVietnam,
  type AuditSearch,
} from '@/features/audit/search'
import { formatCalendarDate } from '@/lib/format'

// Bộ lọc của S3 · Nhật ký: ba chip "Tác nhân", "Đối tượng", "Thời gian" (chip-filter). Chip
// chưa chọn mở danh sách ngắn trong popover; chip đã chọn hiện giá trị và nút xóa. Lọc đúng
// một người (bấm tên ở cột Ai) hay một đối tượng (link "Lịch sử") đặt từ bảng, chip chỉ
// hiện nhãn. Mọi thay đổi đi qua `onChange` (màn ghi vào URL và bỏ cursor).

interface AuditFiltersProps {
  search: AuditSearch
  onChange: (patch: Partial<AuditSearch>) => void
  ref?: Ref<HTMLDivElement>
}

export function AuditFilters({ search, onChange, ref }: AuditFiltersProps) {
  const { t } = useTranslation()
  const objectTypes = t('audit.objectTypes', { returnObjects: true }) as LabelMap

  return (
    <div ref={ref} role="group" aria-label={t('audit.filters.group')} className="flex min-w-0 flex-wrap items-center gap-2">
      <ChipFilter label={t('audit.filters.actor')} value={actorValue(search, t)} onClear={() => onChange(NO_ACTOR_FILTER)}>
        <ChipFilterOptions>
          {ACTOR_KINDS.map((kind) => (
            <ChipFilterOption key={kind} onSelect={() => onChange({ ...NO_ACTOR_FILTER, 'loai-tac-nhan': kind })}>
              {t(`audit.actorKinds.${kind}`)}
            </ChipFilterOption>
          ))}
        </ChipFilterOptions>
      </ChipFilter>

      <ChipFilter label={t('audit.filters.object')} value={objectValue(search, t)} onClear={() => onChange(NO_OBJECT_FILTER)}>
        <ChipFilterOptions>
          {/* Loại đối tượng có nhãn trong file dịch (hiện có "Tài khoản", "Block"). */}
          {Object.keys(objectTypes).map((type) => (
            <ChipFilterOption key={type} onSelect={() => onChange({ ...NO_OBJECT_FILTER, 'loai-doi-tuong': type })}>
              {objectTypes[type]}
            </ChipFilterOption>
          ))}
        </ChipFilterOptions>
      </ChipFilter>

      <ChipFilter label={t('audit.filters.time')} value={timeValue(search, t)} onClear={() => onChange(NO_TIME_FILTER)}>
        <TimeFilter onApply={onChange} />
      </ChipFilter>
    </div>
  )
}

/** Giá trị chip "Tác nhân": tên người (lọc đúng một người), không thì loại tác nhân. */
function actorValue(search: AuditSearch, t: TFunction): string | undefined {
  const kind = search['loai-tac-nhan']
  if (!kind) return undefined
  const kindLabel = t(`audit.actorKinds.${kind}`)
  const id = search['tac-nhan']
  if (id === undefined) return kindLabel
  return search['ten-tac-nhan'] ?? t('audit.filters.actorWithId', { kind: kindLabel, id })
}

/** Giá trị chip "Đối tượng": loại kèm mã (lọc đúng một đối tượng), không thì loại. */
function objectValue(search: AuditSearch, t: TFunction): string | undefined {
  const type = search['loai-doi-tuong']
  if (!type) return undefined
  const typeLabel = labelOf(t('audit.objectTypes', { returnObjects: true }) as LabelMap, type)
  const id = search['doi-tuong']
  if (id === undefined) return typeLabel
  const code = search['ma-doi-tuong']
  return code
    ? t('audit.filters.objectWithCode', { type: typeLabel, code })
    : t('audit.filters.objectWithId', { type: typeLabel, id })
}

/** Giá trị chip "Thời gian": "Hôm nay" khi khớp hôm nay (giờ Việt Nam), không thì khoảng
 *  ngày (dd/MM/yyyy). */
function timeValue(search: AuditSearch, t: TFunction): string | undefined {
  const { tu: from, den: to } = search
  if (from && to) {
    const today = todayInVietnam()
    if (from === today && to === today) return t('audit.filters.today')
    if (from === to) return formatCalendarDate(from)
    return t('audit.filters.range', { from: formatCalendarDate(from), to: formatCalendarDate(to) })
  }
  if (from) return t('audit.filters.rangeFrom', { from: formatCalendarDate(from) })
  if (to) return t('audit.filters.rangeTo', { to: formatCalendarDate(to) })
  return undefined
}

/** Nội dung popover của chip "Thời gian": ba mốc có sẵn và "Tự chọn" (ô ngày gốc của trình
 *  duyệt). Đến ngày trước từ ngày thì báo ngay dưới ô "Đến ngày" và không áp dụng. */
function TimeFilter({ onApply }: { onApply: (range: Pick<AuditSearch, 'tu' | 'den'>) => void }) {
  const { t } = useTranslation()
  const done = useChipFilterDone()
  const legendId = useId()
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [missing, setMissing] = useState(false)
  const fromRef = useRef<HTMLInputElement>(null)
  const toRef = useRef<HTMLInputElement>(null)

  const fromValue = isCalendarDate(from) ? from : undefined
  const toValue = isCalendarDate(to) ? to : undefined
  const rangeError =
    fromValue && toValue && toValue < fromValue
      ? t('audit.filters.toBeforeFrom', { from: formatCalendarDate(fromValue) })
      : undefined

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (rangeError) {
      toRef.current?.focus()
      return
    }
    if (!fromValue && !toValue) {
      setMissing(true)
      fromRef.current?.focus()
      return
    }
    onApply({ tu: fromValue, den: toValue })
    done()
  }

  return (
    <div className="flex flex-col">
      <ChipFilterOptions>
        {DATE_PRESETS.map((preset) => (
          <ChipFilterOption key={preset} onSelect={() => onApply(presetRange(preset))}>
            {t(`audit.filters.${preset}`)}
          </ChipFilterOption>
        ))}
      </ChipFilterOptions>
      <div className="-mx-1 my-1 h-px bg-line" />
      <form noValidate aria-labelledby={legendId} onSubmit={handleSubmit} className="flex flex-col gap-3 px-2 pt-1 pb-2">
        <p id={legendId} className="label text-slate">
          {t('audit.filters.custom')}
        </p>
        <InputField
          ref={fromRef}
          type="date"
          label={t('audit.filters.from')}
          value={from}
          onChange={(event) => {
            setFrom(event.target.value)
            setMissing(false)
          }}
          error={missing ? t('audit.filters.pickDate') : undefined}
        />
        <InputField
          ref={toRef}
          type="date"
          label={t('audit.filters.to')}
          value={to}
          onChange={(event) => {
            setTo(event.target.value)
            setMissing(false)
          }}
          error={rangeError}
        />
        <Button type="submit" className="self-start">
          {t('audit.filters.apply')}
        </Button>
      </form>
    </div>
  )
}
