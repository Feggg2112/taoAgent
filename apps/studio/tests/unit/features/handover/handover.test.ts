/**
 * 一键资产交接与交接历史（P-26 / P-27）单元测试。
 *
 * 覆盖：
 * - `HandoverDialog` dry_run 预览（转交数量、新增授权、重名文件改名清单、各状态分享链接数与不改动强调）；
 * - 普通账号隐藏管理员身份复选框，唯一启用管理员返回 `admin_role_required: true` 时强制勾选；
 * - 确认提交携带 `If-Match`（预览 `ETag`）与 `Idempotency-Key`，中途失败 `HANDOVER_FAILED` 保留同一幂等键一键重试并成功展示实际数量；
 * - `HandoversView` 展示 `GET /api/v1/admin/users/:id/handovers` 转出/转入明细清单（看板、个人文件、数据源与会话数）。
 */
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
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import HandoverDialog from '@/features/handover/HandoverDialog.vue'
import HandoversView from '@/features/handover/HandoversView.vue'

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

describe('HandoverDialog 预览、admin_role_required 与同幂等键重试（P-27）', () => {
  it('展示 dry_run 预览清单，携带 If-Match 与 Idempotency-Key 提交，失败 HANDOVER_FAILED 重试沿用同一幂等键', async () => {
    setMockUser('admin')
    const confirmCalls: { ifMatch: string | null; idempotencyKey: string | null }[] = []

    server.use(
      http.post('/api/v1/admin/users/us_zhouning/handover', async ({ request }) => {
        const body = (await request.json()) as Schemas['HandoverRequest']
        if (body.dry_run) {
          const preview: Schemas['HandoverPreview'] = {
            from: { id: 'us_zhouning', name: '周宁', is_active: false },
            to: { id: body.to_user_id, name: '林夏', is_active: true },
            moves: {
              boards: 6,
              archived_boards: 2,
              conversations: 8,
              admin_conversations: 0,
              personal_files: 3,
              source_grants: 2,
            },
            grants_added: ['销售订单库', '财务总账'],
            files_renamed: [{ from: '台账', to: '台账（来自周宁）' }],
            shares: { ok: 3, paused: 1, detached: 0, ended: 2 },
            admin_role_available: false,
            admin_role_required: false,
            admin_conversations_readable: false,
          }
          return HttpResponse.json(preview, { headers: { ETag: '"ho_etag_v9"' } })
        }

        confirmCalls.push({
          ifMatch: request.headers.get('If-Match'),
          idempotencyKey: request.headers.get('Idempotency-Key'),
        })

        // 第一次提交模拟中途失败整体回退
        if (confirmCalls.length === 1) {
          return problemResponse('HANDOVER_FAILED', '模拟数据库锁超时，事务已整体回退')
        }

        const result: Schemas['HandoverResult'] = {
          handover_id: 'ho_20261227_01',
          moves: {
            boards: 6,
            archived_boards: 2,
            conversations: 8,
            admin_conversations: 0,
            personal_files: 3,
            source_grants: 2,
          },
        }
        return HttpResponse.json(result, { status: 201 })
      }),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(HandoverDialog, {
      props: {
        inline: true,
        sourceUser: {
          id: 'us_zhouning',
          display_name: '周宁',
          login_name: 'zhouning',
          role: 'member',
          is_active: false,
        },
      },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    // 等待候选启用中接收人加载完毕
    await vi.waitFor(() => {
      expect(wrapper.find('[data-handover-receiver-select] option[value="us_linxia"]').exists()).toBe(
        true,
      )
    })
    // 停用账号与原账号不会出现在接收人下拉框中
    expect(wrapper.find('[data-handover-receiver-select] option[value="us_zhouning"]').exists()).toBe(
      false,
    )

    // 选择林夏 -> 触发 dry_run 预览
    await wrapper.find('[data-handover-receiver-select]').setValue('us_linxia')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-handover-preview]').exists()).toBe(true)
    })

    // 校验 6 项转交数量、新增授权、重名改名与不改变链接强调
    expect(wrapper.find('[data-move-boards]').text()).toContain('6')
    expect(wrapper.find('[data-move-boards]').text()).toContain('2')
    expect(wrapper.find('[data-grants-added]').text()).toContain('销售订单库')
    expect(wrapper.find('[data-files-renamed]').text()).toContain('台账（来自周宁）')
    expect(wrapper.find('[data-move-shares]').text()).toContain('交接不改变链接状态与地址')
    expect(wrapper.find('[data-move-shares]').text()).toContain('有效 3')
    // 普通账号不显示管理员身份复选框
    expect(wrapper.find('[data-admin-role-box]').exists()).toBe(false)

    // 第一次确认提交 -> HANDOVER_FAILED
    await wrapper.find('[data-handover-confirm-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-handover-submit-error]').text()).toContain('没有任何内容被转交')
      expect(wrapper.find('[data-handover-retry-btn]').exists()).toBe(true)
    })

    // 点击使用同一幂等键一键重试 -> 成功返回 201 并展示实际数量
    await wrapper.find('[data-handover-retry-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-handover-success]').exists()).toBe(true)
      expect(wrapper.find('[data-handover-success]').text()).toContain('ho_20261227_01')
    })

    // 严格校验两次确认提交都携带预览 ETag 且沿用完全相同的 Idempotency-Key
    expect(confirmCalls).toHaveLength(2)
    expect(confirmCalls[0]!.ifMatch).toBe('"ho_etag_v9"')
    expect(confirmCalls[1]!.ifMatch).toBe('"ho_etag_v9"')
    expect(confirmCalls[0]!.idempotencyKey).toBeTruthy()
    expect(confirmCalls[1]!.idempotencyKey).toBe(confirmCalls[0]!.idempotencyKey)
  })

  it('原账号为唯一启用管理员（admin_role_required=true）时强制勾选管理员身份复选框后才允许确认', async () => {
    setMockUser('admin')
    let lastWithAdmin = false

    server.use(
      http.post<never, never, Schemas['HandoverPreview'] | Schemas['HandoverResult']>(
        '/api/v1/admin/users/us_admin/handover',
        async ({ request }) => {
          const body = (await request.json()) as Schemas['HandoverRequest']
          lastWithAdmin = body.with_admin
          if (body.dry_run) {
            return HttpResponse.json(
              {
                from: { id: 'us_admin', name: '系统管理员', is_active: true },
                to: { id: body.to_user_id, name: '林夏', is_active: true },
                moves: {
                  boards: 1,
                  archived_boards: 0,
                  conversations: 2,
                  admin_conversations: 1,
                  personal_files: 0,
                  source_grants: 1,
                },
                grants_added: [],
                files_renamed: [],
                shares: { ok: 0, paused: 0, detached: 0, ended: 0 },
                admin_role_available: true,
                admin_role_required: true,
                admin_conversations_readable: body.with_admin,
              },
              { headers: { ETag: '"ho_admin_1"' } },
            )
          }
          return HttpResponse.json(
            {
              handover_id: 'ho_admin_done',
              moves: {
                boards: 1,
                archived_boards: 0,
                conversations: 2,
                admin_conversations: 1,
                personal_files: 0,
                source_grants: 1,
              },
            },
            { status: 201 },
          )
        },
      ),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(HandoverDialog, {
      props: {
        inline: true,
        sourceUser: {
          id: 'us_admin',
          display_name: '系统管理员',
          login_name: 'admin',
          role: 'admin',
          is_active: true,
        },
      },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    await vi.waitFor(() => {
      expect(wrapper.find('[data-handover-receiver-select] option[value="us_linxia"]').exists()).toBe(
        true,
      )
    })

    await wrapper.find('[data-handover-receiver-select]').setValue('us_linxia')

    // 未勾选时：显示必选提示且确认按钮禁用
    await vi.waitFor(() => {
      expect(wrapper.find('[data-admin-role-required-hint]').exists()).toBe(true)
    })
    expect((wrapper.find('[data-handover-confirm-btn]').element as HTMLButtonElement).disabled).toBe(
      true,
    )

    // 勾选「同时转交平台管理员身份」后，预览刷新并解锁确认按钮
    await wrapper.find('[data-with-admin-checkbox]').trigger('click')
    await vi.waitFor(() => {
      expect(lastWithAdmin).toBe(true)
      expect(
        (wrapper.find('[data-handover-confirm-btn]').element as HTMLButtonElement).disabled,
      ).toBe(false)
    })
  })
})

describe('HandoversView 账号详情与转出/转入交接记录清单（P-26 / P-27）', () => {
  it('渲染交接记录中的看板、个人文件、来源名称清单与会话数量，方便人工核对', async () => {
    setMockUser('admin')

    server.use(
      http.get('/api/v1/admin/users/us_zhouning/handovers', () =>
        HttpResponse.json<Schemas['Page_HandoverRecord_']>({
          items: [
            {
              handover_id: 'ho_hist_01',
              direction: 'out',
              from: { id: 'us_zhouning', name: '周宁', is_active: false },
              to: { id: 'us_linxia', name: '林夏', is_active: true },
              requested_by: { id: 'us_admin', name: '系统管理员' },
              with_admin: false,
              created_at: '2026-12-27T11:30:00+08:00',
              items: {
                boards: [{ id: 'bd_sales_q4', name: 'Q4 区域销售复盘' }],
                personal_files: [{ id: 'sr_my_ledger', name: '台账（来自周宁）' }],
                sources: [{ id: 'sr_pg_sales', name: '销售订单库' }],
                conversations: 5,
              },
            },
          ],
          next_cursor: null,
        }),
      ),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/admin/users/us_zhouning')
    await router.isReady()

    const wrapper = mount(
      { template: '<RouterView />' },
      {
        attachTo: document.body,
        global: { plugins: [pinia, [VueQueryPlugin, { queryClient }], router] },
      },
    )
    mounted = wrapper

    await vi.waitFor(() => {
      expect(wrapper.findComponent(HandoversView).exists()).toBe(true)
      expect(wrapper.find('[data-handover-record="ho_hist_01"]').exists()).toBe(true)
    })

    const recordText = wrapper.find('[data-handover-record="ho_hist_01"]').text()
    expect(recordText).toContain('转出')
    expect(recordText).toContain('周宁 → 林夏')
    expect(recordText).toContain('Q4 区域销售复盘')
    expect(recordText).toContain('台账（来自周宁）')
    expect(recordText).toContain('销售订单库')
    expect(recordText).toContain('5 个会话')
  })
})
