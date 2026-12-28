/**
 * 单元测试入口：`pnpm --filter @tao/studio test -- tests/unit/renderer/format.test.ts`。
 * pnpm 会把 “--” 原样传下来，Vitest 遇到它就忽略后面的路径并跑成全量，所以先去掉。
 */
import { spawnSync } from 'node:child_process'
import process from 'node:process'

const filters = process.argv.slice(2).filter((arg) => arg !== '--')
const { status } = spawnSync('vitest', ['run', ...filters], {
  stdio: 'inherit',
  shell: process.platform === 'win32',
})
process.exit(status ?? 1)
