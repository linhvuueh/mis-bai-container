// Lý do có sẵn của ô lý do dùng chung (src/components/ui/reason-field.tsx): gõ tay mà trùng một lý do có
// sẵn thì ghi đúng câu có sẵn, để nhật ký không có nhiều cách viết của cùng một lý do. Hàm thuần, không
// đọc i18n: danh sách được truyền vào.

/** Dạng so sánh: bỏ dấu, hoa/thường, khoảng trắng thừa và dấu câu ở cuối. */
function comparable(text: string): string {
  return text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .replace(/[đĐ]/g, 'd')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[\s.,;!…]+$/u, '')
}

/** Câu có sẵn giống `text`; không có thì trả lại nguyên `text` (máy chủ tự bỏ khoảng trắng đầu/cuối). */
export function canonicalReason(text: string, presets: readonly string[]): string {
  const key = comparable(text)
  if (key === '') return text
  return presets.find((preset) => comparable(preset) === key) ?? text
}
