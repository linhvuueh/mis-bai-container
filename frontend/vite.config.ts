import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  return {
    plugins: [
      // Plugin router phải đứng trước plugin react.
      tanstackRouter({ target: 'react', autoCodeSplitting: true }),
      react(),
      tailwindcss(),
    ],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      port: 5173,
      strictPort: true,
      proxy: {
        // Cùng origin với SPA để cookie phiên và CSRF hoạt động (AD-22).
        // changeOrigin: false giữ Host của trình duyệt (`localhost`), không đổi thành `django`.
        '/api': {
          target: env.VITE_API_PROXY_TARGET || 'http://localhost:8000',
          changeOrigin: false,
        },
      },
      watch: {
        // Docker trên Windows: bind mount không phát sự kiện file, phải polling.
        usePolling: env.VITE_USE_POLLING === 'true',
      },
    },
  }
})
