import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import vue from '@vitejs/plugin-vue'
import { msw } from 'msw/vite'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), 'VITE_')
  const mock = env.VITE_MOCK === '1'
  return {
    cacheDir: process.env.TAO_LOCAL_VITE ? 'node_modules/.vite-tao-local-private' : undefined,
    // 编译期常量：正式构建时整段模拟代码会被删掉
    define: {
      __MOCK__: JSON.stringify(mock),
      __LOCAL_ACCOUNTS__: JSON.stringify(
        !mock && process.env.TAO_DEVTOOLS === '1' &&
          ((command === 'serve' && mode === 'development') || mode === 'devtools'),
      ),
    },
    plugins: [
      vue(),
      tailwindcss(),
      // 只在模拟模式提供 Service Worker 脚本，正式构建里没有它
      ...(mock ? [msw({ mode: 'worker-only' })] : []),
    ],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
      // packages/ui 按旧应用的 TypeScript 解析出另一份 Vue，统一用本应用这一份，否则响应式和注入会断开
      dedupe: ['vue', 'reka-ui', '@lucide/vue'],
    },
    server: {
      host: '127.0.0.1',
      port: 5180,
      strictPort: true,
      proxy: {
        // 保留浏览器的 Host，后端据此核对来源，本机开发不用另外放行
        '/api': { target: env.VITE_API_TARGET || 'http://127.0.0.1:8780', changeOrigin: false },
      },
    },
    test: {
      environment: 'jsdom',
      environmentOptions: { jsdom: { url: 'http://localhost:5180/' } },
      include: ['tests/unit/**/*.test.ts'],
    },
  }
})
