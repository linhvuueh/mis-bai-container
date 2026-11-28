import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX, Plus } from 'lucide-react'
import { useEffect, useRef, useState, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import { listAccounts, type AccountOut, type AccountPageOut } from '@/client'
import { Button } from '@/components/ui/button'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { useToast } from '@/components/ui/toast'
import {
  AccountActionPanel,
  type AccountActionKind,
  type AccountActionResult,
} from '@/features/accounts/account-action-panel'
import { AccountStatusChip } from '@/features/accounts/account-status-chip'
import {
  clearCreatedAccount,
  handOverCreatedAccount,
  peekCreatedAccount,
  subscribeCreatedAccount,
} from '@/features/accounts/created-account'
import { ACCOUNT_LIST_LIMIT, accountKeys } from '@/features/accounts/queries'
import { ShiftAssignmentPanel } from '@/features/accounts/shift-assignment-panel'
import { TemporaryPasswordBanner } from '@/features/accounts/temporary-password-banner'
import { AdminFrame } from '@/features/admin/admin-frame'
import { SCREENS } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// D11 · Tài khoản (FR-22, FR-23, UX-DR62), trong trang Quản trị. Bề mặt: Vận hành, máy tính
// · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: ai có vai trò gì, tài khoản nào đang
// chờ đổi mật khẩu hay đang bị khóa? Khối lớn nhất là bảng tài khoản (data-table), sắp theo
// tên đăng nhập như máy chủ trả; một nút chính "Tạo tài khoản".
//
// Dữ liệu từ GET /api/accounts?limit=200 qua client sinh (không phân trang, không lọc, không
// sắp). Tổng lớn hơn số dòng thì ghi "Đang hiện n/tổng tài khoản". Trạng thái: lần tải đầu là
// skeleton; tải lại (quay về bảng) giữ dòng cũ với `aria-busy`; lỗi là thông điệp kèm "Thử
// lại".
//
// Cột cuối mỗi hàng (story 1.8, UX-DR12, UX-DR34): nút thật "Sửa", "Khóa tài khoản" (đang khóa
// thì "Mở khóa tài khoản"), "Đặt lại mật khẩu"; tên đọc kèm tên đăng nhập. Điều độ/Quản trị
// cuối cùng còn hoạt động: nút khóa `aria-disabled` kèm lý do. Hàng của chính mình: "Đặt lại
// mật khẩu" `aria-disabled` kèm lý do (tự đặt lại thì bị đăng xuất ngay, mật khẩu tạm dễ mất).
// Bấm nút thì khối xác nhận mở ngay dưới hàng (account-action-panel.tsx), mỗi lúc một khối;
// bấm lại nút đang mở thì đóng. Đang chờ máy chủ thì mọi nút thao tác của mọi hàng (kể cả
// "Sửa") `aria-disabled`: khối không bị gỡ giữa lúc gửi. Thành công: hàng cập nhật tại chỗ theo
// tài khoản máy chủ trả (`setQueryData`), toast, khối đóng, focus về nút tương ứng của hàng;
// tự khóa chính mình thì máy chủ đã đăng xuất, về C2.
//
// Hàng Lái RTG có thêm nút "Gán RTG theo ca" (story 4.1 phần B, FR-23): mở khung gán, xem và bỏ gán
// RTG theo ca ngay dưới hàng (shift-assignment-panel.tsx), cùng luật một khung, Esc, focus và khóa
// khi đang gửi như các khối trên. Khung giữ mở sau khi gán hay bỏ gán (không toast: thông báo nằm
// trong khung); "Đóng" hoặc Esc đóng khung, focus về nút.
//
// Dải mật khẩu tạm (không vào cache của react-query) đứng trên cùng: vừa tạo tài khoản (story
// 1.7), hoặc vừa đặt lại mật khẩu. Cả hai đi qua bộ nhớ chung created-account.ts (hạn 30 giây,
// xóa khi đăng xuất), nên rời bảng trước khi máy chủ trả lời rồi quay lại trong hạn vẫn thấy.
// Bảng nhận xong thì giữ trong state của màn. Mỗi tài khoản một dải, dải mới nhất ở trên; đặt
// lại lần nữa thì dải cũ của tài khoản đó được thay.

/** Dải mật khẩu tạm đang hiện. */
interface PasswordNotice {
  id: number
  username: string
  /** null: phản hồi gửi lại của lần đặt lại trước (không xem lại được). */
  temporaryPassword: string | null
  kind: 'created' | 'reset'
}

/** Thêm dải mới lên đầu, thay dải cũ của cùng tài khoản (mật khẩu cũ đã hết hiệu lực). */
function withNotice(notices: readonly PasswordNotice[], notice: PasswordNotice): PasswordNotice[] {
  return [notice, ...notices.filter((item) => item.username !== notice.username)]
}

export function AccountsScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Mật khẩu tạm (tạo, đặt lại) chuyển vào state của màn: có sẵn lúc màn mở, hoặc được chuyển
  // giao khi màn đang mở. Nhận xong thì xóa bộ nhớ chung, nên rời màn rồi quay lại hay tải lại
  // trang là mất.
  const [notices, setNotices] = useState<PasswordNotice[]>(() => {
    const handed = peekCreatedAccount(me.username)
    return handed
      ? [{ id: 0, username: handed.username, temporaryPassword: handed.temporaryPassword, kind: handed.kind }]
      : []
  })
  const nextNoticeId = useRef(1)

  useEffect(() => {
    clearCreatedAccount()
    return subscribeCreatedAccount(() => {
      const handed = peekCreatedAccount(me.username)
      if (!handed) return
      const id = nextNoticeId.current++
      setNotices((current) =>
        withNotice(current, { id, username: handed.username, temporaryPassword: handed.temporaryPassword, kind: handed.kind }),
      )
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
      {notices.map((notice) => (
        <TemporaryPasswordBanner
          key={notice.id}
          username={notice.username}
          temporaryPassword={notice.temporaryPassword}
          kind={notice.kind}
          onClose={() => {
            setNotices((current) => current.filter((item) => item.id !== notice.id))
            // Nút vừa bấm biến mất: focus sang phần tử kế tiếp theo thứ tự đọc.
            createRef.current?.focus()
          }}
        />
      ))}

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

      {/* Lỗi tải chỉ thay bảng khi chưa có dữ liệu; nạp lại ngầm lỗi thì giữ bảng đang có. */}
      {accounts.isError && page === undefined ? (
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
        <AccountsTable
          ref={tableRef}
          me={me}
          accounts={page?.items ?? []}
          loading={firstLoad}
          busy={busy}
        />
      )}
    </AdminFrame>
  )
}

/** Khối đang mở dưới hàng: một thao tác xác nhận của tài khoản, hoặc khung "Gán RTG theo ca". */
type OpenKind = AccountActionKind | 'shift'

/** Nút mở khối trên hàng: khóa và mở khóa chung một nút (đổi chữ theo trạng thái). */
type OpenerSlot = 'lock' | 'reset' | 'shift'

function slotOf(kind: OpenKind): OpenerSlot {
  return kind === 'reset' || kind === 'shift' ? kind : 'lock'
}

const OPENER_SUFFIX = { lock: 'khoa', reset: 'dat-lai', shift: 'gan-ca' } as const satisfies Record<OpenerSlot, string>

function openerId(accountId: number, slot: OpenerSlot): string {
  return `tai-khoan-${accountId}-${OPENER_SUFFIX[slot]}`
}

function panelId(accountId: number): string {
  return `tai-khoan-${accountId}-xac-nhan`
}

/** Đưa focus về nút mở khối của hàng (sau khi đóng khối). */
function focusOpener(accountId: number, slot: OpenerSlot) {
  document.getElementById(openerId(accountId, slot))?.focus()
}

/** Tài khoản để lưu vào cache của bảng: chỉ các trường của AccountOut, không bao giờ kèm mật
 *  khẩu tạm của phản hồi đặt lại. */
function accountOutOf(result: AccountActionResult): AccountOut {
  return {
    id: result.id,
    username: result.username,
    name: result.name,
    role: result.role,
    company: result.company,
    status: result.status,
    last_login: result.last_login,
    is_last_active_admin: result.is_last_active_admin,
    version: result.version,
  }
}

const TOAST_KEYS = {
  lock: 'accounts.toast.locked',
  unlock: 'accounts.toast.unlocked',
  reset: 'accounts.toast.passwordReset',
} as const satisfies Record<AccountActionKind, string>

interface OpenAction {
  accountId: number
  kind: OpenKind
}

interface AccountsTableProps {
  me: Me
  accounts: readonly AccountOut[]
  loading: boolean
  busy: boolean
  ref?: Ref<HTMLDivElement>
}

function AccountsTable({ me, accounts, loading, busy, ref }: AccountsTableProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const toast = useToast()
  const navigate = useNavigate()
  const router = useRouter()
  // Khối đang mở (mỗi lúc một khối). Bản sao trong ref cho phản hồi về muộn: bảng đã gỡ (rời
  // màn) thì không đóng khối, không kéo focus đi.
  const [open, setOpenState] = useState<OpenAction | null>(null)
  const openRef = useRef<OpenAction | null>(null)
  // Khối đang chờ máy chủ: mọi nút thao tác của mọi hàng `aria-disabled`.
  const [actionPending, setActionPending] = useState(false)

  useEffect(
    () => () => {
      openRef.current = null
    },
    [],
  )

  function setOpen(next: OpenAction | null) {
    openRef.current = next
    setOpenState(next)
  }

  function toggle(account: AccountOut, kind: OpenKind) {
    const current = openRef.current
    // Bấm lại nút đang mở khối của chính nó: đóng (focus vẫn ở nút).
    if (current && current.accountId === account.id && slotOf(current.kind) === slotOf(kind)) {
      setOpen(null)
      return
    }
    setOpen({ accountId: account.id, kind })
  }

  function cancel(accountId: number, kind: OpenKind) {
    setOpen(null)
    focusOpener(accountId, slotOf(kind))
  }

  function done(accountId: number, kind: AccountActionKind, result: AccountActionResult) {
    const updated = accountOutOf(result)
    queryClient.setQueryData<AccountPageOut>(accountKeys.list, (current) =>
      current && { ...current, items: current.items.map((item) => (item.id === updated.id ? updated : item)) },
    )
    // Khóa, mở khóa một Điều độ/Quản trị đổi số quản trị còn hoạt động: nạp lại bảng ngầm để
    // cờ "quản trị cuối" của các hàng khác đúng theo máy chủ. Tự khóa mình thì phiên đã bị hủy,
    // không nạp lại.
    if (kind !== 'reset' && updated.role === 'DISPATCHER_ADMIN' && updated.username !== me.username) {
      void queryClient.invalidateQueries({ queryKey: accountKeys.list })
    }
    if (kind === 'reset' && 'replayed' in result) {
      // Qua bộ nhớ chung: bảng đang mở nhận ngay; đã rời bảng thì quay lại trong hạn vẫn thấy.
      handOverCreatedAccount({
        username: updated.username,
        temporaryPassword: result.replayed ? null : result.temporary_password,
        kind: 'reset',
        createdBy: me.username,
      })
    }
    toast(t(TOAST_KEYS[kind], { username: updated.username }))
    // Tự khóa chính mình: máy chủ đã hủy phiên, về C2 như khi gặp 401.
    if (kind === 'lock' && updated.username === me.username) {
      void navigate(loginTarget(router.state.location))
      return
    }
    const current = openRef.current
    if (current && current.accountId === accountId && current.kind === kind) {
      setOpen(null)
      focusOpener(accountId, slotOf(kind))
    }
  }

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
      // Chữ ngắn đã biết: chỉ xuống dòng ở khoảng trắng, không cắt giữa chữ.
      className: 'max-lg:min-w-32 [overflow-wrap:normal]',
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
      // Từ 1280px chip một dòng; hẹp hơn thì chip chỉ xuống dòng ở khoảng trắng.
      className: 'max-lg:min-w-40 xl:whitespace-nowrap',
      cell: (account) => <AccountStatusChip status={account.status} className="[overflow-wrap:normal]" />,
    },
    {
      id: 'last-login',
      header: t('accounts.columns.lastLogin'),
      // Giờ và ngày trên một dòng (~150px); 1024–1279px nhường chỗ cho cột thao tác: giờ và
      // ngày được xuống hai dòng.
      className: 'whitespace-nowrap lg:max-xl:whitespace-normal',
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
      // Từ 1280px cột rộng cố định: "Sửa" và nút khóa một dòng, "Đặt lại mật khẩu" (và "Gán RTG
      // theo ca" ở hàng Lái RTG) dòng dưới (đủ chỗ cho tên, doanh nghiệp, chip một dòng). Hẹp hơn
      // thì nút xếp theo chỗ còn lại; mỗi nút không ngắt chữ.
      className: 'max-lg:min-w-48 xl:w-72',
      cell: (account) => (
        <RowActions
          account={account}
          own={account.username === me.username}
          openKind={open && open.accountId === account.id ? open.kind : null}
          disabled={actionPending}
          onOpen={(kind) => toggle(account, kind)}
        />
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
      expandedRow={(account) =>
        open && open.accountId === account.id && open.kind === 'shift' ? (
          <ShiftAssignmentPanel
            key={open.kind}
            id={panelId(account.id)}
            account={account}
            onClose={() => cancel(account.id, 'shift')}
            onPendingChange={setActionPending}
          />
        ) : open && open.accountId === account.id && open.kind !== 'shift' ? (
          <AccountActionPanel
            // Đổi thao tác trên cùng hàng: dựng lại khối (lý do trống, focus lại từ đầu).
            key={open.kind}
            id={panelId(account.id)}
            account={account}
            kind={open.kind}
            onCancel={() => cancel(account.id, open.kind)}
            onDone={(kind, result) => done(account.id, kind, result)}
            onPendingChange={setActionPending}
          />
        ) : null
      }
    />
  )
}

interface RowActionsProps {
  account: AccountOut
  /** Hàng của chính người đang đăng nhập. */
  own: boolean
  /** Thao tác đang mở khối dưới hàng này. */
  openKind: OpenKind | null
  onOpen: (kind: OpenKind) => void
  /** Một thao tác đang chờ máy chủ: mọi nút `aria-disabled`. */
  disabled: boolean
}

/** Nút của hàng: "Sửa", "Khóa tài khoản"/"Mở khóa tài khoản", "Đặt lại mật khẩu", và "Gán RTG
 *  theo ca" ở hàng Lái RTG; nút đang chờ điều kiện thì `aria-disabled` kèm dòng lý do ngay dưới. */
function RowActions({ account, own, openKind, onOpen, disabled }: RowActionsProps) {
  const { t } = useTranslation()
  const { username } = account
  const lockKind: AccountActionKind = account.status === 'LOCKED' ? 'unlock' : 'lock'
  const lockBlocked = lockKind === 'lock' && account.is_last_active_admin
  const lockOpen = openKind !== null && slotOf(openKind) === 'lock'
  const resetOpen = openKind === 'reset'
  const shiftOpen = openKind === 'shift'
  const rtgOperator = account.role === 'RTG_OPERATOR'
  const lockNoteId = `${openerId(account.id, 'lock')}-ly-do`
  const resetNoteId = `${openerId(account.id, 'reset')}-ly-do`

  return (
    <div className="flex flex-col items-start gap-2">
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="secondary" size="row" aria-disabled={disabled || undefined}>
          <Link
            to="/quan-tri/tai-khoan/$id"
            params={{ id: String(account.id) }}
            aria-label={t('accounts.editLabel', { username })}
          >
            {t('accounts.edit')}
          </Link>
        </Button>
        <Button
          id={openerId(account.id, 'lock')}
          variant="secondary"
          size="row"
          aria-label={t(lockKind === 'lock' ? 'accounts.lockLabel' : 'accounts.unlockLabel', { username })}
          aria-expanded={lockOpen}
          aria-controls={lockOpen ? panelId(account.id) : undefined}
          aria-disabled={lockBlocked || disabled || undefined}
          aria-describedby={lockBlocked ? lockNoteId : undefined}
          onClick={() => onOpen(lockKind)}
        >
          {lockKind === 'lock' ? t('accounts.lock') : t('accounts.unlock')}
        </Button>
        <Button
          id={openerId(account.id, 'reset')}
          variant="secondary"
          size="row"
          aria-label={t('accounts.resetPasswordLabel', { username })}
          aria-expanded={resetOpen}
          aria-controls={resetOpen ? panelId(account.id) : undefined}
          aria-disabled={own || disabled || undefined}
          aria-describedby={own ? resetNoteId : undefined}
          onClick={() => onOpen('reset')}
        >
          {t('accounts.resetPassword')}
        </Button>
        {rtgOperator && (
          <Button
            id={openerId(account.id, 'shift')}
            variant="secondary"
            size="row"
            aria-label={t('accounts.shift.openLabel', { username })}
            aria-expanded={shiftOpen}
            aria-controls={shiftOpen ? panelId(account.id) : undefined}
            aria-disabled={disabled || undefined}
            onClick={() => onOpen('shift')}
          >
            {t('accounts.shift.open')}
          </Button>
        )}
      </div>
      {lockBlocked && (
        <p id={lockNoteId} className="body-sm max-w-60 text-pretty text-slate">
          {t('accounts.lastAdminLock')}
        </p>
      )}
      {own && (
        <p id={resetNoteId} className="body-sm max-w-60 text-pretty text-slate">
          {t('accounts.ownReset')}
        </p>
      )}
    </div>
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
