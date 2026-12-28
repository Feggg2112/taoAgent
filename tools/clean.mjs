import { existsSync, realpathSync, rmSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = realpathSync(fileURLToPath(new URL('../', import.meta.url)))
const caches = [
  'apps/studio/dist',
  'apps/studio/node_modules/.vite',
  'apps/server/.ruff_cache',
  'apps/server/.pytest_cache',
]

for (const cache of caches) {
  const path = resolve(root, cache)
  if (!existsSync(path)) continue
  if (realpathSync(path) !== path) {
    console.warn('跳过指向其他目录的路径', cache)
    continue
  }
  rmSync(path, { recursive: true })
  console.log('已清理', cache)
}
