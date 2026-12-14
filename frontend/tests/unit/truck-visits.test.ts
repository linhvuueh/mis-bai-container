import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import {
  draftFromTransaction,
  parseDraft,
  type ReregisterSource,
} from '../../src/features/gate-transactions/draft.ts'
import { STATUS_CHIPS } from '../../src/features/gate-transactions/labels.ts'
import { checkValues, createPayload, dateRange, fieldsFor } from '../../src/features/gate-transactions/rules.ts'
import {
  gateTime,
  gateView,
  showsHold,
  type GateFacts,
  type GateFormatters,
  type GateView,
} from '../../src/features/gate-transactions/truck-visits.ts'
import { copyText, type ClipboardWriter } from '../../src/lib/copy-text.ts'

// K3 · Lượt xe (story 3.3, story 5.8 phần C): sao chép mã lượt kèm phương án dự phòng, dòng nào hiện
// "Bị giữ", trạng thái gate (đã gate-in kèm block–bay, đã gate-out kèm thời gian trong cảng), nháp K2
// của "Đăng ký lại".

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<string, unknown>

/** Đọc một khóa dịch dạng 'truckVisits.a.b'. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown> | undefined)?.[part]
  assert.equal(typeof node, 'string', key)
  return node as string
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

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

  test('xe chưa ra cổng (chưa có lượt, APPROVED, GATE_IN_PENDING, GATED_IN): vẫn hiện; GATED_OUT: không', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      for (const visitStatus of [undefined, null, 'APPROVED', 'GATE_IN_PENDING', 'GATED_IN'] as const) {
        assert.equal(showsHold({ kind, status: 'APPROVED', container_condition: held }, visitStatus), true, `${kind} ${visitStatus}`)
      }
      assert.equal(showsHold({ kind, status: 'APPROVED', container_condition: held }, 'GATED_OUT'), false, kind)
      // Lượt Điều độ đã đóng (retro Epic 5 A5): xe không làm tiếp, không hiện "Bị giữ".
      assert.equal(showsHold({ kind, status: 'CLOSED', container_condition: held }, 'CLOSED'), false, kind)
    }
    assert.equal(showsHold({ kind: 'EXPORT_DROP', status: 'APPROVED', container_condition: held }, 'GATED_IN'), false)
  })
})

describe('gateView', () => {
  // Định dạng giả, đủ phân biệt nhánh cùng ngày và khác ngày; giờ Việt Nam = UTC+7.
  const format: GateFormatters = { time: (iso) => `time(${iso})`, shortDateTime: (iso) => `short(${iso})` }
  // 11:00 05/12 giờ Việt Nam.
  const NOW = Date.parse('2026-12-05T04:00:00Z')
  const IN = '2026-12-05T02:38:00Z' // 09:38 05/12 giờ VN
  const OUT = '2026-12-05T03:52:00Z' // 10:52 05/12 giờ VN

  function visit(extra: Partial<GateFacts> = {}): GateFacts {
    return { status: 'APPROVED', gated_in_at: null, gated_out_at: null, slot: null, ...extra }
  }

  /** Mọi khóa dịch luật trả về đều có trong common.json. */
  function assertKeys(view: GateView) {
    if (view.state === 'none') return
    text(view.chip.key)
    if (view.state === 'gatedIn') {
      if (view.blockBay) text(view.blockBay.key)
      if (view.note) text(view.note.key)
    } else if (view.dwell) {
      text(view.dwell.key)
      text(view.dwell.duration.key)
    }
  }

  test('chưa vào cổng: chưa có lượt, APPROVED, GATE_IN_PENDING đều là none (giữ chip giao dịch)', () => {
    assert.deepEqual(gateView('EXPORT_DROP', null, NOW, format), { state: 'none' })
    assert.deepEqual(gateView('EXPORT_DROP', undefined, NOW, format), { state: 'none' })
    assert.deepEqual(gateView('EXPORT_DROP', visit(), NOW, format), { state: 'none' })
    assert.deepEqual(gateView('IMPORT_PICKUP', visit({ status: 'GATE_IN_PENDING' }), NOW, format), { state: 'none' })
  })

  test('hạ hàng đã gate-in có ô: chip giờ vào, block–bay "F5 – bay 31", không câu đã lên xe', () => {
    const view = gateView('EXPORT_DROP', visit({ status: 'GATED_IN', gated_in_at: IN, slot: { block_code: 'F5', bay: 31 } }), NOW, format)
    assert.deepEqual(view, {
      state: 'gatedIn',
      chip: { key: 'truckVisits.gate.gatedInAt', values: { time: `time(${IN})` } },
      blockBay: { key: 'truckVisits.gate.blockBay', values: { block: 'F5', bay: 31 } },
      note: null,
    })
    assertKeys(view)
    assert.equal(fill(text('truckVisits.gate.blockBay'), { block: 'F5', bay: 31 }), 'F5 – bay 31')
    assert.equal(fill(text('truckVisits.gate.gatedInAt'), { time: '09:38' }), 'Đã gate-in · 09:38')
  })

  test('hạ hàng đã gate-in không có ô: không thêm dòng', () => {
    const view = gateView('EMPTY_DROP', visit({ status: 'GATED_IN', gated_in_at: IN }), NOW, format)
    assert.equal(view.state, 'gatedIn')
    if (view.state !== 'gatedIn') return
    assert.equal(view.blockBay, null)
    assert.equal(view.note, null)
  })

  test('lấy hàng đã gate-in, container còn ở ô: block–bay; đã nhấc lên xe (slot null): câu đã lên xe', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      const inYard = gateView(kind, visit({ status: 'GATED_IN', gated_in_at: IN, slot: { block_code: 'C2', bay: 7 } }), NOW, format)
      assert.equal(inYard.state === 'gatedIn' && inYard.note, null, kind)
      assert.deepEqual(inYard.state === 'gatedIn' && inYard.blockBay?.values, { block: 'C2', bay: 7 }, kind)

      const onTruck = gateView(kind, visit({ status: 'GATED_IN', gated_in_at: IN }), NOW, format)
      assert.equal(onTruck.state, 'gatedIn')
      if (onTruck.state !== 'gatedIn') return
      assert.equal(onTruck.blockBay, null)
      assert.deepEqual(onTruck.note, { key: 'truckVisits.gate.onTruck' })
      assertKeys(onTruck)
      assert.equal(text('truckVisits.gate.onTruck'), 'Container đã lên xe, xe chờ ra cổng.')
    }
  })

  test('lấy hàng đã gate-in bị giữ (slot null): không câu đã lên xe cạnh "Bị giữ"; còn ô thì vẫn block–bay', () => {
    const onTruck = gateView('IMPORT_PICKUP', visit({ status: 'GATED_IN', gated_in_at: IN }), NOW, format, true)
    assert.equal(onTruck.state, 'gatedIn')
    if (onTruck.state !== 'gatedIn') return
    assert.equal(onTruck.note, null)
    assert.equal(onTruck.blockBay, null)

    const inYard = gateView('EMPTY_PICKUP', visit({ status: 'GATED_IN', gated_in_at: IN, slot: { block_code: 'C2', bay: 7 } }), NOW, format, true)
    assert.deepEqual(inYard.state === 'gatedIn' && inYard.blockBay?.values, { block: 'C2', bay: 7 })
    assert.equal(inYard.state === 'gatedIn' && inYard.note, null)
  })

  test('đã gate-out: chip giờ ra, thời gian trong cảng 1 giờ 14 phút', () => {
    const view = gateView('IMPORT_PICKUP', visit({ status: 'GATED_OUT', gated_in_at: IN, gated_out_at: OUT }), NOW, format)
    assert.deepEqual(view, {
      state: 'gatedOut',
      chip: { key: 'truckVisits.gate.gatedOutAt', values: { time: `time(${OUT})` } },
      dwell: { key: 'gateOut.result.dwell', duration: { key: 'gateOut.dwell.hours', values: { h: 1, m: 14 } } },
    })
    assertKeys(view)
    const duration = fill(text('gateOut.dwell.hours'), { h: 1, m: 14 })
    assert.equal(fill(text('gateOut.result.dwell'), { duration }), 'Thời gian trong cảng: 1 giờ 14 phút')
  })

  test('đã gate-out thiếu giờ vào: chip, không dòng thời gian', () => {
    const view = gateView('EXPORT_DROP', visit({ status: 'GATED_OUT', gated_out_at: OUT }), NOW, format)
    assert.equal(view.state, 'gatedOut')
    if (view.state !== 'gatedOut') return
    assert.equal(view.chip.key, 'truckVisits.gate.gatedOutAt')
    assert.equal(view.dwell, null)
  })

  test('vào cổng hôm trước: chip gate-in kèm ngày ("09:38 04/12")', () => {
    const yesterday = '2026-12-04T02:38:00Z'
    const view = gateView('EXPORT_DROP', visit({ status: 'GATED_IN', gated_in_at: yesterday, slot: { block_code: 'F5', bay: 31 } }), NOW, format)
    assert.deepEqual(view.state === 'gatedIn' && view.chip, { key: 'truckVisits.gate.gatedInAt', values: { time: `short(${yesterday})` } })
  })

  test('ra cổng hôm trước: giờ kèm ngày ("10:52 04/12")', () => {
    const yesterday = '2026-12-04T03:52:00Z'
    const view = gateView('EXPORT_DROP', visit({ status: 'GATED_OUT', gated_in_at: '2026-12-04T02:38:00Z', gated_out_at: yesterday }), NOW, format)
    assert.deepEqual(view.state === 'gatedOut' && view.chip, { key: 'truckVisits.gate.gatedOutAt', values: { time: `short(${yesterday})` } })
  })

  test('thiếu giờ hoặc giờ không đọc được: chip không kèm giờ, khóa vẫn có trong common.json', () => {
    const gatedIn = gateView('EXPORT_DROP', visit({ status: 'GATED_IN' }), NOW, format)
    assert.deepEqual(gatedIn.state === 'gatedIn' && gatedIn.chip, { key: 'truckVisits.gate.gatedIn', values: {} })
    assertKeys(gatedIn)
    const gatedOut = gateView('EXPORT_DROP', visit({ status: 'GATED_OUT', gated_out_at: 'không-phải-giờ' }), NOW, format)
    assert.deepEqual(gatedOut.state === 'gatedOut' && gatedOut.chip, { key: 'truckVisits.gate.gatedOut', values: {} })
    assertKeys(gatedOut)
  })

  test('khóa hai dòng giờ của trang một lượt có trong common.json', () => {
    assert.equal(text('truckVisits.gate.gatedInRow'), 'Vào cổng')
    assert.equal(text('truckVisits.gate.gatedOutRow'), 'Ra cổng')
    text('truckVisits.gate.blockBayLabel')
  })
})

describe('gateTime', () => {
  const format: GateFormatters = { time: () => 'time', shortDateTime: () => 'short' }

  test('cùng ngày theo giờ Việt Nam: chỉ giờ; khác ngày: giờ kèm ngày', () => {
    // Bây giờ: 00:10 05/12 giờ VN (17:10Z ngày 04).
    const now = Date.parse('2026-12-04T17:10:00Z')
    // 23:30 04/12 giờ VN: cùng ngày UTC với bây giờ nhưng khác ngày VN.
    assert.equal(gateTime('2026-12-04T16:30:00Z', now, format), 'short')
    // 06:30 05/12 giờ VN: cùng ngày VN.
    assert.equal(gateTime('2026-12-04T23:30:00Z', now, format), 'time')
    // 07:05 05/12 giờ VN: khác ngày UTC nhưng cùng ngày VN.
    assert.equal(gateTime('2026-12-05T00:05:00Z', now, format), 'time')
  })

  test('giờ không đọc được: null', () => {
    assert.equal(gateTime('x', Date.now(), format), null)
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

describe('chip trạng thái giao dịch (K1, K3)', () => {
  test('đã đóng (retro Epic 5 A5): chip-cancelled "Đã đóng"', () => {
    assert.equal(STATUS_CHIPS.CLOSED.variant, 'cancelled')
    assert.equal(text(STATUS_CHIPS.CLOSED.labelKey), 'Đã đóng')
  })
})
