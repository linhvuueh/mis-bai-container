import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { EquipmentOut, SlotSchema } from '../../src/client/types.gen.ts'
import {
  actionFailure,
  actionGone,
  actionApplies,
  actionLock,
  actionToast,
  actionWithdrawn,
  cancelQuestion,
  errorLines,
  oldTargetLine,
  openerId,
  panelId,
  reassignRestarts,
  rtgChoices,
  saveBlock,
  toggleAction,
  type ActionError,
} from '../../src/features/work-orders/queue-actions.ts'

// Story 4.8 phần B: ba nút điều chỉnh lệnh trên D5: nút nào khóa, mở/đóng khối, lựa chọn RTG, câu xác nhận
// "Hủy lệnh", nút lưu, câu toast, dòng "Ô cũ" và cách xử lý từng lỗi.

function slot(code: string): SlotSchema {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

const CONTAINER = { id: 77, number: 'TCXU0759543', number_display: 'TCXU 075954 3' }

function equipment(
  id: number,
  code: string,
  extra: Partial<Pick<EquipmentOut, 'type' | 'status' | 'blocks'>> = {},
): Pick<EquipmentOut, 'id' | 'code' | 'type' | 'status' | 'blocks'> {
  return { id, code, type: 'RTG', status: 'ACTIVE', blocks: [], ...extra }
}

function apiError(status: number | null, code: string, fields: Record<string, string[]> = {}): ActionError {
  return { status, code, message: `Câu của máy chủ (${code}).`, fields }
}

describe('actionApplies', () => {
  test('"Tiếp tục lệnh" chỉ có ở lệnh máy chủ báo tiếp tục được', () => {
    assert.equal(actionApplies('resume', { resumable: true }), true)
    assert.equal(actionApplies('resume', { resumable: false }), false)
  })

  test('ba nút kia luôn có', () => {
    for (const kind of ['retarget', 'reassign', 'cancel'] as const) {
      assert.equal(actionApplies(kind, { resumable: false }), true, kind)
    }
  })
})

describe('actionLock', () => {
  test('máy chủ báo LOCKED: chỉ "Chuyển RTG" khóa', () => {
    assert.equal(actionLock('reassign', { reassign: 'LOCKED' }), 'started')
    for (const kind of ['resume', 'retarget', 'cancel'] as const) {
      assert.equal(actionLock(kind, { reassign: 'LOCKED' }), null, kind)
    }
  })

  test('ALLOWED, RESTART: không nút nào khóa', () => {
    for (const reassign of ['ALLOWED', 'RESTART'] as const) {
      assert.equal(actionLock('reassign', { reassign }), null, reassign)
    }
  })

  test('theo trường của máy chủ, không theo trạng thái lệnh', () => {
    const running = { status: 'IN_PROGRESS', reassign: 'RESTART' } as const
    const released = { status: 'RELEASED', reassign: 'LOCKED' } as const
    assert.equal(actionLock('reassign', running), null)
    assert.equal(actionLock('reassign', released), 'started')
  })
})

describe('reassignRestarts', () => {
  test('chỉ RESTART mới nhắc hỏi lái RTG cũ', () => {
    assert.equal(reassignRestarts({ reassign: 'RESTART' }), true)
    assert.equal(reassignRestarts({ reassign: 'ALLOWED' }), false)
    assert.equal(reassignRestarts({ reassign: 'LOCKED' }), false)
  })
})

describe('openerId, panelId', () => {
  test('mỗi nút một id, mỗi hàng một khối', () => {
    assert.equal(openerId(931, 'reassign'), 'hang-doi-931-reassign')
    assert.notEqual(openerId(931, 'cancel'), openerId(931, 'retarget'))
    assert.equal(panelId(931), 'hang-doi-931-khoi')
  })
})

describe('toggleAction', () => {
  const a = { id: 1, code: 'L-0001' }
  const b = { id: 2, code: 'L-0002' }

  test('chưa mở: mở khối của nút', () => {
    assert.deepEqual(toggleAction(null, a, 'cancel'), { orderId: 1, code: 'L-0001', kind: 'cancel' })
  })

  test('bấm lại nút đang mở: đóng', () => {
    assert.equal(toggleAction({ orderId: 1, code: 'L-0001', kind: 'cancel' }, a, 'cancel'), null)
  })

  test('khối hàng A mở, bấm nút hàng B: khối B thay khối A', () => {
    assert.deepEqual(toggleAction({ orderId: 1, code: 'L-0001', kind: 'cancel' }, b, 'retarget'), {
      orderId: 2,
      code: 'L-0002',
      kind: 'retarget',
    })
  })

  test('cùng hàng, nút khác: đổi khối', () => {
    assert.deepEqual(toggleAction({ orderId: 1, code: 'L-0001', kind: 'cancel' }, a, 'reassign'), {
      orderId: 1,
      code: 'L-0001',
      kind: 'reassign',
    })
  })
})

describe('actionGone', () => {
  const open = { orderId: 2, code: 'L-0002', kind: 'cancel' as const }

  test('lệnh còn trong danh sách: chưa rời', () => {
    assert.equal(actionGone(open, [{ id: 1 }, { id: 2 }]), false)
  })

  test('lệnh không còn: rời hàng đợi', () => {
    assert.equal(actionGone(open, [{ id: 1 }]), true)
  })

  test('không có khối mở: không tính', () => {
    assert.equal(actionGone(null, []), false)
  })
})

describe('actionWithdrawn', () => {
  const open = { orderId: 2, code: 'L-0002', kind: 'resume' as const }

  test('người khác đã cho lệnh chạy tiếp: khối "Tiếp tục lệnh" không còn áp dụng', () => {
    assert.equal(actionWithdrawn(open, [{ id: 2, resumable: false }]), true)
    assert.equal(actionWithdrawn(open, [{ id: 2, resumable: true }]), false)
  })

  test('lệnh đã rời hàng đợi, khối khác hay không có khối: không tính', () => {
    assert.equal(actionWithdrawn(open, [{ id: 1, resumable: false }]), false)
    assert.equal(actionWithdrawn({ ...open, kind: 'cancel' }, [{ id: 2, resumable: false }]), false)
    assert.equal(actionWithdrawn(null, []), false)
  })
})

describe('rtgChoices', () => {
  const list = [
    equipment(3, 'RTG-03', { blocks: ['F5', 'F6'] }),
    equipment(15, 'QC15', { type: 'STS' }),
    equipment(7, 'RTG-07', { blocks: ['F7'] }),
    equipment(8, 'RTG-08', { status: 'MAINTENANCE', blocks: ['F8'] }),
    equipment(9, 'RTG-09'),
  ]

  test('chỉ RTG đang hoạt động, bỏ RTG hiện tại, giữ thứ tự máy chủ; nhãn "RTG-03 · F5, F6"', () => {
    assert.deepEqual(rtgChoices(list, 'RTG-07'), [
      { id: 3, code: 'RTG-03', label: 'RTG-03 · F5, F6' },
      { id: 9, code: 'RTG-09', label: 'RTG-09' },
    ])
  })

  test('lệnh chưa có RTG: mọi RTG đang hoạt động', () => {
    assert.deepEqual(
      rtgChoices(list, null).map((item) => item.code),
      ['RTG-03', 'RTG-07', 'RTG-09'],
    )
  })

  test('không có RTG nào khác đang hoạt động: rỗng', () => {
    assert.deepEqual(rtgChoices([equipment(7, 'RTG-07'), equipment(8, 'RTG-08', { status: 'MAINTENANCE' })], 'RTG-07'), [])
  })
})

describe('cancelQuestion', () => {
  const words = {
    withSource: (code: string, number: string, at: string) => `Hủy lệnh ${code}? Container ${number} giữ nguyên ở ${at}.`,
    withoutSource: (code: string, number: string) => `Hủy lệnh ${code}? Container ${number}.`,
  }

  test('có ô nguồn: nêu mã, container và ô giữ nguyên', () => {
    assert.equal(
      cancelQuestion({ code: 'L-0931', container: CONTAINER, source: slot('F5-31-2-3') }, words),
      'Hủy lệnh L-0931? Container TCXU 075954 3 giữ nguyên ở F5-31-2-3.',
    )
  })

  test('không có ô nguồn: bỏ vế "giữ nguyên ở …"', () => {
    assert.equal(cancelQuestion({ code: 'L-0931', container: CONTAINER, source: null }, words), 'Hủy lệnh L-0931? Container TCXU 075954 3.')
  })
})

describe('saveBlock', () => {
  test('Sửa ô đích: chưa chọn ô thì "target" trước lý do', () => {
    assert.equal(saveBlock('retarget', null, ''), 'target')
    assert.equal(saveBlock('retarget', 'F6-12-3-1', '   '), 'reason')
    assert.equal(saveBlock('retarget', 'F6-12-3-1', 'Ô cũ có container'), null)
  })

  test('Chuyển RTG: chưa chọn RTG thì "rtg"', () => {
    assert.equal(saveBlock('reassign', null, 'Dồn việc'), 'rtg')
    assert.equal(saveBlock('reassign', 9, ''), 'reason')
    assert.equal(saveBlock('reassign', 9, 'Dồn việc'), null)
  })

  test('Hủy lệnh: chỉ cần lý do', () => {
    assert.equal(saveBlock('cancel', null, ''), 'reason')
    assert.equal(saveBlock('resume', null, ' '), 'reason')
    assert.equal(saveBlock('resume', null, 'Đã dọn vật cản'), null)
    assert.equal(saveBlock('cancel', null, 'Chủ hàng đổi kế hoạch'), null)
  })
})

describe('actionToast', () => {
  const words = {
    resume: (code: string, stillSuspended: boolean) => `${code} ${stillSuspended ? 'còn tạm dừng' : 'chạy tiếp'}`,
    retarget: (code: string, at: string) => `Đã đổi ô đích ${code} sang ${at}.`,
    reassign: (code: string, rtg: string) => `Đã chuyển ${code} sang ${rtg}.`,
    cancel: (code: string) => `Đã hủy lệnh ${code}.`,
  }

  test('ô và RTG theo máy chủ trả', () => {
    const order = { code: 'L-0931', target: slot('F6-12-2-1'), rtg_code: 'RTG-09' }
    assert.equal(actionToast('retarget', order, 'F6-12-3-1', words), 'Đã đổi ô đích L-0931 sang F6-12-2-1.')
    assert.equal(actionToast('reassign', order, 'RTG-03', words), 'Đã chuyển L-0931 sang RTG-09.')
    assert.equal(actionToast('cancel', order, '', words), 'Đã hủy lệnh L-0931.')
  })

  test('tiếp tục lệnh: còn lý do khác thì nói lệnh vẫn tạm dừng', () => {
    const order = { code: 'L-0931', target: null, rtg_code: 'RTG-09' }
    assert.equal(actionToast('resume', { ...order, status: 'RELEASED' }, '', words), 'L-0931 chạy tiếp')
    assert.equal(actionToast('resume', { ...order, status: 'SUSPENDED' }, '', words), 'L-0931 còn tạm dừng')
  })

  test('máy chủ không trả ô / RTG: dùng giá trị đã gửi', () => {
    const order = { code: 'L-0931', target: null, rtg_code: null }
    assert.equal(actionToast('retarget', order, 'F6-12-3-1', words), 'Đã đổi ô đích L-0931 sang F6-12-3-1.')
    assert.equal(actionToast('reassign', order, 'RTG-09', words), 'Đã chuyển L-0931 sang RTG-09.')
  })
})

describe('oldTargetLine', () => {
  test('"Ô cũ F5-31-2-3 · Misu"', () => {
    assert.equal(oldTargetLine({ from: 'F5-31-2-3', by: 'Misu' }, 'Ô cũ'), 'Ô cũ F5-31-2-3 · Misu')
  })

  test('không có tên người đổi: chỉ ô cũ', () => {
    assert.equal(oldTargetLine({ from: 'F5-31-2-3', by: '' }, 'Ô cũ'), 'Ô cũ F5-31-2-3')
  })
})

describe('actionFailure', () => {
  test('401: đăng nhập lại', () => {
    assert.equal(actionFailure(apiError(401, 'NOT_AUTHENTICATED')), 'signIn')
  })

  test('mạng, 5xx: thử lại cùng key', () => {
    assert.equal(actionFailure(apiError(null, 'NETWORK_ERROR')), 'retry')
    assert.equal(actionFailure(apiError(503, 'SERVER_ERROR')), 'retry')
  })

  test('REASON_REQUIRED hay 422 tại reason: dưới ô lý do', () => {
    assert.equal(actionFailure(apiError(422, 'REASON_REQUIRED')), 'reason')
    assert.equal(actionFailure(apiError(422, 'VALIDATION_ERROR', { reason: ['Tối đa 500 ký tự.'] })), 'reason')
  })

  test('SLOT_TAKEN, HC_VIOLATION: dòng về ô, đọc lại ô', () => {
    assert.equal(actionFailure(apiError(409, 'SLOT_TAKEN')), 'slot')
    assert.equal(actionFailure(apiError(409, 'HC_VIOLATION')), 'slot')
  })

  test('ORDER_BLOCKED: câu máy chủ, bỏ ô đã chọn', () => {
    assert.equal(actionFailure(apiError(409, 'ORDER_BLOCKED')), 'blocked')
  })

  test('422 tại target: câu máy chủ, bỏ ô đã chọn', () => {
    assert.equal(actionFailure(apiError(422, 'VALIDATION_ERROR', { target: ['Mã ô sai dạng.'] })), 'target')
  })

  test('STALE_VERSION: câu máy chủ kèm "Tải lại"', () => {
    assert.equal(actionFailure(apiError(409, 'STALE_VERSION')), 'stale')
  })

  test('INVALID_TRANSITION, 422 khác, 403, 404: câu của máy chủ', () => {
    assert.equal(actionFailure(apiError(409, 'INVALID_TRANSITION')), 'other')
    assert.equal(actionFailure(apiError(422, 'VALIDATION_ERROR', { rtg_id: ['Không có RTG này.'] })), 'other')
    assert.equal(actionFailure(apiError(403, 'PERMISSION_DENIED')), 'other')
    assert.equal(actionFailure(apiError(404, 'NOT_FOUND')), 'other')
  })
})

describe('errorLines', () => {
  test('câu theo trường rồi câu chung, bỏ trùng', () => {
    assert.deepEqual(
      errorLines({ message: 'Dữ liệu không hợp lệ.', fields: { rtg_id: ['Không có RTG này.', 'Dữ liệu không hợp lệ.'] } }),
      ['Không có RTG này.', 'Dữ liệu không hợp lệ.'],
    )
  })

  test('không có lỗi trường: chỉ câu chung', () => {
    assert.deepEqual(errorLines({ message: 'Lệnh đang làm, không chuyển RTG được.', fields: {} }), [
      'Lệnh đang làm, không chuyển RTG được.',
    ])
  })
})
