/**
 * 管理员 AI 模型配置（P-24）单元测试。
 *
 * 覆盖：
 * - 供应商列表与三项能力检测状态、耗时展示，密钥只显示「已设置/未设置」绝不回显；
 * - 居中弹窗预设模板添加供应商、密钥提交后不回显且更新带 `If-Match`；
 * - 未通过检测门禁拦截提示（以接口 409 报错为准）、默认模型设置与能力检测任务轮询。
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
import { mockState, resetMockState, setMockUser } from '@/mocks/data'
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import AdminModelsView from '@/features/models/AdminModelsView.vue'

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

async function mountAdminModels() {
  setMockUser('admin')
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/admin/models')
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
    expect(wrapper.findComponent(AdminModelsView).exists()).toBe(true)
    expect(wrapper.find('[data-provider-item="mp_deepseek"]').exists()).toBe(true)
  })
  return { wrapper, router }
}

describe('AdminModelsView 管理员 AI 模型配置（P-24）', () => {
  it('添加供应商使用预设模板并提交密钥，提交后列表中仅显示「已设置」绝不回显明文密钥', async () => {
    const SECRET_KEY = 'sk-secret-never-echo-998877'
    let receivedKey: string | null = null

    server.use(
      http.post('/api/v1/admin/model-providers', async ({ request }) => {
        const body = (await request.json()) as Schemas['ModelProviderCreate']
        receivedKey = body.api_key ?? null
        const created: Schemas['ModelProviderDetail'] = {
          id: 'mp_openai',
          name: body.name,
          protocol: body.protocol,
          base_url: body.base_url,
          has_key: Boolean(body.api_key),
          is_enabled: body.is_enabled,
          default_effort: body.default_effort,
          models_fetched_at: null,
          revision: 1,
          models: [],
        }
        mockState.modelProviders.push(created)
        return HttpResponse.json(created, { status: 201 })
      }),
    )

    const { wrapper } = await mountAdminModels()

    await wrapper.find('[data-add-provider-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-provider-dialog]')).not.toBeNull()
    })

    // 切换预设卡片为 OpenAI 并填写密钥
    const openaiCard = document.body.querySelector<HTMLButtonElement>('[data-preset-card="openai"]')
    expect(openaiCard).not.toBeNull()
    openaiCard!.click()

    const urlInput = document.body.querySelector<HTMLInputElement>('[data-provider-url-input]')!
    expect(urlInput.value).toBe('https://api.openai.com/v1')

    const keyInput = document.body.querySelector<HTMLInputElement>('[data-provider-key-input]')!
    expect(keyInput.type).toBe('password')
    keyInput.value = SECRET_KEY
    keyInput.dispatchEvent(new Event('input', { bubbles: true }))

    const submitBtn = document.body.querySelector<HTMLButtonElement>('[data-provider-submit-btn]')!
    submitBtn.click()

    await vi.waitFor(() => {
      expect(receivedKey).toBe(SECRET_KEY)
      expect(wrapper.find('[data-provider-item="mp_openai"]').exists()).toBe(true)
    })

    // 列表中仅显示「已设置」，页面全文绝不包含明文密钥
    expect(wrapper.find('[data-provider-key-status="mp_openai"]').text()).toContain('已设置')
    expect(wrapper.find('[data-key-masked-box]').text()).toContain('已设置')
    expect(document.body.textContent).not.toContain(SECRET_KEY)
  })

  it('更新供应商密钥带 If-Match，遵循接口检测门禁提示并支持切换平台默认模型', async () => {
    // 往模拟数据里加入一个尚未通过工具调用检测的模型
    mockState.modelProviders[0]!.models.push({
      id: 'md_untested_chat',
      model_name: 'deepseek-lite',
      display_name: 'DeepSeek Lite',
      is_enabled: false,
      is_default: false,
      context_window: 32_000,
      reasoning_levels: [],
      default_effort: null,
      checks: {
        chat: 'passed',
        tools: 'failed',
        structured: 'untested',
        checked_at: '2026-12-27T10:00:00+08:00',
        latency_ms: 510,
        error_code: 'TOOL_CALL_UNSUPPORTED',
      },
    })

    let patchIfMatchHeader: string | null = null
    let checkTriggered = false

    server.use(
      http.patch('/api/v1/admin/model-providers/:id', async ({ request, params }) => {
        patchIfMatchHeader = request.headers.get('If-Match')
        const target = mockState.modelProviders.find((p) => p.id === String(params.id))!
        target.revision += 1
        target.has_key = true
        return HttpResponse.json(target)
      }),
      http.post('/api/v1/admin/models/:id/checks', () => {
        checkTriggered = true
        return HttpResponse.json<Schemas['TaskRef']>({ task_id: 'tk_check_1' }, { status: 202 })
      }),
      http.patch('/api/v1/admin/models/:id', async ({ request, params }) => {
        const body = (await request.json()) as Schemas['ProviderModelUpdate']
        const provider = mockState.modelProviders[0]!
        const model = provider.models.find((m) => m.id === String(params.id))!

        // 模拟后端三项能力检测门禁：工具调用未通过禁止启用
        if (body.is_enabled === true && model.checks.tools !== 'passed') {
          return problemResponse('STATE_CONFLICT', '工具调用或结构化输出未通过检测，不能启用给助手')
        }
        if (body.is_default === true) {
          for (const item of provider.models) item.is_default = item.id === model.id
        }
        if (typeof body.is_enabled === 'boolean') model.is_enabled = body.is_enabled
        return HttpResponse.json(model)
      }),
    )

    const { wrapper } = await mountAdminModels()

    // 1. 重新填写密钥必须携带 If-Match: "2"
    await wrapper.find('[data-rotate-key-btn]').trigger('click')
    await wrapper.find('[data-rotate-key-input]').setValue('sk-rotated-key-123')
    await wrapper.find('[data-rotate-key-save]').trigger('submit')
    await vi.waitFor(() => {
      expect(patchIfMatchHeader).toBe('"2"')
    })
    expect(document.body.textContent).not.toContain('sk-rotated-key-123')

    // 2. 尝试启用工具调用失败的模型 -> 以接口 409 门禁报错为准展示提示
    expect(wrapper.find('[data-check-tools="md_untested_chat"]').text()).toContain('失败')
    await wrapper.find('[data-toggle-model-btn="md_untested_chat"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-models-action-error]').text()).toContain(
        '工具调用或结构化输出未通过检测，不能启用给助手',
      )
    })

    // 3. 发起能力检测任务（轮询 GET /tasks/:id 后刷新）
    await wrapper.find('[data-check-model-btn="md_untested_chat"]').trigger('click')
    await vi.waitFor(() => {
      expect(checkTriggered).toBe(true)
    })

    // 4. 将已全通过的 DeepSeek R1 设为平台默认模型
    await wrapper.find('[data-default-model-btn="md_deepseek_reasoner"]').trigger('click')
    await vi.waitFor(() => {
      expect(
        wrapper.find('[data-model-row="md_deepseek_reasoner"] [data-default-badge]').exists(),
      ).toBe(true)
      expect(
        wrapper.find('[data-model-row="md_deepseek_chat"] [data-default-badge]').exists(),
      ).toBe(false)
    })
  })
})
