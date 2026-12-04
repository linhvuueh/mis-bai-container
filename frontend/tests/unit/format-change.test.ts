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
    personalFields: LabelMap
    yes: string
    no: string
    empty: string
  }
  blocks: { directions: LabelMap; zones: LabelMap }
  gateLane: { directions: LabelMap }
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
