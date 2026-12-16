import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { GateOutBlockerOut, GateOutResultOut, GateOutStatusOut } from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { InputField } from '@/components/ui/input-field'
import { StepIndicator } from '@/components/ui/step-indicator'
import { lookupBlocked } from '@/features/gate-in/lane-errors'
import { gateInKeys } from '@/features/gate-in/queries'
import {
  canLeavePhotos,
  composeSeal,
  GATE_IN_STEPS,
  isPickupKind,
  LAST_STEP,
  plateInput,
  sealMode,
  sealNumberInput,
  sealPrefixInput,
  sealTextInput,
  STEP_KEYS,
  visitCodeOf,
  visitDigits,
  type SealMode,
} from '@/features/gate-in/rules'
import { VisitCodeField } from '@/features/gate-in/visit-code-field'
import { WaitingList } from '@/features/gate-in/waiting-list'
import { LANE_PICKER_PATH, laneAllowsScreen } from '@/features/gate-lane/rules'
import {
  clearGateOutDraft,
  EMPTY_GATE_OUT_DRAFT,
  isBlankGateOutDraft,
  readGateOutDraft,
  writeGateOutDraft,
  type GateOutDraft,
} from '@/features/gate-out/draft'
import { confirmOutCall, fetchGateOutStatus, gateOutKeys, holdOutCall, type ConfirmOutVars } from '@/features/gate-out/queries'
import {
  BLOCKER_ACTION_KEYS,
  blockerBanner,
  canLeaveCheck,
  checkChips,
  checkProblems,
  confirmBody,
  confirmErrorRoute,
  GATE_OUT_FIELDS,
  GATE_OUT_LOOKUP_ACTION_KEYS,
  GATE_OUT_PATH,
  gatedOutBanner,
  lookupOutcome,
  mismatchedFields,
  notGatedInBanner,
  serverCheckErrors,
  type BlockerAction,
  type CheckChip,
  type CheckProblem,
  type GateOutEntry,
  type GateOutField,
  type GateOutLookupAction,
  type GateOutLookupBanner,
} from '@/features/gate-out/rules'
import { GateOutSuccessView } from '@/features/gate-out/success-view'
import { VisitProfile } from '@/features/gate-out/visit-profile'
import { clearPhotoDraft, readPhotoDraft, writePhotoDraft } from '@/features/gate-photos/draft'
import { PhotoStep } from '@/features/gate-photos/photo-step'
import { PlateCheckPanel } from '@/features/gate-photos/plate-check'
import { PLATE_OVERRIDE_FIELD } from '@/features/gate-photos/rules'
import { usePlateGate } from '@/features/gate-photos/use-plate-gate'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { useAction } from '@/lib/actions'
import { useConnection } from '@/lib/connection'
import { formatContainerNumber } from '@/lib/container-number'
import { ErrorCode, toApiError } from '@/lib/errors'
import { formatTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// G4 · Ra cổng (/ra-cong; FR-07, FR-08, UX-DR47, UX-DR48; story 5.8 phần B; EXPERIENCE.md G4, UJ-2b, "Lỗi ở
// làn cổng"). Bề mặt: Màn GATE, điện thoại · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo nút Sáng/Tối.
// Câu hỏi chính: xe ra có đúng container, đủ điều kiện giao chưa? Cùng trình 4 bước với G2 "Mã lượt · Đối
// chiếu · Ảnh · Xác nhận" (step-indicator), một hành động chính ở thanh đáy (`FieldActions`), tối đa một dải
// mỗi trạng thái. Luật thuần ở rules.ts.
//
// - Mã lượt: "LX-" cố định + chữ số (ô dùng chung với G2); Enter hoặc "Tra mã lượt" gọi GET
//   /api/gate/truck-visits/LX-<số>/gate-out. 404: lỗi dưới ô. 409 TRUCK_VISIT_NOT_OPEN ("… chưa gate-in…"):
//   `banner-warning` với câu máy chủ kèm "Lượt xe tiếp theo" và "Đổi làn". Lượt đã ra cổng (200 GATED_OUT):
//   `banner-warning` "… đã gate-out lúc HH:MM." kèm "Lượt xe tiếp theo". Có dải hay mã không có thì "Tra mã
//   lượt" `aria-disabled` tới khi mã đổi. Bên dưới: "Xe đang chờ" của làn (dùng chung với G2; "Mở lượt"
//   điền mã và tra luôn).
// - Đối chiếu: hồ sơ (visit-profile.tsx: loại, số container, biển số lúc gate-in, "Gate-in 09:38 · làn IN
//   3", chip điều kiện giao, lệnh lấy ra); ô biển số (chip "Khớp" hay "Khác biển số lúc gate-in"); xe lấy
//   hàng thêm số container và seal (chip "Khớp" hay "Sai số container"/"Sai seal"; container không có seal
//   thì nhận mọi seal). Thiếu ô hay lệch thì "Tiếp tục" `aria-disabled` kèm lý do.
// - Ảnh: `PhotoStep` (story 5.3B) với `key={mã lượt}`, nháp ảnh route `/ra-cong`. "Tiếp tục" cần ≥ 1 ảnh, và một
//   ảnh cho thấy đúng biển số đã nhập hoặc một lý do cho qua (gate-photos/plate-check.tsx).
// - Xác nhận: tóm tắt; "Xác nhận gate-out" qua `useAction` (Idempotency-Key mỗi lần bấm, "Thử lại" sau lỗi
//   mạng/5xx dùng lại key). Lỗi: 409 GATE_OUT_MISMATCH → lỗi tại ô, về Đối chiếu; 422 PHOTO_REQUIRED → về
//   Ảnh; 422 VALIDATION_ERROR → lỗi tại ô; 409 PICKUP_NOT_DONE/CONTAINER_HELD → dải chặn; khác → dải lỗi
//   chung (câu máy chủ). Mất kết nối (`useConnection`): khóa nút, dải "Mất kết nối, đang thử lại".
// - Điều chặn (`blocker` của GET, từ bước Đối chiếu trở đi, hoặc 409 lúc xác nhận; câu máy chủ): lệnh lấy ra
//   chưa xong → `banner-warning` kèm "Cho xe chờ" và "Lượt xe tiếp theo"; bị giữ → `banner-blocked` kèm
//   "Cho xe chờ" và "Mở container" (G5). Nút chính `aria-disabled` kèm lý do. "Cho xe chờ": POST
//   …/gate-out/hold qua `useAction`; xong thì về Mã lượt, dải info "Đã cho … chờ", danh sách tải lại. 409
//   NO_MISMATCH (không còn gì chặn): dải info với câu máy chủ, hồ sơ đọc lại.
// - Thành công: success-view.tsx ("Đã gate-out · LX-… · HH:MM", "Thời gian trong cảng: …", "Lượt xe tiếp
//   theo"); nháp form và nháp ảnh bị xóa.
// - Nháp (draft.ts): mã lượt, bước, các ô Đối chiếu. Tải lại trang thì khôi phục (tra lại lượt).
//
// Chỉ làm được ở làn OUT (`laneAllowsScreen`): làn IN hay chưa có làn mà mở /ra-cong bằng
// URL thì chỉ thấy `banner-warning` "Chọn làn OUT để gate-out ở màn này." kèm "Đổi làn" (tới /chon-lan).

const CODE_FORM_ID = 'g4-tra-ma'
const CODE_INPUT_ID = 'g4-ma-luot'
const BLOCKED_NOTE_ID = 'g4-chua-xong'
const FIELD_IDS: Record<GateOutField, string> = {
  plate_no: 'g4-bien-so',
  container_number: 'g4-container',
  seal_no: 'g4-seal',
}

type LookupError = { kind: 'required' } | { kind: 'notFound'; code: string } | { kind: 'error'; code: string; message: string }

export function GateOutScreen({ me }: { me: Me }) {
  return laneAllowsScreen(GATE_OUT_PATH, me.lane) ? <GateOutWizard me={me} /> : <WrongLane me={me} />
}

/** /ra-cong khi không ở làn OUT: một dải cảnh báo kèm "Đổi làn" (chưa có làn: "Chọn làn trực"), không tra lượt, không tải ảnh. */
function WrongLane({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  return (
    <AppShell me={me} heading={t(SCREENS['/ra-cong'].titleKey)} width={screenWidth('/ra-cong')}>
      <Banner
        variant="warning"
        data-slot="wrong-lane"
        title={t('gateOut.wrongLane')}
        actions={
          <BannerButton className="h-12" onClick={() => void navigate({ to: LANE_PICKER_PATH })}>
            {t(me.lane ? 'gateLane.change' : 'shell.screens.chon-lan')}
          </BannerButton>
        }
      />
    </AppShell>
  )
}

function GateOutWizard({ me }: { me: Me }) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'
  const username = me.username
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()

  const [initial] = useState<GateOutDraft>(() => readGateOutDraft(username) ?? EMPTY_GATE_OUT_DRAFT)
  const [restoreNeeded] = useState(() => initial.digits !== '' && initial.step > 0)
  const [draft, setDraft] = useState<GateOutDraft>(initial)
  const [visit, setVisit] = useState<GateOutStatusOut | null>(null)
  const [photoIds, setPhotoIds] = useState<number[]>(() =>
    initial.digits ? readPhotoDraft(username, GATE_OUT_PATH, visitCodeOf(initial.digits)) : [],
  )
  const [lookingUp, setLookingUp] = useState(restoreNeeded)
  const [lookupError, setLookupError] = useState<LookupError | null>(null)
  const [problem, setProblem] = useState<GateOutLookupBanner | null>(null)
  /** Điều chặn đang hiện (từ GET, hoặc 409 lúc xác nhận). */
  const [blocker, setBlocker] = useState<GateOutBlockerOut | null>(null)
  /** Mã lượt vừa "Cho xe chờ": dải info ở bước Mã lượt. */
  const [heldCode, setHeldCode] = useState<string | null>(null)
  /** Câu máy chủ khi "Cho xe chờ" không cần nữa (409 NO_MISMATCH): dải info từ bước Đối chiếu. */
  const [notice, setNotice] = useState<string | null>(null)
  const [serverErrors, setServerErrors] = useState<Partial<Record<GateOutField, string>>>({})
  const [showCheckErrors, setShowCheckErrors] = useState(false)
  const [result, setResult] = useState<GateOutResultOut | null>(null)

  const mounted = useRef(true)
  const visitRef = useRef(visit)
  const bannerRef = useRef<HTMLDivElement>(null)
  const stepHeadingRef = useRef<HTMLHeadingElement>(null)
  const codeInputRef = useRef<HTMLInputElement>(null)
  const focusCodeInput = useRef(false)
  const lastStep = useRef(draft.step)
  useEffect(() => {
    visitRef.current = visit
  })
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const code = visit?.code ?? visitCodeOf(draft.digits)
  // So biển số trên ảnh với biển số đã nhập, từ bước Ảnh trở đi.
  const plate = usePlateGate({
    username,
    route: GATE_OUT_PATH,
    visitCode: code,
    plateNo: draft.plate,
    photoIds,
    active: visit !== null && draft.step >= 2 && result === null,
  })
  const connection = useConnection({ stale: false })
  const lost = connection.lost

  // --- Xác nhận --------------------------------------------------------------------------------------
  const confirm = useAction((vars: ConfirmOutVars, options) => confirmOutCall(vars, options), {
    locked: lost,
    onSuccess: (reply, vars) => {
      clearGateOutDraft(username)
      clearPhotoDraft(username, GATE_OUT_PATH, vars.code)
      queryClient.removeQueries({ queryKey: gateOutKeys.all })
      setDraft(EMPTY_GATE_OUT_DRAFT)
      setPhotoIds([])
      setBlocker(null)
      setNotice(null)
      setResult(reply)
      // Dòng chờ của lượt (nếu có) vừa thành "Đã gate-out".
      void queryClient.invalidateQueries({ queryKey: gateInKeys.waitingAll })
    },
    onError: (error) => {
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      setServerErrors(serverCheckErrors(error.fields))
      const route = confirmErrorRoute(error)
      if (route === 'blocker') setBlocker({ code: error.code as GateOutBlockerOut['code'], message: error.message })
      else if (route === 'check') setDraft((current) => ({ ...current, step: 1 }))
      else if (route === 'photos') setDraft((current) => ({ ...current, step: 2 }))
      // Máy chủ so lại biển số và không nhận ảnh: bước Ảnh hiện đúng câu của máy chủ.
      if (error.code === ErrorCode.PLATE_NOT_VERIFIED) plate.refuse(error.message)
      // Lý do cho qua không được nhận (vd. có biển số): bỏ, chọn lại.
      if (PLATE_OVERRIDE_FIELD in error.fields) plate.allow(null)
    },
  })
  // Điều chặn của lần xác nhận hiện ở dải chặn, không ở dải lỗi chung.
  const confirmError =
    confirm.error && confirm.error.status !== 401 && confirmErrorRoute(confirm.error) !== 'blocker' ? confirm.error : null

  // --- Cho xe chờ ------------------------------------------------------------------------------------
  const hold = useAction((visitCode: string, options) => holdOutCall(visitCode, options), {
    locked: lost,
    onSuccess: (_reply, visitCode) => {
      // Lượt đang mở đã đổi trong lúc gửi: không xóa lượt mới, chỉ báo và tải lại danh sách.
      if (visitRef.current?.code === visitCode) {
        resetWizard(visitCode)
        focusCodeInput.current = true
      }
      setHeldCode(visitCode)
      void queryClient.invalidateQueries({ queryKey: gateInKeys.waitingAll })
    },
    onError: (error, visitCode) => {
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      if (error.code === ErrorCode.NO_MISMATCH) {
        // Không còn gì chặn (lệnh vừa xong, cảnh báo vừa gỡ): bỏ dải chặn, báo câu máy chủ, đọc lại hồ sơ.
        setBlocker(null)
        setNotice(error.message)
        void reloadVisit(visitCode)
      }
    },
  })
  const holdError = hold.error && hold.error.status !== 401 && hold.error.code !== ErrorCode.NO_MISMATCH ? hold.error : null

  // --- Tra lượt ----------------------------------------------------------------------------------------
  function fetchStatus(visitCode: string) {
    return queryClient.fetchQuery({
      queryKey: gateOutKeys.status(visitCode),
      queryFn: ({ signal }) => fetchGateOutStatus(visitCode, signal),
      staleTime: 0,
      retry: false,
    })
  }

  async function resolveVisit(visitCode: string, restore: boolean) {
    try {
      const found = await fetchStatus(visitCode)
      if (mounted.current) acceptVisit(found, restore)
    } catch (caught) {
      if (!mounted.current) return
      const error = toApiError(caught)
      if (error.status === 401) {
        void navigate(loginTarget(router.state.location))
        return
      }
      if (error.code === ErrorCode.TRUCK_VISIT_NOT_OPEN) {
        setVisit(null)
        setProblem(notGatedInBanner(error.message))
      } else {
        setLookupError(error.status === 404 ? { kind: 'notFound', code: visitCode } : { kind: 'error', code: visitCode, message: error.message })
      }
      setDraft((current) => ({ ...current, step: 0 }))
    } finally {
      if (mounted.current) setLookingUp(false)
    }
  }

  function acceptVisit(found: GateOutStatusOut, restore: boolean) {
    if (lookupOutcome(found.status) === 'gatedOut') {
      setVisit(null)
      setBlocker(null)
      setProblem(gatedOutBanner(found.code, found.gated_out_at, formatTime))
      setDraft((current) => ({ ...current, step: 0 }))
      return
    }
    const same = visitRef.current?.code === found.code
    setVisit(found)
    setBlocker(found.blocker)
    setProblem(null)
    setLookupError(null)
    setNotice(null)
    if (!same) {
      setPhotoIds(readPhotoDraft(username, GATE_OUT_PATH, found.code))
      if (!restore) {
        setServerErrors({})
        setShowCheckErrors(false)
        confirm.reset()
        hold.reset()
      }
    }
    if (restore) return
    setDraft((current) =>
      same ? { ...current, step: 1 } : { ...EMPTY_GATE_OUT_DRAFT, digits: current.digits, step: 1 },
    )
  }

  /** Đọc lại hồ sơ của lượt đang làm (sau 409 NO_MISMATCH), giữ bước và các ô. Lỗi thì giữ hồ sơ cũ. */
  async function reloadVisit(visitCode: string) {
    try {
      const found = await fetchStatus(visitCode)
      if (!mounted.current || visitRef.current?.code !== found.code) return
      if (lookupOutcome(found.status) === 'gatedOut') {
        // Xe đã ra cổng (máy khác vừa xác nhận): như lần tra lượt đã gate-out.
        setNotice(null)
        acceptVisit(found, false)
        return
      }
      setVisit(found)
      setBlocker(found.blocker)
      hold.reset()
    } catch {
      // Hồ sơ cũ vẫn dùng được; lần tra sau đọc lại.
    }
  }

  // Tải lại trang giữa chừng: tra lại lượt của nháp một lần (hồ sơ cho bước Đối chiếu, lượt còn ra được không).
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
    if (isBlankGateOutDraft(draft)) clearGateOutDraft(username)
    else writeGateOutDraft(username, draft)
  }, [draft, username])

  // --- Focus -----------------------------------------------------------------------------------------
  // Đổi bước: focus tiêu đề của bước (trình đọc màn hình đọc "Bước 2/4: Đối chiếu").
  useEffect(() => {
    if (lastStep.current === draft.step) return
    lastStep.current = draft.step
    stepHeadingRef.current?.focus()
  }, [draft.step])
  // "Lượt xe tiếp theo", "Cho xe chờ": focus ô mã lượt (sau focus tiêu đề ở trên).
  useEffect(() => {
    if (!focusCodeInput.current || result !== null || draft.step !== 0) return
    focusCodeInput.current = false
    codeInputRef.current?.focus()
  })
  // Lỗi gửi, dải chặn hay lỗi "Cho xe chờ" vừa hiện: focus dải.
  const bannerKey = confirmError
    ? `error:${confirmError.code}:${confirmError.message}`
    : blocker && draft.step > 0
      ? `blocker:${blocker.code}:${blocker.message}:${holdError?.message ?? ''}`
      : null
  useEffect(() => {
    if (bannerKey) bannerRef.current?.focus()
  }, [bannerKey])

  // --- Thao tác --------------------------------------------------------------------------------------
  function changeDigits(digits: string) {
    setDraft((current) => ({ ...current, digits }))
    setLookupError(null)
    setProblem(null)
    setHeldCode(null)
  }

  const lookupIsBlocked = lookupBlocked({ problem: problem !== null, lookupError: lookupError?.kind ?? null })

  function startLookup(digits: string) {
    setLookingUp(true)
    setLookupError(null)
    setProblem(null)
    setHeldCode(null)
    void resolveVisit(visitCodeOf(digits), false)
  }

  function submitLookup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (lookingUp || lost || lookupIsBlocked || hold.pending || confirm.pending) return
    if (draft.digits === '') {
      setLookupError({ kind: 'required' })
      return
    }
    startLookup(draft.digits)
  }

  /** "Mở lượt" của "Xe đang chờ": điền mã vào ô và tra luôn (mở lượt ở G4). */
  function openFromList(visitCode: string) {
    if (lookingUp || lost || confirm.pending || hold.pending) return
    const digits = visitDigits(visitCode)
    setDraft((current) => ({ ...current, digits }))
    startLookup(digits)
  }

  function runLookupAction(action: GateOutLookupAction) {
    if (action === 'changeLane') void navigate({ to: LANE_PICKER_PATH })
    else nextVisit()
  }

  function runBlockerAction(action: BlockerAction) {
    if (action === 'waitAtLane') submitHold()
    else if (action === 'nextVisit') nextVisit()
    else if (visit) void navigate({ to: '/tra-cuu-container/$number', params: { number: visit.container_number } })
  }

  function selectStep(index: number) {
    if (confirm.pending || hold.pending) return
    setDraft((current) => ({ ...current, step: index }))
  }

  function changeEntry(key: keyof GateOutEntry, value: string, fieldName: GateOutField) {
    setDraft((current) => ({ ...current, [key]: value }))
    setServerErrors((errors) => {
      if (!(fieldName in errors)) return errors
      const next = { ...errors }
      delete next[fieldName]
      return next
    })
    // Sửa dữ liệu sau một lần gửi lỗi: lần gửi sau là một yêu cầu mới, dải lỗi cũ bỏ.
    if (confirm.error) confirm.reset()
  }

  const mode: SealMode = visit ? sealMode(visit.expected_seal || null) : draft.sealText !== '' ? 'single' : 'split'
  const seal = composeSeal(draft, mode)
  const pickup = visit !== null && isPickupKind(visit.kind)
  const chips: Partial<Record<GateOutField, CheckChip>> = visit ? checkChips(draft, seal, visit) : {}
  const problems: Partial<Record<GateOutField, CheckProblem>> = visit ? checkProblems(draft, seal, visit) : {}
  const mismatches = mismatchedFields(chips)

  function continueCheck() {
    if (confirm.pending || hold.pending || blocker) return
    const first = GATE_OUT_FIELDS.find((name) => problems[name] !== undefined)
    if (first) {
      setShowCheckErrors(true)
      document.getElementById(FIELD_IDS[first])?.focus()
      return
    }
    setShowCheckErrors(false)
    if (mismatches.length > 0) {
      document.getElementById(FIELD_IDS[mismatches[0]])?.focus()
      return
    }
    setDraft((current) => ({ ...current, step: 2 }))
  }

  function continuePhotos() {
    if (confirm.pending || blocker || !canLeavePhotos(photoIds) || plate.blocked) return
    setDraft((current) => ({ ...current, step: LAST_STEP }))
  }

  function allowPlate(reason: string | null) {
    plate.allow(reason)
    // Lần gửi sau mang lý do: một yêu cầu mới.
    if (confirm.error && !confirm.pending) confirm.reset()
  }

  function changePhotos(ids: number[]) {
    setPhotoIds(ids)
    writePhotoDraft(username, GATE_OUT_PATH, code, ids)
    // Đổi ảnh sau một lần gửi lỗi (lỗi mạng, thiếu ảnh): lần gửi sau là một yêu cầu mới (photo_ids mới,
    // khóa mới), dải lỗi cũ bỏ.
    if (confirm.error && !confirm.pending) confirm.reset()
  }

  function submitConfirm() {
    // Chưa có hồ sơ (tải lại trang, đang tra lại hoặc tra lại lỗi), hoặc đang bị chặn: chưa gửi.
    if (confirm.pending || hold.pending || lost || visit === null || lookingUp || blocker) return
    if (!canLeaveCheck(draft, seal, visit)) {
      // Nháp không còn khớp (vd. sửa tay): về bước Đối chiếu, không gửi.
      setShowCheckErrors(true)
      setDraft((current) => ({ ...current, step: 1 }))
      return
    }
    if (!canLeavePhotos(photoIds)) {
      // Tải lại trang mà nháp ảnh không còn: về bước Ảnh, không gửi.
      setDraft((current) => ({ ...current, step: 2 }))
      return
    }
    if (plate.phase === 'refused' && plate.reason === null) {
      // Ảnh chưa khớp biển số (vd. sửa biển số sau khi chụp): về bước Ảnh, không gửi.
      setDraft((current) => ({ ...current, step: 2 }))
      return
    }
    setNotice(null)
    if (confirm.retryable) {
      confirm.retry()
      return
    }
    setServerErrors({})
    confirm.run({ code, body: { ...confirmBody(visit.kind, draft, seal, photoIds), ...(plate.reason !== null && { plate_override_reason: plate.reason }) } })
  }

  function submitHold() {
    if (hold.pending || confirm.pending || lost || visit === null || blocker === null) return
    if (hold.retryable) {
      hold.retry()
      return
    }
    hold.run(code)
  }

  /** Bỏ lượt đang làm: xóa nháp form và nháp ảnh của lượt, về bước Mã lượt trống. */
  function resetWizard(finished: string) {
    clearGateOutDraft(username)
    clearPhotoDraft(username, GATE_OUT_PATH, finished)
    queryClient.removeQueries({ queryKey: gateOutKeys.all })
    confirm.reset()
    setDraft(EMPTY_GATE_OUT_DRAFT)
    setVisit(null)
    setPhotoIds([])
    setResult(null)
    setBlocker(null)
    setNotice(null)
    setProblem(null)
    setLookupError(null)
    setServerErrors({})
    setShowCheckErrors(false)
    setHeldCode(null)
  }

  function nextVisit() {
    if (hold.pending || confirm.pending) return
    resetWizard(result?.code ?? code)
    hold.reset()
    focusCodeInput.current = true
  }

  // --- Trình bày ---------------------------------------------------------------------------------------
  const heading = t(SCREENS['/ra-cong'].titleKey)
  // Câu có tham số chọn theo luật (rules.ts trả khóa và tham số dạng chuỗi); khóa vẫn nằm trong file dịch,
  // test đơn vị kiểm từng khóa.
  const translate = t as unknown as (key: string, options?: Record<string, string>) => string
  const frame = { inline: !field, className: field ? undefined : 'rounded-xl bg-panel p-4 sm:p-6' }

  if (result) {
    return (
      <AppShell me={me} heading={heading} width={screenWidth('/ra-cong')}>
        <GateOutSuccessView result={result} field={field} onNext={nextVisit} />
      </AppShell>
    )
  }

  const stepLabels = GATE_IN_STEPS.map((step) => t(STEP_KEYS[step]))
  const positionLabel = (index: number) =>
    t('gateIn.steps.position', { n: index + 1, total: GATE_IN_STEPS.length, label: stepLabels[index] })
  const step = draft.step
  const locked = confirm.pending || hold.pending
  const blockerInfo = blocker && step > 0 && visit ? blockerBanner(blocker.code) : null

  // Một dải mỗi trạng thái, theo thứ tự ưu tiên.
  let banner: ReactNode = null
  if (lost) {
    banner = <Banner variant="warning" data-slot="connection-lost" title={t('gateIn.connectionLost')} />
  } else if (step === 0 && problem) {
    banner = (
      <Banner
        variant="warning"
        data-slot="visit-problem"
        title={problem.message ?? translate(problem.key, problem.params)}
        actions={problem.actions.map((action) => (
          <BannerButton key={action} className="h-12 whitespace-normal" data-action={action} onClick={() => runLookupAction(action)}>
            {t(GATE_OUT_LOOKUP_ACTION_KEYS[action])}
          </BannerButton>
        ))}
      />
    )
  } else if (step === 0 && heldCode) {
    banner = (
      <Banner variant="info" compact field={field} data-slot="held-at-lane">
        {t('gateIn.mismatch.held', { code: heldCode })}
      </Banner>
    )
  } else if (blockerInfo && blocker) {
    const actions = blockerInfo.actions.map((action) => (
      <BannerButton
        key={action}
        className="h-12 whitespace-normal"
        data-action={action}
        aria-disabled={(action === 'waitAtLane' && (hold.pending || lost)) || undefined}
        aria-busy={(action === 'waitAtLane' && hold.pending) || undefined}
        onClick={() => runBlockerAction(action)}
      >
        {action === 'waitAtLane' && hold.pending
          ? t('gateIn.mismatch.holding')
          : action === 'waitAtLane' && hold.retryable
            ? t('gateIn.mismatch.retry')
            : t(BLOCKER_ACTION_KEYS[action])}
      </BannerButton>
    ))
    const children = holdError ? (hold.retryable ? `${t('gateIn.mismatch.holdNetworkError')} ${holdError.message}` : holdError.message) : undefined
    banner = (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant={blockerInfo.variant}
        data-slot="gate-out-blocker"
        data-blocker={blocker.code}
        className="focus-visible:outline-offset-4"
        title={blocker.message}
        actions={actions}
      >
        {children}
      </Banner>
    )
  } else if (confirmError) {
    banner = (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="warning"
        data-slot="confirm-error"
        className="focus-visible:outline-offset-4"
        title={confirm.retryable ? t('gateOut.confirm.networkError') : confirmError.message}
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
  } else if (step > 0 && notice) {
    banner = (
      <Banner variant="info" compact field={field} data-slot="gate-out-notice">
        {notice}
      </Banner>
    )
  }

  const checkMissing = Object.keys(problems).length > 0
  const checkBlocked = visit === null || !canLeaveCheck(draft, seal, visit)
  const photosMissing = !canLeavePhotos(photoIds)
  const photosBlocked = photosMissing || plate.blocked
  // Bước Xác nhận sau khi tải lại trang: chưa tra lại xong hồ sơ thì chưa gửi được.
  const confirmBlocked = visit === null || lookingUp
  const blocked = blockerInfo !== null
  const note =
    step === 0 && lookupIsBlocked ? (
      <BlockedNote>{t('gateIn.lookup.blocked')}</BlockedNote>
    ) : step > 0 && blockerInfo ? (
      <BlockedNote>{t(blockerInfo.blockedKey)}</BlockedNote>
    ) : step === 1 && visit !== null && checkMissing ? (
      <BlockedNote>{t(pickup ? 'gateOut.check.blocked' : 'gateOut.check.blockedDrop')}</BlockedNote>
    ) : step === 1 && visit !== null && mismatches.length > 0 ? (
      <BlockedNote>{t(pickup ? 'gateOut.check.mismatchBlocked' : 'gateOut.check.mismatchBlockedDrop')}</BlockedNote>
    ) : step === 2 && photosBlocked ? (
      <BlockedNote>
        {t(
          photosMissing ? 'gateIn.photos.blocked' : plate.phase === 'checking' ? 'gatePhotos.plate.waiting' : 'gatePhotos.plate.blocked',
        )}
      </BlockedNote>
    ) : step === LAST_STEP && confirmBlocked ? (
      <BlockedNote>{t('gateIn.confirm.loadingVisit')}</BlockedNote>
    ) : undefined

  const primaryClass = field ? undefined : 'w-auto'
  let primary: ReactNode
  if (step === 0) {
    primary = (
      <FieldPrimaryButton
        type="submit"
        form={CODE_FORM_ID}
        pending={lookingUp}
        aria-disabled={lost || lookupIsBlocked || undefined}
        aria-describedby={lookupIsBlocked ? BLOCKED_NOTE_ID : undefined}
        className={primaryClass}
      >
        {lookingUp ? t('gateIn.code.submitting') : t('gateIn.code.submit')}
      </FieldPrimaryButton>
    )
  } else if (step === 1) {
    const continueBlocked = blocked || checkBlocked
    primary = (
      <FieldPrimaryButton
        type="button"
        aria-disabled={continueBlocked || hold.pending || undefined}
        aria-describedby={continueBlocked && note ? BLOCKED_NOTE_ID : undefined}
        onClick={continueCheck}
        className={primaryClass}
      >
        {t('gateIn.check.continue')}
      </FieldPrimaryButton>
    )
  } else if (step === 2) {
    const continueBlocked = blocked || photosBlocked
    primary = (
      <FieldPrimaryButton
        type="button"
        aria-disabled={continueBlocked || undefined}
        aria-describedby={continueBlocked ? BLOCKED_NOTE_ID : undefined}
        onClick={continuePhotos}
        className={primaryClass}
      >
        {t('gateIn.photos.continue')}
      </FieldPrimaryButton>
    )
  } else {
    const confirmHeld = confirmBlocked || blocked
    primary = (
      <FieldPrimaryButton
        type="button"
        data-slot="confirm-gate-out"
        pending={confirm.pending}
        aria-disabled={lost || confirmHeld || hold.pending || undefined}
        aria-describedby={confirmHeld ? BLOCKED_NOTE_ID : undefined}
        onClick={submitConfirm}
        className={primaryClass}
      >
        {confirm.pending ? t('gateIn.waiting.confirming') : t('gateOut.confirm.submit')}
      </FieldPrimaryButton>
    )
  }

  return (
    <AppShell me={me} heading={heading} width={screenWidth('/ra-cong')}>
      <FieldActions {...frame} note={note} primary={primary}>
        <StepIndicator
          steps={stepLabels}
          current={step}
          positionLabel={positionLabel}
          doneLabel={t('gateIn.steps.done')}
          label={t('gateOut.stepsLabel')}
          locked={locked}
          onSelect={selectStep}
        />
        {banner}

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
        {step === 0 && <WaitingList lane={me.lane?.code ?? ''} onOpen={openFromList} busy={lookingUp || lost} />}

        {step === 1 &&
          (visit ? (
            <CheckStep
              visit={visit}
              pickup={pickup}
              draft={draft}
              mode={mode}
              chips={chips}
              errors={checkErrors()}
              readOnly={locked}
              onChange={changeEntry}
            />
          ) : (
            <Skeleton slot="check-skeleton" />
          ))}

        {step === 2 && <PhotoStep key={code} visitCode={code} photoIds={photoIds} onChange={changePhotos} />}
        {step === 2 && <PlateCheckPanel key={`bien-so-${code}`} gate={{ ...plate, allow: allowPlate }} field={field} />}

        {step === LAST_STEP &&
          (visit === null || lookingUp ? (
            <Skeleton slot="summary-skeleton" />
          ) : (
            <Summary
              code={code}
              pickup={pickup}
              container={pickup ? (draft.container ? formatContainerNumber(draft.container) : '') : visit.container_number_display}
              seal={seal}
              plate={draft.plate}
              photos={photoIds.length}
              plateOverride={plate.phase === 'refused' ? plate.reason : null}
            />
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

  function checkErrors(): Partial<Record<GateOutField, string>> {
    const errors: Partial<Record<GateOutField, string>> = { ...serverErrors }
    if (!showCheckErrors) return errors
    for (const name of GATE_OUT_FIELDS) {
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

function Skeleton({ slot }: { slot: string }) {
  return (
    <div aria-hidden="true" data-slot={slot} className="flex flex-col gap-3">
      <div className="h-20 rounded-lg bg-mist" />
      <div className="h-12 rounded-md bg-mist" />
      <div className="h-12 rounded-md bg-mist" />
    </div>
  )
}

interface CheckStepProps {
  visit: GateOutStatusOut
  /** Xe lấy hàng: thêm số container và seal; xe hạ hàng chỉ biển số. */
  pickup: boolean
  draft: GateOutDraft
  mode: SealMode
  chips: Partial<Record<GateOutField, CheckChip>>
  errors: Partial<Record<GateOutField, string>>
  readOnly: boolean
  onChange: (key: keyof GateOutEntry, value: string, field: GateOutField) => void
}

/** Bước Đối chiếu: hồ sơ rồi các ô GATE đọc trên xe, mỗi ô kèm chip "Khớp" hay lệch. */
function CheckStep({ visit, pickup, draft, mode, chips, errors, readOnly, onChange }: CheckStepProps) {
  const { t } = useTranslation()
  const sealErrorId = `${FIELD_IDS.seal_no}-loi`

  return (
    <div className="flex flex-col gap-5">
      <VisitProfile visit={visit} />

      <div className="flex flex-col items-start gap-2">
        <InputField
          id={FIELD_IDS.plate_no}
          className="w-full"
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
        <FieldChip state={chips.plate_no} slot="plate" mismatchLabel={t('gateOut.check.plateMismatch')} />
      </div>

      {pickup && (
        <>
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
            <FieldChip state={chips.container_number} slot="container" mismatchLabel={t('gateIn.mismatch.containerChip')} />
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
              {errors.seal_no && (
                <p id={sealErrorId} className="label-field font-medium text-pretty break-words text-destructive">
                  {errors.seal_no}
                </p>
              )}
              <FieldChip state={chips.seal_no} slot="seal" mismatchLabel={t('gateIn.mismatch.sealChip')} />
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
              <FieldChip state={chips.seal_no} slot="seal" mismatchLabel={t('gateIn.mismatch.sealChip')} />
            </div>
          )}
          {visit.expected_seal === '' && (
            <p data-slot="no-expected-seal" className="label-field text-pretty text-slate">
              {t('gateOut.check.noExpectedSeal')}
            </p>
          )}
        </>
      )}
    </div>
  )
}

/** Chip cạnh ô: "Khớp" (success) hay lệch (warning); chưa so được thì không có chip. */
function FieldChip({ state, slot, mismatchLabel }: { state: CheckChip | undefined; slot: string; mismatchLabel: string }) {
  const { t } = useTranslation()
  if (state === undefined) return null
  return state === 'match' ? (
    <Chip variant="success" size="field" data-slot={`match-${slot}`}>
      {t('gateIn.check.match')}
    </Chip>
  ) : (
    <Chip variant="warning" size="field" data-slot={`mismatch-${slot}`}>
      {mismatchLabel}
    </Chip>
  )
}

interface SummaryProps {
  code: string
  /** Xe lấy hàng: số container và seal đã đối chiếu; xe hạ hàng: số container của giao dịch, không seal. */
  pickup: boolean
  container: string
  seal: string
  plate: string
  photos: number
  /** Lý do cho qua khi ảnh chưa khớp biển số (null: ảnh khớp). */
  plateOverride: string | null
}

/** Bước Xác nhận: tóm tắt những gì sẽ gửi. */
function Summary({ code, pickup, container, seal, plate, photos, plateOverride }: SummaryProps) {
  const { t } = useTranslation()
  const dash = '—'
  const rows: { key: string; label: string; value: string; mono?: boolean }[] = [
    { key: 'code', label: t('gateIn.confirm.code'), value: code, mono: true },
    { key: 'container', label: t('gateIn.confirm.container'), value: container || dash, mono: true },
    ...(pickup ? [{ key: 'seal', label: t('gateIn.confirm.seal'), value: seal || t('gateIn.confirm.noSeal'), mono: seal !== '' }] : []),
    { key: 'plate', label: t('gateIn.confirm.plate'), value: plate.trim() || dash },
    { key: 'photos', label: t('gateIn.confirm.photos'), value: t('gateIn.confirm.photoCount', { count: photos }) },
  ]

  return (
    <section aria-labelledby="g4-tom-tat" className="flex flex-col gap-2">
      <h3 id="g4-tom-tat" className="label-field text-slate">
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
      {plateOverride && (
        <p data-slot="plate-override-line" className="body-field text-pretty break-words text-ink">
          {t('gatePhotos.plate.allowed', { reason: plateOverride })}
        </p>
      )}
    </section>
  )
}
