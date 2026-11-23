import type { AccountCreateIn, AccountOut, AccountUpdateIn, CompanyPatchIn, Role } from '@/client'

// Luật của form tạo/sửa tài khoản (D11, story 1.7), hàm thuần. Máy khách chỉ kiểm bắt buộc
// và định dạng, cùng luật với máy chủ (mis/identity/rules/accounts.py): máy chủ vẫn kết luận,
// và chỉ máy chủ kiểm được trùng tên đăng nhập, trùng mã số thuế.
//
// Tên trường là tên của API (lỗi theo trường của máy chủ dùng cùng tên): trường doanh nghiệp
// lồng dưới `company.`.

export type AccountField =
  | 'role'
  | 'name'
  | 'username'
  | 'company.name'
  | 'company.tax_code'
  | 'company.contact_person'
  | 'company.contact_phone'

export type AccountFormValues = Record<AccountField, string>

export const EMPTY_VALUES: AccountFormValues = {
  role: '',
  name: '',
  username: '',
  'company.name': '',
  'company.tax_code': '',
  'company.contact_person': '',
  'company.contact_phone': '',
}

/** Vai trò nhân viên: đổi được cho nhau; không đổi được sang Khách hàng hay ngược lại. */
export const STAFF_ROLES = ['GATE', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'] as const satisfies readonly Role[]
/** Thứ tự lựa chọn của ô "Vai trò" ở trang tạo. */
export const ALL_ROLES: readonly Role[] = ['CUSTOMER', ...STAFF_ROLES]

export function isRole(value: string): value is Role {
  return (ALL_ROLES as readonly string[]).includes(value)
}

const COMPANY_FIELDS = [
  'company.name',
  'company.tax_code',
  'company.contact_person',
  'company.contact_phone',
] as const satisfies readonly AccountField[]

/** Các ô của form theo thứ tự hiện (cũng là thứ tự link trong dòng tổng lỗi).
 *  Tạo: "Vai trò" đứng đầu; chưa chọn vai trò thì chỉ có ô đó. Sửa: tên đăng nhập (chỉ đọc)
 *  đứng đầu để biết đang sửa tài khoản nào. */
export function formFields(mode: 'create' | 'edit', role: string): AccountField[] {
  if (mode === 'create') {
    if (role === '') return ['role']
    return role === 'CUSTOMER' ? ['role', ...COMPANY_FIELDS, 'username'] : ['role', 'name', 'username']
  }
  return role === 'CUSTOMER' ? ['username', 'role', ...COMPANY_FIELDS] : ['username', 'role', 'name']
}

// Khớp mis/identity/rules/accounts.py (và độ dài cột của model).
export const TEXT_MAX_LENGTH = 255
export const CONTACT_PHONE_MAX_LENGTH = 32
const USERNAME_PATTERN = /^[a-z][a-z0-9._-]{2,29}$/
const TAX_CODE_PATTERN = /^[0-9]{10}(?:-[0-9]{3})?$/
const CONTACT_PHONE_PATTERN = /^[0-9 +.]+$/
const CONTACT_PHONE_MIN_DIGITS = 9
const CONTACT_PHONE_MAX_DIGITS = 15

export type FieldProblem =
  | { kind: 'required' }
  | { kind: 'tooLong'; max: number }
  | { kind: 'invalidCharacter' }
  | { kind: 'usernameInvalid' }
  | { kind: 'taxCodeInvalid' }
  | { kind: 'contactPhoneInvalid' }

/** Độ dài theo ký tự (code point), giống len() của Python ở máy chủ. */
function characterCount(value: string): number {
  return [...value].length
}

/** Tên đăng nhập kiểm đúng chuỗi được gửi (máy chủ không bỏ khoảng trắng). */
export function checkUsername(value: string): FieldProblem | null {
  if (value === '') return { kind: 'required' }
  return USERNAME_PATTERN.test(value) ? null : { kind: 'usernameInvalid' }
}

/** Chữ bắt buộc (đã bỏ khoảng trắng đầu/cuối), tối đa `max` ký tự, không có ký tự NUL. */
export function checkText(value: string, max = TEXT_MAX_LENGTH): FieldProblem | null {
  if (value === '') return { kind: 'required' }
  if (value.includes('\u0000')) return { kind: 'invalidCharacter' }
  if (characterCount(value) > max) return { kind: 'tooLong', max }
  return null
}

export function checkTaxCode(value: string): FieldProblem | null {
  if (value === '') return { kind: 'required' }
  return TAX_CODE_PATTERN.test(value) ? null : { kind: 'taxCodeInvalid' }
}

export function checkContactPhone(value: string): FieldProblem | null {
  if (value === '') return { kind: 'required' }
  const digits = [...value].filter((char) => char >= '0' && char <= '9').length
  if (
    characterCount(value) > CONTACT_PHONE_MAX_LENGTH ||
    !CONTACT_PHONE_PATTERN.test(value) ||
    digits < CONTACT_PHONE_MIN_DIGITS ||
    digits > CONTACT_PHONE_MAX_DIGITS
  ) {
    return { kind: 'contactPhoneInvalid' }
  }
  return null
}

/** Lỗi của một ô (giá trị chữ đã bỏ khoảng trắng đầu/cuối như máy chủ làm). */
export function checkField(field: AccountField, values: AccountFormValues): FieldProblem | null {
  const value = field === 'username' || field === 'role' ? values[field] : values[field].trim()
  switch (field) {
    case 'role':
      return isRole(value) ? null : { kind: 'required' }
    case 'username':
      return checkUsername(value)
    case 'company.tax_code':
      return checkTaxCode(value)
    case 'company.contact_phone':
      return checkContactPhone(value)
    case 'name':
    case 'company.name':
    case 'company.contact_person':
      return checkText(value)
  }
}

/** Lỗi của các ô `fields` (bỏ qua ô không có lỗi). */
export function checkFields(
  fields: readonly AccountField[],
  values: AccountFormValues,
): Partial<Record<AccountField, FieldProblem>> {
  const problems: Partial<Record<AccountField, FieldProblem>> = {}
  for (const field of fields) {
    const problem = checkField(field, values)
    if (problem) problems[field] = problem
  }
  return problems
}

/** Thân POST /api/accounts. Nhân viên: họ tên; Khách hàng: doanh nghiệp (tên tài khoản là
 *  tên doanh nghiệp, không gửi `name`). Chữ bỏ khoảng trắng đầu/cuối; tên đăng nhập giữ nguyên. */
export function createPayload(values: AccountFormValues): AccountCreateIn {
  const role = values.role as Role
  if (role === 'CUSTOMER') {
    return {
      username: values.username,
      role,
      company: {
        name: values['company.name'].trim(),
        tax_code: values['company.tax_code'].trim(),
        contact_person: values['company.contact_person'].trim(),
        contact_phone: values['company.contact_phone'].trim(),
      },
    }
  }
  return { username: values.username, role, name: values.name.trim() }
}

/** Giá trị ban đầu của form sửa, từ tài khoản đọc được. */
export function valuesOf(account: AccountOut): AccountFormValues {
  return {
    role: account.role,
    name: account.company ? '' : account.name,
    username: account.username,
    'company.name': account.company?.name ?? '',
    'company.tax_code': account.company?.tax_code ?? '',
    'company.contact_person': account.company?.contact_person ?? '',
    'company.contact_phone': account.company?.contact_phone ?? '',
  }
}

/** Thân PATCH /api/accounts/{id}: `version` đọc được lần trước và chỉ các trường đã đổi
 *  (so sau khi bỏ khoảng trắng đầu/cuối). `roleLocked`: Điều độ/Quản trị cuối cùng còn hoạt
 *  động, không gửi vai trò. Khách hàng không đổi được vai trò. */
export function updatePayload(account: AccountOut, values: AccountFormValues, roleLocked: boolean): AccountUpdateIn {
  const body: AccountUpdateIn = { version: account.version }
  const company = account.company
  if (company) {
    const changes: CompanyPatchIn = {}
    const pairs = [
      ['name', 'company.name'],
      ['tax_code', 'company.tax_code'],
      ['contact_person', 'company.contact_person'],
      ['contact_phone', 'company.contact_phone'],
    ] as const
    for (const [key, field] of pairs) {
      const value = values[field].trim()
      if (value !== company[key]) changes[key] = value
    }
    if (Object.keys(changes).length > 0) body.company = changes
    return body
  }
  const name = values.name.trim()
  if (name !== account.name) body.name = name
  if (!roleLocked && isRole(values.role) && values.role !== account.role) body.role = values.role
  return body
}
