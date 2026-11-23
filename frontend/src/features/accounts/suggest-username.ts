// Gợi ý tên đăng nhập từ tên doanh nghiệp (form tạo tài khoản Khách hàng, D11), hàm thuần:
// bỏ dấu, chữ thường; bỏ "công ty", "tnhh", "cổ phần", "cp", "mtv"; nối các từ còn lại bằng
// `-`; tối đa 30 ký tự (mức của luật tên đăng nhập). Ví dụ "Công ty TNHH Vận tải Minh Long"
// → "van-tai-minh-long". Kết quả có thể chưa hợp lệ (ví dụ bắt đầu bằng số): ô tên đăng nhập
// vẫn được kiểm như khi gõ tay.

export const USERNAME_MAX_LENGTH = 30

/** Cụm từ loại hình doanh nghiệp bị bỏ, đã bỏ dấu, tách theo từ. Cụm dài đặt trước. */
const COMPANY_TYPE_PHRASES: readonly (readonly string[])[] = [['cong', 'ty'], ['co', 'phan'], ['tnhh'], ['cp'], ['mtv']]

/** Bỏ dấu tiếng Việt: tách dấu (NFD) rồi bỏ các dấu kết hợp; đ/Đ thành d. */
function removeDiacritics(value: string): string {
  return value.normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/g, 'd').replace(/Đ/g, 'D')
}

export function suggestUsername(companyName: string): string {
  const words = removeDiacritics(companyName)
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean)

  const kept: string[] = []
  for (let index = 0; index < words.length; ) {
    const phrase = COMPANY_TYPE_PHRASES.find((parts) => parts.every((part, offset) => words[index + offset] === part))
    if (phrase) {
      index += phrase.length
      continue
    }
    kept.push(words[index])
    index += 1
  }

  return kept.join('-').slice(0, USERNAME_MAX_LENGTH).replace(/-+$/, '')
}
