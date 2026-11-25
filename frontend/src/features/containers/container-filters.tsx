import { useEffect, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { Stage } from '@/client'
import { ChipFilter, ChipFilterOption, ChipFilterOptions } from '@/components/ui/chip-filter'
import type { VesselOption } from '@/features/containers/queries'
import {
  STAGES,
  withChange,
  withoutValue,
  withValue,
  type ContainerSearch,
  type HeldFilter,
  type ListFilterKey,
} from '@/features/containers/search'

// Chip lọc của D7 (cùng cách với D1, src/features/yard-overview/overview-filters.tsx): "Giai đoạn"
// và "Chuyến" chọn được nhiều giá trị (mỗi giá trị đã chọn là một chip có nút xóa riêng, sau đó là
// chip thêm giá trị khác); "Bị giữ" một giá trị (Có, Không). Chuyến lấy từ GET /api/vessel-visits,
// nhãn "TÊN TÀU / SỐ CHUYẾN". Mọi thay đổi đi qua `onChange` dạng hàm cập nhật (màn ghi vào URL,
// tính từ search mới nhất của router), về trang đầu.
//
// Focus: chip vừa bấm có thể biến mất, nên nơi nhận focus được ghi lúc bấm và đặt sau khi search
// mới đã hiện: chọn xong thì nút xóa của chip vừa thêm; xóa một chip thì chip thêm của loại đó.

type FilterKey = ListFilterKey | 'bi-giu'

const HELD_FILTERS: readonly HeldFilter[] = ['co', 'khong']

type FocusIntent = { kind: 'value'; filter: FilterKey; value: string } | { kind: 'add'; filter: FilterKey }

interface ContainerFiltersProps {
  search: ContainerSearch
  /** Chuyến cho chip "Chuyến"; chưa tải xong (hoặc lỗi) thì undefined. */
  vessels: VesselOption[] | undefined
  vesselsError?: boolean
  onChange: (update: (previous: ContainerSearch) => ContainerSearch) => void
}

export function ContainerFilters({ search, vessels, vesselsError = false, onChange }: ContainerFiltersProps) {
  const { t } = useTranslation()
  const groupRef = useRef<HTMLDivElement>(null)
  const focusIntent = useRef<{ intent: FocusIntent; from: string } | null>(null)
  const vesselLabels = new Map(vessels?.map((visit) => [visit.id, visit.label]))

  useEffect(() => {
    const pending = focusIntent.current
    const group = groupRef.current
    if (!pending || !group || JSON.stringify(search) === pending.from) return
    focusIntent.current = null
    const active = document.activeElement
    if (active && active !== document.body && !group.contains(active)) return
    if (active?.getAttribute('aria-expanded') === 'true') return
    const { intent } = pending
    const find = (selector: string) => group.querySelector<HTMLElement>(selector)
    const target =
      intent.kind === 'value'
        ? find(`[data-filter="${intent.filter}"] [data-value="${CSS.escape(intent.value)}"] button`)
        : find(`[data-filter="${intent.filter}"] button[aria-haspopup]`)
    ;(target ?? find('button[aria-haspopup]') ?? find('button'))?.focus()
  }, [search])

  function change(update: (previous: ContainerSearch) => ContainerSearch, intent: FocusIntent) {
    focusIntent.current = { intent, from: JSON.stringify(search) }
    onChange(update)
  }

  function add<K extends ListFilterKey>(filter: K, value: NonNullable<ContainerSearch[K]>[number]) {
    change((previous) => withValue(previous, filter, value), { kind: 'value', filter, value: String(value) })
  }

  function remove<K extends ListFilterKey>(filter: K, value: NonNullable<ContainerSearch[K]>[number]) {
    change((previous) => withoutValue(previous, filter, value), { kind: 'add', filter })
  }

  function chooseHeld(value: HeldFilter | undefined) {
    change(
      (previous) => withChange(previous, { 'bi-giu': value }),
      value === undefined ? { kind: 'add', filter: 'bi-giu' } : { kind: 'value', filter: 'bi-giu', value },
    )
  }

  const stages = search['giai-doan'] ?? []
  const visits = search.chuyen ?? []
  const held = search['bi-giu']
  const stageLabel = (stage: Stage) => t(`containers.stages.${stage}`)
  const heldLabel = (value: HeldFilter) =>
    value === 'co' ? t('containers.list.filters.heldYes') : t('containers.list.filters.heldNo')

  return (
    <div
      ref={groupRef}
      role="group"
      aria-label={t('containers.list.filters.group')}
      className="flex min-w-0 flex-wrap items-center gap-2"
    >
      <FilterKind filter="giai-doan">
        {stages.map((stage) => (
          <SelectedChip
            key={stage}
            value={stage}
            label={t('containers.list.filters.stage')}
            text={stageLabel(stage)}
            onClear={() => remove('giai-doan', stage)}
          />
        ))}
        <AddChip
          label={t('containers.list.filters.stage')}
          options={STAGES.filter((stage) => !stages.includes(stage)).map((stage) => ({
            key: stage,
            label: stageLabel(stage),
            select: () => add('giai-doan', stage),
          }))}
          anySelected={stages.length > 0}
        />
      </FilterKind>

      <FilterKind filter="chuyen">
        {visits.map((id) => (
          <SelectedChip
            key={id}
            value={String(id)}
            label={t('containers.list.filters.vessel')}
            text={vesselLabels.get(id) ?? t('containers.list.filters.vesselId', { id })}
            onClear={() => remove('chuyen', id)}
          />
        ))}
        <AddChip
          label={t('containers.list.filters.vessel')}
          emptyText={t('containers.list.filters.noVessels')}
          unavailableText={vesselsError ? t('containers.list.filters.optionsError') : undefined}
          options={vessels
            ?.filter((visit) => !visits.includes(visit.id))
            .map((visit) => ({ key: String(visit.id), label: visit.label, select: () => add('chuyen', visit.id) }))}
          anySelected={visits.length > 0}
        />
      </FilterKind>

      <FilterKind filter="bi-giu">
        {held ? (
          <SelectedChip
            value={held}
            label={t('containers.list.filters.held')}
            text={heldLabel(held)}
            onClear={() => chooseHeld(undefined)}
          />
        ) : (
          <AddChip
            label={t('containers.list.filters.held')}
            options={HELD_FILTERS.map((value) => ({
              key: value,
              label: heldLabel(value),
              select: () => chooseHeld(value),
            }))}
            anySelected={false}
          />
        )}
      </FilterKind>
    </div>
  )
}

function FilterKind({ filter, children }: { filter: FilterKey; children: ReactNode }) {
  return (
    <span data-filter={filter} className="contents">
      {children}
    </span>
  )
}

function SelectedChip({ value, label, text, onClear }: { value: string; label: string; text: string; onClear: () => void }) {
  return (
    <span data-value={value} className="contents">
      <ChipFilter label={label} value={text} onClear={onClear}>
        {null}
      </ChipFilter>
    </span>
  )
}

interface AddChipProps {
  label: string
  emptyText?: string
  unavailableText?: string
  options: { key: string; label: string; select: () => void }[] | undefined
  anySelected: boolean
}

/** Chip chưa có giá trị của một loại lọc: mở popover các giá trị còn lại. */
function AddChip({ label, emptyText, unavailableText, options, anySelected }: AddChipProps) {
  const { t } = useTranslation()
  if (options && options.length === 0 && anySelected) return null

  return (
    <ChipFilter label={label} onClear={() => {}}>
      {options === undefined ? (
        <p className="body-sm px-3 py-2 text-pretty text-slate">
          {unavailableText ?? t('containers.list.filters.loading')}
        </p>
      ) : options.length === 0 ? (
        <p className="body-sm px-3 py-2 text-pretty text-slate">{emptyText}</p>
      ) : (
        <ChipFilterOptions>
          {options.map((option) => (
            <ChipFilterOption key={option.key} onSelect={option.select}>
              {option.label}
            </ChipFilterOption>
          ))}
        </ChipFilterOptions>
      )}
    </ChipFilter>
  )
}
