import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import type { ApiKeyOut } from '../../src/client/types.gen.ts'
import {
  API_KEY_SCOPES,
  canIssue,
  isFinalRevokeError,
  issueAttempt,
  issueButtonState,
  issueCall,
  issueErrorScope,
  issueOutcome,
  issueSlots,
  lastUsedOf,
  recoverLostIssue,
  revokeCall,
  revokeParams,
  STATUS_CHIPS,
  SYSTEM_LABEL_KEYS,
} from '../../src/features/api-keys/rules.ts'
import { canView, groupScreensFor } from '../../src/features/shell/screens.ts'
import { copyText } from '../../src/lib/copy-text.ts'

// D12 · API key (story 7.1 phần B): nhãn hệ thống, chip, "Chưa dùng", nút cấp khóa khi đã có key, kết quả
// cấp (banner có key / cảnh báo khi phát lại), sao chép, câu và lời gọi thu hồi, nhãn nhật ký.

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  shell: { screens: LabelMap }
  audit: { actions: LabelMap; objectTypes: LabelMap; fields: LabelMap }
  apiKeys: {
    systems: LabelMap
    status: LabelMap
    neverUsed: string
    issueBlocked: string
    issueSaveFirst: string
    revokeFailed: string
    issued: { notice: string; copy: string; copied: string }
    replayed: { message: string }
    revokeDialog: { question: string }
  }
}

/** Tra khóa i18n dạng `a.b.c` trong file dịch. */
function t(key: string): string {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], common)
  assert.equal(typeof value, 'string', `thiếu khóa dịch ${key}`)
  return value as string
}

function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => values[name] ?? '')
}

function apiKey(patch: Partial<ApiKeyOut> & Pick<ApiKeyOut, 'id' | 'scope'>): ApiKeyOut {
  return {
    prefix: 'mis_AbCdEfGh',
    created_at: '2026-12-06T02:00:00Z',
    created_by: { id: 1, username: 'e2e-dieu-do' },
    last_used_at: null,
    revoked_at: null,
    status: 'ACTIVE',
    ...patch,
  }
}

describe('bảng key', () => {
  test('nhãn hệ thống theo phạm vi', () => {
    assert.deepEqual(
      API_KEY_SCOPES.map((scope) => t(SYSTEM_LABEL_KEYS[scope])),
      ['Bộ tối ưu MIP', 'AI dự báo', 'Unity 3D'],
    )
  })

  test('chip: ACTIVE "Đang hoạt động" (success), REVOKED "Đã thu hồi" (chip-cancelled)', () => {
    assert.equal(STATUS_CHIPS.ACTIVE.variant, 'success')
    assert.equal(t(STATUS_CHIPS.ACTIVE.labelKey), 'Đang hoạt động')
    assert.equal(STATUS_CHIPS.REVOKED.variant, 'cancelled')
    assert.equal(t(STATUS_CHIPS.REVOKED.labelKey), 'Đã thu hồi')
  })

  test('lần dùng cuối null là "Chưa dùng"; có giờ thì trả giờ', () => {
    assert.deepEqual(lastUsedOf({ last_used_at: null }), { kind: 'never' })
    assert.equal(common.apiKeys.neverUsed, 'Chưa dùng')
    assert.deepEqual(lastUsedOf({ last_used_at: '2026-12-06T03:00:00Z' }), { kind: 'at', at: '2026-12-06T03:00:00Z' })
  })

  test('mục subnav "API key": mục cuối của Quản trị, chỉ Điều độ/Quản trị', () => {
    assert.equal(common.shell.screens['api-key'], 'API key')
    assert.deepEqual(groupScreensFor('quan-tri', 'DISPATCHER_ADMIN').slice(-2), ['/quan-tri/tai-khoan', '/quan-tri/api-key'])
    for (const role of ['MANAGER', 'GATE', 'RTG_OPERATOR', 'CUSTOMER'] as const) {
      assert.equal(canView('/quan-tri/api-key', role), false, role)
      assert.equal(groupScreensFor('quan-tri', role).includes('/quan-tri/api-key'), false, role)
    }
  })
})

describe('nút "Cấp key"', () => {
  test('danh sách rỗng: ba nút dùng được', () => {
    const slots = issueSlots([])
    assert.deepEqual(
      slots.map((slot) => [slot.scope, slot.blocked]),
      [
        ['optimizer', false],
        ['ai', false],
        ['unity', false],
      ],
    )
    assert.equal(slots.every((slot) => canIssue(slot, false)), true)
  })

  test('hệ thống đã có key đang hoạt động: nút khóa (aria-disabled), có dòng "Thu hồi key hiện tại trước", bấm không gọi API', () => {
    const active = apiKey({ id: 2, scope: 'unity' })
    const slots = issueSlots([active, apiKey({ id: 1, scope: 'optimizer', status: 'REVOKED', revoked_at: '2026-12-06T02:30:00Z' })])
    const unity = slots.find((slot) => slot.scope === 'unity')!
    assert.equal(unity.blocked, true)
    assert.equal(unity.active, active)
    assert.equal(canIssue(unity, false), false)
    assert.equal(common.apiKeys.issueBlocked, 'Thu hồi key hiện tại trước')
    // Key đã thu hồi không khóa nút.
    assert.equal(slots.find((slot) => slot.scope === 'optimizer')!.blocked, false)
  })

  test('đang gửi thì không gửi thêm', () => {
    assert.equal(canIssue(issueSlots([])[0], true), false)
  })

  test('lời gọi cấp: body {scope} và Idempotency-Key của lần bấm', () => {
    const calls: unknown[] = []
    const signal = new AbortController().signal
    const call = issueCall((options) => {
      calls.push(options)
      return 'ok'
    })
    assert.equal(call({ scope: 'unity' }, { headers: { 'Idempotency-Key': 'k-1' }, signal }), 'ok')
    assert.deepEqual(calls, [{ body: { scope: 'unity' }, headers: { 'Idempotency-Key': 'k-1' }, signal }])
  })
})

describe('kết quả cấp key', () => {
  test('có key: banner hiện key, câu "chỉ hiện một lần"; "Sao chép" ghi đúng key vào clipboard', async () => {
    const outcome = issueOutcome({ scope: 'unity', prefix: 'mis_AbCdEfGh', key: 'mis_AbCdEfGhSecret' })
    assert.deepEqual(outcome, { kind: 'shown', scope: 'unity', prefix: 'mis_AbCdEfGh', key: 'mis_AbCdEfGhSecret' })
    assert.equal(
      fill(common.apiKeys.issued.notice, { system: t(SYSTEM_LABEL_KEYS.unity) }),
      'Key này chỉ hiện một lần. Hãy sao chép và lưu vào biến môi trường của hệ thống Unity 3D, không commit vào git.',
    )
    assert.equal(common.apiKeys.issued.copy, 'Sao chép')
    assert.equal(common.apiKeys.issued.copied, 'Đã sao chép')

    const written: string[] = []
    const result = await copyText(outcome.kind === 'shown' ? outcome.key : '', {
      clipboard: { writeText: async (text) => void written.push(text) },
    })
    assert.equal(result, 'copied')
    assert.deepEqual(written, ['mis_AbCdEfGhSecret'])
  })

  test('phát lại (key: null): cảnh báo thu hồi rồi cấp lại, không có key để hiện', () => {
    const outcome = issueOutcome({ scope: 'ai', prefix: 'mis_AbCdEfGh', key: null })
    assert.deepEqual(outcome, { kind: 'replayed', scope: 'ai', prefix: 'mis_AbCdEfGh' })
    assert.equal('key' in outcome, false)
    assert.equal(
      fill(common.apiKeys.replayed.message, { prefix: outcome.prefix }),
      'Key mis_AbCdEfGh… đã được cấp nhưng không thể hiện lại. Thu hồi key này rồi cấp key mới.',
    )
  })
})

describe('thu hồi', () => {
  test('câu xác nhận nêu key và hệ thống bị ảnh hưởng', () => {
    const params = revokeParams(apiKey({ id: 7, scope: 'unity' }), t)
    assert.equal(
      fill(common.apiKeys.revokeDialog.question, params),
      'Thu hồi key mis_AbCdEfGh… của Unity 3D? Hệ thống này sẽ bị từ chối ngay ở request kế tiếp cho tới khi được cấp key mới.',
    )
  })

  test('lời gọi thu hồi: đúng id key, Idempotency-Key của lần bấm', () => {
    const calls: unknown[] = []
    const signal = new AbortController().signal
    const call = revokeCall((options) => {
      calls.push(options)
      return 'ok'
    }, 7)
    assert.equal(call(undefined, { headers: { 'Idempotency-Key': 'k-2' }, signal }), 'ok')
    assert.deepEqual(calls, [{ path: { api_key_id: 7 }, headers: { 'Idempotency-Key': 'k-2' }, signal }])
  })
})

describe('nhật ký', () => {
  test('nhãn hành động và loại đối tượng của API key', () => {
    assert.equal(common.audit.actions.API_KEY_ISSUE, 'Cấp API key')
    assert.equal(common.audit.actions.API_KEY_REVOKE, 'Thu hồi API key')
    assert.equal(common.audit.objectTypes.ApiKey, 'API key')
    assert.equal(common.audit.fields.scope, 'Phạm vi')
    assert.equal(common.audit.fields.prefix, 'Mã nhận diện')
  })
})

describe('cấp key: khóa khi dải key đang hiện, gửi lại, phục hồi phản hồi bị mất', () => {
  const shown = { kind: 'shown', scope: 'unity', prefix: 'mis_AbCdEfGh', key: 'mis_AbCdEfGhSecret' } as const

  test('dải key vừa cấp chưa ẩn: mọi nút "Cấp key" khóa, kèm dòng "Lưu key vừa cấp…", bấm không gọi API', () => {
    for (const slot of issueSlots([])) {
      assert.deepEqual(issueButtonState(slot, shown), { blocked: true, noteKey: 'apiKeys.issueSaveFirst' })
      assert.equal(canIssue(slot, false, shown), false)
    }
    assert.equal(common.apiKeys.issueSaveFirst, 'Lưu key vừa cấp và bấm "Đã lưu, ẩn key" trước')
  })

  test('dải cảnh báo phát lại không khóa nút; hệ thống đã có key thì dòng "Thu hồi key hiện tại trước"', () => {
    const replayed = { kind: 'replayed', scope: 'ai', prefix: 'mis_AbCdEfGh' } as const
    const [optimizer] = issueSlots([])
    assert.deepEqual(issueButtonState(optimizer, replayed), { blocked: false, noteKey: null })
    assert.equal(canIssue(optimizer, false, replayed), true)
    const unity = issueSlots([apiKey({ id: 3, scope: 'unity' })]).find((slot) => slot.scope === 'unity')!
    assert.deepEqual(issueButtonState(unity, shown), { blocked: true, noteKey: 'apiKeys.issueBlocked' })
  })

  test('gửi lại cùng key chỉ khi lần trước của cùng hệ thống lỗi gửi lại được', () => {
    assert.equal(issueAttempt(true, 'unity', 'unity'), 'retry')
    assert.equal(issueAttempt(true, 'ai', 'unity'), 'run')
    assert.equal(issueAttempt(false, 'unity', 'unity'), 'run')
    assert.equal(issueAttempt(true, null, 'unity'), 'run')
  })

  test('câu lỗi nêu hệ thống của lần bấm gần nhất', () => {
    assert.equal(issueErrorScope('ai'), 'ai')
    assert.equal(issueErrorScope(null), null)
  })

  test('lỗi mạng/5xx mà danh sách nạp lại đã có key của hệ thống đó: cảnh báo phát lại với prefix của key', () => {
    const active = apiKey({ id: 9, scope: 'unity', prefix: 'mis_ZyXwVuTs' })
    assert.deepEqual(recoverLostIssue(true, 'unity', [active]), { kind: 'replayed', scope: 'unity', prefix: 'mis_ZyXwVuTs' })
    // Chưa có key: giữ lỗi để bấm lại (cùng key).
    assert.equal(recoverLostIssue(true, 'unity', []), null)
    // Key đã thu hồi, hệ thống khác, lỗi không gửi lại được: không phục hồi.
    const revoked = apiKey({ id: 1, scope: 'unity', status: 'REVOKED', revoked_at: '2026-12-06T02:30:00Z' })
    assert.equal(recoverLostIssue(true, 'unity', [revoked]), null)
    assert.equal(recoverLostIssue(true, 'ai', [active]), null)
    assert.equal(recoverLostIssue(false, 'unity', [active]), null)
    assert.equal(recoverLostIssue(true, null, [active]), null)
  })
})

describe('thu hồi lỗi', () => {
  test('409, 404 là kết luận (đóng hộp, câu cạnh bảng); lỗi khác giữ hộp để thử lại', () => {
    assert.equal(isFinalRevokeError(409), true)
    assert.equal(isFinalRevokeError(404), true)
    assert.equal(isFinalRevokeError(503), false)
    assert.equal(isFinalRevokeError(null), false)
    assert.equal(common.apiKeys.revokeFailed, 'Chưa thu hồi được key.')
  })
})
