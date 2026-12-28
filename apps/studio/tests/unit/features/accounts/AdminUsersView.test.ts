/** 用户与权限管理与治理审计（P-25 / P-26 停用链接撤销）单元测试。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { http, HttpResponse } from 'msw'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import { resetMockState, setMockUser } from '@/mocks/data'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import AdminUsersView from '@/features/accounts/AdminUsersView.vue'

type Schemas = components['schemas']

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
  document.body.innerHTML = ''
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
})

afterAll(() => {
  server.close()
})

async function mountAdminUsers() {
  setMockUser('admin')
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/admin/users')
  await router.isReady()

  const wrapper = mount(
    { template: '<RouterView />' },
    {
      attachTo: document.body,
      global: {
        plugins: [pinia, [VueQueryPlugin, { queryClient }], router],
      },
    },
  )
  mounted = wrapper
  await vi.waitFor(() => {
    expect(wrapper.findComponent(AdminUsersView).exists()).toBe(true)
    expect(wrapper.find('[data-user-row="us_linxia"]').exists()).toBe(true)
  })
  return { wrapper, router }
}

describe('AdminUsersView 账号管理与停用处置（P-25 / P-26）', () => {
  it('支持按姓名/账号名搜索与启用/停用状态筛选', async () => {
    const { wrapper } = await mountAdminUsers()

    // 初始展示全部 4 个账号
    expect(wrapper.find('[data-user-row="us_linxia"]').exists()).toBe(true)
    expect(wrapper.find('[data-user-row="us_zhouning"]').exists()).toBe(true)

    // 仅看已停用账号
    await wrapper.find('[data-status-filter="disabled"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-user-row="us_linxia"]').exists()).toBe(false)
      expect(wrapper.find('[data-user-row="us_zhouning"]').exists()).toBe(true)
    })

    // 切回全部状态并按关键词搜索
    await wrapper.find('[data-status-filter="all"]').trigger('click')
    await wrapper.find('[data-users-search]').setValue('linxia')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-user-row="us_linxia"]').exists()).toBe(true)
      expect(wrapper.find('[data-user-row="us_zhouning"]').exists()).toBe(false)
    })
  })

  it('停用账号后提示名下资产与有效链接数，并可展开逐条撤销停用账号的有效链接', async () => {
    const { wrapper } = await mountAdminUsers()

    // 点击停用林夏
    await wrapper.find('[data-disable-user="us_linxia"]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('停用仅阻止登录')
      expect(document.body.textContent).toContain('3 个看板')
      expect(document.body.textContent).toContain('2 条有效分享链接将继续保持可用')
    })

    const confirmDisableBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认停用'),
    )
    expect(confirmDisableBtn).toBeTruthy()
    confirmDisableBtn!.click()

    // 停用后出现资产提醒横幅，并自动展开名下有效链接面板
    await vi.waitFor(() => {
      expect(wrapper.find('[data-disabled-summary-banner]').exists()).toBe(true)
      expect(wrapper.find('[data-user-shares-panel="us_linxia"]').exists()).toBe(true)
      expect(wrapper.find('[data-revoke-share="sh_sales_q4"]').exists()).toBe(true)
    })

    expect(wrapper.find('[data-disabled-summary-banner]').text()).toContain('2 条有效链接')

    // 逐条撤销其中一条有效分享链接后，该链接变为永久失效并移出有效链接列表
    await wrapper.find('[data-revoke-share="sh_sales_q4"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-revoke-share="sh_sales_q4"]').exists()).toBe(false)
      expect(wrapper.find('[data-user-share-item="sh_sales_q4"]').exists()).toBe(false)
    })
  })

  it('停用唯一启用的管理员时在确认弹窗内展示 409 冲突提示', async () => {
    const { wrapper } = await mountAdminUsers()

    await wrapper.find('[data-disable-user="us_admin"]').trigger('click')
    const confirmBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认停用'),
    )
    confirmBtn!.click()

    await vi.waitFor(() => {
      const err = document.body.querySelector('[data-disable-error]')
      expect(err).not.toBeNull()
      expect(err!.textContent).toContain('至少需要保留一名启用中的管理员')
    })
  })

  it('切换到治理审计页签展示只读审计列表并支持游标分页加载更多', async () => {
    server.use(
      http.get('/api/v1/admin/audit-logs', ({ request }) => {
        const cursor = new URL(request.url).searchParams.get('cursor')
        if (!cursor) {
          return HttpResponse.json<Schemas['Page_AuditLogItem_']>({
            items: [
              {
                id: 'au_page1',
                occurred_at: '2026-12-27T09:00:00+08:00',
                actor: { kind: 'user', id: 'us_admin', name: '系统管理员' },
                action: 'user.disable',
                action_label: '停用账号',
                target: { kind: 'user', id: 'us_zhouning', name: '周宁 (zhouning)' },
                result: 'succeeded',
                reason: '仅阻止登录，原有分享不受影响',
              },
            ],
            next_cursor: 'cur_2',
          })
        }
        return HttpResponse.json<Schemas['Page_AuditLogItem_']>({
          items: [
            {
              id: 'au_page2',
              occurred_at: '2026-12-26T12:00:00+08:00',
              actor: { kind: 'user', id: 'us_admin', name: '系统管理员' },
              action: 'source.maintenance',
              action_label: '数据源进入维护',
              target: { kind: 'source', id: 'sr_ms_paused', name: '财务总账' },
              result: 'failed',
              reason: '来源尚在配置中',
            },
          ],
          next_cursor: null,
        })
      }),
    )

    const { wrapper } = await mountAdminUsers()
    await wrapper.find('[data-users-tab="audit"]').trigger('click')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-audit-row="au_page1"]').exists()).toBe(true)
    })

    const firstRow = wrapper.find('[data-audit-row="au_page1"]')
    expect(firstRow.text()).toContain('停用账号')
    expect(firstRow.text()).toContain('系统管理员')
    expect(firstRow.text()).toContain('成功')

    // 点击「加载更多」追加下一页审计日志
    const loadMoreBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('加载更多'))
    expect(loadMoreBtn).toBeTruthy()
    await loadMoreBtn!.trigger('click')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-audit-row="au_page2"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-audit-row="au_page2"]').text()).toContain('数据源进入维护')
    expect(wrapper.find('[data-audit-row="au_page2"]').text()).toContain('失败')
  })
})
