/** 低代码看板可视化编辑器（P-06，T-17）单元测试。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { http, HttpResponse } from 'msw'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import { resetMockState, setMockUser } from '@/mocks/data'
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { LowCodeEditor, useEditorStore, WIDGET_LIBRARY, type DraftDetail } from '@/editor/index'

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

/** 构造一份空白起始草稿（1 个空白页签、0 计划、0 组件），验证完全不用 AI 手动搭建。 */
function buildBlankDraft(revision = 1): DraftDetail {
  return {
    revision,
    updated_by: 'user',
    analysis: {
      schema: 'tao.analysis/1.0',
      timezone: 'Asia/Shanghai',
      calibers: [],
      plans: [],
    },
    page: {
      schema: 'tao.page/1.0',
      pages: [{ id: 'pg_main', title: '经营总览', widgets: [] }],
      panels: [],
    },
    interaction: {
      schema: 'tao.interaction/1.0',
      variables: [],
      rules: [],
    },
    explanations: [],
    blockers: [],
    saved_version_no: null,
    data: null,
  }
}

/** 构造包含非 AI 字段的目录快照，验证未给 AI 的字段照常可供低代码手动选择。 */
function buildMockCatalog(): Schemas['CatalogView'] {
  return {
    source: {
      id: 'src_pg_sales',
      name: '销售订单库',
      kind: 'postgresql',
      structure_no: 3,
      file_version_no: null,
    },
    tables: [
      {
        id: 'tb_orders',
        name: '订单表',
        physical_schema: 'public',
        physical_name: 'orders',
        row_meaning: '每行一笔订单',
        allow_detail: true,
        ai_visible: true,
        ready: true,
        fields: [
          {
            id: 'fd_region',
            name: '销售大区',
            physical_name: 'region',
            type: 'text',
            key: null,
            comment: null,
            ai_visible: true,
          },
          {
            id: 'fd_paid_manual',
            name: '内部实付金额',
            physical_name: 'paid_internal',
            type: 'decimal',
            key: null,
            comment: '未对 AI 开放但手动可用',
            ai_visible: false,
          },
          {
            id: 'fd_ordered_at',
            name: '下单时间',
            physical_name: 'ordered_at',
            type: 'datetime',
            key: null,
            comment: null,
            ai_visible: true,
          },
        ],
      },
    ],
    relations: [],
  }
}

function buildGeneratedPlan(): Schemas['Plan'] {
  return {
    id: 'pl_region_paid',
    title: '各区内部实付金额',
    mode: 'aggregate',
    source: { source_id: 'src_pg_sales', structure_id: 'st_pg_sales_3' },
    base: { table: 'tb_orders', grain: ['fd_region'] },
    filters: [{ id: 'ft_region', at: 'base', field: 'fd_region', op: 'in', param: 'pa_region' }],
    dimensions: [{ id: 'dm_region', at: 'base', field: 'fd_region' }],
    metrics: [{ id: 'mt_rows', agg: 'count_rows' }],
    params: [
      {
        id: 'pa_region',
        type: 'member',
        required: false,
        default: null,
        allow: { max_items: 50 },
      },
    ],
    outputs: [
      { id: 'ou_region', from: 'dm_region', role: 'dimension', type: 'text', label: '销售大区' },
      { id: 'ou_paid', from: 'mt_rows', role: 'metric', type: 'decimal', label: '内部实付金额' },
    ],
    totals: true,
    sort: [
      { by: 'ou_paid', dir: 'desc' },
      { by: 'ou_region', dir: 'asc' },
    ],
    limit: 200,
  }
}

async function mountEditor(draft = buildBlankDraft(1), etag = '"1"') {
  setMockUser('linxia')
  const pinia = createPinia()
  setActivePinia(pinia)
  const onUpdated = vi.fn()

  const wrapper = mount(LowCodeEditor, {
    attachTo: document.body,
    props: {
      boardId: 'bd_sales_q4',
      sourceId: 'src_pg_sales',
      draft,
      etag,
      onUpdated,
    },
    global: {
      plugins: [pinia, [VueQueryPlugin, { queryClient }]],
    },
  })
  mounted = wrapper
  await vi.waitFor(() => {
    expect(wrapper.find('[data-lowcode-editor]').exists()).toBe(true)
  })
  return { wrapper, store: useEditorStore(), onUpdated }
}

describe('LowCodeEditor 低代码可视化看板编辑器（P-06 / T-17）', () => {
  it('选择组件才显示属性栏，撤销和重做只还原本地定义', async () => {
    server.use(
      http.get('/api/v1/sources/:sourceId/catalog', () => HttpResponse.json(buildMockCatalog())),
    )
    const { wrapper, store } = await mountEditor()
    const revision = store.revision
    expect(wrapper.find('[data-editor-property-panel]').exists()).toBe(false)
    await wrapper.find('[data-palette-widget="heading"]').trigger('click')
    expect(wrapper.find('[data-editor-property-panel]').exists()).toBe(true)
    await wrapper.find('[aria-label="撤销"]').trigger('click')
    expect(store.activeWidgets).toHaveLength(0)
    expect(store.dirty).toBe(false)
    expect(wrapper.find('[data-editor-property-panel]').exists()).toBe(false)
    await wrapper.find('[aria-label="重做"]').trigger('click')
    expect(store.activeWidgets).toHaveLength(1)
    expect(store.dirty).toBe(true)
    expect(store.revision).toBe(revision)
  })

  it('从空白页无需 AI 即可添加 11 种组件、验证单页隐藏页签栏/两页显示页签栏并支持实时协议校验', async () => {
    server.use(
      http.get('/api/v1/sources/:sourceId/catalog', () => HttpResponse.json(buildMockCatalog())),
    )

    const { wrapper, store } = await mountEditor()

    // 确认组件库包含全部 11 种协议组件类型
    expect(WIDGET_LIBRARY).toHaveLength(11)
    for (const item of WIDGET_LIBRARY) {
      expect(wrapper.find(`[data-palette-widget="${item.type}"]`).exists()).toBe(true)
    }

    // 1. 单页时严格隐藏页签栏，但始终保留「+ 新增页签」按钮
    expect(wrapper.find('[data-editor-page-tabs]').exists()).toBe(false)
    expect(wrapper.find('[data-add-page-btn]').exists()).toBe(true)

    // 2. 空白页点击添加标题与图表组件，验证实时 @/protocol 校验反映未绑定提示
    await wrapper.find('[data-palette-widget="heading"]').trigger('click')
    await wrapper.find('[data-palette-widget="chart"]').trigger('click')

    expect(store.activeWidgets).toHaveLength(2)
    expect(store.liveValidation.issues.some((i) => i.rule === 'WIDGET_UNBOUND')).toBe(true)
    expect(store.liveValidation.canWriteDraft).toBe(true)

    // 3. 调整组件列宽 3–12 与上下排序
    const chartWidget = store.activeWidgets[1]!
    store.setWidgetSpan(chartWidget.id, 6)
    expect(chartWidget.span).toBe(6)
    await wrapper.find(`[data-move-up="${chartWidget.id}"]`).trigger('click')
    expect(store.activeWidgets[0]!.id).toBe(chartWidget.id)

    // 4. 点击「+ 新增页签」变为 2 页后自动显示页签栏，支持切页与重命名
    await wrapper.find('[data-add-page-btn]').trigger('click')
    expect(store.pages).toHaveLength(2)
    expect(wrapper.find('[data-editor-page-tabs]').exists()).toBe(true)

    const secondPageId = store.pages[1]!.id
    store.renamePage(secondPageId, '区域明细页')
    await nextTick()
    expect(wrapper.find(`[data-editor-page-tab="${secondPageId}"]`).text()).toContain('区域明细页')

    // 5. 数据目录展示未对 AI 开放但手动可用的字段
    await wrapper.find('[data-left-tab="catalog"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-catalog-field="fd_paid_manual"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-catalog-field="fd_paid_manual"]').text()).toContain('仅手动')
  })

  it('调用 POST /draft/plans 生成计划、处理 409 多路径选择并自动写入图表绑定，随后配置交互联动规则', async () => {
    let planAttempts = 0
    let receivedPaths: Schemas['PlanPathChoice'][] | undefined
    let capturedIfMatch: string | null = null

    server.use(
      http.get('/api/v1/sources/:sourceId/catalog', () => HttpResponse.json(buildMockCatalog())),
      http.post('/api/v1/boards/:boardId/draft/plans', async ({ request }) => {
        planAttempts += 1
        capturedIfMatch = request.headers.get('If-Match')
        const body = (await request.json()) as Schemas['DraftPlanRequest']
        if (planAttempts === 1) {
          return problemResponse('STATE_CONFLICT', '存在两条可行关联路径，请选择一条', {
            details: {
              paths: [
                { field: 'fd_region', label: '按成交门店所在大区', relation_ids: ['rl_store_region'] },
                { field: 'fd_region', label: '按客户归属大区', relation_ids: ['rl_cust_region'] },
              ],
            },
          })
        }
        receivedPaths = body.paths
        return HttpResponse.json<Schemas['DraftPlanCreated']>(
          {
            revision: 2,
            plan: buildGeneratedPlan(),
            category: 'ou_region',
            values: ['ou_paid'],
          },
          { status: 201 },
        )
      }),
    )

    const { wrapper, store, onUpdated } = await mountEditor()

    // 添加图表组件并切到「数据绑定」页签
    await wrapper.find('[data-palette-widget="chart"]').trigger('click')
    const chartWidget = store.selectedWidget!
    expect(chartWidget.type).toBe('chart')

    await wrapper.find('[data-prop-tab="data"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-plan-base-table] option[value="tb_orders"]').exists()).toBe(true)
    })

    // 选基表、维度字段、未开放给 AI 的金额字段求和
    await wrapper.find('[data-plan-base-table]').setValue('tb_orders')
    await wrapper.find('[data-plan-dimension-field]').setValue('fd_region')
    await wrapper.find('[data-plan-metric-field]').setValue('fd_paid_manual')
    await wrapper.find('[data-plan-metric-agg]').setValue('sum')

    // 第一次提交遇 409 details.paths → 弹出路径选择弹窗
    await wrapper.find('[data-generate-plan-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-path-picker-dialog]')).not.toBeNull()
    })
    expect(document.body.textContent).toContain('按成交门店所在大区')
    expect(capturedIfMatch).toBe('"1"')

    // 选中第二条路径并确认重提
    const secondRadio = document.body.querySelector(
      '[data-path-option="1"] input[type="radio"]',
    ) as HTMLInputElement
    secondRadio.click()
    const confirmPathBtn = document.body.querySelector(
      '[data-confirm-path-choice]',
    ) as HTMLButtonElement
    confirmPathBtn.click()

    await vi.waitFor(() => {
      expect(planAttempts).toBe(2)
      expect(receivedPaths?.[0]?.relation_ids).toEqual(['rl_cust_region'])
    })

    // 校验自动回写绑定与修订号推进
    const updatedChart = store.selectedWidget
    expect(updatedChart?.type).toBe('chart')
    if (updatedChart?.type === 'chart') {
      expect(updatedChart.binding).toEqual({
        plan_id: 'pl_region_paid',
        rows: 'groups',
        category: 'ou_region',
        values: ['ou_paid'],
      })
    }
    expect(store.revision).toBe(2)
    expect(store.etag).toBe('"2"')
    expect(onUpdated).toHaveBeenCalledWith(expect.objectContaining({ revision: 2, etag: '"2"' }))

    // 切到「交互联动」页签：创建成员变量 + 添加 set_variable (toggle) 交互规则，实时校验全通过
    await wrapper.find('[data-prop-tab="interaction"]').trigger('click')
    await wrapper.find('[data-new-var-label]').setValue('大区筛选')
    await wrapper.find('[data-add-variable-btn]').trigger('click')

    expect(store.variables).toHaveLength(1)
    const createdVar = store.variables[0]!

    await wrapper.find('[data-new-rule-widget]').setValue(chartWidget.id)
    await wrapper.find('[data-rule-set-var]').setValue(createdVar.id)
    await wrapper.find('[data-rule-from-output]').setValue('ou_region')
    await wrapper.find('[data-add-rule-btn]').trigger('click')

    expect(store.rules).toHaveLength(1)
    expect(store.rules[0]!.do).toEqual({
      action: 'set_variable',
      variable_id: createdVar.id,
      from_output: 'ou_region',
      toggle: true,
    })
    expect(store.liveValidation.issues).toEqual([])
    expect(store.liveValidation.ok).toBe(true)
  })

  it('保存草稿携带 If-Match 并派发 updated；遇 412 冲突提示重新加载而不悄悄覆盖，支持服务端校验与换绑', async () => {
    let putCalls = 0
    let lastPutIfMatch: string | null = null
    let remapIfMatch: string | null = null

    server.use(
      http.get('/api/v1/sources/:sourceId/catalog', () => HttpResponse.json(buildMockCatalog())),
      http.put('/api/v1/boards/:boardId/draft', ({ request }) => {
        putCalls += 1
        lastPutIfMatch = request.headers.get('If-Match')
        if (putCalls === 1) {
          return HttpResponse.json<Schemas['DraftSaved']>(
            { revision: 2, blockers: [], saved_version_no: null },
            { headers: { ETag: '"2"' } },
          )
        }
        return problemResponse('REVISION_CONFLICT', '分析助手刚刚更新了草稿，请先重新加载', {
          details: { revision: 5, updated_by: 'agent' },
        })
      }),
      http.get('/api/v1/boards/:boardId/draft', () => {
        const latest = buildBlankDraft(5)
        latest.updated_by = 'agent'
        latest.page.pages = [
          {
            id: 'pg_main',
            title: '助手更新后的总览',
            widgets: [
              { id: 'wg_agent_h1', v: 1, type: 'heading', span: 12, props: { text: '助手最新标题' } },
            ],
          },
        ]
        return HttpResponse.json(latest, { headers: { ETag: '"5"' } })
      }),
      http.post('/api/v1/boards/:boardId/draft/validate', () =>
        HttpResponse.json<Schemas['DraftValidated']>({
          errors: [
            {
              document: 'page',
              path: 'pages.0.widgets.0.props.text',
              rule: 'SCHEMA_INVALID',
              message: '标题文案不能为空',
              widget_id: 'wg_heading_1',
            },
          ],
        }),
      ),
      http.post('/api/v1/boards/:boardId/draft/remap', ({ request }) => {
        remapIfMatch = request.headers.get('If-Match')
        return HttpResponse.json<Schemas['DraftRevision']>({
          board_id: 'bd_sales_q4',
          revision: 6,
        })
      }),
    )

    const { wrapper, store, onUpdated } = await mountEditor()
    await wrapper.find('[data-palette-widget="heading"]').trigger('click')

    // 1. 服务端校验返回定位错误并展示在问题列表
    await wrapper.find('[data-editor-validate-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-editor-issues-panel]').exists()).toBe(true)
      expect(wrapper.find('[data-editor-issues-panel]').text()).toContain('标题文案不能为空')
    })

    // 2. 首次保存草稿成功，带 If-Match: "1"，更新为 "2"
    await wrapper.find('[data-editor-save-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(putCalls).toBe(1)
      expect(lastPutIfMatch).toBe('"1"')
      expect(store.revision).toBe(2)
      expect(store.etag).toBe('"2"')
      expect(store.dirty).toBe(false)
    })
    expect(onUpdated).toHaveBeenCalledWith(expect.objectContaining({ revision: 2, etag: '"2"' }))

    // 3. 再次修改并保存遇到 412 冲突：展示冲突条、禁用直接保存、点击重载恢复至修订 #5
    await wrapper.find('[data-palette-widget="text"]').trigger('click')
    await wrapper.find('[data-editor-save-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-editor-conflict-banner]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-editor-conflict-banner]').text()).toContain('分析助手')
    expect(
      (wrapper.find('[data-editor-save-btn]').element as HTMLButtonElement).disabled,
    ).toBe(true)

    await wrapper.find('[data-editor-reload-conflict]').trigger('click')
    await vi.waitFor(() => {
      expect(store.revision).toBe(5)
      expect(store.etag).toBe('"5"')
      expect(wrapper.find('[data-editor-conflict-banner]').exists()).toBe(false)
      expect(wrapper.text()).toContain('助手最新标题')
    })

    // 4. 打开换绑弹窗提交换绑请求，校验携带最新 If-Match: "5"
    await wrapper.find('[data-editor-remap-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-editor-remap-dialog]')).not.toBeNull()
    })
    const submitRemapBtn = document.body.querySelector('[data-submit-remap]') as HTMLButtonElement
    submitRemapBtn.click()
    await vi.waitFor(() => {
      expect(remapIfMatch).toBe('"5"')
    })
  })
})
