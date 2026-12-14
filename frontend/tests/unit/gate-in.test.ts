import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, describe, test } from 'node:test'

import {
  clearGateInDraft,
  EMPTY_GATE_IN_DRAFT,
  gateInDraftKey,
  isBlankGateInDraft,
  parseGateInDraft,
  readGateInDraft,
  serializeGateInDraft,
  writeGateInDraft,
  type GateInDraft,
} from '../../src/features/gate-in/draft.ts'
import {
  blockBayLabelKey,
  blockBayParams,
  canLeaveCheck,
  canLeavePhotos,
  canSelectStep,
  checkProblems,
  clampStep,
  composeSeal,
  confirmBody,
  containerMatches,
  fallbackHintAfterMs,
  GATE_IN_FAST_POLL_MS,
  GATE_IN_FAST_WINDOW_MS,
  GATE_IN_PATH,
  GATE_IN_STEPS,
  gateInFastPoll,
  isPickupKind,
  normalizeSeal,
  pickupRtgLine,
  placementSourceChip,
  plateInput,
  rtgLine,
  sealMatches,
  sealMode,
  sealNumberInput,
  sealPrefixInput,
  sealTextInput,
  serverCheckErrors,
  stagePhase,
  statusErrorOutcome,
  stepState,
  STEP_KEYS,
  usedFallback,
  visitCodeOf,
  visitDigits,
  visitOutcome,
  waitingKey,
  type VisitFacts,
} from '../../src/features/gate-in/rules.ts'
import {
  attemptKindChip,
  checkMismatch,
  heldBanner,
  lanePhrase,
  LOOKUP_ACTION_KEYS,
  lookupBanner,
  lookupBlocked,
  mismatchBanner,
  mismatchBlocks,
  sameIds,
  sealOverridden,
  sealOverrideToSend,
  stableWaitingOrder,
  visitStatusChip,
  waitingRowView,
  type LookupFacts,
} from '../../src/features/gate-in/lane-errors.ts'
import { pollDelay, POLL_INTERVAL_MS } from '../../src/lib/poll-interval.ts'

// Story 5.4 phần B: luật thuần của G2 (mã lượt, lượt hợp lệ, đối chiếu container/seal, bước, ánh xạ
// stage, nhịp hỏi lặp, chữ chờ), G3 (block–bay, dòng RTG, chip nguồn) và nháp form; nhịp nhanh có trần
// của `usePolledQuery` (src/lib/poll-interval.ts). Mỗi dòng của I/O Matrix trong
// spec-5-4b-giao-dien-g2-g3-gate-in.md tách được ra luật thuần có ít nhất một test.
//
// Story 5.5 phần B (lane-errors.ts): câu, dải và hành động khi tra lượt (UX-DR47), lệch hồ sơ ở bước Đối
// chiếu ("Cho xe chờ", "Gỡ cảnh báo"), chip lần thử và thứ tự ổn định của "Xe đang chờ"; mỗi dòng I/O
// Matrix của spec-5-5b-giao-dien-loi-lan-cong-va-xe-dang-cho.md tách được ra luật thuần.
//
// Story 5.7 phần B: lấy hàng ở G2/G3 (lượt lấy hàng hợp lệ, Đối chiếu chỉ biển số và tài xế, body xác
// nhận theo loại, pha `held`, dải "Bị giữ", dòng lệnh lấy ra của G3, dòng `RESOLVED` của "Xe đang chờ");
// mỗi dòng I/O Matrix của spec-5-7b-giao-dien-gate-in-lay-hang.md tách được ra luật thuần.

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  gateIn: {
    steps: Record<string, string>
    lookup: Record<string, string>
    waiting: Record<string, string>
    result: { source: Record<string, string>; rtg: string; noRtg: string; blockBay: string }
    confirm: { noSlot: string }
    code: { notFound: string }
  }
  shell: { screens: Record<string, string> }
}

/** Đọc một khóa dịch dạng 'gateIn.a.b'. */
function text(key: string): string {
  let node: unknown = common
  for (const part of key.split('.')) node = (node as Record<string, unknown>)[part]
  assert.equal(typeof node, 'string', key)
  return node as string
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

function visit(overrides: Partial<VisitFacts['transaction']> & { visitStatus?: VisitFacts['status'] } = {}): VisitFacts {
  const { visitStatus = 'APPROVED', ...transaction } = overrides
  return { status: visitStatus, transaction: { kind: 'EXPORT_DROP', status: 'APPROVED', ...transaction } }
}

describe('mã lượt', () => {
  test('chỉ chữ số, bỏ tiền tố "LX-" khi dán cả mã, không đệm số 0', () => {
    assert.equal(visitDigits('000457'), '000457')
    assert.equal(visitDigits('457'), '457')
    assert.equal(visitDigits('LX-000457'), '000457')
    assert.equal(visitDigits(' lx-0004 57 '), '000457')
    assert.equal(visitDigits('4a5b7'), '457')
    assert.equal(visitDigits('1234567890123456'), '123456789012')
  })

  test('mã gửi máy chủ: "LX-" + đúng các chữ số đã gõ', () => {
    assert.equal(visitCodeOf('000457'), 'LX-000457')
    assert.equal(visitCodeOf('457'), 'LX-457')
  })

  test('mã lạ: câu dưới ô nêu mã', () => {
    assert.equal(fill(common.gateIn.code.notFound, { code: 'LX-0475' }), 'Không tìm thấy mã lượt LX-0475. Đối chiếu lại với tài xế.')
  })
})

describe('visitOutcome (lượt hợp lệ cho G2)', () => {
  test('hạ hàng xuất và hạ rỗng đã duyệt: hợp lệ', () => {
    assert.deepEqual(visitOutcome(visit()), { kind: 'ok' })
    assert.deepEqual(visitOutcome(visit({ kind: 'EMPTY_DROP' })), { kind: 'ok' })
  })

  test('lượt lấy hàng đã duyệt: hợp lệ (story 5.7 phần B, không còn dải "lượt lấy hàng")', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      assert.deepEqual(visitOutcome(visit({ kind })), { kind: 'ok' }, kind)
      assert.equal(isPickupKind(kind), true, kind)
    }
    assert.equal(isPickupKind('EXPORT_DROP'), false)
    assert.equal(isPickupKind('EMPTY_DROP'), false)
  })

  test('đã gate-in: gatedIn; đã ra: gatedOut', () => {
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATED_IN' })), { kind: 'problem', problem: 'gatedIn' })
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATED_OUT' })), { kind: 'problem', problem: 'gatedOut' })
  })

  test('giao dịch chưa duyệt: notApproved; bị từ chối: rejected', () => {
    const pending: VisitFacts = { status: 'APPROVED', transaction: { kind: 'EXPORT_DROP', status: 'PENDING' } }
    const rejected: VisitFacts = { status: 'APPROVED', transaction: { kind: 'EXPORT_DROP', status: 'REJECTED' } }
    assert.deepEqual(visitOutcome(pending), { kind: 'problem', problem: 'notApproved' })
    assert.deepEqual(visitOutcome(rejected), { kind: 'problem', problem: 'rejected' })
  })

  test('lượt lấy hàng: chưa duyệt, bị từ chối, đã gate-in, đã ra vẫn như hạ hàng', () => {
    const at = (status: VisitFacts['status'], txn: VisitFacts['transaction']['status']): VisitFacts => ({
      status,
      transaction: { kind: 'IMPORT_PICKUP', status: txn },
    })
    assert.deepEqual(visitOutcome(at('APPROVED', 'PENDING')), { kind: 'problem', problem: 'notApproved' })
    assert.deepEqual(visitOutcome(at('APPROVED', 'REJECTED')), { kind: 'problem', problem: 'rejected' })
    assert.deepEqual(visitOutcome(at('GATED_IN', 'APPROVED')), { kind: 'problem', problem: 'gatedIn' })
    assert.deepEqual(visitOutcome(at('GATED_OUT', 'APPROVED')), { kind: 'problem', problem: 'gatedOut' })
  })

  test('lượt Điều độ đã đóng (retro Epic 5 A5): closed, trước mọi lý do khác', () => {
    for (const kind of ['EXPORT_DROP', 'IMPORT_PICKUP'] as const) {
      assert.deepEqual(visitOutcome({ status: 'CLOSED', transaction: { kind, status: 'CLOSED' } }), { kind: 'problem', problem: 'closed' }, kind)
    }
  })

  test('đang chờ ô (GATE_IN_PENDING): vào thẳng trạng thái chờ', () => {
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATE_IN_PENDING' })), { kind: 'pending' })
  })
})

describe('đối chiếu', () => {
  test('seal như máy chủ: bỏ mọi khoảng trắng, viết hoa khi ASCII; null là trống', () => {
    assert.equal(normalizeSeal(' vn 884 21 '), 'VN88421')
    assert.equal(normalizeSeal(null), '')
    assert.equal(normalizeSeal(undefined), '')
    assert.equal(normalizeSeal('đ 12'), 'đ12')
  })

  test('cách nhập seal: tách hai ô khi hồ sơ dạng chữ rồi số hoặc không có seal; dạng khác một ô', () => {
    assert.equal(sealMode('VN 88421'), 'split')
    assert.equal(sealMode('VN88421'), 'split')
    assert.equal(sealMode(null), 'split')
    assert.equal(sealMode(''), 'split')
    assert.equal(sealMode('88421'), 'single')
    assert.equal(sealMode('VN-88421'), 'single')
    assert.equal(sealMode('A1B2'), 'single')
  })

  test('ô tiền tố chỉ chữ (viết hoa), ô số chỉ chữ số, ô một phần viết hoa khi ASCII, biển số viết hoa', () => {
    assert.equal(sealPrefixInput('vn1 '), 'VN')
    assert.equal(sealNumberInput('88 4a21'), '88421')
    assert.equal(sealTextInput('ab-12'), 'AB-12')
    assert.equal(sealTextInput('đb-12'), 'đb-12')
    assert.equal(plateInput('51c-123.45'), '51C-123.45')
  })

  test('seal gửi đi: "<tiền tố> <số>" đã cắt khoảng trắng; một ô thì chữ đã cắt', () => {
    const empty = { sealPrefix: '', sealNumber: '', sealText: '' }
    assert.equal(composeSeal({ ...empty, sealPrefix: 'VN', sealNumber: '88421' }, 'split'), 'VN 88421')
    assert.equal(composeSeal({ ...empty, sealNumber: '88421' }, 'split'), '88421')
    assert.equal(composeSeal({ ...empty, sealPrefix: 'VN' }, 'split'), 'VN')
    assert.equal(composeSeal(empty, 'split'), '')
    assert.equal(composeSeal({ ...empty, sealText: ' AB-12 ' }, 'single'), 'AB-12')
  })

  test('Khớp: container sau chuẩn hóa bằng hồ sơ; ô trống không khớp', () => {
    assert.equal(containerMatches('TCXU0759543', 'TCXU0759543'), true)
    assert.equal(containerMatches('tcxu 075954 3', 'TCXU0759543'), true)
    assert.equal(containerMatches('TCXU0759544', 'TCXU0759543'), false)
    assert.equal(containerMatches('', 'TCXU0759543'), false)
  })

  test('Khớp: seal bỏ khoảng trắng, viết hoa; hồ sơ không có seal thì khớp khi ô trống', () => {
    assert.equal(sealMatches('VN 88421', 'VN88421'), true)
    assert.equal(sealMatches('vn88421', 'VN 88421'), true)
    assert.equal(sealMatches('VN 88422', 'VN 88421'), false)
    assert.equal(sealMatches('', null), true)
    assert.equal(sealMatches('VN 1', null), false)
    assert.equal(sealMatches('', 'VN 88421'), false)
  })

  test('"Tiếp tục" cần biển số, tên tài xế và số container đúng chữ số kiểm tra; seal không bắt buộc', () => {
    const ok = { plate: '51C-123.45', driver: 'Nguyễn Quang Minh', container: 'TCXU0759543' }
    assert.deepEqual(checkProblems(ok), {})
    assert.equal(canLeaveCheck(ok), true)
    assert.deepEqual(checkProblems({ plate: ' ', driver: '', container: '' }), {
      plate_no: 'required',
      driver_name: 'required',
      container_number: 'required',
    })
    assert.deepEqual(checkProblems({ ...ok, container: 'TCXU0759544' }), { container_number: 'containerInvalid' })
    assert.deepEqual(checkProblems({ ...ok, container: 'TCXU07595' }), { container_number: 'containerInvalid' })
    assert.equal(canLeaveCheck({ ...ok, driver: '' }), false)
  })

  test('lỗi `fields` của máy chủ (409 GATE_IN_MISMATCH, 422) gắn vào ô bước Đối chiếu; trường khác bỏ qua', () => {
    assert.deepEqual(
      serverCheckErrors({
        container_number: ['Số container không khớp hồ sơ giao dịch.'],
        seal_no: ['Seal không khớp.', 'Kiểm tra lại.'],
        photo_ids: ['Cần ảnh.'],
      }),
      { container_number: 'Số container không khớp hồ sơ giao dịch.', seal_no: 'Seal không khớp. Kiểm tra lại.' },
    )
    assert.deepEqual(serverCheckErrors({}), {})
  })

  test('bước Ảnh cần ít nhất một ảnh', () => {
    assert.equal(canLeavePhotos([]), false)
    assert.equal(canLeavePhotos([4]), true)
  })
})

describe('bước', () => {
  test('4 bước "Mã lượt · Đối chiếu · Ảnh · Xác nhận"; tên đọc "Bước 2/4: Đối chiếu"', () => {
    assert.deepEqual(
      GATE_IN_STEPS.map((step) => text(STEP_KEYS[step])),
      ['Mã lượt', 'Đối chiếu', 'Ảnh', 'Xác nhận'],
    )
    assert.equal(fill(common.gateIn.steps.position, { n: 2, total: 4, label: 'Đối chiếu' }), 'Bước 2/4: Đối chiếu')
  })

  test('trạng thái: trước bước đang làm là đã xong, sau là chưa làm', () => {
    assert.deepEqual([0, 1, 2, 3].map((index) => stepState(index, 2)), ['done', 'done', 'current', 'todo'])
    assert.deepEqual([0, 1, 2, 3].map((index) => stepState(index, 0)), ['current', 'todo', 'todo', 'todo'])
  })

  test('quay lại bước: chỉ bước đã xong chạm được; đã xác nhận thì khóa cả bốn', () => {
    // Đang ở bước 4 (Xác nhận), chạm "Đối chiếu".
    assert.equal(canSelectStep(1, 3, false), true)
    assert.equal(canSelectStep(0, 3, false), true)
    assert.equal(canSelectStep(3, 3, false), false)
    assert.equal(canSelectStep(2, 1, false), false)
    for (const index of [0, 1, 2, 3]) assert.equal(canSelectStep(index, 3, true), false)
  })

  test('bước đọc từ nháp: số nguyên 0…3, sai thì bước đầu', () => {
    assert.equal(clampStep(2), 2)
    for (const value of [-1, 4, 1.5, '2', null, undefined]) assert.equal(clampStep(value), 0, String(value))
  })
})

describe('chờ kết quả', () => {
  test('nhịp nhanh 1 giây trong 30 giây kể từ lúc xác nhận', () => {
    assert.equal(GATE_IN_FAST_POLL_MS, 1_000)
    assert.equal(GATE_IN_FAST_WINDOW_MS, 30_000)
    assert.deepEqual(gateInFastPoll(1_000_000), { intervalMs: 1_000, untilMs: 1_030_000 })
  })

  test('pollDelay: nhịp nhanh trong hạn, hết hạn về 3 giây; không có nhịp nhanh thì 3 giây', () => {
    const fast = gateInFastPoll(1_000_000)
    assert.equal(pollDelay(1_000_000, fast), 1_000)
    assert.equal(pollDelay(1_029_999, fast), 1_000)
    assert.equal(pollDelay(1_030_000, fast), POLL_INTERVAL_MS)
    assert.equal(pollDelay(1_000_000, null), POLL_INTERVAL_MS)
    assert.equal(pollDelay(1_000_000, undefined), 3_000)
    assert.equal(pollDelay(1_000_000, { intervalMs: 0, untilMs: 2_000_000 }), POLL_INTERVAL_MS)
    assert.equal(pollDelay(1_000_000, { intervalMs: Number.NaN, untilMs: 2_000_000 }), POLL_INTERVAL_MS)
    assert.equal(pollDelay(1_000_000, null, 5_000), 5_000)
  })

  test('ngưỡng gợi ý dự phòng lấy từ job_deadline_single_seconds của meta; chưa có meta hay số hỏng thì null', () => {
    assert.equal(fallbackHintAfterMs(5), 5_000)
    assert.equal(fallbackHintAfterMs(8), 8_000)
    assert.equal(fallbackHintAfterMs(0), 0)
    assert.equal(fallbackHintAfterMs(undefined), null)
    assert.equal(fallbackHintAfterMs(-1), null)
    assert.equal(fallbackHintAfterMs(Number.NaN), null)
  })

  test('"Đang xác nhận…" tới ngưỡng; từ ngưỡng hoặc stage FALLBACK: "Đang dùng luật dự phòng…"', () => {
    assert.equal(waitingKey(0, 'WAITING_OPTIMIZER', 5_000), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(4_999, null, 5_000), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(5_000, 'WAITING_OPTIMIZER', 5_000), 'gateIn.waiting.fallback')
    assert.equal(waitingKey(7_999, 'WAITING_OPTIMIZER', 8_000), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(8_000, 'WAITING_OPTIMIZER', 8_000), 'gateIn.waiting.fallback')
    assert.equal(waitingKey(1_000, 'FALLBACK', 5_000), 'gateIn.waiting.fallback')
    // Chưa có meta: chỉ máy chủ (`stage = FALLBACK`) mới đổi chữ.
    assert.equal(waitingKey(60_000, 'WAITING_OPTIMIZER', null), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(0, 'FALLBACK', null), 'gateIn.waiting.fallback')
    assert.equal(text('gateIn.waiting.confirming'), 'Đang xác nhận…')
    assert.equal(text('gateIn.waiting.fallback'), 'Đang dùng luật dự phòng…')
  })

  test('ánh xạ stage: PLACED → G3, NO_FEASIBLE_SLOT → về bước Xác nhận, còn lại chờ tiếp', () => {
    assert.equal(stagePhase('PLACED'), 'placed')
    assert.equal(stagePhase('NO_FEASIBLE_SLOT'), 'noSlot')
    assert.equal(stagePhase('WAITING_OPTIMIZER'), 'waiting')
    assert.equal(stagePhase('FALLBACK'), 'waiting')
    assert.equal(common.gateIn.confirm.noSlot, 'Không còn ô hợp lệ trong khu xuất. Đã báo Điều độ/Quản trị.')
  })

  test('HELD (xe lấy hàng bị giữ): pha held, pha cuối như placed/noSlot (dừng hỏi lặp)', () => {
    assert.equal(stagePhase('HELD'), 'held')
  })
})

describe('G3', () => {
  test('block–bay "F5 – bay 31"; chưa có ô thì null', () => {
    const params = blockBayParams({ block_code: 'F5', bay: 31 })
    assert.deepEqual(params, { block: 'F5', bay: 31 })
    assert.equal(fill(common.gateIn.result.blockBay, params!), 'F5 – bay 31')
    assert.equal(blockBayParams(null), null)
  })

  test('dòng RTG theo rtg_code; null thì "đã phát hành, chờ gán RTG"', () => {
    const line = rtgLine('RTG-07')
    assert.equal(line.key, 'gateIn.result.rtg')
    assert.deepEqual(line.params, { rtg: 'RTG-07' })
    assert.equal(fill(text(line.key), { rtg: 'RTG-07' }), 'Lệnh hạ bãi đã tới cabin RTG-07')
    const none = rtgLine(null)
    assert.equal(none.key, 'gateIn.result.noRtg')
    assert.equal(none.params, null)
    assert.equal(text(none.key), 'Lệnh hạ bãi đã phát hành, chờ gán RTG')
  })

  test('chip nguồn: MIP → "MIP", FALLBACK → "Dự phòng", MANUAL → "Thủ công", mỗi loại một icon', () => {
    assert.deepEqual(placementSourceChip('MIP'), { labelKey: 'gateIn.result.source.MIP', icon: 'mip' })
    assert.deepEqual(placementSourceChip('FALLBACK'), { labelKey: 'gateIn.result.source.FALLBACK', icon: 'fallback' })
    assert.deepEqual(placementSourceChip('MANUAL'), { labelKey: 'gateIn.result.source.MANUAL', icon: 'pen' })
    assert.equal(placementSourceChip(null), null)
    assert.deepEqual(common.gateIn.result.source, { MIP: 'MIP', FALLBACK: 'Dự phòng', MANUAL: 'Thủ công' })
  })

  test('nguồn Dự phòng: thêm dải "Đã dùng luật dự phòng"', () => {
    assert.equal(usedFallback('FALLBACK'), true)
    assert.equal(usedFallback('MIP'), false)
    assert.equal(usedFallback(null), false)
  })

  test('tiêu đề màn và route', () => {
    assert.equal(GATE_IN_PATH, '/vao-cong')
    assert.equal(common.shell.screens['vao-cong'], 'Vào cổng')
  })
})

describe('nháp form G2', () => {
  const full: GateInDraft = {
    digits: '000457',
    step: 3,
    plate: '51C-123.45',
    driver: 'Nguyễn Quang Minh',
    container: 'TCXU0759543',
    sealPrefix: 'VN',
    sealNumber: '88421',
    sealText: '',
    confirmed: true,
    confirmedAt: 1_000_000,
    sealOverrideReason: 'Seal thay ở cảng xếp hàng',
  }

  test('khóa theo người dùng và route', () => {
    assert.equal(gateInDraftKey('e2e-vao-thang'), 'mis-nhap:e2e-vao-thang:/vao-cong')
  })

  test('ghi rồi đọc lại đúng (tải lại trang khi đang chờ kết quả: còn cờ đã xác nhận)', () => {
    assert.deepEqual(parseGateInDraft(serializeGateInDraft(full)), full)
    assert.deepEqual(Object.keys(JSON.parse(serializeGateInDraft(full))).sort(), [
      'confirmed',
      'confirmedAt',
      'container',
      'digits',
      'driver',
      'plate',
      'sealNumber',
      'sealOverrideReason',
      'sealPrefix',
      'sealText',
      'step',
    ])
  })

  test('nháp hỏng: null; ô sai kiểu lấy trống; bước sai về 0; chưa xác nhận thì không có giờ xác nhận', () => {
    assert.equal(parseGateInDraft(null), null)
    assert.equal(parseGateInDraft('abc'), null)
    assert.equal(parseGateInDraft('[1]'), null)
    assert.equal(parseGateInDraft('"x"'), null)
    assert.deepEqual(parseGateInDraft(JSON.stringify({ digits: 'LX-12', step: 9, plate: 5, confirmed: 'yes', confirmedAt: 3 })), {
      ...EMPTY_GATE_IN_DRAFT,
      digits: '12',
    })
  })

  test('đã xác nhận mà bước < 3 (nháp sửa tay, bản cũ): về bước Xác nhận, giữ cờ và giờ', () => {
    for (const step of [0, 1, 2, 9]) {
      assert.deepEqual(parseGateInDraft(JSON.stringify({ ...full, step })), full, String(step))
    }
    // Chưa xác nhận thì giữ bước đã lưu.
    assert.equal(parseGateInDraft(JSON.stringify({ ...full, step: 1, confirmed: false }))?.step, 1)
  })

  test('chưa có mã lượt: về bước đầu, không thể đã xác nhận (giữ chữ các ô)', () => {
    assert.deepEqual(parseGateInDraft(JSON.stringify({ ...full, digits: '' })), {
      ...full,
      digits: '',
      step: 0,
      confirmed: false,
      confirmedAt: null,
      sealOverrideReason: null,
    })
  })

  test('lý do gỡ cảnh báo sai seal: chuỗi có chữ thì giữ; trống, chỉ khoảng trắng hay sai kiểu thì null', () => {
    assert.equal(parseGateInDraft(JSON.stringify({ ...full, sealOverrideReason: '  ' }))?.sealOverrideReason, null)
    assert.equal(parseGateInDraft(JSON.stringify({ ...full, sealOverrideReason: 5 }))?.sealOverrideReason, null)
    assert.equal(parseGateInDraft(JSON.stringify({ ...full, sealOverrideReason: 'Có biên bản' }))?.sealOverrideReason, 'Có biên bản')
    assert.equal(EMPTY_GATE_IN_DRAFT.sealOverrideReason, null)
  })

  test('nháp trống không đáng giữ', () => {
    assert.equal(isBlankGateInDraft(EMPTY_GATE_IN_DRAFT), true)
    assert.equal(isBlankGateInDraft({ ...EMPTY_GATE_IN_DRAFT, digits: '4' }), false)
    assert.equal(isBlankGateInDraft({ ...EMPTY_GATE_IN_DRAFT, plate: '5' }), false)
  })

  describe('sessionStorage', () => {
    const store = new Map<string, string>()
    const fake = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
      removeItem: (key: string) => void store.delete(key),
    }
    const holder = globalThis as unknown as { sessionStorage?: typeof fake }

    afterEach(() => {
      store.clear()
      delete holder.sessionStorage
    })

    test('ghi, đọc, xóa ("Lượt xe tiếp theo")', () => {
      holder.sessionStorage = fake
      writeGateInDraft('gate', full)
      assert.deepEqual(readGateInDraft('gate'), full)
      clearGateInDraft('gate')
      assert.equal(readGateInDraft('gate'), null)
    })

    test('storage bị chặn: đọc null, ghi và xóa không ném lỗi', () => {
      assert.equal(readGateInDraft('gate'), null)
      writeGateInDraft('gate', full)
      clearGateInDraft('gate')
    })
  })
})

// ---------------------------------------------------------------------------------------------------
// Story 5.5 phần B: lỗi ở làn cổng (lane-errors.ts)
// ---------------------------------------------------------------------------------------------------

/** "HH:MM" giả: lấy giờ phút UTC của chuỗi ISO (màn dùng formatTime theo giờ Việt Nam). */
const hhmm = (iso: string) => iso.slice(11, 16)

function lookupFacts(extra: Partial<LookupFacts> = {}): LookupFacts {
  return { code: 'LX-000457', gated_in_at: null, lane_in: null, transaction: { reject_reason: null }, ...extra }
}

/** Câu của dải tra lượt, đã điền tham số. */
function lookupText(banner: ReturnType<typeof lookupBanner>): string {
  return fill(text(banner.key), banner.params)
}

describe('dải tra lượt (UX-DR47)', () => {
  test('lượt đã đóng: banner-blocked, câu như máy chủ, chỉ "Lượt xe tiếp theo"', () => {
    const banner = lookupBanner('closed', lookupFacts(), hhmm)
    assert.equal(banner.variant, 'blocked')
    assert.equal(
      lookupText(banner),
      'Lượt xe LX-000457 đã được Điều độ đóng, không làm tiếp ở cổng được. Khách hàng cần đăng ký giao dịch mới.',
    )
    assert.deepEqual(banner.actions, ['nextVisit'])
  })

  test('chưa duyệt: banner-warning đúng câu, "Mở Chờ duyệt" và "Lượt xe tiếp theo"', () => {
    const banner = lookupBanner('notApproved', lookupFacts(), hhmm)
    assert.equal(banner.variant, 'warning')
    assert.equal(lookupText(banner), 'Giao dịch của LX-000457 chưa được duyệt. Chưa gate-in được.')
    assert.deepEqual(banner.actions, ['openPending', 'nextVisit'])
  })

  test('bị từ chối: banner-blocked kèm lý do (một dấu chấm cuối); không có lý do thì câu ngắn', () => {
    const banner = lookupBanner('rejected', lookupFacts({ transaction: { reject_reason: 'Booking không khớp chuyến' } }), hhmm)
    assert.equal(banner.variant, 'blocked')
    assert.equal(lookupText(banner), 'Giao dịch của LX-000457 đã bị từ chối: Booking không khớp chuyến.')
    assert.deepEqual(banner.actions, ['nextVisit'])
    const dotted = lookupBanner('rejected', lookupFacts({ transaction: { reject_reason: 'Sai số seal.' } }), hhmm)
    assert.equal(lookupText(dotted), 'Giao dịch của LX-000457 đã bị từ chối: Sai số seal.')
    const none = lookupBanner('rejected', lookupFacts({ transaction: { reject_reason: '  ' } }), hhmm)
    assert.equal(lookupText(none), 'Giao dịch của LX-000457 đã bị từ chối.')
    assert.equal(none.variant, 'blocked')
  })

  test('đã gate-in: giờ và làn vào ("Làn IN 3" → "làn IN 3"), kèm "Xem lượt" và "Lượt xe tiếp theo"', () => {
    const banner = lookupBanner('gatedIn', lookupFacts({ gated_in_at: '2026-12-05T10:38:00Z', lane_in: { label: 'Làn IN 3' } }), hhmm)
    assert.equal(banner.variant, 'warning')
    assert.equal(lookupText(banner), 'LX-000457 đã gate-in lúc 10:38 ở làn IN 3. Xe ra ở làn OUT.')
    assert.deepEqual(banner.actions, ['viewVisit', 'nextVisit'])
  })

  test('đã gate-in mà thiếu giờ hay làn: bỏ phần thiếu', () => {
    const at = '2026-12-05T10:38:00Z'
    assert.equal(lookupText(lookupBanner('gatedIn', lookupFacts({ gated_in_at: at }), hhmm)), 'LX-000457 đã gate-in lúc 10:38. Xe ra ở làn OUT.')
    assert.equal(
      lookupText(lookupBanner('gatedIn', lookupFacts({ lane_in: { label: 'Làn IN 3' } }), hhmm)),
      'LX-000457 đã gate-in ở làn IN 3. Xe ra ở làn OUT.',
    )
    assert.equal(lookupText(lookupBanner('gatedIn', lookupFacts(), hhmm)), 'LX-000457 đã gate-in. Xe ra ở làn OUT.')
  })

  test('đã gate-out: "… đã gate-out." kèm "Xem lượt" (chưa có giờ gate-out)', () => {
    const banner = lookupBanner('gatedOut', lookupFacts({ gated_in_at: '2026-12-05T10:38:00Z' }), hhmm)
    assert.equal(lookupText(banner), 'LX-000457 đã gate-out.')
    assert.deepEqual(banner.actions, ['viewVisit', 'nextVisit'])
  })

  test('không còn câu "lượt lấy hàng" trong file dịch (story 5.7 phần B)', () => {
    assert.equal(common.gateIn.lookup.pickup, undefined)
  })

  test('chữ các hành động và câu chặn nút "Tra mã lượt"', () => {
    assert.deepEqual(
      (['openPending', 'viewVisit', 'nextVisit'] as const).map((action) => text(LOOKUP_ACTION_KEYS[action])),
      ['Mở Chờ duyệt', 'Xem lượt', 'Lượt xe tiếp theo'],
    )
    assert.equal(text('gateIn.lookup.blocked'), 'Sửa mã lượt để tra lại.')
  })

  test('"Tra mã lượt" chờ khi có dải lượt không hợp lệ hay mã không có; lỗi mạng và ô trống thì không', () => {
    assert.equal(lookupBlocked({ problem: true, lookupError: null }), true)
    assert.equal(lookupBlocked({ problem: false, lookupError: 'notFound' }), true)
    assert.equal(lookupBlocked({ problem: false, lookupError: 'error' }), false)
    assert.equal(lookupBlocked({ problem: false, lookupError: 'required' }), false)
    assert.equal(lookupBlocked({ problem: false, lookupError: null }), false)
  })

  test('cụm làn: chỉ viết thường chữ đầu', () => {
    assert.equal(lanePhrase('Làn IN 3'), 'làn IN 3')
    assert.equal(lanePhrase(' Làn OUT 1 '), 'làn OUT 1')
    assert.equal(lanePhrase(''), '')
  })

  test('"Xem lượt": chip trạng thái lượt có chữ trong file dịch', () => {
    assert.equal(visitStatusChip('GATED_IN').variant, 'in-progress')
    assert.equal(visitStatusChip('GATED_OUT').variant, 'released')
    assert.equal(visitStatusChip('CLOSED').variant, 'cancelled')
    assert.deepEqual(
      (['APPROVED', 'GATE_IN_PENDING', 'GATED_IN', 'GATED_OUT', 'CLOSED'] as const).map((status) =>
        text(visitStatusChip(status).labelKey),
      ),
      ['Đã duyệt', 'Chờ ô', 'Đã vào cổng', 'Đã ra cổng', 'Đã đóng'],
    )
  })
})

describe('statusErrorOutcome (lỗi của vòng hỏi lặp lúc chờ kết quả)', () => {
  test('chưa xác nhận: về bước Xác nhận; không còn lượt: về bước Mã lượt', () => {
    assert.equal(statusErrorOutcome({ code: 'GATE_IN_NOT_STARTED', status: 409 }), 'notStarted')
    assert.equal(statusErrorOutcome({ code: 'NOT_FOUND', status: 404 }), 'notFound')
  })

  test('lượt vừa bị Điều độ đóng (409 TRUCK_VISIT_NOT_OPEN): thôi chờ, dải "đã đóng"', () => {
    assert.equal(statusErrorOutcome({ code: 'TRUCK_VISIT_NOT_OPEN', status: 409 }), 'closed')
  })

  test('mạng, 5xx: chờ tiếp', () => {
    assert.equal(statusErrorOutcome({ code: 'NETWORK_ERROR', status: null }), null)
    assert.equal(statusErrorOutcome({ code: 'INTERNAL_ERROR', status: 500 }), null)
  })
})

describe('lệch hồ sơ ở bước Đối chiếu', () => {
  const dossier = { container_number: 'TCXU0759543', container_number_display: 'TCXU 075954 3', seal_no: 'VN 88421' }
  /** Một số container hợp lệ khác hồ sơ. */
  const other = 'MSCU1234566'

  test('sai container (hợp lệ, khác hồ sơ): ưu tiên cả khi seal cũng lệch', () => {
    assert.equal(checkMismatch({ container: other, seal: 'VN 88421' }, dossier), 'container')
    assert.equal(checkMismatch({ container: other, seal: 'XX 1' }, dossier), 'container')
  })

  test('container chưa đủ 11 ký tự hay sai chữ số kiểm tra: không tính lệch container', () => {
    assert.equal(checkMismatch({ container: 'MSCU123', seal: 'VN 88421' }, dossier), null)
    assert.equal(checkMismatch({ container: 'MSCU1234565', seal: 'VN 88421' }, dossier), null)
  })

  test('chỉ seal lệch: seal; khớp cả hai: null; hồ sơ không có seal thì ô trống là khớp', () => {
    assert.equal(checkMismatch({ container: 'TCXU0759543', seal: 'VN 88422' }, dossier), 'seal')
    assert.equal(checkMismatch({ container: 'TCXU0759543', seal: 'vn88421' }, dossier), null)
    assert.equal(checkMismatch({ container: 'TCXU0759543', seal: '' }, { ...dossier, seal_no: null }), null)
    assert.equal(checkMismatch({ container: 'TCXU0759543', seal: 'VN 1' }, { ...dossier, seal_no: null }), 'seal')
  })

  test('dải sai container: câu nêu số hồ sơ, chip "Sai số container", chỉ "Cho xe chờ"', () => {
    const banner = mismatchBanner('container', dossier)
    assert.equal(
      fill(text(banner.key), banner.params),
      'Chưa gate-in được: container trên xe không khớp hồ sơ (hồ sơ ghi TCXU 075954 3).',
    )
    assert.equal(text(banner.chipKey), 'Sai số container')
    assert.deepEqual(banner.actions, ['hold'])
    assert.equal(text(banner.blockedKey), 'Sửa ô hoặc cho xe chờ.')
  })

  test('dải sai seal: "hồ sơ ghi …", chip "Sai seal", "Cho xe chờ" và "Gỡ cảnh báo"; hồ sơ không có seal', () => {
    const banner = mismatchBanner('seal', dossier)
    assert.equal(fill(text(banner.key), banner.params), 'Chưa gate-in được: hồ sơ ghi VN 88421.')
    assert.equal(text(banner.chipKey), 'Sai seal')
    assert.deepEqual(banner.actions, ['hold', 'override'])
    assert.equal(text(banner.blockedKey), 'Sửa ô, cho xe chờ hoặc gỡ cảnh báo.')
    const none = mismatchBanner('seal', { ...dossier, seal_no: null })
    assert.equal(fill(text(none.key), none.params), 'Chưa gate-in được: hồ sơ không ghi seal.')
  })

  test('"Tiếp tục" bị chặn khi lệch, trừ sai seal đã gỡ cảnh báo có lý do', () => {
    assert.equal(mismatchBlocks(null, null), false)
    assert.equal(mismatchBlocks('container', null), true)
    assert.equal(mismatchBlocks('container', 'Có biên bản'), true)
    assert.equal(mismatchBlocks('seal', null), true)
    assert.equal(mismatchBlocks('seal', '   '), true)
    assert.equal(mismatchBlocks('seal', 'Có biên bản'), false)
    assert.equal(sealOverridden('seal', 'Có biên bản'), true)
    assert.equal(sealOverridden('container', 'Có biên bản'), false)
  })

  test('xác nhận gửi `seal_override_reason` (đã cắt) chỉ khi chỉ seal lệch và có lý do', () => {
    assert.equal(sealOverrideToSend('seal', '  Có biên bản  '), 'Có biên bản')
    assert.equal(sealOverrideToSend(null, 'Có biên bản'), null)
    assert.equal(sealOverrideToSend('container', 'Có biên bản'), null)
    assert.equal(sealOverrideToSend('seal', null), null)
  })

  test('chữ của dải đã gỡ, dòng ở bước Xác nhận, dải "Cho xe chờ" xong', () => {
    assert.equal(text('gateIn.mismatch.overridden'), 'Đã gỡ cảnh báo sai seal, lý do sẽ ghi khi xác nhận gate-in.')
    assert.equal(fill(text('gateIn.confirm.sealOverride'), { reason: 'Có biên bản' }), 'Gỡ cảnh báo sai seal: Có biên bản')
    assert.equal(fill(text('gateIn.mismatch.held'), { code: 'LX-000457' }), 'Đã cho LX-000457 chờ. Xe ở danh sách Xe đang chờ.')
  })
})

describe('Xe đang chờ', () => {
  test('chip lý do theo loại lần thử', () => {
    assert.deepEqual(
      (['SEAL_MISMATCH', 'CONTAINER_MISMATCH', 'NO_FEASIBLE_SLOT', 'HELD', 'PICKUP_NOT_DONE'] as const).map((kind) =>
        text(attemptKindChip(kind).labelKey),
      ),
      ['Sai seal', 'Sai số container', 'Không còn ô', 'Bị giữ', 'Lệnh lấy ra chưa xong'],
    )
    assert.equal(attemptKindChip('SEAL_MISMATCH').variant, 'warning')
    assert.equal(attemptKindChip('NO_FEASIBLE_SLOT').variant, 'blocked')
  })

  test('tiêu đề, trống, câu aria-live', () => {
    assert.equal(fill(text('gateIn.waitingList.heading'), { count: 2 }), 'Xe đang chờ (2)')
    assert.equal(text('gateIn.waitingList.empty'), 'Không có xe đang chờ.')
    assert.equal(fill(text('gateIn.waitingList.announce'), { count: 3 }), 'Xe đang chờ: 3 xe.')
  })

  const row = (id: number) => ({ id })
  const idsOf = (rows: { id: number }[]) => rows.map((item) => item.id)

  test('không focus: đúng thứ tự máy chủ', () => {
    assert.deepEqual(idsOf(stableWaitingOrder([1, 2], [row(3), row(2), row(1)], false)), [3, 2, 1])
  })

  test('focus ở dòng 2, poll có dòng mới: thứ tự cũ giữ nguyên, dòng mới ở cuối', () => {
    assert.deepEqual(idsOf(stableWaitingOrder([1, 2], [row(3), row(2), row(1)], true)), [1, 2, 3])
  })

  test('focus trong danh sách, dòng đã đi bị bỏ, dòng còn lại không đổi chỗ', () => {
    assert.deepEqual(idsOf(stableWaitingOrder([1, 2, 3], [row(3), row(1), row(4)], true)), [1, 3, 4])
  })

  test('cùng các id theo cùng thứ tự', () => {
    assert.equal(sameIds([1, 2], [1, 2]), true)
    assert.equal(sameIds([1, 2], [2, 1]), false)
    assert.equal(sameIds([1], [1, 2]), false)
  })
})

// ---------------------------------------------------------------------------------------------------
// Story 5.7 phần B: lấy hàng ở G2/G3
// ---------------------------------------------------------------------------------------------------

describe('lấy hàng: bước Đối chiếu và body xác nhận', () => {
  const entry = { plate: ' 51c-123.45 ', driver: ' Nguyễn Quang Minh ', container: '' }

  test('lấy hàng chỉ cần biển số và tên tài xế (không ô số container)', () => {
    assert.deepEqual(checkProblems(entry, true), {})
    assert.equal(canLeaveCheck(entry, true), true)
    assert.deepEqual(checkProblems({ plate: '', driver: '', container: '' }, true), { plate_no: 'required', driver_name: 'required' })
    assert.equal(canLeaveCheck({ plate: 'X', driver: '', container: '' }, true), false)
    assert.equal(text('gateIn.check.blockedPickup'), 'Nhập biển số và tên tài xế để tiếp tục.')
  })

  test('hạ hàng không đổi: vẫn đòi số container đúng', () => {
    assert.deepEqual(checkProblems(entry), { container_number: 'required' })
    assert.equal(canLeaveCheck(entry), false)
  })

  test('body lấy hàng: không có container_number, seal_no, seal_override_reason', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      const body = confirmBody(kind, { ...entry, container: 'TCXU0759543' }, 'VN 1', [501, 502], 'Có biên bản')
      assert.deepEqual(body, { plate_no: '51c-123.45', driver_name: 'Nguyễn Quang Minh', photo_ids: [501, 502] }, kind)
      assert.equal('container_number' in body, false)
      assert.equal('seal_no' in body, false)
      assert.equal('seal_override_reason' in body, false)
    }
  })

  test('body hạ hàng như trước: số container, seal (trống: null), lý do gỡ cảnh báo', () => {
    assert.deepEqual(confirmBody('EXPORT_DROP', { ...entry, container: 'TCXU0759543' }, 'VN 88421', [501], null), {
      container_number: 'TCXU0759543',
      seal_no: 'VN 88421',
      plate_no: '51c-123.45',
      driver_name: 'Nguyễn Quang Minh',
      photo_ids: [501],
      seal_override_reason: null,
    })
    const noSeal = confirmBody('EMPTY_DROP', { ...entry, container: 'TCXU0759543' }, '', [501], 'Có biên bản')
    assert.equal(noSeal.seal_no, null)
    assert.equal(noSeal.seal_override_reason, 'Có biên bản')
  })
})

describe('lấy hàng: dải "Bị giữ" (UX-DR47)', () => {
  test('banner-blocked đúng câu, "Cho xe chờ" và "Mở container" tới G5 với số container', () => {
    const banner = heldBanner('TCXU0759543')
    assert.equal(banner.variant, 'blocked')
    assert.equal(text(banner.key), 'Bị giữ · Chưa đủ điều kiện qua khu vực giám sát. Chưa tạo lệnh lấy ra.')
    assert.deepEqual(banner.actions, ['waitAtLane', 'openContainer'])
    assert.deepEqual(
      banner.actions.map((action) => text(banner.actionKeys[action])),
      ['Cho xe chờ', 'Mở container'],
    )
    assert.deepEqual(banner.containerParams, { number: 'TCXU0759543' })
    assert.equal(text(banner.blockedKey), 'Xe đang bị giữ. Cho xe chờ hoặc mở container để xem điều kiện giao.')
  })

  test('"Cho xe chờ" báo bằng câu đã có của 5.5B', () => {
    assert.equal(fill(text('gateIn.mismatch.held'), { code: 'LX-000457' }), 'Đã cho LX-000457 chờ. Xe ở danh sách Xe đang chờ.')
  })
})

describe('lấy hàng: G3', () => {
  test('có RTG: "Lệnh lấy ra đã tới cabin RTG-02"', () => {
    const line = pickupRtgLine('RTG-02', 'L-1302')
    assert.deepEqual(line, { key: 'gateIn.result.pickupRtg', params: { rtg: 'RTG-02' } })
    assert.equal(fill(text(line.key), line.params), 'Lệnh lấy ra đã tới cabin RTG-02')
  })

  test('bị đè (chưa có RTG): "Lệnh lấy ra L-1302 đã tạo, chờ đảo chuyển/gán RTG"', () => {
    const line = pickupRtgLine(null, 'L-1302')
    assert.deepEqual(line, { key: 'gateIn.result.pickupNoRtg', params: { order: 'L-1302' } })
    assert.equal(fill(text(line.key), line.params), 'Lệnh lấy ra L-1302 đã tạo, chờ đảo chuyển/gán RTG')
    const bare = pickupRtgLine(null, null)
    assert.equal(bare.params, null)
    assert.equal(text(bare.key), 'Lệnh lấy ra đã tạo, chờ đảo chuyển/gán RTG')
  })

  test('nhãn block–bay: lấy hàng "Lấy hàng tại", hạ hàng "Báo tài xế chạy tới"; F7 – bay 10', () => {
    assert.equal(text(blockBayLabelKey('IMPORT_PICKUP')), 'Lấy hàng tại')
    assert.equal(text(blockBayLabelKey('EMPTY_PICKUP')), 'Lấy hàng tại')
    assert.equal(text(blockBayLabelKey('EXPORT_DROP')), 'Báo tài xế chạy tới')
    assert.equal(fill(common.gateIn.result.blockBay, blockBayParams({ block_code: 'F7', bay: 10 })!), 'F7 – bay 10')
  })

  test('lấy hàng không có chip nguồn (source null)', () => {
    assert.equal(placementSourceChip(null), null)
    assert.equal(usedFallback(null), false)
  })
})

describe('lấy hàng: dòng RESOLVED của "Xe đang chờ" (UX-DR50)', () => {
  test('RESOLVED có lệnh: chip success "Đã gate-in", "Lệnh lấy ra L-1302", không nút bỏ', () => {
    const view = waitingRowView({ kind: 'HELD', status: 'RESOLVED', order_code: 'L-1302' })
    assert.deepEqual(view.chip, { variant: 'success', labelKey: 'gateIn.waitingList.resolved' })
    assert.equal(text(view.chip.labelKey), 'Đã gate-in')
    assert.ok(view.orderLine)
    assert.equal(fill(text(view.orderLine.key), view.orderLine.params), 'Lệnh lấy ra L-1302')
    assert.equal(view.dismissible, false)
    assert.equal(view.openable, false)
  })

  test('RESOLVED không có lệnh: không dòng phụ, vẫn không nút bỏ', () => {
    const view = waitingRowView({ kind: 'HELD', status: 'RESOLVED', order_code: null })
    assert.equal(view.orderLine, null)
    assert.equal(view.dismissible, false)
    assert.equal(view.openable, false)
  })

  test('OPEN HELD giữ chip blocked "Bị giữ", có nút bỏ; loại khác như cũ', () => {
    const held = waitingRowView({ kind: 'HELD', status: 'OPEN', order_code: null })
    assert.deepEqual(held.chip, attemptKindChip('HELD'))
    assert.equal(held.chip.variant, 'blocked')
    assert.equal(text(held.chip.labelKey), 'Bị giữ')
    assert.equal(held.orderLine, null)
    assert.equal(held.dismissible, true)
    assert.equal(held.openable, true)
    assert.deepEqual(waitingRowView({ kind: 'SEAL_MISMATCH', status: 'OPEN', order_code: null }).chip, attemptKindChip('SEAL_MISMATCH'))
  })
})
