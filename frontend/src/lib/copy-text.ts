// Sao chép một chuỗi (mã lượt `LX-…`, mật khẩu tạm) vào clipboard, kèm phương án dự phòng (story
// 3.3; mẫu đầu tiên ở src/features/accounts/temporary-password-banner.tsx).
//
// - Có Clipboard API (`navigator.clipboard`, chỉ có ở trang an toàn: HTTPS hoặc localhost) thì ghi
//   đúng chuỗi được đưa vào, liền, không thêm khoảng trắng.
// - Không có API (trang HTTP mở qua LAN, trình duyệt cũ) hoặc ghi lỗi (bị từ chối quyền) thì gọi
//   `fallback`: màn bôi chọn chữ trên trang để người dùng tự chép (Ctrl+C, menu của trình duyệt), rồi
//   báo câu "chưa sao chép được".
//
// Không dùng kiểu DOM (`Navigator`, `HTMLElement`): test đơn vị (tests/unit/truck-visits.test.ts) chạy
// bằng node và import file này bằng đường dẫn tương đối.

/** Phần của Clipboard API mà hàm dùng. */
export interface ClipboardWriter {
  writeText: (text: string) => Promise<void>
}

export type CopyResult = 'copied' | 'failed'

/** Clipboard của trình duyệt đang chạy; không có (node, trang không an toàn) thì undefined. */
export function browserClipboard(): ClipboardWriter | undefined {
  const navigator = (globalThis as { navigator?: { clipboard?: ClipboardWriter } }).navigator
  return navigator?.clipboard ?? undefined
}

/** Ghi `text` vào `clipboard` (không truyền khóa này thì clipboard của trình duyệt; truyền `undefined` là
 *  không có clipboard). Không có clipboard hoặc ghi lỗi thì gọi `fallback` (bôi chọn) và trả `failed`;
 *  `fallback` tự ném lỗi cũng không làm hàm ném. */
export async function copyText(
  text: string,
  options: { clipboard?: ClipboardWriter; fallback?: () => void } = {},
): Promise<CopyResult> {
  const clipboard = 'clipboard' in options ? options.clipboard : browserClipboard()
  const { fallback } = options
  try {
    if (!clipboard) throw new Error('Clipboard API không có')
    await clipboard.writeText(text)
    return 'copied'
  } catch {
    try {
      fallback?.()
    } catch {
      // Không bôi chọn được: vẫn báo "chưa sao chép được".
    }
    return 'failed'
  }
}

/** Phần của DOM mà `selectContents` dùng (kiểu cấu trúc, để file không cần kiểu DOM). */
interface SelectionLike {
  selectAllChildren: (node: never) => void
}

/** Bôi chọn toàn bộ chữ trong `element` (phương án dự phòng của `copyText`). */
export function selectContents(element: unknown) {
  const selection = (globalThis as { getSelection?: () => SelectionLike | null }).getSelection?.()
  if (!element || !selection) return
  selection.selectAllChildren(element as never)
}
