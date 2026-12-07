import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { HourBucketOut, KpiCode, KpiOut } from '../../src/client/types.gen.ts'
import {
  appHour,
  deltaSign,
  hourlyRows,
  hourlyTotal,
  kpiCards,
  kpiDelta,
  lastPoint,
  statusRows,
} from '../../src/features/dashboard/rules.ts'

// Luật hiển thị thuần của S1 · Dashboard vận hành (story 8.2): chênh lệch hôm nay/hôm qua, ghép thẻ KPI,
// lệnh theo trạng thái, dòng biểu đồ "Nâng hạ theo giờ" theo giờ Việt Nam.

function kpi(code: KpiCode, value: number | null, extra: Partial<KpiOut> = {}): KpiOut {
  return {
    code,
    title: code,
    definition: `Định nghĩa ${code}`,
    value,
    unit: code === 'RESHUFFLE_RATE' || code === 'YARD_FILL' ? '%' : 'phút',
    sample_size: value === null ? 0 : 3,
    breakdown: [],
    ignored_filters: [],
    extra: {},
    ...extra,
  }
}

/** Đầu khung giờ `hour` giờ Việt Nam ngày `day`/12/2026, kèm độ lệch +07:00 như máy chủ trả. */
function bucket(day: number, hour: number, count: number): HourBucketOut {
  return { start: `2026-12-${String(day).padStart(2, '0')}T${String(hour).padStart(2, '0')}:00:00+07:00`, count }
}

describe('kpiDelta', () => {
  test('tăng, giảm, bằng; tính theo phần mười nên không có sai số dấu phẩy động', () => {
    assert.deepEqual(kpiDelta('TRUCK_TURNAROUND', 1.3, 1.1), { direction: 'up', amount: 0.2, points: false })
    assert.deepEqual(kpiDelta('TRUCK_TURNAROUND', 10, 13.5), { direction: 'down', amount: 3.5, points: false })
    assert.deepEqual(kpiDelta('DWELL_TIME', 4, 4), { direction: 'same', amount: 0, points: false })
  })

  test('KPI tỷ lệ tính bằng điểm phần trăm', () => {
    assert.deepEqual(kpiDelta('RESHUFFLE_RATE', 22.2, 21), { direction: 'up', amount: 1.2, points: true })
    assert.equal(kpiDelta('YARD_FILL', 40, 41)?.points, true)
  })

  test('một bên chưa có mẫu thì không có chênh lệch', () => {
    assert.equal(kpiDelta('RESHUFFLE_RATE', null, 20), null)
    assert.equal(kpiDelta('RESHUFFLE_RATE', 20, null), null)
  })

  test('dấu: + khi tăng, dấu trừ U+2212 khi giảm, rỗng khi bằng', () => {
    assert.equal(deltaSign('up'), '+')
    assert.equal(deltaSign('down'), '−')
    assert.equal(deltaSign('same'), '')
  })
})

describe('kpiCards', () => {
  test('mỗi KPI hôm nay một thẻ theo thứ tự máy chủ, ghép KPI cùng mã của hôm qua; bỏ KPI ảnh chụp', () => {
    const cards = kpiCards(
      [kpi('RESHUFFLE_RATE', 22.2), kpi('TRUCK_TURNAROUND', null), kpi('ORDERS_BY_STATUS', 12)],
      [kpi('ORDERS_BY_STATUS', 9), kpi('TRUCK_TURNAROUND', 40), kpi('RESHUFFLE_RATE', 21)],
    )

    assert.deepEqual(
      cards.map((card) => card.today.code),
      ['RESHUFFLE_RATE', 'TRUCK_TURNAROUND'],
    )
    assert.equal(cards[0].yesterday?.value, 21)
    assert.deepEqual(cards[0].delta, { direction: 'up', amount: 1.2, points: true })
    // Hôm nay chưa có mẫu: vẫn có hôm qua, không có chênh lệch.
    assert.equal(cards[1].yesterday?.value, 40)
    assert.equal(cards[1].delta, null)
  })

  test('hôm qua thiếu KPI cùng mã: yesterday null, không có chênh lệch', () => {
    const [card] = kpiCards([kpi('DWELL_TIME', 4)], [])
    assert.equal(card.yesterday, null)
    assert.equal(card.delta, null)
  })
})

describe('statusRows', () => {
  test('đủ 7 trạng thái theo vòng đời, thiếu là 0; không có KPI thì rỗng', () => {
    const orders = kpi('ORDERS_BY_STATUS', 5, {
      breakdown: [
        { dimension: 'STATUS', key: 'IN_PROGRESS', label: 'Đang làm', value: 2, numerator: 2, denominator: 5 },
        { dimension: 'STATUS', key: 'DONE', label: 'Hoàn thành', value: 3, numerator: 3, denominator: 5 },
      ],
    })

    const rows = statusRows([kpi('RESHUFFLE_RATE', 1), orders])

    assert.deepEqual(
      rows.map((row) => row.status),
      ['PLANNING', 'PENDING_APPROVAL', 'RELEASED', 'IN_PROGRESS', 'SUSPENDED', 'DONE', 'CANCELLED'],
    )
    assert.deepEqual(
      rows.map((row) => row.count),
      [0, 0, 0, 2, 0, 3, 0],
    )
    assert.deepEqual(statusRows([kpi('RESHUFFLE_RATE', 1)]), [])
  })
})

describe('hourlyRows', () => {
  test('giờ đọc từ chính chuỗi ISO theo độ lệch của nó, không giả định +07:00', () => {
    assert.equal(appHour('2026-12-07T00:00:00+07:00'), 0)
    assert.equal(appHour('2026-12-07T08:00:00+07:00'), 8)
    assert.equal(appHour('2026-12-07T08:00:00+08:00'), 8)
    assert.equal(appHour('2026-12-06T17:00:00Z'), 17)
    assert.equal(appHour('không phải giờ'), -1)
  })

  test('24 dòng 00:00–23:00; hôm nay dừng ở giờ hiện tại (đang chạy, null sau đó), hôm qua đủ 24 giờ', () => {
    const today = [bucket(7, 0, 1), bucket(7, 1, 0), bucket(7, 2, 4)]
    const yesterday = Array.from({ length: 24 }, (_, hour) => bucket(6, hour, hour === 23 ? 2 : 0))

    const rows = hourlyRows(today, yesterday)

    assert.equal(rows.length, 24)
    assert.deepEqual(rows[0], { hour: 0, label: '00:00', today: 1, todayInProgress: false, yesterday: 0 })
    assert.deepEqual(rows[2], { hour: 2, label: '02:00', today: 4, todayInProgress: true, yesterday: 0 })
    assert.deepEqual(rows[3], { hour: 3, label: '03:00', today: null, todayInProgress: false, yesterday: 0 })
    assert.deepEqual(rows[23], { hour: 23, label: '23:00', today: null, todayInProgress: false, yesterday: 2 })
    assert.equal(lastPoint(rows, 'today')?.hour, 2)
    assert.equal(lastPoint(rows, 'yesterday')?.hour, 23)
    assert.equal(hourlyTotal(rows, 'today'), 5)
    assert.equal(hourlyTotal(rows, 'yesterday'), 2)
  })

  test('không có dữ liệu: mọi ô null, không có điểm cuối', () => {
    const rows = hourlyRows([], [])
    assert.equal(rows.every((row) => row.today === null && row.yesterday === null && !row.todayInProgress), true)
    assert.equal(lastPoint(rows, 'today'), null)
    assert.equal(hourlyTotal(rows, 'today'), 0)
  })
})
