import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { ArrowLeft, ArrowRight, Check, Download, FileCheck, OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  commitImport,
  startImport,
  type ImportKindListOut,
  type ImportKindOut,
  type ImportOut,
  type ImportSummaryOut,
} from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Freshness } from '@/components/ui/freshness'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { FileField } from '@/features/imports/file-field'
import { PreviewTable } from '@/features/imports/preview-table'
import { ProgressBar } from '@/features/imports/progress-bar'
import { downloadErrors, downloadTemplate, importKindsQuery, useImportRun } from '@/features/imports/queries'
import {
  ACCEPT_ATTRIBUTE,
  DISCHARGE_LIST_KIND,
  errorRows,
  fileProblem,
  isActivePhase,
  LOAD_LIST_KIND,
  megabytes,
  previewPage,
  type ImportPhase,
} from '@/features/imports/rules'
import { PREVIEW_PAGE_SIZE, type ImportSearch } from '@/features/imports/search'
import { containerKeys } from '@/features/containers/queries'
import { SCREENS } from '@/features/shell/screens'
import { vesselVisitKeys } from '@/features/vessel-visits/queries'
import { queueKeys } from '@/features/work-orders/queue'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { yardOverviewKeys } from '@/features/yard-overview/queries'
import { useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'
import { formatDecimal, formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// D8 · Import (FR-25, UX-DR59, UX-DR33), trang Quản trị ngay sau "Tàu/chuyến". Bề mặt: Vận hành,
// máy tính · Núm 2/2/8 · Theme: theo nút Sáng/Tối. Câu hỏi chính: dòng nào lỗi, nhập được bao
// nhiêu? Tổng và nút "Nhập N dòng hợp lệ" đứng trên bảng; bảng xem trước là khối lớn nhất.
//
// URL (search.ts): `?loai=<kind>&lan=<id>&loc=loi&trang=<n>`. Không có `lan`: bước chọn (loại,
// file mẫu, file, "Kiểm file"). Có `lan`: lần import đó, đọc GET /api/imports/{id}; tải lại trang
// hay Back mở lại đúng lần import, bộ lọc và trang.
//
// - Bước chọn: loại từ GET /api/imports/kinds (một loại thì chọn sẵn); kiểm đuôi và dung lượng ở
//   máy (giới hạn từ GET /api/meta) trước khi gửi POST /api/imports; 422 của máy chủ hiện câu và
//   từng lý do ở `banner-blocked`, kèm "Tải file mẫu" khi file sai mẫu.
// - Đang kiểm, đang nhập: poll qua `usePolledQuery` (queries.ts), chỉ ở hai pha này; dòng độ mới.
// - Xem trước (VALIDATED): tổng, bảng từng dòng (lọc "Tất cả / Chỉ dòng lỗi", 100 dòng một trang ở
//   máy khách), "Nhập N dòng hợp lệ" (POST commit qua bộ gửi hành động, Idempotency-Key), "Tải
//   danh sách lỗi", "Chọn file khác".
// - Xong (COMMITTED): `banner-success`, các dòng bị bỏ kèm lý do, link sang màn đích của loại (D4 cho
//   tàu/chuyến và danh sách dỡ/xếp, D7 cho container và cờ hải quan, D1 cho tồn bãi; `KIND_TARGETS`; ở G6 là G5 "Tra cứu
//   container"), toast; dữ liệu của các màn đích đọc lại.
// - Lỗi (FAILED): lỗi ở pha kiểm thì chọn file khác; lỗi ở pha nhập thì "Thử lại" (bảng vẫn hiện).
//
// Thân màn (`ImportFlow`) dùng chung với G6 · Import cờ hải quan của GATE (story 3.5 phần B,
// src/features/imports/customs-import-screen.tsx): màn bọc khung của nó (D8: AdminFrame; G6: AppShell)
// và truyền đường dẫn (`basePath`, mọi link và search params của luồng đi theo nó) cùng loại cố định
// (`fixedKind`: không có ô chọn loại, chỉ dòng "Loại dữ liệu: …" kèm "Tải file mẫu"; không có `loai`
// trên URL). Loại nào dùng được vẫn do máy chủ quyết (GET /api/imports/kinds, 403/404 theo vai trò).

/** Đường dẫn của màn import: D8 (Quản trị, mọi loại) hoặc G6 (GATE, cờ hải quan). */
export type ImportPath = '/quan-tri/import' | '/import-co-hai-quan'

/** Loại cố định của màn (G6): không có ô chọn loại. */
export interface FixedKind {
  /** Mã loại, vd. CUSTOMS_STATUS. */
  kind: string
  /** Tên loại cho dòng "Loại dữ liệu: …". */
  label: string
  /** Tên trong câu sai mẫu kiểm ở máy ("File không đúng mẫu {tên}. Tải file mẫu."), cùng câu với máy chủ. */
  templateName: string
}

/** Màn đang dùng thân màn import. */
interface ImportScope {
  basePath: ImportPath
  fixedKind?: FixedKind
}

export function ImportScreen({ me, search }: { me: Me; search: ImportSearch }) {
  const { t } = useTranslation()

  return (
    <AdminFrame me={me} heading={t(SCREENS['/quan-tri/import'].titleKey)}>
      <ImportFlow basePath="/quan-tri/import" search={search} />
    </AdminFrame>
  )
}

interface ImportFlowProps extends ImportScope {
  search: ImportSearch
}

/** Thân màn import (bước chọn, hoặc một lần import theo `lan`), không kèm khung. */
export function ImportFlow({ basePath, fixedKind, search }: ImportFlowProps) {
  const kinds = useQuery(importKindsQuery)
  const scope: ImportScope = { basePath, fixedKind }

  return search.lan === undefined ? (
    <ChooseStep scope={scope} search={search} kinds={kinds} />
  ) : (
    <ImportRun key={search.lan} scope={scope} id={search.lan} search={search} kinds={kinds.data?.items} />
  )
}

/** Đổi search params của màn import (`basePath`). G6 không có `loai` trên URL. */
function useImportNavigate(basePath: ImportPath) {
  const navigate = useNavigate()
  return (search: ImportSearch, options: { replace?: boolean } = {}) => {
    if (basePath === '/import-co-hai-quan') {
      const { lan, loc, trang } = search
      void navigate({ to: basePath, search: { lan, loc, trang }, ...options })
    } else {
      void navigate({ to: basePath, search, ...options })
    }
  }
}

/** Tải file (mẫu, danh sách lỗi): chặn bấm lặp, lỗi thì toast lỗi. */
function useDownload() {
  const { t } = useTranslation()
  const toast = useToast()
  const [pending, setPending] = useState(false)
  const busy = useRef(false)

  function run(download: () => Promise<void>) {
    if (busy.current) return
    busy.current = true
    setPending(true)
    download()
      .catch((error: unknown) => toast(t('imports.downloadError', { message: toApiError(error).message }), { tone: 'error' }))
      .finally(() => {
        busy.current = false
        setPending(false)
      })
  }

  return { pending, run }
}

/** Phiên hết (401) khi gửi: về trang đăng nhập như các màn khác. */
function useLoginRedirect() {
  const navigate = useNavigate()
  const router = useRouter()
  return () => void navigate(loginTarget(router.state.location))
}

const TEXT_LINK = cn(
  'body-sm inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-sm px-1 font-medium text-ink',
  'underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
  'aria-busy:cursor-progress',
)

// ---------------------------------------------------------------------------------------------
// Bước chọn
// ---------------------------------------------------------------------------------------------

interface ChooseStepProps {
  scope: ImportScope
  search: ImportSearch
  kinds: UseQueryResult<ImportKindListOut>
}

function ChooseStep({ scope, search, kinds }: ChooseStepProps) {
  const { t } = useTranslation()
  const go = useImportNavigate(scope.basePath)
  const fixedKind = scope.fixedKind
  const toLogin = useLoginRedirect()
  const meta = useQuery({ ...metaQuery, retry: true })
  const template = useDownload()
  const selectRef = useRef<HTMLSelectElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  const kindId = useId()

  const [file, setFile] = useState<File | null>(null)
  const [fileErrors, setFileErrors] = useState<string[]>([])
  const [kindRequired, setKindRequired] = useState(false)

  const items = kinds.data?.items
  // Màn có loại cố định (G6): bỏ `loai` của URL, không có ô chọn.
  const urlKind = fixedKind ? undefined : search.loai
  const known = items?.find((item) => item.kind === urlKind)
  // Loại trên URL không có trong danh sách: báo lỗi, ô chọn về trống để chọn lại.
  const unknownKind = urlKind !== undefined && items !== undefined && known === undefined
  const selected = known ?? (urlKind === undefined && items?.length === 1 ? items[0] : undefined)
  // Mã loại đem gửi và tải mẫu: loại cố định (không đợi danh sách loại), hoặc loại đang chọn.
  const kindCode = fixedKind?.kind ?? selected?.kind
  const templateName = fixedKind ? fixedKind.templateName : selected?.label
  const maxBytes = meta.data?.import_max_bytes
  const maxRows = meta.data?.import_max_rows

  const upload = useMutation({
    mutationFn: (vars: { kind: string; file: File }) => unwrap(startImport({ body: vars })),
    onSuccess: (result, vars) => go({ loai: vars.kind, lan: result.id }),
    onError: (error) => {
      if (toApiError(error).status === 401) toLogin()
    },
  })
  const uploadError = upload.error ? toApiError(upload.error) : null

  // Lỗi của máy chủ hiện ra: đưa focus tới dải lỗi (nút "Kiểm file" vẫn còn, nhưng người dùng
  // bàn phím cần nghe lý do).
  useEffect(() => {
    if (uploadError) errorRef.current?.focus()
  }, [uploadError])

  /** `name`: tên loại trong câu sai mẫu; chưa có loại thì câu chung. */
  function checkFile(next: File | null, name: string | undefined): string[] {
    if (!next) return [t('imports.fileRequired')]
    const problem = fileProblem(next, maxBytes ?? Number.POSITIVE_INFINITY)
    if (problem === 'extension') {
      return [
        name ? t('imports.wrongTemplate', { label: name }) : t('imports.wrongTemplateGeneric'),
        t('imports.wrongExtension'),
      ]
    }
    if (problem === 'size' && maxBytes !== undefined) {
      return [t('imports.tooLarge', { mb: formatDecimal(megabytes(maxBytes)) })]
    }
    return []
  }

  function changeFile(next: File | null) {
    setFile(next)
    upload.reset()
    setFileErrors(next ? checkFile(next, templateName) : [])
  }

  function changeKind(value: string) {
    setKindRequired(false)
    upload.reset()
    const kind = items?.find((item) => item.kind === value)
    if (file) setFileErrors(checkFile(file, kind?.label))
    go({ loai: value || undefined }, { replace: true })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (upload.isPending) return
    if (!kindCode) {
      setKindRequired(true)
      selectRef.current?.focus()
      return
    }
    const errors = checkFile(file, templateName)
    setFileErrors(errors)
    if (errors.length > 0 || !file) {
      fileRef.current?.focus()
      return
    }
    upload.mutate({ kind: kindCode, file })
  }

  const templateButton = (className?: string) =>
    kindCode !== undefined && (
      <button
        type="button"
        aria-busy={template.pending || undefined}
        onClick={() => template.run(() => downloadTemplate(kindCode))}
        className={cn(TEXT_LINK, className)}
      >
        <Download aria-hidden="true" className="size-4 shrink-0" />
        {template.pending ? t('imports.templateLoading') : t('imports.template')}
      </button>
    )

  const kindError = unknownKind
    ? t('imports.kindUnknown')
    : kindRequired && !selected
      ? t('imports.kindRequired')
      : undefined
  const serverLines = uploadError ? Object.values(uploadError.fields).flat() : []

  return (
    <>
      <form noValidate onSubmit={submit} className="flex max-w-3xl flex-col gap-5 rounded-xl bg-panel p-4 sm:p-6">
        {fixedKind ? (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2" data-slot="fixed-kind">
            <p className="body font-medium">{t('imports.runKind', { label: fixedKind.label })}</p>
            {templateButton()}
          </div>
        ) : (
          <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
            <SelectField
              ref={selectRef}
              id={kindId}
              label={t('imports.kind')}
              value={selected?.kind ?? ''}
              error={kindError}
              aria-disabled={items === undefined || undefined}
              hint={kinds.isPending ? t('imports.kindsLoading') : undefined}
              onChange={(event) => changeKind(event.target.value)}
              className="w-80 max-w-full"
            >
              {!selected && (
                <option value="" disabled>
                  {t('imports.kindPlaceholder')}
                </option>
              )}
              {items?.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </SelectField>
            {templateButton('mb-1')}
          </div>
        )}

        {kinds.isError && (
          <div role="alert" className="flex flex-wrap items-center gap-3">
            <p className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>
                {t('imports.kindsError')} {toApiError(kinds.error).message}
              </span>
            </p>
            <Button variant="secondary" size="row" pending={kinds.isFetching} onClick={() => void kinds.refetch()}>
              {kinds.isFetching ? t('imports.retrying') : t('imports.retry')}
            </Button>
          </div>
        )}

        <FileField
          ref={fileRef}
          label={t('imports.file')}
          accept={ACCEPT_ATTRIBUTE}
          file={file}
          onFileChange={changeFile}
          errors={fileErrors}
          hint={
            maxBytes !== undefined && maxRows !== undefined
              ? t('imports.fileHint', { mb: formatDecimal(megabytes(maxBytes)), rows: formatInteger(maxRows) })
              : undefined
          }
        />

        <div>
          <Button type="submit" pending={upload.isPending}>
            <FileCheck aria-hidden="true" />
            {upload.isPending ? t('imports.submitting') : t('imports.submit')}
          </Button>
        </div>
      </form>

      {uploadError && (
        <Banner
          ref={errorRef}
          tabIndex={-1}
          variant="blocked"
          className="max-w-3xl outline-none"
          title={uploadError.message}
          actions={
            uploadError.code === ErrorCode.IMPORT_TEMPLATE_MISMATCH && kindCode !== undefined ? (
              <BannerButton
                aria-busy={template.pending || undefined}
                onClick={() => template.run(() => downloadTemplate(kindCode))}
              >
                <Download aria-hidden="true" />
                {template.pending ? t('imports.templateLoading') : t('imports.template')}
              </BannerButton>
            ) : undefined
          }
        >
          {serverLines.length > 0 && (
            <ul className="flex flex-col gap-0.5">
              {serverLines.map((line, index) => (
                <li key={`${index}-${line}`}>{line}</li>
              ))}
            </ul>
          )}
        </Banner>
      )}
    </>
  )
}

// ---------------------------------------------------------------------------------------------
// Một lần import
// ---------------------------------------------------------------------------------------------

interface ImportRunProps {
  scope: ImportScope
  id: number
  search: ImportSearch
  kinds: readonly ImportKindOut[] | undefined
}

/** Màn đích của "Xem …" sau khi nhập xong, và các khóa query đọc lại khi nhập xong (khớp theo tiền tố), theo loại import. */
type KindTarget =
  | { to: '/quan-tri/tau-chuyen'; labelKey: 'imports.viewVesselVisits'; refresh: readonly (readonly unknown[])[] }
  | { to: '/container'; labelKey: 'imports.viewContainers'; refresh: readonly (readonly unknown[])[] }
  | { to: '/bai'; labelKey: 'imports.viewYard'; refresh: readonly (readonly unknown[])[] }
  | { to: '/tra-cuu-container'; labelKey: 'imports.viewLookup'; refresh: readonly (readonly unknown[])[] }

/** Đích chung của danh sách dỡ và danh sách xếp. Danh sách xếp đánh dấu container trong bãi sắp
 *  rời (`mark_leaving`), nên D1, D2 cũng đọc lại. */
const VESSEL_LIST_TARGET: KindTarget = {
  to: '/quan-tri/tau-chuyen',
  labelKey: 'imports.viewVesselVisits',
  refresh: [
    vesselVisitKeys.all,
    queueKeys.all,
    containerKeys.all,
    yardOverviewKeys.all,
    yardBlockKeys.allBlocks,
    yardBlockKeys.allBays,
  ],
}

/** Đích theo loại ở D8 (Điều độ/Quản trị). */
const KIND_TARGETS: Partial<Record<string, KindTarget>> = {
  VESSEL_VISITS: { to: '/quan-tri/tau-chuyen', labelKey: 'imports.viewVesselVisits', refresh: [vesselVisitKeys.all] },
  CONTAINERS: { to: '/container', labelKey: 'imports.viewContainers', refresh: [containerKeys.all] },
  // Tồn bãi ban đầu: D1, D2 (dải bay và mặt cắt) và D7 cùng đổi.
  YARD_INVENTORY: {
    to: '/bai',
    labelKey: 'imports.viewYard',
    refresh: [yardOverviewKeys.all, yardBlockKeys.allBlocks, yardBlockKeys.allBays, containerKeys.all],
  },
  // Cờ hải quan (story 3.5): cờ và lý do "Bị giữ" ở D7 (danh sách, trang một số) đọc lại.
  CUSTOMS_STATUS: { to: '/container', labelKey: 'imports.viewContainers', refresh: [containerKeys.all] },
  // Danh sách dỡ/xếp (story 6.1): số lệnh ở D4 đổi, hàng đợi có lệnh mới, container có lượt mới (D7).
  [DISCHARGE_LIST_KIND]: VESSEL_LIST_TARGET,
  [LOAD_LIST_KIND]: VESSEL_LIST_TARGET,
}

/** Đích theo loại ở G6 (GATE): tra cứu một số ở G5, cờ mới hiện ngay (G5 đọc dưới `containerKeys.all`). */
const FIXED_KIND_TARGETS: Partial<Record<string, KindTarget>> = {
  CUSTOMS_STATUS: { to: '/tra-cuu-container', labelKey: 'imports.viewLookup', refresh: [containerKeys.all] },
}

function targetFor(basePath: ImportPath, kind: string): KindTarget | undefined {
  return (basePath === '/import-co-hai-quan' ? FIXED_KIND_TARGETS : KIND_TARGETS)[kind]
}

function ImportRun({ scope, id, search, kinds }: ImportRunProps) {
  const { t } = useTranslation()
  const go = useImportNavigate(scope.basePath)
  const queryClient = useQueryClient()
  const toast = useToast()
  const toLogin = useLoginRedirect()
  const run = useImportRun(id)
  const data = run.data
  const headingRef = useRef<HTMLHeadingElement>(null)
  const headingId = useId()

  // Pha của lần import lúc gửi commit thành công (202). Nút Nhập, "Thử lại" vẫn khóa cho tới khi
  // lần đọc lại đem về pha khác (thường là COMMITTING): giữa hai lúc đó `useAction` đã về rảnh mà
  // dữ liệu còn VALIDATED/FAILED với `can_commit`, bấm lần nữa sẽ là key mới và nhận 409.
  const [sentFrom, setSentFrom] = useState<ImportPhase | null>(null)
  if (sentFrom !== null && data !== undefined && data.phase !== sentFrom) setSentFrom(null)
  const commit = useAction<number, ImportSummaryOut>(
    (importId, options) => commitImport({ path: { import_id: importId }, ...options }),
    {
      onSuccess: () => {
        if (data) setSentFrom(data.phase)
        run.refresh()
      },
      onError: (error) => {
        if (error.status === 401) {
          toLogin()
          return
        }
        // Lần import đã đổi pha (vd. người khác vừa nhập, hay kiểm lại thấy 0 dòng hợp lệ): hiện
        // câu của máy chủ và đọc lại lần import.
        if (error.code === ErrorCode.IMPORT_NOT_READY || error.code === ErrorCode.IMPORT_NO_VALID_ROWS) run.refresh()
      },
    },
  )

  // Nhập xong trong lúc đang mở màn (không phải mở lại một lần đã xong): toast, và dữ liệu của màn đích
  // (D4, D7) đọc lại.
  const seenPhase = useRef<ImportPhase | undefined>(undefined)
  const phase = data?.phase
  useEffect(() => {
    const previous = seenPhase.current
    seenPhase.current = phase
    if (phase !== 'COMMITTED' || previous === undefined || previous === 'COMMITTED') return
    const target = data ? targetFor(scope.basePath, data.kind) : undefined
    for (const queryKey of target?.refresh ?? []) void queryClient.invalidateQueries({ queryKey })
    if (data?.commit) toast(t('imports.toast', { n: formatInteger(committedCount(data.commit)), file: data.file_name }))
  }, [phase, data, queryClient, t, toast, scope.basePath])

  // Nút vừa bấm biến mất khi pha đổi (Kiểm file, Nhập, Thử lại): focus về tiêu đề của lần import
  // thay vì rơi về <body>.
  useEffect(() => {
    const active = document.activeElement
    if (!active || active === document.body) headingRef.current?.focus()
  }, [phase])

  const chooseAnother = () => go({ loai: data?.kind ?? search.loai })
  const loadError = run.error ? toApiError(run.error) : null

  if (loadError) {
    const notFound = loadError.status === 404 || loadError.code === ErrorCode.NOT_FOUND || loadError.status === 422
    return (
      <Banner
        variant="blocked"
        className="max-w-3xl"
        title={notFound ? t('imports.notFound') : t('imports.loadError')}
        actions={
          notFound ? (
            <BannerButton onClick={chooseAnother}>{t('imports.chooseAnother')}</BannerButton>
          ) : (
            <BannerButton aria-busy={run.refreshing || undefined} onClick={run.refresh}>
              {run.refreshing ? t('imports.retrying') : t('imports.retry')}
            </BannerButton>
          )
        }
      >
        {notFound ? undefined : loadError.message}
      </Banner>
    )
  }

  if (!data) {
    return (
      <div aria-busy="true" className="flex flex-col gap-3">
        <p role="status" className="label text-muted-foreground">
          {t('imports.loading')}
        </p>
        <span aria-hidden="true" className="block h-6 w-72 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
        <span aria-hidden="true" className="block h-40 w-full rounded-xl bg-panel motion-safe:animate-pulse" />
      </div>
    )
  }

  const columns = kinds?.find((kind) => kind.kind === data.kind)?.columns ?? []
  const active = isActivePhase(data.phase)
  const validationFailed = data.phase === 'FAILED' && data.validation === null

  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0">
          <h2 ref={headingRef} id={headingId} tabIndex={-1} className="title break-words outline-none">
            {data.file_name}
          </h2>
          <p className="body-sm text-slate">{t('imports.runKind', { label: data.kind_label })}</p>
        </div>
        {active && (
          <Freshness updatedAt={run.updatedAt} stale={run.stale} refreshing={run.refreshing} onRefresh={run.refresh} />
        )}
      </div>

      {data.phase === 'VALIDATING' ? (
        <div className="rounded-xl bg-panel p-4 sm:p-6">
          <p role="status" className="body font-medium">
            {data.progress_total !== null
              ? t('imports.validating', { n: formatInteger(data.progress_total) })
              : t('imports.validatingUnknown')}
          </p>
        </div>
      ) : validationFailed ? (
        <Banner
          variant="blocked"
          className="max-w-3xl"
          actions={<BannerButton onClick={chooseAnother}>{t('imports.chooseAnother')}</BannerButton>}
        >
          {data.error?.message ?? t('imports.validateFailed')}
        </Banner>
      ) : data.phase === 'COMMITTED' ? (
        <CommittedView basePath={scope.basePath} data={data} columns={columns} onDownloadErrors={downloadErrors} />
      ) : (
        <PreviewView
          basePath={scope.basePath}
          data={data}
          search={search}
          columns={columns}
          commitError={commit.error}
          commitRetryable={commit.retryable}
          commitPending={commit.pending || sentFrom !== null}
          onCommit={() => {
            // Đã gửi xong, đang chờ lần đọc lại đem về pha mới: không gửi lần hai.
            if (sentFrom === null) commit.run(data.id)
          }}
          onRetrySend={commit.retry}
          onChooseAnother={chooseAnother}
        />
      )}
    </section>
  )
}

function committedCount(commit: NonNullable<ImportOut['commit']>): number {
  return commit.create + commit.update + commit.unchanged
}

// ---------------------------------------------------------------------------------------------
// Xem trước (VALIDATED, COMMITTING, lỗi ở pha nhập)
// ---------------------------------------------------------------------------------------------

interface PreviewViewProps {
  basePath: ImportPath
  data: ImportOut
  search: ImportSearch
  columns: ImportKindOut['columns']
  commitError: ApiError | null
  commitRetryable: boolean
  commitPending: boolean
  onCommit: () => void
  onRetrySend: () => void
  onChooseAnother: () => void
}

function PreviewView({
  basePath,
  data,
  search,
  columns,
  commitError,
  commitRetryable,
  commitPending,
  onCommit,
  onRetrySend,
  onChooseAnother,
}: PreviewViewProps) {
  const { t } = useTranslation()
  const go = useImportNavigate(basePath)
  const errorsDownload = useDownload()
  const noValidId = useId()
  const tableRef = useRef<HTMLDivElement>(null)
  const pageFocus = useRef(false)
  const validation = data.validation
  const committing = data.phase === 'COMMITTING'
  const commitFailed = data.phase === 'FAILED'
  const valid = validation?.valid ?? 0
  const invalid = validation?.errors ?? 0
  const onlyErrors = search.loc === 'loi'
  const view = previewPage(data.rows, onlyErrors, search.trang, PREVIEW_PAGE_SIZE)

  useEffect(() => {
    if (!pageFocus.current) return
    pageFocus.current = false
    const active = document.activeElement
    if (!active || active === document.body) tableRef.current?.focus()
  }, [view.page])

  function goToPage(page: number) {
    pageFocus.current = true
    go({ ...search, trang: page > 1 ? page : undefined })
  }

  function changeFilter(next: boolean) {
    if (next === onlyErrors) return
    go({ ...search, loc: next ? 'loi' : undefined, trang: undefined })
  }

  const downloadErrorsButton = invalid > 0 && (
    <Button
      variant="secondary"
      pending={errorsDownload.pending}
      onClick={() => errorsDownload.run(() => downloadErrors(data.id))}
    >
      <Download aria-hidden="true" />
      {errorsDownload.pending ? t('imports.downloadingErrors') : t('imports.downloadErrors')}
    </Button>
  )

  return (
    <>
      <div className="flex flex-col gap-1">
        <p className="title tabular-nums" data-slot="totals">
          {t('imports.totals', { valid: formatInteger(valid), errors: formatInteger(invalid) })}
        </p>
        {validation && (
          <p className="body-sm text-slate tabular-nums" data-slot="actions-total">
            {t('imports.actionTotals', {
              create: formatInteger(validation.create),
              update: formatInteger(validation.update),
              unchanged: formatInteger(validation.unchanged),
            })}
          </p>
        )}
      </div>

      {valid === 0 && (
        <Banner id={noValidId} variant="warning" className="max-w-3xl">
          {t('imports.noValidRows')}
        </Banner>
      )}

      {commitFailed && (
        <Banner
          variant="blocked"
          className="max-w-3xl"
          actions={
            data.can_commit ? (
              <BannerButton
                aria-busy={commitPending || undefined}
                aria-disabled={commitPending || undefined}
                onClick={onCommit}
              >
                {commitPending ? t('imports.retrying') : t('imports.retry')}
              </BannerButton>
            ) : undefined
          }
        >
          {data.error?.message ?? t('imports.commitFailed')}
        </Banner>
      )}

      {commitError && (
        <Banner
          variant="blocked"
          className="max-w-3xl"
          actions={
            commitRetryable ? (
              <BannerButton
                aria-busy={commitPending || undefined}
                aria-disabled={commitPending || undefined}
                onClick={onRetrySend}
              >
                {commitPending ? t('imports.retrying') : t('imports.retry')}
              </BannerButton>
            ) : undefined
          }
        >
          {commitError.message}
        </Banner>
      )}

      {committing ? (
        <div className="flex flex-col gap-3 rounded-xl bg-panel p-4 sm:p-6">
          <p role="status" className="body font-medium">
            {t('imports.committing', { n: formatInteger(valid) })}
          </p>
          <ProgressBar
            label={t('imports.progressLabel')}
            done={data.progress_done}
            total={data.progress_total}
            valueText={
              data.progress_total !== null
                ? t('imports.progressValue', {
                    done: formatInteger(data.progress_done),
                    total: formatInteger(data.progress_total),
                  })
                : t('imports.progressUnknown')
            }
            className="max-w-xl"
          />
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          {!commitFailed && (
            <Button
              pending={commitPending}
              aria-disabled={!data.can_commit || undefined}
              aria-describedby={valid === 0 ? noValidId : undefined}
              onClick={onCommit}
            >
              {commitPending ? t('imports.commitPending') : t('imports.commit', { n: formatInteger(valid) })}
            </Button>
          )}
          {downloadErrorsButton}
          <Button variant="secondary" onClick={onChooseAnother}>
            {t('imports.chooseAnother')}
          </Button>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div role="group" aria-label={t('imports.filter.label')} className="flex flex-wrap gap-2">
          <FilterChip pressed={!onlyErrors} onClick={() => changeFilter(false)}>
            {t('imports.filter.all')}
          </FilterChip>
          <FilterChip pressed={onlyErrors} onClick={() => changeFilter(true)}>
            {t('imports.filter.errors')}
          </FilterChip>
        </div>
        {view.count > 0 && (
          <p className="body-sm text-slate tabular-nums" data-slot="range">
            {t('imports.range', {
              from: formatInteger(view.offset + 1),
              to: formatInteger(view.offset + view.rows.length),
              count: formatInteger(view.count),
            })}
          </p>
        )}
      </div>

      {view.count === 0 ? (
        <p role="status" className="body rounded-xl bg-panel p-4 text-pretty text-slate sm:p-6">
          {onlyErrors ? t('imports.noErrorRows') : t('imports.noRows')}
        </p>
      ) : (
        <PreviewTable ref={tableRef} label={t('imports.tableLabel')} rows={view.rows} columns={columns} />
      )}

      {view.pageCount > 1 && (
        <nav aria-label={t('imports.pagination')} className="flex flex-wrap items-center gap-3">
          {view.page > 1 && (
            <Button variant="secondary" onClick={() => goToPage(view.page - 1)}>
              <ArrowLeft aria-hidden="true" />
              {t('imports.previous')}
            </Button>
          )}
          <p className="body-sm text-slate tabular-nums">
            {t('imports.page', { page: formatInteger(view.page), count: formatInteger(view.pageCount) })}
          </p>
          {view.page < view.pageCount && (
            <Button variant="secondary" className="ml-auto" onClick={() => goToPage(view.page + 1)}>
              {t('imports.next')}
              <ArrowRight aria-hidden="true" />
            </Button>
          )}
        </nav>
      )}
    </>
  )
}

/** Chip lọc bật/tắt (cùng hình chip-filter): đang bật thì nền mực chữ panel và icon check, có
 *  `aria-pressed` (không chỉ đổi màu). */
function FilterChip({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'body-sm inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full border border-input bg-panel py-1 pr-3 pl-3',
        'text-left leading-[1.25] text-slate',
        'transition-[background-color,color,border-color] duration-(--m-out) ease-control motion-reduce:transition-none',
        'not-aria-pressed:hover:bg-mist not-aria-pressed:hover:text-ink hover:duration-(--m-in)',
        'aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:pl-2 aria-pressed:font-medium aria-pressed:text-primary-foreground',
      )}
    >
      {pressed && <Check aria-hidden="true" className="size-4 shrink-0" />}
      {children}
    </button>
  )
}

// ---------------------------------------------------------------------------------------------
// Xong (COMMITTED)
// ---------------------------------------------------------------------------------------------

interface CommittedViewProps {
  basePath: ImportPath
  data: ImportOut
  columns: ImportKindOut['columns']
  onDownloadErrors: (id: number) => Promise<void>
}

function CommittedView({ basePath, data, columns, onDownloadErrors }: CommittedViewProps) {
  const { t } = useTranslation()
  const errorsDownload = useDownload()
  const commit = data.commit
  const skipped = errorRows(data.commit_rows)
  const target = targetFor(basePath, data.kind)
  const hasErrors = (data.validation?.errors ?? 0) > 0 || skipped.length > 0

  return (
    <>
      <Banner variant="success" className="max-w-3xl">
        {commit && (
          <p className="tabular-nums">
            {t('imports.committed', {
              n: formatInteger(committedCount(commit)),
              create: formatInteger(commit.create),
              update: formatInteger(commit.update),
              unchanged: formatInteger(commit.unchanged),
            })}
          </p>
        )}
        {skipped.length > 0 && <p className="tabular-nums">{t('imports.skipped', { n: formatInteger(skipped.length) })}</p>}
      </Banner>

      <div className="flex flex-wrap items-center gap-3">
        {target && (
          <Button asChild>
            {target.to === '/quan-tri/tau-chuyen' || target.to === '/tra-cuu-container' ? (
              <Link to={target.to}>{t(target.labelKey)}</Link>
            ) : target.to === '/container' ? (
              <Link to={target.to} search={{}}>
                {t(target.labelKey)}
              </Link>
            ) : (
              <Link to={target.to} search={{}}>
                {t(target.labelKey)}
              </Link>
            )}
          </Button>
        )}
        <Button asChild variant="secondary">
          {basePath === '/import-co-hai-quan' ? (
            <Link to={basePath} search={{}}>
              {t('imports.importAnother')}
            </Link>
          ) : (
            <Link to={basePath} search={{ loai: data.kind }}>
              {t('imports.importAnother')}
            </Link>
          )}
        </Button>
        {hasErrors && (
          <Button
            variant="secondary"
            pending={errorsDownload.pending}
            onClick={() => errorsDownload.run(() => onDownloadErrors(data.id))}
          >
            <Download aria-hidden="true" />
            {errorsDownload.pending ? t('imports.downloadingErrors') : t('imports.downloadErrors')}
          </Button>
        )}
      </div>

      {skipped.length > 0 && (
        <PreviewTable label={t('imports.skippedTableLabel')} rows={skipped} columns={columns} variant="skipped" />
      )}
    </>
  )
}
