import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { TruckVisitLaneAttemptRefOut, TruckVisitStatus } from '../../src/client/types.gen.ts'
import {
  attemptRows,
  attemptStatusKey,
  canClose,
  canShowMore,
  CLOSE_TRUCK_VISIT,
  dwellFor,
  FILTER_OPTIONS,
  filterStatus,
  hasOpenAttempt,
  isFinished,
  MONITOR_MAX_LIMIT,
  MONITOR_PAGE_SIZE,
  nextLimit,
  personalView,
  photoRows,
  statusChip,
  validateMonitorSearch,
  WAITING_CHIP,
} from '../../src/features/truck-visit-monitor/rules.ts'

// D6 · Lượt xe (story 5.10 phần B): lọc trạng thái từ URL, "Xem thêm", chip trạng thái, thời gian trong
// cảng của một dòng, phần dữ liệu cá nhân (máy chủ đã che; màn không tự che), nhãn ảnh, các lần thử ở làn.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as Record<string, unknown>

/** Đọc một khóa dịch có dấu chấm; thiếu khóa thì test fail. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown> | undefined)?.[part]
  assert.equal(typeof node, 'string', `thiếu khóa dịch ${key}`)
  return node as string
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

const STATUSES: TruckVisitStatus[] = ['APPROVED', 'GATE_IN_PENDING', 'GATED_IN', 'GATED_OUT', 'CLOSED']

const GATED_IN_AT = '2026-12-05T02:38:00Z' // 09:38 giờ Việt Nam
const GATED_OUT_AT = '2026-12-05T03:52:00Z' // 10:52 giờ Việt Nam
const NOW_1052 = Date.parse(GATED_OUT_AT)

describe('validateMonitorSearch, filterStatus', () => {
  test('mỗi bộ lọc ứng với một trạng thái máy chủ; không có là "Tất cả"', () => {
    assert.deepEqual(validateMonitorSearch({ 'trang-thai': 'da-ra-cong' }), { 'trang-thai': 'da-ra-cong' })
    assert.equal(filterStatus('da-ra-cong'), 'GATED_OUT')
    assert.equal(filterStatus('dang-trong-cang'), 'GATED_IN')
    assert.equal(filterStatus('cho-xe'), 'APPROVED')
    assert.equal(filterStatus('dang-xin-o'), 'GATE_IN_PENDING')
    assert.equal(filterStatus('da-dong'), 'CLOSED')
    assert.equal(filterStatus(undefined), undefined)
  })

  test('giá trị lạ trong URL coi như "Tất cả"; khóa luôn được ghi rõ', () => {
    for (const value of ['GATED_OUT', 'CLOSED', 'tat-ca', '', 3, null, ['da-ra-cong'], 'toString', '__proto__']) {
      assert.deepEqual(validateMonitorSearch({ 'trang-thai': value }), { 'trang-thai': undefined }, String(value))
    }
    assert.deepEqual(validateMonitorSearch({}), { 'trang-thai': undefined })
  })

  test('lựa chọn theo thứ tự Tất cả · Đang trong cảng · Đã ra cổng · Chờ xe · Đang xin ô · Đã đóng, chữ có trong file dịch', () => {
    assert.deepEqual(
      FILTER_OPTIONS.map((option) => option.value),
      [undefined, 'dang-trong-cang', 'da-ra-cong', 'cho-xe', 'dang-xin-o', 'da-dong'],
    )
    assert.deepEqual(
      FILTER_OPTIONS.map((option) => text(option.key)),
      ['Tất cả', 'Đang trong cảng', 'Đã ra cổng', 'Chờ xe', 'Đang xin ô', 'Đã đóng'],
    )
  })
})

describe('"Xem thêm"', () => {
  test('mỗi lần thêm 50 dòng, không quá trần 200 của API', () => {
    assert.equal(MONITOR_PAGE_SIZE, 50)
    assert.equal(nextLimit(50), 100)
    assert.equal(nextLimit(150), 200)
    assert.equal(nextLimit(200), MONITOR_MAX_LIMIT)
  })

  test('chỉ hiện khi còn dòng chưa hiện và chưa tới trần', () => {
    assert.equal(canShowMore(50, 50, 120), true)
    assert.equal(canShowMore(50, 40, 40), false)
    assert.equal(canShowMore(200, 200, 450), false)
  })
})

describe('chip trạng thái', () => {
  test('mỗi trạng thái một chip, chữ có trong file dịch', () => {
    assert.deepEqual(
      STATUSES.map((status) => statusChip(status).variant),
      ['pending', 'pending', 'in-progress', 'success', 'cancelled'],
    )
    assert.deepEqual(
      STATUSES.map((status) => text(statusChip(status).key)),
      ['Chờ xe', 'Đang xin ô', 'Đang trong cảng', 'Đã ra cổng', 'Đã đóng'],
    )
  })

  test('"Đang chờ ở làn" là chip cảnh báo; lượt có lần thử OPEN là đang chờ', () => {
    assert.equal(WAITING_CHIP.variant, 'warning')
    assert.equal(text(WAITING_CHIP.key), 'Đang chờ ở làn')
    assert.equal(hasOpenAttempt([{ status: 'RESOLVED' }, { status: 'OPEN' }]), true)
    assert.equal(hasOpenAttempt([{ status: 'RESOLVED' }, { status: 'DISMISSED' }]), false)
    assert.equal(hasOpenAttempt([]), false)
  })
})

describe('đóng lượt xe (retro Epic 5 A5)', () => {
  const dispatcher = [CLOSE_TRUCK_VISIT, 'get_truck_visit_monitor']

  test('chỉ người có quyền close_truck_visit, lượt chưa ra cổng, chưa đóng', () => {
    assert.equal(CLOSE_TRUCK_VISIT, 'close_truck_visit')
    assert.deepEqual(
      STATUSES.map((status) => canClose(dispatcher, status)),
      [true, true, true, false, false],
    )
    assert.equal(canClose(['get_truck_visit_monitor'], 'GATED_IN'), false)
    assert.equal(canClose([], 'APPROVED'), false)
  })

  test('lượt đã ra cổng hay đã đóng là xong (thôi poll); còn lại chưa', () => {
    assert.deepEqual(
      STATUSES.map((status) => isFinished(status)),
      [false, false, false, true, true],
    )
  })

  test('lượt đã đóng không tính thời gian trong cảng', () => {
    assert.equal(dwellFor({ status: 'CLOSED', gated_in_at: GATED_IN_AT, gated_out_at: null }, NOW_1052), null)
  })

  test('chữ của khối đóng lượt có trong file dịch', () => {
    for (const key of ['open', 'placeholder', 'submit', 'submitting', 'keep', 'retry', 'heading', 'closedAt', 'reason']) {
      text(`truckVisitMonitor.close.${key}`)
    }
    assert.match(text('truckVisitMonitor.close.placeholder'), /^Ví dụ:/)
    assert.match(fill(text('truckVisitMonitor.close.question'), { code: 'LX-000123' }), /^Đóng lượt LX-000123\?/)
  })
})

describe('dwellFor', () => {
  test('đang trong cảng: GATED_IN 09:38, giờ máy chủ 10:52 → "1 giờ 14 phút"', () => {
    const dwell = dwellFor({ status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null }, NOW_1052)
    assert.deepEqual(dwell, { key: 'gateOut.dwell.hours', values: { h: 1, m: 14 } })
    assert.ok(dwell)
    assert.equal(fill(text(dwell.key), dwell.values), '1 giờ 14 phút')
  })

  test('xe vừa vào cổng, đồng hồ theo phút còn ở phút trước: "0 phút", không "—"', () => {
    const dwell = dwellFor({ status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null }, Date.parse(GATED_IN_AT) - 40_000)
    assert.deepEqual(dwell, { key: 'gateOut.dwell.minutes', values: { m: 0 } })
  })

  test('đã ra cổng: giờ vào → giờ ra, không phụ thuộc giờ máy chủ', () => {
    const dwell = dwellFor({ status: 'GATED_OUT', gated_in_at: GATED_IN_AT, gated_out_at: GATED_OUT_AT }, NOW_1052 + 86_400_000)
    assert.deepEqual(dwell, { key: 'gateOut.dwell.hours', values: { h: 1, m: 14 } })
  })

  test('chưa vào cổng, thiếu giờ, hay giờ không đọc được: null ("—")', () => {
    assert.equal(dwellFor({ status: 'APPROVED', gated_in_at: null, gated_out_at: null }, NOW_1052), null)
    assert.equal(dwellFor({ status: 'GATE_IN_PENDING', gated_in_at: null, gated_out_at: null }, NOW_1052), null)
    assert.equal(dwellFor({ status: 'GATED_OUT', gated_in_at: null, gated_out_at: GATED_OUT_AT }, NOW_1052), null)
    assert.equal(dwellFor({ status: 'GATED_IN', gated_in_at: 'không-phải-giờ', gated_out_at: null }, NOW_1052), null)
    assert.equal(dwellFor({ status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null }, Number.NaN), null)
  })
})

const PHOTOS = [
  { id: 12, source: 'LIBRARY' as const, captured_at: '2026-12-05T03:40:00Z' },
  { id: 11, source: 'CAMERA' as const, captured_at: '2026-12-05T03:37:00Z' },
]

const FULL = {
  code: 'LX-000457',
  plate_no: '51C-123.45',
  plate_masked: false,
  driver_name: 'Nguyễn Thanh Trúc',
  photos: PHOTOS,
  personal_data_hidden: false,
}

const MASKED = {
  code: 'LX-000457',
  plate_no: '51C-***.45',
  plate_masked: true,
  driver_name: null,
  photos: null,
  personal_data_hidden: true,
}

describe('personalView', () => {
  test('Điều độ/Quản trị: biển số đầy đủ, tài xế, ảnh theo giờ chụp đánh số từ 1', () => {
    const view = personalView(FULL)
    assert.deepEqual(view.plate, { kind: 'value', value: '51C-123.45' })
    assert.equal(view.plateMasked, false)
    assert.deepEqual(view.driver, { kind: 'value', value: 'Nguyễn Thanh Trúc' })
    assert.equal(view.photos.kind, 'value')
    assert.deepEqual(
      view.photos.kind === 'value' ? view.photos.value.map((photo) => photo.id) : [],
      [11, 12],
    )
  })

  test('Quản lý: biển số đúng bản che của máy chủ kèm cờ chú thích; tài xế và ảnh bị ẩn', () => {
    const view = personalView(MASKED)
    assert.deepEqual(view.plate, { kind: 'value', value: '51C-***.45' })
    assert.equal(view.plateMasked, true)
    assert.deepEqual(view.driver, { kind: 'hidden' })
    assert.deepEqual(view.photos, { kind: 'hidden' })
    assert.equal(text('truckVisitMonitor.detail.plateMasked'), 'Đã che theo quyền của bạn')
    assert.equal(text('truckVisitMonitor.detail.hidden'), 'Ẩn với vai trò của bạn')
  })

  test('chưa có dữ liệu cá nhân (chưa nhập, đã dọn): "—", không có chú thích che', () => {
    const view = personalView({ ...FULL, plate_no: null, plate_masked: true, driver_name: null, photos: [] })
    assert.deepEqual(view.plate, { kind: 'none' })
    assert.equal(view.plateMasked, false)
    assert.deepEqual(view.driver, { kind: 'none' })
    assert.deepEqual(view.photos, { kind: 'none' })
    assert.deepEqual(personalView({ ...FULL, plate_no: '', driver_name: '', photos: null }).photos, { kind: 'none' })
  })

  test('Quản lý, lượt chưa có biển số: biển số "—", tài xế và ảnh vẫn là "ẩn"', () => {
    const view = personalView({ ...MASKED, plate_no: null })
    assert.deepEqual(view.plate, { kind: 'none' })
    assert.equal(view.plateMasked, false)
    assert.deepEqual(view.driver, { kind: 'hidden' })
  })
})

describe('photoRows', () => {
  test('nhãn "Ảnh 1 · LX-0457 · 10:37" (giờ Việt Nam) và nguồn, chữ có trong file dịch', () => {
    const rows = photoRows('LX-0457', PHOTOS)
    assert.deepEqual(
      rows.map((row) => fill(text(row.label.key), row.label.values)),
      ['Ảnh 1 · LX-0457 · 10:37', 'Ảnh 2 · LX-0457 · 10:40'],
    )
    assert.deepEqual(
      rows.map((row) => text(row.source.key)),
      ['Camera', 'Thư viện'],
    )
  })

  test('giờ chụp không đọc được: "--:--", thứ tự theo id', () => {
    const rows = photoRows('LX-1', [
      { id: 3, source: 'CAMERA', captured_at: 'x' },
      { id: 2, source: 'CAMERA', captured_at: 'y' },
    ])
    assert.deepEqual(
      rows.map((row) => [row.id, row.label.values.time]),
      [
        [2, '--:--'],
        [3, '--:--'],
      ],
    )
  })
})

function attempt(id: number, createdAt: string, extra: Partial<TruckVisitLaneAttemptRefOut> = {}): TruckVisitLaneAttemptRefOut {
  return {
    id,
    kind: 'SEAL_MISMATCH',
    status: 'RESOLVED',
    lane: 'IN-3',
    lane_label: 'Làn IN 3',
    lane_direction: 'IN',
    created_at: createdAt,
    closed_at: null,
    ...extra,
  }
}

describe('các lần thử ở làn', () => {
  test('mới nhất trước (giờ mở giảm dần, rồi id giảm dần)', () => {
    const rows = attemptRows([
      attempt(1, '2026-12-05T02:30:00Z'),
      attempt(3, '2026-12-05T02:35:00Z'),
      attempt(2, '2026-12-05T02:35:00Z'),
    ])
    assert.deepEqual(
      rows.map((row) => row.id),
      [3, 2, 1],
    )
  })

  test('chữ trạng thái theo chiều làn, có trong file dịch', () => {
    assert.equal(text(attemptStatusKey('OPEN', 'IN')), 'Đang chờ')
    assert.equal(text(attemptStatusKey('RESOLVED', 'IN')), 'Đã gate-in')
    assert.equal(text(attemptStatusKey('RESOLVED', 'OUT')), 'Đã gate-out')
    assert.equal(text(attemptStatusKey('DISMISSED', 'OUT')), 'Đã bỏ')
  })

  test('chữ của các khối và cột trang chi tiết có trong file dịch', () => {
    for (const key of [
      'shell.screens.luot-xe-cong',
      'truckVisitMonitor.empty',
      'truckVisitMonitor.error',
      'truckVisitMonitor.partial',
      'truckVisitMonitor.showMore',
      'truckVisitMonitor.pause',
      'truckVisitMonitor.resume',
      'truckVisitMonitor.detail.notFound',
      'truckVisitMonitor.detail.backToList',
      'truckVisitMonitor.photos.view',
      'truckVisitMonitor.attempts.empty',
    ]) {
      text(key)
    }
    assert.equal(text('truckVisitMonitor.attempts.empty'), 'Chưa có lần thử nào.')
    assert.equal(text('truckVisitMonitor.empty'), 'Chưa có lượt xe nào.')
  })
})
