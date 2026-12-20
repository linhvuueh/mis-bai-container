import { Link, useLocation, useNavigate } from '@tanstack/react-router'
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import type { BayFillOut } from '@/client'
import { isPlanBay } from '@/features/vessel-plans/rules'
import { PLAN_BAY_CLASS } from '@/features/yard-block/plan-highlight'
import { bayLabel } from '@/features/yard-block/rules'
import { blockSearchOf, type BlockSearch } from '@/features/yard-block/search'
import { fillStep, STEP_CLASSES } from '@/features/yard-overview/rules'
import { formatInteger, formatPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

// Dải bay của cấp 2 D2 (UX-DR21, DESIGN.md heatmap-block): đủ các bay 1..bays theo thứ tự, nhìn từ
// trên, bay 1 bên trái. Nền mỗi bay theo bậc lấp đầy của bay, cùng thang 6 bậc và token với D1
// (yard-overview/rules.ts); bay có ô giữ chỗ thêm chấm nhỏ ở đầu ô, không đổi nền. Dưới dải là số
// bay (bay 1 và mỗi 5 bay) và dòng chi tiết của bay đang trỏ (focus hoặc hover).
//
// Cả dải là một điểm dừng Tab (roving tabindex): mũi tên trái/phải chuyển bay, Home/End về đầu/cuối,
// Enter (link) hay Space mở cấp 3. Mỗi bay là link có tên đọc "Bay 31, lấp đầy 91,6%, 2 ô giữ chỗ".
// Hẹp hơn độ rộng tối thiểu (mỗi bay 16px) thì dải cuộn ngang trong khung riêng (có
// `data-scroll-restoration-id` để router khôi phục vị trí cuộn khi Back).
//
// `?ke-hoach=` (story 6.2 phần B): bay có ô đích của kế hoạch và còn ô giữ chỗ mang `data-plan` và viền
// tô (plan-highlight.ts), tên đọc thêm vế "có ô giữ chỗ của kế hoạch KH-…".
//
// Bay giữ điểm dừng Tab được nhớ theo mục lịch sử (`__TSR_key` của router): Back từ mặt cắt bay 3
// về dải thì điểm dừng vẫn ở bay 3, không về bay 1. Mục mới (vào từ D1, breadcrumb) bắt đầu ở bay 1.

/** Bay giữ điểm dừng Tab theo mục lịch sử của trang block. Chỉ sống trong phiên tab. */
const tabStopByEntry = new Map<string, number>()

interface BayStripProps {
  code: string
  bays: readonly BayFillOut[]
  search: BlockSearch
  busy?: boolean
  /** Kế hoạch đang tô (`?ke-hoach=`): mã và các bay có ô đích của kế hoạch trong block. */
  plan?: { code: string; bays: ReadonlySet<number> }
}

export function BayStrip({ code, bays, search, busy = false, plan }: BayStripProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const hintId = useId()
  const links = useRef(new Map<number, HTMLAnchorElement>())
  const entryKey = useLocation({ select: (location) => location.state.__TSR_key })
  // Bay giữ điểm dừng Tab; dữ liệu poll mới không đổi bay này.
  const [active, setActive] = useState(() => (entryKey && tabStopByEntry.get(entryKey)) || (bays[0]?.bay ?? 1))
  const [pointed, setPointed] = useState<number | null>(null)
  const activeIndex = Math.max(
    0,
    bays.findIndex((bay) => bay.bay === active),
  )
  const tabStop = bays[activeIndex]?.bay
  const shown = bays.find((bay) => bay.bay === (pointed ?? tabStop))

  useEffect(() => {
    if (entryKey && tabStop !== undefined) tabStopByEntry.set(entryKey, tabStop)
  }, [entryKey, tabStop])

  function focusIndex(index: number) {
    const bay = bays[Math.min(Math.max(index, 0), bays.length - 1)]
    if (!bay) return
    setActive(bay.bay)
    links.current.get(bay.bay)?.focus()
  }

  function onKeyDown(event: KeyboardEvent<HTMLOListElement>) {
    // Phím có bổ trợ (Alt+mũi tên là Back/Forward của trình duyệt) để trình duyệt xử lý.
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    switch (event.key) {
      case 'ArrowRight':
        focusIndex(activeIndex + 1)
        break
      case 'ArrowLeft':
        focusIndex(activeIndex - 1)
        break
      case 'Home':
        focusIndex(0)
        break
      case 'End':
        focusIndex(bays.length - 1)
        break
      case ' ':
        if (tabStop === undefined) return
        void navigate({ to: '/bai/$code/$bay', params: { code, bay: String(tabStop) }, search: blockSearchOf(search) })
        break
      default:
        return
    }
    event.preventDefault()
  }

  return (
    <div className="flex flex-col gap-2">
      {/* Khung cuộn riêng khi hẹp hơn độ rộng tối thiểu của dải. */}
      <div data-slot="bay-strip" data-scroll-restoration-id="d2-bay-strip" className="max-w-full overflow-x-auto rounded-xl bg-panel">
        <div className="min-w-max p-3 sm:p-4">
          <ol
            aria-label={t('yardBlock.strip.label', { code, bays: bays.length })}
            aria-describedby={hintId}
            aria-busy={busy || undefined}
            onKeyDown={onKeyDown}
            onPointerLeave={() => setPointed(null)}
            className="flex gap-0.5"
          >
            {bays.map((bay) => {
              const step = fillStep(bay.fill_percent)
              const labelled = bay.bay === 1 || bay.bay % 5 === 0
              const planned = plan !== undefined && isPlanBay(bay, plan.bays)
              const label = bayLabel(t, bay)
              return (
                <li key={bay.bay} className="flex min-w-4 flex-1 flex-col items-center gap-1">
                  <Link
                    ref={(element) => {
                      if (element) links.current.set(bay.bay, element)
                      else links.current.delete(bay.bay)
                    }}
                    to="/bai/$code/$bay"
                    params={{ code, bay: String(bay.bay) }}
                    search={blockSearchOf(search)}
                    tabIndex={bay.bay === tabStop ? 0 : -1}
                    aria-label={planned && plan ? t('yardBlock.plan.bayLabel', { label, code: plan.code }) : label}
                    data-bay={bay.bay}
                    data-step={step}
                    data-reserved={bay.reserved > 0 || undefined}
                    data-plan={planned ? 'true' : undefined}
                    onFocus={() => setActive(bay.bay)}
                    onPointerEnter={() => setPointed(bay.bay)}
                    className={cn(
                      'relative block h-16 w-full rounded-sm border',
                      STEP_CLASSES[step],
                      planned && PLAN_BAY_CLASS,
                    )}
                  >
                    {bay.reserved > 0 && (
                      <span
                        aria-hidden="true"
                        data-slot="bay-reserved-mark"
                        className="absolute top-1 left-1/2 size-1.5 -translate-x-1/2 rounded-full bg-current"
                      />
                    )}
                  </Link>
                  <span
                    aria-hidden="true"
                    className={cn('label tabular-nums text-muted-foreground', !labelled && 'invisible')}
                  >
                    {t('yardBlock.strip.bayNumber', { bay: bay.bay })}
                  </span>
                </li>
              )
            })}
          </ol>
        </div>
      </div>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        {/* Chi tiết của bay đang trỏ: chỉ để nhìn, tên đọc của link đã có đủ số liệu. */}
        <p aria-hidden="true" data-slot="bay-detail" className="body-sm min-h-6 font-medium text-ink tabular-nums">
          {shown &&
            t('yardBlock.strip.detail', {
              bay: shown.bay,
              occupied: formatInteger(shown.occupied),
              capacity: formatInteger(shown.capacity),
              percent: formatPercent(shown.fill_percent),
            })}
          {shown && shown.reserved > 0 && t('yardBlock.strip.detailReserved', { count: formatInteger(shown.reserved) })}
        </p>
        <p id={hintId} className="label text-muted-foreground">
          {t('yardBlock.strip.hint')}
        </p>
      </div>
    </div>
  )
}

/** Skeleton đúng hình dải cho lần tải đầu. */
export function BayStripSkeleton({ bays = 38 }: { bays?: number }) {
  return (
    <div aria-hidden="true" className="max-w-full overflow-x-auto rounded-xl bg-panel" data-slot="bay-strip-skeleton">
      <div className="min-w-max p-3 sm:p-4">
        <div className="flex gap-0.5">
          {Array.from({ length: bays }, (_, index) => (
            <span key={index} className="flex min-w-4 flex-1 flex-col gap-1">
              <span className="h-16 rounded-sm bg-mist motion-safe:animate-pulse" />
              <span className="h-[17px]" />
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}
