import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { Camera, ImageIcon, OctagonX } from 'lucide-react'
import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'

import type { GatePhotoListOut, GatePhotoOut, PhotoSource } from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { LoadError } from '@/components/ui/load-error'
import {
  gatePhotoKeys,
  gatePhotosQuery,
  removePhoto,
  uploadPhoto,
  withoutPhoto,
  withPhoto,
  type UploadVars,
} from '@/features/gate-photos/queries'
import {
  applyUpload,
  cameraOutcome,
  fileProblem,
  keepExisting,
  photoAltParams,
  photoFileUrl,
  retakeParams,
  sourceFor,
  type CameraOutcome,
} from '@/features/gate-photos/rules'
import { megabytes } from '@/features/imports/rules'
import { useAction } from '@/lib/actions'
import { formatDecimal } from '@/lib/format'
import { metaQuery } from '@/lib/meta'
import { loginTarget } from '@/lib/session'

// Bước Ảnh dùng chung của màn GATE (story 5.3 phần B; FR-07; EXPERIENCE.md UJ-2 bước 4, "Lỗi ở làn
// cổng" dòng camera, Câu hỏi mở 15). Bề mặt: Màn GATE · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo
// DESIGN.md. Câu hỏi chính: lượt này đã có ảnh chưa, ảnh nào? Chưa gắn vào route: G2 (story 5.4) và G4
// (story 5.8) đặt thành phần này vào bước "Ảnh" và giữ id ảnh trong nháp (src/features/gate-photos/draft.ts).
//
// - Chụp: `<input type="file" accept="image/*" capture="environment">` ẩn, mở bằng nút "Chụp ảnh" /
//   "Chụp thêm ảnh" (nguồn CAMERA). Thư viện: input không có `capture` (nguồn LIBRARY).
// - Khi hiện, thăm dò camera bằng `getUserMedia({ video: { facingMode: 'environment' } })` rồi dừng
//   mọi track ngay. Không mở được: một dải cảnh báo (dải duy nhất của thành phần) kèm "Thử lại" (thăm
//   dò lại) và "Chọn ảnh từ thư viện"; nút chụp ẩn, "Chụp lại" mở thư viện.
// - Máy tính (trình duyệt không có `capture`, `canCapture`): không thăm dò camera, không có dải; nút là
//   "Chọn ảnh" / "Chọn thêm ảnh" / "Đổi ảnh 1", mở hộp chọn file và ghi nguồn LIBRARY.
// - Mỗi lần chọn file là một lần gửi `useAction` (key riêng), tải lên ngay. File lớn hơn
//   `gate_photo_max_bytes` (GET /api/meta) báo lỗi ngay, không gửi. Lỗi mạng/5xx có "Thử lại" gửi lại
//   đúng request; lỗi khác hiện câu của máy chủ; 401 về đăng nhập.
// - Ảnh thu nhỏ đọc GET /api/gate/photos/{id}/file (cookie phiên; người tải xem ảnh nháp của mình thì
//   không ghi nhật ký), `alt` "Ảnh 1 · LX-0457 · 10:37", nút "Chụp lại ảnh 1" ngay dưới. Chụp lại: tải
//   ảnh mới, ảnh mới chiếm vị trí ảnh cũ, rồi xóa ảnh cũ (lỗi xóa bỏ qua: ảnh nháp tự dọn sau 24 giờ).
// - Khi hiện, đọc GET /api/gate/truck-visits/{code}/photos để lấy `captured_at` và bỏ id không còn
//   trên máy chủ (ảnh nháp đã bị dọn), chỉ theo danh sách vừa đọc trong lần hiện này. Ảnh tải lên/xóa
//   được ghi vào cache của danh sách. Chưa nạp được danh sách (hoặc lỗi) thì chưa cho chụp. Mọi thay đổi
//   danh sách báo qua `onChange(ids)`; tải lên xong đọc "Đã thêm ảnh N" / "Đã chụp lại ảnh N" qua một
//   vùng `aria-live`.
// - "Thử lại" của dải camera giữ dải (và giữ nút chụp ẩn) trong lúc thăm dò lại.

interface PhotoStepProps {
  /** Mã lượt `LX-` đang làm. */
  visitCode: string
  /** Id ảnh theo thứ tự hiện (từ nháp). */
  photoIds: readonly number[]
  /** Danh sách id mới mỗi khi thêm, chụp lại hoặc bỏ ảnh không còn trên máy chủ. */
  onChange: (ids: number[]) => void
}

/** Ô chọn file có mở thẳng camera được không: chỉ trình duyệt điện thoại, máy tính bảng có `capture`. */
function canCapture(): boolean {
  return typeof HTMLInputElement !== 'undefined' && 'capture' in HTMLInputElement.prototype
}

/** Thăm dò camera sau một lần xin quyền; lấy được luồng thì dừng ngay mọi track. */
async function probeCamera(): Promise<CameraOutcome> {
  if (!canCapture()) return 'file'
  const media = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices
  if (!media || typeof media.getUserMedia !== 'function') return cameraOutcome(null, false)
  try {
    const stream = await media.getUserMedia({ video: { facingMode: 'environment' } })
    for (const track of stream.getTracks()) track.stop()
    return cameraOutcome(null, true)
  } catch (error) {
    return cameraOutcome(error ?? 'unknown', true)
  }
}

export function PhotoStep({ visitCode, photoIds, onChange }: PhotoStepProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const photos = useQuery(gatePhotosQuery(visitCode))
  const meta = useQuery({ ...metaQuery, retry: true })
  const maxBytes = meta.data?.gate_photo_max_bytes

  /** Kết quả lần thăm dò camera gần nhất; null khi lần đầu chưa xong. */
  const [camera, setCamera] = useState<CameraOutcome | null>(null)
  /** Đang thăm dò lại sau "Thử lại": dải và trạng thái cũ giữ nguyên tới khi có kết quả. */
  const [rechecking, setRechecking] = useState(false)
  const [probe, setProbe] = useState(0)
  /** Ảnh tải lên trong lần hiện này (phản hồi 201), cộng với danh sách của máy chủ để biết id nào còn. */
  const [uploaded, setUploaded] = useState<GatePhotoOut[]>([])
  /** Ảnh được chụp lại của lần gửi đang chạy hoặc vừa lỗi (null: thêm ảnh). */
  const [target, setTarget] = useState<number | null>(null)
  const [tooLarge, setTooLarge] = useState(false)
  /** Câu của vùng `aria-live` sau khi tải lên xong ("Đã thêm ảnh 2", "Đã chụp lại ảnh 1"). */
  const [announcement, setAnnouncement] = useState('')

  const cameraRef = useRef<HTMLInputElement>(null)
  const libraryRef = useRef<HTMLInputElement>(null)
  /** Ảnh sắp được thay của lần mở hộp chọn file hiện tại (null: thêm ảnh). */
  const pickRef = useRef<number | null>(null)
  /** Danh sách id và callback mới nhất cho callback của lần gửi và effect lọc (render lúc bấm có thể đã cũ). */
  const idsRef = useRef(photoIds)
  const onChangeRef = useRef(onChange)
  useEffect(() => {
    idsRef.current = photoIds
    onChangeRef.current = onChange
  })

  useEffect(() => {
    let alive = true
    void probeCamera().then((outcome) => {
      if (!alive) return
      setCamera(outcome)
      setRechecking(false)
    })
    return () => {
      alive = false
    }
  }, [probe])

  // Ảnh biết được: danh sách của máy chủ (khi đã đọc xong) và ảnh vừa tải lên trong lần hiện này.
  const known = new Map<number, GatePhotoOut>()
  for (const photo of photos.data?.items ?? []) known.set(photo.id, photo)
  for (const photo of uploaded) known.set(photo.id, photo)
  const loaded = photos.data !== undefined
  /** Danh sách đã nạp, không lỗi: mới cho chụp (không thì ảnh tải lên không hiện ra được). */
  const ready = loaded && !photos.error
  const visible = loaded ? keepExisting(photoIds, known.keys()) : []
  /** Danh sách vừa đọc từ máy chủ trong lần hiện này (không phải bản cũ trong cache). */
  const settled = photos.isFetchedAfterMount && !photos.isFetching && !photos.error

  // Nháp còn id không có trên máy chủ (ảnh nháp đã bị dọn): báo danh sách đã lọc. Chỉ lọc theo danh
  // sách vừa đọc, không theo bản cache của lần hiện trước.
  useEffect(() => {
    if (!settled || !photos.data) return
    const ids = new Set<number>(photos.data.items.map((photo) => photo.id))
    for (const photo of uploaded) ids.add(photo.id)
    const kept = keepExisting(photoIds, ids)
    if (kept.length !== photoIds.length) onChangeRef.current(kept)
  }, [settled, photos.data, uploaded, photoIds])

  const upload = useAction((vars: UploadVars, options) => uploadPhoto(vars, options), {
    onSuccess: (photo, vars) => {
      const key = gatePhotoKeys.list(vars.code)
      setUploaded((current) => [...current, photo])
      queryClient.setQueryData<GatePhotoListOut>(key, (list) => withPhoto(list, photo))
      const next = applyUpload(idsRef.current, photo.id, vars.replaces)
      onChangeRef.current(next.ids)
      const n = next.ids.indexOf(photo.id) + 1
      setAnnouncement(t(next.removed !== null ? 'gatePhotos.retaken' : 'gatePhotos.added', { n }))
      const removed = next.removed
      if (removed !== null) {
        queryClient.setQueryData<GatePhotoListOut>(key, (list) => withoutPhoto(list, removed))
        void removePhoto(removed).catch(() => undefined)
      }
    },
    onError: (error) => {
      if (error.status === 401) void navigate(loginTarget(router.state.location))
    },
  })

  const cameraBlocked = camera === 'unavailable'
  const fromFile = camera === 'file'
  const busy = upload.pending || !ready

  /** Mở hộp chọn: camera (nếu mở được) hoặc thư viện. `replaces`: ảnh được chụp lại. */
  function pick(replaces: number | null, input: 'camera' | 'library') {
    if (busy) return
    pickRef.current = replaces
    const element = input === 'camera' && camera === 'ok' ? cameraRef.current : libraryRef.current
    element?.click()
  }

  function chosen(event: ChangeEvent<HTMLInputElement>, source: PhotoSource) {
    const file = event.currentTarget.files?.[0] ?? null
    // Chọn lại cùng một file vẫn báo đổi.
    event.currentTarget.value = ''
    if (!file || busy) return
    const replaces = pickRef.current
    setTarget(replaces)
    if (fileProblem(file.size, maxBytes) === 'too_large') {
      upload.reset()
      setTooLarge(true)
      return
    }
    setTooLarge(false)
    upload.run({ code: visitCode, file, source, replaces })
  }

  function retryCamera() {
    if (rechecking) return
    setRechecking(true)
    setProbe((n) => n + 1)
  }

  const addPending = upload.pending && target === null

  return (
    <div data-slot="photo-step" className="flex min-w-0 flex-col gap-4">
      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        tabIndex={-1}
        aria-hidden="true"
        className="sr-only"
        onChange={(event) => chosen(event, sourceFor('camera'))}
      />
      <input
        ref={libraryRef}
        type="file"
        accept="image/*"
        tabIndex={-1}
        aria-hidden="true"
        className="sr-only"
        onChange={(event) => chosen(event, sourceFor('library'))}
      />

      <p className="body-field text-pretty text-slate">{t(fromFile ? 'gatePhotos.file.hint' : 'gatePhotos.hint')}</p>

      {cameraBlocked && (
        <Banner
          variant="warning"
          data-slot="camera-banner"
          actions={
            <>
              <BannerButton
                className="h-12"
                aria-disabled={rechecking || undefined}
                aria-busy={rechecking || undefined}
                onClick={retryCamera}
              >
                {t('gatePhotos.camera.retry')}
              </BannerButton>
              <BannerButton
                className="h-12"
                aria-disabled={busy || undefined}
                onClick={() => pick(null, 'library')}
              >
                <ImageIcon aria-hidden="true" />
                {t('gatePhotos.camera.library')}
              </BannerButton>
            </>
          }
        >
          {t('gatePhotos.camera.unavailable')}
        </Banner>
      )}

      {photos.error ? (
        <LoadError
          message={t('gatePhotos.loadError')}
          error={photos.error}
          retrying={photos.isFetching}
          onRetry={() => void photos.refetch()}
          field
        />
      ) : !loaded ? (
        photoIds.length > 0 && (
          <div aria-hidden="true" data-slot="photo-skeleton" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {photoIds.map((id) => (
              <div key={id} className="aspect-[4/3] rounded-lg bg-mist" />
            ))}
          </div>
        )
      ) : (
        (visible.length > 0 || addPending) && (
          <ul aria-label={t('gatePhotos.listLabel')} data-slot="photo-list" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {visible.map((id, index) => {
              const photo = known.get(id)
              if (!photo) return null
              const replacing = upload.pending && target === id
              return (
                <li key={id} className="flex min-w-0 flex-col gap-2">
                  <div className="relative">
                    <img
                      src={photoFileUrl(id)}
                      alt={t('gatePhotos.alt', photoAltParams(index, visitCode, photo.captured_at))}
                      className="aspect-[4/3] w-full rounded-lg border border-line bg-mist object-cover"
                    />
                    {photo.source === 'LIBRARY' && (
                      <span className="label-field absolute bottom-2 left-2 rounded-md bg-panel px-2 py-1 text-ink">
                        {t('gatePhotos.fromLibrary')}
                      </span>
                    )}
                  </div>
                  <Button
                    variant="secondary"
                    size="field"
                    pending={replacing}
                    aria-disabled={(busy && !replacing) || undefined}
                    onClick={() => pick(id, 'camera')}
                    className="px-2"
                  >
                    {replacing ? t('gatePhotos.uploading') : t(fromFile ? 'gatePhotos.file.replace' : 'gatePhotos.retake', retakeParams(index))}
                  </Button>
                </li>
              )
            })}
            {addPending && (
              <li aria-hidden="true" data-slot="photo-uploading">
                <div className="aspect-[4/3] rounded-lg bg-mist" />
              </li>
            )}
          </ul>
        )
      )}

      <UploadError
        tooLargeMb={tooLarge && maxBytes !== undefined ? formatDecimal(megabytes(maxBytes)) : null}
        message={upload.error && upload.error.status !== 401 ? upload.error.message : null}
        retryable={upload.retryable}
        onRetry={upload.retry}
      />

      {!cameraBlocked && (
        <Button
          variant="secondary"
          size="field"
          pending={addPending}
          aria-disabled={(busy && !addPending) || undefined}
          onClick={() => pick(null, 'camera')}
        >
          {fromFile ? <ImageIcon aria-hidden="true" /> : <Camera aria-hidden="true" />}
          {addPending
            ? t('gatePhotos.uploading')
            : visible.length > 0
              ? t(fromFile ? 'gatePhotos.file.chooseMore' : 'gatePhotos.captureMore')
              : t(fromFile ? 'gatePhotos.file.choose' : 'gatePhotos.capture')}
        </Button>
      )}

      <p aria-live="polite" data-slot="photo-announce" className="sr-only">
        {announcement}
      </p>
    </div>
  )
}

/** Lỗi của lần tải gần nhất: quá dung lượng (không gửi), hoặc câu của máy chủ / lỗi mạng, kèm "Thử
 *  lại" khi gửi lại được (mạng, 5xx). Không phải dải: thành phần chỉ có một dải (camera). */
function UploadError({
  tooLargeMb,
  message,
  retryable,
  onRetry,
}: {
  tooLargeMb: string | null
  message: string | null
  retryable: boolean
  onRetry: () => void
}) {
  const { t } = useTranslation()
  if (tooLargeMb === null && message === null) return null

  return (
    <div role="alert" data-slot="photo-error" className="flex flex-col items-stretch gap-3">
      <div className="flex flex-col gap-1">
        <p className="body-field flex items-start gap-2 font-semibold text-destructive">
          <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
          <span>{tooLargeMb !== null ? t('gatePhotos.tooLarge', { mb: tooLargeMb }) : t('gatePhotos.uploadError')}</span>
        </p>
        {tooLargeMb === null && message !== null && (
          <p className="label-field text-pretty break-words text-slate">{message}</p>
        )}
      </div>
      {tooLargeMb === null && retryable && (
        <Button type="button" variant="secondary" size="field" onClick={onRetry}>
          {t('gatePhotos.retry')}
        </Button>
      )}
    </div>
  )
}
