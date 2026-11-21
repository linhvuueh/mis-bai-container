import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

/** Đặt `document.title` dạng "Trang · Điều phối bãi container" khi màn được mở
 *  (EXPERIENCE.md "Đổi màn"). `page` là chữ đã dịch. */
export function useDocumentTitle(page: string) {
  const { t } = useTranslation()
  const title = t('app.documentTitle', { page })

  useEffect(() => {
    document.title = title
  }, [title])
}
