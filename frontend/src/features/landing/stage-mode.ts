import type { StageMode } from './scroll.ts'

// Chọn chế độ landing (UX-DR68, AD-27, story 9.1): `stage` khi máy có WebGL và người dùng không bật
// giảm chuyển động; còn lại là bản tĩnh `no-stage`. Kiểm cả hai **trước** khi 9.3 tải `three`.
// File này là hàm thuần nhận `window` qua tham số (test đơn vị không có DOM); hook `useStageMode`
// và `useMediaQuery` ở use-stage-mode.ts.
//
// Media query có lớp bảo vệ: không có `window.matchMedia`, hoặc MediaQueryList chỉ có
// `addListener`/`removeListener` (Safari cũ), thì dùng bản cũ hoặc bỏ qua; route không bao giờ lỗi.

export type { StageMode }

export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)'

interface CanvasLike {
  getContext(contextId: string): unknown
}

interface MediaQueryListLike {
  matches: boolean
  addEventListener?(type: 'change', listener: () => void): void
  removeEventListener?(type: 'change', listener: () => void): void
  addListener?(listener: () => void): void
  removeListener?(listener: () => void): void
}

/** Phần của `window` mà media query cần (test truyền bản giả). */
export interface MediaWindow {
  matchMedia?: (query: string) => MediaQueryListLike
}

/** Phần của `window` mà việc chọn chế độ cần. */
export interface StageWindow extends MediaWindow {
  document: { createElement(tagName: 'canvas'): CanvasLike }
}

function mediaList(win: MediaWindow, query: string): MediaQueryListLike | null {
  try {
    return typeof win.matchMedia === 'function' ? (win.matchMedia(query) ?? null) : null
  } catch {
    return null
  }
}

/** Media query có khớp không; không đọc được thì coi như không khớp. */
export function matchesMedia(win: MediaWindow, query: string): boolean {
  return mediaList(win, query)?.matches === true
}

/** Nghe thay đổi của một media query; trả hàm hủy. */
export function watchMedia(win: MediaWindow, query: string, onChange: () => void): () => void {
  const list = mediaList(win, query)
  if (!list) return () => {}
  if (typeof list.addEventListener === 'function') {
    list.addEventListener('change', onChange)
    return () => list.removeEventListener?.('change', onChange)
  }
  if (typeof list.addListener === 'function') {
    list.addListener(onChange)
    return () => list.removeListener?.(onChange)
  }
  return () => {}
}

/** Máy có WebGL không: thử `webgl2` rồi `webgl` trên một canvas tạm, trả context ngay sau đó. */
export function hasWebGL(doc: StageWindow['document']): boolean {
  try {
    const canvas = doc.createElement('canvas')
    const gl = (canvas.getContext('webgl2') ?? canvas.getContext('webgl')) as {
      getExtension?: (name: string) => { loseContext?: () => void } | null
    } | null
    if (!gl) return false
    gl.getExtension?.('WEBGL_lose_context')?.loseContext?.()
    return true
  } catch {
    return false
  }
}

/** Chế độ landing. `webgl` truyền vào khi đã kiểm (hook kiểm một lần), không thì kiểm ngay. */
export function detectStageMode(win: StageWindow, webgl: boolean = hasWebGL(win.document)): StageMode {
  return webgl && !matchesMedia(win, REDUCED_MOTION_QUERY) ? 'stage' : 'no-stage'
}
