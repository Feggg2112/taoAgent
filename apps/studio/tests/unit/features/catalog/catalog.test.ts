/** 业务端数据源与只读全局关系图（P-18）及管理端数据源配置台（P-23）单元测试。 */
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
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import AdminSourceConsoleView from '@/features/catalog/AdminSourceConsoleView.vue'
import BusinessSourcesView from '@/features/catalog/BusinessSourcesView.vue'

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

async function mountRoute(user: string, initialPath: string) {
  setMockUser(user)
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push(initialPath)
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
  return { wrapper, router }
}

describe('BusinessSourcesView 业务端只读表结构与全局关系图（P-18）', () => {
  it('支持表名原位展开/收起字段（真实表名为主、中文释义为辅、标出主键/外键/AI不可用/未就绪）', async () => {
    // 补充一张未就绪的孤立表 stores，以及一个 AI 不可用字段，覆盖完整边界
    const pgSource = mockState.platformSources.find((s) => s.detail.id === 'sr_pg_sales')!
    pgSource.tables[0]!.fields[1]!.ai_visible = false
    pgSource.tables.push({
      id: 'tb_stores',
      name: '门店表',
      physical_schema: 'public',
      physical_name: 'stores',
      comment: '独立门店字典',
      row_meaning: '每行一家门店',
      is_open: true,
      allow_detail: true,
      allow_sampling: false,
      ai_visible: false,
      ready: false,
      is_missing: false,
      fields: [
        {
          id: 'fd_store_id',
          name: '门店编码',
          physical_name: 'store_code',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: 'primary',
          comment: null,
          is_open: true,
          ai_visible: false,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
      ],
    })

    const { wrapper } = await mountRoute('linxia', '/sources')

    await vi.waitFor(() => {
      expect(wrapper.findComponent(BusinessSourcesView).exists()).toBe(true)
      expect(wrapper.find('[data-catalog-table="tb_orders"]').exists()).toBe(true)
    })

    // 左侧展示平台授权来源与个人文件
    expect(wrapper.find('[data-source-item="sr_pg_sales"]').exists()).toBe(true)
    expect(wrapper.find('[data-source-item="sr_my_q4_csv"]').exists()).toBe(true)

    // 表列表真实表名为主（含 schema）、中文为辅，未就绪表显示徽标
    const ordersRow = wrapper.find('[data-catalog-table="tb_orders"]')
    expect(ordersRow.text()).toContain('public.orders')
    expect(ordersRow.text()).toContain('订单表')
    expect(wrapper.find('[data-catalog-table="tb_stores"]').find('[data-table-unready]').exists()).toBe(
      true,
    )

    // 默认折叠，点击原位展开字段，再点击收起
    expect(wrapper.find('[data-table-fields="tb_orders"]').exists()).toBe(false)
    await wrapper.find('[data-toggle-table="tb_orders"]').trigger('click')
    const fieldsPanel = wrapper.find('[data-table-fields="tb_orders"]')
    expect(fieldsPanel.exists()).toBe(true)
    expect(fieldsPanel.text()).toContain('order_id')
    expect(fieldsPanel.text()).toContain('主键')
    expect(fieldsPanel.text()).toContain('AI 不可用')

    await wrapper.find('[data-toggle-table="tb_orders"]').trigger('click')
    expect(wrapper.find('[data-table-fields="tb_orders"]').exists()).toBe(false)
  })

  it('不先选表即可切到只读全局关系图，展示全部表（含孤立表）、字段连线并支持缩放重置', async () => {
    const pgSource = mockState.platformSources.find((s) => s.detail.id === 'sr_pg_sales')!
    pgSource.tables.push({
      id: 'tb_stores',
      name: '门店表',
      physical_schema: 'public',
      physical_name: 'stores',
      comment: null,
      row_meaning: null,
      is_open: true,
      allow_detail: false,
      allow_sampling: false,
      ai_visible: true,
      ready: true,
      is_missing: false,
      fields: [
        {
          id: 'fd_store_id',
          name: '门店号',
          physical_name: 'store_id',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: 'primary',
          comment: null,
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
      ],
    })

    const { wrapper } = await mountRoute('linxia', '/sources')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-catalog-view="graph"]').exists()).toBe(true)
    })

    await wrapper.find('[data-catalog-view="graph"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-relation-graph]').exists()).toBe(true)
    })

    // 全部三张表（两张关联表 + 一张孤立表 stores）均同屏渲染
    expect(wrapper.find('[data-graph-node="tb_orders"]').attributes('data-graph-isolated')).toBe(
      'false',
    )
    expect(wrapper.find('[data-graph-node="tb_refunds"]').attributes('data-graph-isolated')).toBe(
      'false',
    )
    expect(wrapper.find('[data-graph-node="tb_stores"]').attributes('data-graph-isolated')).toBe(
      'true',
    )

    // 已确认关系连线标注基数与来历
    const edgeLabel = wrapper.find('[data-graph-edge-label="rl_refund_order"]')
    expect(edgeLabel.exists()).toBe(true)
    expect(edgeLabel.text()).toContain('N:1')
    expect(edgeLabel.text()).toContain('声明')

    // 缩放与重置视图
    expect(wrapper.find('[data-graph-zoom]').text()).toBe('100%')
    await wrapper.find('[data-graph-zoom-in]').trigger('click')
    expect(wrapper.find('[data-graph-zoom]').text()).toBe('115%')
    await wrapper.find('[data-graph-reset]').trigger('click')
    expect(wrapper.find('[data-graph-zoom]').text()).toBe('100%')
  })

  it('无可用来源的新注册用户展示清晰空态与个人文件入口', async () => {
    const { wrapper } = await mountRoute('zhaoming', '/sources')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-no-sources-empty]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-no-sources-empty]').text()).toContain('还没有可用的数据源')
    expect(wrapper.find('[data-no-sources-empty]').text()).toContain('上传个人文件')
  })
})

describe('AdminSourceConsoleView 数据源配置台（P-23）', () => {
  it('授权与开放范围支持 dry_run 预览（含扣下注释与失效分享数）、范围扩大确认勾选及 If-Match 正式提交', async () => {
    // 将一张表的字段初始 AI 可见设为 false，测试扩大 AI 范围触发勾选门禁
    const pgSource = mockState.platformSources.find((s) => s.detail.id === 'sr_pg_sales')!
    pgSource.tables[1]!.ai_visible = false
    pgSource.tables[1]!.fields.forEach((f) => {
      f.ai_visible = false
    })

    const receivedCalls: { dryRun: boolean; ack: boolean; ifMatch: string | null }[] = []
    server.use(
      http.put('/api/v1/admin/sources/:id/access-policy', async ({ request }) => {
        const body = (await request.json()) as Schemas['AccessPolicyUpdate']
        receivedCalls.push({
          dryRun: body.dry_run,
          ack: body.ai_disclosure_acknowledged,
          ifMatch: request.headers.get('If-Match'),
        })
        if (body.dry_run) {
          const preview: Schemas['AccessPolicyPreview'] = {
            will_send: [
              {
                table: '退款表',
                physical_name: 'refunds',
                fields: [
                  {
                    name: '退款金额',
                    physical_name: 'refund_amount',
                    type: 'decimal',
                    comment: null,
                  },
                ],
              },
            ],
            held_back: [
              {
                table: '订单表',
                field: '实付金额',
                reason: '注释中提及未授权字段，注释已扣下不外发',
              },
            ],
            revoked_users: [{ user_id: 'us_zhouning', shares_ending: 1 }],
          }
          return HttpResponse.json<Schemas['AccessPolicyPreview'] | Schemas['AccessPolicyApplied']>(
            preview,
          )
        }
        const applied: Schemas['AccessPolicyApplied'] = {
          unready_tables: [{ table_id: 'tb_stores', name: '门店表' }],
          unusable_relations: [
            {
              relation_id: 'rl_refund_order',
              from_table: 'refunds',
              to_table: 'orders',
              closed_field_ids: ['fd_refund_order_id'],
            },
          ],
        }
        return HttpResponse.json<Schemas['AccessPolicyPreview'] | Schemas['AccessPolicyApplied']>(
          applied,
          { headers: { ETag: '"4"' } },
        )
      }),
    )

    const { wrapper } = await mountRoute('admin', '/admin/sources/sr_pg_sales')

    await vi.waitFor(() => {
      expect(wrapper.findComponent(AdminSourceConsoleView).exists()).toBe(true)
      expect(wrapper.find('[data-console-tab="policy"]').exists()).toBe(true)
    })

    // 切换到「授权与开放范围」页签
    await wrapper.find('[data-console-tab="policy"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-admin-access-policy-tab]').exists()).toBe(true)
    })

    // 展示已停用账号周宁及其名下有效链接数提醒
    const disabledGrant = wrapper.find('[data-grant-user="us_zhouning"]')
    expect(disabledGrant.text()).toContain('已停用')
    expect(disabledGrant.text()).toContain('有效链接 1 条')

    // 点击「一键同步业务可见到允许 AI 使用」扩大 AI 范围
    await wrapper.find('[data-sync-business-to-ai]').trigger('click')

    // 点击「预览并保存生效」触发 dry_run: true
    await wrapper.find('[data-preview-access-policy]').trigger('click')

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-access-policy-preview-dialog]')).not.toBeNull()
    })

    // 核对预览内容：will_send、held_back 与 revoked_users
    expect(document.body.querySelector('[data-preview-will-send]')?.textContent).toContain(
      'refund_amount',
    )
    expect(document.body.querySelector('[data-preview-held-back]')?.textContent).toContain(
      '注释中提及未授权字段',
    )
    expect(document.body.querySelector('[data-preview-revoked-users]')?.textContent).toContain(
      '1 条分享永久失效',
    )

    // 范围扩大时确认按钮必须先勾选 ai_disclosure_acknowledged 才解锁
    const confirmBtn = document.body.querySelector(
      '[data-confirm-access-policy]',
    ) as HTMLButtonElement
    expect(confirmBtn.disabled).toBe(true)

    const ackCheckbox = document.body.querySelector(
      '[data-ai-disclosure-checkbox] button[role="checkbox"]',
    ) as HTMLButtonElement
    ackCheckbox.click()

    await vi.waitFor(() => {
      expect(confirmBtn.disabled).toBe(false)
    })

    confirmBtn.click()

    await vi.waitFor(() => {
      expect(receivedCalls.length).toBe(2)
      expect(wrapper.find('[data-policy-applied-warnings]').exists()).toBe(true)
    })

    expect(receivedCalls[0]).toEqual({ dryRun: true, ack: false, ifMatch: '"3"' })
    expect(receivedCalls[1]).toEqual({ dryRun: false, ack: true, ifMatch: '"3"' })
    expect(wrapper.find('[data-policy-applied-warnings]').text()).toContain('门店表')
    expect(wrapper.find('[data-policy-applied-warnings]').text()).toContain('refunds → orders')
  })

  it('业务标识与关系页签支持一键确认无疑点关系与受限验证示例键展示', async () => {
    server.use(
      http.get('/api/v1/admin/tables/:id/business-keys', () =>
        HttpResponse.json<Schemas['Page_BusinessKeyDetail_']>({ items: [], next_cursor: null }),
      ),
      http.post('/api/v1/admin/sources/:id/relations/confirm-verified', () =>
        HttpResponse.json<Schemas['RelationsConfirmed']>({
          confirmed_ids: ['rl_refund_order'],
          remaining: 0,
        }),
      ),
      http.post('/api/v1/admin/relations/:id/probe', () =>
        HttpResponse.json<Schemas['RelationProbeResult']>({
          types_match: true,
          target_unique: true,
          from_rows: 100,
          matched_rows: 98,
          null_keys: 0,
          samples: [
            { from: 'ORD-1001', to: 'ORD-1001' },
            { from: 'ORD-1002', to: 'ORD-1002' },
          ],
        }),
      ),
    )

    const { wrapper } = await mountRoute('admin', '/admin/sources/sr_pg_sales')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-console-tab="relations"]').exists()).toBe(true)
    })

    await wrapper.find('[data-console-tab="relations"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-admin-relations-tab]').exists()).toBe(true)
    })

    await wrapper.find('[data-confirm-verified-relations]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-confirm-verified-result]').text()).toContain('已一次确认 1 条无疑点关系')
    })

    await wrapper.find('[data-probe-relation="rl_refund_order"]').trigger('click')
    await vi.waitFor(() => {
      const probeBox = wrapper.find('[data-probe-result="rl_refund_order"]')
      expect(probeBox.exists()).toBe(true)
      expect(probeBox.text()).toContain('98.0%')
      expect(probeBox.text()).toContain('ORD-1001 → ORD-1001')
    })
  })
})
