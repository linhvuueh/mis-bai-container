import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { undoGateIn, type GateInStatusOut, type TruckVisitOut } from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { FieldActions, FieldExceptionButton, FieldPrimaryButton } from '@/components/ui/field-actions'
import { InputField } from '@/components/ui/input-field'
import { hasReason } from '@/components/ui/reason-field'
import { StepIndicator } from '@/components/ui/step-indicator'
import {
  clearGateInDraft,
  EMPTY_GATE_IN_DRAFT,
  isBlankGateInDraft,
  readGateInDraft,
  writeGateInDraft,
  type GateInDraft,
} from '@/features/gate-in/draft'
import {
  g3Dismissed,
  g3Expired,
  g3Failed,
  g3Primary,
  g3Sending,
  g3Shown,
  gateUndoAnnouncement,
  nextStartsCooling,
  reopenedDraft,
  type G3UndoState,
} from '@/features/gate-in/gate-in-undo'
import {
  checkMismatch,
  heldBanner,
  lookupBanner,
  lookupBlocked,
  LOOKUP_ACTION_KEYS,
  mismatchBanner,
  mismatchBlocks,
  sealOverridden,
  sealOverrideToSend,
  type CheckMismatch,
  type LookupAction,
} from '@/features/gate-in/lane-errors'
import {
  confirmCall,
  fetchTruckVisit,
  gateInKeys,
  gateInStatusFn,
  holdCall,
  type ConfirmVars,
  type HoldVars,
} from '@/features/gate-in/queries'
import {
  canLeaveCheck,
  canLeavePhotos,
  CHECK_FIELDS,
  checkProblems,
  composeSeal,
  confirmBody,
  containerMatches,
  fallbackHintAfterMs,
  GATE_IN_PATH,
  GATE_IN_STEPS,
  gateInFastPoll,
  isPickupKind,
  LAST_STEP,
  plateInput,
  sealMatches,
  sealMode,
  sealNumberInput,
  sealPrefixInput,
  sealTextInput,
  serverCheckErrors,
  stagePhase,
  statusErrorOutcome,
  STEP_KEYS,
  visitCodeOf,
  visitDigits,
  visitOutcome,
  waitingKey,
  type CheckEntry,
  type CheckField,
  type SealMode,
  type VisitProblem,
} from '@/features/gate-in/rules'
import { SuccessView } from '@/features/gate-in/success-view'
import { VisitCodeField } from '@/features/gate-in/visit-code-field'
import { VisitSummary } from '@/features/gate-in/visit-summary'
import { WaitingList } from '@/features/gate-in/waiting-list'
import { OverrideForm } from '@/features/gate-lane/override-form'
import { LANE_PICKER_PATH, laneAllowsScreen } from '@/features/gate-lane/rules'
import { clearPhotoDraft, readPhotoDraft, writePhotoDraft } from '@/features/gate-photos/draft'
import { PhotoStep } from '@/features/gate-photos/photo-step'
import { PlateCheckPanel } from '@/features/gate-photos/plate-check'
import { PLATE_OVERRIDE_FIELD } from '@/features/gate-photos/rules'
import { usePlateGate } from '@/features/gate-photos/use-plate-gate'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { isRetryable, useAction } from '@/lib/actions'
import { useConnection } from '@/lib/connection'
import { formatContainerNumber } from '@/lib/container-number'
import { ErrorCode, toApiError } from '@/lib/errors'
import { formatTime } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { setPolledQueryData, usePolledQuery } from '@/lib/polled-query'
import { loginTarget } from '@/lib/session'
import { offerLive, offerRemaining, showsRetry, UNDO_COOLDOWN_MS } from '@/lib/undo-offer'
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
// - Ảnh: `PhotoStep` (story 5.3B) với `key={mã lượt}`, id ảnh trong nháp ảnh. "Tiếp tục" cần ≥ 1 ảnh, và một
//   ảnh cho thấy đúng biển số đã nhập hoặc một lý do cho qua (gate-photos/plate-check.tsx).
// - Xác nhận: tóm tắt; "Xác nhận gate-in" qua `useAction` (Idempotency-Key mỗi lần bấm). Mạng/5xx/quá giờ:
//   dải cảnh báo kèm "Thử lại" (cùng khóa). 409/422: dải cảnh báo với câu của máy chủ, lỗi `fields` gắn vào
//   ô ở bước Đối chiếu; dữ liệu giữ nguyên. Mất kết nối (`useConnection`): khóa nút, dải "Mất kết nối, đang
//   thử lại".
// - Chờ kết quả: phản hồi 200 của xác nhận là dữ liệu đầu; hỏi lặp GET …/gate-in qua `usePolledQuery` mỗi 1
//   giây trong 30 giây kể từ lúc xác nhận, rồi 3 giây. Nút "Đang xác nhận…" tới hạn job (meta), sau đó (hoặc khi
//   `stage = FALLBACK`) "Đang dùng luật dự phòng…". Bốn bước bị khóa. `PLACED`: G3 (success-view.tsx) ngay
//   trong route này. `NO_FEASIBLE_SLOT`: về bước Xác nhận, mở khóa, `banner-blocked` "Không còn ô hợp lệ
//   trong khu xuất…"; bấm lại là lần gửi mới (khóa mới).
// - Nháp (draft.ts): mã lượt, bước, các ô Đối chiếu, cờ đã xác nhận. Tải lại trang thì khôi phục (tra lại
//   lượt để có hồ sơ); đã xác nhận thì hỏi lặp tiếp. "Lượt xe tiếp theo" ở G3 xóa nháp form và nháp ảnh,
//   về bước 1, focus ô mã lượt.
//
// Lỗi ở làn cổng (story 5.5 phần B; UX-DR47, UX-DR28; luật thuần ở lane-errors.ts):
// - Mã lượt: lượt không gate-in được thì một dải theo bảng "Lỗi ở làn cổng" (chưa duyệt: cảnh báo kèm
//   "Mở Chờ duyệt"; bị từ chối: dải chặn kèm lý do; đã gate-in: giờ và làn vào, kèm "Xem lượt"; đã
//   gate-out: kèm "Xem lượt"), luôn có "Lượt xe tiếp theo". "Xem lượt" mở khối chỉ đọc ngay trên màn
//   (visit-summary.tsx). Có lỗi tra lượt (dải trên, hoặc mã không có) thì "Tra mã lượt" `aria-disabled`
//   kèm "Sửa mã lượt để tra lại." tới khi mã đổi.
// - Mã lượt còn có vùng "Xe đang chờ" (waiting-list.tsx, poll 3 giây): "Mở lượt" điền mã và tra luôn.
// - Đối chiếu: bấm "Tiếp tục" mà container (hợp lệ) hoặc seal khác hồ sơ thì không đi tiếp: dải cảnh báo
//   kèm chip "Sai số container"/"Sai seal" cạnh ô; "Tiếp tục" `aria-disabled` kèm lý do. Lối ra: sửa ô
//   (dải tính lại ngay), "Cho xe chờ" (nút ngoại lệ, POST …/hold qua `useAction`; xong thì xóa nháp, về
//   Mã lượt, dải info "Đã cho … chờ", danh sách tải lại), "Gỡ cảnh báo" (chỉ khi chỉ seal lệch: ô lý do
//   ngay dưới dải; xác nhận thì lý do vào nháp, dải thành info gọn, "Tiếp tục" đi được; bước Xác nhận ghi
//   "Gỡ cảnh báo sai seal: …" và gửi `seal_override_reason`; sửa ô seal thì bỏ lý do).
//
// Xe lấy hàng (story 5.7 phần B; UX-DR47, UX-DR50; IMPORT_PICKUP, EMPTY_PICKUP): cùng 4 bước. Đối chiếu
// chỉ có biển số và tên tài xế (xe vào rỗng: không ô số container, seal, không đối chiếu lệch, không "Gỡ
// cảnh báo"); hồ sơ và bước Xác nhận vẫn hiện số container của giao dịch để GATE đối chiếu với tài xế.
// Body xác nhận chỉ biển số, tài xế, ảnh (rules.ts `confirmBody`). Kết quả:
// - `PLACED`: G3 lấy hàng (success-view.tsx).
// - `HELD` (container chưa đủ điều kiện giao): ở lại bước Xác nhận, dừng hỏi lặp, dữ liệu nhập giữ nguyên,
//   `banner-blocked` "Bị giữ · …" kèm "Cho xe chờ" (phía máy khách: lần thử HELD đã mở lúc xác nhận; về
//   bước Mã lượt, dải info "Đã cho … chờ", danh sách "Xe đang chờ" tải lại) và "Mở container" (G5). Nút
//   chính `aria-disabled` kèm lý do khi dải hiện; mở lại lượt rồi xác nhận là xác nhận lại.
//
// Hoàn tác "Xác nhận gate-in" (story 5.11 phần B; UX-DR36; luật thuần ở gate-in-undo.ts, phần chung với
// cabin 4.11 ở src/lib/undo-offer.ts): G3 (`GateInResult`, gắn mới mỗi lần G3 hiện) giữ lời mời (mã lượt,
// hạn = lúc G3 hiện + `gate_undo_seconds` của /api/meta; meta chưa về thì không có nút). Trong hạn, nút
// "Hoàn tác" ở chỗ "Lượt xe tiếp theo" (1 giây đầu khóa; mất kết nối `aria-disabled` kèm dòng lý do; hết hạn
// thì "Lượt xe tiếp theo" quay lại, khóa 1 giây). Hạn kiểm lại lúc bấm và khi trang hiện lại. Gửi
// POST /api/truck-visits/{code}/undo qua `useAction` (Idempotency-Key). Được: về G2 bước Xác nhận của chính
// lượt đó, không gọi `resetWizard` (nháp form và nháp ảnh giữ nguyên, chưa xác nhận), nhận lượt APPROVED từ
// response, bỏ dữ liệu trạng thái gate-in cũ, câu `aria-live` "Đã hoàn tác gate-in lượt LX-…. Sửa và xác
// nhận lại.", focus tiêu đề bước. Lỗi: dải `banner-blocked` ngay trên khối G3 kèm câu máy chủ và "Đóng";
// máy chủ đã kết luận (409 UNDO_NOT_ALLOWED, 403 …) thì lời mời kết thúc, G3 giữ "Đã gate-in"; mạng/5xx có
// "Thử lại" cùng key tới hết hạn (nút "Hoàn tác" lúc đó cũng gửi lại cùng key). Máy tính: cùng nút tại chỗ
// (không toast) `[GIẢ ĐỊNH — cần người dùng xác nhận]`.
//
// Chỉ làm được ở làn IN (`laneAllowsScreen`): làn OUT hay chưa có làn mà mở /vao-cong bằng URL thì
// chỉ thấy một `banner-warning` "Chọn làn IN để gate-in ở màn này." kèm "Đổi
// làn" (tới /chon-lan), không có trình 4 bước. Trên máy tính (≥ 1024px): cùng các bước, hàng nút trong trang (`FieldActions inline`).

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

/** /vao-cong khi không ở làn IN: một dải cảnh báo kèm "Đổi làn" (chưa có làn: "Chọn làn trực"), không tra lượt, không tải ảnh. */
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
            {t(me.lane ? 'gateLane.change' : 'shell.screens.chon-lan')}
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
  const [problem, setProblem] = useState<{ problem: VisitProblem; visit: TruckVisitOut } | null>(null)
  /** Khối "Xem lượt" của dải tra lượt đang mở. */
  const [viewing, setViewing] = useState(false)
  /** Đã bấm "Tiếp tục" khi lệch hồ sơ: dải lệch và chip hiện (tính lại theo ô). */
  const [mismatchShown, setMismatchShown] = useState(false)
  /** Khối lý do "Gỡ cảnh báo" đang mở, và chữ đang gõ (chưa xác nhận). */
  const [overrideOpen, setOverrideOpen] = useState(false)
  const [overrideText, setOverrideText] = useState('')
  /** Mã lượt vừa "Cho xe chờ": dải info ở bước Mã lượt. */
  const [heldCode, setHeldCode] = useState<string | null>(null)
  const [serverErrors, setServerErrors] = useState<Partial<Record<CheckField, string>>>({})
  const [showCheckErrors, setShowCheckErrors] = useState(false)
  const [noSlot, setNoSlot] = useState(false)
  /** Xe lấy hàng bị giữ (`stage = HELD`): dải "Bị giữ" ở bước Xác nhận. */
  const [held, setHeld] = useState(false)
  const [result, setResult] = useState<GateInStatusOut | null>(null)
  /** Lần dữ liệu trạng thái đã xử lý (mỗi bản dữ liệu mới của vòng hỏi lặp xử lý một lần). */
  const [handled, setHandled] = useState<GateInStatusOut | null>(null)
  /** Giờ xác nhận mà mốc hạn job "Đang dùng luật dự phòng…" đã tới (-1: không rõ giờ xác nhận). */
  const [fallbackDueFor, setFallbackDueFor] = useState<number | null>(null)
  /** Câu `aria-live` sau khi hoàn tác gate-in (`seq` đổi để câu giống lần trước vẫn được đọc). */
  const [undoNotice, setUndoNotice] = useState<{ text: string; seq: number } | null>(null)

  const mounted = useRef(true)
  const draftRef = useRef(draft)
  const visitRef = useRef(visit)
  const bannerRef = useRef<HTMLDivElement>(null)
  const stepHeadingRef = useRef<HTMLHeadingElement>(null)
  const codeInputRef = useRef<HTMLInputElement>(null)
  const focusCodeInput = useRef(false)
  /** Dải lệch (hoặc dải "đã gỡ cảnh báo") vừa hiện do người dùng bấm: focus dải sau lần render. */
  const focusCheckBanner = useRef(false)
  const viewButtonRef = useRef<HTMLButtonElement>(null)
  const focusViewButton = useRef(false)
  /** Vừa hoàn tác gate-in: focus tiêu đề bước Xác nhận sau lần render. */
  const focusStepHeading = useRef(false)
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
    else if (phase === 'noSlot' || phase === 'held') {
      if (phase === 'noSlot') setNoSlot(true)
      else setHeld(true)
      setDraft((current) => ({ ...current, step: LAST_STEP, confirmed: false, confirmedAt: null }))
    }
  }
  // Lần đọc đầu (sau khi tải lại trang) báo lượt chưa từng xác nhận hay không còn: bỏ cờ đã xác nhận.
  // Lượt vừa bị Điều độ đóng (retro Epic 5 A5): thôi chờ, về bước Mã lượt với dải chặn "đã đóng".
  const statusError = waiting && status.error ? toApiError(status.error) : null
  const statusOutcome = statusError ? statusErrorOutcome(statusError) : null
  if (statusOutcome === 'closed' && visit !== null) {
    setProblem({ problem: 'closed', visit: { ...visit, status: 'CLOSED' } })
    setVisit(null)
    setViewing(false)
    setDraft((current) => ({ ...current, step: 0, confirmed: false, confirmedAt: null }))
  } else if (statusOutcome === 'notStarted' || statusOutcome === 'notFound') {
    const notFound = statusOutcome === 'notFound'
    setDraft((current) => ({ ...current, step: notFound ? 0 : LAST_STEP, confirmed: false, confirmedAt: null }))
  }

  // So biển số trên ảnh với biển số đã nhập, từ bước Ảnh trở đi.
  const plate = usePlateGate({
    username,
    route: GATE_IN_PATH,
    visitCode: code,
    plateNo: draft.plate,
    photoIds,
    active: visit !== null && draft.step >= 2 && result === null,
  })
  const connection = useConnection({
    stale: waiting && status.stale,
    onReconnect: () => {
      if (waiting) status.refresh()
    },
  })
  const lost = connection.lost

  // Mốc hạn job SINGLE (meta) kể từ lúc xác nhận: chữ chờ đổi sang "Đang dùng luật dự phòng…". Chưa có
  // meta thì không hẹn giờ; `stage = FALLBACK` của máy chủ vẫn đổi chữ.
  const meta = useQuery({ ...metaQuery, retry: true }).data
  const hintAfterMs = fallbackHintAfterMs(meta?.job_deadline_single_seconds)
  useEffect(() => {
    if (!waiting || hintAfterMs === null) return
    const at = draft.confirmedAt
    const delay = at === null ? 0 : Math.max(0, at + hintAfterMs - Date.now())
    const timer = window.setTimeout(() => setFallbackDueFor(at ?? -1), delay)
    return () => window.clearTimeout(timer)
  }, [waiting, draft.confirmedAt, hintAfterMs])
  const fallbackDue = waiting && hintAfterMs !== null && fallbackDueFor === (draft.confirmedAt ?? -1)
  const waitingText = t(waitingKey(fallbackDue ? hintAfterMs : 0, status.data?.stage ?? null, hintAfterMs))

  // --- Xác nhận --------------------------------------------------------------------------------------
  const confirm = useAction((vars: ConfirmVars, options) => confirmCall(vars, options), {
    locked: lost,
    onSuccess: (reply, vars) => {
      // Phản hồi 200 đã là trạng thái gate-in: dữ liệu đầu của vòng hỏi lặp.
      setPolledQueryData(queryClient, gateInKeys.status(vars.code), reply)
      const phase = stagePhase(reply.stage)
      if (phase === 'noSlot' || phase === 'held') {
        // Pha cuối mà không vào cổng: không đặt cờ đã xác nhận, nên không hỏi lặp.
        setHandled(reply)
        if (phase === 'noSlot') setNoSlot(true)
        else setHeld(true)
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
      if (error.code === ErrorCode.PLATE_NOT_VERIFIED) {
        // Máy chủ so lại và không nhận ảnh: về bước Ảnh với đúng câu của máy chủ.
        setDraft((current) => ({ ...current, step: 2 }))
        plate.refuse(error.message)
      }
      if (PLATE_OVERRIDE_FIELD in error.fields) {
        // Lý do cho qua không được nhận (vd. có biển số): bỏ, về bước Ảnh chọn lại.
        setDraft((current) => ({ ...current, step: 2 }))
        plate.allow(null)
      }
    },
  })
  const confirmError = confirm.error && confirm.error.status !== 401 ? confirm.error : null

  // --- Cho xe chờ ------------------------------------------------------------------------------------
  const hold = useAction((vars: HoldVars, options) => holdCall(vars, options), {
    locked: lost,
    onSuccess: (_reply, vars) => {
      resetWizard(vars.code)
      setHeldCode(vars.code)
      // Nút "Cho xe chờ" vừa biến mất: focus về ô mã lượt.
      focusCodeInput.current = true
      void queryClient.invalidateQueries({ queryKey: gateInKeys.waitingAll })
    },
    onError: (error) => {
      if (error.status === 401) void navigate(loginTarget(router.state.location))
    },
  })
  const holdError = hold.error && hold.error.status !== 401 ? hold.error : null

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
      setProblem({ problem: outcome.problem, visit: found })
      setViewing(false)
      setDraft((draftNow) => ({ ...draftNow, step: 0, confirmed: false, confirmedAt: null }))
      return
    }
    const same = visitRef.current?.code === found.code
    setVisit(found)
    setProblem(null)
    setLookupError(null)
    // Mở lại lượt (tra lại, kể cả cùng mã): lần xác nhận sau là xác nhận lại, máy chủ đánh giá lại.
    if (!restore) setHeld(false)
    if (!same) {
      setPhotoIds(readPhotoDraft(username, GATE_IN_PATH, found.code))
      setMismatchShown(false)
      setOverrideOpen(false)
      setOverrideText('')
      if (!restore) {
        setServerErrors({})
        setShowCheckErrors(false)
        setNoSlot(false)
        confirm.reset()
        hold.reset()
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
  // Vừa hoàn tác gate-in: bước không đổi (vẫn Xác nhận) nên effect trên không chạy; focus tiêu đề bước.
  useEffect(() => {
    if (!focusStepHeading.current || result !== null) return
    focusStepHeading.current = false
    stepHeadingRef.current?.focus()
  })
  // "Lượt xe tiếp theo": focus ô mã lượt (sau focus tiêu đề ở trên).
  useEffect(() => {
    if (!focusCodeInput.current || result !== null || draft.step !== 0) return
    focusCodeInput.current = false
    codeInputRef.current?.focus()
  })
  // Lỗi gửi, "không còn ô" hay "Bị giữ" vừa hiện: focus dải.
  const bannerKey = confirmError ? `error:${confirmError.code}:${confirmError.message}` : noSlot ? 'no-slot' : held ? 'held' : null
  useEffect(() => {
    if (bannerKey) bannerRef.current?.focus()
  }, [bannerKey])
  // Dải lệch vừa hiện (bấm "Tiếp tục"), dải "đã gỡ cảnh báo" vừa thay, hay lỗi "Cho xe chờ": focus dải.
  // Không theo dõi đổi chữ của dải trong lúc gõ (dải tính lại theo ô, không được cướp focus khỏi ô).
  useEffect(() => {
    if (!focusCheckBanner.current) return
    focusCheckBanner.current = false
    bannerRef.current?.focus()
  })
  const holdErrorKey = holdError ? `${holdError.code}:${holdError.message}` : null
  useEffect(() => {
    if (holdErrorKey) bannerRef.current?.focus()
  }, [holdErrorKey])
  // Đóng "Xem lượt": focus về nút "Xem lượt".
  useEffect(() => {
    if (!focusViewButton.current || viewing) return
    focusViewButton.current = false
    viewButtonRef.current?.focus()
  })

  // --- Thao tác --------------------------------------------------------------------------------------
  function changeDigits(digits: string) {
    setDraft((current) => ({ ...current, digits }))
    setLookupError(null)
    setProblem(null)
    setViewing(false)
    setHeldCode(null)
  }

  const lookupIsBlocked = lookupBlocked({ problem: problem !== null, lookupError: lookupError?.kind ?? null })

  function startLookup(digits: string) {
    setLookingUp(true)
    setLookupError(null)
    setProblem(null)
    setViewing(false)
    setHeldCode(null)
    void resolveVisit(visitCodeOf(digits), false)
  }

  function submitLookup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (lookingUp || lost || lookupIsBlocked) return
    if (draft.digits === '') {
      setLookupError({ kind: 'required' })
      return
    }
    startLookup(draft.digits)
  }

  /** "Mở lượt" của "Xe đang chờ": điền mã vào ô và tra luôn. */
  function openFromList(visitCode: string) {
    if (lookingUp || lost || waiting || confirm.pending) return
    const digits = visitDigits(visitCode)
    setDraft((current) => ({ ...current, digits }))
    startLookup(digits)
  }

  function runLookupAction(action: LookupAction) {
    if (action === 'openPending') void navigate({ to: '/cho-duyet' })
    else if (action === 'viewVisit') {
      if (viewing) focusViewButton.current = true
      setViewing((open) => !open)
    } else nextVisit()
  }

  function closeVisitSummary() {
    focusViewButton.current = true
    setViewing(false)
  }

  function selectStep(index: number) {
    if (waiting || confirm.pending) return
    setDraft((current) => ({ ...current, step: index }))
  }

  function changeEntry(key: keyof CheckEntry, value: string, fieldName: CheckField) {
    // Sửa ô seal sau khi đã gỡ cảnh báo sai seal: lý do đã lưu không còn đúng với seal mới.
    setDraft((current) => ({ ...current, [key]: value, ...(fieldName === 'seal_no' ? { sealOverrideReason: null } : {}) }))
    // Lý do đã gỡ (kể cả khôi phục từ nháp, chưa bấm "Tiếp tục") vừa bị bỏ: dải lệch hiện lại ngay.
    if (fieldName === 'seal_no' && draft.sealOverrideReason !== null) setMismatchShown(true)
    // Sửa ô container khi khối "Gỡ cảnh báo" đang mở: đóng khối (lệch có thể đổi loại, khối không được
    // gắn lại và cướp focus khỏi ô đang gõ).
    if (fieldName === 'container_number' && overrideOpen) {
      setOverrideOpen(false)
      setOverrideText('')
    }
    setServerErrors((errors) => {
      if (!(fieldName in errors)) return errors
      const next = { ...errors }
      delete next[fieldName]
      return next
    })
    // Sửa dữ liệu sau một lần gửi lỗi: lần gửi sau là một yêu cầu mới, dải lỗi cũ bỏ.
    if (confirm.error && !confirm.pending) confirm.reset()
    // Sửa ô sau lỗi "Cho xe chờ": lần bấm sau là một yêu cầu mới, câu lỗi cũ bỏ.
    if (hold.error) hold.reset()
  }

  function continueCheck() {
    if (waiting || confirm.pending || hold.pending) return
    const problems = checkProblems(draft, pickup)
    const first = CHECK_FIELDS.find((name) => problems[name] !== undefined)
    if (first) {
      setShowCheckErrors(true)
      document.getElementById(FIELD_IDS[first])?.focus()
      return
    }
    setShowCheckErrors(false)
    if (mismatchBlocked) {
      // Lệch hồ sơ: không đi tiếp; dải lệch, chip cạnh ô, lối ra (sửa ô, cho xe chờ, gỡ cảnh báo).
      setMismatchShown(true)
      focusCheckBanner.current = true
      return
    }
    setDraft((current) => ({ ...current, step: 2 }))
  }

  function openOverride() {
    if (hold.pending) return
    setOverrideText('')
    setOverrideOpen((open) => !open)
  }

  function cancelOverride() {
    setOverrideOpen(false)
    setOverrideText('')
    focusCheckBanner.current = true
  }

  function confirmOverride() {
    if (!hasReason(overrideText)) return
    const reason = overrideText.trim()
    setDraft((current) => ({ ...current, sealOverrideReason: reason }))
    setOverrideOpen(false)
    setOverrideText('')
    focusCheckBanner.current = true
  }

  function submitHold() {
    if (hold.pending || confirm.pending || waiting || lost || visit === null || mismatch === null) return
    if (hold.retryable) {
      hold.retry()
      return
    }
    hold.run({ code, body: { container_number: draft.container, seal_no: seal === '' ? null : seal } })
  }

  function continuePhotos() {
    if (waiting || confirm.pending || !canLeavePhotos(photoIds) || plate.blocked) return
    setDraft((current) => ({ ...current, step: LAST_STEP }))
  }

  function allowPlate(reason: string | null) {
    plate.allow(reason)
    // Lần gửi sau mang lý do: một yêu cầu mới.
    if (confirm.error && !confirm.pending) confirm.reset()
  }

  function changePhotos(ids: number[]) {
    setPhotoIds(ids)
    writePhotoDraft(username, GATE_IN_PATH, code, ids)
    // Đổi ảnh sau một lần gửi lỗi: lần gửi sau là một yêu cầu mới (photo_ids mới, khóa mới), dải lỗi cũ bỏ.
    if (confirm.error && !confirm.pending) confirm.reset()
  }

  const mode: SealMode = visit ? sealMode(visit.transaction.seal_no) : draft.sealText !== '' ? 'single' : 'split'
  const seal = composeSeal(draft, mode)
  // Lượt lấy hàng: xe vào rỗng, không đối chiếu số container và seal.
  const pickup = visit !== null && isPickupKind(visit.transaction.kind)
  const mismatch: CheckMismatch | null =
    visit && !pickup ? checkMismatch({ container: draft.container, seal }, visit.transaction) : null
  const overridden = sealOverridden(mismatch, draft.sealOverrideReason)
  const mismatchBlocked = mismatchBlocks(mismatch, draft.sealOverrideReason)

  function submitConfirm() {
    // Chưa có hồ sơ (tải lại trang, đang tra lại hoặc tra lại lỗi): chưa biết dạng seal, lượt có thể đã
    // không còn hợp lệ.
    if (confirm.pending || waiting || lost || visit === null || lookingUp || held) return
    if (mismatchBlocked) {
      // Nháp đã lệch hồ sơ (vd. sửa tay): về bước Đối chiếu với dải lệch, không gửi.
      setMismatchShown(true)
      focusCheckBanner.current = true
      setDraft((current) => ({ ...current, step: 1 }))
      return
    }
    if (plate.phase === 'refused' && plate.reason === null) {
      // Ảnh chưa khớp biển số (vd. sửa biển số sau khi chụp): về bước Ảnh, không gửi.
      setDraft((current) => ({ ...current, step: 2 }))
      return
    }
    setNoSlot(false)
    setUndoNotice(null)
    if (confirm.retryable) {
      confirm.retry()
      return
    }
    setServerErrors({})
    confirm.run({
      code,
      body: {
        ...confirmBody(visit.transaction.kind, draft, seal, photoIds, sealOverrideToSend(mismatch, draft.sealOverrideReason)),
        ...(plate.reason !== null && { plate_override_reason: plate.reason }),
      },
    })
  }

  /** "Cho xe chờ" của dải "Bị giữ": không gọi API (lần thử HELD đã mở lúc xác nhận). Về bước Mã lượt cho
   *  xe kế tiếp, dải info "Đã cho … chờ", danh sách "Xe đang chờ" tải lại ngay. */
  function waitAtLane() {
    const heldVisit = code
    resetWizard(heldVisit)
    hold.reset()
    setHeldCode(heldVisit)
    focusCodeInput.current = true
    void queryClient.invalidateQueries({ queryKey: gateInKeys.waitingAll })
  }

  /** "Mở container" của dải "Bị giữ": G5 với số container của giao dịch. */
  function openHeldContainer() {
    if (visit === null) return
    void navigate({ to: '/tra-cuu-container/$number', params: heldBanner(visit.transaction.container_number).containerParams })
  }

  /** Bỏ lượt đang làm: xóa nháp form và nháp ảnh của lượt, về bước Mã lượt trống. */
  function resetWizard(finished: string) {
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
    setHeld(false)
    setProblem(null)
    setViewing(false)
    setLookupError(null)
    setServerErrors({})
    setShowCheckErrors(false)
    setMismatchShown(false)
    setOverrideOpen(false)
    setOverrideText('')
    setHeldCode(null)
    setUndoNotice(null)
  }

  /** Hoàn tác gate-in được (story 5.11 phần B): về G2 bước Xác nhận của chính lượt đó. Không gọi
   *  `resetWizard`: nháp form và nháp ảnh giữ nguyên để GATE sửa rồi xác nhận lại. */
  function reopenAfterUndo(reopened: TruckVisitOut, visitCode: string) {
    queryClient.removeQueries({ queryKey: gateInKeys.status(visitCode) })
    queryClient.setQueryData(gateInKeys.visit(visitCode), reopened)
    confirm.reset()
    // acceptVisit đọc nháp qua ref: đặt ngay bản chưa xác nhận.
    draftRef.current = reopenedDraft(draftRef.current)
    setDraft(reopenedDraft)
    setResult(null)
    setHandled(null)
    setNoSlot(false)
    setHeld(false)
    setFallbackDueFor(null)
    setServerErrors({})
    // Nhận lượt APPROVED qua đường nhận lượt hiện có, giữ nháp (`restore`).
    acceptVisit(reopened, true)
    const sentence = gateUndoAnnouncement(visitCode)
    setUndoNotice((previous) => ({ text: t(sentence.key, sentence.values), seq: (previous?.seq ?? 0) + 1 }))
    focusStepHeading.current = true
  }

  function nextVisit() {
    resetWizard(result?.code ?? code)
    hold.reset()
    focusCodeInput.current = true
  }

  // --- Trình bày ---------------------------------------------------------------------------------------
  const heading = t(SCREENS['/vao-cong'].titleKey)
  // Câu có tham số chọn theo luật (lane-errors.ts trả khóa và tham số dạng chuỗi); khóa vẫn nằm trong
  // file dịch, test đơn vị kiểm từng khóa.
  const translate = t as unknown as (key: string, options?: Record<string, string>) => string
  const frame = { inline: !field, className: field ? undefined : 'rounded-xl bg-panel p-4 sm:p-6' }
  // Câu sau khi hoàn tác: cùng vị trí (con đầu của AppShell) ở G3 và G2, để vùng `aria-live` có sẵn trước khi
  // câu vào.
  const undoLive = (
    <p aria-live="polite" data-slot="gate-undo-announcement" className="sr-only">
      {undoNotice && <span key={undoNotice.seq}>{undoNotice.text}</span>}
    </p>
  )

  if (result) {
    return (
      <AppShell me={me} heading={heading} width={screenWidth('/vao-cong')}>
        {undoLive}
        <GateInResult
          key={result.code}
          result={result}
          field={field}
          lost={lost}
          undoSeconds={meta?.gate_undo_seconds}
          onNext={nextVisit}
          onUndone={reopenAfterUndo}
        />
      </AppShell>
    )
  }

  const stepLabels = GATE_IN_STEPS.map((step) => t(STEP_KEYS[step]))
  const positionLabel = (index: number) =>
    t('gateIn.steps.position', { n: index + 1, total: GATE_IN_STEPS.length, label: stepLabels[index] })
  const step = draft.step
  const locked = waiting || confirm.pending || hold.pending
  // Dải lệch ở bước Đối chiếu: sau khi bấm "Tiếp tục" khi lệch, hoặc khi đã gỡ cảnh báo sai seal (kể cả
  // sau khi tải lại trang).
  const showMismatch = step === 1 && visit !== null && mismatch !== null && (mismatchShown || overridden)
  const mismatchInfo = showMismatch && visit && mismatch ? mismatchBanner(mismatch, visit.transaction) : null
  const mismatchHoldsContinue = showMismatch && mismatchBlocked

  // Dải "Bị giữ" của xe lấy hàng (câu, hành động, lý do nút chính chờ).
  const heldInfo = held && visit ? heldBanner(visit.transaction.container_number) : null

  // Một dải mỗi trạng thái, theo thứ tự ưu tiên.
  let banner: ReactNode = null
  if (lost) {
    banner = <Banner variant="warning" data-slot="connection-lost" title={t('gateIn.connectionLost')} />
  } else if (step === 0 && problem) {
    const info = lookupBanner(problem.problem, problem.visit, formatTime)
    const actions = info.actions.map((action) => (
      <BannerButton
        key={action}
        ref={action === 'viewVisit' ? viewButtonRef : undefined}
        className="h-12 whitespace-normal"
        data-action={action}
        aria-expanded={action === 'viewVisit' ? viewing : undefined}
        onClick={() => runLookupAction(action)}
      >
        {t(LOOKUP_ACTION_KEYS[action])}
      </BannerButton>
    ))
    banner =
      info.variant === 'blocked' ? (
        <Banner variant="blocked" data-slot="visit-problem" title={translate(info.key, info.params)} actions={actions} />
      ) : (
        <Banner variant="warning" data-slot="visit-problem" title={translate(info.key, info.params)} actions={actions} />
      )
  } else if (step === 0 && heldCode) {
    banner = (
      <Banner variant="info" compact field={field} data-slot="held-at-lane">
        {t('gateIn.mismatch.held', { code: heldCode })}
      </Banner>
    )
  } else if (showMismatch && mismatchInfo) {
    banner = overridden ? (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="info"
        compact
        field={field}
        data-slot="seal-overridden"
        className="focus-visible:outline-offset-4"
      >
        {t('gateIn.mismatch.overridden')}
      </Banner>
    ) : (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant="warning"
        data-slot="check-mismatch"
        data-mismatch={mismatch ?? undefined}
        className="focus-visible:outline-offset-4"
        title={translate(mismatchInfo.key, mismatchInfo.params)}
        actions={
          hold.retryable || mismatchInfo.actions.includes('override') ? (
            <>
              {hold.retryable && (
                <BannerButton className="h-12" aria-disabled={hold.pending || lost || undefined} onClick={submitHold}>
                  {t('gateIn.mismatch.retry')}
                </BannerButton>
              )}
              {mismatchInfo.actions.includes('override') && (
                <BannerButton className="h-12" data-action="override" aria-expanded={overrideOpen} onClick={openOverride}>
                  {t('gateIn.mismatch.override')}
                </BannerButton>
              )}
            </>
          ) : undefined
        }
      >
        {holdError ? (hold.retryable ? `${t('gateIn.mismatch.holdNetworkError')} ${holdError.message}` : holdError.message) : undefined}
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
  } else if (heldInfo && step === LAST_STEP) {
    const info = heldInfo
    banner = (
      <Banner
        ref={bannerRef}
        tabIndex={-1}
        variant={info.variant}
        data-slot="pickup-held"
        className="focus-visible:outline-offset-4"
        title={t(info.key)}
        actions={info.actions.map((action) => (
          <BannerButton
            key={action}
            className="h-12 whitespace-normal"
            data-action={action}
            onClick={action === 'waitAtLane' ? waitAtLane : openHeldContainer}
          >
            {t(info.actionKeys[action])}
          </BannerButton>
        ))}
      />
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

  const checkBlocked = !canLeaveCheck(draft, pickup)
  const photosMissing = !canLeavePhotos(photoIds)
  const photosBlocked = photosMissing || plate.blocked
  // Bước Xác nhận sau khi tải lại trang: chưa tra lại xong hồ sơ thì chưa gửi được.
  const confirmBlocked = !waiting && (visit === null || lookingUp)
  // Dải "Bị giữ" đang hiện: nút chính chờ (cho xe chờ, hoặc mở lại lượt để xác nhận lại).
  const heldBlocks = heldInfo !== null && !waiting
  const note =
    step === 0 && lookupIsBlocked ? (
      <BlockedNote>{t('gateIn.lookup.blocked')}</BlockedNote>
    ) : step === 1 && checkBlocked ? (
      <BlockedNote>{t(pickup ? 'gateIn.check.blockedPickup' : 'gateIn.check.blocked')}</BlockedNote>
    ) : step === 1 && mismatchHoldsContinue && mismatchInfo ? (
      <BlockedNote>{t(mismatchInfo.blockedKey)}</BlockedNote>
    ) : step === 2 && photosBlocked ? (
      <BlockedNote>
        {t(
          photosMissing ? 'gateIn.photos.blocked' : plate.phase === 'checking' ? 'gatePhotos.plate.waiting' : 'gatePhotos.plate.blocked',
        )}
      </BlockedNote>
    ) : step === LAST_STEP && confirmBlocked ? (
      <BlockedNote>{t('gateIn.confirm.loadingVisit')}</BlockedNote>
    ) : step === LAST_STEP && heldBlocks && heldInfo ? (
      <BlockedNote>{t(heldInfo.blockedKey)}</BlockedNote>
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
    const continueBlocked = checkBlocked || mismatchHoldsContinue
    primary = (
      <FieldPrimaryButton
        type="button"
        aria-disabled={continueBlocked || hold.pending || undefined}
        aria-describedby={continueBlocked ? BLOCKED_NOTE_ID : undefined}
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
        aria-disabled={lost || confirmBlocked || heldBlocks || undefined}
        aria-describedby={confirmBlocked || heldBlocks ? BLOCKED_NOTE_ID : undefined}
        onClick={submitConfirm}
        className={primaryClass}
      >
        {waiting ? waitingText : confirm.pending ? t('gateIn.waiting.confirming') : t('gateIn.confirm.submit')}
      </FieldPrimaryButton>
    )
  }

  // "Cho xe chờ": nút ngoại lệ khi dải lệch đang chặn (cả sai container và sai seal).
  const exception =
    mismatchHoldsContinue && mismatchInfo?.actions.includes('hold') ? (
      <FieldExceptionButton
        type="button"
        data-slot="hold-at-lane"
        pending={hold.pending}
        aria-disabled={lost || undefined}
        onClick={submitHold}
        className={field ? undefined : 'w-auto'}
      >
        {hold.pending ? t('gateIn.mismatch.holding') : t('gateIn.mismatch.hold')}
      </FieldExceptionButton>
    ) : undefined

  return (
    <AppShell me={me} heading={heading} width={screenWidth('/vao-cong')}>
      {undoLive}
      <FieldActions {...frame} note={note} primary={primary} exception={exception}>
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
        {step === 0 && problem && viewing && <VisitSummary visit={problem.visit} onClose={closeVisitSummary} />}
        {showMismatch && !overridden && mismatch === 'seal' && overrideOpen && (
          <OverrideForm
            slot="seal-override"
            label={t('gateIn.mismatch.overrideFormLabel')}
            presets="sealOverride"
            placeholder={t('gateIn.mismatch.overridePlaceholder')}
            confirmLabel={t('gateIn.mismatch.overrideConfirm')}
            cancelLabel={t('gateIn.mismatch.overrideCancel')}
            value={overrideText}
            onChange={setOverrideText}
            onConfirm={confirmOverride}
            onCancel={cancelOverride}
            field={field}
          />
        )}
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
        {step === 0 && <WaitingList lane={me.lane?.code ?? ''} onOpen={openFromList} busy={lookingUp || lost} />}

        {step === 1 &&
          (visit ? (
            <CheckStep
              visit={visit}
              pickup={pickup}
              draft={draft}
              mode={mode}
              errors={checkErrors(draft, serverErrors, showCheckErrors)}
              readOnly={locked}
              onChange={changeEntry}
              mismatchChip={showMismatch && mismatchInfo ? { field: mismatch === 'container' ? 'container' : 'seal', label: t(mismatchInfo.chipKey) } : null}
            />
          ) : (
            <div aria-hidden="true" data-slot="check-skeleton" className="flex flex-col gap-3">
              <div className="h-20 rounded-lg bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
            </div>
          ))}

        {step === 2 && <PhotoStep key={code} visitCode={code} photoIds={photoIds} onChange={changePhotos} />}
        {step === 2 && <PlateCheckPanel key={`bien-so-${code}`} gate={{ ...plate, allow: allowPlate }} field={field} />}

        {step === LAST_STEP &&
          (confirmBlocked ? (
            <div aria-hidden="true" data-slot="summary-skeleton" className="flex flex-col gap-3">
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
              <div className="h-12 rounded-md bg-mist" />
            </div>
          ) : (
            <Summary
              code={code}
              pickup={pickup}
              container={pickup && visit ? visit.transaction.container_number : draft.container}
              seal={seal}
              plate={draft.plate}
              driver={draft.driver}
              photos={photoIds.length}
              plateOverride={plate.phase === 'refused' ? plate.reason : null}
              sealOverride={sealOverrideToSend(mismatch, draft.sealOverrideReason)}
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

  function checkErrors(
    entry: GateInDraft,
    server: Partial<Record<CheckField, string>>,
    showClient: boolean,
  ): Partial<Record<CheckField, string>> {
    const errors: Partial<Record<CheckField, string>> = { ...server }
    if (!showClient) return errors
    const problems = checkProblems(entry, pickup)
    for (const name of CHECK_FIELDS) {
      const kind = problems[name]
      if (kind && errors[name] === undefined) errors[name] = t(kind === 'required' ? 'gateIn.check.required' : 'gateIn.check.containerInvalid')
    }
    return errors
  }
}

interface GateInResultProps {
  result: GateInStatusOut
  field: boolean
  lost: boolean
  /** `gate_undo_seconds` của /api/meta; chưa về thì không có nút "Hoàn tác". */
  undoSeconds: number | undefined
  onNext: () => void
  /** Máy chủ đã hoàn tác: lượt APPROVED trong response, mã lượt. */
  onUndone: (visit: TruckVisitOut, code: string) => void
}

/** G3 kèm nút "Hoàn tác" (story 5.11 phần B). Gắn mới mỗi lần G3 hiện, nên lời mời tính từ lúc G3 hiện và
 *  mất khi rời G3 ("Lượt xe tiếp theo", hoàn tác được). Chuyển trạng thái ở gate-in-undo.ts. */
function GateInResult({ result, field, lost, undoSeconds, onNext, onUndone }: GateInResultProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const [undo, setUndo] = useState<G3UndoState>(() => g3Shown(result, undoSeconds, Date.now()))
  // 1 giây khóa ngay khi nút "Hoàn tác" hiện (chạm đúp "Xác nhận gate-in" không hoàn tác nhầm).
  const [undoCooling, setUndoCooling] = useState(() => undo.offer !== null)
  const [nextCooling, setNextCooling] = useState(false)

  const action = useAction((code: string, options) => undoGateIn({ path: { code }, ...options }), {
    // Mất kết nối: không gửi, không xếp hàng.
    locked: lost,
    onSuccess: (visit, code) => onUndone(visit, code),
    onError: (error, code) => {
      if (error.status === 401) void navigate(loginTarget(router.state.location))
      setUndo((state) => g3Failed(state, error, isRetryable(error), code))
    },
  })
  const pending = action.pending
  const offer = undo.offer

  // Hết hạn: bỏ lời mời đúng lúc đó (đang gửi thì chờ máy chủ trả lời).
  useEffect(() => {
    if (offer === null || pending) return
    const timer = window.setTimeout(
      () => setUndo((state) => (state.offer === offer ? { ...state, offer: null } : state)),
      offerRemaining(offer, Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [offer, pending])
  // Hẹn giờ có thể bị trình duyệt hoãn (máy khóa, tab nền): trang hiện lại hay có focus lại thì xét hạn ngay.
  useEffect(() => {
    if (offer === null || pending) return
    const check = () => setUndo((state) => g3Expired(state, Date.now()))
    const onVisibility = () => {
      if (document.visibilityState === 'visible') check()
    }
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('focus', check)
    window.addEventListener('pageshow', check)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('focus', check)
      window.removeEventListener('pageshow', check)
    }
  }, [offer, pending])
  useEffect(() => {
    if (!undoCooling) return
    const timer = window.setTimeout(() => setUndoCooling(false), UNDO_COOLDOWN_MS)
    return () => window.clearTimeout(timer)
  }, [undoCooling])
  useEffect(() => {
    if (!nextCooling) return
    const timer = window.setTimeout(() => setNextCooling(false), UNDO_COOLDOWN_MS)
    return () => window.clearTimeout(timer)
  }, [nextCooling])

  const primary = g3Primary(undo, { sending: pending, offline: lost, cooling: undoCooling, nextCooling })
  // "Lượt xe tiếp theo" vừa quay lại chỗ nút "Hoàn tác": khóa 1 giây (điều chỉnh ngay lúc render).
  const [shownKind, setShownKind] = useState(primary.kind)
  if (shownKind !== primary.kind) {
    setShownKind(primary.kind)
    if (nextStartsCooling(shownKind, primary.kind)) setNextCooling(true)
  }
  // "Thử lại" của dải: lần lỗi mạng/5xx khi nút "Hoàn tác" còn hiện. (Component gắn theo một lượt, nên lần gửi
  // lỗi đang giữ luôn là của lời mời này.)
  const failure = undo.failure
  const canRetry = showsRetry(failure, primary.kind === 'undo')

  /** Quá hạn (hẹn giờ chưa kịp chạy): bỏ lời mời, trả false (không gửi). */
  function stillLive(): boolean {
    const now = Date.now()
    if (offerLive(offer, now)) return true
    setUndo((state) => g3Expired(state, now))
    return false
  }

  function pressUndo() {
    if (lost || offer === null || pending || primary.kind !== 'undo' || primary.button.blocked !== null) return
    if (!stillLive()) return
    // Lần trước lỗi mạng/5xx (kể cả khi dải đã "Đóng"): gửi lại cùng key, để lần trước nếu đã tới máy chủ thì
    // nhận lại đúng phản hồi đó chứ không bị 409.
    if (action.retryable) {
      action.retry()
      return
    }
    setUndo(g3Sending)
    action.run(offer.code)
  }

  function retryUndo() {
    if (lost || pending || !canRetry || !action.retryable) return
    if (!stillLive()) return
    action.retry()
  }

  const alert = failure ? (
    <Banner
      variant="blocked"
      data-slot="gate-undo-error"
      title={t('gateIn.undo.failed', { code: failure.code })}
      actions={
        <>
          {canRetry && (
            <BannerButton
              className="h-12"
              data-slot="gate-undo-retry"
              aria-disabled={lost || pending || undefined}
              aria-busy={pending || undefined}
              onClick={retryUndo}
            >
              {pending ? t('gateIn.undo.retrying') : t('gateIn.undo.retry')}
            </BannerButton>
          )}
          <BannerButton className="h-12" data-slot="gate-undo-dismiss" onClick={() => setUndo(g3Dismissed)}>
            {t('gateIn.undo.dismiss')}
          </BannerButton>
        </>
      }
    >
      {failure.message}
    </Banner>
  ) : undefined

  return (
    <SuccessView result={result} field={field} onNext={onNext} primary={primary} onUndo={pressUndo} lost={lost} alert={alert} />
  )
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
  /** Lượt lấy hàng: chỉ biển số và tên tài xế (xe vào rỗng); hồ sơ vẫn hiện số container. */
  pickup: boolean
  draft: GateInDraft
  mode: SealMode
  errors: Partial<Record<CheckField, string>>
  readOnly: boolean
  onChange: (key: keyof CheckEntry, value: string, field: CheckField) => void
  /** Chip cảnh báo cạnh ô lệch hồ sơ ("Sai số container"/"Sai seal"), khi dải lệch đang hiện. */
  mismatchChip: { field: 'container' | 'seal'; label: string } | null
}

/** Bước Đối chiếu: hồ sơ (loại, số container, seal) rồi các ô GATE đọc trên xe. Lượt lấy hàng: hồ sơ (loại,
 *  số container), biển số và tên tài xế; không ô số container, seal, không chip khớp/lệch. */
function CheckStep({ visit, pickup, draft, mode, errors, readOnly, onChange, mismatchChip }: CheckStepProps) {
  const { t } = useTranslation()
  const transaction = visit.transaction
  const containerOk = containerMatches(draft.container, transaction.container_number)
  const sealOk = sealMatches(composeSeal(draft, mode), transaction.seal_no)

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
          {!pickup && (
            <div className="flex flex-wrap items-baseline justify-between gap-x-4">
              <dt className="label-field text-slate">{t('gateIn.check.dossierSeal')}</dt>
              <dd data-slot="dossier-seal" className="body-field font-mono break-words text-ink">
                {transaction.seal_no ?? t('gateIn.check.noSeal')}
              </dd>
            </div>
          )}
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

      {!pickup && (
        <ContainerAndSeal
          draft={draft}
          mode={mode}
          errors={errors}
          readOnly={readOnly}
          onChange={onChange}
          mismatchChip={mismatchChip}
          containerOk={containerOk}
          sealOk={sealOk}
        />
      )}
    </div>
  )
}

interface ContainerAndSealProps extends Omit<CheckStepProps, 'visit' | 'pickup'> {
  containerOk: boolean
  sealOk: boolean
}

/** Ô số container và seal của lượt hạ hàng, kèm chip "Khớp" hay chip lệch. */
function ContainerAndSeal({ draft, mode, errors, readOnly, onChange, mismatchChip, containerOk, sealOk }: ContainerAndSealProps) {
  const { t } = useTranslation()
  const sealErrorId = `${FIELD_IDS.seal_no}-loi`

  return (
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
        {containerOk && <MatchChip slot="match-container" />}
        {mismatchChip?.field === 'container' && <MismatchChip slot="mismatch-container" label={mismatchChip.label} />}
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
          {mismatchChip?.field === 'seal' && <MismatchChip slot="mismatch-seal" label={mismatchChip.label} />}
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
          {mismatchChip?.field === 'seal' && <MismatchChip slot="mismatch-seal" label={mismatchChip.label} />}
        </div>
      )}
    </>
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

function MismatchChip({ slot, label }: { slot: string; label: string }) {
  return (
    <Chip variant="warning" size="field" data-slot={slot}>
      {label}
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
  /** Lượt lấy hàng: số container là của giao dịch, không có dòng seal. */
  pickup: boolean
  container: string
  seal: string
  plate: string
  driver: string
  photos: number
  /** Lý do gỡ cảnh báo sai seal sẽ gửi kèm (null: không gỡ). */
  sealOverride: string | null
  /** Lý do cho qua khi ảnh chưa khớp biển số (null: ảnh khớp). */
  plateOverride: string | null
}

/** Bước Xác nhận: tóm tắt những gì sẽ gửi. Lượt lấy hàng: số container của giao dịch (để GATE đối chiếu
 *  với tài xế), không có seal. */
function Summary({ code, pickup, container, seal, plate, driver, photos, sealOverride, plateOverride }: SummaryProps) {
  const { t } = useTranslation()
  const dash = '—'
  const rows: { key: string; label: string; value: string; mono?: boolean }[] = [
    { key: 'code', label: t('gateIn.confirm.code'), value: code, mono: true },
    { key: 'container', label: t('gateIn.confirm.container'), value: container ? formatContainerNumber(container) : dash, mono: true },
    ...(pickup ? [] : [{ key: 'seal', label: t('gateIn.confirm.seal'), value: seal || t('gateIn.confirm.noSeal'), mono: seal !== '' }]),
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
      {sealOverride && (
        <p data-slot="seal-override-line" className="body-field text-pretty break-words text-ink">
          {t('gateIn.confirm.sealOverride', { reason: sealOverride })}
        </p>
      )}
      {plateOverride && (
        <p data-slot="plate-override-line" className="body-field text-pretty break-words text-ink">
          {t('gatePhotos.plate.allowed', { reason: plateOverride })}
        </p>
      )}
    </section>
  )
}
