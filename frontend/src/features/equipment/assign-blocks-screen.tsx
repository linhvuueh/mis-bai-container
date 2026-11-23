import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { assignRtgBlocks, listBlocks, listEquipment, type EquipmentListOut, type EquipmentOut } from '@/client'
import { Button } from '@/components/ui/button'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { BLOCK_SIDES, sideCodes, type BlockSide } from '@/features/blocks/rules'
import { EquipmentNotFound } from '@/features/equipment/equipment-form-screens'
import { equipmentKeys } from '@/features/equipment/queries'
import { blockOwners, sortedBlocks } from '@/features/equipment/rules'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Trang gán block cho một RTG của D10 (/quan-tri/thiet-bi/<mã>/gan-block, FR-03), trong trang
// Quản trị (subnav "Thiết bị" đang chọn). Bề mặt: Vận hành, máy tính · Núm 2/2/8 · Theme: theo
// nút Sáng/Tối. Chỉ Điều độ/Quản trị (route kiểm `assign_rtg_blocks`).
//
// Không có API đọc một thiết bị: mỗi lần mở trang đọc lại GET /api/equipment và GET /api/blocks
// (không dùng bản cũ trong cache, để `version` gửi lên là bản vừa đọc). Không có thiết bị mang
// mã đó thì báo không tìm thấy; thiết bị là STS thì báo STS không phụ trách block; bãi chưa có
// block thì báo kèm link sang D9. Cả ba trường hợp đều có link về D10.
//
// 24 ô chọn xếp như xem trước của D9 (src/features/blocks/yard-preview.tsx): dải "Cầu tàu" ở
// trên, cột F bên trái, cột H bên phải (F1, H1 sát cầu tàu), dải "Cổng" ở dưới. Ô của block RTG
// này đang phụ trách được chọn sẵn. Ô của block đang do RTG khác phụ trách ghi "đang do <mã RTG>
// phụ trách" và vẫn chọn được (quyết định 23/11/2026: lưu thì block chuyển sang RTG này). Dưới
// lưới là dòng đếm số block đã chọn (đọc qua `aria-live`); chưa chọn gì thì nói rõ lưu là bỏ gán
// hết.
//
// "Lưu gán block" gửi PUT /api/equipment/{code}/blocks với tập đã chọn (theo vị trí) kèm
// `version` của RTG. Lỗi ở dòng tổng đầu form (nhận focus): 409 STALE_VERSION là câu của máy
// chủ kèm "Tải lại" (đọc lại rồi dựng lại lưới); 422 `fields.blocks` và lỗi khác là câu của máy
// chủ. Lưu xong (máy chủ trả danh sách thiết bị mới) thì D10 nhận danh sách đó, về D10, toast.

export function AssignBlocksScreen({ me, code }: { me: Me; code: string }) {
  const { t } = useTranslation()
  const data = useQuery({
    queryKey: equipmentKeys.assign(code),
    queryFn: async () => {
      const [equipment, blocks] = await Promise.all([unwrap(listEquipment()), unwrap(listBlocks())])
      return { equipment, blocks }
    },
    retry: false,
    staleTime: Infinity,
    refetchOnMount: 'always',
    // Không nạp lại ngầm, để không mất lựa chọn đang làm; chỉ "Tải lại" (STALE_VERSION) nạp lại
    // rồi dựng lại lưới.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  })
  const [reloads, setReloads] = useState(0)
  const [reloadRequested, setReloadRequested] = useState(false)
  const ready = data.data !== undefined && data.isFetchedAfterMount && (data.isSuccess || reloadRequested)
  const rtg = data.data?.equipment.items.find((item) => item.code === code)
  const yardBlocks = data.data?.blocks.items.map((block) => block.code) ?? []

  return (
    <AdminFrame me={me} heading={t('equipment.assignForm.heading', { code })}>
      {!ready ? (
        data.isError ? (
          <AssignLoadError error={data.error} retrying={data.isFetching} onRetry={() => void data.refetch()} />
        ) : (
          <AssignSkeleton />
        )
      ) : !rtg ? (
        <EquipmentNotFound code={code} />
      ) : rtg.type !== 'RTG' ? (
        <Notice text={t('equipment.assignForm.notRtg', { code })} />
      ) : yardBlocks.length === 0 ? (
        <Notice text={t('equipment.assignForm.noBlocks')} toBlocks />
      ) : (
        <AssignForm
          key={reloads}
          rtg={rtg}
          items={data.data!.equipment.items}
          yardBlocks={yardBlocks}
          focusOnMount={reloads > 0}
          onReload={async () => {
            setReloadRequested(true)
            await data.refetch({ throwOnError: true })
            setReloads((count) => count + 1)
          }}
        />
      )}
    </AdminFrame>
  )
}

const SUMMARY_ID = 'gan-block-tong-loi'

const SIDE_LABEL_KEYS = {
  F: 'blocks.preview.sideF',
  H: 'blocks.preview.sideH',
} as const satisfies Record<BlockSide, string>

interface AssignFormProps {
  rtg: EquipmentOut
  /** Mọi thiết bị (để biết block nào đang do RTG khác phụ trách). */
  items: readonly EquipmentOut[]
  /** Mã các block bãi đang có. */
  yardBlocks: readonly string[]
  /** Nạp lại (nút "Tải lại"); xong thì màn dựng lại form. Lỗi thì ném. */
  onReload: () => Promise<unknown>
  /** Form vừa dựng lại sau "Tải lại": focus vào ô chọn đầu tiên. */
  focusOnMount: boolean
}

/** Lỗi ở dòng tổng của form. */
interface FormError {
  message: string
  /** STALE_VERSION: kèm nút "Tải lại". */
  reload: boolean
}

function AssignForm({ rtg, items, yardBlocks, onReload, focusOnMount }: AssignFormProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()
  const legendId = useId()
  const countId = useId()

  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set(rtg.blocks))
  const [formError, setFormError] = useState<FormError | null>(null)
  const [failedSubmits, setFailedSubmits] = useState(0)
  const [reloading, setReloading] = useState(false)
  const summaryRef = useRef<HTMLDivElement>(null)
  const gridRef = useRef<HTMLFieldSetElement>(null)

  const owners = blockOwners(items, rtg.code)
  const inYard = new Set(yardBlocks)

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  const mountFocus = useRef(focusOnMount)
  useEffect(() => {
    if (mountFocus.current) gridRef.current?.querySelector<HTMLInputElement>('input[type=checkbox]')?.focus()
  }, [])

  function showError(error: FormError) {
    setFormError(error)
    setFailedSubmits((count) => count + 1)
  }

  const save = useMutation({
    mutationFn: (blocks: string[]) =>
      unwrap(assignRtgBlocks({ path: { code: rtg.code }, body: { version: rtg.version, blocks } })),
    gcTime: 0,
    onSuccess: async (result) => {
      // Máy chủ trả cả danh sách thiết bị (RTG mất block cũng đổi): D10 dùng ngay bản này.
      queryClient.setQueryData<EquipmentListOut>(equipmentKeys.list, result)
      await navigate({ to: '/quan-tri/thiet-bi' })
      toast(t('equipment.toast.blocks', { code: rtg.code }))
    },
    onError: async (error) => {
      const apiError = toApiError(error)
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422 `fields.blocks` (mã block không có trong bãi): câu theo trường; lỗi khác: câu chung.
      const fieldMessages = Object.values(apiError.fields).flat()
      showError({
        message: fieldMessages.length > 0 ? fieldMessages.join(' ') : apiError.message,
        reload: apiError.code === ErrorCode.STALE_VERSION,
      })
    },
  })

  const busy = save.isPending || reloading

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setFormError(null)
    save.mutate(sortedBlocks(selected))
  }

  function toggle(code: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current)
      if (checked) next.add(code)
      else next.delete(code)
      return next
    })
  }

  async function reload() {
    setReloading(true)
    try {
      await onReload()
    } catch (error) {
      showError({ message: toApiError(error).message, reload: true })
    } finally {
      setReloading(false)
    }
  }

  const heading = t('equipment.assignForm.heading', { code: rtg.code })

  return (
    <form
      noValidate
      aria-label={heading}
      onSubmit={handleSubmit}
      className="flex w-full max-w-xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6"
    >
      {formError && (
        <div
          ref={summaryRef}
          id={SUMMARY_ID}
          role="alert"
          tabIndex={-1}
          className="flex flex-col items-start gap-3 rounded-sm focus-visible:outline-offset-4"
        >
          <p className="flex items-start gap-2 text-base leading-normal font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <span className="min-w-0 break-words">{formError.message}</span>
          </p>
          {formError.reload && (
            <Button
              // Nút trong form mặc định là nút gửi: "Tải lại" chỉ nạp lại, không gửi form.
              type="button"
              variant="secondary"
              className="min-w-40"
              pending={reloading}
              onClick={() => void reload()}
            >
              {reloading ? t('equipment.assignForm.reloading') : t('equipment.assignForm.reload')}
            </Button>
          )}
        </div>
      )}

      <fieldset
        ref={gridRef}
        aria-labelledby={legendId}
        aria-describedby={formError ? SUMMARY_ID : undefined}
        className="flex min-w-0 flex-col gap-3"
      >
        <div className="flex flex-col gap-1">
          {/* Chú thích của nhóm: `legend` thật không nằm được trong khối flex có khoảng cách. */}
          <h2 id={legendId} className="title">
            {t('equipment.assignForm.legend', { code: rtg.code })}
          </h2>
          <p className="body-sm text-pretty text-slate">{t('equipment.assignForm.lead', { code: rtg.code })}</p>
        </div>

        <div data-slot="block-picker" className="flex flex-col gap-3">
          <Strip label={t('blocks.preview.berth')} />
          <div className="grid grid-cols-2 gap-3">
            {BLOCK_SIDES.map((side) => (
              <ol
                key={side}
                aria-label={t(SIDE_LABEL_KEYS[side])}
                data-side={side}
                className="@container flex min-w-0 flex-col gap-1.5"
              >
                {sideCodes(side).map((code) => (
                  <BlockOption
                    key={code}
                    code={code}
                    exists={inYard.has(code)}
                    owner={owners.get(code)}
                    checked={selected.has(code)}
                    onChange={(checked) => toggle(code, checked)}
                  />
                ))}
              </ol>
            ))}
          </div>
          <Strip label={t('blocks.preview.gate')} />
        </div>

        <p id={countId} aria-live="polite" className="body-sm text-pretty text-slate">
          {selected.size === 0
            ? t('equipment.assignForm.selectedNone', { code: rtg.code })
            : t('equipment.assignForm.selected', { count: selected.size })}
        </p>
      </fieldset>

      <div className="flex flex-wrap gap-3">
        <Button type="submit" className="min-w-56" pending={save.isPending}>
          {save.isPending ? t('equipment.assignForm.submitting') : t('equipment.assignForm.submit')}
        </Button>
        <Button
          // Nút trong form mặc định là nút gửi: "Hủy" không được gửi form.
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang giữa chừng (máy chủ có thể vừa lưu xong).
          aria-disabled={busy || undefined}
          onClick={() => void navigate({ to: '/quan-tri/thiet-bi' })}
        >
          {t('equipment.assignForm.cancel')}
        </Button>
      </div>
    </form>
  )
}

/** Dải mốc của lưới (cầu tàu, cổng): nền mist trung tính, chữ nhãn; chỉ để định hướng. */
function Strip({ label }: { label: string }) {
  return <p className="label rounded-sm bg-mist px-3 py-2 text-center text-slate">{label}</p>
}

interface BlockOptionProps {
  code: string
  /** Bãi có block này (máy chủ trả mã đó). */
  exists: boolean
  /** RTG khác đang phụ trách block này. */
  owner: string | undefined
  checked: boolean
  onChange: (checked: boolean) => void
}

/** Một ô chọn: cả ô là nhãn (bấm đâu cũng được, cao ≥ 44px); tên đọc là mã block, câu "đang do …
 *  phụ trách" đọc kèm làm mô tả. Đã chọn: viền mực 2px (dấu hiệu chính vẫn là ô đánh dấu). */
function BlockOption({ code, exists, owner, checked, onChange }: BlockOptionProps) {
  const { t } = useTranslation()
  const codeId = useId()
  const ownerId = useId()

  if (!exists) {
    return (
      <li
        data-block={code}
        className="flex min-h-11 min-w-0 flex-col gap-0.5 rounded-sm border border-line px-2.5 py-2"
      >
        <span className="mono-id text-ink">{code}</span>
        <span className="body-sm text-muted-foreground">
          <span className="sr-only">, </span>
          {t('equipment.assignForm.missing')}
        </span>
      </li>
    )
  }

  return (
    <li data-block={code} className="min-w-0">
      <label
        className={
          'flex min-h-11 min-w-0 cursor-pointer items-start gap-2.5 rounded-sm border border-line px-2.5 py-2 ' +
          'transition-[background-color,border-color] duration-(--m-out) ease-control hover:bg-mist hover:duration-(--m-in) motion-reduce:transition-none ' +
          'has-checked:border-ink has-checked:shadow-[inset_0_0_0_1px_var(--c-ink)]'
        }
      >
        <input
          type="checkbox"
          name="blocks"
          value={code}
          checked={checked}
          onChange={(event) => onChange(event.target.checked)}
          aria-labelledby={codeId}
          aria-describedby={owner ? ownerId : undefined}
          className="mt-px size-5 shrink-0 cursor-pointer"
        />
        <span className="flex min-w-0 flex-col gap-0.5">
          <span id={codeId} className="mono-id leading-5 text-ink">
            {code}
          </span>
          {owner && (
            <span id={ownerId} className="body-sm text-pretty text-slate">
              {t('equipment.assignForm.owner', { rtg: owner })}
            </span>
          )}
        </span>
      </label>
    </li>
  )
}

/** Không gán được ở trang này (STS, bãi chưa có block): câu, link về D10, và link sang D9 khi
 *  bãi chưa có block. */
function Notice({ text, toBlocks = false }: { text: string; toBlocks?: boolean }) {
  const { t } = useTranslation()

  return (
    <div role="status" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p className="body text-pretty text-ink">{text}</p>
      <div className="flex flex-wrap gap-3">
        {toBlocks && (
          <Button asChild>
            <Link to="/quan-tri/cau-hinh-bai">{t('equipment.assignForm.toBlocks')}</Link>
          </Button>
        )}
        <Button asChild variant="secondary">
          <Link to="/quan-tri/thiet-bi">{t('equipment.form.backToList')}</Link>
        </Button>
      </div>
    </div>
  )
}

/** Đang tải: khung lưới đúng hình nền mist, kèm chữ trạng thái. */
function AssignSkeleton() {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className="flex w-full max-w-xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('equipment.assignForm.loading')}
      </p>
      <div aria-hidden="true" className="grid grid-cols-2 gap-3">
        {BLOCK_SIDES.map((side) => (
          <div key={side} className="flex flex-col gap-1.5">
            {Array.from({ length: 6 }, (_, index) => (
              <span key={index} className="block h-11 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
            ))}
          </div>
        ))}
      </div>
      <span aria-hidden="true" className="block h-11 w-56 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không tải được thiết bị hay block: câu chung, câu của máy chủ, "Thử lại". */
function AssignLoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()
  const apiError = toApiError(error)

  return (
    <div role="alert" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('equipment.assignForm.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{apiError.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('equipment.retrying') : t('equipment.retry')}
      </Button>
    </div>
  )
}
