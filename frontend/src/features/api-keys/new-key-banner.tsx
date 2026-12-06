import { Check, Copy, EyeOff, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner, BannerButton } from '@/components/ui/banner'
import { SYSTEM_LABEL_KEYS, type IssueOutcome } from '@/features/api-keys/rules'
import { copyText, selectContents } from '@/lib/copy-text'

// Dải key vừa cấp của D12 (story 7.1 phần B), theo mẫu dải mật khẩu tạm của D11
// (src/features/accounts/temporary-password-banner.tsx):
// - Có key: banner-info, tiêu đề nêu hệ thống, chuỗi key kiểu mono-id, "Sao chép" (Clipboard API qua
//   src/lib/copy-text.ts; xong thì "Đã sao chép" khoảng 2 giây; không sao chép được thì bôi chọn key), câu
//   "chỉ hiện một lần", nút "Đã lưu, ẩn key".
// - Phản hồi gửi lại cùng Idempotency-Key (`key: null`): banner-warning hướng dẫn thu hồi rồi cấp lại, không
//   có chuỗi key, không có "Sao chép".
// Chuỗi key chỉ nằm trong state của màn (api-keys-screen.tsx): không vào cache của react-query, URL,
// storage hay log; rời màn là mất.

const COPIED_MS = 2000

type CopyState = 'idle' | 'copied' | 'failed'

interface NewKeyBannerProps {
  outcome: IssueOutcome
  onClose: () => void
}

export function NewKeyBanner({ outcome, onClose }: NewKeyBannerProps) {
  const { t } = useTranslation()
  const [copyState, setCopyState] = useState<CopyState>('idle')
  const keyRef = useRef<HTMLElement>(null)
  const system = t(SYSTEM_LABEL_KEYS[outcome.scope])

  useEffect(() => {
    if (copyState !== 'copied') return
    const timer = setTimeout(() => setCopyState('idle'), COPIED_MS)
    return () => clearTimeout(timer)
  }, [copyState])

  if (outcome.kind === 'replayed') {
    return (
      <Banner
        variant="warning"
        data-kind="replayed"
        title={t('apiKeys.replayed.title', { system })}
        actions={
          <BannerButton onClick={onClose}>
            <X aria-hidden="true" />
            {t('apiKeys.replayed.close')}
          </BannerButton>
        }
      >
        <p>{t('apiKeys.replayed.message', { prefix: outcome.prefix })}</p>
      </Banner>
    )
  }

  const { key } = outcome
  const copied = copyState === 'copied'

  async function copy() {
    setCopyState(await copyText(key, { fallback: () => selectContents(keyRef.current) }))
  }

  return (
    <Banner
      variant="info"
      data-kind="issued"
      title={t('apiKeys.issued.title', { system })}
      actions={
        <>
          {/* Đủ rộng cho "Đã sao chép": nút không đổi cỡ khi đổi chữ. */}
          <BannerButton className="min-w-44" onClick={() => void copy()}>
            {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
            {copied ? t('apiKeys.issued.copied') : t('apiKeys.issued.copy')}
          </BannerButton>
          <BannerButton onClick={onClose}>
            <EyeOff aria-hidden="true" />
            {t('apiKeys.issued.hide')}
          </BannerButton>
        </>
      }
    >
      <p className="my-1">
        <code ref={keyRef} data-slot="api-key-secret" className="mono-id break-all select-all">
          {key}
        </code>
      </p>
      <p>{t('apiKeys.issued.notice', { system })}</p>
      {copyState === 'failed' && <p className="mt-1">{t('apiKeys.issued.copyFailed')}</p>}
    </Banner>
  )
}
