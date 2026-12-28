/* eslint-disable vue/one-component-per-file */
/** 分享浮层、我的分享（P-19）与访客只读分享页（P-20）单元测试。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { http, HttpResponse } from 'msw'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import { mockState, resetMockState, setMockUser } from '@/mocks/data'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import ShareDialog from '@/features/sharing/ShareDialog.vue'

// 替身渲染器：记录传入 props 并提供触发途中 SHARE_ENDED 的测试钩子
vi.mock('@/renderer', () => ({
  BoardRenderer: defineComponent({
    name: 'BoardRenderer',
    props: {
      context: { type: Object, required: true },
      page: { type: Object, required: true },
      interaction: { type: Object, required: true },
      calibers: { type: Array, default: () => [] },
      readonlyGuest: { type: Boolean, default: false },
      onPageError: { type: Function, default: undefined },
    },
    setup(props) {
      return () =>
        h(
          'div',
          {
            'data-mock-guest-renderer': 'true',
            'data-readonly-guest': String(props.readonlyGuest),
            'data-share-id': String(props.context.shareId ?? ''),
          },
          [
            h('span', '只读画布已渲染'),
            h(
              'button',
              {
                type: 'button',
                'data-trigger-share-ended': 'true',
                onClick: () => props.onPageError?.('SHARE_ENDED'),
              },
              '模拟中途失效',
            ),
          ],
        )
    },
  }),
  EvidenceDrawer: defineComponent({
    name: 'EvidenceDrawer',
    props: { executionId: { type: String, default: null }, open: { type: Boolean, default: false } },
    emits: ['update:open'],
    setup: () => () => null,
  }),
}))

let mounted: VueWrapper | null = null

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
  setActivePinia(createPinia())
  window.history.replaceState(null, '', '/')
})

afterEach(() => {
  mounted?.unmount()
  mounted = null
  vi.useRealTimers()
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
  document.body.innerHTML = ''
  window.history.replaceState(null, '', '/')
})

afterAll(() => {
  server.close()
})

async function mountRoute(initialPath: string) {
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

describe('ShareDialog 分享浮层（已有链接复制、更新范围、取消与新建）', () => {
  it('已有有效链接时支持带 Idempotency-Key 复制、dry_run 预览后带 If-Match 更新范围，以及取消后展示 previous 原因并重建', async () => {
    setMockUser('linxia')
    // 遵守单看板最多一条有效分享约束：把另一条维护态演示分享挂到其他看板
    const pausedDemo = mockState.shares.find((s) => s.item.share_id === 'sh_paused')
    if (pausedDemo) pausedDemo.item.board.id = 'bd_other_paused'
    let copyIdempotencyKey: string | null = null
    let createPayload: Record<string, unknown> | null = null
    const bindingCalls: Array<{ ifMatch: string | null; dry_run?: boolean; confirmed?: boolean }> = []

    server.use(
      http.post('/api/v1/boards/:boardId/share', async ({ request, params }) => {
        const key = request.headers.get('Idempotency-Key')
        const rawText = await request.text()
        const body = rawText ? (JSON.parse(rawText) as Record<string, unknown> | null) : null
        const existing = mockState.shares.find(
          (s) =>
            s.ownerId === 'us_linxia' &&
            s.item.board.id === String(params.boardId) &&
            s.item.state !== 'ended',
        )
        if (existing) {
          copyIdempotencyKey = key
          return HttpResponse.json({
            created: false,
            share_id: existing.item.share_id,
            url: `http://localhost:5180/s/${existing.item.share_id}#k=${existing.secret}`,
            expires_at: existing.item.expires_at,
            has_password: existing.item.has_password,
          })
        }
        createPayload = body
        const shareId = 'sh_new_created'
        mockState.shares.unshift({
          ownerId: 'us_linxia',
          secret: 'sec_new_created',
          password: null,
          theme: { accent: 'violet', mode: 'light' },
          calibers: [],
          item: {
            share_id: shareId,
            board: { id: 'bd_sales_q4', title: 'Q4 区域销售复盘', archived: false },
            version: { id: 'vr_sales_q4_v2', version_no: 2 },
            source: { id: 'sr_pg_sales', name: '销售订单库', kind: 'postgresql' },
            row_scope: [],
            allow_detail: Boolean(body?.allow_detail),
            has_password: Boolean(body?.password),
            state: 'ok',
            end_reason: null,
            created_at: new Date().toISOString(),
            expires_at: null,
            ended_at: null,
            revision: 1,
          },
        })
        return HttpResponse.json(
          {
            created: true,
            share_id: shareId,
            url: `http://localhost:5180/s/${shareId}#k=sec_new_created`,
            expires_at: null,
            has_password: Boolean(body?.password),
          },
          { status: 201 },
        )
      }),
      http.put('/api/v1/shares/:shareId/binding', async ({ request, params }) => {
        const body = (await request.json()) as {
          version_id: string
          allow_detail: boolean
          dry_run?: boolean
          confirmed?: boolean
        }
        bindingCalls.push({
          ifMatch: request.headers.get('If-Match'),
          dry_run: body.dry_run,
          confirmed: body.confirmed,
        })
        const share = mockState.shares.find((s) => s.item.share_id === String(params.shareId))!
        if (body.dry_run) {
          return HttpResponse.json({
            applied: false,
            share_id: share.item.share_id,
            revision: share.item.revision,
            added: {
              fields: [{ field_id: 'fd_order_paid', table_name: '订单表', name: '实付金额' }],
              widgets: [{ widget_id: 'wg_kpi_net', page_title: '区域销售总览', title: 'Q4 净实付总额' }],
              detail_tables: [{ table_id: 'tb_orders', name: '订单表' }],
            },
          })
        }
        share.item.allow_detail = body.allow_detail
        share.item.revision += 1
        return HttpResponse.json({
          applied: true,
          share_id: share.item.share_id,
          revision: share.item.revision,
          added: { fields: [], widgets: [], detail_tables: [] },
        })
      }),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    mounted = mount(ShareDialog, {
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

    // 已有有效链接态
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-share-mode="active"]')).not.toBeNull()
    })

    // 一键复制原链接
    document.body.querySelector<HTMLButtonElement>('[data-share-copy-btn]')!.click()
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-share-url-box]')?.textContent).toContain('#k=sec_sales_q4')
    })
    expect(copyIdempotencyKey).toBeTruthy()

    // 更新绑定范围：dry_run 预览 -> 确认提交
    document.body.querySelector<HTMLButtonElement>('[data-share-toggle-binding]')!.click()
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-share-binding-panel]')).not.toBeNull()
    })
    // 更新模式不出现密码与有效期输入框
    expect(document.body.querySelector('#share-create-password')).toBeNull()
    expect(document.body.querySelector('#share-create-expiry')).toBeNull()

    document.body.querySelector<HTMLButtonElement>('[data-share-binding-preview-btn]')!.click()
    await vi.waitFor(() => {
      const preview = document.body.querySelector('[data-share-binding-preview]')
      expect(preview?.textContent).toContain('订单表.实付金额')
      expect(preview?.textContent).toContain('Q4 净实付总额')
    })

    document.body.querySelector<HTMLButtonElement>('[data-share-binding-confirm-btn]')!.click()
    await vi.waitFor(() => {
      expect(bindingCalls).toHaveLength(2)
    })
    expect(bindingCalls[0]).toEqual({ ifMatch: '"1"', dry_run: true, confirmed: false })
    expect(bindingCalls[1]).toEqual({ ifMatch: '"1"', dry_run: false, confirmed: true })

    // 取消分享 -> 转为创建态并说明上一条失效原因
    document.body.querySelector<HTMLButtonElement>('[data-share-revoke-btn]')!.click()
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('确认取消分享')
    })
    const confirmRevokeBtn = Array.from(document.body.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('确认取消分享'),
    )!
    confirmRevokeBtn.click()

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-share-mode="create"]')).not.toBeNull()
      expect(document.body.querySelector('[data-share-previous-notice]')?.textContent).toContain(
        '已被主动取消分享',
      )
    })

    // 选择「不过期」，未勾选风险确认前提交按钮禁用
    const expirySelect = document.body.querySelector<HTMLSelectElement>('#share-create-expiry')!
    expect(expirySelect.value).toBe('7')
    expirySelect.value = 'never'
    expirySelect.dispatchEvent(new Event('change', { bubbles: true }))

    const createSubmitBtn = document.body.querySelector<HTMLButtonElement>('[data-share-create-submit]')!
    expect(createSubmitBtn.disabled).toBe(true)

    const riskCheckbox = document.body.querySelector<HTMLButtonElement>(
      '[data-share-risk-checkbox] [data-slot="checkbox"]',
    )!
    riskCheckbox.click()
    await flushPromises()
    expect(createSubmitBtn.disabled).toBe(false)

    createSubmitBtn.click()
    await vi.waitFor(() => {
      expect(createPayload).not.toBeNull()
    })
    expect(createPayload).toMatchObject({
      version_id: 'vr_sales_q4_v2',
      expires_in_days: null,
      password: null,
      risk_acknowledged: true,
    })
  })
})

describe('MySharesView 我的分享页（P-19）', () => {
  it('按全部/有效/维护中/已失效筛选列表', async () => {
    setMockUser('linxia')
    const { wrapper } = await mountRoute('/shares')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-share-row="sh_sales_q4"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-share-row="sh_paused"]').exists()).toBe(true)
    expect(wrapper.find('[data-share-row="sh_ended"]').exists()).toBe(true)

    await wrapper.find('[data-share-filter="paused"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-share-row="sh_paused"]').exists()).toBe(true)
      expect(wrapper.find('[data-share-row="sh_sales_q4"]').exists()).toBe(false)
    })

    await wrapper.find('[data-share-filter="ended"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-share-row="sh_ended"]').exists()).toBe(true)
      expect(wrapper.find('[data-share-row="sh_paused"]').exists()).toBe(false)
    })
  })
})

describe('ShareGuestView 访客只读页（P-20）', () => {
  it('读取 #k= 后立刻用 replaceState 清除地址栏密钥，密码页隐藏看板名，错 5 次进入倒计时锁定', async () => {
    const replaceSpy = vi.spyOn(window.history, 'replaceState')
    window.history.replaceState(null, '', '/s/sh_sales_pw#k=sec_sales_pw')

    const { wrapper } = await mountRoute('/s/sh_sales_pw#k=sec_sales_pw')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="password_required"]').exists()).toBe(true)
    })

    // 地址栏密钥必须已清除
    expect(window.location.hash).toBe('')
    expect(replaceSpy).toHaveBeenCalled()
    // 需要密码态绝不透露看板名称
    expect(wrapper.text()).not.toContain('华东销售周报')

    // 连续输错 4 次展示剩余次数，第 5 次进入 SHARE_LOCKED 倒计时
    for (let attempt = 1; attempt <= 4; attempt += 1) {
      await wrapper.find('#guest-share-password').setValue(`WrongPass${attempt}`)
      await wrapper.find('form').trigger('submit')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-guest-password-error]').text()).toContain(
          `还可尝试 ${5 - attempt} 次`,
        )
      })
    }

    await wrapper.find('#guest-share-password').setValue('WrongPass5')
    await wrapper.find('form').trigger('submit')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="locked"]').exists()).toBe(true)
      expect(wrapper.find('[data-guest-lock-countdown]').text()).toContain('15 分钟')
    })
  })

  it('密码正确后锁定发布主题渲染只读画布，途中收到 SHARE_ENDED 立刻清空旧数据并呈现中性失效页', async () => {
    window.history.replaceState(null, '', '/s/sh_sales_pw#k=sec_sales_pw')
    const { wrapper } = await mountRoute('/s/sh_sales_pw#k=sec_sales_pw')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="password_required"]').exists()).toBe(true)
    })

    await wrapper.find('#guest-share-password').setValue('Share2026!')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="ready"]').exists()).toBe(true)
    })

    // 锁定发布时的商务蓝 + 深色主题
    expect(document.documentElement.dataset.accent).toBe('blue')
    expect(document.documentElement.dataset.mode).toBe('dark')
    expect(wrapper.find('[data-guest-title]').text()).toBe('华东销售周报（加密）')
    expect(wrapper.find('[data-mock-guest-renderer]').attributes('data-readonly-guest')).toBe('true')

    // 途中收到 SHARE_ENDED：立刻清空旧页面数据与看板标题，展示中性失效页
    await wrapper.find('[data-trigger-share-ended]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="ended"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-mock-guest-renderer]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('华东销售周报')
    expect(wrapper.text()).toContain('链接已失效')
  })

  it('维护中与解除数据绑定分别呈现对应阻断态', async () => {
    window.history.replaceState(null, '', '/s/sh_paused#k=sec_paused')
    const { wrapper } = await mountRoute('/s/sh_paused#k=sec_paused')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-guest-state="paused"]').exists()).toBe(true)
    })
    expect(wrapper.text()).toContain('数据源维护中')

    mounted?.unmount()
    mounted = null

    server.use(
      http.post('/api/v1/share/:shareId/session', () =>
        HttpResponse.json(
          { code: 'SHARE_DETACHED', title: '暂时没有数据', status: 409, detail: '已解除数据绑定', retryable: false },
          { status: 409 },
        ),
      ),
    )
    window.history.replaceState(null, '', '/s/sh_detached#k=sec_detached')
    const detachedMount = await mountRoute('/s/sh_detached#k=sec_detached')
    await vi.waitFor(() => {
      expect(detachedMount.wrapper.find('[data-guest-state="detached"]').exists()).toBe(true)
    })
    expect(detachedMount.wrapper.text()).toContain('暂时没有数据')
  })
})
