import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, test } from 'node:test'

import { retentionSentences, supportContact, telHref } from '../../src/features/landing/policy.ts'

// Trang "Chính sách dữ liệu cá nhân" và dòng "Hỗ trợ khách hàng" ở footer landing: câu hạn lưu có số
// khi meta có, không số khi meta lỗi/chậm; kênh hỗ trợ trống thì chỉ còn câu "liên hệ bộ phận Điều
// độ của cảng".

const landing = JSON.parse(
  readFileSync(new URL('../../src/i18n/vi/landing.json', import.meta.url), 'utf8'),
) as Record<string, unknown>

function lookup(key: string): string {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], landing)
  assert.equal(typeof value, 'string', `thiếu khóa landing.${key}`)
  return value as string
}

function render(sentence: { key: string; values?: Record<string, number> }): string {
  return lookup(sentence.key).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(sentence.values?.[name]))
}

describe('retentionSentences', () => {
  test('meta mặc định: 90 ngày kể từ lúc xe ra cổng, ảnh chưa xác nhận 24 giờ', () => {
    const [visit, photo] = retentionSentences({
      gate_personal_data_retention_days: 90,
      gate_photo_unconfirmed_ttl_hours: 24,
    })
    assert.deepEqual(visit, { key: 'policy.retention.visit', values: { days: 90 } })
    assert.deepEqual(photo, { key: 'policy.retention.photo', values: { hours: 24 } })
    assert.match(render(visit), /được xóa sau 90 ngày:/)
    // Mốc tính: đã ra cổng thì từ lúc ra cổng; chưa ra cổng thì từ lần cập nhật cuối (purge dùng
    // coalesce(gated_out_at, updated_at)).
    const clock = (landing.policy as { retention: { visitClock: string[] } }).retention.visitClock
    assert.match(clock[0], /đã ra cổng: tính từ thời điểm xe hoàn tất thủ tục ra cổng/)
    assert.match(clock[1], /chưa ra cổng: tính từ thời điểm cập nhật cuối cùng/)
    assert.match(render(photo), /sau 24 giờ kể từ thời điểm ghi nhận/)
  })

  test('đổi setting thành 30 ngày: câu ghi 30 ngày', () => {
    const [visit] = retentionSentences({ gate_personal_data_retention_days: 30, gate_photo_unconfirmed_ttl_hours: 24 })
    assert.match(render(visit), /sau 30 ngày/)
  })

  for (const meta of [undefined, null]) {
    test(`meta lỗi hoặc chưa tải (${meta}): câu không có số`, () => {
      const sentences = retentionSentences(meta)
      assert.deepEqual(
        sentences.map((sentence) => sentence.key),
        ['policy.retention.visitNoNumber', 'policy.retention.photoNoNumber'],
      )
      for (const sentence of sentences) {
        const text = render(sentence)
        assert.doesNotMatch(text, /\d/)
        assert.match(text, /theo thời hạn cảng quy định/)
      }
    })
  }

  test('số không hợp lệ (0, âm, lẻ) thì dùng câu không có số', () => {
    for (const bad of [0, -1, 1.5, Number.NaN]) {
      const [visit, photo] = retentionSentences({
        gate_personal_data_retention_days: bad,
        gate_photo_unconfirmed_ttl_hours: bad,
      })
      assert.equal(visit.key, 'policy.retention.visitNoNumber')
      assert.equal(photo.key, 'policy.retention.photoNoNumber')
    }
  })
})

describe('supportContact', () => {
  test('có số và email, cờ giả định bật', () => {
    assert.deepEqual(
      supportContact({ support_phone: '028 0000 0000', support_email: 'hotro@example.com', support_contact_assumed: true }),
      { phone: '028 0000 0000', email: 'hotro@example.com', assumed: true },
    )
  })

  test('cờ giả định tắt', () => {
    assert.equal(
      supportContact({ support_phone: '028 0000 0000', support_email: null, support_contact_assumed: false })?.assumed,
      false,
    )
  })

  test('cả hai trống hoặc meta chưa có: null (màn chỉ ghi liên hệ Điều độ)', () => {
    assert.equal(supportContact({ support_phone: null, support_email: null, support_contact_assumed: true }), null)
    assert.equal(supportContact({ support_phone: '  ', support_email: '', support_contact_assumed: true }), null)
    assert.equal(supportContact(undefined), null)
    assert.equal(lookup('footer.supportFallback'), 'liên hệ bộ phận Điều độ của cảng')
  })

  test('chỉ có email', () => {
    assert.deepEqual(supportContact({ support_phone: null, support_email: 'hotro@example.com', support_contact_assumed: true }), {
      phone: null,
      email: 'hotro@example.com',
      assumed: true,
    })
  })
})

test('telHref giữ chữ số và dấu + đầu', () => {
  assert.equal(telHref('028 0000 0000'), 'tel:02800000000')
  assert.equal(telHref('+84 28 0000-0000'), 'tel:+842800000000')
})
