import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { GateInStatusOut, TruckVisitOut } from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { InputField } from '@/components/ui/input-field'
import { StepIndicator } from '@/components/ui/step-indicator'
import {
  clearGateInDraft,
  EMPTY_GATE_IN_DRAFT,
  isBlankGateInDraft,
  readGateInDraft,
  writeGateInDraft,
  type GateInDraft,
} from '@/features/gate-in/draft'
import { confirmCall, fetchTruckVisit, gateInKeys, gateInStatusFn, type ConfirmVars } from '@/features/gate-in/queries'
import {
  canLeaveCheck,
  canLeavePhotos,
  CHECK_FIELDS,
  checkProblems,
  composeSeal,
  containerMatches,
  FALLBACK_HINT_AFTER_MS,
  GATE_IN_PATH,
  GATE_IN_STEPS,
  gateInFastPoll,
  LAST_STEP,
  plateInput,
  sealMatches,
  sealMode,
  sealNumberInput,
  sealPrefixInput,
  sealTextInput,
  serverCheckErrors,
  stagePhase,
  STEP_KEYS,
  visitCodeOf,
  visitOutcome,
  VISIT_PROBLEM_KEYS,
  waitingKey,
  type CheckEntry,
  type CheckField,
  type SealMode,
  type VisitProblem,
} from '@/features/gate-in/rules'
import { SuccessView } from '@/features/gate-in/success-view'
import { VisitCodeField } from '@/features/gate-in/visit-code-field'
import { LANE_PICKER_PATH, laneAllowsScreen } from '@/features/gate-lane/rules'
import { clearPhotoDraft, readPhotoDraft, writePhotoDraft } from '@/features/gate-photos/draft'
import { PhotoStep } from '@/features/gate-photos/photo-step'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { useAction } from '@/lib/actions'
import { useConnection } from '@/lib/connection'
import { formatContainerNumber } from '@/lib/container-number'
import { ErrorCode, toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { setPolledQueryData, usePolledQuery } from '@/lib/polled-query'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// G2 · Vào cổng (/vao-cong; FR-07, FR-10, NFR-11; story 5.4 phần B; EXPERIENCE.md G2, UJ-2, "Lỗi ở làn
// cổng", "Chờ gợi ý"). Bề mặt: Màn GATE, điện thoại · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo nút
// Sáng/Tối. Câu hỏi chính: hồ sơ của xe này khớp chưa? Trình 4 bước "Mã lượt · Đối chiếu · Ảnh · Xác nhận"
// (step-indicator), một hành động chính ở thanh đáy (`FieldActions`), tối đa một dải mỗi trạng thái.
//
// - Mã lượt: "LX-" cố định + chữ số; Enter hoặc "Tra mã lượt" gọi GET /api/truck-visits/LX-<số> (không đệm
//   số 0). 404: lỗi dưới ô. Lượt không gate-in được ở đây (lấy hàng, đã gate-in, chưa duyệt): một
//   `banner-warning`, giữ mã. Lượt `GATE_IN_PENDING`: vào thẳng trạng thái chờ kết quả.
// - Đối chiếu: số container và seal của hồ sơ; ô biển số (tự viết hoa), tên tài xế, số container
//   (`ContainerNumberInput`), seal (hai ô "Tiền tố" + "Số seal" khi seal hồ sơ dạng chữ rồi số hoặc không có
//   seal; không thì một ô chữ). Container/seal khớp hồ sơ thì chip "Khớp". "Tiếp tục" cần biển số, tên và số
//   container đúng chữ số kiểm tra (không đủ: `aria-disabled` kèm lý do; bấm thì hiện lỗi dưới ô).
// - Ảnh: `PhotoStep` (story 5.3B) với `key={mã lượt}`, id ảnh trong nháp ảnh. "Tiếp tục" cần ≥ 1 ảnh.
// - Xác nhận: tóm tắt; "Xác nhận gate-in" qua `useAction` (Idempotency-Key mỗi lần bấm). Mạng/5xx/quá giờ:
//   dải cảnh báo kèm "Thử lại" (cùng khóa). 409/422: dải cảnh báo với câu của máy chủ, lỗi `fields` gắn vào
//   ô ở bước Đối chiếu; dữ liệu giữ nguyên. Mất kết nối (`useConnection`): khóa nút, dải "Mất kết nối, đang
//   thử lại".
// - Chờ kết quả: phản hồi 200 của xác nhận là dữ liệu đầu; hỏi lặp GET …/gate-in qua `usePolledQuery` mỗi 1
//   giây trong 30 giây kể từ lúc xác nhận, rồi 3 giây. Nút "Đang xác nhận…" 5 giây đầu, sau đó (hoặc khi
//   `stage = FALLBACK`) "Đang dùng luật dự phòng…". Bốn bước bị khóa. `PLACED`: G3 (success-view.tsx) ngay
//   trong route này. `NO_FEASIBLE_SLOT`: về bước Xác nhận, mở khóa, `banner-blocked` "Không còn ô hợp lệ
//   trong khu xuất…"; bấm lại là lần gửi mới (khóa mới).
// - Nháp (draft.ts): mã lượt, bước, các ô Đối chiếu, cờ đã xác nhận. Tải lại trang thì khôi phục (tra lại
//   lượt để có hồ sơ); đã xác nhận thì hỏi lặp tiếp. "Lượt xe tiếp theo" ở G3 xóa nháp form và nháp ảnh,
//   về bước 1, focus ô mã lượt.
//
// Chỉ làm được ở làn IN (`laneAllowsScreen`): làn OUT, chưa có làn, hay GATE trên máy tính (không có làn)
// mở /vao-cong bằng URL thì chỉ thấy một `banner-warning` "Chọn làn IN để gate-in ở màn này." kèm "Đổi
// làn" (tới /chon-lan), không có trình 4 bước. Khung hẹp mà cửa sổ ≥ 1024px (điện thoại xoay ngang trên
// máy lớn): hàng nút trong trang (`FieldActions inline`).

const CODE_FORM_ID = 'g2-tra-ma'
const CODE_INPUT_ID = 'g2-ma-luot'
const BLOCKED_NOTE_ID = 'g2-chua-xong'
const FIELD_IDS: Record<CheckField, string> = {
  plate_no: 'g2-bien-so',
  driver_name: 'g2-tai-xe',
  container_number: 'g2-container',
  seal_no: 'g2-seal',
}

type LookupError = { kind: 'required' } | { kind: 'notFound'; code: string } | { kind: 'error'; code: string; message: string }

export function GateInScreen({ me }: { me: Me }) {
  return laneAllowsScreen(GATE_IN_PATH, me.lane) ? <GateInWizard me={me} /> : <WrongLane me={me} />
}

/** /vao-cong khi không ở làn IN: một dải cảnh báo kèm "Đổi làn", không tra lượt, không tải ảnh. */
function WrongLane({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  return (
    <AppShell me={me} heading={t(SCREENS['/vao-cong'].titleKey)} width={screenWidth('/vao-cong')}>
      <Banner
        variant="warning"
        data-slot="wrong-lane"
        title={t('gateIn.wrongLane')}
        actions={
          <BannerButton className="h-12" onClick={() => void navigate({ to: LANE_PICKER_PATH })}>
            {t('gateLane.change')}
          </BannerButton>
        }
      />
    </AppShell>
  )
}

function GateInWizard({ me }: { me: Me }) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'
  const username = me.username
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()

  const [initial] = useState<GateInDraft>(() => readGateInDraft(username) ?? EMPTY_GATE_IN_DRAFT)
  const [restoreNeeded] = useState(() => initial.digits !== '' && (initial.step > 0 || initial.confirmed))
  const [draft, setDraft] = useState<GateInDraft>(initial)
  const [visit, setVisit] = useState<TruckVisitOut | null>(null)
  const [photoIds, setPhotoIds] = useState<number[]>(() =>
    initial.digits ? readPhotoDraft(username, GATE_IN_PATH, visitCodeOf(initial.digits)) : [],
  )
  const [lookingUp, setLookingUp] = useState(restoreNeeded)
  const [lookupError, setLookupError] = useState<LookupError | null>(null)
  const [problem, setProblem] = useState<{ problem: VisitProblem; code: string } | null>(null)
  const [serverErrors, setServerErrors] = useState<Partial<Record<CheckField, string>>>({})
  const [showCheckErrors, setShowCheckErrors] = useState(false)
  const [noSlot, setNoSlot] = useState(false)
  const [result, setResult] = useState<GateInStatusOut | null>(null)
  /** Lần dữ liệu trạng thái đã xử lý (mỗi bản dữ liệu mới của vòng hỏi lặp xử lý một lần). */
  const [handled, setHandled] = useState<GateInStatusOut | null>(null)
  /** Giờ xác nhận mà mốc 5 giây "Đang dùng luật dự phòng…" đã tới (-1: không rõ giờ xác nhận). */
  const [fallbackDueFor, setFallbackDueFor] = useState<number | null>(null)

  const mounted = useRef(true)
  const draftRef = useRef(draft)
  const visitRef = useRef(visit)
  const bannerRef = useRef<HTMLDivElement>(null)
  const stepHeadingRef = useRef<HTMLHeadingElement>(null)
  const codeInputRef = useRef<HTMLInputElement>(null)
  const focusCodeInput = useRef(false)
  const lastStep = useRef(draft.step)
  useEffect(() => {
    draftRef.current = draft
    visitRef.current = visit
  })
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const code = visit?.code ?? visitCodeOf(draft.digits)
  const waiting = draft.confirmed && result === null

  // --- Chờ kết quả: hỏi lặp trạng thái -------------------------------------------------------------
  const status = usePolledQuery<GateInStatusOut>({
    queryKey: gateInKeys.status(code),
    queryFn: gateInStatusFn(code),
    enabled: waiting,
    fastPoll: waiting && draft.confirmedAt !== null ? gateInFastPoll(draft.confirmedAt) : null,
  })

  // Mỗi bản dữ liệu mới trong lúc chờ: `PLACED` → G3; `NO_FEASIBLE_SLOT` → về bước Xác nhận, mở khóa.
  // Điều chỉnh state ngay lúc render khi dữ liệu đổi (không qua effect). Bỏ qua dữ liệu giữ chỗ của khóa
  // trước (`switching`: lượt trước đã PLACED/NO_FEASIBLE_SLOT không được xử lý như của lượt này).
  const statusData = waiting && !status.switching ? status.data : undefined
  if (statusData !== undefined && statusData !== handled) {
    setHandled(statusData)
    const phase = stagePhase(statusData.stage)
    if (phase === 'placed') setResult(statusData)
    else if (phase === 'noSlot') {
      setNoSlot(true)
      setDraft((current) => ({ ...current, step: LAST_STEP, confirmed: false, confirmedAt: null }))
    }
  }
  // Lần đọc đầu (sau khi tải lại trang) báo lượt chưa từng xác nhận hay không còn: bỏ cờ đã xác nhận.
  const statusError = waiting && status.error ? toApiError(status.error) : null
  if (statusError && (statusError.code === ErrorCode.GATE_IN_NOT_STARTED || statusError.status === 404)) {
    const notFound = statusError.status === 404
    setDraft((current) => ({ ...current, step: notFound ? 0 : LAST_STEP, confirmed: false, confirmedAt: null }))
  }

  const connection = useConnection({
    stale: waiting && status.stale,
    onReconnect: () => {
      if (waiting) status.refresh()
    },
  })
  const lost = connection.lost

  // Mốc 5 giây kể từ lúc xác nhận: chữ chờ đổi sang "Đang dùng luật dự phòng…".
  useEffect(() => {
    if (!waiting) return
    const at = draft.confirmedAt
    const delay = at === null ? 0 : Math.max(0, at + FALLBACK_HINT_AFTER_MS - Date.now())
    const timer = window.setTimeout(() => setFallbackDueFor(at ?? -1), delay)
    return () => window.clearTimeout(timer)
  }, [waiting, draft.confirmedAt])
  const fallbackDue = waiting && fallbackDueFor === (draft.confirmedAt ?? -1)
  const waitingText = t(waitingKey(fallbackDue ? FALLBACK_HINT_AFTER_MS : 0, status.data?.stage ?? null))

  // --- Xác nhận --------------------------------------------------------------------------------------
  const confirm = useAction((vars: ConfirmVars, options) => confirmCall(vars, options), {
    locked: lost,
    onSuccess: (reply, vars) => {
      // Phản hồi 200 đã là trạng thái gate-in: dữ liệu đầu của vòng hỏi lặp.
      setPolledQueryData(queryClient, gateInKeys.status(vars.code), reply)
      if (stagePhase(reply.stage) === 'noSlot') {
        setHandled(reply)
        setNoSlot(true)
        return
      }
      setDraft((current) => ({ ...current, step: LAST_STEP, confirmed: true, confirmedAt: Date.now() }))
      if (stagePhase(reply.stage) === 'placed') setResult(reply)
    },
    onError: (error) => {
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      setServerErrors(serverCheckErrors(error.fields))
    },
  })
  const confirmError = confirm.error && confirm.error.status !== 401 ? confirm.error : null

  // --- Tra lượt ----------------------------------------------------------------------------------------
  async function resolveVisit(visitCode: string, restore: boolean) {
    try {
      const found = await queryClient.fetchQuery({
        queryKey: gateInKeys.visit(visitCode),
        queryFn: ({ signal }) => fetchTruckVisit(visitCode, signal),
        staleTime: 0,
        retry: false,
      })
      if (mounted.current) acceptVisit(found, restore)
    } catch (caught) {
      if (!mounted.current) return
      const error = toApiError(caught)
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      setLookupError(error.status === 404 ? { kind: 'notFound', code: visitCode } : { kind: 'error', code: visitCode, message: error.message })
      // Tải lại trang mà không tra lại được: về bước đầu (đã xác nhận thì vòng hỏi lặp quyết định).
      if (restore) setDraft((current) => (current.confirmed ? current : { ...current, step: 0 }))
    } finally {
      if (mounted.current) setLookingUp(false)
    }
  }

  function acceptVisit(found: TruckVisitOut, restore: boolean) {
    const current = draftRef.current
    const outcome = visitOutcome(found)
    if (outcome.kind === 'problem') {
      // Tải lại trang khi đã xác nhận: lượt có thể đã gate-in, vòng hỏi lặp đưa sang G3.
      if (restore && current.confirmed) {
        setVisit(found)
        return
      }
      setVisit(null)
      setProblem({ problem: outcome.problem, code: found.code })
      setDraft((draftNow) => ({ ...draftNow, step: 0, confirmed: false, confirmedAt: null }))
      return
    }
    const same = visitRef.current?.code === found.code
    setVisit(found)
    setProblem(null)
    setLookupError(null)
    if (!same) {
      setPhotoIds(readPhotoDraft(username, GATE_IN_PATH, found.code))
      if (!restore) {
        setServerErrors({})
        setShowCheckErrors(false)
        setNoSlot(false)
        confirm.reset()
      }
    }
    if (outcome.kind === 'pending') {
      // Tra mới một lượt khác: không mang dữ liệu Đối chiếu của xe trước sang.
      const fresh = !same && !restore
      setDraft((draftNow) => ({
        ...(fresh ? { ...EMPTY_GATE_IN_DRAFT, digits: draftNow.digits } : draftNow),
        step: LAST_STEP,
        confirmed: true,
        confirmedAt: !fresh && draftNow.confirmed ? draftNow.confirmedAt : Date.now(),
      }))
      return
    }
    if (restore) return
    setDraft((draftNow) =>
      same
        ? { ...draftNow, step: 1, confirmed: false, confirmedAt: null }
        : { ...EMPTY_GATE_IN_DRAFT, digits: draftNow.digits, step: 1 },
    )
  }

  // Tải lại trang giữa chừng: tra lại lượt của nháp một lần (hồ sơ cho bước Đối chiếu, lượt còn hợp lệ không).
  const restoreStarted = useRef(false)
  useEffect(() => {
    if (!restoreNeeded || restoreStarted.current) return
    restoreStarted.current = true
    void resolveVisit(visitCodeOf(initial.digits), true)
    // Chỉ chạy lúc mở màn.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // --- Nháp ----------------------------------------------------------------------------------------------
  useEffect(() => {
    if (isBlankGateInDraft(draft)) clearGateInDraft(username)
    else writeGateInDraft(username, draft)
  }, [draft, username])

  // --- Focus -----------------------------------------------------------------------------------------
  // Đổi bước: focus tiêu đề của bước (trình đọc màn hình đọc "Bước 2/4: Đối chiếu").
  useEffect(() => {
    if (lastStep.current === draft.step) return
    lastStep.current = draft.step
    stepHeadingRef.current?.focus()
  }, [draft.step])
  // "Lượt xe tiếp theo": focus ô mã lượt (sau focus tiêu đề ở trên).
  useEffect(() => {
    if (!focusCodeInput.current || result !== null || draft.step !== 0) return
    focusCodeInput.current = false
    codeInputRef.current?.focus()
  })
  // Lỗi gửi hoặc "không còn ô" vừa hiện: focus dải.
  const bannerKey = confirmError ? `error:${confirmError.code}:${confirmError.message}` : noSlot ? 'no-slot' : null
  useEffect(() => {
    if (bannerKey) bannerRef.current?.focus()
  }, [bannerKey])

  // --- Thao tác --------------------------------------------------------------------------------------
  function changeDigits(digits: string) {
    setDraft((current) => ({ ...current, digits }))
    setLookupError(null)
    setProblem(null)
  }

  function submitLookup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (lookingUp || lost) return
    if (draft.digits === '') {
      setLookupError({ kind: 'required' })
      return
    }
    setLookingUp(true)
    setLookupError(null)
    setProblem(null)
    void resolveVisit(visitCodeOf(draft.digits), false)
  }

  function selectStep(index: number) {
    if (waiting || confirm.pending) return
    setDraft((current) => ({ ...current, step: index }))
  }

  function changeEntry(key: keyof CheckEntry, value: string, fieldName: CheckField) {
    setDraft((current) => ({ ...current, [key]: value }))
    setServerErrors((errors) => {
      if (!(fieldName in errors)) return errors
      const next = { ...errors }
      delete next[fieldName]
      return next
    })
    // Sửa dữ liệu sau lỗi mạng: lần gửi sau là một yêu cầu mới.
    if (confirm.retryable) confirm.reset()
  }

  function continueCheck() {
    if (waiting || confirm.pending) return
    const problems = checkProblems(draft)
    const first = CHECK_FIELDS.find((name) => problems[name] !== undefined)
    if (first) {
      setShowCheckErrors(true)
      document.getElementById(FIELD_IDS[first])?.focus()
      return
    }
    setShowCheckErrors(false)
    setDraft((current) => ({ ...current, step: 2 }))
  }

  function continuePhotos() {
    if (waiting || confirm.pending || !canLeavePhotos(photoIds)) return
    setDraft((current) => ({ ...current, step: LAST_STEP }))
  }

  function changePhotos(ids: number[]) {
    setPhotoIds(ids)
    writePhotoDraft(username, GATE_IN_PATH, code, ids)
    // Đổi ảnh sau lỗi mạng: lần gửi sau là một yêu cầu mới (photo_ids mới, khóa mới).
    if (confirm.retryable) confirm.reset()
  }

  const mode: SealMode = visit ? sealMode(visit.transaction.seal_no) : draft.sealText !== '' ? 'single' : 'split'
  const seal = composeSeal(draft, mode)

  function submitConfirm() {
    // Chưa có hồ sơ (tải lại trang, đang tra lại hoặc tra lại lỗi): chưa biết dạng seal, lượt có thể đã
    // không còn hợp lệ.
    if (confirm.pending || waiting || lost || visit === null || lookingUp) return
    setNoSlot(false)
    if (confirm.retryable) {
      confirm.retry()
      return
    }
    setServerErrors({})
    confirm.run({
      code,
      body: {
        container_number: draft.container,
        seal_no: seal === '' ? null : seal,
        plate_no: draft.plate.trim(),
        driver_name: draft.driver.trim(),
        photo_ids: photoIds,
      },
    })
  }

  function nextVisit() {
    const finished = result?.code ?? code
    clearGateInDraft(username)
    clearPhotoDraft(username, GATE_IN_PATH, finished)
    queryClient.removeQueries({ queryKey: gateInKeys.all })
    confirm.reset()
    setDraft(EMPTY_GATE_IN_DRAFT)
    setVisit(null)
    setPhotoIds([])
    setResult(null)
    setHandled(null)
    setNoSlot(false)
    setProblem(null)
    setLookupError(null)
    setServerErrors({})
    setShowCheckErrors(false)
    focusCodeInput.current = true
  }

  // --- Trình bày ---------------------------------------------------------------------------------------
  const heading = t(SCREENS['/vao-cong'].titleKey)
  const frame = { inline: !field, className: field ? undefined : 'rounded-xl bg-panel p-4 sm:p-6' }

  if (result) {
    return (
      <AppShell me={me} heading={heading} width={screenWidth('/vao-cong')}>
        <SuccessView result={result} field={field} onNext={nextVisit} />
      </AppShell>
    )
  }

  const stepLabels = GATE_IN_STEPS.map((step) => t(STEP_KEYS[step]))
  const positionLabel = (index: number) =>
    t('gateIn.steps.position', { n: index + 1, total: GATE_IN_STEPS.length, label: stepLabels[index] })
  const step = draft.step
  const locked = waiting || confirm.pending

  // Một dải mỗi trạng thái, theo thứ tự ưu tiên.
  let banner: ReactNode = null
  if (lost) {
    banner = <Banner variant="warning" data-slot="connection-lost" title={t('gateIn.connectionLost')} />
  } else if (step === 0 && problem) {
    banner = (
      <Banner variant="warning" data-slot="visit-problem" title={t(VISIT_PROBLEM_KEYS[problem.problem], { code: problem.code })} />
    )
  } else if (confirmError) {
    banner = (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="warning"
        data-slot="confirm-error"
        className="focus-visible:outline-offset-4"
        title={confirm.retryable ? t('gateIn.confirm.networkError') : confirmError.message}
        actions={
          confirm.retryable ? (
            <BannerButton className="h-12" aria-disabled={confirm.pending || undefined} onClick={() => confirm.retry()}>
              {t('gateIn.confirm.retry')}
            </BannerButton>
          ) : undefined
        }
      >
        {confirm.retryable ? confirmError.message : undefined}
      </Banner>
    )
  } else if (waiting && statusError) {
    banner = (
      <Banner
        variant="warning"
        data-slot="status-error"
        title={t('gateIn.confirm.statusError')}
        actions={
          <BannerButton className="h-12" aria-disabled={status.refreshing || undefined} onClick={status.refresh}>
            {t('gateIn.confirm.retry')}
          </BannerButton>
        }
      >
        {statusError.message}
      </Banner>
    )
  } else if (noSlot && step === LAST_STEP) {
    banner = (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="blocked"
        data-slot="no-feasible-slot"
        className="focus-visible:outline-offset-4"
        title={t('gateIn.confirm.noSlot')}
      />
    )
  }

  const checkBlocked = !canLeaveCheck(draft)
  const photosBlocked = !canLeavePhotos(photoIds)
  // Bước Xác nhận sau khi tải lại trang: chưa tra lại xong hồ sơ thì chưa gửi được.
  const confirmBlocked = !waiting && (visit === null || lookingUp)
  const note =
    step === 1 && checkBlocked ? (
      <BlockedNote>{t('gateIn.check.blocked')}</BlockedNote>
    ) : step === 2 && photosBlocked ? (
      <BlockedNote>{t('gateIn.photos.blocked')}</BlockedNote>
    ) : step === LAST_STEP && confirmBlocked ? (
      <BlockedNote>{t('gateIn.confirm.loadingVisit')}</BlockedNote>
    ) : undefined

  const primaryClass = field ? undefined : 'w-auto'
  let primary: ReactNode
  if (step === 0) {
    primary = (
      <FieldPrimaryButton type="submit" form={CODE_FORM_ID} pending={lookingUp} aria-disabled={lost || undefined} className={primaryClass}>
        {lookingUp ? t('gateIn.code.submitting') : t('gateIn.code.submit')}
      </FieldPrimaryButton>
    )
  } else if (step === 1) {
    primary = (
      <FieldPrimaryButton
        type="button"
        aria-disabled={checkBlocked || undefined}
        aria-describedby={checkBlocked ? BLOCKED_NOTE_ID : undefined}
        onClick={continueCheck}
        className={primaryClass}
      >
        {t('gateIn.check.continue')}
      </FieldPrimaryButton>
    )
  } else if (step === 2) {
    primary = (
      <FieldPrimaryButton
        type="button"
        aria-disabled={photosBlocked || undefined}
        aria-describedby={photosBlocked ? BLOCKED_NOTE_ID : undefined}
        onClick={continuePhotos}
        className={primaryClass}
      >
        {t('gateIn.photos.continue')}
      </FieldPrimaryButton>
    )
  } else {
    const busy = confirm.pending || waiting
    primary = (
      <FieldPrimaryButton
        type="button"
        data-slot="confirm-gate-in"
        pending={busy}
        aria-disabled={lost || confirmBlocked || undefined}
        aria-describedby={confirmBlocked ? BLOCKED_NOTE_ID : undefined}
        onClick={submitConfirm}
        className={primaryClass}
      >
        {waiting ? waitingText : confirm.pending ? t('gateIn.waiting.confirming') : t('gateIn.confirm.submit')}
      </FieldPrimaryButton>
    )
  }

  return (
    <AppShell me={me} heading={heading} width={screenWidth('/vao-cong')}>
      <FieldActions {...frame} note={note} primary={primary}>
        <StepIndicator
          steps={stepLabels}
          current={step}
          positionLabel={positionLabel}
          doneLabel={t('gateIn.steps.done')}
          label={t('gateIn.stepsLabel')}
          locked={locked}
          onSelect={selectStep}
        />
        {banner}
        {/* Chữ chờ đọc qua một vùng riêng (nhãn nút đổi không được đọc lại). */}
        <p aria-live="polite" data-slot="gate-in-waiting" className="sr-only">
          {waiting ? waitingText : ''}
        </p>

        <h2 ref={stepHeadingRef} tabIndex={-1} data-slot="step-heading" className="body-field font-semibold text-ink focus-visible:outline-offset-4">
          {positionLabel(step)}
        </h2>

        {step === 0 && (
          <form id={CODE_FORM_ID} noValidate onSubmit={submitLookup}>
            <VisitCodeField
              ref={codeInputRef}
              id={CODE_INPUT_ID}
              value={draft.digits}
              onValueChange={changeDigits}
              readOnly={lookingUp}
              error={lookupErrorText(lookupError)}
            />
          </form>
        )}

        {step === 1 &&
          (visit ? (
            <CheckStep
              visit={visit}
              draft={draft}
              mode={mode}
              errors={checkErrors(draft, serverErrors, showCheckErrors)}
              readOnly={locked}
              onChange={changeEntry}
            />
          ) : (
            <div aria-hidden="true" data-slot="check-skeleton" className="flex flex-col gap-3">
              <div className="h-20 rounded-lg bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
            </div>
          ))}

        {step === 2 && <PhotoStep key={code} visitCode={code} photoIds={photoIds} onChange={changePhotos} />}

        {step === LAST_STEP &&
          (confirmBlocked ? (
            <div aria-hidden="true" data-slot="summary-skeleton" className="flex flex-col gap-3">
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
            </div>
          ) : (
            <Summary code={code} container={draft.container} seal={seal} plate={draft.plate} driver={draft.driver} photos={photoIds.length} />
          ))}
      </FieldActions>
    </AppShell>
  )

  function lookupErrorText(error: LookupError | null): string | undefined {
    if (!error) return undefined
    if (error.kind === 'required') return t('gateIn.code.required')
    if (error.kind === 'notFound') return t('gateIn.code.notFound', { code: error.code })
    return `${t('gateIn.code.error', { code: error.code })} ${error.message}`
  }

  function checkErrors(
    entry: GateInDraft,
    server: Partial<Record<CheckField, string>>,
    showClient: boolean,
  ): Partial<Record<CheckField, string>> {
    const errors: Partial<Record<CheckField, string>> = { ...server }
    if (!showClient) return errors
    const problems = checkProblems(entry)
    for (const name of CHECK_FIELDS) {
      const kind = problems[name]
      if (kind && errors[name] === undefined) errors[name] = t(kind === 'required' ? 'gateIn.check.required' : 'gateIn.check.containerInvalid')
    }
    return errors
  }
}

/** Lý do nút chính chưa đi tiếp được, ngay trên nút (nối `aria-describedby`). */
function BlockedNote({ children }: { children: ReactNode }) {
  return (
    <p id={BLOCKED_NOTE_ID} data-slot="step-blocked" className="label-field text-pretty text-slate">
      {children}
    </p>
  )
}

interface CheckStepProps {
  visit: TruckVisitOut
  draft: GateInDraft
  mode: SealMode
  errors: Partial<Record<CheckField, string>>
  readOnly: boolean
  onChange: (key: keyof CheckEntry, value: string, field: CheckField) => void
}

/** Bước Đối chiếu: hồ sơ (loại, số container, seal) rồi các ô GATE đọc trên xe. */
function CheckStep({ visit, draft, mode, errors, readOnly, onChange }: CheckStepProps) {
  const { t } = useTranslation()
  const transaction = visit.transaction
  const containerOk = containerMatches(draft.container, transaction.container_number)
  const sealOk = sealMatches(composeSeal(draft, mode), transaction.seal_no)
  const sealErrorId = `${FIELD_IDS.seal_no}-loi`

  return (
    <div className="flex flex-col gap-5">
      <section aria-labelledby="g2-ho-so" data-slot="dossier" className="flex flex-col gap-2 rounded-lg bg-mist p-3">
        <h3 id="g2-ho-so" className="label-field text-slate">
          {t('gateIn.check.dossier')} · {t(KIND_KEYS[transaction.kind])}
        </h3>
        <dl className="flex flex-col gap-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="label-field text-slate">{t('gateIn.check.dossierContainer')}</dt>
            <dd data-slot="dossier-container" className="body-field font-mono break-words text-ink">
              {transaction.container_number_display}
            </dd>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="label-field text-slate">{t('gateIn.check.dossierSeal')}</dt>
            <dd data-slot="dossier-seal" className="body-field font-mono break-words text-ink">
              {transaction.seal_no ?? t('gateIn.check.noSeal')}
            </dd>
          </div>
        </dl>
      </section>

      <InputField
        id={FIELD_IDS.plate_no}
        label={t('gateIn.check.plate')}
        size="field"
        messageSize="field"
        required
        value={draft.plate}
        onChange={(event) => onChange('plate', plateInput(event.target.value), 'plate_no')}
        placeholder={t('gateIn.check.platePlaceholder')}
        autoCapitalize="characters"
        autoCorrect="off"
        autoComplete="off"
        spellCheck={false}
        readOnly={readOnly}
        error={errors.plate_no}
        inputClassName="body-field"
      />
      <InputField
        id={FIELD_IDS.driver_name}
        label={t('gateIn.check.driver')}
        size="field"
        messageSize="field"
        required
        value={draft.driver}
        onChange={(event) => onChange('driver', event.target.value, 'driver_name')}
        placeholder={t('gateIn.check.driverPlaceholder')}
        autoCapitalize="words"
        autoComplete="off"
        readOnly={readOnly}
        error={errors.driver_name}
        inputClassName="body-field"
      />

      <div className="flex flex-col items-start gap-2">
        <ContainerNumberInput
          id={FIELD_IDS.container_number}
          className="w-full"
          label={t('gateIn.check.container')}
          size="field"
          required
          value={draft.container}
          onValueChange={(value) => onChange('container', value, 'container_number')}
          readOnly={readOnly}
          error={errors.container_number}
        />
        {containerOk && <MatchChip slot="match-container" />}
      </div>

      {mode === 'split' ? (
        <fieldset className="flex min-w-0 flex-col items-start gap-2" aria-describedby={errors.seal_no ? sealErrorId : undefined}>
          <legend className="label-field mb-2 text-slate">{t('gateIn.check.seal')}</legend>
          <div className="grid w-full grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3">
            <InputField
              id={FIELD_IDS.seal_no}
              label={t('gateIn.check.sealPrefix')}
              size="field"
              value={draft.sealPrefix}
              onChange={(event) => onChange('sealPrefix', sealPrefixInput(event.target.value), 'seal_no')}
              placeholder={t('gateIn.check.sealPrefixPlaceholder')}
              autoCapitalize="characters"
              autoCorrect="off"
              autoComplete="off"
              spellCheck={false}
              readOnly={readOnly}
              aria-invalid={errors.seal_no ? true : undefined}
              describedBy={errors.seal_no ? sealErrorId : undefined}
              inputClassName="body-field font-mono"
            />
            <InputField
              id={`${FIELD_IDS.seal_no}-so`}
              label={t('gateIn.check.sealNumber')}
              size="field"
              value={draft.sealNumber}
              onChange={(event) => onChange('sealNumber', sealNumberInput(event.target.value), 'seal_no')}
              placeholder={t('gateIn.check.sealNumberPlaceholder')}
              inputMode="numeric"
              autoComplete="off"
              readOnly={readOnly}
              aria-invalid={errors.seal_no ? true : undefined}
              describedBy={errors.seal_no ? sealErrorId : undefined}
              inputClassName="body-field font-mono"
            />
          </div>
          {errors.seal_no && <SealError id={sealErrorId} message={errors.seal_no} />}
          {sealOk && <MatchChip slot="match-seal" />}
        </fieldset>
      ) : (
        <div className="flex flex-col items-start gap-2">
          <InputField
            id={FIELD_IDS.seal_no}
            className="w-full"
            label={t('gateIn.check.sealText')}
            size="field"
            messageSize="field"
            value={draft.sealText}
            onChange={(event) => onChange('sealText', sealTextInput(event.target.value), 'seal_no')}
            autoCapitalize="characters"
            autoCorrect="off"
            autoComplete="off"
            spellCheck={false}
            readOnly={readOnly}
            error={errors.seal_no}
            inputClassName="body-field font-mono"
          />
          {sealOk && <MatchChip slot="match-seal" />}
        </div>
      )}
    </div>
  )
}

function MatchChip({ slot }: { slot: string }) {
  const { t } = useTranslation()
  return (
    <Chip variant="success" size="field" data-slot={slot}>
      {t('gateIn.check.match')}
    </Chip>
  )
}

function SealError({ id, message }: { id: string; message: string }) {
  return (
    <p id={id} className="label-field font-medium text-pretty break-words text-destructive">
      {message}
    </p>
  )
}

interface SummaryProps {
  code: string
  container: string
  seal: string
  plate: string
  driver: string
  photos: number
}

/** Bước Xác nhận: tóm tắt những gì sẽ gửi. */
function Summary({ code, container, seal, plate, driver, photos }: SummaryProps) {
  const { t } = useTranslation()
  const dash = '—'
  const rows: { key: string; label: string; value: string; mono?: boolean }[] = [
    { key: 'code', label: t('gateIn.confirm.code'), value: code, mono: true },
    { key: 'container', label: t('gateIn.confirm.container'), value: container ? formatContainerNumber(container) : dash, mono: true },
    { key: 'seal', label: t('gateIn.confirm.seal'), value: seal || t('gateIn.confirm.noSeal'), mono: seal !== '' },
    { key: 'plate', label: t('gateIn.confirm.plate'), value: plate.trim() || dash },
    { key: 'driver', label: t('gateIn.confirm.driver'), value: driver.trim() || dash },
    { key: 'photos', label: t('gateIn.confirm.photos'), value: t('gateIn.confirm.photoCount', { count: photos }) },
  ]

  return (
    <section aria-labelledby="g2-tom-tat" className="flex flex-col gap-2">
      <h3 id="g2-tom-tat" className="label-field text-slate">
        {t('gateIn.confirm.summary')}
      </h3>
      <dl data-slot="summary" className="flex flex-col border-t border-line">
        {rows.map((row) => (
          <div
            key={row.key}
            data-field={row.key}
            className="flex min-h-12 flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line py-3"
          >
            <dt className="label-field text-slate">{row.label}</dt>
            <dd className={cn('body-field min-w-0 text-right break-words text-ink', row.mono && 'font-mono')}>{row.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
