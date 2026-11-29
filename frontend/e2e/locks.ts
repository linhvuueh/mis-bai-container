import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

// Khóa giữa các file e2e chạy song song (mỗi worker một tiến trình, cùng máy): một vài dữ liệu thật chỉ
// có một bản nên hai file không được ghi cùng lúc.
//
// - `RTG_SHIFT_LOCK`: phân công ca hiện tại của tài khoản e2e-rtg (mỗi người một phân công mỗi ca).
//   e2e/phan-cong-ca.spec.ts giữ suốt file (gán, bỏ gán, dọn ở beforeAll); e2e/cabin.spec.ts giữ trong
//   luồng thật (gán e2e-rtg vào RTG của block có container e2e).
// - `E2E_CONTAINERS_LOCK`: hai container e2e cố định (manage.py seed_e2e_containers). Các test API thật
//   của e2e/block-bay.spec.ts, e2e/container.spec.ts và luồng thật của e2e/cabin.spec.ts giữ trong lúc
//   đọc ô hay kiểm "chưa có lệnh" rồi tạo lệnh.
//
// Khóa là một thư mục trong thư mục tạm, riêng cho lần chạy (`MIS_E2E_RUN_ID` của playwright.config.ts),
// chứa `owner.json` {pid, token} của tiến trình giữ. Lấy khóa: dựng thư mục tạm có sẵn `owner.json` rồi
// `rename` vào tên khóa (nguyên tử; tên đã có thì thất bại), nên không có lúc khóa thiếu chủ. Người chờ
// chỉ gỡ khóa khi tiến trình giữ đã chết (`process.kill(pid, 0)` báo ESRCH); khóa giữ lâu mà tiến trình
// còn sống thì vẫn chờ. Nhả khóa chỉ gỡ khi token còn là của mình.
//
// Lấy nhiều khóa thì luôn theo cùng thứ tự để không khóa chéo, và khóa giữ lâu lấy trước: phân công ca
// (`RTG_SHIFT_LOCK`, e2e/phan-cong-ca.spec.ts giữ cả file) trước, container sau. Như vậy luồng thật của
// cabin không giữ container trong lúc chờ phân công.
//
// Mọi test lấy khóa đặt `test.setTimeout` lớn hơn `ACQUIRE_TIMEOUT_MS` (mỗi khóa) cộng phần việc của nó.

export const RTG_SHIFT_LOCK = 'rtg-shift'
export const E2E_CONTAINERS_LOCK = 'e2e-containers'

/** Chờ tối đa chừng này cho một khóa. */
export const ACQUIRE_TIMEOUT_MS = 10 * 60_000
const POLL_MS = 250
const OWNER_FILE = 'owner.json'

interface Owner {
  pid: number
  token: string
}

function lockPath(name: string): string {
  return join(tmpdir(), `mis-e2e-${process.env.MIS_E2E_RUN_ID ?? 'local'}-${name}.lock`)
}

function readOwner(dir: string): Owner | null {
  try {
    return JSON.parse(readFileSync(join(dir, OWNER_FILE), 'utf8')) as Owner
  } catch {
    return null
  }
}

function isAlive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    // EPERM: tiến trình có, chỉ là không có quyền gửi tín hiệu.
    return (error as NodeJS.ErrnoException).code !== 'ESRCH'
  }
}

/** Dời thư mục khóa của `owner` sang tên rác rồi xóa, chỉ khi khóa vẫn là của `owner`. */
function removeIfOwnedBy(path: string, owner: Owner) {
  const trash = `${path}.trash-${randomUUID()}`
  try {
    renameSync(path, trash)
  } catch {
    return // Đã có người gỡ.
  }
  if (readOwner(trash)?.token !== owner.token) {
    // Giữa lúc đọc và lúc dời, khóa đã đổi chủ: trả lại (tên khóa vẫn trống vì vừa dời đi).
    try {
      renameSync(trash, path)
      return
    } catch {
      // Đã có người lấy khóa mới: khóa vừa dời đi chỉ còn là rác.
    }
  }
  rmSync(trash, { recursive: true, force: true })
}

/** Chờ tới khi lấy được khóa `name` (tối đa `timeoutMs`), trả hàm nhả khóa (gọi nhiều lần không sao). */
export async function acquireLock(name: string, timeoutMs = ACQUIRE_TIMEOUT_MS): Promise<() => void> {
  const path = lockPath(name)
  const mine: Owner = { pid: process.pid, token: randomUUID() }
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const staging = `${path}.new-${mine.token}`
    mkdirSync(staging, { recursive: true })
    writeFileSync(join(staging, OWNER_FILE), JSON.stringify(mine))
    try {
      renameSync(staging, path)
      let released = false
      return () => {
        if (released) return
        released = true
        removeIfOwnedBy(path, mine)
      }
    } catch (error) {
      rmSync(staging, { recursive: true, force: true })
      const code = (error as NodeJS.ErrnoException).code
      if (code !== 'EEXIST' && code !== 'ENOTEMPTY' && code !== 'EPERM') throw error
    }
    const holder = readOwner(path)
    if (holder && !isAlive(holder.pid)) removeIfOwnedBy(path, holder)
    if (Date.now() > deadline) throw new Error(`Chờ khóa e2e "${name}" quá ${timeoutMs / 1000} giây (${path}).`)
    await new Promise((resolve) => setTimeout(resolve, POLL_MS))
  }
}
