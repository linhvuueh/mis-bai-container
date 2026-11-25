// Số container ISO 6346 ở máy khách (UX-DR14, story 2.9): nơi duy nhất trong SPA kiểm chữ số
// kiểm tra. Cùng thuật toán và cùng luật chuẩn hóa với mis/containers/rules/iso6346.py; máy chủ
// vẫn là nơi kết luận (422 ở `number`), máy khách chỉ báo sớm. Hàm thuần, không import gì (test
// đơn vị chạy bằng `node --test`, tests/unit/container-number.test.ts).
//
// Số gồm 11 ký tự: 3 chữ mã chủ sở hữu, 1 chữ loại thiết bị (U, J hoặc Z), 6 chữ số sê-ri và 1 chữ
// số kiểm tra, vd. `TCXU0759543`. Chữ số kiểm tra: giá trị chữ cái từ A = 10, bỏ các bội số của
// 11 (A=10, B=12, … K=21, L=23, … U=32, V=34, … Z=38), chữ số giữ nguyên giá trị; tổng
// `giá trị × 2^vị trí` (vị trí từ 0) mod 11, kết quả 10 tính là 0.

export const CONTAINER_NUMBER_LENGTH = 11

const NUMBER_PATTERN = /^[A-Z]{3}[UJZ][0-9]{7}$/
const SEARCH_PATTERN = /^[A-Z0-9]{1,11}$/
const CHECK_DIGIT_MODULUS = 11
// Khoảng trắng như `str.split()` của Python (gồm cả khoảng trắng Unicode; bỏ qua các ký tự
// điều khiển phân cách U+001C–U+001F, không gõ được từ bàn phím).
const WHITESPACE = /[\s\u0085]+/g

const VALUES: ReadonlyMap<string, number> = (() => {
  const values = new Map<string, number>()
  let value = 10
  for (let code = 65; code <= 90; code += 1) {
    if (value % CHECK_DIGIT_MODULUS === 0) value += 1
    values.set(String.fromCharCode(code), value)
    value += 1
  }
  for (let digit = 0; digit <= 9; digit += 1) values.set(String(digit), digit)
  return values
})()

/** Câu lỗi của ô số container (chữ dịch do nơi gọi truyền vào). */
export interface ContainerNumberMessages {
  /** Ô trống. */
  required: string
  /** Không đúng dạng 4 chữ cái (chữ thứ tư U, J, Z) và 7 chữ số. */
  format: string
  /** Đúng dạng nhưng sai chữ số kiểm tra. */
  checkDigit: string
}

/** Số container như máy chủ lưu: bỏ mọi khoảng trắng (cả ở giữa), viết hoa. Chỉ viết hoa khi
 *  chuỗi toàn ASCII, như máy chủ (tránh "ß" thành "SS"). */
export function normalizeContainerNumber(raw: string): string {
  const joined = raw.replace(WHITESPACE, '')
  return isAscii(joined) ? joined.toUpperCase() : joined
}

function isAscii(text: string): boolean {
  for (let index = 0; index < text.length; index += 1) {
    if (text.charCodeAt(index) > 0x7f) return false
  }
  return true
}

/** Chữ số kiểm tra của 10 ký tự đầu (chữ hoa, chữ số); sai dạng thì null. */
export function containerCheckDigit(prefix: string): number | null {
  if (prefix.length !== CONTAINER_NUMBER_LENGTH - 1) return null
  let total = 0
  for (let position = 0; position < prefix.length; position += 1) {
    const value = VALUES.get(prefix[position])
    if (value === undefined) return null
    total += value * 2 ** position
  }
  return (total % CHECK_DIGIT_MODULUS) % 10
}

/** Câu lỗi của số container (chuẩn hóa trước khi kiểm), null là hợp lệ. */
export function checkContainerNumber(text: string, messages: ContainerNumberMessages): string | null {
  const problem = containerNumberProblem(text)
  return problem === null ? null : messages[problem]
}

/** Lỗi của số container dạng mã (`checkContainerNumber` soạn câu), null là hợp lệ. */
export function containerNumberProblem(text: string): keyof ContainerNumberMessages | null {
  const number = normalizeContainerNumber(text)
  if (!number) return 'required'
  if (!NUMBER_PATTERN.test(number)) return 'format'
  if (containerCheckDigit(number.slice(0, -1)) !== Number(number.slice(-1))) return 'checkDigit'
  return null
}

/** Số container hợp lệ (đúng dạng, đúng chữ số kiểm tra). */
export function isValidContainerNumber(text: string): boolean {
  return containerNumberProblem(text) === null
}

/** Dạng hiển thị `TCXU 075954 3`; chuỗi không đúng dạng thì trả dạng đã chuẩn hóa, không tách
 *  (như `format_number_display` của máy chủ). */
export function formatContainerNumber(text: string): string {
  const parts = containerNumberParts(text)
  return parts ? parts.join(' ') : normalizeContainerNumber(text)
}

/** Ba phần (mã chủ sở hữu và loại, sê-ri, chữ số kiểm tra) để hiện tách nhóm mà sao chép ra
 *  chuỗi liền; không đúng dạng thì null. */
export function containerNumberParts(text: string): [string, string, string] | null {
  const number = normalizeContainerNumber(text)
  if (!NUMBER_PATTERN.test(number)) return null
  return [number.slice(0, 4), number.slice(4, 10), number.slice(10)]
}

/** Dạng tách nhóm của một số đang gõ dở (đã chuẩn hóa): khoảng trắng sau 4 ký tự đầu và sau ký
 *  tự thứ 10, như `TCXU 0759` hay `TCXU 075954 3`. Không kiểm gì. */
export function groupContainerNumber(normalized: string): string {
  if (normalized.length <= 4) return normalized
  if (normalized.length <= 10) return `${normalized.slice(0, 4)} ${normalized.slice(4)}`
  return `${normalized.slice(0, 4)} ${normalized.slice(4, 10)} ${normalized.slice(10)}`
}

/** Đoạn số container dùng để tìm được (như `check_search` của máy chủ): sau khi chuẩn hóa, 1-11
 *  chữ cái không dấu hoặc chữ số. */
export function isContainerSearch(text: string): boolean {
  return SEARCH_PATTERN.test(normalizeContainerNumber(text))
}
