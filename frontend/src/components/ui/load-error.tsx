import { OctagonX } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { toApiError } from '@/lib/errors'
import { cn } from '@/lib/utils'

// Lỗi tải lần đầu dùng chung (G1, "Đã xử lý", G5): câu chung (`message`), câu của máy chủ (hoặc lỗi
// mạng), nút "Thử lại". `field`: cỡ hiện trường (chữ ≥ 15px, nút cao 48px); không thì cỡ máy tính, một
// khối panel như K1.

export function LoadError({
  message,
  error,
  retrying,
  onRetry,
  field = false,
}: {
  message: string
  error: unknown
  retrying: boolean
  onRetry: () => void
  field?: boolean
}) {
  const { t } = useTranslation()

  return (
    <div
      role="alert"
      className={cn('flex flex-col gap-3', field ? 'items-stretch' : 'items-start rounded-xl bg-panel p-4 sm:p-6')}
    >
      <div className="flex flex-col gap-1">
        <p className={cn('flex items-start gap-2 text-destructive', field ? 'body-field font-semibold' : 'body font-medium')}>
          <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-0.5')} />
          <span>{message}</span>
        </p>
        <p className={cn(field ? 'label-field' : 'body-sm', 'text-pretty text-slate')}>{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" className={field ? 'h-12' : undefined} pending={retrying} onClick={onRetry}>
        {retrying ? t('loadError.retrying') : t('loadError.retry')}
      </Button>
    </div>
  )
}
