import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { KeyRound, OctagonX } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { issueApiKey, listApiKeys, type ApiKeyOut, type ExtScope } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { LoadError } from '@/components/ui/load-error'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { NewKeyBanner } from '@/features/api-keys/new-key-banner'
import { RevokeDialog } from '@/features/api-keys/revoke-dialog'
import {
  canIssue,
  isFinalRevokeError,
  issueAttempt,
  issueButtonState,
  issueCall,
  issueErrorScope,
  issueOutcome,
  issueSlots,
  lastUsedOf,
  recoverLostIssue,
  revokeParams,
  STATUS_CHIPS,
  SYSTEM_LABEL_KEYS,
  type IssueOutcome,
  type IssueSlot,
} from '@/features/api-keys/rules'
import { SCREENS } from '@/features/shell/screens'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import type { ApiError } from '@/lib/errors'
import { formatDateTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// D12 · API key (story 7.1 phần B, epic 7), mục cuối trang Quản trị. Bề mặt: Vận hành, máy tính · Núm
// 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: hệ thống nào của nhóm đang có key dùng được? Khối lớn
// nhất là bảng key (data-table, mới nhất trước như máy chủ trả); trên bảng là khu "Cấp key", mỗi hệ thống
// một nút.
//
// - Dữ liệu từ GET /api/api-keys (`list_api_keys`) qua client sinh. Cấp, thu hồi xong thì nạp lại danh
//   sách (invalidate); phản hồi cấp key không bao giờ ghi vào cache (nó mang chuỗi key).
// - Nút "Cấp key" của hệ thống đã có key đang hoạt động: `aria-disabled` (vẫn focus được), kèm dòng "Thu
//   hồi key hiện tại trước"; bấm không gọi API. Dải key vừa cấp chưa ẩn thì mọi nút "Cấp key" cũng khóa
//   (kèm dòng "Lưu key vừa cấp…"), để không thay mất key một lần chưa sao chép.
// - Cấp: bộ gửi hành động (src/lib/actions.ts, Idempotency-Key mới cho mỗi lần bấm). Lỗi (409 đã có key…)
//   hiện nguyên thông điệp máy chủ dưới khu cấp. Lỗi mạng hay 5xx: bấm lại "Cấp key" của cùng hệ thống là
//   gửi lại cùng key. Nếu danh sách nạp lại cho thấy máy chủ đã cấp xong (hệ thống đã có key) thì bỏ lỗi và
//   hiện cảnh báo "không hiện lại được" như phản hồi gửi lại (thu hồi rồi cấp lại).
// - Dải key mới (new-key-banner.tsx): chuỗi key chỉ nằm trong state của màn này; rời màn là mất. Thu hồi
//   đúng key đang hiện thì dải biến mất.
// - Thu hồi: hộp xác nhận một bước (revoke-dialog.tsx), nêu hệ thống bị ảnh hưởng. Lỗi đã là kết luận
//   (409, 404): đóng hộp, nạp lại, câu của máy chủ hiện cạnh bảng, focus về "Cấp key" của hệ thống đó.

/** id của nút "Cấp key" của hệ thống (trả focus sau khi thu hồi). */
function issueButtonId(scope: ExtScope): string {
  return `api-key-cap-${scope}`
}

/** id của nút "Thu hồi key" của hàng. */
function revokeButtonId(id: number): string {
  return `api-key-${id}-thu-hoi`
}

const apiKeysQueryKey = ['api-keys', 'list'] as const

export function ApiKeysScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const toast = useToast()
  // Key vừa cấp: chỉ trong state (không cache, không URL, không storage).
  const [outcome, setOutcome] = useState<IssueOutcome | null>(null)
  const [revoking, setRevoking] = useState<ApiKeyOut | null>(null)
  // Hệ thống của lần cấp gần nhất (câu lỗi nêu hệ thống).
  const [issuingScope, setIssuingScope] = useState<ExtScope | null>(null)
  // Câu của máy chủ khi thu hồi lỗi đã là kết luận (409, 404), hiện cạnh bảng sau khi hộp đóng.
  const [revokeError, setRevokeError] = useState<string | null>(null)

  const keys = useQuery({
    queryKey: apiKeysQueryKey,
    queryFn: () => unwrap(listApiKeys()),
    retry: false,
    refetchOnWindowFocus: false,
  })

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: apiKeysQueryKey })
  }

  function handleError(error: ApiError) {
    // Phiên đã hết hoặc bị hủy: đăng nhập lại.
    if (error.status === 401) {
      void navigate(loginTarget(router.state.location))
      return
    }
    // 409: máy chủ đã khác; mạng, 5xx: có thể đã làm xong mà mất phản hồi.
    if (error.status === 409 || isRetryable(error)) refresh()
  }

  const issue = useAction(issueCall(issueApiKey), {
    onSuccess: (result) => {
      setOutcome(issueOutcome(result))
      setRevokeError(null)
      refresh()
    },
    onError: (error, vars) => {
      handleError(error)
      if (!isRetryable(error)) return
      // Có thể máy chủ đã cấp xong mà mất phản hồi: nạp lại xong mà hệ thống đã có key thì nút đã khóa,
      // không gửi lại được nữa; bỏ lỗi và hiện cảnh báo thu hồi rồi cấp lại.
      void queryClient.refetchQueries({ queryKey: apiKeysQueryKey }).then(() => {
        const recovered = recoverLostIssue(true, vars.scope, queryClient.getQueryData<ApiKeyOut[]>(apiKeysQueryKey) ?? [])
        if (!recovered) return
        issue.reset()
        setOutcome(recovered)
      })
    },
  })

  function startIssue(slot: IssueSlot) {
    if (!canIssue(slot, issue.pending, outcome)) return
    setIssuingScope(slot.scope)
    // Lỗi mạng, 5xx của cùng hệ thống: gửi lại cùng key (lần trước có thể đã cấp xong).
    if (issueAttempt(issue.retryable, issuingScope, slot.scope) === 'retry') issue.retry()
    else issue.run({ scope: slot.scope })
  }

  const firstLoad = keys.isPending
  const busy = keys.isSuccess && keys.isFetching
  const rows = keys.data ?? []
  const slots = issueSlots(rows)
  const issueError = issue.error && issue.error.status !== 401 ? issue.error : null
  const errorScope = issueErrorScope(issuingScope)

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/api-key'].titleKey)}>
      {outcome && (
        <NewKeyBanner
          key={`${outcome.scope}-${outcome.prefix}`}
          outcome={outcome}
          onClose={() => {
            const scope = outcome.scope
            setOutcome(null)
            // Nút vừa bấm biến mất: focus về nút "Cấp key" của hệ thống đó.
            document.getElementById(issueButtonId(scope))?.focus()
          }}
        />
      )}

      <section aria-labelledby="api-key-cap" className="flex flex-col gap-3 rounded-xl bg-panel p-4 sm:p-6">
        <div className="flex flex-col gap-1">
          <h2 id="api-key-cap" className="title">
            {t('apiKeys.issueHeading')}
          </h2>
          <p className="body-sm max-w-prose text-pretty text-slate">{t('apiKeys.issueIntro')}</p>
        </div>
        <ul className="flex flex-wrap gap-x-6 gap-y-3">
          {slots.map((slot) => {
            const system = t(SYSTEM_LABEL_KEYS[slot.scope])
            const noteId = `${issueButtonId(slot.scope)}-ly-do`
            const pendingHere = issue.pending && issuingScope === slot.scope
            const state = issueButtonState(slot, outcome)
            return (
              <li key={slot.scope} className="flex flex-col items-start gap-1">
                <span className="label text-slate">{system}</span>
                <Button
                  id={issueButtonId(slot.scope)}
                  variant="secondary"
                  className="min-w-36"
                  aria-label={t('apiKeys.issueLabel', { system })}
                  aria-disabled={state.blocked || (issue.pending && !pendingHere) || undefined}
                  aria-describedby={state.noteKey ? noteId : undefined}
                  pending={pendingHere}
                  onClick={() => startIssue(slot)}
                >
                  <KeyRound aria-hidden="true" />
                  {pendingHere ? t('apiKeys.issuing') : t('apiKeys.issue')}
                </Button>
                {state.noteKey && (
                  <p id={noteId} className="body-sm max-w-60 text-pretty text-slate">
                    {t(state.noteKey)}
                  </p>
                )}
              </li>
            )
          })}
        </ul>
        {issueError && (
          <div role="alert" className="flex flex-col items-start gap-2">
            <p className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">
                {errorScope && t('apiKeys.issueError', { system: t(SYSTEM_LABEL_KEYS[errorScope]) })}{' '}
                {issueError.message}
              </span>
            </p>
          </div>
        )}
      </section>

      <p role="status" className="label text-muted-foreground">
        {firstLoad ? t('apiKeys.loading') : busy ? t('apiKeys.refreshing') : ''}
      </p>

      {revokeError && (
        <div role="alert" data-slot="api-key-revoke-error">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">
              {t('apiKeys.revokeFailed')} {revokeError}
            </span>
          </p>
        </div>
      )}

      {keys.isError && keys.data === undefined ? (
        <LoadError
          message={t('apiKeys.error')}
          error={keys.error}
          retrying={keys.isFetching}
          onRetry={() => void keys.refetch()}
        />
      ) : keys.data && keys.data.length === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {t('apiKeys.empty')}
        </p>
      ) : (
        <ApiKeysTable
          rows={rows}
          loading={firstLoad}
          busy={busy}
          onRevoke={(key) => {
            setRevokeError(null)
            setRevoking(key)
          }}
        />
      )}

      {revoking && (
        <RevokeDialog
          key={revoking.id}
          apiKey={revoking}
          onCancel={() => {
            const id = revoking.id
            setRevoking(null)
            document.getElementById(revokeButtonId(id))?.focus()
          }}
          onDone={(result) => {
            setRevoking(null)
            // Key vừa thu hồi đang hiện trong dải: dải không còn đúng, bỏ đi.
            if (outcome?.prefix === result.prefix) setOutcome(null)
            // Lỗi cấp cũ (vd. 409 đã có key) không còn đúng sau khi thu hồi.
            issue.reset()
            toast(t('apiKeys.toast.revoked', revokeParams(result, (key) => t(key))))
            refresh()
            // Hàng đã thu hồi không còn nút "Thu hồi key": focus sang nút "Cấp key" của hệ thống đó.
            requestAnimationFrame(() => document.getElementById(issueButtonId(result.scope))?.focus())
          }}
          onError={(error) => {
            handleError(error)
            if (!isFinalRevokeError(error.status)) return
            // 409 đã thu hồi, 404: bấm lại cũng lỗi. Đóng hộp, giữ câu máy chủ cạnh bảng.
            const scope = revoking.scope
            setRevoking(null)
            setRevokeError(error.message)
            if (error.status === 404) refresh()
            requestAnimationFrame(() => document.getElementById(issueButtonId(scope))?.focus())
          }}
        />
      )}
    </AdminFrame>
  )
}

interface ApiKeysTableProps {
  rows: readonly ApiKeyOut[]
  loading: boolean
  busy: boolean
  onRevoke: (key: ApiKeyOut) => void
}

function ApiKeysTable({ rows, loading, busy, onRevoke }: ApiKeysTableProps) {
  const { t } = useTranslation()

  const columns: DataTableColumn<ApiKeyOut>[] = [
    {
      id: 'system',
      header: t('apiKeys.columns.system'),
      className: 'max-lg:min-w-36 font-medium',
      cell: (key) => t(SYSTEM_LABEL_KEYS[key.scope]),
    },
    {
      id: 'scope',
      header: t('apiKeys.columns.scope'),
      cell: (key) => <span className="mono-id">{key.scope}</span>,
    },
    {
      id: 'prefix',
      header: t('apiKeys.columns.prefix'),
      className: 'whitespace-nowrap',
      cell: (key) => <span className="mono-id">{t('apiKeys.prefix', { prefix: key.prefix })}</span>,
    },
    {
      id: 'issued',
      header: t('apiKeys.columns.issued'),
      className: 'max-lg:min-w-40',
      cell: (key) => (
        <div className="flex flex-col items-start">
          <time dateTime={key.created_at} className="tabular-nums">
            {formatDateTime(key.created_at)}
          </time>
          <span className="body-sm text-slate">{t('apiKeys.issuedBy', { username: key.created_by.username })}</span>
        </div>
      ),
    },
    {
      id: 'last-used',
      header: t('apiKeys.columns.lastUsed'),
      className: 'whitespace-nowrap',
      cell: (key) => {
        const used = lastUsedOf(key)
        return used.kind === 'never' ? (
          <span className="text-muted-foreground">{t('apiKeys.neverUsed')}</span>
        ) : (
          <time dateTime={used.at} className="tabular-nums">
            {formatDateTime(used.at)}
          </time>
        )
      },
    },
    {
      id: 'status',
      header: t('apiKeys.columns.status'),
      className: 'max-lg:min-w-40',
      cell: (key) => {
        const chip = STATUS_CHIPS[key.status]
        return (
          <div className="flex flex-col items-start gap-1">
            <Chip variant={chip.variant} className="[overflow-wrap:normal]">
              {t(chip.labelKey)}
            </Chip>
            {key.revoked_at && (
              <span className="body-sm text-slate tabular-nums">
                {t('apiKeys.revokedAt', { at: formatDateTime(key.revoked_at) })}
              </span>
            )}
          </div>
        )
      },
    },
    {
      id: 'actions',
      header: <span className="sr-only">{t('apiKeys.columns.actions')}</span>,
      cell: (key) =>
        key.status === 'ACTIVE' ? (
          <Button
            id={revokeButtonId(key.id)}
            variant="secondary"
            size="row"
            aria-label={t('apiKeys.revokeLabel', revokeParams(key, (labelKey) => t(labelKey)))}
            onClick={() => onRevoke(key)}
          >
            {t('apiKeys.revoke')}
          </Button>
        ) : null,
    },
  ]

  return (
    <DataTable
      label={t('apiKeys.tableLabel')}
      columns={columns}
      rows={rows}
      rowKey={(key) => key.id}
      loading={loading}
      busy={busy}
      minWidthClassName="min-w-200"
    />
  )
}
