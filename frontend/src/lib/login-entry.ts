// Lối vào của form đăng nhập C2 (/dang-nhap?loi-vao=…). Máy chủ chỉ cho tài khoản Khách hàng
// vào ở lối khách hàng và tài khoản nhân viên cảng vào ở lối nội bộ
// (mis/identity/adapters.py `wrong_entry_code`), nên lần đăng nhập gửi lối đang dùng trong
// header; URL đăng nhập của allauth giữ nguyên. Không import alias `@/` để test đơn vị chạy
// thẳng bằng `node --test`.

export type EntryPoint = 'noi-bo' | 'khach-hang'

export const ENTRY_HEADER = 'X-MIS-Loi-Vao'

/** Giá trị `loi-vao` của URL; thiếu hoặc lạ thì undefined (trang coi là lối nội bộ, máy chủ
 *  cũng vậy khi thiếu header). */
export function parseEntry(value: unknown): EntryPoint | undefined {
  return value === 'khach-hang' || value === 'noi-bo' ? value : undefined
}

/** Header lối vào gửi kèm POST đăng nhập. */
export function entryHeaders(entry: EntryPoint): Record<string, string> {
  return { [ENTRY_HEADER]: entry }
}

/** Khóa localStorage nhớ lối của lần đăng nhập thành công gần nhất trên máy này. */
export const ENTRY_STORAGE_KEY = 'mis.loi-vao'

/** Phần của Web Storage mà hai hàm dưới cần (test truyền bản giả). */
export interface EntryStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

function defaultStorage(): EntryStorage | undefined {
  return (globalThis as { localStorage?: EntryStorage }).localStorage
}

/** Ghi lối vừa đăng nhập thành công. Không ghi được (chặn storage, chế độ riêng tư) thì bỏ qua. */
export function rememberEntry(entry: EntryPoint, storage?: EntryStorage): void {
  try {
    ;(storage ?? defaultStorage())?.setItem(ENTRY_STORAGE_KEY, entry)
  } catch {
    // Không nhớ được thì lần sau về C2 lối nội bộ như trước.
  }
}

/** Lối đã nhớ; chưa nhớ, giá trị lạ hoặc không đọc được thì undefined. */
export function rememberedEntry(storage?: EntryStorage): EntryPoint | undefined {
  try {
    return parseEntry((storage ?? defaultStorage())?.getItem(ENTRY_STORAGE_KEY))
  } catch {
    return undefined
  }
}

/** Search `loi-vao` cho các lối về C2 (đăng xuất, hết phiên, chưa đăng nhập, X1): khách hàng
 *  đã đăng nhập ở máy này thì về lối khách hàng; không thì C2 trơn (lối nội bộ). */
export function rememberedEntrySearch(storage?: EntryStorage): { 'loi-vao'?: 'khach-hang' } {
  return rememberedEntry(storage) === 'khach-hang' ? { 'loi-vao': 'khach-hang' } : {}
}
