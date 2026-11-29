import { RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { formatTime } from '@/lib/format'
import { serverNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'

// Dòng độ mới dùng chung (UX-DR27, port-design port-domain §6), đặt ở góc vùng dữ liệu tự cập
// nhật (src/lib/polled-query.ts): "Cập nhật n giây trước" kèm nút "Làm mới". Quá ngưỡng cũ thì
// chữ đổi thành `chip-warning` "Dữ liệu có thể đã cũ, đang thử kết nối lại". Không có chấm
// "live" nhấp nháy.
//
// "n giây trước" tính theo giờ máy chủ và đổi mỗi giây, nên không nằm trong vùng `aria-live`
// (trình đọc màn hình không đọc mỗi giây). Chỉ chip "cũ" nằm trong vùng `role="status"`: hiện ra
// thì được đọc một lần.
//
// Cỡ `field` (màn hiện trường G1): chữ `label-field` 15px, `chip-field`, nút "Làm mới" cao 48px.
//
// `paused` (vùng đang "Tạm dừng cập nhật", bảng dày D5): dòng ghi "Đã tạm dừng cập nhật lúc 14:05" (giờ
// cảng của `updatedAt`, tức của dữ liệu đang hiện; trong vùng status, đọc một lần khi bật), không có nút
// "Làm mới" (nút "Tiếp tục" của màn lo việc tải lại), không có chip "cũ".

interface FreshnessProps {
  /** Giờ máy chủ (ms) của lần cập nhật thành công gần nhất; chưa có thì chỉ hiện nút. */
  updatedAt: number | undefined
  stale: boolean
  refreshing: boolean
  onRefresh: () => void
  /** Vùng đang tạm dừng cập nhật (`usePolledQuery({ paused })`). */
  paused?: boolean
  size?: 'default' | 'field'
  className?: string
}

export function Freshness({
  updatedAt,
  stale,
  refreshing,
  onRefresh,
  paused = false,
  size = 'default',
  className,
}: FreshnessProps) {
  const { t } = useTranslation()
  const seconds = useSecondsSince(updatedAt)
  const field = size === 'field'

  return (
    <div data-slot="freshness" className={cn('flex flex-wrap items-center gap-x-3 gap-y-1', className)}>
      {/* Một mục của hàng (không cách giữa hai phần con, mỗi lúc chỉ một phần có chữ). Vùng
          status là phần tử inline thường, không `display: contents` (vài trình duyệt và trình
          đọc màn hình bỏ vai trò của phần tử đó). */}
      <span className="inline-flex items-center">
        <span role="status">
          {paused ? (
            <span data-slot="freshness-paused" className={cn(field ? 'label-field' : 'label', 'text-muted-foreground')}>
              {updatedAt === undefined
                ? t('freshness.paused')
                : t('freshness.pausedAt', { time: formatTime(new Date(updatedAt)) })}
            </span>
          ) : (
            stale && (
              <Chip variant="warning" size={field ? 'field' : 'default'}>
                {t('freshness.stale')}
              </Chip>
            )
          )}
        </span>
        {!stale && !paused && updatedAt !== undefined && (
          <span
            data-slot="freshness-age"
            className={cn(field ? 'label-field' : 'label', 'text-muted-foreground tabular-nums')}
          >
            {t('freshness.updated', { seconds })}
          </span>
        )}
      </span>
      {!paused && (
        <Button
          variant="secondary"
          size={field ? 'default' : 'row'}
          className={field ? 'h-12' : undefined}
          pending={refreshing}
          onClick={onRefresh}
        >
          <RefreshCw aria-hidden="true" className="size-4" />
          {refreshing ? t('freshness.refreshing') : t('freshness.refresh')}
        </Button>
      )}
    </div>
  )
}

/** Số giây (theo giờ máy chủ) từ `since`, cập nhật mỗi giây. */
function useSecondsSince(since: number | undefined): number {
  const [now, setNow] = useState(() => serverNow())

  useEffect(() => {
    if (since === undefined) return
    let timer: number | undefined
    const tick = () => {
      setNow(serverNow())
      timer = window.setTimeout(tick, 1000)
    }
    timer = window.setTimeout(tick, 1000)
    return () => window.clearTimeout(timer)
  }, [since])

  if (since === undefined) return 0
  return Math.max(0, Math.floor((now - since) / 1000))
}
