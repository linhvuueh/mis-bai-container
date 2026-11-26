import { useRouter, useRouterState } from '@tanstack/react-router'
import { Search } from 'lucide-react'
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { isUnder } from '@/features/shell/screens'
import { TOP_BAR_SEARCH_SLOT } from '@/features/shell/use-screen-heading'
import {
  CONTAINER_NUMBER_LENGTH,
  isContainerSearch,
  isValidContainerNumber,
  normalizeContainerNumber,
} from '@/lib/container-number'
import { cn } from '@/lib/utils'

// Ô tìm container ở top bar (UX-DR7, story 2.9): `type="search"` rộng 200px, cao 44px, icon tìm bên
// trái, nhãn ẩn "Tìm container". Phím `/` ở bất kỳ đâu (trừ khi đang gõ trong một ô nhập khác) đưa
// con trỏ vào ô. Tìm chạy sau 300 ms ngừng gõ (Enter thì chạy ngay); chuỗi rỗng thì không làm gì:
// - đủ 11 ký tự và đúng chữ số kiểm tra (src/lib/container-number.ts): mở /container/<số>;
// - còn lại (gõ dở, hoặc 11 ký tự sai chữ số kiểm tra): mở /container?so=<đoạn đã chuẩn hóa>;
// - đoạn không tìm được (ký tự lạ, quá 11 ký tự): không điều hướng; ô mang `aria-invalid` và câu
//   sai dạng đọc qua vùng `aria-live` ẩn (ô chỉ rộng 200px).
// Tìm đúng trang đang mở (Enter lần nữa, thêm khoảng trắng) thì không làm gì.
// Lần điều hướng đầu từ màn khác thêm vào lịch sử; các lần gõ tiếp khi đang ở D7 thì `replace`,
// nên Back về màn trước khi tìm. Không có dropdown gợi ý hay command palette.
//
// Mỗi màn dựng lại khung (top bar) của nó, nên đổi màn thì ô này cũng được dựng lại. Để gõ tiếp
// không bị ngắt, chữ đang gõ và việc "đang giữ con trỏ" được trao qua `handoff` (cấp module): ô
// mới dựng trong lúc trao nhận lại chữ, nhận con trỏ (trước khi màn mới đưa focus về h1, xem
// src/features/shell/use-screen-heading.ts) và tìm tiếp nếu người dùng đã gõ thêm trong lúc
// chuyển màn. Ô mới chỉ nhận khi nó dựng đúng ở địa chỉ đích của lần tìm (`handoff.href`): đổi
// màn theo cách khác (vd. bấm menu ngay sau khi tìm ở D7, trước khi hạn được bỏ) thì ô mới để
// trống, h1 nhận con trỏ.

/** Thời gian ngừng gõ trước khi tìm (UX-DR7). */
const SEARCH_DEBOUNCE_MS = 300
/** Trao nhận còn hiệu lực trong chừng này (chờ route guard); điều kiện chính là ô mới dựng đúng ở
 *  địa chỉ đích (`handoff.href`), hạn chỉ chặn trường hợp người dùng quay lại địa chỉ đó rất lâu sau. */
const HANDOFF_MS = 10_000
const D7_PATH = '/container'

const handoff = {
  /** Chữ đang gõ (thô). */
  text: '',
  /** Đoạn đã chuẩn hóa của lần tìm vừa điều hướng. */
  searched: '',
  /** Hạn trao nhận (ms); 0 là không có. */
  until: 0,
  /** Địa chỉ đích (`href`) của lần tìm vừa điều hướng; '' là không có. Chỉ ô dựng đúng ở địa
   *  chỉ này mới nhận lại chữ và con trỏ. Bấm menu sang màn khác trước khi hạn được bỏ thì ô mới
   *  để trống. */
  href: '',
}

/** Ô vừa dựng ở `href` có đang được trao nhận không: còn hạn và đúng địa chỉ đích. */
function isHandoffTarget(href: string): boolean {
  return handoff.until > Date.now() && handoff.href === href
}

/** Kết thúc trao nhận (ô đích đã nhận, hay người dùng đã sang chỗ khác): bỏ hạn và địa chỉ đích. */
function endHandoff(): void {
  handoff.until = 0
  handoff.href = ''
}

export function ContainerSearch() {
  const { t } = useTranslation()
  const router = useRouter()
  const inputId = useId()
  const statusId = `${inputId}-kiem-tra`
  const inputRef = useRef<HTMLInputElement>(null)
  const timer = useRef<number | undefined>(undefined)
  // Ô của màn mới dựng đúng ở địa chỉ đích trong lúc trao nhận: nhận lại chữ và con trỏ. Ô dựng ở
  // chỗ khác (vd. bấm menu giữa chừng) nghĩa là trao nhận đã bị bỏ: kết thúc luôn, để Back về địa
  // chỉ đích trong hạn không giành con trỏ khỏi h1.
  const [restoring] = useState(() => isHandoffTarget(router.state.location.href))
  const [text, setText] = useState(() => {
    if (!restoring) {
      handoff.text = ''
      endHandoff()
    }
    return handoff.text
  })
  const typed = normalizeContainerNumber(text)
  const invalid = typed !== '' && !isContainerSearch(typed)

  function search(value: string) {
    window.clearTimeout(timer.current)
    timer.current = undefined
    const normalized = normalizeContainerNumber(value)
    if (!normalized || !isContainerSearch(normalized)) return
    const target =
      normalized.length === CONTAINER_NUMBER_LENGTH && isValidContainerNumber(normalized)
        ? ({ to: '/container/$number', params: { number: normalized } } as const)
        : ({ to: '/container', search: { so: normalized } } as const)
    // Đã ở đúng trang đó: không đổi màn nên không trao nhận (hạn trao nhận sẽ không được bỏ).
    const href = router.buildLocation(target).href
    if (href === router.state.location.href) return
    const replace = isUnder(router.state.location.pathname, D7_PATH)
    handoff.searched = normalized
    handoff.href = href
    handoff.until = Date.now() + HANDOFF_MS
    void router.navigate({ ...target, replace })
  }

  function schedule(value: string) {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => search(value), SEARCH_DEBOUNCE_MS)
  }

  // Phím `/`: đưa con trỏ vào ô, trừ khi đang gõ trong một ô nhập khác.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return
      if (isEditable(event.target)) return
      event.preventDefault()
      inputRef.current?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  // Trao nhận: chạy trước effect của màn (useLayoutEffect), nên h1 không lấy mất con trỏ.
  useLayoutEffect(() => {
    if (!restoring) return
    endHandoff()
    const input = inputRef.current
    if (input) {
      input.focus({ preventScroll: true })
      input.setSelectionRange(input.value.length, input.value.length)
    }
    // Người dùng đã gõ thêm trong lúc chuyển màn: tìm tiếp theo chữ mới.
    if (normalizeContainerNumber(handoff.text) !== handoff.searched) schedule(handoff.text)
    // Chỉ chạy khi ô vừa dựng (`restoring` không đổi).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restoring])

  // Màn đã đổi xong mà ô này vẫn còn (cùng route, vd. chỉ đổi `?so=`): không cần trao nhận, kết
  // thúc, để quay lại đúng địa chỉ đó trong hạn (Back) không lấy lại chữ và con trỏ.
  const resolvedHref = useRouterState({ select: (state) => state.resolvedLocation?.href })
  const mountedHref = useRef(resolvedHref)
  useEffect(() => {
    if (resolvedHref !== mountedHref.current) endHandoff()
  }, [resolvedHref])

  useEffect(() => () => window.clearTimeout(timer.current), [])

  return (
    <div role="search" className="relative w-[200px] max-w-full shrink-0">
      <label htmlFor={inputId} className="sr-only">
        {t('shell.search.label')}
      </label>
      <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-slate" />
      <input
        ref={inputRef}
        id={inputId}
        type="search"
        aria-invalid={invalid || undefined}
        aria-describedby={statusId}
        data-slot={TOP_BAR_SEARCH_SLOT}
        value={text}
        placeholder={t('shell.search.placeholder')}
        autoCapitalize="characters"
        autoCorrect="off"
        autoComplete="off"
        spellCheck={false}
        enterKeyHint="search"
        onChange={(event) => {
          setText(event.target.value)
          handoff.text = event.target.value
          schedule(event.target.value)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            search(event.currentTarget.value)
          }
        }}
        className={cn(
          'body-sm block h-11 w-full min-w-0 rounded-full border border-input bg-panel pr-3 pl-9 text-ink',
          'transition-[border-color] duration-(--m-out) ease-control hover:border-ink hover:duration-(--m-in)',
          'placeholder:text-muted-foreground motion-reduce:transition-none',
          'aria-invalid:border-2 aria-invalid:border-destructive aria-invalid:pl-[35px] aria-invalid:hover:border-destructive',
        )}
      />
      <span id={statusId} aria-live="polite" data-slot="top-bar-search-status" className="sr-only">
        {invalid ? t('containers.number.format') : ''}
      </span>
    </div>
  )
}

/** Kiểu `<input>` không nhận chữ gõ vào (phím `/` ở đây vẫn đưa con trỏ vào ô tìm). */
const NON_TEXT_INPUTS = new Set(['button', 'checkbox', 'color', 'file', 'hidden', 'image', 'radio', 'range', 'reset', 'submit'])

/** Phần tử đang nhận phím là chỗ gõ chữ (ô nhập chữ, vùng chữ, ô chọn, vùng sửa được). */
function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  if (target instanceof HTMLInputElement) return !NON_TEXT_INPUTS.has(target.type)
  return target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement
}
