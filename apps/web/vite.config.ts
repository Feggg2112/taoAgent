import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import vue from '@vitejs/plugin-vue'
import { defineConfig, type Plugin } from 'vite'

const apiTarget = process.env.VITE_API_TARGET || 'http://127.0.0.1:8765'

/**
 * 仅在 dev server 下将本地 SheetJS CommonJS 脚本包装为 ESM 默认导出，
 * 解决 `type: 'module'` Web Worker 在开发态直接 import `.cjs` 缺少 default 导出的问题；
 * 生产构建交由 Rollup CommonJS 插件处理。
 */
function wrapLocalXlsxCjs(): Plugin {
  return {
    name: 'wrap-local-xlsx-cjs',
    apply: 'serve',
    enforce: 'pre',
    load(id) {
      const cleanId = id.split('?', 1)[0].replace(/\\/g, '/')
      if (!cleanId.endsWith('/src/vendor/xlsx.full.min.cjs')) return null
      const source = readFileSync(cleanId, 'utf8')
      return [
        'const _mod = { exports: {} };',
        ';(function (module, exports, define) {',
        source,
        '})(_mod, _mod.exports, undefined);',
        'export default _mod.exports;',
      ].join('\n')
    },
  }
}

export default defineConfig({
  plugins: [wrapLocalXlsxCjs(), vue(), tailwindcss()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  worker: {
    format: 'es',
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: false,
      },
    },
  },
})
