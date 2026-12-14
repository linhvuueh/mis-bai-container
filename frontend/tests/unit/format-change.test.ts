import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import { changeLines, labelOf, type ChangeLabels, type LabelMap } from '../../src/features/audit/format-change.ts'

// S3 · Nhật ký (story 5.1 phần B): nhãn của bản ghi làn cổng. Khóa `direction` của làn là "Chiều" với
// giá trị "Làn vào"/"Làn ra"; block giữ "Hướng hàng" (Xuất, Nhập, Rỗng). Nhãn đọc từ file dịch.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  audit: {
    actions: LabelMap
    objectTypes: LabelMap
    fields: LabelMap
    laneFields: LabelMap
    truckVisitFields: LabelMap
    containerFields: LabelMap
    truckVisitStatuses: LabelMap
    laneAttemptKinds: LabelMap
    applyOutcomes: LabelMap
    personalFields: LabelMap
    yes: string
    no: string
    empty: string
  }
  blocks: { directions: LabelMap; zones: LabelMap }
  gateLane: { directions: LabelMap }
  queue: { source: LabelMap }
  yardBlock: { alertKinds: LabelMap }
  gateTransactions: { statuses: LabelMap }
  containers: { stages: LabelMap }
  dashboard: { orders: { status: LabelMap } }
}

// Nhãn dựng như audit-screen.tsx (ngày giờ và số thay bằng hàm đơn giản: không phải điều cần kiểm ở đây).
const LABELS: ChangeLabels = {
  fields: common.audit.fields,
  values: { direction: common.blocks.directions, special_zone: common.blocks.zones },
  personalFields: common.audit.personalFields,
  yes: common.audit.yes,
  no: common.audit.no,
  empty: common.audit.empty,
  byObjectType: {
    Lane: { fields: common.audit.laneFields, values: { direction: common.gateLane.directions } },
    TruckVisit: {
      fields: common.audit.truckVisitFields,
      values: {
        status: common.audit.truckVisitStatuses,
        outcome: common.audit.applyOutcomes,
        source: common.queue.source,
        lane_attempt: common.audit.laneAttemptKinds,
        kind: common.audit.laneAttemptKinds,
        transaction_status: common.gateTransactions.statuses,
        container_stage: common.containers.stages,
        order_status: common.dashboard.orders.status,
      },
    },
    Container: { fields: common.audit.containerFields, values: { kind: common.yardBlock.alertKinds } },
  },
  formatDateTime: (value) => `giờ ${value}`,
  formatInteger: (value) => `số ${value}`,
}

describe('nhật ký làn cổng', () => {
  test('LANE_CREATE của Lane: "Tạo làn cổng · Làn cổng IN-3"', () => {
    assert.equal(labelOf(common.audit.actions, 'LANE_CREATE'), 'Tạo làn cổng')
    assert.equal(labelOf(common.audit.objectTypes, 'Lane'), 'Làn cổng')
  })

  test('Lane: dòng "Chiều: — → Làn vào", mã giữ nguyên', () => {
    const lines = changeLines(null, { code: 'IN-3', direction: 'IN' }, LABELS, 'Lane')
    assert.deepEqual(lines, [
      { key: 'code', label: 'Mã', before: '—', after: 'IN-3' },
      { key: 'direction', label: 'Chiều', before: '—', after: 'Làn vào' },
    ])
  })

  test('Lane: OUT là "Làn ra"', () => {
    const [, direction] = changeLines(null, { code: 'OUT-2', direction: 'OUT' }, LABELS, 'Lane')
    assert.equal(direction.after, 'Làn ra')
  })

  test('Block: direction vẫn là "Hướng hàng" với nhãn hướng hàng', () => {
    const lines = changeLines({ direction: 'EXPORT' }, { direction: 'IMPORT' }, LABELS, 'Block')
    assert.deepEqual(lines, [
      {
        key: 'direction',
        label: 'Hướng hàng',
        before: common.blocks.directions.EXPORT,
        after: common.blocks.directions.IMPORT,
      },
    ])
  })

  test('loại đối tượng không có nhãn riêng dùng nhãn chung; số qua hàm định dạng truyền vào', () => {
    const lines = changeLines({ rows: 6 }, { rows: 1800 }, LABELS, 'constructor')
    assert.deepEqual(lines, [{ key: 'rows', label: 'Số row', before: 'số 6', after: 'số 1800' }])
  })
})

// Story 5.4 phần A: nhật ký gate-in của lượt xe (đối tượng TruckVisit, tác nhân GATE hoặc SYSTEM).
describe('nhật ký gate-in của lượt xe', () => {
  test('GATE_IN_COMPLETE là "Xe vào cổng (MIS phát hành lệnh cổng)", đối tượng "Lượt xe"', () => {
    assert.equal(labelOf(common.audit.actions, 'GATE_IN_COMPLETE'), 'Xe vào cổng (MIS phát hành lệnh cổng)')
    assert.equal(labelOf(common.audit.actions, 'GATE_IN_CONFIRM'), 'Xác nhận gate-in')
    assert.equal(labelOf(common.audit.objectTypes, 'TruckVisit'), 'Lượt xe')
  })

  test('TruckVisit: trạng thái, kết quả, nguồn ô theo nhãn; id qua hàm định dạng', () => {
    const lines = changeLines(
      { status: 'GATE_IN_PENDING' },
      { status: 'GATED_IN', order_id: 7, source: 'FALLBACK', outcome: 'PLACED', slot: 'F5-41-1-1' },
      LABELS,
      'TruckVisit',
    )
    assert.deepEqual(lines, [
      { key: 'status', label: 'Trạng thái lượt', before: 'Chờ ô', after: 'Đã vào cổng' },
      { key: 'order_id', label: 'Id lệnh cổng', before: '—', after: 'số 7' },
      { key: 'source', label: 'Nguồn ô', before: '—', after: 'Dự phòng' },
      { key: 'outcome', label: 'Kết quả', before: '—', after: common.audit.applyOutcomes.PLACED },
      { key: 'slot', label: 'Ô đích', before: '—', after: 'F5-41-1-1' },
    ])
  })

  test('TruckVisit: không còn ô thì "Lần thử ở làn: Không còn ô hợp lệ", làn giữ nguyên', () => {
    const lines = changeLines(null, { lane: 'IN-1', lane_attempt: 'NO_FEASIBLE_SLOT' }, LABELS, 'TruckVisit')
    assert.deepEqual(lines, [
      { key: 'lane', label: 'Làn', before: '—', after: 'IN-1' },
      { key: 'lane_attempt', label: 'Lần thử ở làn', before: '—', after: 'Không còn ô hợp lệ' },
    ])
  })
})

// Story 5.5 phần A: "Cho xe chờ", "Bỏ khỏi danh sách" (TruckVisit) và cảnh báo MIS mở/gỡ (Container).
describe('nhật ký lỗi ở làn cổng', () => {
  test('nhãn của bốn hành động mới', () => {
    assert.equal(labelOf(common.audit.actions, 'LANE_ATTEMPT_OPEN'), 'Cho xe chờ ở làn')
    assert.equal(labelOf(common.audit.actions, 'LANE_ATTEMPT_DISMISS'), 'Bỏ xe khỏi danh sách chờ')
    assert.equal(labelOf(common.audit.actions, 'ALERT_OPEN'), 'Mở cảnh báo')
    assert.equal(labelOf(common.audit.actions, 'ALERT_RESOLVE'), 'Gỡ cảnh báo')
  })

  test('LANE_ATTEMPT_OPEN: "Loại lần thử: Sai seal", id qua hàm định dạng, làn giữ nguyên', () => {
    const lines = changeLines(
      null,
      { lane_attempt_id: 5, kind: 'SEAL_MISMATCH', lane: 'IN-1', alert_id: 9 },
      LABELS,
      'TruckVisit',
    )
    assert.deepEqual(lines, [
      { key: 'lane_attempt_id', label: 'Id lần thử ở làn', before: '—', after: 'số 5' },
      { key: 'kind', label: 'Loại lần thử', before: '—', after: 'Sai seal' },
      { key: 'lane', label: 'Làn', before: '—', after: 'IN-1' },
      { key: 'alert_id', label: 'Id cảnh báo', before: '—', after: 'số 9' },
    ])
  })

  test('ALERT_OPEN của Container: loại cảnh báo theo nhãn, câu giữ nguyên', () => {
    const lines = changeLines(
      null,
      { alert_id: 9, kind: 'CONTAINER_MISMATCH', detail: 'Sai số container ở làn IN 3 (LX-000457)' },
      LABELS,
      'Container',
    )
    assert.deepEqual(lines, [
      { key: 'alert_id', label: 'Id cảnh báo', before: '—', after: 'số 9' },
      { key: 'kind', label: 'Loại', before: '—', after: 'Sai số container' },
      {
        key: 'detail',
        label: 'Nội dung cảnh báo',
        before: '—',
        after: 'Sai số container ở làn IN 3 (LX-000457)',
      },
    ])
  })
})

// Retro Epic 5 A5: Điều độ đóng lượt xe kẹt (TruckVisit), trạng thái trước/sau là mã.
describe('nhật ký đóng lượt xe', () => {
  test('nhãn hành động TRUCK_VISIT_CLOSE', () => {
    assert.equal(labelOf(common.audit.actions, 'TRUCK_VISIT_CLOSE'), 'Đóng lượt xe')
  })

  test('trạng thái lượt, giao dịch, container, lệnh cổng có nhãn và giá trị tiếng Việt', () => {
    const lines = changeLines(
      { status: 'GATED_IN', transaction_status: 'APPROVED', container_stage: 'ON_TRUCK', order_status: 'DONE' },
      { status: 'CLOSED', transaction_status: 'CLOSED', container_stage: 'DEPARTED', order_status: 'DONE' },
      LABELS,
      'TruckVisit',
    )
    assert.deepEqual(
      lines.map(({ label, before, after }) => [label, before, after]),
      [
        ['Trạng thái lượt', 'Đã vào cổng', 'Đã đóng'],
        ['Trạng thái giao dịch', 'Đã duyệt', 'Đã đóng'],
        ['Trạng thái container', common.containers.stages.ON_TRUCK, common.containers.stages.DEPARTED],
        ['Trạng thái lệnh cổng', 'Hoàn thành', 'Hoàn thành'],
      ],
    )
  })

  test('id lần thử ở làn đã bỏ có nhãn', () => {
    assert.equal(labelOf(common.audit.truckVisitFields, 'dismissed_lane_attempt_ids'), 'Id lần thử ở làn đã bỏ')
  })
})

describe('nhật ký hủy chuyến (story 6.6)', () => {
  /** Giờ Việt Nam (UTC+7) dạng "HH:MM:SS DD/MM/YYYY", như cột "Lúc nào" của S3. */
  function vietnamTime(value: string): string {
    const shifted = new Date(Date.parse(value) + 7 * 3_600_000)
    const two = (part: number) => String(part).padStart(2, '0')
    return (
      `${two(shifted.getUTCHours())}:${two(shifted.getUTCMinutes())}:${two(shifted.getUTCSeconds())} ` +
      `${two(shifted.getUTCDate())}/${two(shifted.getUTCMonth() + 1)}/${shifted.getUTCFullYear()}`
    )
  }

  test('VESSEL_VISIT_CANCEL: `cancelled_at` theo giờ Việt Nam, các số theo nhãn', () => {
    const lines = changeLines(
      { cancelled_at: null },
      {
        cancelled_at: '2026-12-05T02:00:00+00:00',
        plan_count: 2,
        cancelled_count: 41,
        voided_count: 12,
        kept_container_count: 1,
      },
      { ...LABELS, formatDateTime: vietnamTime },
      'VesselVisit',
    )
    assert.equal(labelOf(common.audit.actions, 'VESSEL_VISIT_CANCEL'), 'Hủy chuyến')
    assert.deepEqual(lines, [
      { key: 'cancelled_at', label: 'Thời điểm hủy', before: '—', after: '09:00:00 05/12/2026' },
      { key: 'plan_count', label: 'Số kế hoạch', before: '—', after: 'số 2' },
      { key: 'cancelled_count', label: 'Số lệnh đã hủy', before: '—', after: 'số 41' },
      { key: 'voided_count', label: 'Số lượt container đã hủy', before: '—', after: 'số 12' },
      { key: 'kept_container_count', label: 'Số container giữ lượt', before: '—', after: 'số 1' },
    ])
  })
})
