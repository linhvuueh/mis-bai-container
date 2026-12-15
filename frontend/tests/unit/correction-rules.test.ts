import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { SlotSchema } from '../../src/client/types.gen.ts'
import {
  CORRECT_INVENTORY,
  canCorrect,
  correctionBlock,
  correctionBody,
  correctionFailure,
  correctionKinds,
  correctionToast,
  hcLines,
  kindLock,
  splitErrors,
  visibleFields,
  type CorrectionCell,
  type CorrectionError,
  type CorrectionToastWords,
} from '../../src/features/yard-block/correction-rules.ts'

// Story 4.9 phần B: khối "Sửa tồn bãi" của panel ô D2: kiểu sửa theo ô, lựa chọn bị khóa, nút lưu chưa bấm
// được, body gửi, câu toast và cách xử lý từng lỗi.

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

const BOX = { number: 'TCXU0759543', number_display: 'TCXU 075954 3' }
const OCCUPIED: CorrectionCell = { code: 'F5-31-2-3', state: 'occupied', container: BOX, activeOrderCode: null, holderOrderCode: null }
const ORDERED: CorrectionCell = { ...OCCUPIED, activeOrderCode: 'L-000012' }
const EMPTY: CorrectionCell = { code: 'F6-12-3-1', state: 'empty', container: null, activeOrderCode: null, holderOrderCode: null }
const RESERVED: CorrectionCell = { ...EMPTY, state: 'reserved', holderOrderCode: 'L-000931' }
const INPUT = { slot: '', number: '', reason: '' }

const WORDS: CorrectionToastWords = {
  MOVE: (number, at) => `Đã sửa tồn bãi: ${number} dời sang ${at}.`,
  PLACE: (number, at) => `Đã sửa tồn bãi: ${number} ghi nhận ở ${at}.`,
  REMOVE: (number) => `Đã sửa tồn bãi: ${number} gỡ khỏi bãi.`,
  cancelled: (codes) => `Đã hủy ${codes}, container đã ở trong bãi.`,
  suspended: (codes) => `Tạm dừng ${codes}.`,
  resumed: (codes) => `Chạy tiếp ${codes}.`,
}

function apiError(status: number | null, code: string, extra: Partial<CorrectionError> = {}): CorrectionError {
  return { status, code, message: `Câu của máy chủ (${code}).`, fields: {}, hcViolations: [], ...extra }
}

describe('kiểu sửa theo ô', () => {
  test('ô có container: dời và gỡ; ô trống, ô giữ chỗ: chỉ ghi nhận; ô có container mà không có thông tin: không có', () => {
    assert.deepEqual(correctionKinds(OCCUPIED), ['MOVE', 'REMOVE'])
    assert.deepEqual(correctionKinds(EMPTY), ['PLACE'])
    assert.deepEqual(correctionKinds(RESERVED), ['PLACE'])
    assert.deepEqual(correctionKinds({ state: 'occupied', container: null }), [])
  })

  test('nút "Sửa tồn bãi" chỉ khi có quyền correct_inventory và ô có kiểu sửa', () => {
    assert.equal(CORRECT_INVENTORY, 'correct_inventory')
    assert.equal(canCorrect(['create_transfer', CORRECT_INVENTORY], OCCUPIED), true)
    assert.equal(canCorrect([CORRECT_INVENTORY], EMPTY), true)
    assert.equal(canCorrect([CORRECT_INVENTORY], RESERVED), true)
    // Quản lý: không có quyền.
    assert.equal(canCorrect(['view_yard'], OCCUPIED), false)
    assert.equal(canCorrect([CORRECT_INVENTORY], { state: 'occupied', container: null }), false)
  })

  test('"Gỡ khỏi bãi" khóa khi container còn lệnh (trả mã lệnh); "Dời", "Ghi nhận" không khóa', () => {
    assert.equal(kindLock('REMOVE', ORDERED), 'L-000012')
    assert.equal(kindLock('REMOVE', OCCUPIED), null)
    assert.equal(kindLock('MOVE', ORDERED), null)
    assert.equal(kindLock('PLACE', RESERVED), null)
  })
})

describe('nút lưu', () => {
  test('lựa chọn khóa, rồi thiếu ô mới / số container, rồi thiếu lý do (khoảng trắng tính là thiếu)', () => {
    assert.equal(correctionBlock('REMOVE', ORDERED, { ...INPUT, reason: 'Kiểm bãi' }), 'locked')
    assert.equal(correctionBlock('MOVE', OCCUPIED, { ...INPUT, reason: 'Kiểm bãi' }), 'slot')
    assert.equal(correctionBlock('MOVE', OCCUPIED, { ...INPUT, slot: 'F6-12-3-1', reason: '   ' }), 'reason')
    assert.equal(correctionBlock('MOVE', OCCUPIED, { ...INPUT, slot: 'F6-12-3-1', reason: 'Kiểm bãi' }), null)
    assert.equal(correctionBlock('PLACE', EMPTY, { ...INPUT, number: ' ', reason: 'Kiểm bãi' }), 'number')
    assert.equal(correctionBlock('PLACE', EMPTY, { ...INPUT, number: 'TCXU0759543', reason: '' }), 'reason')
    assert.equal(correctionBlock('REMOVE', OCCUPIED, { ...INPUT, reason: '' }), 'reason')
    assert.equal(correctionBlock('REMOVE', OCCUPIED, { ...INPUT, reason: 'Container đã rời cảng' }), null)
  })
})

describe('body gửi', () => {
  test('dời: số container của ô, ô mới viết hoa, ô đang mở là expected_slot; lý do bỏ khoảng trắng đầu/cuối', () => {
    assert.deepEqual(correctionBody('MOVE', OCCUPIED, { ...INPUT, slot: ' f6-12-3-1 ', reason: '  Kiểm bãi  ' }), {
      kind: 'MOVE',
      container_number: 'TCXU0759543',
      slot: 'F6-12-3-1',
      expected_slot: 'F5-31-2-3',
      reason: 'Kiểm bãi',
    })
  })

  test('ghi nhận: số container chuẩn hóa như máy chủ, ô đang mở là slot, expected_slot null', () => {
    assert.deepEqual(correctionBody('PLACE', EMPTY, { ...INPUT, number: 'tcxu 075954 3', reason: 'Kiểm bãi' }), {
      kind: 'PLACE',
      container_number: 'TCXU0759543',
      slot: 'F6-12-3-1',
      expected_slot: null,
      reason: 'Kiểm bãi',
    })
  })

  test('gỡ: slot null, ô đang mở là expected_slot; ô mới đã gõ (nếu có) bị bỏ', () => {
    assert.deepEqual(correctionBody('REMOVE', OCCUPIED, { ...INPUT, slot: 'F6-12-3-1', reason: 'Đã rời cảng' }), {
      kind: 'REMOVE',
      container_number: 'TCXU0759543',
      slot: null,
      expected_slot: 'F5-31-2-3',
      reason: 'Đã rời cảng',
    })
  })
})

describe('toast', () => {
  const base = { container_number: 'TCXU0759543', suspended: [] as string[], resumed: [] as string[], cancelled: [] as string[] }

  test('dời, ghi nhận theo ô máy chủ trả (thiếu thì ô đã gửi); gỡ không có ô', () => {
    assert.equal(
      correctionToast({ ...base, kind: 'MOVE', to: slot('F6-12-3-1') }, { slot: 'F6-12-3-1' }, WORDS),
      'Đã sửa tồn bãi: TCXU 075954 3 dời sang F6-12-3-1.',
    )
    assert.equal(
      correctionToast({ ...base, kind: 'PLACE', to: null }, { slot: 'F6-12-3-1' }, WORDS),
      'Đã sửa tồn bãi: TCXU 075954 3 ghi nhận ở F6-12-3-1.',
    )
    assert.equal(correctionToast({ ...base, kind: 'REMOVE', to: null }, { slot: null }, WORDS), 'Đã sửa tồn bãi: TCXU 075954 3 gỡ khỏi bãi.')
  })

  test('ghi nhận container chờ vào bãi: nêu lệnh đưa vào bãi vừa bị hủy, trước lệnh tạm dừng', () => {
    assert.equal(
      correctionToast(
        { ...base, kind: 'PLACE', to: slot('F6-12-3-1'), cancelled: ['L-000007'], suspended: ['L-000931'] },
        { slot: 'F6-12-3-1' },
        WORDS,
      ),
      'Đã sửa tồn bãi: TCXU 075954 3 ghi nhận ở F6-12-3-1. Đã hủy L-000007, container đã ở trong bãi. Tạm dừng L-000931.',
    )
  })

  test('thêm lệnh vừa tạm dừng, rồi lệnh vừa chạy tiếp', () => {
    assert.equal(
      correctionToast(
        { ...base, kind: 'PLACE', to: slot('F6-12-3-1'), suspended: ['L-000931', 'L-000940'], resumed: ['L-000012'] },
        { slot: 'F6-12-3-1' },
        WORDS,
      ),
      'Đã sửa tồn bãi: TCXU 075954 3 ghi nhận ở F6-12-3-1. Tạm dừng L-000931, L-000940. Chạy tiếp L-000012.',
    )
    assert.equal(
      correctionToast({ ...base, kind: 'MOVE', to: slot('F6-12-3-1'), resumed: ['L-000012'] }, { slot: 'F6-12-3-1' }, WORDS),
      'Đã sửa tồn bãi: TCXU 075954 3 dời sang F6-12-3-1. Chạy tiếp L-000012.',
    )
  })
})

describe('lỗi', () => {
  test('nhánh xử lý theo mã', () => {
    assert.equal(correctionFailure(apiError(401, 'NOT_AUTHENTICATED')), 'signIn')
    assert.equal(correctionFailure(apiError(null, 'NETWORK_ERROR')), 'retry')
    assert.equal(correctionFailure(apiError(502, 'SERVER_ERROR')), 'retry')
    assert.equal(correctionFailure(apiError(422, 'VALIDATION_ERROR')), 'fields')
    assert.equal(correctionFailure(apiError(422, 'REASON_REQUIRED')), 'fields')
    assert.equal(correctionFailure(apiError(409, 'HC_VIOLATION')), 'hc')
    assert.equal(correctionFailure(apiError(409, 'STALE_VERSION')), 'stale')
    assert.equal(correctionFailure(apiError(409, 'INVALID_TRANSITION')), 'other')
    assert.equal(correctionFailure(apiError(403, 'FORBIDDEN')), 'other')
    assert.equal(correctionFailure(apiError(404, 'NOT_FOUND')), 'other')
  })

  test('trường có ô nhập theo kiểu', () => {
    assert.deepEqual(visibleFields('MOVE'), ['slot', 'reason'])
    assert.deepEqual(visibleFields('PLACE'), ['container_number', 'reason'])
    assert.deepEqual(visibleFields('REMOVE'), ['reason'])
  })

  test('422: câu dưới trường có trên khối; trường khác vào alert; không còn gì dưới trường thì câu chung vào alert', () => {
    const slotError = apiError(422, 'VALIDATION_ERROR', { fields: { slot: ['Ô F6-99-1-1 không có trong bãi.'] } })
    assert.deepEqual(splitErrors('MOVE', slotError), { fields: { slot: 'Ô F6-99-1-1 không có trong bãi.' }, alert: [] })
    // Ghi nhận: `slot` là ô đang mở, không có ô nhập: vào alert.
    assert.deepEqual(splitErrors('PLACE', slotError), { fields: {}, alert: ['Ô F6-99-1-1 không có trong bãi.'] })

    const numberError = apiError(422, 'VALIDATION_ERROR', {
      fields: { container_number: ['Container TCXU 075954 3 chưa có trong hệ thống. Đăng ký qua import trước.'] },
    })
    assert.deepEqual(splitErrors('PLACE', numberError).fields, {
      container_number: 'Container TCXU 075954 3 chưa có trong hệ thống. Đăng ký qua import trước.',
    })
    assert.deepEqual(splitErrors('REMOVE', numberError).alert, [
      'Container TCXU 075954 3 chưa có trong hệ thống. Đăng ký qua import trước.',
    ])

    const mixed = apiError(422, 'VALIDATION_ERROR', { fields: { reason: ['Lý do tối đa 500 ký tự.'], expected_slot: ['Sai.', 'Sai.'] } })
    assert.deepEqual(splitErrors('MOVE', mixed), { fields: { reason: 'Lý do tối đa 500 ký tự.' }, alert: ['Sai.'] })

    assert.deepEqual(splitErrors('MOVE', apiError(422, 'VALIDATION_ERROR')), { fields: {}, alert: ['Câu của máy chủ (VALIDATION_ERROR).'] })
  })

  test('REASON_REQUIRED không kèm câu trường: câu chung dưới ô lý do', () => {
    assert.deepEqual(splitErrors('REMOVE', apiError(422, 'REASON_REQUIRED')), {
      fields: { reason: 'Câu của máy chủ (REASON_REQUIRED).' },
      alert: [],
    })
  })

  test('409 HC: mỗi vi phạm một dòng (câu đã có mã thì giữ nguyên); không có danh sách thì câu chung', () => {
    const error = apiError(409, 'HC_VIOLATION', {
      hcViolations: [
        { code: 'HC-5', message: 'Vi phạm HC-5: block F5 không phải khu reefer.' },
        { code: 'HC-8', message: 'VGM 34.000 kg vượt mức tối đa 32.000 kg.' },
      ],
    })
    assert.deepEqual(hcLines(error), ['Vi phạm HC-5: block F5 không phải khu reefer.', 'HC-8: VGM 34.000 kg vượt mức tối đa 32.000 kg.'])
    assert.deepEqual(hcLines(apiError(409, 'HC_VIOLATION')), ['Câu của máy chủ (HC_VIOLATION).'])
  })
})
