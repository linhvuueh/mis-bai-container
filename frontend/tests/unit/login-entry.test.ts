import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import {
  ENTRY_HEADER,
  ENTRY_STORAGE_KEY,
  entryHeaders,
  parseEntry,
  rememberedEntry,
  rememberedEntrySearch,
  rememberEntry,
  type EntryStorage,
} from '../../src/lib/login-entry.ts'

// Test đơn vị của lối vào C2 (src/lib/login-entry.ts): `login` (src/lib/auth.ts) gửi
// `entryHeaders(entry)` kèm POST đăng nhập; máy chủ đọc header `X-MIS-Loi-Vao`
// (mis/identity/adapters.py `login_entry`) và coi thiếu hoặc lạ là lối nội bộ.

describe('entryHeaders', () => {
  test('lối khách hàng gửi X-MIS-Loi-Vao: khach-hang', () => {
    assert.deepEqual(entryHeaders('khach-hang'), { 'X-MIS-Loi-Vao': 'khach-hang' })
  })

  test('lối nội bộ gửi X-MIS-Loi-Vao: noi-bo', () => {
    assert.deepEqual(entryHeaders('noi-bo'), { 'X-MIS-Loi-Vao': 'noi-bo' })
  })

  test('tên header khớp máy chủ', () => {
    assert.equal(ENTRY_HEADER, 'X-MIS-Loi-Vao')
  })
})

describe('parseEntry', () => {
  test('nhận hai lối', () => {
    assert.equal(parseEntry('khach-hang'), 'khach-hang')
    assert.equal(parseEntry('noi-bo'), 'noi-bo')
  })

  test('thiếu hoặc giá trị lạ thì undefined (trang coi là lối nội bộ)', () => {
    assert.equal(parseEntry(undefined), undefined)
    assert.equal(parseEntry(''), undefined)
    assert.equal(parseEntry('Khach-Hang'), undefined)
    assert.equal(parseEntry(1), undefined)
  })
})

function memoryStorage(initial: Record<string, string> = {}): EntryStorage & { data: Record<string, string> } {
  const data = { ...initial }
  return {
    data,
    getItem: (key) => data[key] ?? null,
    setItem: (key, value) => {
      data[key] = value
    },
  }
}

const brokenStorage: EntryStorage = {
  getItem: () => {
    throw new Error('SecurityError')
  },
  setItem: () => {
    throw new Error('QuotaExceededError')
  },
}

describe('nhớ lối của lần đăng nhập gần nhất', () => {
  test('ghi rồi đọc lại đúng lối, khóa mis.loi-vao', () => {
    const storage = memoryStorage()
    rememberEntry('khach-hang', storage)
    assert.equal(storage.data[ENTRY_STORAGE_KEY], 'khach-hang')
    assert.equal(ENTRY_STORAGE_KEY, 'mis.loi-vao')
    assert.equal(rememberedEntry(storage), 'khach-hang')
    rememberEntry('noi-bo', storage)
    assert.equal(rememberedEntry(storage), 'noi-bo')
  })

  test('chưa nhớ hoặc giá trị lạ thì undefined', () => {
    assert.equal(rememberedEntry(memoryStorage()), undefined)
    assert.equal(rememberedEntry(memoryStorage({ [ENTRY_STORAGE_KEY]: 'la' })), undefined)
  })

  test('storage lỗi: không ném, coi như chưa nhớ', () => {
    assert.doesNotThrow(() => rememberEntry('khach-hang', brokenStorage))
    assert.equal(rememberedEntry(brokenStorage), undefined)
  })

  test('search về C2: chỉ thêm loi-vao khi lối nhớ là khách hàng', () => {
    assert.deepEqual(rememberedEntrySearch(memoryStorage({ [ENTRY_STORAGE_KEY]: 'khach-hang' })), {
      'loi-vao': 'khach-hang',
    })
    assert.deepEqual(rememberedEntrySearch(memoryStorage({ [ENTRY_STORAGE_KEY]: 'noi-bo' })), {})
    assert.deepEqual(rememberedEntrySearch(memoryStorage()), {})
    assert.deepEqual(rememberedEntrySearch(brokenStorage), {})
  })
})
