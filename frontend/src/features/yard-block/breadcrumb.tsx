import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { blockSearchOf, yardSearchOf, type BlockSearch } from '@/features/yard-block/search'

// Breadcrumb của D2 (EXPERIENCE.md "Sơ đồ bãi"): "Bãi › F5" ở cấp 2, "Bãi › F5 › Bay 31" ở cấp 3.
// Các mục trước là link (giữ bộ lọc của D1; link block giữ cả cách xem của cấp 2), mục cuối là
// chữ thường mang `aria-current="page"`. Dấu › là icon trang trí, không đọc.

// Link của router tự gắn aria-current khi trang đang mở nằm dưới đường dẫn của nó (/bai/F5 dưới
// /bai): chỉ tính khi trùng hẳn, nên mục trước của breadcrumb không mang aria-current.
const EXACT = { exact: true }

const LINK =
  'inline-flex min-h-11 items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2'

export function YardBreadcrumb({ code, bay, search }: { code: string; bay?: number; search: BlockSearch }) {
  const { t } = useTranslation()

  return (
    <nav aria-label={t('yardBlock.breadcrumb.label')} data-slot="breadcrumb">
      <ol className="body flex flex-wrap items-center gap-x-1.5">
        <li className="flex items-center gap-1.5">
          <Link to="/bai" search={yardSearchOf(search)} activeOptions={EXACT} className={LINK}>
            {t('yardBlock.breadcrumb.yard')}
          </Link>
          <Separator />
        </li>
        <li className="flex items-center gap-1.5">
          {bay === undefined ? (
            <span aria-current="page" className="text-ink">
              {code}
            </span>
          ) : (
            <>
              <Link to="/bai/$code" params={{ code }} search={blockSearchOf(search)} activeOptions={EXACT} className={LINK}>
                {code}
              </Link>
              <Separator />
            </>
          )}
        </li>
        {bay !== undefined && (
          <li>
            <span aria-current="page" className="text-ink">
              {t('yardBlock.breadcrumb.bay', { bay })}
            </span>
          </li>
        )}
      </ol>
    </nav>
  )
}

function Separator() {
  return <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
}
