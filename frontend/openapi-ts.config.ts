import { defineConfig } from '@hey-api/openapi-ts'

// Sinh client fetch cho API nội bộ từ schema do Django Ninja xuất (AD-15).
// Không sửa tay src/client; chạy lại lệnh sinh (xem README).
export default defineConfig({
  input: './openapi/internal.json',
  output: {
    path: './src/client',
  },
  plugins: ['@hey-api/client-fetch', '@hey-api/typescript', '@hey-api/sdk'],
})
