import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  decisionOf,
  documentRows,
  parseTransactionId,
  withPeriod,
  type DocumentSource,
} from '../../src/features/gate-transactions/approval.ts'

// G1 · Chờ duyệt (story 3.2 phần B): dòng chứng từ của hồ sơ, kết quả đã quyết, câu lý do, id trên
// đường dẫn.

const EMPTY_DROP: DocumentSource = {
  kind: 'EMPTY_DROP',
  cargo_kind: 'GP',
  booking_no: null,
  document_no: 'LTR-0457',
  declaration_no: null,
  vessel_visit: null,
  expected_date: '2026-11-27',
  vgm_kg: null,
  seal_no: null,
  imdg_class: null,
  set_temperature_c: null,
  line: null,
  company: { id: 1, name: 'Công ty Vận tải Milu' },
}

describe('documentRows', () => {
  test('hạ rỗng: chỉ trường có giá trị, ngày dd/mm/yyyy, doanh nghiệp cuối', () => {
    assert.deepEqual(documentRows(EMPTY_DROP), [
      { field: 'cargo_kind', value: 'GP' },
      { field: 'document_no', value: 'LTR-0457' },
      { field: 'expected_date', value: '27/11/2026' },
      { field: 'company', value: 'Công ty Vận tải Milu' },
    ])
  })

  test('hạ hàng xuất DG reefer đủ trường: thứ tự cố định, VGM và nhiệt độ theo vi-VN', () => {
    const rows = documentRows({
      ...EMPTY_DROP,
      kind: 'EXPORT_DROP',
      cargo_kind: 'RF',
      booking_no: 'BKG2611-0457',
      document_no: null,
      declaration_no: '30612345678',
      vessel_visit: { id: 7, label: 'MSC ANNA / 245N' },
      vgm_kg: 24600,
      seal_no: 'VN88412',
      imdg_class: '3',
      set_temperature_c: -18,
      line: 'MSC',
    })
    assert.deepEqual(
      rows.map((row) => row.field),
      [
        'cargo_kind',
        'booking_no',
        'declaration_no',
        'vessel_visit',
        'expected_date',
        'vgm_kg',
        'seal_no',
        'imdg_class',
        'set_temperature_c',
        'line',
        'company',
      ],
    )
    const value = (field: string) => rows.find((row) => row.field === field)?.value
    assert.equal(value('vessel_visit'), 'MSC ANNA / 245N')
    assert.equal(value('vgm_kg'), '24.600 kg')
    assert.equal(value('set_temperature_c'), '-18,0 °C')
  })

  test('chuỗi rỗng hoặc chỉ khoảng trắng coi như không có; số 0 vẫn hiện', () => {
    const rows = documentRows({ ...EMPTY_DROP, document_no: '  ', line: '', set_temperature_c: 0 })
    assert.deepEqual(
      rows.map((row) => row.field),
      ['cargo_kind', 'expected_date', 'set_temperature_c', 'company'],
    )
    assert.equal(rows[2].value, '0,0 °C')
  })
})

describe('decisionOf', () => {
  test('còn chờ: null; duyệt: mã GD-; từ chối: lý do', () => {
    assert.equal(decisionOf({ status: 'PENDING', code: null, reject_reason: null }), null)
    assert.deepEqual(decisionOf({ status: 'APPROVED', code: 'GD-000001', reject_reason: null }), {
      kind: 'approved',
      code: 'GD-000001',
    })
    assert.deepEqual(decisionOf({ status: 'REJECTED', code: null, reject_reason: 'Sai booking' }), {
      kind: 'rejected',
      reason: 'Sai booking',
    })
  })

  test('đã đóng (retro Epic 5 A5): vẫn là đã duyệt, giữ mã GD-', () => {
    assert.deepEqual(decisionOf({ status: 'CLOSED', code: 'GD-000002', reject_reason: null }), {
      kind: 'approved',
      code: 'GD-000002',
    })
  })
})

describe('withPeriod', () => {
  test('thêm dấu chấm khi câu chưa có dấu kết thúc', () => {
    assert.equal(withPeriod('Sai booking'), 'Sai booking.')
    assert.equal(withPeriod('Sai booking.'), 'Sai booking.')
    assert.equal(withPeriod('Hết hạn?  '), 'Hết hạn?')
    assert.equal(withPeriod('Chờ…'), 'Chờ…')
  })
})

describe('parseTransactionId', () => {
  test('chỉ nhận số nguyên dương', () => {
    assert.equal(parseTransactionId('42'), 42)
    for (const value of ['0', '-1', '01', '1.5', 'abc', '', '99999999999999999']) {
      assert.equal(parseTransactionId(value), null, value)
    }
  })
})
