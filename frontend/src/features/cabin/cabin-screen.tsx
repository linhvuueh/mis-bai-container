import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { OctagonX } from 'lucide-react'
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type Ref,
} from 'react'
import { useTranslation } from 'react-i18next'

import {
  ackTargetChange,
  completeWorkOrder,
  reportIncident,
  startWorkOrder,
  undoWorkOrder,
  type CabinActionIn,
  type CabinActionOut,
  type CabinOrderOut,
  type CabinOrdersOut,
  type CabinUndoOut,
  type IncidentIn,
  type IncidentOut,
  type TargetAckIn,
  type WorkOrderOut,
} from '@/client'
import { Banner, BannerButton } from '@/components/ui/banner'
import { Button, type ButtonProps } from '@/components/ui/button'
import { FieldActions, FieldExceptionButton, FieldPrimaryButton } from '@/components/ui/field-actions'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { OrderCard, OrderPreviewList } from '@/components/ui/order-card'
import { RadioGroup } from '@/components/ui/radio-group'
import { REASON_MAX_LENGTH, ReasonField } from '@/components/ui/reason-field'
import {
  canReportIncident,
  incidentAnnouncement,
  incidentBody,
  incidentErrorView,
  incidentKinds,
  incidentOutcome,
  noteRequired,
  reportButton,
  SUBMIT_NOTE_KEYS,
  submitButton,
  type IncidentErrorView,
  type IncidentForm,
} from '@/features/cabin/cabin-incident'
import {
  actionErrorView,
  applyOutcome,
  COOLDOWN_MS,
  currentOrder,
  outcomeAnnouncement,
  primaryButton,
  reshuffledLine,
  reshuffleLine,
  startsCooldown,
  type ActionErrorView,
  type CabinActionKind,
} from '@/features/cabin/cabin-orders'
import {
  cabinData,
  dismissBanner,
  HOLD_RELEASE_MS,
  newOrdersMessage,
  outcomeCabin,
  receiveCabin,
  receiveOwnCabin,
  releaseCabin,
  type CabinLiveView,
  type NewOrdersMessage,
} from '@/features/cabin/cabin-live'
import {
  ackCabin,
  ackErrorView,
  clearTargetChange,
  targetChangeAnnouncement,
  watchTargetChanges,
  type TargetChangeWatch,
} from '@/features/cabin/cabin-target-change'
import {
  offerLive,
  offerRemaining,
  orderBackInProgress,
  showsRetry,
  undoAnnouncement,
  undoButton,
  undoErrorView,
  undoOffer,
  type UndoButton,
  type UndoErrorView,
  type UndoOffer,
} from '@/features/cabin/cabin-undo'
import { ContainerOutline } from '@/features/cabin/container-outline'
import { cabinKeys, useCabinHeaderTitle, useCabinMe, useCabinOrders } from '@/features/cabin/queries'
import { cabinState, cabinStateKey, type CabinState } from '@/features/cabin/shift-label'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { isRetryable, useAction } from '@/lib/actions'
import { useConnection } from '@/lib/connection'
import { ErrorCode, type ApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { POLL_INTERVAL_MS, updatePolledQueryData } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'
import { useWakeLock } from '@/lib/wake-lock'

// R1 · Cabin RTG (/cabin; FR-13, FR-14, FR-23, UX-DR6, UX-DR19, UX-DR51; story 4.1 phần B, 4.5 phần B),
// màn đầu của Lái RTG. Bề mặt: Cabin RTG, điện thoại trong cabin · Chế độ: Hiện trường · Núm 1/1/4 ·
// Theme: theo nút Sáng/Tối. Câu hỏi chính: lệnh tiếp theo là gì, đặt ở đâu? Khối lớn nhất là thẻ lệnh
// hiện tại (order-card); chưa có lệnh thì khối trạng thái bên dưới h1 "Cabin RTG". RTG, block và ca nằm
// ở dòng đầu header hiện trường (field-header.tsx).
//
// Ca hiện tại đọc từ GET /api/me (`shift`), lệnh từ GET /api/cabin/orders; cả hai tự cập nhật mỗi 3 giây
// (src/features/cabin/queries.ts), kèm dòng độ mới. Màn không tự tính ca. Trạng thái:
// - Chưa gán: "Ca này chưa được gán RTG. Liên hệ Điều độ/Quản trị." (không đọc lệnh).
// - Đã gán, chưa có lệnh (`count` 0): "Chưa có lệnh cho RTG-07. Lệnh mới sẽ hiện ở đây." kèm hình
//   container nét đơn.
// - Đã gán, có lệnh: thẻ lệnh hiện tại (lệnh Đang làm, không thì lệnh đầu hàng đợi, do máy chủ chọn),
//   tối đa 3 dòng xem trước, thanh đáy một nút chính.
// - RTG bảo trì: `banner-warning` "RTG-07 đang bảo trì. Lệnh chưa làm đã trả về hàng đợi."; lệnh Đang làm
//   giữ RTG (nếu còn) vẫn hiện dưới dải để làm xong.
// Lệnh tải lỗi trước lần dữ liệu đầu: "Không tải được hàng đợi lệnh." kèm "Thử lại".
//
// Nút chính (FieldActions + FieldPrimaryButton): Đã phát hành → "Bắt đầu",
// Đang làm → "Hoàn thành", gửi `{target_version, rtg_id}` của lệnh qua `useAction` (Idempotency-Key).
// Khi gửi: `pending`, chữ "Đang bắt đầu…"/"Đang hoàn thành…". Kết quả đổi trạng thái lệnh (STARTED,
// DONE) thì nút mới khóa 1 giây (`aria-disabled`). Lệnh Tạm dừng: "Bắt đầu" `aria-disabled` kèm dòng lý
// do. Thành công: dữ liệu đổi ngay theo `order` trả về (`applyOutcome`), rồi đọc lại; vùng `aria-live`
// đọc "Đã bắt đầu L-…", "Đã hoàn thành L-…" hoặc "L-… tạm dừng: {lý do}". Lỗi: dòng `role="alert"` cạnh
// nút với câu của máy chủ (ô đích đổi thì thêm "Ô đích vừa đổi, đã tải lại lệnh." và đọc lại; mạng/5xx
// thì kèm "Thử lại" cùng key); lệnh hiện tại đổi sang lệnh khác thì dòng lỗi mất.
//
// Báo sự cố (story 4.7 phần B; FR-15, UX-DR51; luật thuần ở cabin-incident.ts): lệnh hiện tại Đã phát hành
// hoặc Đang làm thì thanh đáy có nút ngoại lệ "Báo sự cố" (FieldExceptionButton, trên nút chính, cách 24px);
// mất kết nối, đang gửi một thao tác, hoặc trong 1 giây khóa sau khi lệnh hiện tại đổi thì nút `aria-disabled`
// (mất kết nối: dùng chung dòng "Mất kết nối, chưa gửi được."). Lệnh có ô đích trong bãi mới có loại "Ô đích
// đã có container" (không có với LOAD, YARD_OUT). Bấm thì bước hai mở ngay trong trang (không modal), giữa thẻ hiện tại và
// lệnh kế tiếp, theo mẫu "Từ chối" của G1: tiêu đề "Báo sự cố · L-…", nhóm radio cỡ hiện trường ba loại sự cố
// (focus vào radio đầu khi mở), ô ghi chú (reason-field, ≤ 500 ký tự; "Khác" thì bắt buộc). Thanh đáy đổi
// sang "Hủy" (ngoại lệ; đóng bước hai, trả focus về "Báo sự cố") và "Gửi báo sự cố" (chính; chưa chọn loại
// hoặc "Khác" thiếu ghi chú, hay mất kết nối, thì `aria-disabled` kèm dòng lý do); "Bắt đầu"/"Hoàn thành"
// không hiện. Gửi qua `useAction` (Idempotency-Key, khóa khi mất kết nối), thân `{kind, note, target_version,
// rtg_id}`; đang gửi: "Đang gửi…", `aria-busy`. Thành công: bước hai đóng, lệnh sang Tạm dừng ngay
// (`incidentOutcome` → `applyOutcome`), vùng `aria-live` đọc "Đã báo sự cố L-…. Lệnh tạm dừng, chờ Điều độ
// chọn ô mới.", đọc lại lệnh ngay; lần đọc lại đó áp ngay kể cả khi đang giữ, không tính là lệnh mới
// (`receiveOwnCabin`); lệnh hiện tại mới do máy chủ chọn thì nút khóa 1 giây như mọi lần đổi lệnh hiện tại.
// Lỗi: dòng `role="alert"` trong bước hai với câu của máy chủ (ghi chú sai: dưới ô ghi chú; ô đích đổi: thêm
// "Ô đích vừa đổi, đã tải lại lệnh." và đọc lại; sai trạng thái, 403: đọc lại; mạng/5xx: thêm "Thử lại" cùng
// key; sửa lựa chọn sau lỗi đó thì lần gửi sau là yêu cầu mới). Lệnh hiện tại đổi sang lệnh khác, hoặc hết báo
// sự cố được (vd. đã Tạm dừng), thì bước hai đóng, không gửi; focus đang ở trong thì về "Báo sự cố" hay nút
// chính. Lần đọc lại "của chính mình" hết hạn sau 2 nhịp poll. Mọi lệnh
// Tạm dừng (thẻ và dòng xem trước) mang chip-paused "Tạm dừng · chờ Điều độ chọn ô mới" (order-card.tsx).
//
// Phân công hoặc trạng thái RTG đổi trong lúc màn mở thì màn và header đổi theo ở lần poll kế tiếp
// (≤ 5 giây), và vùng `aria-live="polite"` đọc đúng một câu (câu của trạng thái mới); dải bảo trì không
// tự đọc (`announce={false}`) để không đọc hai lần.
//
// Lệnh mới tự hiện (story 4.6 phần B; UX-DR28, UX-DR35; luật thuần ở cabin-live.ts): màn hiện một bản chụp
// của danh sách lệnh (`[current, ...next]`), dựng trên bản chụp của D5. Lần tải đầu hoặc đổi RTG thay
// thẳng. Ngón tay chạm vào vùng lệnh (thẻ, dải "Lệnh mới", dòng xem trước; `pointerdown`) thì danh sách
// giữ nguyên: đổi thành phần hay thứ tự chờ, áp 1 giây sau khi thả tay (`pointerup`/`pointercancel`; chạm
// lại trong 1 giây đó thì vẫn giữ). Chỉ đổi nội dung dòng thì áp ngay. Kết quả "Bắt đầu"/"Hoàn thành" của
// chính mình áp ngay, không tính là lệnh mới. Lệnh Đang làm ở vị trí hiện tại không bao giờ bị thay. Lần áp
// có lệnh mới: `banner-info` bản gọn ngay trên khối lệnh kế tiếp ("Lệnh mới: L-1215, ở vị trí Tiếp theo";
// `announce={false}`), vùng `aria-live` đọc đúng câu đó một lần, rung 200ms nếu trình duyệt hỗ trợ (không
// bao giờ là tín hiệu duy nhất), chip "Mới" trên thẻ hoặc dòng xem trước. Dải không tự ẩn: mất khi mọi lệnh
// trong dải đã rời danh sách hoặc đã lên vị trí hiện tại, hoặc ở lần chạm (`click`) kế tiếp ngoài vùng lệnh.
// Mất kết nối thì bản chụp giữ như cũ.
//
// Mất kết nối (story 4.6 phần A; UX-DR32, src/lib/connection.ts): trình duyệt offline, hoặc ca hay lệnh
// không tải lại được quá 15 giây (`stale`). Khi đó, ở đầu khối chính: `banner-warning` "Mất kết nối, đang
// thử lại" (`role="status"`), thay dải bảo trì (mỗi màn tối đa một dải), kể cả khi chưa gán RTG; nút chính
// và "Thử lại" `aria-disabled` kèm dòng "Mất kết nối, chưa gửi được." (lệnh tạm dừng thì lý do tạm dừng
// được ưu tiên); bộ gửi hành động khóa (`locked`), yêu cầu đang bay tự xong hoặc lỗi như cũ; thẻ lệnh, lệnh
// kế tiếp, trạng thái và dòng lỗi đang có giữ nguyên. Có mạng lại (sự kiện `online`) thì đọc lại ca và lệnh
// ngay. Hết mất kết nối: `banner-success` "Đã kết nối lại" (`role="status"`) thay chỗ dải trên, mất ở lần
// chạm (`click`) hoặc phím kế tiếp, hoặc khi mất kết nối lần nữa; RTG bảo trì thì dải bảo trì hiện lại
// thay cho dải này. Lần mở màn đầu khi đang có mạng không hiện gì.
// Đã có phân công thì giữ màn hình sáng (Wake Lock, src/lib/wake-lock.ts) nếu trình duyệt hỗ trợ.
//
// Ô đích đổi (story 4.8 phần C; UX-DR19, AD-9; luật thuần ở cabin-target-change.ts): lệnh có `target_change`
// (Điều độ đổi ô đích mà Lái RTG chưa xác nhận) thì thẻ hiện ô cũ gạch ngang, chip "Đã đổi" và dòng "Ô đích
// đổi: {from} → {ô hiện tại} · {by}" (order-card.tsx); dòng xem trước có chip nhỏ "Đã đổi". Ngay dưới dòng đó,
// trong thẻ, là nút "Đã xem" (cỡ hiện trường trên điện thoại, cỡ app trên máy tính): gửi `{target_version}`
// qua `useAction` (Idempotency-Key, khóa khi mất kết nối: `aria-disabled` kèm dòng "Mất kết nối, chưa gửi
// được."); đang gửi: "Đang gửi…", `aria-busy`. Được thì `target_change` của lệnh mất ngay khỏi bản đang hiện
// và dữ liệu của query (`ackCabin`, `clearTargetChange`), rồi đọc lại; vùng `polite` đọc "Đã xem ô đích mới
// {ô}."; focus về nút chính (không có thì "Báo sự cố"). Lỗi: dòng `role="alert"` trong thẻ (ô đích vừa đổi:
// thêm "Ô đích vừa đổi, đã tải lại lệnh."; 403/409 khác: đọc lại; mạng/5xx: thêm "Thử lại" cùng key). Còn
// `target_change` thì "Hoàn thành" `aria-disabled` kèm dòng "Bấm "Đã xem" trước khi hoàn thành." (sau tạm dừng
// và mất kết nối, trước khóa 1 giây); "Bắt đầu" không bị khóa; máy chủ vẫn trả 409 `TARGET_NOT_ACKED` thì câu
// máy chủ và đọc lại. Mỗi cặp (lệnh, `target_version`) mới có `target_change` trong các dòng đang hiện thì vùng
// `aria-live="assertive"` riêng (`cabin-target-changed`) đọc "Ô đích L-… đổi: {from} → {ô mới}." đúng một lần,
// kèm rung 200ms nếu trình duyệt hỗ trợ (rung không bao giờ là tín hiệu duy nhất); lần tải đầu (và đổi RTG)
// không đọc. Đổi nội dung dòng áp ngay (cabin-live.ts), kể cả khi đang chạm.
//
// Chuỗi đảo (story 5.6 phần B; UX-DR19, UX-DR51; luật thuần `reshuffleLine`/`reshuffledLine` ở
// cabin-orders.ts): lệnh đảo (`reshuffle` của máy chủ) mang dòng "Đảo 1/2 cho L-0931" ngay dưới dòng đầu của
// thẻ; trong lệnh kế tiếp, chữ đó thay nhãn loại ("Đảo 2/2 cho L-0931 · L-0942 · …"). Lệnh được phục vụ khi
// cả chuỗi đã xong (`reshuffled`) mang dòng "Đã đảo 2/2 · container ở tier trên cùng". Client không tự tính
// chuỗi; lệnh đảo đi qua đúng "Bắt đầu"/"Hoàn thành" như mọi lệnh, không có nút hay dải riêng.
//
// Hoàn tác "Hoàn thành" (story 4.11 phần B; UX-DR36; luật thuần ở cabin-undo.ts): "Hoàn thành" trả DONE thì
// CabinScreen giữ một lời mời (lệnh, mã, hạn = lúc nhận response + `cabin_undo_seconds` của /api/meta; meta
// chưa về thì không có lời mời). Lời mời ở CabinScreen, không ở CabinOrders: hết lệnh thì CabinOrders gỡ, và
// CabinOrders bỏ lỗi khi lệnh hiện tại đổi. Trong hạn, nút "Hoàn tác" (cùng nút chính hiện trường, phụ đề
// "Hoàn tác Hoàn thành lệnh L-…" ngay trên nút) chiếm chỗ nút chính, kể cả khi không còn lệnh (thanh đáy
// dưới khối "chưa có lệnh"); 1 giây đầu khóa như mọi nút vừa đổi (chạm đúp "Hoàn thành" không hoàn tác
// nhầm). Hết hạn thì nút mất và nút chính của lệnh kế quay lại, khóa 1 giây. Mất kết nối: `aria-disabled`
// kèm "Mất kết nối, chưa gửi được.", không gửi. Gửi qua `useAction` (Idempotency-Key, không thân); đang
// gửi: "Đang hoàn tác…", `aria-busy`. Được: bỏ lời mời, vùng `polite` đọc "Đã hoàn tác lệnh L-…. Lệnh quay
// lại Đang làm.", đọc lại lệnh và áp lần đọc đó như của chính mình (lệnh quay lại vị trí hiện tại, nút
// "Hoàn thành"). Lỗi: dải `banner-blocked` (`role="alert"`) trên trang "Chưa hoàn tác được lệnh L-…" kèm
// câu máy chủ và nút "Đóng"; 409 UNDO_NOT_ALLOWED (và lỗi khác máy chủ đã kết luận) kết thúc lời mời; mạng/
// 5xx thêm "Thử lại" cùng key tới khi hết hạn (nút "Hoàn tác" lúc đó cũng gửi lại cùng key). Dải sống qua
// các lần poll; mất khi bấm "Đóng" hoặc bấm thao tác khác ("Bắt đầu", "Hoàn thành", "Báo sự cố", "Đã xem").
//
// Xoay ngang: nội dung bên trái, nút ở cột phải (FieldActions). Khối co theo bề rộng, chữ xuống dòng,
// nên 320px không cuộn ngang; khoảng trống cuối nội dung bằng chiều cao thanh đáy.
//
// Máy tính (≥ 1024px, R1 máy tính ngày 01/12/2026): Lái RTG dùng top bar (frame.ts), màn nằm trong khung
// `page` (tối đa 1240px). Bề mặt: Cabin RTG trên máy tính · Chế độ: Vận hành · Núm 2/1/6. Dưới h1 là dòng
// phụ cùng chữ dòng đầu header hiện trường ("RTG-07 · F5–F6 · Ca ngày", chưa gán thì "Lái RTG"), rồi
// hàng độ mới. Có lệnh thì hai cột: trái (2/3) thẻ lệnh hiện tại, bước "Báo sự cố" (khi mở) và hàng nút
// cỡ app ngay dưới (FieldActions `inline`: nút chính, nút phụ kiểu ngoại lệ "Báo sự cố"/"Hủy", dòng lý
// do); phải: dải "Lệnh mới" và "Tiếp theo" (không có lệnh kế tiếp và không có dải thì "Chưa có lệnh kế
// tiếp."). Thẻ và bước hai giữ cùng phần tử ở hai khung: khối nội dung và vùng lệnh chỉ đổi sang `display:
// contents` để thẻ, bước hai và hàng nút thành ô của lưới hai cột, nên đổi cỡ cửa sổ không gỡ thẻ hay bước
// hai (lựa chọn, ghi chú đang gõ và focus trong bước hai còn nguyên). Các nút thì được dựng lại (đổi loại
// component FieldPrimaryButton ↔ Button, và FieldActions đổi thanh đáy ↔ hàng nút), nên nút đang có focus
// mất focus khi qua 1024px, như ở G1 của GATE. Mọi luật ở trên (khóa 1
// giây, `aria-disabled` kèm dòng lý do, mất kết nối, giữ danh sách khi chạm, focus của bước hai) giữ
// nguyên; chỉ cỡ chữ, cỡ nút và bố cục đổi. Dưới 1024px DOM và chữ như trước.

/** Sau "Báo sự cố", lần nhận có dữ liệu mới trong khoảng này mới là lần đọc lại của chính mình. */
const OWN_READ_MS = 2 * POLL_INTERVAL_MS

interface ActionVars {
  kind: CabinActionKind
  orderId: number
  body: CabinActionIn
}

export function CabinScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Khung theo độ rộng (frame.ts): hiện trường dưới 1024px, top bar từ 1024px.
  const field = useFrame(me.role) === 'field'
  // Dòng phụ dưới h1 ở máy tính: cùng chữ dòng đầu header hiện trường.
  const headerTitle = useCabinHeaderTitle(me)
  const cabin = useCabinMe()
  const data = cabin.data
  const state = data ? cabinState(data.shift) : null
  const sentence = state ? stateSentence(state, t) : ''
  const [announcement, announce] = useAnnouncement(state ? cabinStateKey(state) : null, sentence)

  const assigned = state !== null && state.kind !== 'unassigned'
  const orders = useCabinOrders(assigned)

  // Bản chụp đang hiện (cabin-live.ts). Điều chỉnh ngay lúc render khi có dữ liệu mới hoặc khi vừa bỏ giữ;
  // lần áp có lệnh mới thì đọc câu của dải (một lần). Bỏ phân công thì bỏ bản chụp: gán lại là lần tải đầu.
  const hold = useHold()
  const regionRef = useRef<HTMLDivElement>(null)
  const [live, setLive] = useState<CabinLiveView | null>(null)
  const [received, setReceived] = useState<CabinOrdersOut | undefined>(undefined)
  // Sau "Báo sự cố" của chính mình: `updatedAt` của dữ liệu lệnh lúc có kết quả. Lần nhận đầu tiên có
  // `updatedAt` khác (lần đọc lại từ máy chủ; dữ liệu đặt theo kết quả giữ `updatedAt` cũ) áp ngay, kể cả
  // khi đang giữ, và không tính là lệnh mới. Hết hạn sau `OWN_READ_MS` (lần đọc lại lỗi hay bị hủy): lần
  // poll sau đó là lần nhận thường.
  const [ownSince, setOwnSince] = useState<number | null>(null)
  const ordersUpdatedAt = useRef<number | undefined>(undefined)
  useEffect(() => {
    ordersUpdatedAt.current = orders.updatedAt
  })
  useEffect(() => {
    if (ownSince === null) return
    const timer = window.setTimeout(() => setOwnSince(null), OWN_READ_MS)
    return () => window.clearTimeout(timer)
  }, [ownSince])
  // Hoàn tác (story 4.11 phần B): lời mời, dải lỗi, lệnh vừa hoàn tác (để khóa 1 giây khi nó hiện lại).
  const [offer, setOffer] = useState<UndoOffer | null>(null)
  const [undoFailure, setUndoFailure] = useState<{ orderId: number; view: UndoErrorView } | null>(null)
  const [undoneId, setUndoneId] = useState<number | null>(null)
  const adopt = (view: CabinLiveView, previous: CabinLiveView | null) => {
    setLive(view)
    if (view.banner !== null && view.seq !== (previous?.seq ?? 0)) {
      announce(newOrdersText(newOrdersMessage(view.banner, view.queue.snapshot.rows), t))
    }
  }
  const incoming = assigned ? orders.data : undefined
  if (incoming !== undefined && incoming !== received) {
    setReceived(incoming)
    const own = ownSince !== null && orders.updatedAt !== ownSince
    if (own) setOwnSince(null)
    // Lỗi mạng mà máy chủ thật ra đã hoàn tác: lệnh đã quay lại Đang làm thì dải lỗi không còn đúng.
    if (undoFailure !== null && orderBackInProgress(incoming, undoFailure.orderId)) setUndoFailure(null)
    adopt(own ? receiveOwnCabin(live, incoming) : receiveCabin(live, incoming, hold.holding), live)
  } else if (incoming === undefined && !assigned && (live !== null || received !== undefined)) {
    setLive(null)
    setReceived(undefined)
    // Bỏ phân công: lời mời và dải lỗi hoàn tác không còn đúng (gán lại không hiện lại).
    setOffer(null)
    setUndoFailure(null)
    setUndoneId(null)
  } else if (live?.queue.pending && !hold.holding) {
    adopt(releaseCabin(live), live)
  }
  const shown = assigned && live !== null ? cabinData(live) : undefined
  const current = currentOrder(shown)

  // Hoàn tác (story 4.11 phần B): lời mời sau "Hoàn thành" của chính mình, 1 giây khóa đầu, dải lỗi.
  const meta = useQuery(metaQuery)
  const undoSeconds = meta.data?.cabin_undo_seconds
  const [undoCooling, setUndoCooling] = useState(false)
  const undoHintId = useId()
  const undoOfflineId = useId()
  const undoIds = { hint: undoHintId, offline: undoOfflineId }

  const onOutcome = useCallback(
    (result: CabinActionOut) => {
      setLive((view) =>
        view
          ? outcomeCabin(view, result, { IN_PROGRESS: t('cabin.status.IN_PROGRESS'), SUSPENDED: t('cabin.status.SUSPENDED') })
          : view,
      )
      // "Hoàn thành" được: lời mời mới thay lời mời cũ (hạn tính từ lúc nhận response).
      if (result.outcome === 'DONE') {
        const next = undoOffer(result, undoSeconds, Date.now())
        setOffer(next)
        if (next) setUndoCooling(true)
      }
    },
    [t, undoSeconds],
  )
  /** Kết quả "Báo sự cố": lệnh sang Tạm dừng ngay trên bản đang hiện; lần đọc lại kế tiếp là của chính mình. */
  const onIncident = useCallback(
    (result: IncidentOut) => {
      setLive((view) =>
        view
          ? outcomeCabin(view, incidentOutcome(result), {
              IN_PROGRESS: t('cabin.status.IN_PROGRESS'),
              SUSPENDED: t('cabin.status.SUSPENDED'),
            })
          : view,
      )
      setOwnSince(ordersUpdatedAt.current ?? 0)
    },
    [t],
  )

  /** "Đã xem" được: `target_change` của lệnh mất ngay trên bản đang hiện (kể cả danh sách đang chờ). */
  const onAck = useCallback(
    (orderId: number, targetVersion: number) =>
      setLive((view) => (view ? ackCabin(view, orderId, targetVersion) : view)),
    [],
  )

  // Rung khi có lệnh mới (không bao giờ là tín hiệu duy nhất: còn dải, câu đọc và chip "Mới").
  const liveSeq = live?.seq ?? 0
  useEffect(() => {
    if (liveSeq > 0) vibrate()
  }, [liveSeq])

  // Ô đích đổi: xét các dòng đang hiện mỗi khi bản chụp đổi (điều chỉnh ngay lúc render). Cặp (lệnh,
  // `target_version`) mới có `target_change` thì vùng `assertive` đọc một lần và rung; lần tải đầu, đổi RTG
  // hay bỏ phân công (bỏ bản chụp) thì chỉ ghi nhận.
  const shownRows = assigned && live !== null ? live.queue.snapshot.rows : null
  const [targetWatch, setTargetWatch] = useState<{
    rows: readonly CabinOrderOut[] | null
    watch: TargetChangeWatch | null
  }>({ rows: null, watch: null })
  const [targetAlert, setTargetAlert] = useState<Announcement>({ text: '', seq: 0 })
  if (shownRows !== targetWatch.rows) {
    if (shownRows === null || live === null) {
      setTargetWatch({ rows: null, watch: null })
    } else {
      const checked = watchTargetChanges(targetWatch.watch, live.queue.key, shownRows, t('queue.dash'))
      setTargetWatch({ rows: shownRows, watch: checked.watch })
      if (checked.alerts.length > 0) {
        const text = checked.alerts
          .map((alert) => {
            const sentence = targetChangeAnnouncement(alert)
            return t(sentence.key, sentence.values)
          })
          .join(' ')
        setTargetAlert((previous) => ({ text, seq: previous.seq + 1 }))
      }
    }
  }
  useEffect(() => {
    if (targetAlert.seq > 0) vibrate()
  }, [targetAlert.seq])

  // Dải "Lệnh mới" mất ở lần chạm kế tiếp ngoài vùng lệnh (pha capture, như "Đã kết nối lại").
  const bannerShown = live?.banner != null
  useEffect(() => {
    if (!bannerShown) return
    const onClick = (event: MouseEvent) => {
      const region = regionRef.current
      if (region && event.target instanceof Node && region.contains(event.target)) return
      setLive((view) => (view ? dismissBanner(view) : view))
    }
    const options = { capture: true, passive: true }
    window.addEventListener('click', onClick, options)
    return () => window.removeEventListener('click', onClick, options)
  }, [bannerShown])
  const liveMessage =
    live?.banner && shown ? newOrdersText(newOrdersMessage(live.banner, live.queue.snapshot.rows), t) : null

  // Độ mới của cả màn: có lệnh thì tính cả hai vùng (ca và lệnh): cũ nếu một trong hai cũ, giờ cập nhật là
  // giờ của vùng cập nhật lâu nhất.
  const withOrders = assigned && orders.data !== undefined
  const freshness = {
    updatedAt: withOrders ? olderOf(cabin.updatedAt, orders.updatedAt) : cabin.updatedAt,
    stale: cabin.stale || (withOrders && orders.stale),
  }
  const refreshAll = () => {
    cabin.refresh()
    if (assigned) orders.refresh()
  }

  // Mất kết nối: offline, hoặc một trong hai vùng tự cập nhật đã cũ. Có mạng lại thì đọc lại ngay.
  const connection = useConnection({ stale: cabin.stale || (assigned && orders.stale), onReconnect: refreshAll })
  const { lost, reconnected, dismissReconnected } = connection
  // Mỗi màn tối đa một dải: "Mất kết nối" thay dải bảo trì; "Đã kết nối lại" thì nhường dải bảo trì (dải
  // bảo trì có thể kéo dài hàng giờ), nên bỏ luôn, để không bật ra khi bảo trì kết thúc.
  const maintenance = state?.kind === 'maintenance'
  if (reconnected && maintenance) dismissReconnected()
  // "Đã kết nối lại" mất ở lần chạm (click: sau khi nhấc tay, bố cục không dời giữa lần chạm) hoặc phím kế
  // tiếp; bắt ở pha capture để thao tác chặn lan truyền cũng tính.
  useEffect(() => {
    if (!reconnected) return
    const options = { capture: true, passive: true }
    window.addEventListener('click', dismissReconnected, options)
    window.addEventListener('keydown', dismissReconnected, options)
    return () => {
      window.removeEventListener('click', dismissReconnected, options)
      window.removeEventListener('keydown', dismissReconnected, options)
    }
  }, [reconnected, dismissReconnected])

  useWakeLock(assigned)

  const undo = useAction<UndoVars, CabinUndoOut>(
    ({ orderId }, options) => undoWorkOrder({ path: { order_id: orderId }, ...options }),
    {
      onSuccess: (_result, vars) => {
        setOffer(null)
        setUndoFailure(null)
        setUndoneId(vars.orderId)
        const sentence = undoAnnouncement(vars.code)
        announce(t(sentence.key, sentence.values))
        // Lần đọc lại ngay sau đây là của chính mình: áp ngay kể cả khi đang giữ, lệnh vừa hoàn tác (Đang làm)
        // không tính là lệnh mới.
        setOwnSince(ordersUpdatedAt.current ?? 0)
        orders.refresh()
      },
      onError: (error: ApiError, vars) => {
        const view = undoErrorView(error, isRetryable(error), vars.code)
        setUndoFailure(view ? { orderId: vars.orderId, view } : null)
        // Máy chủ đã kết luận (vd. 409 UNDO_NOT_ALLOWED): lời mời kết thúc, lệnh giữ Hoàn thành.
        if (view === null || view.endsOffer) setOffer((previous) => (previous?.orderId === vars.orderId ? null : previous))
      },
      // Mất kết nối: không gửi, không xếp hàng.
      locked: lost,
    },
  )

  // Hết hạn: bỏ lời mời đúng lúc đó (đang gửi thì chờ máy chủ trả lời; lỗi mạng sau hạn thì bỏ ngay).
  const undoPending = undo.pending
  useEffect(() => {
    if (offer === null || undoPending) return
    const timer = window.setTimeout(() => setOffer(null), offerRemaining(offer, Date.now()))
    return () => window.clearTimeout(timer)
  }, [offer, undoPending])
  // 1 giây khóa ngay sau khi nút "Hoàn tác" hiện.
  useEffect(() => {
    if (!undoCooling) return
    const timer = window.setTimeout(() => setUndoCooling(false), COOLDOWN_MS)
    return () => window.clearTimeout(timer)
  }, [undoCooling])

  // Hẹn giờ có thể bị trình duyệt hoãn (máy khóa, tab nền): trang hiện lại hay cửa sổ có focus lại thì xét
  // hạn ngay (không gọi `Date.now()` lúc render); bấm "Hoàn tác" cũng xét lại hạn (`pressUndo`).
  useEffect(() => {
    if (offer === null || undoPending) return
    const check = () => {
      if (!offerLive(offer, Date.now())) setOffer(null)
    }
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
  }, [offer, undoPending])
  const undoShown = assigned ? undoButton(offer, { sending: undoPending, offline: lost, cooling: undoCooling }) : null
  // "Thử lại" (dải lỗi, và nút "Hoàn tác") chỉ cho lần lỗi mạng/5xx của đúng lời mời đang hiện.
  const undoRetry =
    undoFailure !== null && offer?.orderId === undoFailure.orderId && showsRetry(undoFailure.view, undoShown !== null)

  function pressUndo() {
    if (lost || offer === null || undoPending || undoShown === null || undoShown.blocked !== null) return
    // Quá hạn (hẹn giờ chưa kịp chạy): bỏ lời mời, không gửi.
    if (!offerLive(offer, Date.now())) {
      setOffer(null)
      return
    }
    if (undoRetry && undo.retryable) {
      undo.retry()
      return
    }
    setUndoFailure(null)
    undo.run({ orderId: offer.orderId, code: offer.code })
  }

  function retryUndo() {
    if (lost || undoPending || !undoRetry || !undo.retryable) return
    undo.retry()
  }

  // Lệnh vừa hoàn tác: CabinOrders gắn lại với nó thì khóa 1 giây; quá lần đọc lại của chính mình thì thôi.
  useEffect(() => {
    if (undoneId === null) return
    const timer = window.setTimeout(() => setUndoneId(null), OWN_READ_MS)
    return () => window.clearTimeout(timer)
  }, [undoneId])

  // Hết lệnh sau "Hoàn thành": CabinOrders gỡ, focus rơi về `body`; đưa về nút "Hoàn tác" của khối trống.
  const idleUndoRef = useRef<HTMLButtonElement>(null)
  const idleUndo = assigned && current === null && undoShown !== null
  useEffect(() => {
    if (!idleUndo) return
    const active = document.activeElement
    if (active === null || active === document.body) idleUndoRef.current?.focus()
  }, [idleUndo])

  /** Lái RTG bấm thao tác khác: dải lỗi hoàn tác không còn đúng. */
  const onUserAction = useCallback(() => setUndoFailure(null), [])

  const undoSlot = undoShown ? { button: undoShown, onPress: pressUndo } : null
  const idleBlock = state?.kind === 'idle' && <StateBlock state={state} sentence={sentence} field={field} />

  return (
    <AppShell me={me} heading={t(SCREENS['/cabin'].titleKey)} width={screenWidth('/cabin')}>
      {/* Máy tính: RTG · block · ca (hoặc "Lái RTG") ngay dưới h1; điện thoại có chữ này ở header. */}
      {!field && (
        <p data-slot="cabin-subtitle" className="body -mt-2 text-pretty break-words text-slate">
          {headerTitle}
        </p>
      )}
      {/* Một câu cho mỗi lần trạng thái đổi trong lúc màn mở và mỗi kết quả "Bắt đầu"/"Hoàn thành"; lần
          hiện đầu không đọc. `key` đổi để câu giống lần trước vẫn được đọc lại. */}
      <p aria-live="polite" className="sr-only" data-slot="cabin-announcement">
        {announcement.text && <span key={announcement.seq}>{announcement.text}</span>}
      </p>
      {/* Vùng riêng cho ô đích đổi (đọc ngắt lời): luôn có trong trang để trình đọc màn hình nhận nội dung mới. */}
      <p aria-live="assertive" className="sr-only" data-slot="cabin-target-changed">
        {targetAlert.text && <span key={targetAlert.seq}>{targetAlert.text}</span>}
      </p>

      {lost ? (
        <Banner variant="warning" data-connection="lost" title={t('cabin.connection.lost')} />
      ) : (
        reconnected &&
        !maintenance && <Banner variant="success" data-connection="reconnected" title={t('cabin.connection.reconnected')} />
      )}

      {/* Lỗi hoàn tác: sống qua các lần poll (state của màn, không theo lệnh hiện tại). */}
      {undoFailure && assigned && (
        <Banner
          variant="blocked"
          data-undo="error"
          title={t('cabin.undo.failed', { code: undoFailure.view.code })}
          actions={
            <>
              {undoRetry && (
                <BannerButton
                  data-slot="cabin-undo-retry"
                  aria-disabled={lost || undoPending || undefined}
                  aria-busy={undoPending || undefined}
                  onClick={retryUndo}
                >
                  {undoPending ? t('cabin.action.retrying') : t('cabin.action.retry')}
                </BannerButton>
              )}
              <BannerButton data-slot="cabin-undo-dismiss" onClick={() => setUndoFailure(null)}>
                {t('cabin.undo.dismiss')}
              </BannerButton>
            </>
          }
        >
          {undoFailure.view.message}
        </Banner>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p role="status" className={cn(field ? 'label-field' : 'body-sm', 'text-muted-foreground')}>
          {cabin.loading ? t('cabin.loading') : assigned && orders.loading ? t('cabin.ordersLoading') : ''}
        </p>
        {data && (
          <Freshness
            size={field ? 'field' : 'default'}
            updatedAt={freshness.updatedAt}
            stale={freshness.stale}
            refreshing={cabin.refreshing || (assigned && orders.refreshing)}
            onRefresh={refreshAll}
          />
        )}
      </div>

      {cabin.error ? (
        <LoadError
          message={t('cabin.error')}
          error={cabin.error}
          retrying={cabin.refreshing}
          onRetry={cabin.refresh}
          field={field}
        />
      ) : state === null ? (
        <Skeleton />
      ) : state.kind === 'unassigned' ? (
        <StateBlock state={state} sentence={sentence} field={field} />
      ) : (
        <>
          {state.kind === 'maintenance' && !lost && (
            <Banner variant="warning" announce={false} data-cabin-state={state.kind} title={sentence} />
          )}
          {orders.error ? (
            <LoadError
              message={t('cabin.ordersError')}
              error={orders.error}
              retrying={orders.refreshing}
              onRetry={orders.refresh}
              field={field}
            />
          ) : shown === undefined ? (
            <Skeleton />
          ) : current ? (
            <CabinOrders
              current={current}
              next={shown.next}
              newIds={live?.newIds ?? []}
              liveMessage={liveMessage}
              regionRef={regionRef}
              onRegionPointerDown={hold.start}
              maintenance={state.kind === 'maintenance'}
              lost={lost}
              onAnnounce={announce}
              onOutcome={onOutcome}
              onIncident={onIncident}
              onAck={onAck}
              onRefresh={orders.refresh}
              undo={undoSlot}
              justUndone={undoneId}
              onUserAction={onUserAction}
              field={field}
            />
          ) : undoSlot ? (
            // Không còn lệnh sau "Hoàn thành": khối "chưa có lệnh" và thanh đáy chỉ có nút "Hoàn tác".
            <FieldActions
              inline={!field}
              note={<UndoNote undo={undoSlot.button} lost={lost} field={field} ids={undoIds} />}
              primary={<UndoPrimary ref={idleUndoRef} undo={undoSlot} field={field} ids={undoIds} />}
            >
              {idleBlock}
            </FieldActions>
          ) : (
            idleBlock
          )}
        </>
      )}
    </AppShell>
  )
}

/** Mốc cũ hơn của hai lần cập nhật (ms); thiếu một bên thì lấy bên còn lại. */
function olderOf(first: number | undefined, second: number | undefined): number | undefined {
  if (first === undefined) return second
  if (second === undefined) return first
  return Math.min(first, second)
}

function Skeleton() {
  return <div aria-hidden="true" className="h-28 rounded-xl bg-mist" />
}

/** Khối trạng thái (chưa gán, chưa có lệnh). `field`: câu cỡ hiện trường; máy tính: cỡ app (`body`). */
function StateBlock({ state, sentence, field }: { state: CabinState; sentence: string; field: boolean }) {
  return (
    <div
      data-slot="cabin-state"
      data-cabin-state={state.kind}
      className="flex flex-col items-start gap-4 rounded-xl border border-line p-4 text-slate"
    >
      {state.kind === 'idle' && <ContainerOutline />}
      <p className={cn(field ? 'body-field' : 'body', 'text-pretty break-words')}>{sentence}</p>
    </div>
  )
}

interface UndoVars {
  orderId: number
  code: string
}

/** Nút "Hoàn tác" đang chiếm chỗ nút chính và việc khi bấm. */
interface UndoSlot {
  button: UndoButton
  onPress: () => void
}

interface UndoIds {
  /** Phụ đề "Hoàn tác Hoàn thành lệnh L-…". */
  hint: string
  /** Dòng "Mất kết nối, chưa gửi được.". */
  offline: string
}

/** Nút "Hoàn tác" ở chỗ nút chính: cùng nút chính hiện trường (máy tính: nút cỡ app như "Bắt đầu"). */
function UndoPrimary({
  undo,
  field,
  ids,
  ref,
}: {
  undo: UndoSlot
  field: boolean
  ids: UndoIds
  ref?: Ref<HTMLButtonElement>
}) {
  const { t } = useTranslation()
  const PrimaryButton: ActionButton = field ? FieldPrimaryButton : Button
  const { button } = undo
  return (
    <PrimaryButton
      ref={ref}
      type="button"
      data-slot="cabin-undo"
      pending={button.pending}
      aria-disabled={button.blocked !== null || undefined}
      aria-describedby={button.blocked === 'offline' ? `${ids.hint} ${ids.offline}` : ids.hint}
      onClick={undo.onPress}
    >
      {t(button.labelKey)}
    </PrimaryButton>
  )
}

/** Dòng ngay trên nút "Hoàn tác": phụ đề mã lệnh, và "Mất kết nối, chưa gửi được." khi mất kết nối. */
function UndoNote({ undo, lost, field, ids }: { undo: UndoButton; lost: boolean; field: boolean; ids: UndoIds }) {
  const { t } = useTranslation()
  const noteText = field ? 'label-field' : 'body-sm'
  return (
    <div className="flex flex-col gap-2">
      <p id={ids.hint} data-slot="cabin-undo-hint" className={cn(noteText, 'text-pretty break-words text-slate')}>
        {t(undo.hint.key, undo.hint.values)}
      </p>
      {lost && (
        <p id={ids.offline} data-slot="cabin-offline" className={cn(noteText, 'text-pretty text-slate')}>
          {t('cabin.connection.blocked')}
        </p>
      )}
    </div>
  )
}

interface CabinOrdersProps {
  current: CabinOrderOut
  next: readonly CabinOrderOut[]
  /** Id các lệnh mới (chip "Mới"). */
  newIds: readonly number[]
  /** Câu của dải "Lệnh mới"; null là không có dải. */
  liveMessage: string | null
  /** Vùng lệnh (thẻ, bước hai "Báo sự cố", dải, dòng xem trước): chạm vào thì giữ danh sách. */
  regionRef: Ref<HTMLDivElement>
  onRegionPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void
  /** RTG đang bảo trì: dải bảo trì đã mang `data-cabin-state`. */
  maintenance: boolean
  /** Mất kết nối (src/lib/connection.ts): nút chính, "Báo sự cố" và "Thử lại" `aria-disabled`, bộ gửi khóa. */
  lost: boolean
  onAnnounce: (text: string) => void
  /** Kết quả "Bắt đầu"/"Hoàn thành": áp ngay lên bản chụp đang hiện. */
  onOutcome: (result: CabinActionOut) => void
  /** Kết quả "Báo sự cố": áp ngay lên bản chụp đang hiện; lần đọc lại kế tiếp là của chính mình. */
  onIncident: (result: IncidentOut) => void
  /** "Đã xem" được: xóa `target_change` của lệnh (đúng `target_version` đã xem) trên bản chụp đang hiện. */
  onAck: (orderId: number, targetVersion: number) => void
  onRefresh: () => void
  /** Lời mời hoàn tác còn hạn (story 4.11 phần B): nút "Hoàn tác" chiếm chỗ nút chính (bước hai "Báo sự cố"
   *  đang mở thì nút gửi báo sự cố được ưu tiên). null là nút chính của lệnh hiện tại. */
  undo: UndoSlot | null
  /** Id lệnh vừa hoàn tác (lần đọc lại chưa tới hoặc vừa tới): CabinOrders gắn với lệnh đó lúc mở thì khóa 1
   *  giây như mọi lần đổi lệnh hiện tại (khi không còn lệnh, CabinOrders gắn lại từ đầu). */
  justUndone: number | null
  /** Lái RTG bấm "Bắt đầu"/"Hoàn thành", "Báo sự cố" hoặc "Đã xem": dải lỗi hoàn tác mất. */
  onUserAction: () => void
  /** Khung hiện trường (< 1024px): thanh đáy, nút và chữ cỡ hiện trường. Không thì R1 máy tính: hai cột,
   *  hàng nút cỡ app ngay dưới thẻ (FieldActions `inline`). */
  field: boolean
}

interface IncidentVars {
  orderId: number
  body: IncidentIn
}

interface AckVars {
  orderId: number
  body: TargetAckIn
  /** Ô đích mới lúc bấm, cho câu "Đã xem ô đích mới {ô}.". */
  slot: string
}

const EMPTY_FORM: IncidentForm = { kind: '', note: '' }

/** Lệnh hiện tại, bước hai "Báo sự cố", lệnh kế tiếp và thanh đáy. */
function CabinOrders({
  current,
  next,
  newIds,
  liveMessage,
  regionRef,
  onRegionPointerDown,
  maintenance,
  lost,
  onAnnounce,
  onOutcome,
  onIncident,
  onAck,
  onRefresh,
  undo,
  justUndone,
  onUserAction,
  field,
}: CabinOrdersProps) {
  const { t } = useTranslation()
  // Chữ của dòng lý do / lỗi cạnh nút và cỡ nút theo khung; chỉ lớp đổi, cây phần tử giữ nguyên.
  const noteText = field ? 'label-field' : 'body-sm'
  const errorText = field ? 'body-field' : 'body'
  const retryClass = field ? 'h-12' : undefined
  const PrimaryButton: ActionButton = field ? FieldPrimaryButton : Button
  const ExceptionButton: ActionButton = field ? FieldExceptionButton : AppExceptionButton
  const queryClient = useQueryClient()
  const now = useServerNow()
  const meta = useQuery(metaQuery)
  const noteId = useId()
  const offlineNoteId = useId()
  const stepHeadingId = useId()
  const formId = useId()
  const submitNoteId = useId()
  const noNextId = useId()
  const targetNoteId = useId()
  const statusLabels = { IN_PROGRESS: t('cabin.status.IN_PROGRESS'), SUSPENDED: t('cabin.status.SUSPENDED') }

  const [sending, setSending] = useState<CabinActionKind | null>(null)
  // Mở ngay với lệnh vừa hoàn tác (không còn lệnh nào trước đó): khóa 1 giây, chạm đúp không hoàn thành lại.
  const [cooling, setCooling] = useState(() => justUndone !== null && justUndone === current.id)
  // `notAcked`: lỗi TARGET_NOT_ACKED của "Hoàn thành" ('waiting' tới khi lần đọc lại hiện `target_change`, rồi
  // 'seen'); `target_change` về null sau đó (đã xem ở nơi khác, poll) thì dòng lỗi không còn đúng và được bỏ.
  const [failure, setFailure] = useState<{
    orderId: number
    kind: CabinActionKind
    view: ActionErrorView
    notAcked?: 'waiting' | 'seen'
  } | null>(null)

  // Bước hai "Báo sự cố": đang mở, lựa chọn, lỗi của lần gửi gần nhất (theo lệnh lúc gửi).
  const [reporting, setReporting] = useState(false)
  const [form, setForm] = useState<IncidentForm>(EMPTY_FORM)
  const [incidentFailure, setIncidentFailure] = useState<{ orderId: number; view: IncidentErrorView } | null>(null)
  // Lỗi của lần "Đã xem" gần nhất (theo lệnh lúc gửi); focus sau khi "Đã xem" được.
  const [ackFailure, setAckFailure] = useState<{ orderId: number; targetVersion: number; view: ActionErrorView } | null>(
    null,
  )
  // Tăng mỗi lần "Đã xem" được: focus chuyển sau lần render đã gỡ nút "Đã xem".
  const [ackSeq, setAckSeq] = useState(0)
  const reportRef = useRef<HTMLButtonElement>(null)
  const primaryRef = useRef<HTMLButtonElement>(null)
  const ackRef = useRef<HTMLButtonElement>(null)
  const stepRef = useRef<HTMLElement>(null)
  // Bước hai vừa đóng ("Hủy", gửi được): trả focus về "Báo sự cố" (không còn thì nút chính) khi nút hiện lại.
  const returnFocus = useRef(false)
  // Focus đang ở trong bước hai: bước hai tự đóng (lệnh hiện tại đổi, hết báo sự cố được) thì focus không rơi
  // về `body` mà về "Báo sự cố" hay nút chính.
  const focusInStep = useRef(false)

  // Lệnh hiện tại đổi sang lệnh khác (làm xong, poll đổi thứ tự): dòng lỗi của lệnh cũ không còn đúng, và
  // nút khóa 1 giây để một lần chạm đang tới không "Bắt đầu" nhầm lệnh vừa hiện. Bước hai "Báo sự cố" của
  // lệnh cũ đóng, không gửi.
  const [seenOrderId, setSeenOrderId] = useState(current.id)
  if (current.id !== seenOrderId) {
    setSeenOrderId(current.id)
    setFailure(null)
    setCooling(true)
    setReporting(false)
    setForm(EMPTY_FORM)
    setIncidentFailure(null)
    setAckFailure(null)
  }

  // Nút "Hoàn tác" nhường chỗ (hết hạn, hoàn tác được hay bị từ chối): nút chính của lệnh hiện tại hiện lại
  // và khóa 1 giây, để một lần chạm nhắm "Hoàn tác" không "Bắt đầu"/"Hoàn thành" nhầm.
  const undoShown = undo !== null && !reporting
  const [undoSeen, setUndoSeen] = useState(undoShown)
  if (undoSeen !== undoShown) {
    setUndoSeen(undoShown)
    if (!undoShown && !reporting) setCooling(true)
  }
  const undoHintId = useId()

  // Khóa 1 giây sau khi trạng thái lệnh đổi: chạm đúp không nhảy sang bước sau.
  useEffect(() => {
    if (!cooling) return
    const timer = window.setTimeout(() => setCooling(false), COOLDOWN_MS)
    return () => window.clearTimeout(timer)
  }, [cooling])

  // Bước hai mở: focus vào radio đầu (control đầu của khối). Đóng bằng "Hủy" hoặc gửi được, hoặc tự đóng khi
  // focus đang ở trong nó (focus rơi về `body`): focus về nút "Báo sự cố", không còn nút đó (lệnh vừa Tạm
  // dừng) thì nút chính. Mở lại thì bỏ dấu cũ (vd. kết quả về sau khi bước hai đã tự đóng).
  useEffect(() => {
    if (reporting) {
      returnFocus.current = false
      focusInStep.current = false
      stepRef.current?.querySelector<HTMLInputElement>('input[type="radio"]')?.focus()
      return
    }
    const active = document.activeElement
    const dropped = focusInStep.current && (active === null || active === document.body)
    focusInStep.current = false
    if (!returnFocus.current && !dropped) return
    returnFocus.current = false
    ;(reportRef.current ?? primaryRef.current)?.focus()
  }, [reporting])

  const action = useAction<ActionVars, CabinActionOut>(
    ({ kind, orderId, body }, options) =>
      kind === 'start'
        ? startWorkOrder({ path: { order_id: orderId }, body, ...options })
        : completeWorkOrder({ path: { order_id: orderId }, body, ...options }),
    {
      onSuccess: (result) => {
        setSending(null)
        setFailure(null)
        // Bản đang hiện đổi ngay (kể cả khi đang giữ), rồi dữ liệu của query: lần nhận sau đó không khác gì.
        onOutcome(result)
        updatePolledQueryData<CabinOrdersOut>(queryClient, cabinKeys.orders, (value) =>
          applyOutcome(value, result, statusLabels),
        )
        if (startsCooldown(result)) setCooling(true)
        const sentence = outcomeAnnouncement(result)
        onAnnounce(t(sentence.key, sentence.values))
        onRefresh()
      },
      onError: (error: ApiError, vars) => {
        setSending(null)
        const view = actionErrorView(error, isRetryable(error))
        setFailure(
          view
            ? {
                orderId: vars.orderId,
                kind: vars.kind,
                view,
                notAcked: error.code === ErrorCode.TARGET_NOT_ACKED ? 'waiting' : undefined,
              }
            : null,
        )
        if (view?.reload) onRefresh()
      },
      // Mất kết nối: không gửi gì (không lưu để gửi sau); yêu cầu đang bay tự xong hoặc lỗi.
      locked: lost,
    },
  )

  const incident = useAction<IncidentVars, IncidentOut>(
    ({ orderId, body }, options) => reportIncident({ path: { order_id: orderId }, body, ...options }),
    {
      onSuccess: (result) => {
        returnFocus.current = true
        setReporting(false)
        setForm(EMPTY_FORM)
        setIncidentFailure(null)
        // Như "Bắt đầu" bị tạm dừng: bản đang hiện đổi ngay, rồi dữ liệu của query; lần đọc lại ngay sau đó
        // (máy chủ đưa lệnh độc lập kế tiếp lên đầu) áp ngay, không tính là lệnh mới.
        onIncident(result)
        updatePolledQueryData<CabinOrdersOut>(queryClient, cabinKeys.orders, (value) =>
          applyOutcome(value, incidentOutcome(result), statusLabels),
        )
        const sentence = incidentAnnouncement(result)
        onAnnounce(t(sentence.key, sentence.values))
        onRefresh()
      },
      onError: (error: ApiError, vars) => {
        const view = incidentErrorView(error, isRetryable(error))
        setIncidentFailure(view ? { orderId: vars.orderId, view } : null)
        if (view?.field === null && view.view.reload) onRefresh()
      },
      // Mất kết nối: không gửi, không lưu báo sự cố để gửi sau.
      locked: lost,
    },
  )

  // "Đã xem" (story 4.8 phần C): xác nhận ô đích mới của lệnh hiện tại.
  const ack = useAction<AckVars, WorkOrderOut>(
    ({ orderId, body }, options) => ackTargetChange({ path: { order_id: orderId }, body, ...options }),
    {
      onSuccess: async (_result, vars) => {
        // Lần poll đi trước "Đã xem" mà về sau sẽ mang lại đúng `target_change` vừa xem: hủy trước khi xóa (chờ
        // xong cả bước trả dữ liệu cũ của lần hủy, để bước đó không đè lên dữ liệu đã xóa).
        await queryClient.cancelQueries({ queryKey: cabinKeys.orders })
        setAckFailure(null)
        // Lỗi cũ của "Hoàn thành" (vd. TARGET_NOT_ACKED) không còn đúng.
        setFailure(null)
        // "Hoàn thành" vừa mở khóa và nhận focus: khóa 1 giây để Enter hay chạm đúp không hoàn thành nhầm.
        setCooling(true)
        // Như "Bắt đầu": bản đang hiện đổi ngay, rồi dữ liệu của query; sau đó đọc lại.
        onAck(vars.orderId, vars.body.target_version)
        updatePolledQueryData<CabinOrdersOut>(queryClient, cabinKeys.orders, (value) =>
          clearTargetChange(value, vars.orderId, vars.body.target_version),
        )
        onAnnounce(t('cabin.targetChange.acked', { slot: vars.slot }))
        setAckSeq((previous) => previous + 1)
        onRefresh()
      },
      onError: (error: ApiError, vars) => {
        const view = ackErrorView(error, isRetryable(error))
        setAckFailure(view ? { orderId: vars.orderId, targetVersion: vars.body.target_version, view } : null)
        if (view?.reload) onRefresh()
      },
      // Mất kết nối: không gửi.
      locked: lost,
    },
  )

  // "Đã xem" được: nút "Đã xem" đã mất. Focus còn ở nút đó hoặc rơi về `body` (không phải người dùng đã chuyển
  // đi), và bước hai không mở: focus về nút chính, không có thì "Báo sự cố", không có nữa thì tiêu đề thẻ.
  useEffect(() => {
    if (ackSeq === 0 || stepRef.current !== null) return
    const active = document.activeElement
    if (active !== null && active !== document.body && active !== ackRef.current) return
    const target = primaryRef.current ?? reportRef.current
    if (target) {
      target.focus()
      return
    }
    const heading = document.querySelector<HTMLElement>('[data-slot=order-card] h2')
    if (heading) {
      heading.tabIndex = -1
      heading.focus()
    }
  }, [ackSeq])

  // Lệnh hiện tại (cùng lệnh) hết báo sự cố được (poll: Tạm dừng, xong, …) mà không có gì đang gửi: bước hai
  // đóng, không gửi.
  if (reporting && !incident.pending && !canReportIncident(current)) {
    setReporting(false)
    setForm(EMPTY_FORM)
    setIncidentFailure(null)
  }

  // Lỗi TARGET_NOT_ACKED: lần đọc lại hiện `target_change` thì đánh dấu; sau đó `target_change` về null thì bỏ.
  if (failure?.notAcked !== undefined && failure.orderId === current.id) {
    if (failure.notAcked === 'waiting' && current.target_change !== null) setFailure({ ...failure, notAcked: 'seen' })
    else if (failure.notAcked === 'seen' && current.target_change === null) setFailure(null)
  }

  // Đang gửi hoàn tác (lệnh vừa hoàn thành): "Đã xem" của lệnh kế chờ; "Báo sự cố" chờ suốt lúc nút "Hoàn
  // tác" còn hiện (bước hai không mở được khi lời mời còn).
  const undoPending = undo?.button.pending === true
  const button = primaryButton(current, { sending: action.pending ? sending : null, cooling, offline: lost })
  // Lỗi chỉ còn đúng khi lệnh và thao tác của nút vẫn như lúc gửi (poll có thể đã đưa lệnh sang Đang làm).
  const shownFailure =
    failure !== null && failure.orderId === current.id && failure.kind === button?.action ? failure.view : null
  const suspended = button?.blocked === 'suspended'
  // Bận: đang gửi một thao tác (kể cả báo sự cố vừa đóng bước hai), hoặc trong 1 giây khóa sau khi lệnh hiện
  // tại hay trạng thái của nó đổi (một lần chạm đang tới không báo sự cố nhầm lệnh vừa hiện).
  const report = reporting
    ? null
    : reportButton(current, { offline: lost, busy: action.pending || incident.pending || cooling || undoShown })
  const targetBlocked = button?.blocked === 'target-changed'
  // "Đã xem": chỉ khi lệnh hiện tại còn `target_change`; lỗi chỉ còn đúng với lệnh lúc gửi.
  const changed = current.target_change !== null
  // Lỗi có "Thử lại" chỉ còn đúng với lần đổi lúc gửi (ô đích đổi tiếp thì "Thử lại" sẽ gửi `target_version` cũ).
  // Lỗi không có "Thử lại" (vd. 409 TARGET_CHANGED) giữ qua lần đọc lại mang `target_version` mới.
  const shownAck =
    changed &&
    ackFailure?.orderId === current.id &&
    (ackFailure.targetVersion === current.target_version || !ackFailure.view.retry)
      ? ackFailure.view
      : null
  // Đang gửi "Bắt đầu"/"Hoàn thành", báo sự cố hay hoàn tác: "Đã xem" chờ.
  const ackBusy = action.pending || incident.pending || undoPending
  // Dòng "Mất kết nối, chưa gửi được." khi nút chính, "Báo sự cố", "Đã xem" hoặc "Thử lại" đang khóa vì mất
  // kết nối.
  const offlineNote =
    lost &&
    (button?.blocked === 'offline' || report?.blocked === 'offline' || changed || shownFailure?.retry === true)

  const submit = submitButton(form, { sending: incident.pending, offline: lost })
  const shownIncident = reporting && incidentFailure?.orderId === current.id ? incidentFailure.view : null
  const noteError = shownIncident?.field === 'note' ? shownIncident.message : undefined
  const incidentAlert = shownIncident?.field === null ? shownIncident.view : null

  function run(kind: CabinActionKind) {
    if (lost || undoShown || current.rtg_id === null) return
    onUserAction()
    setFailure(null)
    setSending(kind)
    action.run({ kind, orderId: current.id, body: { target_version: current.target_version, rtg_id: current.rtg_id } })
  }

  /** "Thử lại" sau lỗi mạng/5xx: cùng Idempotency-Key, cùng thân (bộ gửi hành động giữ lần gửi đó). */
  function retry() {
    if (lost || !action.retryable || failure === null || action.pending) return
    setSending(failure.kind)
    action.retry()
  }

  function openReport() {
    if (report === null || report.blocked !== null) return
    onUserAction()
    // Lần báo sự cố mới: không còn "Thử lại" của lần trước (có thể của lệnh khác).
    incident.reset()
    setFailure(null)
    setForm(EMPTY_FORM)
    setIncidentFailure(null)
    setReporting(true)
  }

  function cancelReport() {
    if (incident.pending) return
    incident.reset()
    setForm(EMPTY_FORM)
    setIncidentFailure(null)
    returnFocus.current = true
    setReporting(false)
  }

  function changeForm(patch: Partial<IncidentForm>) {
    if (incident.pending) return
    setForm((previous) => ({ ...previous, ...patch }))
    // Sửa lựa chọn sau lỗi mạng/5xx: "Thử lại" (gửi lựa chọn cũ) không còn đúng, lần gửi sau là yêu cầu
    // mới. Lỗi của ô ghi chú cũng bỏ khi sửa.
    if (incident.retryable || incidentFailure?.view.field === 'note') {
      incident.reset()
      setIncidentFailure(null)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (lost || incident.pending || submit.notes.length > 0) return
    if (incident.retryable) {
      incident.retry()
      return
    }
    if (form.kind === '' || current.rtg_id === null) return
    setIncidentFailure(null)
    incident.run({
      orderId: current.id,
      body: incidentBody(
        { kind: form.kind, note: form.note },
        { target_version: current.target_version, rtg_id: current.rtg_id },
      ),
    })
  }

  function runAck() {
    if (lost || ackBusy || ack.pending || current.target_change === null) return
    onUserAction()
    setAckFailure(null)
    const slot = current.target?.code ?? t('queue.dash')
    ack.run({ orderId: current.id, body: { target_version: current.target_version }, slot })
  }

  /** "Thử lại" của "Đã xem": cùng Idempotency-Key, cùng thân. */
  function retryAck() {
    if (lost || ackBusy || !ack.retryable || ack.pending) return
    ack.retry()
  }

  /** "Thử lại" trong bước hai: cùng Idempotency-Key, cùng thân. */
  function retryIncident() {
    if (lost || !incident.retryable || incident.pending) return
    incident.retry()
  }

  const offlineLine = (
    <p id={offlineNoteId} data-slot="cabin-offline" className={cn(noteText, 'text-pretty text-slate')}>
      {t('cabin.connection.blocked')}
    </p>
  )

  const note = reporting ? (
    submit.notes.length > 0 ? (
      <div className="flex flex-col gap-2">
        {submit.notes.map((item) =>
          item === 'offline' ? (
            <div key={item}>{offlineLine}</div>
          ) : (
            <p
              key={item}
              id={submitNoteId}
              data-slot="cabin-incident-blocked"
              data-note={item}
              className={cn(noteText, 'text-pretty text-slate')}
            >
              {t(SUBMIT_NOTE_KEYS[item])}
            </p>
          ),
        )}
      </div>
    ) : undefined
  ) : undoShown ? (
    // Nút "Hoàn tác" ở chỗ nút chính: chỉ phụ đề mã lệnh (và dòng mất kết nối); dòng lý do của nút chính
    // lệnh kế (tạm dừng, ô đích đổi) hiện lại khi nút đó quay lại.
    <UndoNote undo={undo.button} lost={lost} field={field} ids={{ hint: undoHintId, offline: offlineNoteId }} />
  ) : suspended || targetBlocked || shownFailure || offlineNote ? (
    <div className="flex flex-col gap-2">
      {suspended && (
        <p id={noteId} data-slot="cabin-blocked" className={cn(noteText, 'text-pretty text-slate')}>
          {t('cabin.action.suspended')}
        </p>
      )}
      {targetBlocked && (
        <p id={targetNoteId} data-slot="cabin-target-blocked" className={cn(noteText, 'text-pretty text-slate')}>
          {t('cabin.targetChange.blocked')}
        </p>
      )}
      {shownFailure && (
        <div role="alert" data-slot="cabin-action-error" className="flex flex-col gap-2">
          <p className={cn(errorText, 'flex items-start gap-2 font-semibold text-destructive')}>
            <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
            <span className="min-w-0 break-words">
              {shownFailure.message}
              {shownFailure.extraKey && <> {t(shownFailure.extraKey)}</>}
            </span>
          </p>
          {shownFailure.retry && (
            <Button
              type="button"
              variant="secondary"
              className={retryClass}
              pending={action.pending}
              aria-disabled={lost || undefined}
              aria-describedby={offlineNote ? offlineNoteId : undefined}
              onClick={retry}
            >
              {action.pending ? t('cabin.action.retrying') : t('cabin.action.retry')}
            </Button>
          )}
        </div>
      )}
      {offlineNote && offlineLine}
    </div>
  ) : undefined

  const submitDescribedBy =
    submit.notes.map((item) => (item === 'offline' ? offlineNoteId : submitNoteId)).join(' ') || undefined

  const exception = reporting ? (
    <ExceptionButton
      type="button"
      data-slot="cabin-incident-cancel"
      aria-disabled={incident.pending || undefined}
      onClick={cancelReport}
    >
      {t('cabin.incident.cancel')}
    </ExceptionButton>
  ) : (
    report && (
      <ExceptionButton
        ref={reportRef}
        type="button"
        data-slot="cabin-report"
        aria-disabled={report.blocked !== null || undefined}
        aria-describedby={report.blocked === 'offline' ? offlineNoteId : undefined}
        onClick={openReport}
      >
        {t('cabin.incident.report')}
      </ExceptionButton>
    )
  )

  const primary = reporting ? (
    <PrimaryButton
      ref={primaryRef}
      type="submit"
      form={formId}
      data-slot="cabin-incident-submit"
      pending={submit.pending}
      aria-disabled={submit.notes.length > 0 || undefined}
      aria-describedby={submitDescribedBy}
    >
      {t(submit.labelKey)}
    </PrimaryButton>
  ) : undoShown ? (
    // Cùng phần tử với nút chính (chỉ đổi thuộc tính): nút vừa bấm "Hoàn thành" giữ focus, và 1 giây khóa của
    // nút "Hoàn tác" chặn Enter lặp hay chạm đúp.
    <PrimaryButton
      ref={primaryRef}
      type="button"
      data-slot="cabin-undo"
      pending={undo.button.pending}
      aria-disabled={undo.button.blocked !== null || undefined}
      aria-describedby={undo.button.blocked === 'offline' ? `${undoHintId} ${offlineNoteId}` : undoHintId}
      onClick={undo.onPress}
    >
      {t(undo.button.labelKey)}
    </PrimaryButton>
  ) : (
    button && (
      <PrimaryButton
        ref={primaryRef}
        type="button"
        data-slot="cabin-primary"
        data-action={button.action}
        pending={button.pending}
        aria-disabled={button.blocked !== null || undefined}
        aria-describedby={
          suspended
            ? noteId
            : button.blocked === 'offline'
              ? offlineNoteId
              : targetBlocked
                ? targetNoteId
                : undefined
        }
        onClick={() => run(button.action)}
      >
        {t(button.labelKey)}
      </PrimaryButton>
    )
  )

  // Trong thẻ, ngay dưới dòng "Ô đích đổi": nút "Đã xem" và dòng lỗi của nó.
  const ackArea = changed && (
    <div data-slot="cabin-target-ack" className="flex flex-col gap-2">
      <Button
        type="button"
        variant="secondary"
        size={field ? 'field' : 'default'}
        className={field ? undefined : 'self-start'}
        ref={ackRef}
        data-slot="cabin-target-ack-button"
        pending={ack.pending}
        aria-disabled={lost || ackBusy || undefined}
        aria-describedby={lost ? offlineNoteId : undefined}
        onClick={runAck}
      >
        {ack.pending ? t('cabin.targetChange.acking') : t('cabin.targetChange.ack')}
      </Button>
      {shownAck && (
        <div role="alert" data-slot="cabin-target-ack-error" className="flex flex-col gap-2">
          <p className={cn(errorText, 'flex items-start gap-2 font-semibold text-destructive')}>
            <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
            <span className="min-w-0 break-words">
              {shownAck.message}
              {shownAck.extraKey && <> {t(shownAck.extraKey)}</>}
            </span>
          </p>
          {shownAck.retry && (
            <Button
              type="button"
              variant="secondary"
              className={cn(retryClass, !field && 'self-start')}
              pending={ack.pending}
              aria-disabled={lost || ackBusy || undefined}
              aria-describedby={lost ? offlineNoteId : undefined}
              onClick={retryAck}
            >
              {ack.pending ? t('cabin.action.retrying') : t('cabin.action.retry')}
            </Button>
          )}
        </div>
      )}
    </div>
  )

  const liveBanner = liveMessage && (
    <Banner variant="info" compact field={field} announce={false} data-live="new-orders">
      {liveMessage}
    </Banner>
  )
  // Chuỗi đảo (story 5.6 phần B): chữ đã dịch của `reshuffle`/`reshuffled` do máy chủ trả.
  const reshuffleText = (order: CabinOrderOut): string | null => {
    const line = reshuffleLine(order)
    return line ? t(line.key, line.values) : null
  }
  const reshuffled = reshuffledLine(current)
  const chainLine = reshuffleText(current) ?? (reshuffled ? t(reshuffled.key, reshuffled.values) : null)
  const preview = <OrderPreviewList orders={next} newIds={newIds} chainLineOf={reshuffleText} />

  // Máy tính: lưới hai cột (trái 2/3, phải 1/3), bốn hàng: thẻ, bước hai, hàng nút, phần còn lại. Khối nội
  // dung của FieldActions và vùng lệnh là `display: contents` nên thẻ, bước hai, hàng nút và cột phải là ô
  // của lưới; cột phải trải hết bốn hàng, chiều cao dư của nó dồn vào hàng cuối (1fr), nên hàng nút luôn
  // nằm ngay dưới thẻ (hoặc bước hai). Hàng không có gì (bước hai đóng) cao 0: khoảng cách giữa các ô cột
  // trái là `mt-4` của ô, không phải `gap`. Điện thoại: không thêm lớp nào.
  return (
    <FieldActions
      inline={!field}
      className={field ? undefined : DESKTOP_GRID}
      contentClassName={field ? undefined : 'contents'}
      actionsClassName={field ? undefined : 'col-start-1 row-start-3 mt-4'}
      note={note}
      exception={exception}
      primary={primary}
    >
      <div
        ref={regionRef}
        data-slot="cabin-orders"
        data-cabin-state={maintenance ? undefined : 'orders'}
        className={field ? 'flex min-w-0 flex-col gap-4' : 'contents'}
        onPointerDown={onRegionPointerDown}
      >
        <OrderCard
          order={current}
          now={now}
          warningHours={meta.data?.cutoff_warning_hours}
          newIds={newIds}
          ack={ackArea}
          chainLine={chainLine}
          className={field ? undefined : 'col-start-1 row-start-1'}
        />
        {reporting && (
          <section
            ref={stepRef}
            aria-labelledby={stepHeadingId}
            data-slot="cabin-incident"
            className={cn(
              'flex min-w-0 flex-col gap-4 rounded-xl border border-line bg-panel p-4',
              !field && 'col-start-1 row-start-2 mt-4',
            )}
            onFocus={() => {
              focusInStep.current = true
            }}
            onBlur={(event) => {
              // Focus sang chỗ khác trên trang; phần tử bị gỡ (bước hai tự đóng) thì `relatedTarget` rỗng.
              const to = event.relatedTarget
              if (to instanceof Node && !event.currentTarget.contains(to)) focusInStep.current = false
            }}
          >
            <h2 id={stepHeadingId} className={cn(errorText, 'font-semibold break-words text-ink')}>
              {t('cabin.incident.title', { code: current.code })}
            </h2>
            <form id={formId} noValidate onSubmit={handleSubmit} className="flex min-w-0 flex-col gap-4">
              <RadioGroup
                name={`${formId}-loai`}
                legend={t('cabin.incident.kindLegend')}
                required
                size={field ? 'field' : 'default'}
                options={incidentKinds(current.kind).map((value) => ({
                  value,
                  label: t(`cabin.incident.kind.${value}`),
                }))}
                value={form.kind}
                onChange={(kind) => changeForm({ kind })}
              />
              <ReasonField
                name="note"
                size={field ? 'field' : 'default'}
                label={t('cabin.incident.noteLabel')}
                required={noteRequired(form.kind)}
                hint={t('cabin.incident.noteHint', { max: REASON_MAX_LENGTH })}
                placeholder={t('cabin.incident.notePlaceholder')}
                value={form.note}
                onChange={(value) => changeForm({ note: value })}
                error={noteError}
                readOnly={incident.pending}
              />
            </form>
            {incidentAlert && (
              <div role="alert" data-slot="cabin-incident-error" className="flex flex-col gap-2">
                <p className={cn(errorText, 'flex items-start gap-2 font-semibold text-destructive')}>
                  <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
                  <span className="min-w-0 break-words">
                    {incidentAlert.message}
                    {incidentAlert.extraKey && <> {t(incidentAlert.extraKey)}</>}
                  </span>
                </p>
                {incidentAlert.retry && (
                  <Button
                    type="button"
                    variant="secondary"
                    className={retryClass}
                    pending={incident.pending}
                    aria-disabled={lost || undefined}
                    aria-describedby={submit.notes.includes('offline') ? offlineNoteId : undefined}
                    onClick={retryIncident}
                  >
                    {incident.pending ? t('cabin.action.retrying') : t('cabin.action.retry')}
                  </Button>
                )}
              </div>
            )}
          </section>
        )}
        {field ? (
          <>
            {liveBanner}
            {preview}
          </>
        ) : (
          // Cột phải: dải "Lệnh mới" rồi "Tiếp theo". Chỉ phần này đổi phần tử bọc khi qua 1024px (không có
          // control nào, không state). Không có lệnh kế tiếp và không có dải: tiêu đề "Tiếp theo" kèm câu mờ,
          // để cột phải không trống.
          <div data-slot="cabin-side" className="col-start-2 row-span-full flex min-w-0 flex-col gap-4">
            {liveBanner}
            {next.length === 0 && !liveBanner ? (
              <section aria-labelledby={noNextId} data-slot="order-next-empty" className="flex min-w-0 flex-col gap-1">
                <h2 id={noNextId} className="label-field text-slate">
                  {t('cabin.card.next')}
                </h2>
                <p className="body-sm text-muted-foreground">{t('cabin.card.noNext')}</p>
              </section>
            ) : (
              preview
            )}
          </div>
        )}
      </div>
    </FieldActions>
  )
}

/** Lưới hai cột của R1 máy tính (xem chú thích trong `CabinOrders`). */
const DESKTOP_GRID = 'grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] grid-rows-[auto_auto_auto_1fr] items-start gap-x-6 gap-y-0'

/** Nút của hàng thao tác: kiểu và cỡ do khung chọn. */
type ActionButton = (props: Omit<ButtonProps, 'variant' | 'size'>) => ReactNode

/** Nút phụ kiểu ngoại lệ cỡ app (R1 máy tính), vị trí của nút ngoại lệ hiện trường ("Báo sự cố", "Hủy"). */
function AppExceptionButton(props: Omit<ButtonProps, 'variant' | 'size'>) {
  return <Button variant="exception" {...props} />
}

function stateSentence(state: CabinState, t: TFunction): string {
  switch (state.kind) {
    case 'unassigned':
      return t('cabin.unassigned')
    case 'idle':
      return t('cabin.idle', { rtg: state.rtgCode })
    case 'maintenance':
      return t('cabin.maintenance', { rtg: state.rtgCode })
  }
}

/** Câu của dải "Lệnh mới" (cũng là câu vùng `aria-live` đọc một lần). */
function newOrdersText(message: NewOrdersMessage, t: TFunction): string {
  if (message.key === 'cabin.live.one') return t(message.key, { ...message.values, position: t(message.positionKey) })
  return t(message.key, { count: formatInteger(message.values.count), codes: message.values.codes })
}

/** Rung 200ms nếu trình duyệt hỗ trợ; thiếu API hoặc lỗi thì bỏ qua lặng lẽ. */
function vibrate() {
  try {
    navigator.vibrate?.(200)
  } catch {
    // Trình duyệt chặn rung (vd. chưa có tương tác): không làm gì.
  }
}

/** Giữ danh sách khi chạm. `start` (pointerdown trong vùng lệnh) ghi con trỏ theo `pointerId`, bật giữ và hủy
 *  hẹn bỏ giữ đang chờ. Hết con trỏ đang chạm thì hẹn bỏ giữ sau `HOLD_RELEASE_MS`:
 *  - chuột, bút: `pointerup`/`pointercancel` của con trỏ đó;
 *  - ngón tay: `pointerup`; `pointercancel` không tính (kéo thành cuộn thì trình duyệt hủy con trỏ ngay khi
 *    ngón tay còn trên màn), mà chờ `touchend`/`touchcancel` khi không còn ngón nào (`touches` rỗng);
 *  - trang ẩn (`visibilitychange` → hidden) hoặc cửa sổ mất focus (`blur`): coi như mọi con trỏ đã nhấc, để
 *    giữ không kẹt mãi khi không bao giờ có sự kiện nhấc tay. */
function useHold(): { holding: boolean; start: (event: ReactPointerEvent<HTMLDivElement>) => void } {
  const [holding, setHolding] = useState(false)
  const pointers = useRef(new Map<number, string>())
  const timer = useRef<number | null>(null)

  const cancelRelease = useCallback(() => {
    if (timer.current === null) return
    window.clearTimeout(timer.current)
    timer.current = null
  }, [])

  useEffect(() => {
    const active = pointers.current
    const scheduleRelease = () => {
      cancelRelease()
      timer.current = window.setTimeout(() => {
        timer.current = null
        setHolding(false)
      }, HOLD_RELEASE_MS)
    }
    /** Bỏ các con trỏ khớp `lifted`; vừa hết con trỏ thì hẹn bỏ giữ. */
    const lift = (lifted: (id: number, type: string) => boolean) => {
      if (active.size === 0) return
      for (const [id, type] of active) if (lifted(id, type)) active.delete(id)
      if (active.size === 0) scheduleRelease()
    }
    const onPointerUp = (event: PointerEvent) => lift((id) => id === event.pointerId)
    const onPointerCancel = (event: PointerEvent) => lift((id, type) => id === event.pointerId && type !== 'touch')
    const onTouchEnd = (event: TouchEvent) => {
      if ((event.touches?.length ?? 0) > 0) return
      lift((_, type) => type === 'touch')
    }
    // Cửa sổ mất focus (chỉ sự kiện của chính window: blur của phần tử không nổi bọt) hoặc trang ẩn.
    const onBlur = () => lift(() => true)
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') lift(() => true)
    }
    const options = { capture: true, passive: true }
    window.addEventListener('pointerup', onPointerUp, options)
    window.addEventListener('pointercancel', onPointerCancel, options)
    window.addEventListener('touchend', onTouchEnd, options)
    window.addEventListener('touchcancel', onTouchEnd, options)
    window.addEventListener('blur', onBlur)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('pointerup', onPointerUp, options)
      window.removeEventListener('pointercancel', onPointerCancel, options)
      window.removeEventListener('touchend', onTouchEnd, options)
      window.removeEventListener('touchcancel', onTouchEnd, options)
      window.removeEventListener('blur', onBlur)
      document.removeEventListener('visibilitychange', onVisibility)
      cancelRelease()
    }
  }, [cancelRelease])

  const start = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      pointers.current.set(event.pointerId, event.pointerType)
      cancelRelease()
      setHolding(true)
    },
    [cancelRelease],
  )

  return { holding, start }
}

interface Announcement {
  text: string
  seq: number
}

/** Câu cho vùng `aria-live`: rỗng lúc đầu; khóa trạng thái đổi (sau lần có dữ liệu đầu tiên) thì là câu
 *  của trạng thái mới; `announce` đặt câu của một kết quả thao tác. Điều chỉnh state ngay lúc render khi
 *  khóa đổi, không qua effect. */
function useAnnouncement(key: string | null, sentence: string): [Announcement, (text: string) => void] {
  const [seenKey, setSeenKey] = useState<string | null>(key)
  const [announcement, setAnnouncement] = useState<Announcement>({ text: '', seq: 0 })
  if (key !== null && key !== seenKey) {
    if (seenKey !== null) setAnnouncement((previous) => ({ text: sentence, seq: previous.seq + 1 }))
    setSeenKey(key)
  }
  const announce = useCallback((text: string) => setAnnouncement((previous) => ({ text, seq: previous.seq + 1 })), [])
  return [announcement, announce]
}
