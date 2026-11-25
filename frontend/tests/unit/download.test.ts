import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { fileNameFrom } from '../../src/lib/download-name.ts'

// Test đơn vị của `fileNameFrom` (src/lib/download-name.ts, xuất lại ở src/lib/download.ts; story
// 2.10 phần C): tên file trong `Content-Disposition` của file mẫu và danh sách lỗi của D8. Máy chủ
// hiện gửi `attachment; filename="mau-import-vessel-visits.xlsx"` (mis/common/api.py).

const FALLBACK = 'du-phong.xlsx'

function headers(value: string | null) {
  return { get: (name: string) => (name.toLowerCase() === 'content-disposition' ? value : null) }
}

describe('fileNameFrom', () => {
  test('tên trong ngoặc kép như máy chủ gửi', () => {
    assert.equal(fileNameFrom(headers('attachment; filename="mau-import-vessel-visits.xlsx"'), FALLBACK), 'mau-import-vessel-visits.xlsx')
  })

  test('tên không ngoặc', () => {
    assert.equal(fileNameFrom(headers('attachment; filename=loi-import-12.xlsx'), FALLBACK), 'loi-import-12.xlsx')
  })

  test("filename*=UTF-8'' (mã %) thắng filename, đọc được dấu tiếng Việt", () => {
    assert.equal(
      fileNameFrom(
        headers(`attachment; filename="mau.xlsx"; filename*=UTF-8''m%E1%BA%ABu%20t%C3%A0u.xlsx`),
        FALLBACK,
      ),
      'mẫu tàu.xlsx',
    )
  })

  test('filename* kèm thẻ ngôn ngữ, viết thường utf-8', () => {
    assert.equal(fileNameFrom(headers(`attachment; filename*=utf-8'vi'l%E1%BB%97i.xlsx`), FALLBACK), 'lỗi.xlsx')
  })

  test('filename* mã % hỏng thì dùng filename', () => {
    assert.equal(fileNameFrom(headers(`attachment; filename*=UTF-8''%E1%ZZ.xlsx; filename="a.xlsx"`), FALLBACK), 'a.xlsx')
  })

  test('filename* ra tên rỗng hay ".." thì vẫn dùng filename', () => {
    assert.equal(fileNameFrom(headers(`attachment; filename*=UTF-8''%2E%2E; filename="a.xlsx"`), FALLBACK), 'a.xlsx')
    assert.equal(fileNameFrom(headers(`attachment; filename*=UTF-8''%20; filename=b.xlsx`), FALLBACK), 'b.xlsx')
  })

  test('filename* bảng mã khác UTF-8 thì bỏ qua', () => {
    assert.equal(fileNameFrom(headers(`attachment; filename*=ISO-8859-1''a%E9.xlsx; filename="b.xlsx"`), FALLBACK), 'b.xlsx')
  })

  test('dấu ngoặc kép thoát trong tên', () => {
    assert.equal(fileNameFrom(headers('attachment; filename="a\\"b.xlsx"'), FALLBACK), 'a"b.xlsx')
  })

  test('chỉ giữ phần sau dấu / hay \\ cuối, bỏ ký tự điều khiển', () => {
    assert.equal(fileNameFrom(headers('attachment; filename="../../x/mau.xlsx"'), FALLBACK), 'mau.xlsx')
    assert.equal(fileNameFrom(headers('attachment; filename="C:\\\\tmp\\\\loi.xlsx"'), FALLBACK), 'loi.xlsx')
    assert.equal(fileNameFrom(headers('attachment; filename="a\u0001b.xlsx"'), FALLBACK), 'ab.xlsx')
  })

  test('không có header, header không có tên, tên rỗng: tên dự phòng', () => {
    assert.equal(fileNameFrom(undefined, FALLBACK), FALLBACK)
    assert.equal(fileNameFrom(null, FALLBACK), FALLBACK)
    assert.equal(fileNameFrom(headers(null), FALLBACK), FALLBACK)
    assert.equal(fileNameFrom(headers('attachment'), FALLBACK), FALLBACK)
    assert.equal(fileNameFrom(headers('attachment; filename=""'), FALLBACK), FALLBACK)
    assert.equal(fileNameFrom(headers('attachment; filename="../"'), FALLBACK), FALLBACK)
  })

  test('không nhầm tham số khác có đuôi "filename"', () => {
    assert.equal(fileNameFrom(headers('attachment; xfilename="x.xlsx"'), FALLBACK), FALLBACK)
  })
})
