// Tên file trong header `Content-Disposition` (story 2.10 phần C), phần thuần của
// src/lib/download.ts: không dùng DOM, nên test đơn vị (tests/unit/download.test.ts, cấu hình
// tsconfig.node.json không có lib DOM) import thẳng file này. Màn hình import từ src/lib/download.ts.

/** Phần của `Headers` mà `fileNameFrom` dùng (để test không cần dựng `Headers` thật). */
export interface HeaderSource {
  get: (name: string) => string | null
}

// RFC 6266 / RFC 5987: `filename*=UTF-8''<mã %>` (có thể kèm thẻ ngôn ngữ giữa hai dấu ').
const EXTENDED_NAME = /(?:^|;)\s*filename\*\s*=\s*([^']*)'[^']*'([^;]*)/i
// `filename="..."` (trong ngoặc kép, `\"` là dấu ngoặc trong tên) hoặc `filename=token`.
const QUOTED_NAME = /(?:^|;)\s*filename\s*=\s*"((?:[^"\\]|\\.)*)"/i
const TOKEN_NAME = /(?:^|;)\s*filename\s*=\s*([^";]+)/i
// Ký tự điều khiển (C0, DEL, C1) không được có trong tên file lưu xuống máy.
// eslint-disable-next-line no-control-regex
const CONTROL_CHARS = /[\u0000-\u001f\u007f-\u009f]/g

/** Tên file trong `Content-Disposition` của phản hồi; không có header, không có tên, hoặc tên
 *  không đọc được thì `fallback`. `filename*` (UTF-8, mã %) thắng `filename` khi nó ra một tên dùng
 *  được. Tên chỉ giữ phần
 *  sau dấu `/` hay `\` cuối cùng và bỏ ký tự điều khiển. */
export function fileNameFrom(headers: HeaderSource | null | undefined, fallback: string): string {
  const value = headers?.get('Content-Disposition')
  if (!value) return fallback
  // Làm sạch từng ứng viên: `filename*` ra tên rỗng hay `..` thì vẫn dùng được `filename`.
  return clean(extendedName(value)) ?? clean(quotedName(value)) ?? clean(tokenName(value)) ?? fallback
}

function extendedName(value: string): string | null {
  const match = EXTENDED_NAME.exec(value)
  if (!match) return null
  const charset = match[1].trim().toLowerCase()
  if (charset !== 'utf-8' && charset !== 'utf8') return null
  try {
    return decodeURIComponent(match[2].trim())
  } catch {
    // Mã % hỏng: dùng `filename` thường nếu có.
    return null
  }
}

function quotedName(value: string): string | null {
  const match = QUOTED_NAME.exec(value)
  return match ? match[1].replace(/\\(.)/g, '$1') : null
}

function tokenName(value: string): string | null {
  const match = TOKEN_NAME.exec(value)
  return match ? match[1].trim() : null
}

function clean(name: string | null): string | null {
  if (name === null) return null
  const base = name.split(/[/\\]/).pop() ?? ''
  const result = base.replace(CONTROL_CHARS, '').trim()
  return result === '' || result === '.' || result === '..' ? null : result
}
