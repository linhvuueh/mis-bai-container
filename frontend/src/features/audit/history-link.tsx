import { Link } from '@tanstack/react-router'
import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { labelOf, type LabelMap } from '@/features/audit/format-change'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// Link "Lịch sử" của một đối tượng (FR-24, UX-DR26): mở S3 · Nhật ký lọc sẵn theo đối tượng
// đó (`loai-doi-tuong`, `doi-tuong`; `ma-doi-tuong` chỉ để chip hiện mã). Chỉ hiện khi tài
// khoản được gọi `list_audit_entries` (theo `me.permissions` của GET /api/me); không có
// quyền thì ẩn hẳn, không hiện link xám.

const LIST_AUDIT_ENTRIES = 'list_audit_entries'

interface HistoryLinkProps {
  me: Me
  /** Loại đối tượng (tên model ở máy chủ), ví dụ `User`. */
  objectType: string
  objectId: number
  /** Mã nghiệp vụ của đối tượng, ví dụ tên đăng nhập. */
  objectCode: string
  className?: string
}

export function HistoryLink({ me, objectType, objectId, objectCode, className }: HistoryLinkProps) {
  const { t } = useTranslation()

  if (!me.permissions.includes(LIST_AUDIT_ENTRIES)) return null

  const typeLabel = labelOf(t('audit.objectTypes', { returnObjects: true }) as LabelMap, objectType)
  const object = objectCode
    ? t('audit.filters.objectWithCode', { type: typeLabel, code: objectCode })
    : t('audit.filters.objectWithId', { type: typeLabel, id: objectId })

  return (
    <Link
      to="/nhat-ky"
      search={{
        'loai-doi-tuong': objectType,
        'doi-tuong': objectId,
        'ma-doi-tuong': objectCode || undefined,
      }}
      aria-label={t('audit.historyLabel', { object })}
      className={cn(
        'inline-flex min-h-6 items-center gap-1 rounded-sm text-sm leading-[1.25] font-medium text-ink',
        'underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
        className,
      )}
    >
      <History aria-hidden="true" className="size-3.5 shrink-0 text-slate" />
      {t('audit.history')}
    </Link>
  )
}
