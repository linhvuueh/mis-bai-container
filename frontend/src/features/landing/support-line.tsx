import { useQuery } from '@tanstack/react-query'
import { Fragment } from 'react'
import { useTranslation } from 'react-i18next'

import { metaQuery } from '@/lib/meta'
import { cn } from '@/lib/utils'

import { supportContact, telHref } from './policy.ts'

// Dòng "Hỗ trợ khách hàng" dùng chung cho footer landing (nền mực) và trang "Chính sách dữ liệu cá
// nhân" (nền sáng). Số và email lấy từ GET /api/meta (MIS_SUPPORT_PHONE, MIS_SUPPORT_EMAIL), kèm
// "(giả định)" khi MIS_SUPPORT_CONTACT_ASSUMED bật. Meta chưa có, lỗi, hay cả hai trống: chỉ ghi
// "liên hệ bộ phận Điều độ của cảng".

interface SupportLineProps {
  className?: string
  /** Lớp của link `tel:` và `mailto:` (màu theo nền). */
  linkClassName?: string
}

export function SupportLine({ className, linkClassName }: SupportLineProps) {
  const { t } = useTranslation('landing')
  const { data } = useQuery(metaQuery)
  const contact = supportContact(data)

  const parts: { href: string; label: string }[] = []
  if (contact?.phone) parts.push({ href: telHref(contact.phone), label: contact.phone })
  if (contact?.email) parts.push({ href: `mailto:${contact.email}`, label: contact.email })

  return (
    <p data-support-line className={className}>
      {t('footer.supportLabel')}:{' '}
      {parts.length === 0
        ? t('footer.supportFallback')
        : parts.map((part, index) => (
            <Fragment key={part.href}>
              {index > 0 && ' · '}
              <a
                href={part.href}
                className={cn(
                  'inline-flex min-h-11 items-center [overflow-wrap:anywhere] underline decoration-1 underline-offset-[3px] hover:decoration-2 focus-visible:decoration-2',
                  linkClassName,
                )}
              >
                {part.label}
              </a>
              {contact?.assumed && ` ${t('footer.assumed')}`}
            </Fragment>
          ))}
    </p>
  )
}
