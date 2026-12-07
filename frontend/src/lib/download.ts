// Lưu file máy chủ trả về (story 2.10 phần C: file mẫu và danh sách lỗi của D8). Client sinh
// (src/client) đọc phản hồi xlsx thành Blob; tên file nằm ở header `Content-Disposition` của
// phản hồi, nên nơi gọi đọc `result.response.headers` trước khi `unwrap`, lấy tên bằng
// `fileNameFrom`, rồi lưu bằng `saveBlob`.
//
// `fileNameFrom` là hàm thuần ở src/lib/download-name.ts (test đơn vị không có DOM); `saveBlob` cần
// DOM.

import { unwrap, type SdkResult } from '@/lib/api'
import { fileNameFrom } from '@/lib/download-name'

export { fileNameFrom }
export type { HeaderSource } from '@/lib/download-name'

/** Thời gian giữ URL tạm của Blob trước khi thu hồi (FileSaver.js dùng 40 giây). */
const REVOKE_DELAY_MS = 30_000

/** Lưu Blob thành file tên `name` qua thẻ `<a download>` tạm (trình duyệt hiện hộp lưu hoặc lưu
 *  vào thư mục tải về). URL tạm được thu hồi sau `REVOKE_DELAY_MS`. */
export function saveBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.rel = 'noopener'
  link.style.display = 'none'
  document.body.append(link)
  link.click()
  link.remove()
  // Vài trình duyệt đọc URL khá lâu sau khi `click()` trả về (như FileSaver.js): thu hồi muộn.
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_DELAY_MS)
}

/** Lưu file máy chủ trả về (gọi client sinh với `parseAs: 'blob'`); tên file theo `Content-Disposition`,
 *  không có thì `fallback`. Lỗi (mạng, 4xx, 5xx) ném ApiError như `unwrap`. */
export async function saveDownload(call: Promise<SdkResult<Blob | File>>, fallback: string): Promise<void> {
  const result = await call
  // Đọc header trước `unwrap`: `unwrap` chỉ trả phần dữ liệu.
  const name = fileNameFrom(result.response?.headers, fallback)
  const blob = await unwrap(Promise.resolve(result))
  saveBlob(blob, name)
}
