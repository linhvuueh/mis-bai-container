import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { ImportRowOut } from '../../src/client/types.gen.ts'
import { fileProblem, previewPage, sizeParts } from '../../src/features/imports/rules.ts'
import { validateFixedKindImportSearch, validateImportSearch } from '../../src/features/imports/search.ts'

// Test đơn vị luật ở máy khách của D8 · Import (story 2.10 phần C): URL (search.ts), phân trang bảng
// xem trước, kiểm file trước khi gửi, dung lượng file đã chọn (rules.ts). URL của G6 · Import cờ hải
// quan (story 3.5 phần B): như D8, không có `loai`.

function row(n: number, status: ImportRowOut['status']): ImportRowOut {
  return { row: n, status, action: status === 'VALID' ? 'CREATE' : null, values: {}, errors: [] }
}

describe('validateImportSearch', () => {
  test('giữ giá trị đúng; số từ router (JSON) hay chuỗi đều nhận', () => {
    assert.deepEqual(validateImportSearch({ loai: 'VESSEL_VISITS', lan: 12, loc: 'loi', trang: 3 }), {
      loai: 'VESSEL_VISITS',
      lan: 12,
      loc: 'loi',
      trang: 3,
    })
    assert.deepEqual(validateImportSearch({ lan: '12', trang: '2' }), {
      loai: undefined,
      lan: 12,
      loc: undefined,
      trang: 2,
    })
  })

  test('loai viết thường hay có ký tự lạ thì bỏ', () => {
    assert.equal(validateImportSearch({ loai: 'vessel_visits' }).loai, undefined)
    assert.equal(validateImportSearch({ loai: 'VESSEL-VISITS' }).loai, undefined)
    assert.equal(validateImportSearch({ loai: '1ABC' }).loai, undefined)
    assert.equal(validateImportSearch({ loai: 7 }).loai, undefined)
  })

  test('lan sai dạng thì bỏ', () => {
    for (const lan of [0, -1, 1.5, '0', '01', 'abc', '1e3', Number.MAX_SAFE_INTEGER + 1, '99999999999999999', null, []]) {
      assert.equal(validateImportSearch({ lan }).lan, undefined, String(lan))
    }
  })

  test('trang 1 bỏ (trang đầu là không có tham số), trang sai thì bỏ; loc chỉ nhận "loi"', () => {
    assert.equal(validateImportSearch({ trang: 1 }).trang, undefined)
    assert.equal(validateImportSearch({ trang: '1' }).trang, undefined)
    assert.equal(validateImportSearch({ trang: 0 }).trang, undefined)
    assert.equal(validateImportSearch({ trang: 'x' }).trang, undefined)
    assert.equal(validateImportSearch({ loc: 'LOI' }).loc, undefined)
    assert.equal(validateImportSearch({ loc: 'tat-ca' }).loc, undefined)
  })
})

describe('validateFixedKindImportSearch (G6)', () => {
  test('cùng luật với D8 cho lan, loc, trang; không có khóa loai, kể cả khi URL có', () => {
    const search = validateFixedKindImportSearch({ loai: 'VESSEL_VISITS', lan: '12', loc: 'loi', trang: 3 })
    assert.deepEqual(search, { lan: 12, loc: 'loi', trang: 3 })
    assert.equal(Object.hasOwn(search, 'loai'), false)
  })

  test('giá trị sai bị bỏ, mọi khóa vẫn ghi rõ (undefined)', () => {
    assert.deepEqual(validateFixedKindImportSearch({ lan: '01', loc: 'LOI', trang: 1 }), {
      lan: undefined,
      loc: undefined,
      trang: undefined,
    })
    assert.deepEqual(validateFixedKindImportSearch({}), { lan: undefined, loc: undefined, trang: undefined })
  })
})

describe('previewPage', () => {
  // 250 dòng, cứ 10 dòng có 1 dòng lỗi (25 dòng lỗi).
  const rows = Array.from({ length: 250 }, (_, index) => row(index + 2, index % 10 === 9 ? 'ERROR' : 'VALID'))

  test('trang đầu và trang giữa, 100 dòng một trang', () => {
    const first = previewPage(rows, false, undefined, 100)
    assert.deepEqual([first.page, first.pageCount, first.offset, first.count, first.rows.length], [1, 3, 0, 250, 100])
    const second = previewPage(rows, false, 2, 100)
    assert.deepEqual([second.page, second.offset, second.rows[0].row], [2, 100, 102])
  })

  test('trang vượt quá thì kẹp về trang cuối có dòng', () => {
    const page = previewPage(rows, false, 9, 100)
    assert.deepEqual([page.page, page.offset, page.rows.length], [3, 200, 50])
  })

  test('chỉ dòng lỗi: lọc trước, đếm trên dòng đã lọc', () => {
    const page = previewPage(rows, true, 2, 100)
    assert.deepEqual([page.page, page.pageCount, page.count, page.rows.length], [1, 1, 25, 25])
    assert.ok(page.rows.every((item) => item.status === 'ERROR'))
  })

  test('không có dòng: một trang rỗng', () => {
    const page = previewPage([], true, 3, 100)
    assert.deepEqual([page.page, page.pageCount, page.offset, page.count, page.rows.length], [1, 1, 0, 0, 0])
  })
})

describe('fileProblem', () => {
  const MAX = 5 * 1024 * 1024

  test('đuôi không phân biệt hoa thường', () => {
    assert.equal(fileProblem({ name: 'LICH-TAU.XLSX', size: 10 }, MAX), null)
    assert.equal(fileProblem({ name: 'lich.Csv', size: 10 }, MAX), null)
    assert.equal(fileProblem({ name: 'lich.pdf', size: 10 }, MAX), 'extension')
    assert.equal(fileProblem({ name: 'lich.xls', size: 10 }, MAX), 'extension')
    assert.equal(fileProblem({ name: 'xlsx', size: 10 }, MAX), 'extension')
  })

  test('đúng giới hạn thì nhận, hơn một byte thì quá; đuôi sai báo trước dung lượng', () => {
    assert.equal(fileProblem({ name: 'a.csv', size: MAX }, MAX), null)
    assert.equal(fileProblem({ name: 'a.csv', size: MAX + 1 }, MAX), 'size')
    assert.equal(fileProblem({ name: 'a.pdf', size: MAX + 1 }, MAX), 'extension')
  })
})

describe('sizeParts', () => {
  test('ranh giới B, KB, MB', () => {
    assert.deepEqual(sizeParts(0), { unit: 'bytes', value: 0 })
    assert.deepEqual(sizeParts(1023), { unit: 'bytes', value: 1023 })
    assert.deepEqual(sizeParts(1024), { unit: 'kb', value: 1 })
    assert.deepEqual(sizeParts(1024 * 1024 - 1), { unit: 'kb', value: (1024 * 1024 - 1) / 1024 })
    assert.deepEqual(sizeParts(1024 * 1024), { unit: 'mb', value: 1 })
    assert.deepEqual(sizeParts(6 * 1024 * 1024), { unit: 'mb', value: 6 })
  })
})
