import { cn } from '@/lib/utils'

// Thanh tiến độ của D8 (story 2.10 phần C): `role="progressbar"` theo `progress_done/progress_total`
// của lần import. Rãnh nền mist bo tròn cao 8px, phần đã xong màu status-info (≥ 3:1 trên mist ở
// cả hai theme). Số liệu luôn có chữ đi kèm (`valueText`, hiện cạnh thanh), không chỉ có hình.
// Chưa biết tổng thì thanh không có giá trị (`aria-valuenow` bỏ trống, phần xong rộng 0).

interface ProgressBarProps {
  label: string
  done: number
  total: number | null
  /** Chữ đọc và hiện cạnh thanh, vd. "0/312 dòng". */
  valueText: string
  className?: string
}

export function ProgressBar({ label, done, total, valueText, className }: ProgressBarProps) {
  const known = total !== null && total > 0
  const percent = known ? Math.min(100, Math.max(0, (done / total) * 100)) : 0

  return (
    <div className={cn('flex min-w-0 items-center gap-3', className)}>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={known ? total : undefined}
        aria-valuenow={known ? Math.min(done, total) : undefined}
        aria-valuetext={valueText}
        className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-mist"
      >
        <div
          className="h-full rounded-full bg-status-info transition-[width] duration-(--m-out) ease-control motion-reduce:transition-none"
          style={{ width: `${percent}%` }}
        />
      </div>
      <span className="label shrink-0 text-slate tabular-nums">{valueText}</span>
    </div>
  )
}
