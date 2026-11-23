import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { OctagonX, Plus } from 'lucide-react'
import { useEffect, useRef, useState, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { listAccounts, type AccountOut } from '@/client'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { AccountStatusChip } from '@/features/accounts/account-status-chip'
import { clearCreatedAccount, peekCreatedAccount, subscribeCreatedAccount } from '@/features/accounts/created-account'
import { ACCOUNT_LIST_LIMIT, accountKeys } from '@/features/accounts/queries'
import { TemporaryPasswordBanner } from '@/features/accounts/temporary-password-banner'
import { AdminFrame } from '@/features/admin/admin-frame'
import { SCREENS } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// D11 · Tài khoản (FR-22, FR-23, UX-DR62), trong trang Quản trị. Bề mặt: Vận hành, máy tính
// · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: ai có vai trò gì, tài khoản nào đang
// chờ đổi mật khẩu? Khối lớn nhất là bảng tài khoản (data-table), sắp theo tên đăng nhập như
// máy chủ trả; một nút chính "Tạo tài khoản"; mỗi dòng một link "Sửa" dạng nút.
//
// Dữ liệu từ GET /api/accounts?limit=200 qua client sinh (không phân trang, không lọc, không
// sắp). Tổng lớn hơn số dòng thì ghi "Đang hiện n/tổng tài khoản". Trạng thái: lần tải đầu là
// skeleton; tải lại (quay về bảng) giữ dòng cũ với `aria-busy`; lỗi là thông điệp kèm "Thử
// lại". Vừa tạo tài khoản thì dải mật khẩu tạm đứng trên cùng (chỉ trong state của màn này).

export function AccountsScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Mật khẩu tạm vừa tạo chuyển vào state của màn: có sẵn lúc màn mở, hoặc được chuyển giao
  // khi màn đang mở (về bảng trong lúc máy chủ chưa trả lời). Nhận xong thì xóa bộ nhớ chung,
  // nên rời màn rồi quay lại hay tải lại trang là mất.
  const [created, setCreated] = useState(() => peekCreatedAccount(me.username))
  useEffect(() => {
    clearCreatedAccount()
    return subscribeCreatedAccount(() => {
      const account = peekCreatedAccount(me.username)
      if (!account) return
      setCreated(account)
      clearCreatedAccount()
    })
  }, [me.username])

  const accounts = useQuery({
    queryKey: accountKeys.list,
    queryFn: () => unwrap(listAccounts({ query: { limit: ACCOUNT_LIST_LIMIT } })),
    // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab.
    retry: false,
    refetchOnWindowFocus: false,
  })

  const createRef = useRef<HTMLAnchorElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  // "Thử lại" biến mất khi dữ liệu về: đưa focus tới vùng bảng (hoặc nút của thông báo lỗi
  // nếu vẫn lỗi) thay vì để rơi về <body>.
  const restoreFocus = useRef(false)
  const settled = !accounts.isPending && !accounts.isFetching

  useEffect(() => {
    if (!settled || !restoreFocus.current) return
    restoreFocus.current = false
    const active = document.activeElement
    if (active && active !== document.body) return
    const errorAction = errorRef.current?.querySelector<HTMLElement>('button')
    const target = errorAction ?? tableRef.current ?? createRef.current
    target?.focus()
  }, [settled])

  const firstLoad = accounts.isPending
  const busy = accounts.isSuccess && accounts.isFetching
  const page = accounts.data
  const shown = page?.items.length ?? 0

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/tai-khoan'].titleKey)}>
      {created && (
        <TemporaryPasswordBanner
          account={created}
          onClose={() => {
            setCreated(null)
            // Nút vừa bấm biến mất: focus sang phần tử kế tiếp theo thứ tự đọc.
            createRef.current?.focus()
          }}
        />
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button asChild>
          <Link ref={createRef} to="/quan-tri/tai-khoan/tao">
            <Plus aria-hidden="true" />
            {t('accounts.create')}
          </Link>
        </Button>
        {page && page.count > shown && (
          <p className="body-sm text-slate">{t('accounts.partial', { shown, count: page.count })}</p>
        )}
        <p role="status" className="label text-muted-foreground">
          {firstLoad ? t('accounts.loading') : busy ? t('accounts.refreshing') : ''}
        </p>
      </div>

      {accounts.isError ? (
        <LoadError
          ref={errorRef}
          error={toApiError(accounts.error)}
          retrying={accounts.isFetching}
          onRetry={() => {
            restoreFocus.current = true
            void accounts.refetch()
          }}
        />
      ) : page && page.items.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {t('accounts.empty')}
        </p>
      ) : (
        <AccountsTable ref={tableRef} accounts={page?.items ?? []} loading={firstLoad} busy={busy} />
      )}
    </AdminFrame>
  )
}

interface AccountsTableProps {
  accounts: readonly AccountOut[]
  loading: boolean
  busy: boolean
  ref?: Ref<HTMLDivElement>
}

function AccountsTable({ accounts, loading, busy, ref }: AccountsTableProps) {
  const { t } = useTranslation()
  const empty = <span className="text-muted-foreground">{t('accounts.noCompany')}</span>

  const columns: DataTableColumn<AccountOut>[] = [
    {
      id: 'name',
      header: t('accounts.columns.name'),
      className: 'max-lg:min-w-44',
      // Tên (tài khoản Khách hàng: tên doanh nghiệp), dòng dưới là tên đăng nhập; tài khoản
      // chưa có tên thì chỉ hiện tên đăng nhập.
      cell: (account) => (
        <div className="flex flex-col items-start">
          {account.name && <span className="font-medium">{account.name}</span>}
          <span className={cn('mono-id', account.name ? 'text-slate' : 'font-medium')}>{account.username}</span>
        </div>
      ),
    },
    {
      id: 'role',
      header: t('accounts.columns.role'),
      className: 'max-lg:min-w-32',
      cell: (account) => t(`roles.${account.role}`),
    },
    {
      id: 'company',
      header: t('accounts.columns.company'),
      className: 'max-lg:min-w-40',
      cell: (account) => account.company?.name ?? empty,
    },
    {
      id: 'status',
      header: t('accounts.columns.status'),
      className: 'max-lg:min-w-40',
      cell: (account) => <AccountStatusChip status={account.status} />,
    },
    {
      id: 'last-login',
      header: t('accounts.columns.lastLogin'),
      // Giờ và ngày trên một dòng (~150px).
      className: 'whitespace-nowrap',
      cell: (account) =>
        account.last_login ? (
          <time dateTime={account.last_login} className="tabular-nums">
            {formatDateTime(account.last_login)}
          </time>
        ) : (
          <span className="text-muted-foreground">{t('accounts.neverLoggedIn')}</span>
        ),
    },
    {
      id: 'actions',
      header: <span className="sr-only">{t('accounts.columns.actions')}</span>,
      className: 'w-px whitespace-nowrap',
      cell: (account) => (
        <Button asChild variant="secondary">
          <Link
            to="/quan-tri/tai-khoan/$id"
            params={{ id: String(account.id) }}
            aria-label={t('accounts.editLabel', { username: account.username })}
          >
            {t('accounts.edit')}
          </Link>
        </Button>
      ),
    },
  ]

  return (
    <DataTable
      ref={ref}
      label={t('accounts.tableLabel')}
      columns={columns}
      rows={accounts}
      rowKey={(account) => account.id}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-200"
    />
  )
}

interface LoadErrorProps {
  error: ApiError
  retrying: boolean
  onRetry: () => void
  ref?: Ref<HTMLDivElement>
}

/** Lỗi tải bảng: câu chung, câu của máy chủ (hoặc lỗi mạng), nút "Thử lại". */
function LoadError({ error, retrying, onRetry, ref }: LoadErrorProps) {
  const { t } = useTranslation()

  return (
    <div ref={ref} role="alert" className="flex flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('accounts.error')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{error.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('accounts.retrying') : t('accounts.retry')}
      </Button>
    </div>
  )
}
