/**
 * 浏览器端 MSW 模拟服务入口，仅在 `VITE_MOCK=1`（`__MOCK__` 为真）时由 `main.ts` 动态加载。
 * Service Worker 脚本由 `vite.config.ts` 中的 `msw({ mode: 'worker-only' })` 在模拟模式下自动提供。
 */
import { setupWorker } from 'msw/browser'
import {
  clearMockErrors,
  mockState,
  resetMockState,
  setMockError,
  setMockSystemStatus,
  setMockUser,
} from './data'
import { handlers } from './handlers'

/** 浏览器端模拟控制器，挂在 `window.__TAO_MOCK__` 方便开发调试切换错误状态或登录身份。 */
export interface MockController {
  /** 查看当前内存状态。 */
  state: typeof mockState
  /** 重置全部模拟数据与错误注入。 */
  reset: typeof resetMockState
  /** 切换当前模拟账号（传入 `null` 退出）。 */
  setUser: typeof setMockUser
  /** 调整 Worker 或默认模型可用状态。 */
  setSystemStatus: typeof setMockSystemStatus
  /** 为指定功能域注入错误代码。 */
  setError: typeof setMockError
  /** 清除全部错误注入。 */
  clearErrors: typeof clearMockErrors
}

declare global {
  interface Window {
    /** 仅在 `VITE_MOCK=1` 模拟模式下挂载的调试入口。 */
    __TAO_MOCK__?: MockController
  }
}

/** 浏览器 Service Worker 实例。 */
export const worker = setupWorker(...handlers)

/** 启动浏览器端 MSW 模拟服务，未拦截的静态资源与 HMR 请求原样放行。 */
export async function startMocks(): Promise<void> {
  window.__TAO_MOCK__ = {
    state: mockState,
    reset: resetMockState,
    setUser: setMockUser,
    setSystemStatus: setMockSystemStatus,
    setError: setMockError,
    clearErrors: clearMockErrors,
  }
  await worker.start({
    onUnhandledFrame: 'bypass',
    quiet: true,
  })
}
