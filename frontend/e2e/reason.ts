import { readFileSync } from 'node:fs'

import type { Locator, Page } from '@playwright/test'

// Ô lý do dùng chung (src/components/ui/reason-field.tsx) trong e2e: danh sách "Lý do (bắt buộc)", chọn
// "Khác (nhập tay)" thì hiện ô chữ "Nêu rõ lý do (bắt buộc)". `scope` là trang hay khối chứa ô.

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  reasonField: { label: string; other: string; otherLabel: string }
}
const rf = common.reasonField

/** Danh sách chọn lý do. */
export const reasonChoice = (scope: Page | Locator): Locator =>
  scope.getByRole('combobox', { name: `${rf.label} ${common.form.required}`, exact: true })

/** Ô chữ của "Khác"; chỉ có khi đang chọn "Khác". */
export const reasonText = (scope: Page | Locator): Locator =>
  scope.getByRole('textbox', { name: `${rf.otherLabel} ${common.form.required}`, exact: true })

/** Gõ tay một lý do: chọn "Khác" (nếu chưa) rồi điền ô chữ. */
export async function fillReason(scope: Page | Locator, text: string): Promise<void> {
  await reasonChoice(scope).waitFor()
  if ((await reasonText(scope).count()) === 0) await reasonChoice(scope).selectOption({ label: rf.other })
  await reasonText(scope).fill(text)
}
