import { Check, Copy, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner, BannerButton } from '@/components/ui/banner'
import type { CreatedAccount } from '@/features/accounts/created-account'

// Dải mật khẩu tạm của D11 (FR-23, EXPERIENCE.md "Mật khẩu tạm vừa tạo"): banner-info trên
// cùng bảng, mật khẩu kiểu mono-id, nút "Sao chép" và "Đóng", câu nhắc chỉ hiện một lần. Sao
// chép xong nút đổi thành "Đã sao chép" khoảng 2 giây; trình duyệt không cho sao chép thì
// mật khẩu được bôi chọn sẵn để người dùng tự sao chép. Mật khẩu chỉ nằm trong state của
// bảng (src/features/accounts/created-account.ts).

const COPIED_MS = 2000

type CopyState = 'idle' | 'copied' | 'failed'

interface TemporaryPasswordBannerProps {
  account: CreatedAccount
  onClose: () => void
}

export function TemporaryPasswordBanner({ account, onClose }: TemporaryPasswordBannerProps) {
  const { t } = useTranslation()
  const [copyState, setCopyState] = useState<CopyState>('idle')
  const passwordRef = useRef<HTMLElement>(null)

  useEffect(() => {
    if (copyState !== 'copied') return
    const timer = setTimeout(() => setCopyState('idle'), COPIED_MS)
    return () => clearTimeout(timer)
  }, [copyState])

  /** Bôi chọn mật khẩu để người dùng tự sao chép (Ctrl+C, menu của trình duyệt). */
  function selectPassword() {
    const element = passwordRef.current
    const selection = window.getSelection()
    if (!element || !selection) return
    selection.selectAllChildren(element)
  }

  async function copy() {
    try {
      // Không có Clipboard API (trang không an toàn, trình duyệt cũ) cũng tính là lỗi.
      if (!navigator.clipboard) throw new Error('Clipboard API không có')
      await navigator.clipboard.writeText(account.temporaryPassword)
      setCopyState('copied')
    } catch {
      selectPassword()
      setCopyState('failed')
    }
  }

  const copied = copyState === 'copied'

  return (
    <Banner
      variant="info"
      title={t('accounts.temporaryPassword.title', { username: account.username })}
      actions={
        <>
          {/* Đủ rộng cho "Đã sao chép": nút không đổi cỡ khi đổi chữ. */}
          <BannerButton className="min-w-44" onClick={() => void copy()}>
            {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
            {copied ? t('accounts.temporaryPassword.copied') : t('accounts.temporaryPassword.copy')}
          </BannerButton>
          <BannerButton onClick={onClose}>
            <X aria-hidden="true" />
            {t('accounts.temporaryPassword.close')}
          </BannerButton>
        </>
      }
    >
      <p className="my-1">
        <code ref={passwordRef} data-slot="temporary-password" className="mono-id break-all select-all">
          {account.temporaryPassword}
        </code>
      </p>
      <p>{t('accounts.temporaryPassword.notice')}</p>
      {copyState === 'failed' && <p className="mt-1">{t('accounts.temporaryPassword.copyFailed')}</p>}
    </Banner>
  )
}
