import { useNavigate } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { BlockOverviewOut } from '@/client'
import { Chip, type ChipVariant } from '@/components/ui/chip'
import { BLOCK_SIDES, sideCodes, type BlockSide } from '@/features/blocks/rules'
import {
  blockLabel,
  FILL_STEPS,
  fillStep,
  isDimmed,
  slotsText,
  STEP_CLASSES,
  stepRange,
  zoneChips,
  type FillStep,
  type ZoneChip,
} from '@/features/yard-overview/rules'
import type { YardSearch } from '@/features/yard-overview/search'
import { formatInteger, formatPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

// Heatmap D1 (UX-DR20, EXPERIENCE.md "Sơ đồ bãi" cấp 1), đặt theo layout thật của TCTT
// (imports/tctt-layout.jpg): cầu tàu ở trên (bến 1 QC15–QC17 trên khu F, bến 2 QC18–QC21 trên
// khu H), cột F1–F12 bên trái, cột H1–H12 bên phải (F1, H1 sát cầu tàu), dưới khu F là kho CFS
// (ngoài phạm vi: khối mờ có nhãn), cổng IN/OUT ở dưới cùng.
//
// Mỗi block là một nút (`heatmap-block`): ô cao 30px nền theo bậc lấp đầy, mã block `mono-id`
// bên trái, chip loại khu `chip-compact` nền đặc ở giữa, % (có lọc thì "n khớp") căn phải; dưới ô
// là dòng nhỏ "Bay cao nhất n%" và số ô đã dùng/tổng (hiện khi hover và khi focus). Tên đọc
// đủ số liệu (rules.ts `blockLabel`). Bấm hoặc Enter mở `/bai/<mã>`, giữ bộ lọc.
//
// `compact` (heatmap thu nhỏ của S1, story 8.2; mặc định false nên D1 không đổi): bỏ dải cầu tàu,
// kho CFS, cổng và dòng "Bay cao nhất"/số ô dưới mỗi ô; không đặt độ rộng tối thiểu 38rem. Tên đọc
// của nút vẫn đủ số liệu, bấm block vẫn mở D2.
//
// Dưới 1024px sơ đồ giữ độ rộng tối thiểu và cuộn ngang trong khung riêng (giữ tỷ lệ layout),
// trang không cuộn ngang.

/** Cẩu bờ theo bến (D4 `berthHint`): bến 1 trên khu F, bến 2 trên khu H. */
const BERTH_CRANES: Record<BlockSide, { berth: number; cranes: readonly string[] }> = {
  F: { berth: 1, cranes: ['QC15', 'QC16', 'QC17'] },
  H: { berth: 2, cranes: ['QC18', 'QC19', 'QC20', 'QC21'] },
}

const SIDE_LABEL_KEYS = {
  F: 'yardOverview.map.sideF',
  H: 'yardOverview.map.sideH',
} as const satisfies Record<BlockSide, string>

const ZONE_CHIP_VARIANTS: Record<ZoneChip, ChipVariant> = {
  REEFER: 'reefer',
  DG: 'dg',
  EMPTY: 'empty',
}

interface YardHeatmapProps {
  blocks: readonly BlockOverviewOut[]
  search: YardSearch
  /** Đang tải bộ lọc mới (vẫn hiện số cũ). */
  busy?: boolean
  /** Heatmap thu nhỏ (S1): chỉ 24 ô block, không dải bến/CFS/cổng, không độ rộng tối thiểu. */
  compact?: boolean
}

export function YardHeatmap({ blocks, search, busy = false, compact = false }: YardHeatmapProps) {
  const { t } = useTranslation()
  const byCode = new Map(blocks.map((block) => [block.code, block]))

  return (
    <div
      role="region"
      aria-label={t('yardOverview.map.label')}
      aria-busy={busy || undefined}
      tabIndex={0}
      data-slot="yard-heatmap"
      data-compact={compact || undefined}
      // Khung cuộn riêng dưới 1024px (sơ đồ giữ độ rộng tối thiểu); từ 1024px vừa khung.
      className="max-w-full overflow-x-auto rounded-xl bg-panel aria-busy:cursor-progress"
    >
      <div className={cn('flex flex-col gap-3', compact ? 'p-3' : 'min-w-[38rem] p-3 sm:p-4')}>
        {!compact && (
          <div className="grid grid-cols-2 gap-6" data-slot="yard-heatmap-berth">
            {BLOCK_SIDES.map((side) => (
              <Berth key={side} side={side} />
            ))}
          </div>
        )}

        <div className={cn('grid grid-cols-2', compact ? 'gap-3' : 'gap-6')}>
          {BLOCK_SIDES.map((side) => (
            <ol
              key={side}
              aria-label={t(SIDE_LABEL_KEYS[side])}
              data-side={side}
              className={cn('flex flex-col', compact ? 'gap-1' : 'gap-1.5')}
            >
              {/* Mỗi mã một hàng cố định: block máy chủ không trả vẫn giữ chỗ (ô mờ, không phải nút),
                  để F và H cùng số luôn thẳng hàng. */}
              {sideCodes(side).map((code) => {
                const block = byCode.get(code)
                return (
                  <li key={code}>
                    {block ? (
                      <BlockButton block={block} search={search} compact={compact} />
                    ) : (
                      <MissingBlock code={code} compact={compact} />
                    )}
                  </li>
                )
              })}
            </ol>
          ))}
        </div>

        {!compact && (
          <>
            <div className="grid grid-cols-2 gap-6" aria-hidden="true">
              {/* Kho CFS ngoài phạm vi: khối mờ có nhãn, nằm dưới khu F như layout thật. */}
              <p className="label rounded-sm border border-dashed border-line bg-mist px-3 py-2 text-center text-muted-foreground">
                {t('yardOverview.map.cfs')}
              </p>
            </div>

            <p className="label rounded-sm bg-mist px-3 py-2 text-center text-slate" data-slot="yard-heatmap-gate">
              {t('yardOverview.map.gate')}
            </p>
          </>
        )}
      </div>
    </div>
  )
}

/** Dải cầu tàu phía trên một khu: bến và các cẩu bờ. */
function Berth({ side }: { side: BlockSide }) {
  const { t } = useTranslation()
  const { berth, cranes } = BERTH_CRANES[side]

  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-sm bg-mist px-3 py-2">
      <span className="label text-slate">{t('yardOverview.map.berth', { berth })}</span>
      <span className="flex flex-wrap gap-x-2 text-muted-foreground">
        {cranes.map((crane) => (
          <span key={crane} className="mono-id">
            {crane}
          </span>
        ))}
      </span>
    </div>
  )
}

function BlockButton({ block, search, compact }: { block: BlockOverviewOut; search: YardSearch; compact: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const step = fillStep(block.fill_percent)
  const dimmed = isDimmed(block)
  const value =
    block.matching === null
      ? formatPercent(block.fill_percent)
      : t('yardOverview.block.matching', { count: formatInteger(block.matching) })

  return (
    <button
      type="button"
      aria-label={blockLabel(t, block)}
      data-block={block.code}
      data-step={step}
      data-dimmed={dimmed || undefined}
      onClick={() => void navigate({ to: '/bai/$code', params: { code: block.code }, search })}
      className={cn(
        'group flex w-full cursor-pointer flex-col rounded-sm text-left',
        !compact && 'gap-0.5',
        // Vòng focus chung (outline 2px cách 3px) vẽ quanh cả nút.
        'transition-opacity duration-(--m-out) ease-control motion-reduce:transition-none',
        dimmed && 'opacity-40',
      )}
    >
      <span
        data-slot="heatmap-cell"
        className={cn(
          'flex h-[30px] w-full items-center gap-2 rounded-sm border px-2.5',
          STEP_CLASSES[step],
        )}
      >
        <span className="mono-id shrink-0">{block.code}</span>
        <span className="flex min-w-0 flex-1 justify-center gap-1 overflow-hidden">
          {zoneChips(block).map((chip) => (
            <Chip key={chip} variant={ZONE_CHIP_VARIANTS[chip]} size="compact" className="whitespace-nowrap">
              {t(`yardOverview.zoneChips.${chip}`)}
            </Chip>
          ))}
        </span>
        <span className="label shrink-0 text-right tabular-nums" data-slot="heatmap-value">
          {value}
        </span>
      </span>
      {!compact && (
        <span className="label flex w-full justify-between gap-2 px-0.5 text-muted-foreground">
          <span data-slot="heatmap-max-bay" className="tabular-nums">
            {block.max_bay === null
              ? t('yardOverview.block.maxBayNone')
              : t('yardOverview.block.maxBay', { percent: formatPercent(block.max_bay_percent) })}
          </span>
          {/* Số ô hiện khi hover và cả khi focus (không chỉ hover). */}
          <span
            data-slot="heatmap-slots"
            className="invisible tabular-nums group-hover:visible group-focus:visible"
          >
            {slotsText(t, block)}
          </span>
        </span>
      )}
    </button>
  )
}

/** Chỗ của một block máy chủ không trả (bãi thiếu block đó): ô mờ viền đứt ghi mã và "Chưa có",
 *  cùng chiều cao với nút block. Không phải nút: không có trang block để mở. */
function MissingBlock({ code, compact }: { code: string; compact: boolean }) {
  const { t } = useTranslation()

  return (
    <div data-block-missing={code} className="flex flex-col gap-0.5">
      <span className="flex h-[30px] w-full items-center gap-2 rounded-sm border border-dashed border-line bg-mist px-2.5 text-muted-foreground">
        <span className="mono-id shrink-0">{code}</span>
        <span className="sr-only">, </span>
        <span className="label">{t('yardOverview.block.missing')}</span>
      </span>
      {/* Giữ chiều cao dòng "Bay cao nhất" của nút block (heatmap thu nhỏ không có dòng này). */}
      {!compact && (
        <span aria-hidden="true" className="label invisible">
          {t('yardOverview.block.maxBayNone')}
        </span>
      )}
    </div>
  )
}

/** Chú giải 6 bậc, luôn hiện cùng sơ đồ (và cùng dải bay của D2). Có lọc thì thêm dòng giải thích
 *  block mờ; `children` là mục chú giải thêm của màn (vd. chấm ô giữ chỗ của dải bay). */
export function HeatmapLegend({ filtered, children }: { filtered: boolean; children?: ReactNode }) {
  const { t } = useTranslation()

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2" data-slot="heatmap-legend">
      <p className="label text-slate">{t('yardOverview.legend.label')}</p>
      <ul aria-label={t('yardOverview.legend.label')} className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {FILL_STEPS.map((step) => (
          <LegendItem key={step} step={step} />
        ))}
      </ul>
      {filtered && <p className="label text-muted-foreground">{t('yardOverview.legend.dimmed')}</p>}
      {children}
    </div>
  )
}

function LegendItem({ step }: { step: FillStep }) {
  const { t } = useTranslation()
  const { from, to } = stepRange(step)

  return (
    <li className="flex items-center gap-1.5" data-step={step}>
      <span aria-hidden="true" className={cn('size-4 shrink-0 rounded-sm border', STEP_CLASSES[step])} />
      <span className="label tabular-nums text-slate">
        {t('yardOverview.legend.range', { from: formatInteger(from), to: formatInteger(to) })}
      </span>
    </li>
  )
}

/** Skeleton đúng hình sơ đồ cho lần tải đầu. */
export function HeatmapSkeleton() {
  const { t } = useTranslation()

  return (
    <div
      role="region"
      aria-label={t('yardOverview.map.label')}
      aria-busy="true"
      data-slot="yard-heatmap-skeleton"
      className="max-w-full overflow-x-auto rounded-xl bg-panel"
    >
      <div aria-hidden="true" className="flex min-w-[38rem] flex-col gap-3 p-3 sm:p-4">
        <span className="h-9 rounded-sm bg-mist" />
        <div className="grid grid-cols-2 gap-6">
          {BLOCK_SIDES.map((side) => (
            <div key={side} className="flex flex-col gap-1.5">
              {sideCodes(side).map((code) => (
                <span key={code} className="flex flex-col gap-0.5">
                  <span className="h-[30px] rounded-sm bg-mist motion-safe:animate-pulse" />
                  <span className="h-[17px]" />
                </span>
              ))}
            </div>
          ))}
        </div>
        <span className="h-9 rounded-sm bg-mist" />
      </div>
    </div>
  )
}
