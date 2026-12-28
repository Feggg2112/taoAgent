/** 平台数据源管理（P-21）与新建连接测试（P-22）单元测试。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { http, HttpResponse } from 'msw'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import { mockState, resetMockState, setMockUser } from '@/mocks/data'
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import AdminSourcesView from '@/features/sources/AdminSourcesView.vue'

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

async function mountAdminSources() {
  setMockUser('admin')
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/admin/sources')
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
    expect(wrapper.findComponent(AdminSourcesView).exists()).toBe(true)
    expect(wrapper.find('[data-source-row="sr_pg_sales"]').exists()).toBe(true)
  })
  return { wrapper, router }
}

describe('AdminSourcesView 平台数据源管理（P-21）', () => {
  it('展示平台数据源核心治理列与业务待办横幅，并可跳转配置台', async () => {
    const { wrapper } = await mountAdminSources()

    const pgRow = wrapper.find('[data-source-row="sr_pg_sales"]')
    expect(pgRow.text()).toContain('销售订单库')
    expect(pgRow.text()).toContain('PostgreSQL')
    expect(pgRow.text()).toContain('可用')
    expect(pgRow.text()).toContain('0 / 4')
    expect(pgRow.text()).toContain('事务一致读')

    const msRow = wrapper.find('[data-source-row="sr_ms_paused"]')
    expect(msRow.text()).toContain('财务总账（维护中）')
    expect(msRow.text()).toContain('SQL Server')
    expect(msRow.text()).toContain('维护中')
    expect(msRow.text()).toContain('实时最新')

    expect(wrapper.find('[data-open-requests-banner]').text()).toContain('#101')
    expect(wrapper.find('[data-config-source="sr_pg_sales"]').attributes('href')).toBe(
      '/admin/sources/sr_pg_sales',
    )
  })

  it('进入维护前展示 GET /impact 受影响看板/版本/分享数，确认后切为维护中', async () => {
    let maintenanceCalled = false
    server.use(
      http.get('/api/v1/admin/sources/:id/impact', () =>
        HttpResponse.json<Schemas['SourceImpact']>({ boards: 3, versions: 5, shares: 2 }),
      ),
      http.post('/api/v1/admin/sources/:id/maintenance', ({ params }) => {
        maintenanceCalled = true
        const target = mockState.platformSources.find((s) => s.detail.id === String(params.id))
        if (target) target.detail.status = 'maintenance'
        return HttpResponse.json(target?.detail)
      }),
    )

    const { wrapper } = await mountAdminSources()
    await wrapper.find('[data-maintain-source="sr_pg_sales"]').trigger('click')

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('3 个看板将暂停取数与对话')
      expect(document.body.textContent).toContain('5 个已保存版本将暂停实时查询')
      expect(document.body.textContent).toContain('2 条只读分享将进入维护暂停页')
    })

    const confirmBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认进入维护'),
    )
    expect(confirmBtn).toBeTruthy()
    confirmBtn!.click()

    await vi.waitFor(() => {
      expect(maintenanceCalled).toBe(true)
      expect(wrapper.find('[data-source-row="sr_pg_sales"]').text()).toContain('维护中')
    })
  })

  it('删除仍被引用的平台数据源时展示服务端保护报错并留在弹窗内', async () => {
    server.use(
      http.get('/api/v1/admin/sources/:id/impact', () =>
        HttpResponse.json<Schemas['SourceImpact']>({ boards: 2, versions: 2, shares: 1 }),
      ),
      http.delete('/api/v1/admin/sources/:id', () =>
        problemResponse('STATE_CONFLICT', '仍有 2 个看板引用该数据源，无法删除'),
      ),
    )

    const { wrapper } = await mountAdminSources()
    await wrapper.find('[data-delete-source="sr_pg_sales"]').trigger('click')

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('仍有 2 个看板引用该数据源')
    })

    const deleteBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认删除'),
    )
    deleteBtn!.click()

    await vi.waitFor(() => {
      const errorBox = document.body.querySelector('[data-delete-error]')
      expect(errorBox).not.toBeNull()
      expect(errorBox!.textContent).toContain('仍有 2 个看板引用该数据源，无法删除')
    })
  })
})

describe('SourceCreateDialog 新建来源与连接测试（P-22）', () => {
  it('创建数据库来源携带 Idempotency-Key，支持展示可写账号阻断、只读 live 提示与触发读取结构', async () => {
    let capturedIdempotencyKey: string | null = null
    let testCallCount = 0

    server.use(
      http.post('/api/v1/admin/sources', async ({ request }) => {
        capturedIdempotencyKey = request.headers.get('Idempotency-Key')
        const body = (await request.json()) as Schemas['DatabaseSourceCreate']
        const detail: Schemas['AdminSourceDetail'] = {
          id: 'sr_my_orders_new',
          name: body.name,
          kind: body.kind,
          status: 'draft',
          open_tables: 0,
          granted_users: 0,
          ai_enabled: false,
          max_concurrency: body.max_concurrency,
          queued: 0,
          pending_relations: 0,
          open_requests: 0,
          read_consistency: 'unknown',
          current_file: null,
          latest_file: null,
          timezone: body.timezone,
          timeout_ms: 15_000,
          model_data_level: 'none',
          connection: {
            host: body.connection.host,
            port: body.connection.port,
            database_name: body.connection.database_name,
            schema_names: body.connection.schema_names ?? [],
            username: body.connection.username,
            tls_mode: body.connection.tls_mode,
            password_set: true,
            server_version: null,
            read_only: null,
            consistency: 'unknown',
            checked_at: null,
            check_code: null,
          },
          current_structure: null,
          pending_structure: null,
          grants: [],
        }
        mockState.platformSources.push({
          detail,
          revision: 1,
          tables: [],
          relations: [],
          grantedUserIds: [],
        })
        return HttpResponse.json(detail, { status: 201 })
      }),
      http.post('/api/v1/admin/sources/:id/connection-tests', () => {
        testCallCount += 1
        if (testCallCount === 1) {
          return HttpResponse.json<Schemas['ConnectionTestResult']>({
            ok: false,
            server_version: 'MySQL 8.0.36',
            read_only: false,
            consistency: 'transaction',
            warnings: [],
            code: 'NOT_READ_ONLY',
            detail: '检测到该账号拥有 INSERT/UPDATE 权限',
          })
        }
        return HttpResponse.json<Schemas['ConnectionTestResult']>({
          ok: true,
          server_version: 'Doris 2.1.4',
          read_only: true,
          consistency: 'live',
          warnings: ['未开启快照一致读，将按查询时最新数据计算'],
          code: null,
          detail: null,
        })
      }),
      http.post('/api/v1/admin/sources/:id/introspections', () =>
        HttpResponse.json<Schemas['TaskRef']>({ task_id: 'tk_introspect_99' }, { status: 202 }),
      ),
    )

    const { wrapper } = await mountAdminSources()
    await wrapper.find('[data-open-create-source]').trigger('click')

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-source-create-dialog]')).not.toBeNull()
    })

    // 切选 MySQL（自动填默认端口 3306）
    const mysqlBtn = document.body.querySelector('[data-db-kind="mysql"]') as HTMLButtonElement
    mysqlBtn.click()

    const setInputValue = (selector: string, val: string) => {
      const el = document.body.querySelector(selector) as HTMLInputElement
      el.value = val
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    setInputValue('input[name="name"]', '华南订单只读库')
    setInputValue('input[name="host"]', 'mysql-ro.internal')
    setInputValue('input[name="database_name"]', 'south_sales')
    setInputValue('input[name="username"]', 'ro_analyst')
    setInputValue('input[name="password"]', 'SecretPass99')

    const form = document.body.querySelector('[data-source-create-form]') as HTMLFormElement
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-source-created-panel]')).not.toBeNull()
    })
    expect(capturedIdempotencyKey).toBeTruthy()

    // 第一次测试连接：可写账号被阻断并清晰说明
    const testBtn = document.body.querySelector('[data-post-create-test]') as HTMLButtonElement
    testBtn.click()
    await vi.waitFor(() => {
      const result = document.body.querySelector('[data-connection-test-result]')
      expect(result).not.toBeNull()
      expect(result!.textContent).toContain('MySQL 8.0.36')
      expect(result!.textContent).toContain('可写账号')
      expect(document.body.querySelector('[data-writable-blocked]')).not.toBeNull()
    })

    // 第二次测试连接：只读账号 + live 模式告警
    testBtn.click()
    await vi.waitFor(() => {
      const result = document.body.querySelector('[data-connection-test-result]')
      expect(result!.textContent).toContain('Doris 2.1.4')
      expect(result!.textContent).toContain('测试通过')
      expect(result!.textContent).toContain('未开启快照一致读')
    })

    // 触发读取结构并展示任务编号
    const introBtn = document.body.querySelector('[data-post-create-introspect]') as HTMLButtonElement
    introBtn.click()
    await vi.waitFor(() => {
      const taskNotice = document.body.querySelector('[data-introspect-task]')
      expect(taskNotice).not.toBeNull()
      expect(taskNotice!.textContent).toContain('tk_introspect_99')
    })
  })
})
