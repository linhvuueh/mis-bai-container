// Khóa react-query của thiết bị (D10). Dữ liệu từ API thiết bị của story 2.2A qua client sinh:
// GET /api/equipment trả mọi thiết bị kèm block phụ trách (không phân trang); không có API đọc
// một thiết bị, nên trang sửa và trang gán block đọc lại danh sách rồi lọc theo mã.

export const equipmentKeys = {
  all: ['equipment'] as const,
  /** Bảng của D10. */
  list: ['equipment', 'list'] as const,
  /** Trang sửa: danh sách đọc lại mỗi lần mở trang (khóa riêng, không đụng cache của D10). */
  edit: (code: string) => ['equipment', 'edit', code] as const,
  /** Trang gán block: danh sách thiết bị và danh sách block, đọc lại mỗi lần mở trang. */
  assign: (code: string) => ['equipment', 'assign', code] as const,
}
