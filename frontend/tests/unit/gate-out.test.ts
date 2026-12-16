import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, describe, test } from 'node:test'

import type { GateOutStatusOut } from '../../src/client/types.gen.ts'
import { lookupBanner, waitingRowView } from '../../src/features/gate-in/lane-errors.ts'
import {
  clearGateOutDraft,
  EMPTY_GATE_OUT_DRAFT,
  gateOutDraftKey,
  isBlankGateOutDraft,
  parseGateOutDraft,
  readGateOutDraft,
  serializeGateOutDraft,
  writeGateOutDraft,
} from '../../src/features/gate-out/draft.ts'
import {
  BLOCKER_ACTION_KEYS,
  blockerBanner,
  canLeaveCheck,
  checkChips,
  checkProblems,
  confirmBody,
  confirmErrorRoute,
  deliverChip,
  GATE_OUT_LOOKUP_ACTION_KEYS,
  GATE_OUT_PATH,
  gatedInLine,
  gatedOutBanner,
  isBlockerCode,
  laneCodeLabel,
  lookupOutcome,
  mismatchedFields,
  notGatedInBanner,
  orderLine,
  plateKey,
  plateMatches,
  sealAccepted,
  serverCheckErrors,
  successTitle,
} from '../../src/features/gate-out/rules.ts'
import { dwellMinutes, dwellText } from '../../src/lib/dwell.ts'

// Story 5.8 phần B: luật thuần của G4 · Ra cổng (kết quả tra mã, hồ sơ, đối chiếu biển số/container/seal,
// body xác nhận, dải chặn, lỗi xác nhận đưa về bước nào), nhãn dòng "Xe đang chờ" theo chiều làn, câu "đã
// gate-out lúc" của G2, thời gian trong cảng (src/lib/dwell.ts) và nháp form. Mỗi dòng I/O Matrix của
// spec-5-8b-giao-dien-g4-gate-out.md tách được ra luật thuần có ít nhất một test (luật điều hướng làn ở
// gate-lane-rules.test.ts, screens.test.ts).

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<string, unknown>

/** Đọc một khóa dịch dạng 'gateOut.a.b'. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown>)[part]
  assert.equal(typeof node, 'string', key)
  return node as string
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

const hhmm = (iso: string) => iso.slice(11, 16)

function status(extra: Partial<GateOutStatusOut> = {}): GateOutStatusOut {
  return {
    code: 'LX-000512',
    status: 'GATED_IN',
    kind: 'IMPORT_PICKUP',
    container_number: 'MINU2045180',
    container_number_display: 'MINU 204518 0',
    expected_seal: 'VN 88421',
    plate_no_in: '51C-123.45',
    gated_in_at: '2026-12-05T09:38:00Z',
    lane_in: 'IN-3',
    gated_out_at: null,
    lane_out: null,
    deliver_ok: true,
    deliver_reasons: [],
    order_code: 'L-1302',
    order_done: true,
    blocker: null,
    ...extra,
  }
}

const DROP = status({
  kind: 'EXPORT_DROP',
  expected_seal: '',
  order_code: null,
  order_done: null,
  deliver_ok: true,
  deliver_reasons: [],
})

describe('tra mã lượt', () => {
  test('GATED_IN gate-out được; GATED_OUT là đã ra cổng', () => {
    assert.equal(lookupOutcome('GATED_IN'), 'ok')
    assert.equal(lookupOutcome('GATED_OUT'), 'gatedOut')
  })

  test('đã gate-out: "… đã gate-out lúc HH:MM." kèm "Lượt xe tiếp theo"; thiếu giờ thì không ghi giờ', () => {
    const banner = gatedOutBanner('LX-000512', '2026-12-05T11:52:00Z', hhmm)
    assert.ok(banner.key)
    assert.equal(fill(text(banner.key), banner.params), 'LX-000512 đã gate-out lúc 11:52.')
    assert.deepEqual(banner.actions, ['nextVisit'])
    const noTime = gatedOutBanner('LX-000512', null, hhmm)
    assert.ok(noTime.key)
    assert.equal(fill(text(noTime.key), noTime.params), 'LX-000512 đã gate-out.')
  })

  test('chưa gate-in (409): câu máy chủ nguyên văn, "Lượt xe tiếp theo" và "Đổi làn"', () => {
    const message = 'LX-000457 chưa gate-in. Xe cần vào làn IN trước.'
    const banner = notGatedInBanner(message)
    assert.equal(banner.message, message)
    assert.equal(banner.key, null)
    assert.deepEqual(banner.actions, ['nextVisit', 'changeLane'])
    assert.deepEqual(
      banner.actions.map((action) => text(GATE_OUT_LOOKUP_ACTION_KEYS[action])),
      ['Lượt xe tiếp theo', 'Đổi làn'],
    )
  })

  test('G2: lượt đã gate-out có giờ ra thì "… đã gate-out lúc HH:MM." (câu chung với G4)', () => {
    const banner = lookupBanner(
      'gatedOut',
      { code: 'LX-000457', gated_in_at: '2026-12-05T10:38:00Z', gated_out_at: '2026-12-05T11:52:00Z', lane_in: null, transaction: { reject_reason: null } },
      hhmm,
    )
    assert.equal(fill(text(banner.key), banner.params), 'LX-000457 đã gate-out lúc 11:52.')
    assert.deepEqual(banner.actions, ['viewVisit', 'nextVisit'])
    const noTime = lookupBanner('gatedOut', { code: 'LX-000457', gated_in_at: null, gated_out_at: null, lane_in: null, transaction: { reject_reason: null } }, hhmm)
    assert.equal(fill(text(noTime.key), noTime.params), 'LX-000457 đã gate-out.')
  })
})

describe('hồ sơ', () => {
  test('"Gate-in 09:38 · làn IN 3"; thiếu phần nào thì bỏ phần đó', () => {
    const line = gatedInLine(status(), hhmm)
    assert.ok(line)
    assert.equal(fill(text(line.key), line.params), 'Gate-in 09:38 · làn IN 3')
    const timeOnly = gatedInLine(status({ lane_in: null }), hhmm)
    assert.ok(timeOnly)
    assert.equal(fill(text(timeOnly.key), timeOnly.params), 'Gate-in 09:38')
    const laneOnly = gatedInLine(status({ gated_in_at: null }), hhmm)
    assert.ok(laneOnly)
    assert.equal(fill(text(laneOnly.key), laneOnly.params), 'Gate-in · làn IN 3')
    assert.equal(gatedInLine(status({ gated_in_at: null, lane_in: null }), hhmm), null)
  })

  test('mã làn thành chữ sau "làn": IN-3 → IN 3, OUT-12 → OUT 12; mã lạ giữ nguyên', () => {
    assert.equal(laneCodeLabel('IN-3'), 'IN 3')
    assert.equal(laneCodeLabel('OUT-12'), 'OUT 12')
    assert.equal(laneCodeLabel('X'), 'X')
  })

  test('chip điều kiện giao: "Đủ điều kiện giao", hay "Bị giữ" kèm lý do; xe hạ hàng không có chip', () => {
    const ok = deliverChip(status())
    assert.ok(ok)
    assert.equal(ok.variant, 'success')
    assert.equal(text(ok.labelKey), 'Đủ điều kiện giao')
    const held = deliverChip(status({ deliver_ok: false, deliver_reasons: ['Container còn cảnh báo mở: Sai seal.', ' '] }))
    assert.ok(held)
    assert.equal(held.variant, 'blocked')
    assert.equal(text(held.labelKey), 'Bị giữ')
    assert.equal(held.reasons, 'Container còn cảnh báo mở: Sai seal.')
    assert.equal(deliverChip(status({ deliver_ok: false, deliver_reasons: [] }))?.reasons, null)
    assert.equal(deliverChip(DROP), null)
  })

  test('lệnh lấy ra: "· Xong" / "· Chưa xong"; chưa có lệnh; hạ hàng không có dòng', () => {
    const done = orderLine(status())
    assert.ok(done?.params)
    assert.equal(fill(text(done.key), done.params), 'Lệnh lấy ra L-1302 · Xong')
    const notDone = orderLine(status({ order_done: false }))
    assert.ok(notDone?.params)
    assert.equal(fill(text(notDone.key), notDone.params), 'Lệnh lấy ra L-1302 · Chưa xong')
    const none = orderLine(status({ order_code: null, order_done: false }))
    assert.ok(none)
    assert.equal(text(none.key), 'Chưa có lệnh lấy ra')
    assert.equal(orderLine(DROP), null)
  })
})

describe('đối chiếu', () => {
  test('biển số so như máy chủ: bỏ khoảng trắng, "-", ".", viết hoa', () => {
    assert.equal(plateKey(' 51c-123.45 '), '51C12345')
    assert.equal(plateMatches('51C 12345', '51C-123.45'), true)
    assert.equal(plateMatches('51c12345', '51C-123.45'), true)
    assert.equal(plateMatches('51C-123.46', '51C-123.45'), false)
    assert.equal(plateMatches('', '51C-123.45'), false)
    assert.equal(plateMatches(' - ', '51C-123.45'), false)
  })

  test('seal: container không có seal thì nhận mọi seal; có seal thì phải khớp (bỏ khoảng trắng, viết hoa)', () => {
    assert.equal(sealAccepted('', ''), true)
    assert.equal(sealAccepted('XYZ 1', ''), true)
    assert.equal(sealAccepted('vn88421', 'VN 88421'), true)
    assert.equal(sealAccepted('VN 88422', 'VN 88421'), false)
    assert.equal(sealAccepted('', 'VN 88421'), false)
  })

  test('lấy hàng đủ khớp: ba chip "Khớp", đi tiếp được', () => {
    const entry = { plate: '51C-123.45', container: 'MINU2045180' }
    const chips = checkChips(entry, 'VN 88421', status())
    assert.deepEqual(chips, { plate_no: 'match', container_number: 'match', seal_no: 'match' })
    assert.deepEqual(mismatchedFields(chips), [])
    assert.deepEqual(checkProblems(entry, 'VN 88421', status()), {})
    assert.equal(canLeaveCheck(entry, 'VN 88421', status()), true)
  })

  test('lệch biển số: chip lệch, không đi tiếp', () => {
    const entry = { plate: '51C-999.99', container: 'MINU2045180' }
    const chips = checkChips(entry, 'VN 88421', status())
    assert.equal(chips.plate_no, 'mismatch')
    assert.deepEqual(mismatchedFields(chips), ['plate_no'])
    assert.equal(canLeaveCheck(entry, 'VN 88421', status()), false)
  })

  test('lệch số container (đúng chữ số kiểm tra) và seal: hai chip lệch theo thứ tự ô', () => {
    // MINU 204581 1: đúng chữ số kiểm tra nhưng khác hồ sơ (EXPERIENCE.md UJ-2b).
    const entry = { plate: '51C-123.45', container: 'MINU2045811' }
    const chips = checkChips(entry, 'VN 1', status())
    assert.deepEqual(mismatchedFields(chips), ['container_number', 'seal_no'])
  })

  test('chưa so được thì không có chip: biển số trống, số container chưa đủ, seal trống, container không seal', () => {
    assert.deepEqual(checkChips({ plate: '', container: 'MINU20' }, '', status()), {})
    assert.deepEqual(checkChips({ plate: '51C-123.45', container: '' }, 'ABC 1', status({ expected_seal: '' })), { plate_no: 'match' })
  })

  test('lỗi ô: biển số bắt buộc; lấy hàng thêm số container (sai dạng) và seal khi container có seal', () => {
    assert.deepEqual(checkProblems({ plate: ' ', container: '' }, '', status()), {
      plate_no: 'required',
      container_number: 'required',
      seal_no: 'required',
    })
    assert.deepEqual(checkProblems({ plate: 'A', container: 'MINU2045181' }, 'VN 88421', status()), { container_number: 'containerInvalid' })
    assert.deepEqual(checkProblems({ plate: 'A', container: 'MINU2045180' }, '', status({ expected_seal: '' })), {})
  })

  test('biển số chỉ có dấu phân cách là trống: lỗi bắt buộc, không chip, không đi tiếp', () => {
    for (const plate of ['-', ' . ', '-.-']) {
      assert.deepEqual(checkProblems({ plate, container: '' }, '', DROP), { plate_no: 'required' }, plate)
      assert.deepEqual(checkChips({ plate, container: '' }, '', DROP), {}, plate)
      assert.equal(canLeaveCheck({ plate, container: '' }, '', DROP), false, plate)
    }
  })

  test('hạ hàng: chỉ biển số (không chip, không lỗi số container hay seal)', () => {
    const entry = { plate: '51C12345', container: '' }
    assert.deepEqual(checkChips(entry, '', DROP), { plate_no: 'match' })
    assert.deepEqual(checkProblems(entry, '', DROP), {})
    assert.equal(canLeaveCheck(entry, '', DROP), true)
    assert.deepEqual(checkProblems({ plate: '', container: '' }, '', DROP), { plate_no: 'required' })
  })
})

describe('body xác nhận', () => {
  test('lấy hàng: biển số, ảnh, số container, seal (trống: null)', () => {
    assert.deepEqual(confirmBody('IMPORT_PICKUP', { plate: ' 51C-123.45 ', container: 'MINU2045180' }, 'VN 88421', [7, 8]), {
      plate_no: '51C-123.45',
      photo_ids: [7, 8],
      container_number: 'MINU2045180',
      seal_no: 'VN 88421',
    })
    assert.equal(confirmBody('EMPTY_PICKUP', { plate: 'A', container: 'MINU2045180' }, '', [1]).seal_no, null)
  })

  test('hạ hàng: chỉ biển số và ảnh, không số container hay seal', () => {
    const body = confirmBody('EXPORT_DROP', { plate: '51C12345', container: 'MINU2045180' }, 'VN 1', [3])
    assert.deepEqual(body, { plate_no: '51C12345', photo_ids: [3] })
    assert.equal('container_number' in body, false)
    assert.equal('seal_no' in body, false)
  })

  test('lỗi theo trường của máy chủ gắn vào ô; trường khác bỏ qua', () => {
    assert.deepEqual(serverCheckErrors({ plate_no: ['Khác biển số lúc gate-in.'], photo_ids: ['x'] }), { plate_no: 'Khác biển số lúc gate-in.' })
  })
})

describe('dải chặn', () => {
  test('lệnh chưa xong: cảnh báo, "Cho xe chờ" và "Lượt xe tiếp theo"', () => {
    const banner = blockerBanner('PICKUP_NOT_DONE')
    assert.equal(banner.variant, 'warning')
    assert.deepEqual(banner.actions, ['waitAtLane', 'nextVisit'])
    assert.deepEqual(banner.actions.map((action) => text(BLOCKER_ACTION_KEYS[action])), ['Cho xe chờ', 'Lượt xe tiếp theo'])
    assert.equal(text(banner.blockedKey), 'Lệnh lấy ra chưa xong. Cho xe chờ hoặc mở lượt xe tiếp theo.')
  })

  test('bị giữ: dải chặn, "Cho xe chờ" và "Mở container"', () => {
    const banner = blockerBanner('CONTAINER_HELD')
    assert.equal(banner.variant, 'blocked')
    assert.deepEqual(banner.actions.map((action) => text(BLOCKER_ACTION_KEYS[action])), ['Cho xe chờ', 'Mở container'])
    assert.ok(text(banner.blockedKey).startsWith('Xe đang bị giữ.'))
  })

  test('mã điều chặn', () => {
    assert.equal(isBlockerCode('PICKUP_NOT_DONE'), true)
    assert.equal(isBlockerCode('CONTAINER_HELD'), true)
    assert.equal(isBlockerCode('GATE_OUT_MISMATCH'), false)
  })
})

describe('lỗi xác nhận', () => {
  test('điều chặn → dải chặn; lệch → Đối chiếu; thiếu ảnh → Ảnh; sai dạng ở ô → Đối chiếu; khác → dải chung', () => {
    assert.equal(confirmErrorRoute({ code: 'PICKUP_NOT_DONE', fields: {} }), 'blocker')
    assert.equal(confirmErrorRoute({ code: 'CONTAINER_HELD', fields: {} }), 'blocker')
    assert.equal(confirmErrorRoute({ code: 'GATE_OUT_MISMATCH', fields: { plate_no: ['x'] } }), 'check')
    assert.equal(confirmErrorRoute({ code: 'PHOTO_REQUIRED', fields: {} }), 'photos')
    assert.equal(confirmErrorRoute({ code: 'PLATE_NOT_VERIFIED', fields: {} }), 'photos')
    assert.equal(confirmErrorRoute({ code: 'VALIDATION_ERROR', fields: { plate_override_reason: ['x'] } }), 'photos')
    assert.equal(confirmErrorRoute({ code: 'VALIDATION_ERROR', fields: { seal_no: ['x'] } }), 'check')
    assert.equal(confirmErrorRoute({ code: 'VALIDATION_ERROR', fields: { photo_ids: ['x'] } }), 'banner')
    assert.equal(confirmErrorRoute({ code: 'TRUCK_VISIT_NOT_OPEN', fields: {} }), 'banner')
    assert.equal(confirmErrorRoute({ code: 'NETWORK_ERROR', fields: {} }), 'banner')
  })

  test('thành công: "Đã gate-out · LX-0512 · 10:52"', () => {
    const title = successTitle({ code: 'LX-0512', gated_out_at: '2026-12-05T10:52:00Z' }, hhmm)
    assert.equal(fill(text(title.key), title.params), 'Đã gate-out · LX-0512 · 10:52')
  })
})

describe('thời gian trong cảng', () => {
  const at = (minutes: number) => new Date(Date.parse('2026-12-05T09:38:00Z') + minutes * 60_000).toISOString()
  const say = (minutes: number) => {
    const dwell = dwellText(at(0), at(minutes))
    assert.ok(dwell)
    return fill(text(dwell.key), dwell.values)
  }

  test('09:38 → 10:52: "1 giờ 14 phút"; dòng đầy đủ', () => {
    const dwell = dwellText('2026-12-05T09:38:00Z', '2026-12-05T10:52:00Z')
    assert.ok(dwell)
    assert.equal(fill(text('gateOut.result.dwell'), { duration: fill(text(dwell.key), dwell.values) }), 'Thời gian trong cảng: 1 giờ 14 phút')
  })

  test('ngưỡng: 59 phút, 60 phút, 24 giờ', () => {
    assert.equal(say(0), '0 phút')
    assert.equal(say(59), '59 phút')
    assert.equal(say(60), '1 giờ 0 phút')
    assert.equal(say(24 * 60 - 1), '23 giờ 59 phút')
    assert.equal(say(24 * 60), '1 ngày 0 giờ')
    assert.equal(say(2 * 24 * 60 + 3 * 60 + 59), '2 ngày 3 giờ')
  })

  test('làm tròn xuống theo phút', () => {
    assert.equal(dwellMinutes('2026-12-05T09:38:00Z', '2026-12-05T10:37:59.999Z'), 59)
  })

  test('thiếu giờ, giờ hỏng hay giờ ra trước giờ vào: null', () => {
    assert.equal(dwellText(null, at(5)), null)
    assert.equal(dwellText(at(0), null), null)
    assert.equal(dwellText('hỏng', at(5)), null)
    assert.equal(dwellText(at(5), at(0)), null)
  })
})

describe('"Xe đang chờ" theo chiều làn', () => {
  test('RESOLVED ở làn OUT: "Đã gate-out"; làn IN (hay thiếu chiều) vẫn "Đã gate-in"', () => {
    const out = waitingRowView({ kind: 'PICKUP_NOT_DONE', status: 'RESOLVED', order_code: 'L-1302', lane_direction: 'OUT' })
    assert.deepEqual(out.chip, { variant: 'success', labelKey: 'gateOut.waitingList.resolved' })
    assert.equal(text(out.chip.labelKey), 'Đã gate-out')
    assert.equal(out.openable, false)
    assert.equal(out.dismissible, false)
    const inLane = waitingRowView({ kind: 'HELD', status: 'RESOLVED', order_code: null, lane_direction: 'IN' })
    assert.equal(text(inLane.chip.labelKey), 'Đã gate-in')
    assert.equal(text(waitingRowView({ kind: 'HELD', status: 'RESOLVED', order_code: null }).chip.labelKey), 'Đã gate-in')
  })

  test('OPEN PICKUP_NOT_DONE có lệnh: dòng phụ "Lệnh lấy ra L-…", mở được, bỏ được', () => {
    const view = waitingRowView({ kind: 'PICKUP_NOT_DONE', status: 'OPEN', order_code: 'L-1302', lane_direction: 'OUT' })
    assert.equal(text(view.chip.labelKey), 'Lệnh lấy ra chưa xong')
    assert.ok(view.orderLine)
    assert.equal(fill(text(view.orderLine.key), view.orderLine.params), 'Lệnh lấy ra L-1302')
    assert.equal(view.openable, true)
    assert.equal(view.dismissible, true)
  })

  test('OPEN loại khác không có dòng phụ lệnh', () => {
    assert.equal(waitingRowView({ kind: 'HELD', status: 'OPEN', order_code: 'L-1', lane_direction: 'OUT' }).orderLine, null)
  })
})

describe('chữ màn', () => {
  test('tiêu đề màn, dải sai làn, nút xác nhận', () => {
    assert.equal(text('shell.screens.ra-cong'), 'Ra cổng')
    assert.equal(text('gateOut.wrongLane'), 'Chọn làn OUT để gate-out ở màn này.')
    assert.equal(text('gateOut.confirm.submit'), 'Xác nhận gate-out')
  })
})

describe('nháp G4', () => {
  test('khóa theo tên đăng nhập và route /ra-cong', () => {
    assert.equal(GATE_OUT_PATH, '/ra-cong')
    assert.equal(gateOutDraftKey('gate1'), 'mis-nhap:gate1:/ra-cong')
  })

  test('đọc lại đúng nháp đã ghi', () => {
    const draft = { ...EMPTY_GATE_OUT_DRAFT, digits: '000512', step: 2, plate: '51C-123.45', container: 'MINU2045180', sealPrefix: 'VN', sealNumber: '88421' }
    assert.deepEqual(parseGateOutDraft(serializeGateOutDraft(draft)), draft)
  })

  test('hỏng hay sai dạng: null; bước sai thì bước đầu; chưa có mã thì bước đầu', () => {
    assert.equal(parseGateOutDraft(null), null)
    assert.equal(parseGateOutDraft('{'), null)
    assert.equal(parseGateOutDraft('[]'), null)
    assert.equal(parseGateOutDraft(JSON.stringify({ digits: '12', step: 9 }))?.step, 0)
    assert.equal(parseGateOutDraft(JSON.stringify({ digits: '', step: 2, plate: 'A' }))?.step, 0)
    assert.equal(parseGateOutDraft(JSON.stringify({ digits: 'LX-0012', step: 1 }))?.digits, '0012')
  })

  test('nháp trống không ghi', () => {
    assert.equal(isBlankGateOutDraft(EMPTY_GATE_OUT_DRAFT), true)
    assert.equal(isBlankGateOutDraft({ ...EMPTY_GATE_OUT_DRAFT, plate: 'A' }), false)
  })

  describe('sessionStorage', () => {
    const store = new Map<string, string>()
    const fake = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
      removeItem: (key: string) => void store.delete(key),
    }
    afterEach(() => {
      store.clear()
      delete (globalThis as { sessionStorage?: unknown }).sessionStorage
    })

    test('ghi, đọc, xóa', () => {
      ;(globalThis as { sessionStorage?: unknown }).sessionStorage = fake
      const draft = { ...EMPTY_GATE_OUT_DRAFT, digits: '7', step: 1 }
      writeGateOutDraft('gate1', draft)
      assert.deepEqual(readGateOutDraft('gate1'), draft)
      clearGateOutDraft('gate1')
      assert.equal(readGateOutDraft('gate1'), null)
    })

    test('storage bị chặn: không ném', () => {
      assert.equal(readGateOutDraft('gate1'), null)
      writeGateOutDraft('gate1', EMPTY_GATE_OUT_DRAFT)
      clearGateOutDraft('gate1')
    })
  })
})
