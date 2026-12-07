import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { KpiCode, KpiOut } from '../../src/client/types.gen.ts'
import { BLOCK_CODES } from '../../src/features/blocks/codes.ts'
import {
  chartDimension,
  chartRows,
  exportDoneKey,
  exportFallbackName,
  exportFormats,
  exportNotice,
  exportSettled,
  ignoredFilters,
  kpisEmpty,
  moveText,
  reportEmpty,
  yardStock,
} from '../../src/features/kpi-report/rules.ts'
import {
  hasFilters,
  matchingPreset,
  presetRange,
  resolveRange,
  toReportQuery,
  validateKpiReportSearch,
  withFilters,
  zonePatch,
} from '../../src/features/kpi-report/search.ts'

// Luật thuần của S2 · Báo cáo KPI (story 8.3 phần A): search params (mốc có sẵn, giá trị sai, đổi sang ISO
// `+07:00` nửa mở) và dòng hiển thị (breakdown để vẽ, tồn bãi từ YARD_FILL, "từ → đến", bộ lọc không áp
// dụng, trạng thái không có dữ liệu).

// Thứ Hai 07/12/2026.
const TODAY = '2026-12-07'

function kpi(code: KpiCode, extra: Partial<KpiOut> = {}): KpiOut {
  return {
    code,
    title: code,
    definition: `Định nghĩa ${code}`,
    value: null,
    unit: '%',
    sample_size: 0,
    breakdown: [],
    ignored_filters: [],
    extra: {},
    ...extra,
  }
}

describe('validateKpiReportSearch', () => {
  test('giữ giá trị đúng, bỏ giá trị sai, mọi khóa đều có', () => {
    assert.deepEqual(
      validateKpiReportSearch({ tu: '2026-12-01', den: '2026-12-07', khu: 'H', block: ['H2', 'F1', 'H2'], chuyen: 12, trang: 'abc' }),
      { tu: '2026-12-01', den: '2026-12-07', khu: 'H', block: ['F1', 'H2'], chuyen: 12, trang: 'abc' },
    )
    assert.deepEqual(
      validateKpiReportSearch({ tu: '2026-02-30', den: 'hôm nay', khu: 'X', block: ['Z9', 3], chuyen: '0', trang: '' }),
      { tu: undefined, den: undefined, khu: undefined, block: undefined, chuyen: undefined, trang: undefined },
    )
  })

  test('một mã block dạng chuỗi; id chuyến dạng chuỗi; khoảng ngược bỏ cả hai ngày', () => {
    const search = validateKpiReportSearch({ block: 'F5', chuyen: '42', tu: '2026-12-07', den: '2026-12-01' })
    assert.deepEqual(search.block, ['F5'])
    assert.equal(search.chuyen, 42)
    assert.equal(search.tu, undefined)
    assert.equal(search.den, undefined)
    assert.equal(validateKpiReportSearch({ chuyen: 2 ** 60 }).chuyen, undefined)
  })
})

describe('khoảng ngày và query', () => {
  test('thiếu ngày thì hôm nay; đổi sang ISO +07:00 nửa mở', () => {
    assert.deepEqual(resolveRange({}, TODAY), { tu: TODAY, den: TODAY })
    assert.deepEqual(toReportQuery({}, TODAY), {
      start: '2026-12-07T00:00:00+07:00',
      end: '2026-12-08T00:00:00+07:00',
      block_codes: undefined,
      zone: undefined,
      vessel_visit_id: undefined,
    })
    assert.deepEqual(toReportQuery({ tu: '2026-11-30', den: '2026-12-31', khu: 'F', block: ['F1'], chuyen: 3 }, TODAY), {
      start: '2026-11-30T00:00:00+07:00',
      end: '2027-01-01T00:00:00+07:00',
      block_codes: ['F1'],
      zone: 'F',
      vessel_visit_id: 3,
    })
  })

  test('chỉ có một đầu: đầu kia là hôm nay, khoảng ngược thu về một ngày', () => {
    assert.deepEqual(resolveRange({ tu: '2026-12-01' }, TODAY), { tu: '2026-12-01', den: TODAY })
    assert.deepEqual(resolveRange({ tu: '2026-12-20' }, TODAY), { tu: '2026-12-20', den: '2026-12-20' })
    assert.deepEqual(resolveRange({ den: '2026-12-01' }, TODAY), { tu: '2026-12-01', den: '2026-12-01' })
    // Chỉ có `den` sau hôm nay: hôm nay…`den`, đối xứng với trường hợp chỉ có `tu`.
    assert.deepEqual(resolveRange({ den: '2026-12-20' }, TODAY), { tu: TODAY, den: '2026-12-20' })
  })

  test('mốc có sẵn: hôm nay, hôm qua, tuần này (từ thứ Hai), 7 ngày, 30 ngày', () => {
    assert.deepEqual(presetRange('today', TODAY), { tu: TODAY, den: TODAY })
    assert.deepEqual(presetRange('yesterday', TODAY), { tu: '2026-12-06', den: '2026-12-06' })
    assert.deepEqual(presetRange('thisWeek', TODAY), { tu: TODAY, den: TODAY })
    assert.deepEqual(presetRange('thisWeek', '2026-12-13'), { tu: '2026-12-07', den: '2026-12-13' })
    assert.deepEqual(presetRange('thisWeek', '2026-12-10'), { tu: '2026-12-07', den: '2026-12-10' })
    assert.deepEqual(presetRange('last7', TODAY), { tu: '2026-12-01', den: TODAY })
    assert.deepEqual(presetRange('last30', TODAY), { tu: '2026-11-08', den: TODAY })
    assert.deepEqual(presetRange('yesterday', '2027-01-01'), { tu: '2026-12-31', den: '2026-12-31' })
  })

  test('mốc khớp khoảng đang xem; không khớp là tự chọn', () => {
    assert.equal(matchingPreset({ tu: TODAY, den: TODAY }, TODAY), 'today')
    assert.equal(matchingPreset({ tu: '2026-12-01', den: TODAY }, TODAY), 'last7')
    assert.equal(matchingPreset({ tu: '2026-12-02', den: TODAY }, TODAY), null)
  })

  test('đổi khu bỏ các block của khu kia; không còn block thì bỏ hẳn', () => {
    assert.deepEqual(zonePatch({ block: ['F1', 'H2', 'H5'] }, 'H'), { khu: 'H', block: ['H2', 'H5'] })
    assert.deepEqual(zonePatch({ block: ['F1'] }, 'H'), { khu: 'H', block: undefined })
    assert.deepEqual(zonePatch({ block: ['F1', 'H2'], khu: 'H' }, undefined), { khu: undefined, block: ['F1', 'H2'] })
    assert.deepEqual(zonePatch({}, 'F'), { khu: 'F', block: undefined })
  })

  test('đổi lọc bỏ trang; có lọc khi có ngày, khu, block hay chuyến', () => {
    assert.deepEqual(withFilters({ trang: 'x', khu: 'F' }, { khu: 'H' }), { trang: undefined, khu: 'H' })
    assert.equal(hasFilters({ trang: 'x' }), false)
    assert.equal(hasFilters({ block: [] }), false)
    assert.equal(hasFilters({ block: ['F1'] }), true)
    assert.equal(hasFilters({ tu: TODAY }), true)
  })
})

describe('rules', () => {
  test('mã block theo thứ tự của src/features/blocks/codes.ts (cũng là danh sách của blocks/rules.ts)', () => {
    assert.deepEqual(validateKpiReportSearch({ block: [...BLOCK_CODES].reverse() }).block, BLOCK_CODES)
    assert.equal(BLOCK_CODES.length, 24)
  })

  test('biểu đồ vẽ chiều chi tiết nhất, giữ thứ tự máy chủ; null là cột 0', () => {
    const fill = kpi('YARD_FILL', {
      breakdown: [
        { dimension: 'ZONE', key: 'F', label: 'Khu F', value: 2, numerator: 1, denominator: 50 },
        { dimension: 'BLOCK', key: 'F1', label: 'F1', value: 4, numerator: 1, denominator: 25 },
        { dimension: 'BLOCK', key: 'F2', label: 'F2', value: null, numerator: 0, denominator: 0 },
      ],
    })
    assert.equal(chartDimension(fill), 'BLOCK')
    assert.deepEqual(
      chartRows(fill).map((row) => [row.key, row.value, row.bar]),
      [
        ['F1', 4, 4],
        ['F2', null, 0],
      ],
    )
    assert.deepEqual(chartRows(kpi('TRUCK_TURNAROUND')), [])
    assert.equal(chartDimension(kpi('TRUCK_TURNAROUND')), null)
  })

  test('tồn bãi từ breakdown YARD_FILL', () => {
    const fill = kpi('YARD_FILL', {
      breakdown: [
        { dimension: 'ZONE', key: 'H', label: 'Khu H', value: 1.1, numerator: 20, denominator: 1800 },
        { dimension: 'BLOCK', key: 'H3', label: 'H3', value: 1.1, numerator: 20, denominator: 1800 },
      ],
    })
    assert.deepEqual(yardStock([kpi('RESHUFFLE_RATE'), fill]), {
      blocks: [{ zone: 'H', block: 'H3', occupied: 20, capacity: 1800, percent: 1.1 }],
      zones: [{ zone: 'H', occupied: 20, capacity: 1800, percent: 1.1 }],
    })
    assert.deepEqual(yardStock([]), { blocks: [], zones: [] })
  })

  test('không có dữ liệu: mọi KPI không mẫu và trang đầu nhật ký rỗng', () => {
    const empty = [kpi('RESHUFFLE_RATE'), kpi('DWELL_TIME')]
    assert.equal(kpisEmpty(empty), true)
    assert.equal(reportEmpty(empty, [], true), true)
    assert.equal(reportEmpty(empty, [], false), false)
    assert.equal(reportEmpty([kpi('RESHUFFLE_RATE', { sample_size: 2 })], [], true), false)
  })

  test('"từ → đến" và bộ lọc không áp dụng', () => {
    assert.equal(moveText({ src: 'F1-1-1-1', dst: 'F1-2-1-1' }, '—'), 'F1-1-1-1 → F1-2-1-1')
    assert.equal(moveText({ src: null, dst: 'H1-1-1-1' }, '—'), '— → H1-1-1-1')
    assert.deepEqual(ignoredFilters(['start', 'end', 'zone', 'la']), [
      { key: 'kpiReport.filterNames.period' },
      { key: 'kpiReport.filterNames.zone' },
      { name: 'la' },
    ])
  })
})

describe('xuất Excel/PDF: câu báo cạnh nút', () => {
  const idle = { startError: null, statusError: false, task: undefined, downloadError: false }
  const task = (extra: Partial<NonNullable<Parameters<typeof exportNotice>[0]['task']>> = {}) => ({
    status: 'RUNNING' as const,
    error: null,
    ready: false,
    expired: false,
    ...extra,
  })

  test('việc xong khi DONE hoặc FAILED', () => {
    assert.equal(exportSettled('QUEUED'), false)
    assert.equal(exportSettled('RUNNING'), false)
    assert.equal(exportSettled('DONE'), true)
    assert.equal(exportSettled('FAILED'), true)
  })

  test('chưa bấm, đang chạy, đã tải xong: không có câu báo', () => {
    assert.equal(exportNotice(idle), null)
    assert.equal(exportNotice({ ...idle, task: task() }), null)
    assert.equal(exportNotice({ ...idle, task: task({ status: 'QUEUED' }) }), null)
    assert.equal(exportNotice({ ...idle, task: task({ status: 'DONE', ready: true }) }), null)
  })

  test('lỗi 422 lúc xếp việc: câu bộ lọc sai kèm câu của trường, có "Thử lại"', () => {
    const notice = exportNotice({
      ...idle,
      startError: { code: 'VALIDATION_ERROR', status: 422, message: 'Khoảng tối đa 366 ngày.' },
    })
    assert.deepEqual(notice, { key: 'kpiReport.export.notices.invalid', retry: true, detail: 'Khoảng tối đa 366 ngày.' })
  })

  test('lỗi mạng hoặc 5xx lúc xếp việc: có "Thử lại", không kèm câu trường', () => {
    for (const status of [null, 500]) {
      assert.deepEqual(exportNotice({ ...idle, startError: { code: 'X', status, message: 'm' } }), {
        key: 'kpiReport.export.notices.startFailed',
        retry: true,
        detail: null,
      })
    }
  })

  test('lỗi xếp việc được báo trước trạng thái của việc cũ', () => {
    const notice = exportNotice({
      ...idle,
      startError: { code: 'NETWORK_ERROR', status: null, message: 'm' },
      task: task({ status: 'FAILED', error: { code: 'REPORT_NO_DATA', message: 'x' } }),
    })
    assert.equal(notice?.key, 'kpiReport.export.notices.startFailed')
  })

  test('không đọc được trạng thái: có "Thử lại"', () => {
    assert.deepEqual(exportNotice({ ...idle, statusError: true }), {
      key: 'kpiReport.export.notices.statusFailed',
      retry: true,
      detail: null,
    })
  })

  test('không có dữ liệu: chỉ câu báo, không "Thử lại"', () => {
    const notice = exportNotice({
      ...idle,
      task: task({ status: 'FAILED', error: { code: 'REPORT_NO_DATA', message: 'Không có dữ liệu' } }),
    })
    assert.deepEqual(notice, { key: 'kpiReport.export.notices.noData', retry: false, detail: null })
  })

  test('việc lỗi khác: câu chung kèm câu máy chủ, có "Thử lại"', () => {
    const notice = exportNotice({
      ...idle,
      task: task({ status: 'FAILED', error: { code: 'INTERNAL_ERROR', message: 'Lỗi máy chủ' } }),
    })
    assert.deepEqual(notice, { key: 'kpiReport.export.notices.failed', retry: true, detail: 'Lỗi máy chủ' })
    assert.equal(exportNotice({ ...idle, task: task({ status: 'FAILED' }) })?.detail, null)
  })

  test('file đã dọn: báo hết hạn, có "Thử lại"', () => {
    assert.deepEqual(exportNotice({ ...idle, task: task({ status: 'DONE', expired: true }) }), {
      key: 'kpiReport.export.notices.expired',
      retry: true,
      detail: null,
    })
  })

  test('DONE mà không có file, không phải bị dọn: báo xuất lỗi, có "Thử lại"', () => {
    assert.deepEqual(exportNotice({ ...idle, task: task({ status: 'DONE', ready: false, expired: false }) }), {
      key: 'kpiReport.export.notices.failed',
      retry: true,
      detail: null,
    })
  })

  test('tải file lỗi: có "Thử lại"', () => {
    const notice = exportNotice({ ...idle, task: task({ status: 'DONE', ready: true }), downloadError: true })
    assert.deepEqual(notice, { key: 'kpiReport.export.notices.downloadFailed', retry: true, detail: null })
  })
})

describe('xuất CSV cho AI (story 8.5 phần B)', () => {
  test('nút "CSV cho AI" chỉ có khi có quyền start_ai_history_export', () => {
    assert.deepEqual(exportFormats(['get_reports_kpi', 'start_report_export']), ['XLSX', 'PDF'])
    assert.deepEqual(exportFormats(['start_report_export', 'start_ai_history_export']), ['XLSX', 'PDF', 'AI_CSV'])
  })

  test('tên file dự phòng như máy chủ: tiền tố, gạch dưới, đuôi', () => {
    assert.equal(exportFallbackName({ id: 7, format: 'AI_CSV' }), 'du-lieu-ai_7.csv')
    assert.equal(exportFallbackName({ id: 7, format: 'XLSX' }), 'bao-cao-kpi_7.xlsx')
    assert.equal(exportFallbackName({ id: 7, format: 'PDF' }), 'bao-cao-kpi_7.pdf')
    assert.equal(exportFallbackName({ id: 7, format: null }), 'bao-cao-kpi_7')
  })

  test('việc AI_CSV không có dữ liệu: chỉ câu báo, không "Thử lại"', () => {
    const notice = exportNotice({
      startError: null,
      statusError: false,
      downloadError: false,
      task: {
        format: 'AI_CSV',
        status: 'FAILED',
        error: { code: 'REPORT_NO_DATA', message: 'Không có dữ liệu trong khoảng đã chọn để xuất.' },
        ready: false,
        expired: false,
      },
    })
    assert.deepEqual(notice, { key: 'kpiReport.export.notices.noData', retry: false, detail: null })
  })

  test('câu báo đã tải theo định dạng và cờ cắt', () => {
    assert.equal(exportDoneKey({ format: 'XLSX', truncated: false }), 'kpiReport.export.done')
    assert.equal(exportDoneKey({ format: 'AI_CSV', truncated: false }), 'kpiReport.export.done')
    assert.equal(exportDoneKey({ format: 'PDF', truncated: true }), 'kpiReport.export.doneTruncated')
    assert.equal(exportDoneKey({ format: 'AI_CSV', truncated: true }), 'kpiReport.export.doneTruncatedAi')
  })
})
