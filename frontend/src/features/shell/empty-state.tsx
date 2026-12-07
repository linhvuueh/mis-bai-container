import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

/** Trạng thái trống của màn đầu chưa được xây (story 1.4): epic dựng màn nào thì thay khung
 *  trống của màn đó. Máy tính: panel trên canvas; hiện trường: khối có viền 1px line vì nằm
 *  trên nền panel, chữ cỡ hiện trường màu slate (≥ 7:1). */
export function EmptyState({ field = false, message }: { field?: boolean; message?: string }) {
  const { t } = useTranslation()

  return (
    <p
      className={cn(
        'rounded-xl p-4 text-pretty',
        field ? 'body-field border border-line text-slate' : 'body bg-panel text-slate sm:p-6',
      )}
    >
      {message ?? t('shell.emptyState')}
    </p>
  )
}
