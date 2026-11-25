import { queryOptions } from '@tanstack/react-query'
import { useState } from 'react'

import { downloadImportErrors, downloadImportTemplate, getImport, listImportKinds, type ImportOut } from '@/client'
import { isActivePhase } from '@/features/imports/rules'
import { unwrap, type SdkResult } from '@/lib/api'
import { fileNameFrom, saveBlob } from '@/lib/download'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Khóa react-query và cách đọc của D8 · Import, qua client sinh (src/client):
// - GET /api/imports/kinds: các loại import, kèm cột của mẫu. Đọc một lần mỗi lần mở màn.
// - GET /api/imports/{id}: một lần import, kèm kết quả từng dòng của cả hai pha. Chỉ poll (qua
//   `usePolledQuery`, AD-27) khi lần import đang ở pha VALIDATING hoặc COMMITTING; pha đã xong thì
//   tắt poll (`enabled: false`) để không đọc lại mỗi 3 giây một bản tới 5.000 dòng. Dữ liệu vẫn ở
//   trong cache; "Nhập" và "Thử lại" gọi `refresh()` để đọc lại, pha mới đang chạy thì poll lại.
// - File mẫu, danh sách lỗi: Blob, tên file lấy từ `Content-Disposition` (src/lib/download.ts).

export const importKeys = {
  all: ['imports'] as const,
  kinds: ['imports', 'kinds'] as const,
  detail: (id: number) => ['imports', 'detail', id] as const,
}

export const importKindsQuery = queryOptions({
  queryKey: importKeys.kinds,
  queryFn: () => unwrap(listImportKinds()),
  // Lỗi thì hiện ngay kèm "Thử lại"; không tự tải lại khi quay lại tab.
  retry: false,
  refetchOnWindowFocus: false,
})

/** Lần import `id`: lần tải đầu, rồi poll khi pha còn chạy ở worker. */
export function useImportRun(id: number): PolledQuery<ImportOut> {
  // Pha của lần import đã xong (không VALIDATING, COMMITTING) ở lần đọc gần nhất: tắt poll. Đặt
  // ngay trong lúc vẽ khi dữ liệu mới về (mẫu "state theo prop" của React), nên không có lần poll
  // nào chen giữa.
  const [settled, setSettled] = useState(false)
  const run = usePolledQuery<ImportOut>({
    queryKey: importKeys.detail(id),
    queryFn: (request) => unwrap(getImport({ path: { import_id: id }, ...request })),
    enabled: !settled,
  })
  const phase = run.data?.phase
  const done = phase !== undefined && !isActivePhase(phase)
  if (phase !== undefined && done !== settled) setSettled(done)
  return run
}

/** Lưu file máy chủ trả về; tên file theo `Content-Disposition`, không có thì `fallback`. Lỗi
 *  (mạng, 4xx, 5xx) ném ApiError như `unwrap`. */
async function saveDownload(call: Promise<SdkResult<Blob | File>>, fallback: string): Promise<void> {
  const result = await call
  // Đọc header trước `unwrap`: `unwrap` chỉ trả phần dữ liệu.
  const name = fileNameFrom(result.response?.headers, fallback)
  const blob = await unwrap(Promise.resolve(result))
  saveBlob(blob, name)
}

export function downloadTemplate(kind: string): Promise<void> {
  return saveDownload(
    downloadImportTemplate({ path: { kind }, parseAs: 'blob' }),
    `mau-import-${kind.toLowerCase().replaceAll('_', '-')}.xlsx`,
  )
}

export function downloadErrors(id: number): Promise<void> {
  return saveDownload(downloadImportErrors({ path: { import_id: id }, parseAs: 'blob' }), `loi-import-${id}.xlsx`)
}
