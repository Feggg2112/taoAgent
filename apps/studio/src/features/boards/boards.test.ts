/* eslint-disable vue/one-component-per-file */
/** 看板列表与归档（P-13/P-14）、草稿口径确认与保存门禁、版本页（P-12）单元测试。 */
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

// 使用轻量渲染器替身隔离 ECharts/Canvas，同时保留完整 props 检查与 onPageError 触发能力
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
        h('div', { 'data-mock-renderer': 'true', 'data-context-kind': props.context.kind }, [
          h('span', { 'data-renderer-binding': String(props.context.bindingNo ?? '') }),
          h(
            'button',
            {
              type: 'button',
              'data-trigger-data-changed': 'true',
              onClick: () => props.onPageError?.('DATA_VERSION_CHANGED'),
            },
            '触发换版',
          ),
        ])
    },
  }),
  EvidenceDrawer: defineComponent({
    name: 'EvidenceDrawer',
    props: {
      executionId: { type: String, default: null },
      open: { type: Boolean, default: false },
    },
    emits: ['update:open'],
    setup(props) {
      return () =>
        props.open
          ? h('div', { 'data-mock-evidence-drawer': props.executionId ?? '' }, `依据:${props.executionId}`)
          : null
    },
  }),
}))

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

async function mountRoute(initialPath: string) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push(initialPath)
  await router.isReady()

  const wrapper = mount(
    {
      template: '<RouterView />',
    },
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

describe('BoardsListView 看板列表与归档恢复（P-13/P-14）', () => {
  it('展示活跃看板、来源、版本、data_held 提示且不提供删除按钮；支持改名', async () => {
    let renamedTitle = ''
    server.use(
      http.patch('/api/v1/boards/:boardId', async ({ request, params }) => {
        const body = (await request.json()) as { title: string }
        renamedTitle = body.title
        const board = mockState.boards.find((b) => b.detail.id === String(params.boardId))
        if (!board) return HttpResponse.json({ code: 'NOT_FOUND', detail: 'not found' }, { status: 404 })
        board.detail.title = body.title
        return HttpResponse.json(board.detail)
      }),
    )

    const { wrapper } = await mountRoute('/boards')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-board-card="bd_sales_q4"]').exists()).toBe(true)
    })

    const card = wrapper.find('[data-board-card="bd_sales_q4"]')
    expect(card.text()).toContain('Q4 区域销售复盘')
    expect(card.text()).toContain('销售订单库')
    expect(card.text()).toContain('V2')
    expect(card.find('[data-board-data-held]').exists()).toBe(true)
    expect(card.find('[data-board-open-draft="bd_sales_q4"]').exists()).toBe(true)
    expect(card.find('[data-board-open-version="bd_sales_q4"]').exists()).toBe(true)
    // 看板只归档不删除
    expect(wrapper.text()).not.toContain('删除看板')
    // 已归档的不出现在活跃页签
    expect(wrapper.find('[data-board-card="bd_archived_demo"]').exists()).toBe(false)

    // 触发改名
    await card.find('[data-board-rename="bd_sales_q4"]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-rename-dialog]')).not.toBeNull()
    })
    const input = document.body.querySelector<HTMLInputElement>('#board-rename-input')!
    input.value = 'Q4 华东销售复盘'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    document.body.querySelector<HTMLButtonElement>('[data-rename-submit]')!.click()

    await vi.waitFor(() => {
      expect(renamedTitle).toBe('Q4 华东销售复盘')
      expect(wrapper.text()).toContain('Q4 华东销售复盘')
    })
  })

  it('归档执行两步确认：先 confirmed:false 展示失效分享数，确认后再 confirmed:true', async () => {
    const archiveBodies: Array<{ confirmed?: boolean }> = []
    server.use(
      http.post('/api/v1/boards/:boardId/archive', async ({ request, params }) => {
        const body = (await request.json()) as { confirmed?: boolean }
        archiveBodies.push(body)
        if (!body.confirmed) {
          return HttpResponse.json({ archived: false, shares_ending: 2 })
        }
        const board = mockState.boards.find((b) => b.detail.id === String(params.boardId))
        if (board) board.detail.archived_at = new Date().toISOString()
        return HttpResponse.json({ archived: true, shares_ending: 2 })
      }),
    )

    const { wrapper } = await mountRoute('/boards')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-board-archive="bd_sales_q4"]').exists()).toBe(true)
    })

    // 第 1 步：点击归档按钮，先请求 confirmed:false
    await wrapper.find('[data-board-archive="bd_sales_q4"]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('2 条有效分享链接将立即永久失效')
    })
    expect(archiveBodies).toEqual([{ confirmed: false }])

    // 第 2 步：点击确认归档，提交 confirmed:true
    const confirmBtn = Array.from(document.body.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('确认归档'),
    )!
    confirmBtn.click()

    await vi.waitFor(() => {
      expect(archiveBodies).toEqual([{ confirmed: false }, { confirmed: true }])
      expect(wrapper.find('[data-board-card="bd_sales_q4"]').exists()).toBe(false)
    })
  })

  it('切换到已归档页签并恢复看板，提示原失效链接不会恢复', async () => {
    const { wrapper, router } = await mountRoute('/boards')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-boards-tab="archived"]').exists()).toBe(true)
    })

    await wrapper.find('[data-boards-tab="archived"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('boards-archived')
      expect(wrapper.find('[data-board-card="bd_archived_demo"]').exists()).toBe(true)
    })

    await wrapper.find('[data-board-restore="bd_archived_demo"]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('归档时永久失效的分享链接不会恢复')
    })

    const confirmBtn = Array.from(document.body.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('确认恢复'),
    )!
    confirmBtn.click()

    await vi.waitFor(() => {
      expect(wrapper.find('[data-board-card="bd_archived_demo"]').exists()).toBe(false)
    })
  })
})

describe('BoardDraftView 草稿口径确认、核对与保存门禁', () => {
  it('存在阻断项时从保存入口查看原因，展示 changed_from 对比；带 If-Match 确认口径后解锁并可带 Idempotency-Key 保存', async () => {
    const refundBoard = mockState.boards.find((b) => b.detail.id === 'bd_refund_check')!
    refundBoard.draft.explanations[0]!.lines = [
      {
        item: '退款金额',
        text: '退款表的“退款金额”，按订单合计，没有记录按 0',
        changed_from: '退款表的“申请金额”，按订单合计，没有记录按 0',
      },
    ]

    let confirmIfMatch: string | null = null
    let confirmDigest = ''
    let recheckIfMatch: string | null = null
    let saveIdempotencyKey: string | null = null

    server.use(
      http.post('/api/v1/boards/:boardId/draft/calibers/:caliberId/confirm', async ({ request, params }) => {
        confirmIfMatch = request.headers.get('If-Match')
        const body = (await request.json()) as { basis_digest: string }
        confirmDigest = body.basis_digest
        const board = mockState.boards.find((b) => b.detail.id === String(params.boardId))!
        board.draft.explanations[0]!.confirmed = true
        board.draft.blockers = []
        board.draft.revision += 1
        return HttpResponse.json({ confirmation_id: 'cc_mock_1', revision: board.draft.revision })
      }),
      http.post('/api/v1/boards/:boardId/draft/recheck', ({ request, params }) => {
        recheckIfMatch = request.headers.get('If-Match')
        const board = mockState.boards.find((b) => b.detail.id === String(params.boardId))!
        return HttpResponse.json({
          revision: board.draft.revision,
          plans: [
            {
              plan_id: 'pl_region_sales',
              execution_id: 'ex_recheck_1',
              verification: 'passed',
              error_code: null,
              message: null,
            },
          ],
        })
      }),
      http.post('/api/v1/boards/:boardId/versions', async ({ request, params }) => {
        saveIdempotencyKey = request.headers.get('Idempotency-Key')
        const body = (await request.json()) as { draft_revision: number; preview_confirmed: boolean }
        expect(body.preview_confirmed).toBe(true)
        const board = mockState.boards.find((b) => b.detail.id === String(params.boardId))!
        const nextNo = 1
        const versionId = 'vr_bd_refund_check_v1'
        board.versions.unshift({
          id: versionId,
          board_id: board.detail.id,
          version_no: nextNo,
          source: board.detail.source,
          created_at: new Date().toISOString(),
          analysis: board.draft.analysis,
          page: board.draft.page,
          interaction: board.draft.interaction,
          data: null,
        })
        board.detail.latest_version = { id: versionId, version_no: nextNo }
        board.draft.saved_version_no = nextNo
        return HttpResponse.json({ version_id: versionId, version_no: nextNo }, { status: 201 })
      }),
    )

    const { wrapper, router } = await mountRoute('/boards/bd_refund_check/edit')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-draft-blockers-trigger]').exists()).toBe(true)
    })

    expect(wrapper.find('[data-rail="chat"]').attributes('aria-pressed')).toBe('true')
    await wrapper.find('[data-rail="palette"]').trigger('click')
    expect(wrapper.find('[data-rail="chat"]').attributes('aria-pressed')).toBe('false')
    expect(wrapper.find('[data-rail="palette"]').attributes('aria-pressed')).toBe('true')
    await wrapper.find('[data-rail="palette"]').trigger('click')
    expect(wrapper.find('[data-rail="palette"]').attributes('aria-pressed')).toBe('false')
    await wrapper.find('[data-draft-mode-preview]').trigger('click')
    expect(wrapper.find('[data-editor-preview-host]').exists()).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-editor-preview-host]').exists()).toBe(false)

    // 阻断原因只在按需打开的弹窗中展示，不占用画布，也不能触发正式保存。
    expect(wrapper.find('[data-draft-status-badge]').text()).toContain('1 项阻断')
    expect(wrapper.find('[data-draft-save-btn]').exists()).toBe(false)
    expect(wrapper.find('[data-caliber-panel]').exists()).toBe(false)
    expect(document.querySelector('[data-draft-blockers]')).toBeNull()
    await wrapper.find('[data-draft-blockers-trigger]').trigger('click')
    await vi.waitFor(() => {
      expect(document.querySelector('[data-blocker-code="CALIBER_UNCONFIRMED"]')).not.toBeNull()
    })
    document.querySelector<HTMLButtonElement>('[data-blocker-code="CALIBER_UNCONFIRMED"] button')!.click()
    await flushPromises()
    // 展示 changed_from 变更对比
    expect(wrapper.find('[data-caliber-diff]').text()).toContain('申请金额')
    expect(wrapper.find('[data-caliber-diff]').text()).toContain('退款金额')

    // 点击确认口径（携带 ETag If-Match）
    await wrapper.find('[data-confirm-caliber="cb_net_amount"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-draft-status-badge]').text()).toContain('草稿可保存')
    })
    expect(confirmIfMatch).toBe('"2"')
    expect(confirmDigest).toBe('sha256:mock_refund_pending')
    expect(wrapper.find('[data-draft-save-btn]').attributes('disabled')).toBeUndefined()

    // 重新核对不带 If-Match
    await wrapper.find('[data-draft-recheck-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-draft-recheck-result]').exists()).toBe(true)
    })
    expect(recheckIfMatch).toBeNull()

    // 打开保存版本弹窗：未勾选预览确认时按钮禁用
    await wrapper.find('[data-draft-save-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-save-version-dialog]')).not.toBeNull()
    })
    const confirmSaveBtn = document.body.querySelector<HTMLButtonElement>('[data-save-version-confirm]')!
    expect(confirmSaveBtn.disabled).toBe(true)

    // 勾选“我已预览并确认结果”后提交保存并跳转到版本页
    const previewCheckbox = document.body.querySelector<HTMLButtonElement>(
      '[data-save-preview-checkbox] [data-slot="checkbox"]',
    )!
    previewCheckbox.click()
    await flushPromises()
    expect(confirmSaveBtn.disabled).toBe(false)

    confirmSaveBtn.click()
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('board-page')
      expect(router.currentRoute.value.params.versionId).toBe('vr_bd_refund_check_v1')
    })
    expect(saveIdempotencyKey).toBeTruthy()
  })
})

describe('BoardVersionView 已保存页面与版本管理（P-12）', () => {
  it('展示无 AI 独立运行提示，收到 DATA_VERSION_CHANGED 自动刷新版本定义，并支持带 If-Match 恢复为草稿', async () => {
    let versionFetchCount = 0
    let restoreIfMatch: string | null = null

    server.use(
      http.get('/api/v1/versions/:versionId', ({ params }) => {
        versionFetchCount += 1
        const board = mockState.boards.find((b) => b.detail.id === 'bd_sales_q4')!
        const found = board.versions.find((v) => v.id === String(params.versionId))
        if (!found) {
          return HttpResponse.json(
            { code: 'NOT_FOUND', title: '不存在', status: 404, detail: '版本不存在', retryable: false },
            { status: 404 },
          )
        }
        return HttpResponse.json({
          ...found,
          data: {
            state: 'current',
            binding_no: versionFetchCount,
            file_version_no: versionFetchCount,
            uploaded_at: '2026-12-27T10:00:00+08:00',
            newer: null,
          },
        })
      }),
      http.post('/api/v1/versions/:versionId/restore', ({ request }) => {
        restoreIfMatch = request.headers.get('If-Match')
        return HttpResponse.json({ board_id: 'bd_sales_q4', revision: 5 })
      }),
    )

    const { wrapper, router } = await mountRoute('/boards/bd_sales_q4/versions/vr_sales_q4_v2')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-version-badge]').exists()).toBe(true)
    })

    expect(wrapper.find('[data-version-badge]').text()).toBe('V2')
    expect(wrapper.find('[data-no-ai-badge]').text()).toContain('模型调用 0 次')
    expect(wrapper.find('[data-version-file-info]').text()).toContain('F1')
    expect(wrapper.find('[data-renderer-binding]').attributes('data-renderer-binding')).toBe('1')

    // 渲染器上报 DATA_VERSION_CHANGED 时自动重拉版本定义
    await wrapper.find('[data-trigger-data-changed]').trigger('click')
    await vi.waitFor(() => {
      expect(versionFetchCount).toBe(2)
      expect(wrapper.find('[data-version-changed-notice]').exists()).toBe(true)
      expect(wrapper.find('[data-version-file-info]').text()).toContain('F2')
    })

    // 恢复为草稿（先查草稿 ETag 再带 If-Match 提交）
    await wrapper.find('[data-version-restore-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('确认恢复为草稿')
    })
    const confirmRestoreBtn = Array.from(document.body.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('确认恢复为草稿'),
    )!
    confirmRestoreBtn.click()

    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('board-editor')
    })
    expect(restoreIfMatch).toBe('"4"')
  })

  it('指定版本不存在时不静默回退至最新版，直接展示错误状态', async () => {
    const { wrapper } = await mountRoute('/boards/bd_sales_q4/versions/vr_missing_999')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-code="NOT_FOUND"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-version-canvas]').exists()).toBe(false)
  })
})
