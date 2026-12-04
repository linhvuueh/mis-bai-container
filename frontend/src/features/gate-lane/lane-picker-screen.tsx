import { useQuery } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { listGateLanes, selectGateLane, type LaneDirection, type LaneOut } from '@/client'
import { Button } from '@/components/ui/button'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { LoadError } from '@/components/ui/load-error'
import { RadioGroup } from '@/components/ui/radio-group'
import { LANE_DIRECTIONS, laneNextAfterPick, lanesByDirection, preselectedLane } from '@/features/gate-lane/rules'
import { AppShell } from '@/features/shell/app-shell'
import { nextScreenFor } from '@/features/shell/after-login'
import { homePathFor, PAGES } from '@/features/shell/screens'
import { isWideNow, useFrame } from '@/features/shell/use-frame'
import { useAction, type Action } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import type { ApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Chọn làn trực (/chon-lan; story 5.1 phần B; AD-18, AD-24, UX-DR8). Bề mặt: Màn GATE · Chế độ: Hiện
// trường (điện thoại, núm 1/1/4; máy tính ≥ 1024px vẫn mở được, khung top bar, hàng nút trong trang) ·
// Theme: theo nút Sáng/Tối. Câu hỏi chính: hôm nay tôi trực làn nào?
//
// - Danh sách đọc GET /api/gate/lanes (không poll), chia hai nhóm radio "Làn vào" (IN) và "Làn ra"
//   (OUT), mỗi làn một ô cao ≥ 48px ghi `label` ("Làn IN 3"). Làn đang chọn (`me.lane`) được chọn sẵn.
//   Một lựa chọn chung cho cả hai nhóm: chọn ở nhóm này thì nhóm kia bỏ chọn.
// - Nút chính "Bắt đầu trực" ở thanh đáy (FieldActions). Chưa chọn làn: `aria-disabled` kèm dòng
//   "Chọn một làn trước." (nối `aria-describedby`). Đang gửi: "Đang lưu…", `aria-busy`, nút giữ cỡ.
// - Gửi POST /api/gate/lane qua `useAction`. Thành công: tới `next` nếu vai trò xem được
//   (`nextScreenFor`) và không phải màn đầu của chiều vừa chọn (`laneNextAfterPick`), không thì màn đầu theo độ rộng (`homePathFor`: điện thoại là màn của chiều làn,
//   máy tính là G6). Route guard của màn tới đọc lại
//   GET /api/me, nên header ghi tên làn mới ngay.
// - Lỗi: 422 hiện câu của máy chủ dưới nhóm của làn đang chọn (RadioGroup `error`, `aria-describedby`).
//   Mạng, 5xx: alert kèm "Thử lại" (cùng request). 401: về đăng nhập. 403 và lỗi khác: alert với câu
//   của máy chủ.
// - Danh sách rỗng: "Chưa có làn nào. Liên hệ Quản trị để tạo làn.", không có nút. Lỗi tải: LoadError
//   có "Thử lại". Đang tải: khối xám (skeleton), không spinner.

const laneKeys = {
  /** GET /api/gate/lanes. */
  list: ['gate-lane', 'list'] as const,
}

export function LanePickerScreen({ me, next }: { me: Me; next?: string }) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'
  const lanes = useQuery({
    queryKey: laneKeys.list,
    queryFn: () => unwrap(listGateLanes()),
    // Đọc một lần mỗi lần mở trang: lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab
    // hay có mạng lại (danh sách không đổi dưới form đang mở).
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  return (
    <AppShell me={me} heading={t(PAGES.gateLane.titleKey)} width={PAGES.gateLane.width}>
      {lanes.error ? (
        <LoadError
          message={t('gateLane.loadError')}
          error={lanes.error}
          retrying={lanes.isFetching}
          onRetry={() => void lanes.refetch()}
          field={field}
        />
      ) : lanes.data === undefined ? (
        <div aria-hidden="true" data-slot="lane-skeleton" className="flex flex-col gap-4">
          <div className="h-28 rounded-xl bg-mist" />
          <div className="h-28 rounded-xl bg-mist" />
        </div>
      ) : lanes.data.items.length === 0 ? (
        <p
          data-slot="lane-empty"
          className={cn('rounded-xl border border-line p-4 text-pretty text-slate', field ? 'body-field' : 'body')}
        >
          {t('gateLane.empty')}
        </p>
      ) : (
        <LaneForm me={me} next={next} lanes={lanes.data.items} field={field} />
      )}
    </AppShell>
  )
}

function LaneForm({ me, next, lanes, field }: { me: Me; next?: string; lanes: readonly LaneOut[]; field: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const formId = useId()
  const noteId = useId()
  const [selected, setSelected] = useState(() => preselectedLane(lanes, me.lane))
  const groups = lanesByDirection(lanes)
  const selectedDirection = lanes.find((lane) => lane.code === selected)?.direction ?? null

  const action = useAction(
    (code: string, options) => selectGateLane({ body: { lane_code: code }, ...options }),
    {
      onSuccess: (lane) => {
        const target = nextScreenFor(laneNextAfterPick(next, lane.direction), me.role)
        if (target) void navigate({ to: target.to, href: target.href, replace: true })
        // Màn đầu theo độ rộng lúc chuyển: hẹp là màn của chiều làn, máy tính là G6.
        else void navigate({ to: homePathFor({ role: me.role, lane }, isWideNow()), replace: true })
      },
      onError: (error) => {
        if (error.status === 401) void navigate(loginTarget(router.state.location))
      },
    },
  )

  const fieldError = laneFieldError(action.error)
  // Câu 422 hiện dưới nhóm của làn đang chọn; chưa chọn làn nào (không xảy ra: nút khóa) thì dưới nhóm làn
  // vào.
  const errorDirection: LaneDirection = selectedDirection ?? 'IN'
  const blocked = selected === ''

  function choose(code: string) {
    setSelected(code)
    // Đổi lựa chọn sau lỗi: lần gửi sau là yêu cầu mới.
    if (action.error) action.reset()
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.pending || blocked) return
    if (action.retryable) action.retry()
    else action.run(selected)
  }

  const note = blocked ? (
    <p id={noteId} data-slot="lane-blocked" className={cn(field ? 'label-field' : 'body-sm', 'text-slate')}>
      {t('gateLane.pickFirst')}
    </p>
  ) : null

  return (
    <FieldActions
      inline={!field}
      note={note}
      primary={
        <FieldPrimaryButton
          type="submit"
          form={formId}
          pending={action.pending}
          aria-disabled={blocked || undefined}
          aria-describedby={blocked ? noteId : undefined}
          className={field ? undefined : 'w-auto'}
        >
          {action.pending ? t('gateLane.submitting') : t('gateLane.submit')}
        </FieldPrimaryButton>
      }
    >
      <form id={formId} noValidate onSubmit={submit} className="flex flex-col gap-6">
        {LANE_DIRECTIONS.map((direction) =>
          groups[direction].length === 0 ? null : (
            <RadioGroup
              key={direction}
              name={`lan-${direction.toLowerCase()}`}
              legend={t(`gateLane.groups.${direction}`)}
              options={groups[direction].map((lane) => ({ value: lane.code, label: lane.label }))}
              value={selectedDirection === direction ? selected : ''}
              onChange={choose}
              error={fieldError !== null && direction === errorDirection ? fieldError : undefined}
              columns={4}
              size={field ? 'field' : 'default'}
            />
          ),
        )}
      </form>
      <SubmitError action={action} field={field} />
    </FieldActions>
  )
}

/** Câu 422 của máy chủ cho ô làn (`fields.lane_code`, không có thì câu chung của lỗi 422). */
function laneFieldError(error: ApiError | null): string | null {
  if (!error || error.status !== 422) return null
  const messages = error.fields.lane_code
  return messages && messages.length > 0 ? messages.join(' ') : error.message
}

/** Lỗi gửi không thuộc nhóm làn: mạng, 5xx (kèm "Thử lại"), 403 và lỗi khác (câu của máy chủ). 401
 *  (đang về đăng nhập) và 422 (dưới nhóm) không hiện ở đây. */
function SubmitError({ action, field }: { action: Action<string>; field: boolean }) {
  const { t } = useTranslation()
  const error = action.error
  if (!error || error.status === 401 || error.status === 422) return null

  return (
    <div role="alert" data-slot="lane-error" className={cn('flex flex-col gap-3', field ? 'items-stretch' : 'items-start')}>
      <div className="flex flex-col gap-1">
        <p className={cn('flex items-start gap-2 text-destructive', field ? 'body-field font-semibold' : 'body font-medium')}>
          <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-0.5')} />
          <span>{t('gateLane.saveError')}</span>
        </p>
        <p className={cn(field ? 'label-field' : 'body-sm', 'text-pretty break-words text-slate')}>{error.message}</p>
      </div>
      {action.retryable && (
        <Button type="button" variant="secondary" className={field ? 'h-12' : undefined} onClick={action.retry}>
          {t('gateLane.retry')}
        </Button>
      )}
    </div>
  )
}
