import { useState } from 'react'

import { nextNotice, type FactsNotice } from '@/features/containers/facts'

// Trạng thái chung của các khối thao tác trên một lượt (G5 `OpenVisit`, D7 danh sách lượt; story 3.4
// phần B): mỗi lúc chỉ một khối mở (đổi cờ, hoặc gỡ một cảnh báo), mở khối này thì khối khác đóng; và
// dải trên trang (container-facts-actions.tsx `FactsNoticeBanner`). Mở một khối hoặc một lần gửi lỗi thì
// dải cũ được bỏ, không để dải "đã cập nhật" đứng cạnh một lỗi mới.

/** Điều khiển của một khối, do `useFactsBlocks().control(key)` cấp. */
export interface FactsBlockControl {
  open: boolean
  /** Mở khối này (khối khác đóng), bỏ dải cũ. */
  onOpen: () => void
  /** Đóng khối này; khối khác đã mở thay thì không đụng tới. */
  onClose: () => void
  /** Đặt dải (`null`: bỏ dải). */
  onNotice: (text: string | null, tone?: FactsNotice['tone']) => void
}

export function useFactsBlocks() {
  const [notice, setNotice] = useState<FactsNotice | null>(null)
  const [openKey, setOpenKey] = useState<string | null>(null)

  function onNotice(text: string | null, tone: FactsNotice['tone'] = 'success') {
    setNotice((current) => (text === null ? null : nextNotice(current, text, tone)))
  }

  function control(key: string): FactsBlockControl {
    return {
      open: openKey === key,
      onOpen: () => {
        setOpenKey(key)
        setNotice(null)
      },
      onClose: () => setOpenKey((current) => (current === key ? null : current)),
      onNotice,
    }
  }

  return { notice, control }
}
