import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { getAccount } from '@/client'
import { Button } from '@/components/ui/button'
import { AccountForm } from '@/features/accounts/account-form'
import { accountKeys } from '@/features/accounts/queries'
import { AdminFrame } from '@/features/admin/admin-frame'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'

// Trang tạo (/quan-tri/tai-khoan/tao) và trang sửa (/quan-tri/tai-khoan/<id>) của D11, trong
// trang Quản trị (subnav "Tài khoản" đang chọn). Form ở src/features/accounts/account-form.tsx.

export function CreateAccountScreen({ me }: { me: Me }) {
  const { t } = useTranslation()

  return (
    <AdminFrame me={me} heading={t('accounts.form.createHeading')}>
      <AccountForm mode="create" me={me} />
    </AdminFrame>
  )
}

/** Trang sửa: nạp tài khoản bằng GET /api/accounts/{id} mỗi lần mở (không dùng bản cũ trong
 *  cache, để `version` gửi lên là bản vừa đọc). Không nạp lại ngầm (quay lại tab, có mạng lại),
 *  để không mất chữ đang gõ; chỉ "Tải lại" (STALE_VERSION) nạp lại rồi dựng lại form với giá
 *  trị mới. */
export function EditAccountScreen({ me, id }: { me: Me; id: number }) {
  const { t } = useTranslation()
  const account = useQuery({
    queryKey: accountKeys.detail(id),
    queryFn: () => unwrap(getAccount({ path: { account_id: id } })),
    retry: false,
    staleTime: Infinity,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  })
  // Số lần "Tải lại" xong: là `key` của form (dựng lại form chỉ khi người dùng tải lại), và
  // form dựng lại thì focus vào ô sửa được đầu tiên.
  const [reloads, setReloads] = useState(0)
  // Đã bấm "Tải lại": tải lại lỗi thì form vẫn hiện (lỗi nằm ở dòng tổng của form).
  const [reloadRequested, setReloadRequested] = useState(false)
  // Chỉ hiện form với bản đọc được sau khi trang mở (bản còn trong cache từ lần trước thì chờ).
  const ready = account.data !== undefined && account.isFetchedAfterMount && (account.isSuccess || reloadRequested)

  return (
    <AdminFrame me={me} heading={t('accounts.form.editHeading')}>
      {ready ? (
        <AccountForm
          key={reloads}
          mode="edit"
          me={me}
          account={account.data!}
          focusOnMount={reloads > 0}
          onReload={async () => {
            setReloadRequested(true)
            await account.refetch({ throwOnError: true })
            setReloads((count) => count + 1)
          }}
        />
      ) : account.isError ? (
        <EditLoadError error={account.error} retrying={account.isFetching} onRetry={() => void account.refetch()} />
      ) : (
        <FormSkeleton />
      )}
    </AdminFrame>
  )
}

/** Đang tải: khung form đúng hình (nhãn, ô, nút) nền mist, kèm chữ trạng thái. */
function FormSkeleton() {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className="flex w-full max-w-xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('accounts.form.loading')}
      </p>
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex flex-col gap-2">
          <span className="block h-3.5 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-11 w-full rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
      <span aria-hidden="true" className="block h-11 w-52 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không tải được tài khoản: câu chung, câu của máy chủ; 404 thì về bảng (thử lại vô ích),
 *  lỗi khác thì "Thử lại". */
function EditLoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()
  const apiError = toApiError(error)

  return (
    <div role="alert" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('accounts.form.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{apiError.message}</p>
      </div>
      {apiError.status === 404 ? (
        <Button asChild variant="secondary">
          <Link to="/quan-tri/tai-khoan">{t('accounts.form.backToList')}</Link>
        </Button>
      ) : (
        <Button variant="secondary" pending={retrying} onClick={onRetry}>
          {retrying ? t('accounts.retrying') : t('accounts.retry')}
        </Button>
      )}
    </div>
  )
}
