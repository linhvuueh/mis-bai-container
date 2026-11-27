import { Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { copyText, selectContents } from '@/lib/copy-text'
import { cn } from '@/lib/utils'

// Nút "Sao chép mã lượt" (K1, K3; FR-08, UX-DR42–44, story 3.3). Chép đúng chuỗi liền của mã (vd.
// `LX-000457`) qua `copyText` (src/lib/copy-text.ts). Thành công thì chữ nút đổi thành "Đã sao chép"
// khoảng 2 giây (không toast). Không có Clipboard API (trang HTTP qua LAN) hoặc ghi lỗi thì phần tử
// mang `targetId` (chỗ mã đang hiện trên trang) được bôi chọn sẵn và dưới nút có câu "Chưa sao chép
// được, mã đã được chọn sẵn." Cả hai kết quả đi qua một vùng `role="status"` để trình đọc màn hình
// đọc lên.

const COPIED_MS = 2000

type CopyState = 'idle' | 'copied' | 'failed'

interface CopyCodeButtonProps {
  code: string
  /** id của phần tử đang hiện mã trên trang: bôi chọn khi không sao chép được. */
  targetId: string
  /** `row`: nút trong hàng bảng; `default`: cỡ app. */
  size?: 'default' | 'row'
  className?: string
}

export function CopyCodeButton({ code, targetId, size = 'default', className }: CopyCodeButtonProps) {
  const { t } = useTranslation()
  const [state, setState] = useState<CopyState>('idle')

  useEffect(() => {
    if (state !== 'copied') return
    const timer = setTimeout(() => setState('idle'), COPIED_MS)
    return () => clearTimeout(timer)
  }, [state])

  async function copy() {
    const result = await copyText(code, { fallback: () => selectContents(document.getElementById(targetId)) })
    setState(result)
  }

  const copied = state === 'copied'

  return (
    <span className={cn('inline-flex flex-col items-start gap-1', className)}>
      <Button
        type="button"
        variant="secondary"
        size={size}
        // Đủ rộng cho cả hai chữ: nút không đổi cỡ khi đổi chữ.
        className="min-w-44"
        data-slot="copy-truck-visit"
        data-state={state}
        onClick={() => void copy()}
      >
        {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
        {copied ? t('truckVisits.copy.copied') : t('truckVisits.copy.label')}
      </Button>
      <span role="status" className={cn(state === 'failed' ? 'body-sm max-w-60 whitespace-normal text-pretty text-slate' : 'sr-only')}>
        {state === 'failed'
          ? t('truckVisits.copy.failed')
          : copied
            ? t('truckVisits.copy.copiedStatus', { code })
            : ''}
      </span>
    </span>
  )
}
