import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import { draftKey, parseDraft } from '../../src/features/gate-transactions/draft.ts'
import {
  checkValues,
  createPayload,
  dateRange,
  EMPTY_VALUES,
  FORM_FIELDS,
  fieldsFor,
  parseTemperature,
  parseVgm,
  vgmExcess,
  vgmExcessParams,
  vietnamDate,
  type CheckContext,
  type FormValues,
} from '../../src/features/gate-transactions/rules.ts'

// Test đơn vị luật ở máy khách của K2 · Đăng ký giao dịch (story 3.1 phần B): trường theo loại, kiểm
// khi rời ô và khi gửi (mọi dòng lỗi của I/O Matrix), câu VGM vượt, khoảng ngày dự kiến theo giờ máy
// chủ, thân request chỉ có trường của loại đang chọn, nháp sessionStorage. Câu chữ của luật đối chiếu
// với mis/gate/rules/transaction.py.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  gateTransactions: { form: { errors: Record<string, string> } }
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

/** "Bây giờ" của máy chủ: 10:00 26/11/2026 giờ Việt Nam. */
const NOW = Date.parse('2026-11-26T03:00:00Z')
const CONTEXT: CheckContext = { dates: dateRange(NOW, 30) }

const EXPORT_DROP: FormValues = {
  ...EMPTY_VALUES,
  kind: 'EXPORT_DROP',
  container_number: 'TCXU0759543',
  cargo_kind: 'GP',
  booking_no: ' BKG2611-0457 ',
  declaration_no: '306 1234 5678',
  vgm_kg: '24600',
  seal_no: 'vn88412',
  vessel_visit_id: '12',
  expected_date: '2026-11-27',
}

const EMPTY_DROP: FormValues = {
  ...EMPTY_VALUES,
  kind: 'EMPTY_DROP',
  container_number: 'TCXU0759543',
  cargo_kind: 'GP',
  document_no: 'LTR-0457',
  expected_date: '2026-11-26',
}

function problems(values: FormValues) {
  return checkValues(values, FORM_FIELDS, CONTEXT)
}

describe('fieldsFor', () => {
  test('hạ hàng xuất: DG thêm lớp IMDG, RF thêm nhiệt độ; hạ rỗng; lấy hàng', () => {
    assert.deepEqual(fieldsFor(EXPORT_DROP), [
      'container_number',
      'cargo_kind',
      'booking_no',
      'declaration_no',
      'vgm_kg',
      'seal_no',
      'vessel_visit_id',
      'expected_date',
    ])
    assert.ok(fieldsFor({ ...EXPORT_DROP, cargo_kind: 'DG' }).includes('imdg_class'))
    assert.ok(fieldsFor({ ...EXPORT_DROP, cargo_kind: 'RF' }).includes('set_temperature_c'))
    assert.deepEqual(fieldsFor(EMPTY_DROP), ['container_number', 'cargo_kind', 'document_no', 'line', 'expected_date'])
    assert.deepEqual(fieldsFor({ ...EMPTY_DROP, kind: 'IMPORT_PICKUP' }), ['container_number', 'document_no', 'expected_date'])
    assert.deepEqual(fieldsFor({ ...EMPTY_DROP, kind: 'EMPTY_PICKUP' }), ['container_number', 'document_no', 'expected_date'])
  })

  test('hạ rỗng không có DG, RF hạ rỗng không có nhiệt độ', () => {
    assert.deepEqual(fieldsFor({ ...EMPTY_DROP, cargo_kind: 'RF' }), fieldsFor(EMPTY_DROP))
    assert.deepEqual(problems({ ...EMPTY_DROP, cargo_kind: 'DG' }), { cargo_kind: { kind: 'required' } })
  })
})

describe('checkValues', () => {
  test('dữ liệu hợp lệ của hạ hàng xuất và hạ rỗng: không lỗi', () => {
    assert.deepEqual(problems(EXPORT_DROP), {})
    assert.deepEqual(problems(EMPTY_DROP), {})
  })

  test('bắt buộc theo loại; ô bị ẩn không kiểm', () => {
    assert.deepEqual(problems({ ...EMPTY_VALUES, kind: 'IMPORT_PICKUP', booking_no: '' }), {
      container_number: { kind: 'containerNumber', problem: 'required' },
      document_no: { kind: 'required' },
      expected_date: { kind: 'required' },
    })
    // Hãng tàu của hạ rỗng không bắt buộc.
    assert.equal(problems({ ...EMPTY_DROP, line: '' }).line, undefined)
  })

  test('sai chữ số kiểm tra (TCXU 075954 8): chỉ ô số container lỗi', () => {
    assert.deepEqual(problems({ ...EXPORT_DROP, container_number: 'TCXU 075954 8' }), {
      container_number: { kind: 'containerNumber', problem: 'checkDigit' },
    })
    assert.deepEqual(checkValues({ ...EXPORT_DROP, container_number: 'TCXU07' }, ['container_number'], CONTEXT), {
      container_number: { kind: 'containerNumber', problem: 'format' },
    })
  })

  test('DG thiếu lớp IMDG; RF thiếu hoặc sai nhiệt độ', () => {
    assert.deepEqual(problems({ ...EXPORT_DROP, cargo_kind: 'DG' }), { imdg_class: { kind: 'imdgRequired' } })
    assert.deepEqual(problems({ ...EXPORT_DROP, cargo_kind: 'DG', imdg_class: '3' }), {})
    assert.deepEqual(problems({ ...EXPORT_DROP, cargo_kind: 'RF' }), {
      set_temperature_c: { kind: 'temperatureRequired' },
    })
    for (const bad of ['-40.1', '30.5', '-18.55', 'lạnh']) {
      assert.deepEqual(problems({ ...EXPORT_DROP, cargo_kind: 'RF', set_temperature_c: bad }), {
        set_temperature_c: { kind: 'temperatureInvalid' },
      })
    }
    assert.deepEqual(problems({ ...EXPORT_DROP, cargo_kind: 'RF', set_temperature_c: '-18,5' }), {})
  })

  test('VGM 1..99.999 kg; vượt giới hạn không phải lỗi của ô', () => {
    for (const bad of ['0', '100000', '24,6', 'abc']) {
      assert.deepEqual(problems({ ...EXPORT_DROP, vgm_kg: bad }), { vgm_kg: { kind: 'vgmInvalid' } })
    }
    assert.deepEqual(problems({ ...EXPORT_DROP, vgm_kg: '31720' }), {})
  })

  test('chứng từ 1–35 ký tự, không ký tự điều khiển; seal theo mẫu', () => {
    assert.deepEqual(problems({ ...EMPTY_DROP, document_no: 'x'.repeat(36) }), {
      document_no: { kind: 'tooLong', max: 35 },
    })
    assert.deepEqual(problems({ ...EMPTY_DROP, document_no: '   ' }), { document_no: { kind: 'required' } })
    assert.deepEqual(problems({ ...EMPTY_DROP, document_no: 'LTR\u00070457' }), {
      document_no: { kind: 'invalidCharacter' },
    })
    assert.deepEqual(problems({ ...EMPTY_DROP, line: 'x'.repeat(61) }), { line: { kind: 'tooLong', max: 60 } })
    assert.deepEqual(problems({ ...EXPORT_DROP, seal_no: 'VN 88412' }), { seal_no: { kind: 'sealInvalid' } })
  })

  test('chưa chọn chuyến', () => {
    assert.deepEqual(problems({ ...EXPORT_DROP, vessel_visit_id: '' }), { vessel_visit_id: { kind: 'required' } })
  })

  test('ngày dự kiến: từ hôm nay tới hôm nay + 30 ngày', () => {
    assert.deepEqual(problems({ ...EMPTY_DROP, expected_date: '2026-11-25' }), {
      expected_date: { kind: 'datePast' },
    })
    assert.deepEqual(problems({ ...EMPTY_DROP, expected_date: '2026-12-26' }), {})
    assert.deepEqual(problems({ ...EMPTY_DROP, expected_date: '2026-12-27' }), {
      expected_date: { kind: 'dateTooFar', days: 30, last: '26/12/2026' },
    })
    assert.equal(
      fill(common.gateTransactions.form.errors.dateTooFar, { days: 30, last: '26/12/2026' }),
      'Ngày dự kiến tối đa 30 ngày kể từ hôm nay (đến hết 26/12/2026).',
    )
  })
})

describe('ngày cut-off của chuyến', () => {
  test('hạ hàng xuất: ngày dự kiến không sau ngày cut-off (giờ Việt Nam); câu như máy chủ', () => {
    // Cut-off 18:00 27/11 UTC là 01:00 28/11 giờ Việt Nam: ngày cut-off là 28/11.
    const cutoffDate = vietnamDate('2026-11-27T18:00:00Z')
    assert.equal(cutoffDate, '2026-11-28')
    const context: CheckContext = { ...CONTEXT, cutoffDate }
    assert.deepEqual(checkValues({ ...EXPORT_DROP, expected_date: '2026-11-28' }, FORM_FIELDS, context), {})
    assert.deepEqual(checkValues({ ...EXPORT_DROP, expected_date: '2026-11-29' }, FORM_FIELDS, context), {
      expected_date: { kind: 'dateAfterCutoff', cutoff: '28/11/2026' },
    })
    assert.equal(
      fill(common.gateTransactions.form.errors.dateAfterCutoff, { cutoff: '28/11/2026' }),
      'Ngày dự kiến không được sau ngày cut-off của chuyến (28/11/2026).',
    )
    // Loại khác, hay chưa chọn chuyến: không kiểm.
    assert.deepEqual(checkValues({ ...EMPTY_DROP, expected_date: '2026-11-29' }, FORM_FIELDS, context), {})
    assert.deepEqual(
      checkValues({ ...EXPORT_DROP, expected_date: '2026-11-29' }, FORM_FIELDS, { ...CONTEXT, cutoffDate: null }),
      {},
    )
  })
})

describe('dateRange', () => {
  test('ngày theo giờ Việt Nam của máy chủ, không theo UTC', () => {
    assert.deepEqual(dateRange(NOW, 30), { min: '2026-11-26', max: '2026-12-26', maxDaysAhead: 30 })
    // 23:30 25/11 UTC là 06:30 26/11 giờ Việt Nam.
    assert.equal(dateRange(Date.parse('2026-11-25T23:30:00Z'), 30).min, '2026-11-26')
    // 16:59 UTC là 23:59 cùng ngày giờ Việt Nam; 17:00 UTC đã sang ngày sau.
    assert.equal(dateRange(Date.parse('2026-11-26T16:59:00Z'), 0).max, '2026-11-26')
    assert.equal(dateRange(Date.parse('2026-11-26T17:00:00Z'), 0).max, '2026-11-27')
    // Qua cuối năm.
    assert.equal(dateRange(Date.parse('2026-12-20T03:00:00Z'), 30).max, '2027-01-19')
  })
})

describe('vgmExcess', () => {
  test('câu VGM vượt như máy chủ: "VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)"', () => {
    const excess = vgmExcess({ ...EXPORT_DROP, vgm_kg: '31720' }, 30_480)
    assert.deepEqual(excess, { excess: 1240, vgm: 31_720, limit: 30_480 })
    assert.equal(
      fill(common.gateTransactions.form.errors.vgmOver, vgmExcessParams(excess!)),
      'VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)',
    )
  })

  test('không vượt, sai dạng hoặc ô bị ẩn: không cảnh báo; giới hạn lấy từ tham số', () => {
    assert.equal(vgmExcess({ ...EXPORT_DROP, vgm_kg: '30480' }, 30_480), null)
    assert.equal(vgmExcess({ ...EXPORT_DROP, vgm_kg: 'abc' }, 30_480), null)
    assert.equal(vgmExcess({ ...EXPORT_DROP, kind: 'EMPTY_DROP', vgm_kg: '31720' }, 30_480), null)
    assert.deepEqual(vgmExcess({ ...EXPORT_DROP, vgm_kg: '25.000' }, 24_000), { excess: 1000, vgm: 25_000, limit: 24_000 })
  })
})

describe('parse', () => {
  test('VGM nhận chấm ngăn hàng nghìn; nhiệt độ nhận phẩy, dấu trừ Unicode, số 0 thừa', () => {
    assert.equal(parseVgm('24.600'), 24_600)
    assert.equal(parseVgm('2.46'), null)
    assert.equal(parseTemperature('−18,5'), -18.5)
    assert.equal(parseTemperature('-18.50'), -18.5)
    assert.equal(parseTemperature('30'), 30)
  })
})

describe('createPayload', () => {
  test('chỉ gửi trường của loại đang chọn, đã làm sạch như máy chủ', () => {
    assert.deepEqual(createPayload({ ...EXPORT_DROP, document_no: 'còn trong ô ẩn', line: 'MSC' }), {
      kind: 'EXPORT_DROP',
      container_number: 'TCXU0759543',
      cargo_kind: 'GP',
      booking_no: 'BKG2611-0457',
      declaration_no: '306 1234 5678',
      vgm_kg: 24_600,
      seal_no: 'VN88412',
      vessel_visit_id: 12,
      expected_date: '2026-11-27',
    })
    // Đổi sang lấy hàng nhập: booking vẫn trong state nhưng không gửi.
    assert.deepEqual(createPayload({ ...EXPORT_DROP, kind: 'IMPORT_PICKUP', document_no: 'DO-1' }), {
      kind: 'IMPORT_PICKUP',
      container_number: 'TCXU0759543',
      document_no: 'DO-1',
      expected_date: '2026-11-27',
    })
    assert.deepEqual(createPayload({ ...EXPORT_DROP, cargo_kind: 'RF', set_temperature_c: '-18,5' }).set_temperature_c, -18.5)
    assert.equal('line' in createPayload(EMPTY_DROP), false)
    assert.equal(createPayload({ ...EMPTY_DROP, line: ' Evergreen ' }).line, 'Evergreen')
  })
})

describe('nháp', () => {
  test('khóa theo tên đăng nhập + route', () => {
    assert.equal(draftKey('e2e-khach-hang'), 'mis-nhap:e2e-khach-hang:/giao-dich/dang-ky')
  })

  test('đọc lại đúng giá trị; hỏng hay sai dạng thì null', () => {
    assert.deepEqual(parseDraft(JSON.stringify(EXPORT_DROP)), EXPORT_DROP)
    assert.deepEqual(parseDraft(JSON.stringify({ kind: 'EMPTY_DROP', document_no: 'LTR', vgm_kg: 5 })), {
      ...EMPTY_VALUES,
      kind: 'EMPTY_DROP',
      document_no: 'LTR',
    })
    assert.equal(parseDraft(null), null)
    assert.equal(parseDraft('{'), null)
    assert.equal(parseDraft('"chuỗi"'), null)
    assert.equal(parseDraft(JSON.stringify({ kind: 'KHAC' })), null)
  })
})
