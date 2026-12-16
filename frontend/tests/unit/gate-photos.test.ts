import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  clearPhotoDraft,
  parsePhotoDraft,
  parsePlateOverride,
  photoDraftKey,
  readPhotoDraft,
  readPlateOverride,
  serializePhotoDraft,
  writePhotoDraft,
  writePlateOverride,
} from '../../src/features/gate-photos/draft.ts'
import {
  addPhoto,
  applyUpload,
  cameraOutcome,
  fileProblem,
  isTooLarge,
  keepExisting,
  photoAltParams,
  photoClock,
  photoFileUrl,
  plateCheckKey,
  platePhase,
  replacePhoto,
  retakeParams,
  sourceFor,
  UNKNOWN_CLOCK,
} from '../../src/features/gate-photos/rules.ts'

// Story 5.3 phần B: luật thuần của bước Ảnh (chữ ảnh thu nhỏ và nút chụp lại, thêm/thay ảnh, lọc theo
// máy chủ, dung lượng, kết quả kiểm camera) và nháp sessionStorage chỉ giữ id ảnh. Mỗi dòng của I/O
// Matrix trong spec-5-3b-giao-dien-buoc-anh.md có ít nhất một test.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  gatePhotos: Record<string, unknown> & {
    alt: string
    retake: string
    camera: Record<string, string>
  }
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

const MB = 1024 * 1024

describe('photoAltParams + gatePhotos.alt', () => {
  test('thứ tự 0, LX-0457, 03:37Z → "Ảnh 1 · LX-0457 · 10:37" (giờ Việt Nam)', () => {
    const params = photoAltParams(0, 'LX-0457', '2026-12-05T03:37:12Z')
    assert.deepEqual(params, { n: 1, code: 'LX-0457', time: '10:37' })
    assert.equal(fill(common.gatePhotos.alt, params), 'Ảnh 1 · LX-0457 · 10:37')
  })

  test('giờ qua nửa đêm theo giờ Việt Nam và phút có số 0 đứng đầu', () => {
    assert.equal(photoClock('2026-12-05T17:05:00Z'), '00:05')
    assert.equal(photoClock('2026-12-05T16:59:59+00:00'), '23:59')
  })

  test('captured_at không đọc được → "--:--", không ném RangeError', () => {
    assert.equal(UNKNOWN_CLOCK, '--:--')
    assert.equal(photoClock('không phải ngày'), '--:--')
    assert.equal(photoClock(''), '--:--')
    assert.equal(photoAltParams(0, 'LX-0457', 'abc').time, '--:--')
  })
})

describe('retakeParams + gatePhotos.retake', () => {
  test('thứ tự 1 → "Chụp lại ảnh 2"', () => {
    assert.deepEqual(retakeParams(1), { n: 2 })
    assert.equal(fill(common.gatePhotos.retake, retakeParams(1)), 'Chụp lại ảnh 2')
  })

  test('thứ tự 0 → "Chụp lại ảnh 1"', () => {
    assert.equal(fill(common.gatePhotos.retake, retakeParams(0)), 'Chụp lại ảnh 1')
  })
})

describe('addPhoto', () => {
  test('ids [4], tải lên xong id 9 → [4, 9], không đổi mảng cũ', () => {
    const ids = [4]
    assert.deepEqual(addPhoto(ids, 9), [4, 9])
    assert.deepEqual(ids, [4])
  })
})

describe('replacePhoto', () => {
  test('ids [4, 9], chụp lại vị trí 0 → id 12: [12, 9], xóa ảnh 4', () => {
    const ids = [4, 9]
    assert.deepEqual(replacePhoto(ids, 0, 12), { ids: [12, 9], removed: 4 })
    assert.deepEqual(ids, [4, 9])
  })

  test('chụp lại vị trí cuối', () => {
    assert.deepEqual(replacePhoto([4, 9], 1, 15), { ids: [4, 15], removed: 9 })
  })

  test('vị trí không còn trong danh sách: ảnh mới đứng cuối, không xóa gì', () => {
    assert.deepEqual(replacePhoto([4], 3, 12), { ids: [4, 12], removed: null })
    assert.deepEqual(replacePhoto([4], -1, 12), { ids: [4, 12], removed: null })
  })
})

describe('applyUpload', () => {
  test('chụp lại ảnh 4 trong [4, 9], ảnh mới 12 → [12, 9], xóa ảnh 4', () => {
    assert.deepEqual(applyUpload([4, 9], 12, 4), { ids: [12, 9], removed: 4 })
  })

  test('chụp lại ảnh không còn trong danh sách → ảnh mới đứng cuối, không xóa gì', () => {
    assert.deepEqual(applyUpload([4, 9], 12, 7), { ids: [4, 9, 12], removed: null })
  })

  test('thêm ảnh (replaces null) → ảnh mới đứng cuối, không xóa gì', () => {
    assert.deepEqual(applyUpload([4, 9], 12, null), { ids: [4, 9, 12], removed: null })
  })

  test('replaces là id, không phải vị trí: id 1 không có trong [4, 9] thì thêm cuối', () => {
    assert.deepEqual(applyUpload([4, 9], 12, 1), { ids: [4, 9, 12], removed: null })
  })
})

describe('keepExisting', () => {
  test('nháp [4, 7], máy chủ chỉ còn ảnh 4 → [4]', () => {
    assert.deepEqual(keepExisting([4, 7], [4]), [4])
  })

  test('giữ thứ tự của nháp, không theo thứ tự máy chủ', () => {
    assert.deepEqual(keepExisting([9, 4], new Set([4, 9, 11])), [9, 4])
  })

  test('máy chủ không còn ảnh nào → []', () => {
    assert.deepEqual(keepExisting([4, 7], []), [])
  })
})

describe('isTooLarge + fileProblem', () => {
  test('file 12 MB, giới hạn 10 MB → too_large (không gửi)', () => {
    assert.equal(isTooLarge(12 * MB, 10 * MB), true)
    assert.equal(fileProblem(12 * MB, 10 * MB), 'too_large')
  })

  test('đúng bằng giới hạn hoặc nhỏ hơn → gửi', () => {
    assert.equal(isTooLarge(10 * MB, 10 * MB), false)
    assert.equal(fileProblem(10 * MB, 10 * MB), null)
    assert.equal(fileProblem(3 * MB, 10 * MB), null)
  })

  test('chưa đọc được giới hạn (GET /api/meta chưa về) → để máy chủ kiểm', () => {
    assert.equal(fileProblem(12 * MB, undefined), null)
  })
})

describe('cameraOutcome', () => {
  function domError(name: string): Error {
    const error = new Error(name)
    error.name = name
    return error
  }

  test('không có mediaDevices → unavailable', () => {
    assert.equal(cameraOutcome(null, false), 'unavailable')
  })

  test('NotAllowedError, NotFoundError → unavailable', () => {
    assert.equal(cameraOutcome(domError('NotAllowedError'), true), 'unavailable')
    assert.equal(cameraOutcome(domError('NotFoundError'), true), 'unavailable')
  })

  test('lỗi khác (NotReadableError, chuỗi lạ) cũng là unavailable', () => {
    assert.equal(cameraOutcome(domError('NotReadableError'), true), 'unavailable')
    assert.equal(cameraOutcome('lỗi lạ', true), 'unavailable')
  })

  test('lấy được luồng → ok', () => {
    assert.equal(cameraOutcome(null, true), 'ok')
  })
})

describe('sourceFor, photoFileUrl', () => {
  test('input chụp ghi CAMERA, input thư viện ghi LIBRARY', () => {
    assert.equal(sourceFor('camera'), 'CAMERA')
    assert.equal(sourceFor('library'), 'LIBRARY')
  })

  test('ảnh thu nhỏ đọc qua endpoint có kiểm quyền', () => {
    assert.equal(photoFileUrl(12), '/api/gate/photos/12/file')
  })
})

describe('câu đọc sau khi tải lên', () => {
  test('"Đã thêm ảnh 2", "Đã chụp lại ảnh 1"', () => {
    assert.equal(fill(common.gatePhotos.added as string, { n: 2 }), 'Đã thêm ảnh 2')
    assert.equal(fill(common.gatePhotos.retaken as string, { n: 1 }), 'Đã chụp lại ảnh 1')
  })
})

describe('chữ dải camera', () => {
  test('đúng câu của EXPERIENCE.md và hai nút', () => {
    assert.equal(
      common.gatePhotos.camera.unavailable,
      'Chưa mở được camera. Cho phép camera trong cài đặt trình duyệt rồi bấm Thử lại.',
    )
    assert.equal(common.gatePhotos.camera.retry, 'Thử lại')
    assert.equal(common.gatePhotos.camera.library, 'Chọn ảnh từ thư viện')
  })
})

describe('so biển số trên ảnh', () => {
  const asked = { enabled: true, status: null, failed: false }

  test('chưa có ảnh hay biển số: chưa hỏi; đang hỏi; hỏi không được', () => {
    assert.equal(platePhase({ ...asked, enabled: false, status: 'MATCH' }), 'idle')
    assert.equal(platePhase(asked), 'checking')
    assert.equal(platePhase({ ...asked, failed: true }), 'error')
  })

  test('không thấy biển và biển khác đều là chưa đạt; bộ đọc không chạy thì không chặn', () => {
    assert.equal(platePhase({ ...asked, status: 'MATCH' }), 'match')
    assert.equal(platePhase({ ...asked, status: 'MISMATCH' }), 'refused')
    assert.equal(platePhase({ ...asked, status: 'NOT_FOUND' }), 'refused')
    assert.equal(platePhase({ ...asked, status: 'UNAVAILABLE' }), 'unavailable')
  })

  test('khóa của lần so: thứ tự ảnh không đổi khóa; đổi ảnh, biển số hay lượt thì đổi', () => {
    const key = plateCheckKey('LX-0457', '51C-123.45', [9, 10])
    assert.equal(plateCheckKey('LX-0457', '51C-123.45', [10, 9]), key)
    assert.notEqual(plateCheckKey('LX-0457', '51C-123.45', [9]), key)
    assert.notEqual(plateCheckKey('LX-0457', '51C-123.46', [9, 10]), key)
    assert.notEqual(plateCheckKey('LX-0458', '51C-123.45', [9, 10]), key)
  })

  test('lý do cho qua: nháp hỏng, thiếu khóa hay lý do trống thì coi như chưa chọn', () => {
    assert.deepEqual(parsePlateOverride('{"key":"k","reason":"Biển số mờ"}'), { key: 'k', reason: 'Biển số mờ' })
    for (const raw of [null, 'abc', 'null', '{"reason":"x"}', '{"key":"k","reason":"  "}']) {
      assert.equal(parsePlateOverride(raw), null)
    }
  })
})

describe('nháp ảnh', () => {
  test('khóa theo tên đăng nhập + route + mã lượt, có đuôi riêng của bước Ảnh', () => {
    assert.equal(photoDraftKey('gate1', '/cong-vao', 'LX-0457'), 'mis-nhap:gate1:/cong-vao:anh:LX-0457')
  })

  test('hai lượt trên cùng route có hai khóa khác nhau', () => {
    assert.notEqual(photoDraftKey('gate1', '/cong-vao', 'LX-0457'), photoDraftKey('gate1', '/cong-vao', 'LX-0458'))
  })

  test('ids [4, 9] → JSON chỉ có photoIds: [4, 9]', () => {
    const raw = serializePhotoDraft([4, 9])
    assert.deepEqual(JSON.parse(raw), { photoIds: [4, 9] })
    assert.deepEqual(Object.keys(JSON.parse(raw) as object), ['photoIds'])
  })

  test('nháp hỏng "abc" → []', () => {
    assert.deepEqual(parsePhotoDraft('abc'), [])
  })

  test('{"photoIds":["x",3.5,-1,2]} → [2]: id không phải số nguyên dương thì bỏ', () => {
    assert.deepEqual(parsePhotoDraft('{"photoIds":["x",3.5,-1,2]}'), [2])
  })

  test('không có nháp, sai dạng, id lặp', () => {
    assert.deepEqual(parsePhotoDraft(null), [])
    assert.deepEqual(parsePhotoDraft('null'), [])
    assert.deepEqual(parsePhotoDraft('[4, 9]'), [])
    assert.deepEqual(parsePhotoDraft('{"photoIds":"4,9"}'), [])
    assert.deepEqual(parsePhotoDraft('{"photoIds":[0,4,4,9]}'), [4, 9])
  })

  test('id lặp chỉ giữ lần đầu, giữ thứ tự', () => {
    assert.deepEqual(parsePhotoDraft('{"photoIds":[9,4,9,4,2]}'), [9, 4, 2])
  })

  test('ghi rồi đọc qua sessionStorage: storage chỉ chứa id ảnh; xóa thì hết', () => {
    const store = new Map<string, string>()
    const fake = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
      removeItem: (key: string) => void store.delete(key),
    }
    const holder = globalThis as unknown as { sessionStorage?: unknown }
    const previous = holder.sessionStorage
    holder.sessionStorage = fake
    try {
      writePhotoDraft('gate1', '/cong-vao', 'LX-0457', [4, 9])
      assert.deepEqual([...store.entries()], [['mis-nhap:gate1:/cong-vao:anh:LX-0457', '{"photoIds":[4,9]}']])
      assert.deepEqual(readPhotoDraft('gate1', '/cong-vao', 'LX-0457'), [4, 9])
      assert.deepEqual(readPhotoDraft('gate2', '/cong-vao', 'LX-0457'), [])
      // Lượt khác trên cùng route không nhận ảnh của LX-0457.
      assert.deepEqual(readPhotoDraft('gate1', '/cong-vao', 'LX-0458'), [])
      writePlateOverride('gate1', '/cong-vao', 'LX-0457', { key: 'k', reason: 'Biển số mờ' })
      assert.deepEqual(readPlateOverride('gate1', '/cong-vao', 'LX-0457'), { key: 'k', reason: 'Biển số mờ' })
      assert.equal(readPlateOverride('gate1', '/cong-vao', 'LX-0458'), null)
      // Xóa nháp ảnh của lượt thì lý do cho qua cũng đi theo.
      clearPhotoDraft('gate1', '/cong-vao', 'LX-0457')
      assert.equal(store.size, 0)
      assert.deepEqual(readPhotoDraft('gate1', '/cong-vao', 'LX-0457'), [])
    } finally {
      holder.sessionStorage = previous
    }
  })

  test('storage bị chặn: đọc ra [], ghi và xóa không ném lỗi', () => {
    const holder = globalThis as unknown as { sessionStorage?: unknown }
    const previous = holder.sessionStorage
    const blocked = () => {
      throw new Error('SecurityError')
    }
    holder.sessionStorage = { getItem: blocked, setItem: blocked, removeItem: blocked }
    try {
      assert.deepEqual(readPhotoDraft('gate1', '/cong-vao', 'LX-0457'), [])
      assert.doesNotThrow(() => writePhotoDraft('gate1', '/cong-vao', 'LX-0457', [4]))
      assert.doesNotThrow(() => clearPhotoDraft('gate1', '/cong-vao', 'LX-0457'))
      assert.equal(readPlateOverride('gate1', '/cong-vao', 'LX-0457'), null)
      assert.doesNotThrow(() => writePlateOverride('gate1', '/cong-vao', 'LX-0457', { key: 'k', reason: 'x' }))
    } finally {
      holder.sessionStorage = previous
    }
  })
})
