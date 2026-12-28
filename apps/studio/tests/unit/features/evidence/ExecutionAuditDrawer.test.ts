/** 执行审计面板（T-19）单元测试：分页加载执行记录并点击打开依据抽屉。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import { resetMockState, setMockUser } from '@/mocks/data'
import { server } from '@/mocks/server'
import ExecutionAuditDrawer from '@/features/evidence/ExecutionAuditDrawer.vue'

let mounted: VueWrapper | null = null

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
  setMockUser('linxia')
  rememberTokens(null)
  queryClient.clear()
  setActivePinia(createPinia())
})

afterEach(() => {
  mounted?.unmount()
  mounted = null
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
  document.body.innerHTML = ''
})

afterAll(() => {
  server.close()
})

describe('ExecutionAuditDrawer 执行审计面板（T-19）', () => {
  it('展示执行记录关键列，点击任意行打开 EvidenceDrawer 查看完整依据', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    mounted = mount(ExecutionAuditDrawer, {
      attachTo: document.body,
      props: {
        open: true,
        boardId: 'bd_sales_q4',
        boardTitle: 'Q4 区域销售复盘',
      },
      global: {
        plugins: [pinia, [VueQueryPlugin, { queryClient }]],
      },
    })

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-execution-row="ex_sales_q4_1"]')).not.toBeNull()
    })

    const row = document.body.querySelector<HTMLElement>('[data-execution-row="ex_sales_q4_1"]')!
    expect(row.textContent).toContain('各区域 Q4 净实付汇总')
    expect(row.textContent).toContain('读页取数')
    expect(row.textContent).toContain('林夏')
    expect(row.textContent).toContain('web')
    expect(row.textContent).toContain('核对通过')
    expect(row.textContent).toContain('第 1 轮')
    expect(row.textContent).toContain('4 行')

    row.click()
    await vi.waitFor(() => {
      expect(document.querySelector('[data-testid="evidence-drawer-close"]')).not.toBeNull()
    })
    const detailClose = document.querySelector<HTMLButtonElement>('[data-testid="evidence-drawer-close"]')!
    expect(detailClose.closest('[data-slot="dialog-content"]')).toBe(row.closest('[data-slot="dialog-content"]'))
    detailClose.click()
    await vi.waitFor(() => {
      expect(document.querySelector('[data-testid="evidence-drawer"]')).toBeNull()
      expect(document.activeElement).toBe(row)
      expect(row.isConnected).toBe(true)
    })
  })
})
