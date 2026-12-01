import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { IncidentOut, OrderKind, OrderStatus } from '../../src/client/types.gen.ts'
import {
  canReportIncident,
  INCIDENT_KINDS,
  incidentAnnouncement,
  incidentBody,
  incidentErrorView,
  incidentKinds,
  incidentOutcome,
  noteRequired,
  reportButton,
  SUBMIT_NOTE_KEYS,
  submitButton,
} from '../../src/features/cabin/cabin-incident.ts'

// Story 4.7 phần B: R1 · Cabin RTG, bước "Báo sự cố": nút "Báo sự cố" hiện hay không và khi nào khóa, nút
// "Gửi báo sự cố" và dòng lý do, thân POST, ánh xạ lỗi, câu thông báo, kết quả ở dạng "Tạm dừng".

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  cabin: {
    connection: { blocked: string }
    incident: Record<string, unknown> & { kind: Record<string, string>; needKind: string; needNote: string; announce: string }
  }
}

const STATUSES: OrderStatus[] = ['PLANNING', 'PENDING_APPROVAL', 'RELEASED', 'IN_PROGRESS', 'SUSPENDED', 'DONE', 'CANCELLED']

function result(code = 'L-0931'): IncidentOut {
  return {
    order: {
      id: 931,
      code,
      kind: 'TRANSFER',
      container: { id: 5931, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: 'RTG-07',
      status: 'SUSPENDED',
      target: { code: 'F6-12-3-1', block_code: 'F6', bay: 12, row: 3, tier: 1 },
      target_source: 'MANUAL',
      version: 5,
      target_change: null,
    },
  }
}

function apiError(code: string, status: number | null, message = 'Câu của máy chủ.', fields: Record<string, string[]> = {}) {
  return { code, status, message, fields }
}

describe('nút "Báo sự cố" hiện hay không', () => {
  test('chỉ lệnh Đã phát hành hoặc Đang làm; Tạm dừng và trạng thái khác thì không có nút', () => {
    for (const status of STATUSES) {
      const expected = status === 'RELEASED' || status === 'IN_PROGRESS'
      assert.equal(canReportIncident({ status }), expected, status)
      assert.equal(reportButton({ status }, { offline: false, busy: false }) !== null, expected, status)
    }
    assert.equal(canReportIncident(null), false)
    assert.equal(reportButton(null, { offline: false, busy: false }), null)
  })

  test('bấm được; mất kết nối thì `offline` (trước cả khi đang gửi); đang gửi thao tác khác thì `busy`', () => {
    assert.deepEqual(reportButton({ status: 'RELEASED' }, { offline: false, busy: false }), { blocked: null })
    assert.deepEqual(reportButton({ status: 'IN_PROGRESS' }, { offline: true, busy: false }), { blocked: 'offline' })
    assert.deepEqual(reportButton({ status: 'IN_PROGRESS' }, { offline: false, busy: true }), { blocked: 'busy' })
    assert.deepEqual(reportButton({ status: 'RELEASED' }, { offline: true, busy: true }), { blocked: 'offline' })
  })
})

describe('nút "Gửi báo sự cố" và dòng lý do', () => {
  const idle = { sending: false, offline: false }

  test('chưa chọn loại: "Chọn loại sự cố."', () => {
    assert.deepEqual(submitButton({ kind: '', note: '' }, idle), {
      labelKey: 'cabin.incident.submit',
      pending: false,
      notes: ['kind'],
    })
    // Ghi chú có rồi mà chưa chọn loại: vẫn chỉ thiếu loại.
    assert.deepEqual(submitButton({ kind: '', note: 'Có ghi chú' }, idle).notes, ['kind'])
  })

  test('"Khác" thiếu ghi chú (rỗng hoặc chỉ khoảng trắng): "Cần ghi chú cho sự cố Khác."; có ghi chú thì gửi được', () => {
    assert.deepEqual(submitButton({ kind: 'OTHER', note: '' }, idle).notes, ['note'])
    assert.deepEqual(submitButton({ kind: 'OTHER', note: '   ' }, idle).notes, ['note'])
    assert.deepEqual(submitButton({ kind: 'OTHER', note: 'Cẩu bị kẹt' }, idle).notes, [])
  })

  test('hai loại còn lại: ghi chú tùy chọn', () => {
    for (const kind of ['SLOT_TAKEN', 'WRONG_POSITION'] as const) {
      assert.deepEqual(submitButton({ kind, note: '' }, idle).notes, [], kind)
      assert.equal(noteRequired(kind), false, kind)
    }
    assert.equal(noteRequired('OTHER'), true)
    assert.equal(noteRequired(''), false)
  })

  test('mất kết nối: dòng "Mất kết nối, chưa gửi được.", sau dòng thiếu lựa chọn nếu có', () => {
    const offline = { sending: false, offline: true }
    assert.deepEqual(submitButton({ kind: 'SLOT_TAKEN', note: '' }, offline).notes, ['offline'])
    assert.deepEqual(submitButton({ kind: '', note: '' }, offline).notes, ['kind', 'offline'])
    assert.deepEqual(submitButton({ kind: 'OTHER', note: '' }, offline).notes, ['note', 'offline'])
  })

  test('đang gửi: "Đang gửi…", pending, không dòng lý do (kể cả khi vừa mất kết nối)', () => {
    const expected = { labelKey: 'cabin.incident.submitting', pending: true, notes: [] }
    assert.deepEqual(submitButton({ kind: 'SLOT_TAKEN', note: '' }, { sending: true, offline: false }), expected)
    assert.deepEqual(submitButton({ kind: 'SLOT_TAKEN', note: '' }, { sending: true, offline: true }), expected)
  })

  test('khóa dịch của dòng lý do có trong common.json, đúng chữ của spec', () => {
    assert.equal(common.cabin.incident.needKind, 'Chọn loại sự cố.')
    assert.equal(common.cabin.incident.needNote, 'Cần ghi chú cho sự cố Khác.')
    assert.equal(SUBMIT_NOTE_KEYS.offline, 'cabin.connection.blocked')
    assert.equal(common.cabin.connection.blocked, 'Mất kết nối, chưa gửi được.')
  })
})

describe('loại sự cố và thân POST', () => {
  test('"Ô đích đã có container" chỉ cho lệnh có ô đích trong bãi (không có với LOAD, YARD_OUT)', () => {
    const withTarget: OrderKind[] = ['TRANSFER', 'DISCHARGE', 'YARD_IN', 'RESHUFFLE']
    for (const kind of withTarget) assert.deepEqual(incidentKinds(kind), ['SLOT_TAKEN', 'WRONG_POSITION', 'OTHER'], kind)
    for (const kind of ['LOAD', 'YARD_OUT'] as const) assert.deepEqual(incidentKinds(kind), ['WRONG_POSITION', 'OTHER'], kind)
  })

  test('ba loại theo thứ tự, mỗi loại có nhãn', () => {
    assert.deepEqual(INCIDENT_KINDS, ['SLOT_TAKEN', 'WRONG_POSITION', 'OTHER'])
    assert.deepEqual(common.cabin.incident.kind, {
      SLOT_TAKEN: 'Ô đích đã có container',
      WRONG_POSITION: 'Container không đúng vị trí',
      OTHER: 'Khác',
    })
  })

  test('thân {kind, note, target_version, rtg_id}; ghi chú bỏ khoảng trắng đầu/cuối, rỗng thì null', () => {
    const guard = { target_version: 4, rtg_id: 990507 }
    assert.deepEqual(incidentBody({ kind: 'SLOT_TAKEN', note: '' }, guard), {
      kind: 'SLOT_TAKEN',
      note: null,
      target_version: 4,
      rtg_id: 990507,
    })
    assert.deepEqual(incidentBody({ kind: 'OTHER', note: '  Cẩu bị kẹt  ' }, guard), {
      kind: 'OTHER',
      note: 'Cẩu bị kẹt',
      target_version: 4,
      rtg_id: 990507,
    })
    assert.equal(incidentBody({ kind: 'WRONG_POSITION', note: '   ' }, guard).note, null)
  })
})

describe('kết quả và câu thông báo', () => {
  test('câu "Đã báo sự cố L-…. Lệnh tạm dừng, chờ Điều độ chọn ô mới."', () => {
    assert.deepEqual(incidentAnnouncement(result('L-0931')), { key: 'cabin.incident.announce', values: { code: 'L-0931' } })
    assert.equal(
      common.cabin.incident.announce.replace('{{code}}', 'L-0931'),
      'Đã báo sự cố L-0931. Lệnh tạm dừng, chờ Điều độ chọn ô mới.',
    )
    assert.equal(common.cabin.incident.paused, 'Tạm dừng · chờ Điều độ chọn ô mới')
  })

  test('kết quả ở dạng kết quả "Tạm dừng" của cabin, không lý do (chờ `issue` của máy chủ)', () => {
    const value = result()
    assert.deepEqual(incidentOutcome(value), { order: value.order, outcome: 'SUSPENDED', reason: null })
  })
})

describe('ánh xạ lỗi', () => {
  test('401: null (luồng phiên lo)', () => {
    assert.equal(incidentErrorView(apiError('SESSION_EXPIRED', 401), false), null)
  })

  test('422 tại `note`: câu máy chủ dưới ô ghi chú', () => {
    const error = apiError('VALIDATION_ERROR', 422, 'Dữ liệu không hợp lệ.', { note: ['Cần ghi chú cho sự cố Khác.'] })
    assert.deepEqual(incidentErrorView(error, false), { field: 'note', message: 'Cần ghi chú cho sự cố Khác.' })
    const many = apiError('VALIDATION_ERROR', 422, 'x', { note: ['Một.', 'Hai.'] })
    assert.deepEqual(incidentErrorView(many, false), { field: 'note', message: 'Một. Hai.' })
  })

  test('INVALID_TRANSITION, 403: chỉ câu máy chủ, đọc lại lệnh', () => {
    for (const error of [apiError('INVALID_TRANSITION', 409), apiError('PERMISSION_DENIED', 403)]) {
      assert.deepEqual(
        incidentErrorView(error, false),
        { field: null, view: { message: 'Câu của máy chủ.', extraKey: null, reload: true, retry: false } },
        error.code,
      )
    }
  })

  test('TARGET_CHANGED: câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh.", đọc lại, không "Thử lại"', () => {
    assert.deepEqual(incidentErrorView(apiError('TARGET_CHANGED', 409), false), {
      field: null,
      view: { message: 'Câu của máy chủ.', extraKey: 'cabin.action.targetChanged', reload: true, retry: false },
    })
  })

  test('422 không thuộc ô ghi chú, 409 khác: chỉ câu máy chủ, không đọc lại', () => {
    for (const error of [
      apiError('ORDER_WAITING', 409),
      apiError('VALIDATION_ERROR', 422, 'Câu của máy chủ.', { kind: ['Sai loại.'] }),
    ]) {
      assert.deepEqual(
        incidentErrorView(error, false),
        { field: null, view: { message: 'Câu của máy chủ.', extraKey: null, reload: false, retry: false } },
        error.code,
      )
    }
  })

  test('lỗi mạng, 5xx (`retryable`): câu lỗi kèm "Thử lại"', () => {
    for (const error of [apiError('NETWORK_ERROR', null, 'Mất mạng.'), apiError('SERVER_ERROR', 503, 'Máy chủ lỗi.')]) {
      const view = incidentErrorView(error, true)
      assert.equal(view?.field, null, error.code)
      assert.equal(view?.field === null && view.view.retry, true, error.code)
      assert.equal(view?.field === null && view.view.reload, false, error.code)
    }
  })
})
