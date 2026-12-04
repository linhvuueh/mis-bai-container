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
  blockBayParams,
  canLeaveCheck,
  canLeavePhotos,
  canSelectStep,
  checkProblems,
  clampStep,
  composeSeal,
  containerMatches,
  FALLBACK_HINT_AFTER_MS,
  GATE_IN_FAST_POLL_MS,
  GATE_IN_FAST_WINDOW_MS,
  GATE_IN_PATH,
  GATE_IN_STEPS,
  gateInFastPoll,
  normalizeSeal,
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
  stepState,
  STEP_KEYS,
  usedFallback,
  visitCodeOf,
  visitDigits,
  visitOutcome,
  VISIT_PROBLEM_KEYS,
  waitingKey,
  type VisitFacts,
} from '../../src/features/gate-in/rules.ts'
import { pollDelay, POLL_INTERVAL_MS } from '../../src/lib/poll-interval.ts'

// Story 5.4 phần B: luật thuần của G2 (mã lượt, lượt hợp lệ, đối chiếu container/seal, bước, ánh xạ
// stage, nhịp hỏi lặp, chữ chờ), G3 (block–bay, dòng RTG, chip nguồn) và nháp form; nhịp nhanh có trần
// của `usePolledQuery` (src/lib/poll-interval.ts). Mỗi dòng của I/O Matrix trong
// spec-5-4b-giao-dien-g2-g3-gate-in.md tách được ra luật thuần có ít nhất một test.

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

  test('lượt lấy hàng: pickup', () => {
    for (const kind of ['IMPORT_PICKUP', 'EMPTY_PICKUP'] as const) {
      assert.deepEqual(visitOutcome(visit({ kind })), { kind: 'problem', problem: 'pickup' }, kind)
    }
  })

  test('đã gate-in hoặc đã ra: gatedIn', () => {
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATED_IN' })), { kind: 'problem', problem: 'gatedIn' })
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATED_OUT' })), { kind: 'problem', problem: 'gatedIn' })
  })

  test('giao dịch chưa duyệt hoặc bị từ chối: notApproved', () => {
    for (const status of ['PENDING', 'REJECTED'] as const) {
      const facts: VisitFacts = { status: 'APPROVED', transaction: { kind: 'EXPORT_DROP', status } }
      assert.deepEqual(visitOutcome(facts), { kind: 'problem', problem: 'notApproved' }, status)
    }
  })

  test('đang chờ ô (GATE_IN_PENDING): vào thẳng trạng thái chờ', () => {
    assert.deepEqual(visitOutcome(visit({ visitStatus: 'GATE_IN_PENDING' })), { kind: 'pending' })
  })

  test('câu của dải cảnh báo đúng chữ của spec', () => {
    const code = 'LX-000457'
    assert.equal(fill(text(VISIT_PROBLEM_KEYS.pickup), { code }), 'LX-000457 là lượt lấy hàng, chưa gate-in ở màn này.')
    assert.equal(fill(text(VISIT_PROBLEM_KEYS.gatedIn), { code }), 'LX-000457 đã gate-in.')
    assert.equal(
      fill(text(VISIT_PROBLEM_KEYS.notApproved), { code }),
      'Giao dịch của LX-000457 chưa được duyệt. Chưa gate-in được.',
    )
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
    const ok = { plate: '51C-123.45', driver: 'Nguyễn Văn An', container: 'TCXU0759543' }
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

  test('"Đang xác nhận…" 5 giây đầu; sau 5 giây hoặc stage FALLBACK: "Đang dùng luật dự phòng…"', () => {
    assert.equal(FALLBACK_HINT_AFTER_MS, 5_000)
    assert.equal(waitingKey(0, 'WAITING_OPTIMIZER'), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(4_999, null), 'gateIn.waiting.confirming')
    assert.equal(waitingKey(5_000, 'WAITING_OPTIMIZER'), 'gateIn.waiting.fallback')
    assert.equal(waitingKey(1_000, 'FALLBACK'), 'gateIn.waiting.fallback')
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
    driver: 'Nguyễn Văn An',
    container: 'TCXU0759543',
    sealPrefix: 'VN',
    sealNumber: '88421',
    sealText: '',
    confirmed: true,
    confirmedAt: 1_000_000,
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
    })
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
