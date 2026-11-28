import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import { readHcViolations } from '../../src/lib/hc-violations.ts'

// `hc_violations` của body lỗi API Ninja (mis/common/errors.py `error_body`): `fromNinjaResponse`
// (src/lib/errors.ts) gắn kết quả vào `ApiError.hcViolations` (story 4.3 phần B: 409 HC_VIOLATION của
// "Tạo lệnh dời" hiện mỗi vi phạm một dòng).

describe('readHcViolations', () => {
  test('đọc đủ các vi phạm, đúng thứ tự máy chủ trả', () => {
    const body = {
      code: 'HC_VIOLATION',
      message: 'Vi phạm ràng buộc cứng.',
      fields: {},
      hc_violations: [
        { code: 'HC-4', message: 'Vi phạm HC-4: block H2 là khu hàng nhập, không nhận hàng xuất.' },
        { code: 'HC-5', message: 'Vi phạm HC-5: block H2 không phải khu reefer.' },
      ],
    }
    assert.deepEqual(readHcViolations(body), body.hc_violations)
  })

  test('body không có khóa (lỗi khác), không phải object, hay khóa sai dạng: rỗng', () => {
    assert.deepEqual(readHcViolations({ code: 'SLOT_TAKEN', message: 'Ô vừa bị giữ.', fields: {} }), [])
    assert.deepEqual(readHcViolations(null), [])
    assert.deepEqual(readHcViolations('lỗi'), [])
    assert.deepEqual(readHcViolations({ hc_violations: 'HC-1' }), [])
  })

  test('mục thiếu mã hoặc câu bị bỏ, các mục còn lại giữ', () => {
    const body = {
      hc_violations: [{ code: 'HC-1' }, null, { code: 'HC-2', message: 'Vi phạm HC-2: lơ lửng.' }, { message: 'không mã' }],
    }
    assert.deepEqual(readHcViolations(body), [{ code: 'HC-2', message: 'Vi phạm HC-2: lơ lửng.' }])
  })
})
