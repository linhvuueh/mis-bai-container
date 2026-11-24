import { useId } from 'react'
import { useTranslation } from 'react-i18next'

// Cột "Cần xử lý" của D1 (UX-DR52): 360px bên phải heatmap từ 1280px, hẹp hơn thì nằm dưới.
// Epic 2 chỉ có trạng thái trống; các loại mục (đổi ô, lượt xe, cảnh báo, kế hoạch) do Epic 3–6
// gắn thêm, mỗi mục một hành động.

export function AttentionPanel() {
  const { t } = useTranslation()
  const headingId = useId()

  return (
    <section
      aria-labelledby={headingId}
      data-slot="attention-panel"
      className="flex min-w-0 flex-col gap-2 rounded-xl bg-panel p-4"
    >
      <h2 id={headingId} className="title">
        {t('yardOverview.attention.heading')}
      </h2>
      <p className="body-sm text-pretty text-slate">{t('yardOverview.attention.empty')}</p>
    </section>
  )
}
