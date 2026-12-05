import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { isPlanHighlightable, mapBlock, otherPlanBlocks } from '@/features/vessel-plans/rules'
import { PLAN_CELL_CLASS, type PlanMapState } from '@/features/yard-block/plan-highlight'
import { blockSearchOf, type BlockSearch } from '@/features/yard-block/search'
import { cn } from '@/lib/utils'

// Dòng chú thích của việc tô ô giữ chỗ của một kế hoạch tàu trên D2 (`?ke-hoach=KH-…`, story 6.2 phần
// B; UX-DR53, UJ-4 bước 4). Viền tô là vòng mực 2px cách 1–2px nền panel bên ngoài bay/ô (hình, không chỉ
// màu; tên đọc của bay/ô cũng ghi kế hoạch).
//
// - Kế hoạch chờ duyệt hay đã duyệt, có ô đích: "Ô giữ chỗ của kế hoạch KH-…", kèm link tới các block
//   khác còn ô đích (giữ `ke-hoach`). Không có ô đích nào: "Kế hoạch KH-… chưa có ô giữ chỗ."
// - Đang tạo gợi ý, đã hủy, đã được thay thế: không tô, một câu theo trạng thái.
// - Đọc lỗi: không tô, một câu nhỏ theo lỗi (403, 404, khác); sơ đồ vẫn chạy.

const NOTE = 'label text-muted-foreground'

export function PlanNote({ state, block, search }: { state: PlanMapState; block: string; search: BlockSearch }) {
  const { t } = useTranslation()
  if (state.error) {
    const key =
      state.error === 'forbidden'
        ? 'yardBlock.plan.forbidden'
        : state.error === 'notFound'
          ? 'yardBlock.plan.notFound'
          : 'yardBlock.plan.error'
    return (
      <p data-slot="plan-map-error" data-error={state.error} className={NOTE}>
        {t(key, { code: state.code })}
      </p>
    )
  }
  const plan = state.plan
  if (!plan) return null
  if (!isPlanHighlightable(plan.status)) {
    const key =
      plan.status === 'COMPUTING'
        ? 'yardBlock.plan.computing'
        : plan.status === 'SUPERSEDED'
          ? 'yardBlock.plan.superseded'
          : 'yardBlock.plan.cancelled'
    return (
      <p data-slot="plan-map-status" data-status={plan.status} className={NOTE}>
        {t(key, { code: plan.code })}
      </p>
    )
  }
  if (mapBlock(plan.items) === null) {
    return (
      <p data-slot="plan-map-status" data-status={plan.status} className={NOTE}>
        {t('yardBlock.plan.noTargets', { code: plan.code })}
      </p>
    )
  }
  const others = otherPlanBlocks(plan.items, block)
  return (
    <div data-slot="plan-map-note" className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <p className="label flex items-center gap-2 text-slate">
        <span
          aria-hidden="true"
          className={cn('inline-block h-4 w-5 shrink-0 rounded-sm bg-mist', PLAN_CELL_CLASS, 'ring-offset-1')}
        />
        {t('yardBlock.plan.legend', { code: plan.code })}
      </p>
      {others.length > 0 && (
        <p className="label flex flex-wrap items-center gap-x-2 text-slate">
          <span>{t('yardBlock.plan.otherBlocks')}</span>
          {others.map((other) => (
            <Link
              key={other}
              to="/bai/$code"
              params={{ code: other }}
              search={blockSearchOf(search)}
              data-slot="plan-other-block"
              className="inline-flex min-h-11 items-center rounded-sm font-medium text-ink underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
            >
              {t('yardBlock.heading', { code: other })}
            </Link>
          ))}
        </p>
      )}
    </div>
  )
}
