import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  draftFromTransaction,
  parseDraft,
  type ReregisterSource,
} from '../../src/features/gate-transactions/draft.ts'
import { checkValues, createPayload, dateRange, fieldsFor } from '../../src/features/gate-transactions/rules.ts'
import { showsHold } from '../../src/features/gate-transactions/truck-visits.ts'
import { copyText, type ClipboardWriter } from '../../src/lib/copy-text.ts'

// K3 · Lượt xe (story 3.3): sao chép mã lượt kèm phương án dự phòng, dòng nào hiện "Bị giữ", nháp K2
// của "Đăng ký lại".

describe('copyText', () => {
  test('có Clipboard API: ghi đúng chuỗi liền, không bôi chọn', async () => {
    const written: string[] = []
    let selected = false
    const clipboard: ClipboardWriter = {
      writeText: async (text) => {
        written.push(text)
      },
    }

    const result = await copyText('LX-000457', { clipboard, fallback: () => (selected = true) })

    assert.equal(result, 'copied')
    assert.deepEqual(written, ['LX-000457'])
    assert.equal(selected, false)
  })

  test('không có Clipboard API (trang HTTP qua LAN): bôi chọn, báo failed', async () => {
    let selected = false

    const result = await copyText('LX-000457', { clipboard: undefined, fallback: () => (selected = true) })

    assert.equal(result, 'failed')
    assert.equal(selected, true)
  })

  test('ghi lỗi (bị từ chối quyền): bôi chọn, báo failed', async () => {
    let selected = false
    const clipboard: ClipboardWriter = {
      writeText: () => Promise.reject(new Error('NotAllowedError')),
    }

    const result = await copyText('LX-000457', { clipboard, fallback: () => (selected = true) })

    assert.equal(result, 'failed')
    assert.equal(selected, true)
  })

  test('bôi chọn cũng lỗi: vẫn chỉ báo failed, không ném', async () => {
    const result = await copyText('LX-000457', {
      clipboard: undefined,
      fallback: () => {
        throw new Error('không có selection')
      },
    })

    assert.equal(result, 'failed')
  })

  test('node không có navigator.clipboard: mặc định là failed', async () => {
    assert.equal(await copyText('LX-000457'), 'failed')
  })

  test('không truyền `clipboard` thì dùng clipboard của trình duyệt; truyền `undefined` là không có', async () => {
    const written: string[] = []
    const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: { clipboard: { writeText: async (text: string) => void written.push(text) } },
    })
    try {
      assert.equal(await copyText('LX-000457'), 'copied')
      assert.equal(await copyText('LX-000458', { clipboard: undefined }), 'failed')
      assert.deepEqual(written, ['LX-000457'])
    } finally {
      if (original) Object.defineProperty(globalThis, 'navigator', original)
      else delete (globalThis as { navigator?: unknown }).navigator
    }
  })
})

describe('showsHold', () => {
  const held = { customs_status: 'NOT_CLEARED' as const, held: true, held_reasons: [{ code: 'NOT_CLEARED' as const, message: 'Hải quan chưa thông quan.' }] }
  const clear = { customs_status: 'CLEARED' as const, held: false, held_reasons: [] }

  test('lấy hàng nhập và lấy rỗng chưa bị từ chối, máy chủ báo bị giữ: hiện', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      for (const status of ['PENDING', 'APPROVED'] as const) {
        assert.equal(showsHold({ kind, status, container_condition: held }), true, `${kind} ${status}`)
      }
    }
  })

  test('đã từ chối, hạ hàng, hoặc không bị giữ: không hiện', () => {
    assert.equal(showsHold({ kind: 'IMPORT_PICKUP', status: 'REJECTED', container_condition: held }), false)
    assert.equal(showsHold({ kind: 'EXPORT_DROP', status: 'APPROVED', container_condition: held }), false)
    assert.equal(showsHold({ kind: 'EMPTY_DROP', status: 'PENDING', container_condition: held }), false)
    assert.equal(showsHold({ kind: 'IMPORT_PICKUP', status: 'APPROVED', container_condition: clear }), false)
  })
})

const EXPORT_RF: ReregisterSource = {
  kind: 'EXPORT_DROP',
  container_number: 'TCXU0759543',
  cargo_kind: 'RF',
  booking_no: 'BKG2611-0457',
  declaration_no: '30612345678',
  document_no: null,
  vessel_visit: { id: 7, label: 'MSC ANNA / 245N' },
  vgm_kg: 24600,
  seal_no: 'VN88412',
  imdg_class: null,
  set_temperature_c: -18.5,
  line: null,
}

describe('draftFromTransaction', () => {
  test('hạ hàng xuất reefer: đủ dữ liệu cũ, ngày dự kiến trống', () => {
    assert.deepEqual(draftFromTransaction(EXPORT_RF), {
      kind: 'EXPORT_DROP',
      container_number: 'TCXU0759543',
      cargo_kind: 'RF',
      imdg_class: '',
      set_temperature_c: '-18,5',
      booking_no: 'BKG2611-0457',
      declaration_no: '30612345678',
      document_no: '',
      vgm_kg: '24600',
      seal_no: 'VN88412',
      vessel_visit_id: '7',
      line: '',
      expected_date: '',
    })
  })

  test('hạ hàng xuất DG và hạ rỗng có hãng tàu', () => {
    const dg = draftFromTransaction({ ...EXPORT_RF, cargo_kind: 'DG', imdg_class: '2.1', set_temperature_c: null })
    assert.equal(dg.imdg_class, '2.1')
    assert.equal(dg.set_temperature_c, '')

    const empty = draftFromTransaction({
      ...EXPORT_RF,
      kind: 'EMPTY_DROP',
      cargo_kind: 'GP',
      booking_no: null,
      declaration_no: null,
      document_no: 'CT-0457',
      vessel_visit: null,
      vgm_kg: null,
      seal_no: null,
      set_temperature_c: null,
      line: 'MSC',
    })
    assert.equal(empty.kind, 'EMPTY_DROP')
    assert.equal(empty.cargo_kind, 'GP')
    assert.equal(empty.document_no, 'CT-0457')
    assert.equal(empty.line, 'MSC')
    assert.equal(empty.vessel_visit_id, '')
  })

  test('lấy hàng: không điền loại hàng (máy chủ chép từ lượt container)', () => {
    const pickup = draftFromTransaction({
      ...EXPORT_RF,
      kind: 'IMPORT_PICKUP',
      cargo_kind: 'DG',
      booking_no: null,
      declaration_no: null,
      document_no: 'DO-1',
      vessel_visit: null,
      vgm_kg: null,
      seal_no: null,
      set_temperature_c: null,
    })
    assert.equal(pickup.cargo_kind, '')
    assert.equal(pickup.document_no, 'DO-1')
  })

  test('nháp đọc lại được, chỉ thiếu ngày dự kiến; chọn ngày xong thì thân request như giao dịch cũ', () => {
    const values = draftFromTransaction(EXPORT_RF)
    assert.deepEqual(parseDraft(JSON.stringify(values)), values)

    const dates = dateRange(Date.parse('2026-11-28T03:00:00Z'), 30)
    const context = { dates, cutoffDate: '2026-12-05' }
    assert.deepEqual(Object.keys(checkValues(values, fieldsFor(values), context)), ['expected_date'])

    const withDate = { ...values, expected_date: '2026-11-29' }
    assert.deepEqual(checkValues(withDate, fieldsFor(withDate), context), {})
    assert.deepEqual(createPayload(withDate), {
      kind: 'EXPORT_DROP',
      container_number: 'TCXU0759543',
      cargo_kind: 'RF',
      set_temperature_c: -18.5,
      booking_no: 'BKG2611-0457',
      declaration_no: '30612345678',
      vgm_kg: 24600,
      seal_no: 'VN88412',
      vessel_visit_id: 7,
      expected_date: '2026-11-29',
    })
  })
})
