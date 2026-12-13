// Lớp dùng chung của landing (DESIGN.md Layout & Spacing, components).

/** Vùng nội dung: rộng tối đa page-max (1240px), lề hai bên clamp(16px, 4vw, 48px). */
export const PAGE = 'mx-auto box-content max-w-page-max px-[clamp(16px,4vw,48px)]'

/** card-landing: nền panel, bo 32px đệm 32px; dưới 900px bo 24px đệm 24px; không viền, không bóng. */
export const CARD = 'rounded-2xl bg-panel p-6 landing:rounded-3xl landing:p-8'

/** Neo cuộn tới không nằm dưới nav dính (cao 64px, từ 900px 96px). */
export const SCROLL_MARGIN = 'scroll-mt-16 landing:scroll-mt-24'

/** Mốc `landing` (900px) dạng media query, trùng `--breakpoint-landing` trong src/index.css. */
export const LANDING_WIDE_QUERY = '(min-width: 56.25rem)'

/** Chiều cao section cảnh 4, 5, 6, 7 ở chế độ `stage` (story 9.4), khớp HA_SECTION_SVH của
 *  stage3d/timeline-ha.ts: tổng 1680svh như `.ha` của mockup. */
export const HA_SECTION_CLASS = ['h-[445svh]', 'h-[395svh]', 'h-[395svh]', 'h-[445svh]'] as const

/** Chiều cao section cảnh 1, 2, 3 ở chế độ `stage` từ 900px (story 9.2), khớp FLOW_SECTION_SVH của
 *  flow-model.ts: tổng 330svh như `.flow` của mockup. */
export const FLOW_SECTION_CLASS = ['h-[126.67svh]', 'h-[76.66svh]', 'h-[126.67svh]'] as const
