/** 无权访问页（P-05）单元测试。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import { resetMockState, setMockUser } from '@/mocks/data'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import ForbiddenView from '@/features/accounts/ForbiddenView.vue'

let mounted: VueWrapper | null = null

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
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
})

afterAll(() => {
  server.close()
})

describe('ForbiddenView 无权访问页（P-05）', () => {
  it('向普通业务员说明无权访问管理页面，并提供可点击的返回业务首页入口', async () => {
    setMockUser('linxia')
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/admin/users')
    await router.isReady()

    expect(router.currentRoute.value.name).toBe('forbidden')

    const wrapper = mount(
      { template: '<RouterView />' },
      { global: { plugins: [pinia, [VueQueryPlugin, { queryClient }], router] } },
    )
    mounted = wrapper

    await vi.waitFor(() => {
      expect(wrapper.findComponent(ForbiddenView).exists()).toBe(true)
    })

    expect(wrapper.text()).toContain('403 · 权限不足')
    expect(wrapper.text()).toContain('无权访问管理页面')
    expect(wrapper.text()).toContain('林夏')
    expect(wrapper.text()).toContain('linxia')

    const homeLink = wrapper.find('[data-forbidden-home]')
    expect(homeLink.exists()).toBe(true)
    expect(homeLink.text()).toContain('返回业务首页')
    expect(homeLink.attributes('href')).toBe('/')

    await homeLink.trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('home')
    })
  })
})
