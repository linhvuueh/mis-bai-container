import type { TFunction } from 'i18next'
import { useEffect, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { CargoKind, OverviewOptionsOut } from '@/client'
import { ChipFilter, ChipFilterOption, ChipFilterOptions } from '@/components/ui/chip-filter'
import {
  CARGO_KINDS,
  hasFilters,
  withoutFilters,
  withoutValue,
  withValue,
  type YardFilterKey,
  type YardSearch,
} from '@/features/yard-overview/search'
import { cn } from '@/lib/utils'

// Bộ lọc của D1 (FR-09, mode-operate §4): ba loại lọc "Tàu/chuyến", "POD", "Loại hàng", lựa chọn
// dựng từ `options` của GET /api/yard/overview (chuyến và POD đang có container ở bãi; loại hàng
// cố định). Chọn được nhiều giá trị: mỗi giá trị đã chọn là một chip có nút xóa riêng
// (chip-filter), sau đó là chip của loại lọc để thêm giá trị khác (popover chỉ liệt kê giá trị
// chưa chọn). Có lọc thì có nút "Xóa tất cả bộ lọc". Mọi thay đổi đi qua `onChange` dạng hàm cập
// nhật (màn ghi vào URL, tính từ search mới nhất của router): bấm nhanh liên tiếp khi router chưa
// kịp vẽ lại cũng không làm mất lựa chọn trước.
//
// Focus: chip vừa bấm có thể biến mất (chọn giá trị cuối của một loại, xóa chip, xóa tất cả), nên
// nơi nhận focus được ghi lại lúc bấm và đặt trong effect chạy sau khi search mới đã hiện:
// chọn xong thì nút xóa của chip vừa thêm; xóa một chip thì chip thêm của loại đó (hết lựa chọn
// thì chip đứng trước); xóa tất cả thì chip thêm đầu tiên.

type FocusIntent =
  | { kind: 'value'; filter: YardFilterKey; value: string }
  | { kind: 'add'; filter: YardFilterKey; previous: string | undefined }
  | { kind: 'first' }

interface OverviewFiltersProps {
  search: YardSearch
  /** Lựa chọn của máy chủ; chưa tải xong (hoặc lỗi) thì undefined. */
  options: OverviewOptionsOut | undefined
  /** Tải lỗi (chưa có lựa chọn nào): popover báo không tải được thay vì "đang tải". */
  optionsError?: boolean
  onChange: (update: (previous: YardSearch) => YardSearch) => void
}

export function OverviewFilters({ search, options, optionsError = false, onChange }: OverviewFiltersProps) {
  const { t } = useTranslation()
  const groupRef = useRef<HTMLDivElement>(null)
  /** Nơi nhận focus, kèm search lúc bấm (dạng chuỗi): chỉ đặt focus khi search đã khác đi. */
  const focusIntent = useRef<{ intent: FocusIntent; from: string } | null>(null)
  const vesselLabels = new Map(options?.vessel_visits.map((visit) => [visit.id, visit.label]))

  // Sau khi search mới đã hiện (router cập nhật URL bất đồng bộ): đưa focus tới chỗ đã ghi.
  useEffect(() => {
    const pending = focusIntent.current
    const group = groupRef.current
    // Lần vẽ lại khác (vd. poll) trước khi router kịp cập nhật search: chưa làm gì.
    if (!pending || !group || JSON.stringify(search) === pending.from) return
    focusIntent.current = null
    // Người dùng đã đi tiếp trong lúc chờ router (mở popover khác, bấm chỗ khác): không giật focus.
    const active = document.activeElement
    if (active && active !== document.body && !group.contains(active)) return
    if (active?.getAttribute('aria-expanded') === 'true') return
    const { intent } = pending
    const find = (selector: string) => group.querySelector<HTMLElement>(selector)
    const clearOf = (filter: YardFilterKey, value: string) =>
      find(`[data-filter="${filter}"] [data-value="${CSS.escape(value)}"] button`)
    const addOf = (filter: YardFilterKey) => find(`[data-filter="${filter}"] button[aria-haspopup]`)
    let target: HTMLElement | null = null
    if (intent.kind === 'value') target = clearOf(intent.filter, intent.value)
    else if (intent.kind === 'add') {
      target = addOf(intent.filter) ?? (intent.previous === undefined ? null : clearOf(intent.filter, intent.previous))
    }
    target = target ?? find('button[aria-haspopup]') ?? find('button')
    target?.focus()
  }, [search])

  function change(update: (previous: YardSearch) => YardSearch, intent: FocusIntent) {
    focusIntent.current = { intent, from: JSON.stringify(search) }
    onChange(update)
  }

  function add<K extends YardFilterKey>(filter: K, value: NonNullable<YardSearch[K]>[number]) {
    change((previous) => withValue(previous, filter, value), { kind: 'value', filter, value: String(value) })
  }

  function remove<K extends YardFilterKey>(filter: K, value: NonNullable<YardSearch[K]>[number]) {
    const values = (search[filter] ?? []) as NonNullable<YardSearch[K]>[number][]
    const previous = values[values.indexOf(value) - 1]
    change((previous) => withoutValue(previous, filter, value), {
      kind: 'add',
      filter,
      previous: previous === undefined ? undefined : String(previous),
    })
  }

  const vessels = search.chuyen ?? []
  const pods = search.pod ?? []
  const kinds = search['loai-hang'] ?? []
  const unavailable = optionsError ? t('yardOverview.filters.optionsError') : undefined

  return (
    <div
      ref={groupRef}
      role="group"
      aria-label={t('yardOverview.filters.group')}
      className="flex min-w-0 flex-wrap items-center gap-2"
    >
      <FilterKind filter="chuyen">
        {vessels.map((id) => (
          <SelectedChip
            key={id}
            value={String(id)}
            label={t('yardOverview.filters.vessel')}
            text={vesselLabels.get(id) ?? t('yardOverview.filters.vesselId', { id })}
            onClear={() => remove('chuyen', id)}
          />
        ))}
        <AddChip
          label={t('yardOverview.filters.vessel')}
          emptyText={t('yardOverview.filters.noVessels')}
          unavailableText={unavailable}
          options={options?.vessel_visits
            .filter((visit) => !vessels.includes(visit.id))
            .map((visit) => ({ key: String(visit.id), label: visit.label, select: () => add('chuyen', visit.id) }))}
          anySelected={vessels.length > 0}
        />
      </FilterKind>

      <FilterKind filter="pod">
        {pods.map((pod) => (
          <SelectedChip
            key={pod}
            value={pod}
            label={t('yardOverview.filters.pod')}
            text={pod}
            onClear={() => remove('pod', pod)}
          />
        ))}
        <AddChip
          label={t('yardOverview.filters.pod')}
          emptyText={t('yardOverview.filters.noPods')}
          unavailableText={unavailable}
          options={options?.pods
            .filter((pod) => !pods.includes(pod))
            .map((pod) => ({ key: pod, label: pod, select: () => add('pod', pod) }))}
          anySelected={pods.length > 0}
        />
      </FilterKind>

      <FilterKind filter="loai-hang">
        {kinds.map((kind) => (
          <SelectedChip
            key={kind}
            value={kind}
            label={t('yardOverview.filters.kind')}
            text={kindLabel(t, kind)}
            onClear={() => remove('loai-hang', kind)}
          />
        ))}
        <AddChip
          label={t('yardOverview.filters.kind')}
          emptyText={t('yardOverview.filters.noKinds')}
          // Loại hàng là danh sách cố định: chưa có lựa chọn của máy chủ thì dùng danh sách đó.
          options={(options?.kinds ?? CARGO_KINDS)
            .filter((kind) => !kinds.includes(kind))
            .map((kind) => ({ key: kind, label: kindLabel(t, kind), select: () => add('loai-hang', kind) }))}
          anySelected={kinds.length > 0}
        />
      </FilterKind>

      {hasFilters(search) && (
        <button
          type="button"
          onClick={() => change(withoutFilters, { kind: 'first' })}
          className={cn(
            'body-sm inline-flex min-h-9 cursor-pointer items-center rounded-sm px-2 font-medium text-ink',
            'underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
          )}
        >
          {t('yardOverview.filters.clearAll')}
        </button>
      )}
    </div>
  )
}

function kindLabel(t: TFunction, kind: CargoKind): string {
  return t(`yardOverview.kinds.${kind}`)
}

/** Các chip của một loại lọc (giá trị đã chọn rồi chip thêm), gom để tìm chip khi đặt focus. */
function FilterKind({ filter, children }: { filter: YardFilterKey; children: ReactNode }) {
  return (
    <span data-filter={filter} className="contents">
      {children}
    </span>
  )
}

/** Một giá trị đang lọc: chip có nút xóa riêng. `value` để tìm lại chip khi đặt focus. */
function SelectedChip({ value, label, text, onClear }: { value: string; label: string; text: string; onClear: () => void }) {
  return (
    <span data-value={value} className="contents">
      <ChipFilter label={label} value={text} onClear={onClear}>
        {null}
      </ChipFilter>
    </span>
  )
}

interface AddOption {
  key: string
  label: string
  select: () => void
}

interface AddChipProps {
  label: string
  /** Câu khi máy chủ không có lựa chọn nào (vd. bãi chưa có container). */
  emptyText: string
  /** Câu khi không tải được lựa chọn; undefined là chưa lỗi. */
  unavailableText?: string
  /** Lựa chọn chưa chọn; undefined khi chưa tải (hoặc tải lỗi). */
  options: AddOption[] | undefined
  /** Đã chọn ít nhất một giá trị của loại này: hết lựa chọn thì ẩn hẳn chip thêm. */
  anySelected: boolean
}

/** Chip chưa có giá trị của một loại lọc: mở popover các giá trị còn lại. */
function AddChip({ label, emptyText, unavailableText, options, anySelected }: AddChipProps) {
  const { t } = useTranslation()
  if (options && options.length === 0 && anySelected) return null

  return (
    <ChipFilter label={label} onClear={() => {}}>
      {options === undefined ? (
        <p className="body-sm px-3 py-2 text-pretty text-slate">{unavailableText ?? t('yardOverview.filters.loading')}</p>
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
