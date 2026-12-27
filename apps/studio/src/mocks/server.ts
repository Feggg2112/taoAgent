/** Vitest（Node）测试使用的 MSW 拦截服务，复用与浏览器一致的 handlers。 */
import { setupServer } from 'msw/node'
import { handlers } from './handlers'

/** Node 端模拟服务实例。测试文件在 `beforeAll/afterEach/afterAll` 中启停与重置。 */
export const server = setupServer(...handlers)
