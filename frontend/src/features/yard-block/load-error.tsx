import { OctagonX } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { toApiError } from '@/lib/errors'

/** Lần tải đầu lỗi (cùng hình với D1): câu "Không tải được …" kèm lý do và "Thử lại" (tải lại không
 *  gắn header poll). */
export function LoadError({
  message,
  error,
  retrying,
  onRetry,
}: {
  message: string
  error: unknown
  retrying: boolean
  onRetry: () => void
}) {
  const { t } = useTranslation()

  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{message}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('yardOverview.retrying') : t('yardOverview.retry')}
      </Button>
    </div>
  )
}
