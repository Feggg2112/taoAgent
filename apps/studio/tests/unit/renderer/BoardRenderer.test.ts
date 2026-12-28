/**
 * `BoardRenderer` 集成单元测试。
 *
 * 覆盖：11 种协议组件只读渲染、单页隐藏页签与多页切换、同计划同参数双组件请求去重、
 * 组件级五态隔离（含无数据覆盖绝不显示 0、>3s 慢查询排队、错误隔离与隐藏旧数据、
 * 整页级错误回调、草稿 notices 与访客只读边界）、交互联动与下钻抽屉闭环。
 */

import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { HttpResponse, delay, http } from 'msw'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { rememberTokens } from '@/api/client'
import { server } from '@/mocks/server'
import type { Interaction, PageDoc } from '@/protocol'
import BoardRenderer from '@/renderer/BoardRenderer.vue'
import type { BoardRendererProps, ExecutionDetail, PlanDataResponse } from '@/renderer/types'

const BASE_DATA: PlanDataResponse = {
  execution_id: 'ex_sales_1',
  plan_id: 'pl_sales',
  verification: 'passed',
  source: { id: 'src_1', name: '销售订单库', file_version_no: null },
  read_at: '2026-12-26T12:00:00+08:00',
  read_mode: 'snapshot',
  rounds: 1,
  window: { from: '2026-12-01T00:00:00', to: '2027-01-01T00:00:00' },
  coverage: { state: 'partial', latest: '2026-12-20T21:46:00' },
  columns: [
    { id: 'ou_region', type: 'text', label: '区域' },
    { id: 'ou_net', type: 'decimal', label: '实收', unit: 'CNY', digits: 2 },
    { id: 'ou_orders', type: 'integer', label: '订单数' },
  ],
  rows: [
    ['甲', '70.00', 1],
    ['乙', '100.00', 1],
  ],
  totals: [null, '170.00', 2],
  truncated: false,
  next_cursor: null,
  notices: [],
}

const SAMPLE_EXECUTION: ExecutionDetail = {
  id: 'ex_sales_1',
  board_id: 'bd_1',
  version_id: 'vr_1',
  version_no: 1,
  plan_id: 'pl_sales',
  plan_title: '各区实收',
  purpose: 'render',
  actor: { kind: 'user', name: '林夏' },
  process: 'web',
  source: { id: 'src_1', name: '销售订单库', file_version_no: null },
  params: {},
  window: { from: '2026-12-01T00:00:00', to: '2027-01-01T00:00:00' },
  status: 'succeeded',
  error_code: null,
  reason_code: null,
  verification: 'passed',
  round: 1,
  retry_of: null,
  read_mode: 'snapshot',
  row_count: 2,
  queued_at: '2026-12-26T12:00:00+08:00',
  read_at: '2026-12-26T12:00:00+08:00',
  finished_at: '2026-12-26T12:00:01+08:00',
  calibers: [],
  fields: [],
  checks: [],
  unverified: [],
  diff: [],
}

function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 0 },
    },
  })
}

function mountRenderer(props: BoardRendererProps) {
  const queryClient = createQueryClient()
  const wrapper = mount(BoardRenderer, {
    props,
    global: {
      plugins: [[VueQueryPlugin, { queryClient }]],
    },
    attachTo: document.body,
  })
  return { wrapper, queryClient }
}

/** 轮询等待异步 TanStack Query 完成渲染。 */
async function waitForQueries(ms = 60) {
  await flushPromises()
  await new Promise((r) => setTimeout(r, ms))
  await flushPromises()
}

beforeAll(() => {
  server.listen()
})

beforeEach(() => {
  rememberTokens({ user: { id: 'us_linxia' }, csrf_token: 'test-csrf' })
})

afterEach(() => {
  server.resetHandlers()
  vi.useRealTimers()
  document.body.innerHTML = ''
})

afterAll(() => {
  server.close()
})

describe('BoardRenderer 请求去重与 11 种组件渲染', () => {
  it('绑定同一 plan_id 与相同参数的多个组件共用 Query key，只发 1 次请求', async () => {
    let requestCount = 0
    server.use(
      http.post('/api/v1/versions/:versionId/plans/:planId/data', () => {
        requestCount += 1
        return HttpResponse.json(BASE_DATA)
      }),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_only',
          title: '单页总览',
          widgets: [
            {
              id: 'wg_kpi_net',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '本月实收', prefix: '¥', accent: 'c1', tone: 'soft' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_kpi_orders',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '本月订单数', suffix: '单' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_orders' },
            },
            {
              id: 'wg_bar',
              type: 'chart',
              v: 1,
              span: 8,
              props: { title: '各区实收', variant: 'column', show_values: true },
              binding: { plan_id: 'pl_sales', rows: 'groups', category: 'ou_region', values: ['ou_net'] },
            },
            {
              id: 'wg_donut',
              type: 'donut',
              v: 1,
              span: 4,
              props: { title: '区域占比' },
              binding: { plan_id: 'pl_sales', rows: 'groups', category: 'ou_region', values: ['ou_net'] },
            },
          ],
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'version', versionId: 'vr_1', bindingNo: null },
      page,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
    })

    await waitForQueries()

    // 四个组件共享 pl_sales 且参数相同 -> 仅发出 1 次网络请求
    expect(requestCount).toBe(1)
    // 单页自动隐藏页签栏
    expect(wrapper.find('[data-testid="board-tabs"]').exists()).toBe(false)
    // 正确渲染数值与部分覆盖截至日期
    expect(wrapper.text()).toContain('¥170.00')
    expect(wrapper.text()).toContain('2单')
    expect(wrapper.text()).toContain('数据截至 2026-12-20')

    wrapper.unmount()
  })

  it('完整渲染 11 种组件、纯文本防 XSS、标题展开口径与多页签切换', async () => {
    const drillBodies: unknown[] = []
    server.use(
      http.post('/api/v1/boards/:boardId/draft/plans/:planId/data', async ({ params, request }) => {
        const body = (await request.json()) as Record<string, unknown>
        if (params.planId === 'pl_detail') {
          drillBodies.push(body)
          const pageObj = body.page as { cursor?: string | null } | undefined
          if (pageObj?.cursor === 'cur_2') {
            return HttpResponse.json({
              ...BASE_DATA,
              plan_id: 'pl_detail',
              columns: [
                { id: 'ou_order', type: 'text', label: '订单号' },
                { id: 'ou_net', type: 'decimal', label: '实收', unit: 'CNY', digits: 2 },
              ],
              rows: [['ORD-002', '100.00']],
              totals: null,
              next_cursor: null,
            })
          }
          return HttpResponse.json({
            ...BASE_DATA,
            plan_id: 'pl_detail',
            columns: [
              { id: 'ou_order', type: 'text', label: '订单号' },
              { id: 'ou_net', type: 'decimal', label: '实收', unit: 'CNY', digits: 2 },
            ],
            rows: [['ORD-001', '70.00']],
            totals: null,
            next_cursor: 'cur_2',
          })
        }
        return HttpResponse.json({
          ...BASE_DATA,
          truncated: params.planId === 'pl_donut',
          notices: [
            { kind: 'orphan_rows', rows: 2, amount: '35.00', message: '存在未匹配订单的退款记录' },
          ],
        })
      }),
      http.get('/api/v1/boards/:boardId/draft/plans/:planId/members/:paramId', () => {
        return HttpResponse.json({ items: ['甲', '乙'], truncated: true })
      }),
      http.get('/api/v1/executions/:executionId', () => HttpResponse.json(SAMPLE_EXECUTION)),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '总览页',
          widgets: [
            {
              id: 'wg_head',
              type: 'heading',
              v: 1,
              span: 12,
              props: { text: '销售总览', caliber_id: 'cb_net' },
            },
            {
              id: 'wg_text',
              type: 'text',
              v: 1,
              span: 12,
              props: { text: '<img src=x onerror=alert(1)>纯文本说明' },
            },
            {
              id: 'wg_fbar',
              type: 'filter_bar',
              v: 1,
              span: 12,
              props: {
                title: '全局筛选',
                controls: [
                  { kind: 'select', variable_id: 'va_region' },
                  { kind: 'segment', variable_id: 'va_region' },
                  { kind: 'search', variable_id: 'va_kw' },
                  { kind: 'month', variable_id: 'va_month' },
                ],
              },
            },
            {
              id: 'wg_sel',
              type: 'select_filter',
              v: 1,
              span: 4,
              props: { label: '单独区域筛选', variable_id: 'va_region' },
            },
            {
              id: 'wg_seg',
              type: 'segment_filter',
              v: 1,
              span: 4,
              props: { label: '分段区域', variable_id: 'va_region' },
            },
            {
              id: 'wg_sbox',
              type: 'search_box',
              v: 1,
              span: 4,
              props: { label: '订单搜索', variable_id: 'va_kw' },
            },
            {
              id: 'wg_kpi',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '实收总额', prefix: '¥' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_chart',
              type: 'chart',
              v: 1,
              span: 4,
              props: { title: '区域横条', variant: 'bar', highlight_variable_id: 'va_region' },
              binding: { plan_id: 'pl_sales', rows: 'groups', category: 'ou_region', values: ['ou_net', 'ou_orders'] },
            },
            {
              id: 'wg_donut',
              type: 'donut',
              v: 1,
              span: 4,
              props: { title: '区域环形' },
              binding: { plan_id: 'pl_donut', rows: 'groups', category: 'ou_region', values: ['ou_net'] },
            },
            {
              id: 'wg_table',
              type: 'table',
              v: 1,
              span: 9,
              props: {
                title: '区域汇总表',
                density: 'compact',
                amount_bold: true,
                row_action_label: '查看订单',
              },
              binding: { plan_id: 'pl_sales', rows: 'groups', columns: ['ou_region', 'ou_net', 'ou_orders'] },
            },
            {
              id: 'wg_act',
              type: 'action',
              v: 1,
              span: 3,
              props: { label: '前往明细页', kind: 'next_page' },
            },
          ],
        },
        {
          id: 'pg_2',
          title: '明细页',
          widgets: [
            {
              id: 'wg_detail_tbl',
              type: 'table',
              v: 1,
              span: 12,
              props: { title: '订单明细表', page_size: 20 },
              binding: { plan_id: 'pl_detail', rows: 'groups', columns: ['ou_order', 'ou_net'] },
            },
          ],
        },
      ],
      panels: [
        {
          id: 'pn_orders',
          title: '区域订单明细',
          widgets: [
            {
              id: 'wg_drill_tbl',
              type: 'table',
              v: 1,
              span: 12,
              props: { title: '下钻订单' },
              binding: { plan_id: 'pl_detail', rows: 'groups', columns: ['ou_order', 'ou_net'] },
            },
          ],
        },
      ],
    }

    const interaction: Interaction = {
      schema: 'tao.interaction/1.0',
      variables: [
        {
          id: 'va_region',
          type: 'member',
          label: '区域',
          scope: { kind: 'board' },
          default: null,
          members_from: { plan_id: 'pl_sales', param_id: 'pa_region' },
          targets: [{ widget_id: 'wg_kpi', param_id: 'pa_region' }],
        },
        {
          id: 'va_kw',
          type: 'search',
          label: '关键词',
          scope: { kind: 'board' },
          default: null,
          targets: [{ widget_id: 'wg_detail_tbl', param_id: 'pa_kw' }],
        },
        {
          id: 'va_month',
          type: 'time_window',
          label: '月份',
          scope: { kind: 'board' },
          default: null,
          targets: [{ widget_id: 'wg_kpi', param_id: 'pa_month' }],
        },
      ],
      rules: [
        {
          id: 'ir_bar_sel',
          on: { widget_id: 'wg_chart', event: 'select' },
          do: { action: 'set_variable', variable_id: 'va_region', from_output: 'ou_region', toggle: true },
        },
        {
          id: 'ir_drill',
          on: { widget_id: 'wg_table', event: 'row_action' },
          do: {
            action: 'open_panel',
            panel_id: 'pn_orders',
            title_output: 'ou_region',
            map: [{ widget_id: 'wg_drill_tbl', param_id: 'pa_region', from_output: 'ou_region' }],
            back: { focus_widget_id: 'wg_table' },
          },
        },
        {
          id: 'ir_go_p2',
          on: { widget_id: 'wg_act', event: 'click' },
          do: { action: 'go_to_page', page_id: 'pg_2' },
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'draft', boardId: 'bd_1' },
      page,
      interaction,
      calibers: [
        {
          caliber_id: 'cb_net',
          term: '实收',
          statement: '实际支付金额减退款金额',
          lines: [{ item: '退款', text: '按退款金额合计', changed_from: '按申请金额合计' }],
        },
      ],
    })

    await waitForQueries()

    // 1. 多页签栏展示
    expect(wrapper.find('[data-testid="board-tabs"]').exists()).toBe(true)

    // 2. 11 类组件均成功挂载（不含第 2 页的明细表，在当前页已有全部 11 种）
    const expectedTypes = [
      'heading',
      'text',
      'filter_bar',
      'select_filter',
      'segment_filter',
      'search_box',
      'kpi',
      'chart',
      'donut',
      'table',
      'action',
    ]
    for (const t of expectedTypes) {
      expect(wrapper.find(`[data-widget-type="${t}"]`).exists()).toBe(true)
    }

    // 3. text 严禁 v-html，HTML 标签原样作为文本渲染
    const textSection = wrapper.find('[data-widget-type="text"]')
    expect(textSection.find('img').exists()).toBe(false)
    expect(textSection.text()).toContain('<img src=x onerror=alert(1)>纯文本说明')

    // 4. heading 展开/收起口径说明
    expect(wrapper.find('[data-testid="heading-caliber-detail"]').exists()).toBe(false)
    await wrapper.find('[data-testid="heading-caliber-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="heading-caliber-detail"]').text()).toContain('实际支付金额减退款金额')
    expect(wrapper.find('[data-testid="heading-caliber-detail"]').text()).toContain('原口径：按申请金额合计')

    // 5. 草稿预览 notices 与环形图截断提示
    expect(wrapper.text()).toContain('存在未匹配订单的退款记录')
    expect(wrapper.text()).toContain('建议改用柱状图')

    // 6. select_filter 打开下拉查看 truncated 提示，segment_filter / search_box / month 与重置闭环
    await wrapper.find('[data-widget-type="select_filter"] [data-testid="select-filter-trigger"]').trigger('click')
    await waitForQueries()
    expect(wrapper.find('[data-testid="select-filter-truncated"]').exists()).toBe(true)

    const searchInput = wrapper.find('[data-widget-type="search_box"] [data-testid="search-box-input"]')
    await searchInput.setValue('ORD-001')
    await searchInput.trigger('keydown.enter')
    await waitForQueries(20)
    expect(wrapper.find('[data-testid="filter-bar-reset"]').exists()).toBe(true)
    await wrapper.find('[data-testid="filter-bar-reset"]').trigger('click')
    await waitForQueries(20)
    expect((searchInput.element as HTMLInputElement).value).toBe('')

    expect(wrapper.findAll('[data-testid="chart-container"]')).toHaveLength(2)
    // 7. 图表点击触发 select 联动并支持再次点击取消
    await wrapper.find('[data-testid="chart-select-item-0"]').trigger('click')
    await waitForQueries()
    expect(wrapper.find('[data-testid="chart-highlight-indicator"]').text()).toContain('甲')
    await wrapper.find('[data-testid="chart-select-item-0"]').trigger('click')
    expect(wrapper.find('[data-testid="chart-highlight-indicator"]').exists()).toBe(false)

    // 8. 表格行按钮打开下钻面板（携带 purpose: 'drill' 与映射参数），关闭后恢复焦点
    await wrapper.find('[data-testid="table-row-action-btn"]').trigger('click')
    await waitForQueries()
    expect(wrapper.find('[data-testid="drill-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="drill-panel-subtitle"]').text()).toBe('甲')
    expect(drillBodies[0]).toMatchObject({ purpose: 'drill', params: { pa_region: ['甲'] } })

    await wrapper.find('[data-testid="drill-panel-close"]').trigger('click')
    await waitForQueries(20)
    expect(wrapper.find('[data-testid="drill-panel"]').exists()).toBe(false)
    expect(document.activeElement?.getAttribute('data-widget-id')).toBe('wg_table')

    // 9. 点击 KPI 打开执行依据抽屉
    await wrapper.find('[data-testid="kpi-value-trigger"]').trigger('click')
    await waitForQueries()
    expect(wrapper.find('[data-testid="evidence-drawer"]').exists()).toBe(true)
    await wrapper.find('[data-testid="evidence-drawer-close"]').trigger('click')

    // 10. 操作按钮触发 go_to_page 切换页签并验证明细游标翻页
    await wrapper.find('[data-testid="action-widget-btn"]').trigger('click')
    await waitForQueries()
    expect(wrapper.text()).toContain('ORD-001')
    await wrapper.find('[data-testid="table-next-page"]').trigger('click')
    await waitForQueries()
    expect(wrapper.text()).toContain('ORD-002')
    await wrapper.find('[data-testid="table-prev-page"]').trigger('click')
    await waitForQueries()
    expect(wrapper.text()).toContain('ORD-001')

    wrapper.unmount()
  })
})

describe('BoardRenderer 组件级五态、错误隔离、访客边界与整页级错误', () => {
  it('coverage.state === none 显示“该时段暂无数据”且绝不显示 0；rows 为空显示“没有符合条件的数据”', async () => {
    server.use(
      http.post('/api/v1/versions/:versionId/plans/:planId/data', ({ params }) => {
        if (params.planId === 'pl_no_cov') {
          return HttpResponse.json({
            ...BASE_DATA,
            plan_id: 'pl_no_cov',
            coverage: { state: 'none', latest: '2026-11-30T23:59:59' },
            rows: [],
            // 即使响应里带 totals 为 0，前端也不得渲染出 0
            totals: [null, '0.00', 0],
          })
        }
        return HttpResponse.json({
          ...BASE_DATA,
          plan_id: 'pl_empty',
          coverage: { state: 'full', latest: '2026-12-26T12:00:00' },
          rows: [],
          totals: null,
        })
      }),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '五态',
          widgets: [
            {
              id: 'wg_nocov',
              type: 'kpi',
              v: 1,
              span: 6,
              props: { title: '未来月份实收', prefix: '¥' },
              binding: { plan_id: 'pl_no_cov', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_empty',
              type: 'table',
              v: 1,
              span: 6,
              props: { title: '筛选为空明细' },
              binding: { plan_id: 'pl_empty', rows: 'groups', columns: ['ou_region', 'ou_net'] },
            },
          ],
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'version', versionId: 'vr_1' },
      page,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
    })

    await waitForQueries()

    const noCovCard = wrapper.find('[data-widget-id="wg_nocov"]')
    expect(noCovCard.attributes('data-widget-state')).toBe('no_coverage')
    expect(noCovCard.text()).toContain('该时段暂无数据')
    expect(noCovCard.find('[data-testid="kpi-value"]').exists()).toBe(false)
    expect(noCovCard.text()).not.toContain('¥0')

    const emptyCard = wrapper.find('[data-widget-id="wg_empty"]')
    expect(emptyCard.attributes('data-widget-state')).toBe('empty')
    expect(emptyCard.text()).toContain('没有符合条件的数据')

    wrapper.unmount()
  })

  it('单组件错误严格隔离不影响健康组件，且出错时隐藏旧数据', async () => {
    let healthyCalls = 0
    server.use(
      http.post('/api/v1/versions/:versionId/plans/:planId/data', ({ params }) => {
        if (params.planId === 'pl_inconclusive') {
          return HttpResponse.json(
            {
              code: 'VERIFICATION_INCONCLUSIVE',
              title: '结果未核实',
              status: 409,
              detail: '数据库复核后仍不一致',
              retryable: true,
              details: { same_diff: true },
            },
            { status: 409 },
          )
        }
        if (params.planId === 'pl_insufficient') {
          return HttpResponse.json(
            {
              code: 'VERIFICATION_INSUFFICIENT',
              title: '缺少核对依据',
              status: 409,
              detail: '订单表业务键尚未核实',
              retryable: false,
              details: { unverified: ['基表业务标识唯一性', '分组键校验和'] },
            },
            { status: 409 },
          )
        }
        healthyCalls += 1
        if (healthyCalls === 2) {
          return HttpResponse.json(
            {
              code: 'ACCESS_REVOKED',
              title: '没有权限查看这部分数据',
              status: 403,
              detail: '来源授权已被收回',
              retryable: false,
            },
            { status: 403 },
          )
        }
        return HttpResponse.json(BASE_DATA)
      }),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '隔离测试',
          widgets: [
            {
              id: 'wg_ok',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '健康指标', prefix: '¥' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_inc',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '未核实指标' },
              binding: { plan_id: 'pl_inconclusive', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_ins',
              type: 'kpi',
              v: 1,
              span: 4,
              props: { title: '依据不足指标' },
              binding: { plan_id: 'pl_insufficient', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_ref',
              type: 'action',
              v: 1,
              span: 3,
              props: { label: '刷新', kind: 'refresh' },
            },
          ],
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'version', versionId: 'vr_1' },
      page,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
    })

    await waitForQueries()

    // 健康组件照常显示
    const okCard = wrapper.find('[data-widget-id="wg_ok"]')
    expect(okCard.attributes('data-widget-state')).toBe('ready')
    expect(okCard.text()).toContain('¥170.00')

    // 未核实组件展示琥珀提示、两次差异相同建议及“重新核对”按钮
    const incCard = wrapper.find('[data-widget-id="wg_inc"]')
    expect(incCard.attributes('data-widget-state')).toBe('error')
    expect(incCard.text()).toContain('结果未核实')
    expect(incCard.text()).toContain('两次差异相同，建议先检查关联关系和计算口径')
    expect(incCard.text()).toContain('重新核对')

    // 依据不足组件逐条列出未验证项且无数字
    const insCard = wrapper.find('[data-widget-id="wg_ins"]')
    expect(insCard.text()).toContain('基表业务标识唯一性')
    expect(insCard.text()).toContain('分组键校验和')

    // 刷新后原健康组件遭遇 ACCESS_REVOKED -> 立即清空旧值 ¥170.00
    await wrapper.find('[data-testid="action-widget-btn"]').trigger('click')
    await waitForQueries()
    expect(okCard.attributes('data-widget-state')).toBe('error')
    expect(okCard.text()).not.toContain('¥170.00')
    expect(okCard.text()).toContain('没有权限查看这部分数据')

    wrapper.unmount()
  })

  it('慢查询超过 3 秒提示“来源较忙，正在排队”', async () => {
    vi.useFakeTimers()
    server.use(
      http.post('/api/v1/versions/:versionId/plans/:planId/data', async () => {
        await delay(5000)
        return HttpResponse.json(BASE_DATA)
      }),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '慢查询',
          widgets: [
            {
              id: 'wg_slow',
              type: 'kpi',
              v: 1,
              span: 6,
              props: { title: '排队指标' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
            },
          ],
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'version', versionId: 'vr_1' },
      page,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
    })

    await flushPromises()
    expect(wrapper.find('[data-testid="slow-queue-notice"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(3100)
    await flushPromises()
    expect(wrapper.find('[data-testid="slow-queue-notice"]').text()).toContain('来源较忙，正在排队')

    wrapper.unmount()
  })

  it('访客只读模式隐藏执行依据按钮与核对差异，收到 SHARE_ENDED 立即回调 onPageError 并清空数据', async () => {
    const onPageError = vi.fn()
    server.use(
      http.post('/api/v1/share/:shareId/plans/:planId/data', ({ params }) => {
        if (params.planId === 'pl_verify_failed') {
          return HttpResponse.json(
            {
              code: 'VERIFICATION_FAILED',
              title: '结果与独立核对不一致',
              status: 409,
              detail: '核对未通过',
              retryable: false,
              details: {
                execution_id: 'ex_bad',
                diff: [
                  {
                    group: ['甲'],
                    values: [{ label: '实收', baseline: '70.00', actual: '100.00', delta: '30.00' }],
                  },
                ],
              },
            },
            { status: 409 },
          )
        }
        if (params.planId === 'pl_ended') {
          return HttpResponse.json(
            {
              code: 'SHARE_ENDED',
              title: '链接已失效',
              status: 410,
              detail: '分享已失效',
              retryable: false,
            },
            { status: 410 },
          )
        }
        return HttpResponse.json(BASE_DATA)
      }),
    )

    const page: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '分享页',
          widgets: [
            {
              id: 'wg_guest_ok',
              type: 'kpi',
              v: 1,
              span: 6,
              props: { title: '访客指标', prefix: '¥' },
              binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
            },
            {
              id: 'wg_guest_bad',
              type: 'kpi',
              v: 1,
              span: 6,
              props: { title: '访客核对失败' },
              binding: { plan_id: 'pl_verify_failed', rows: 'total', value: 'ou_net' },
            },
          ],
        },
      ],
    }

    const { wrapper } = mountRenderer({
      context: { kind: 'share', shareId: 'sh_1', bindingNo: 1 },
      page,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
      readonlyGuest: true,
      onPageError,
    })

    await waitForQueries()

    // 访客不显示查看依据按钮，也不展示 details.diff
    expect(wrapper.find('[data-testid="open-evidence-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="kpi-value-trigger"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('查看核对依据')
    expect(wrapper.text()).not.toContain('30.00')

    wrapper.unmount()

    // 触发整页级错误 SHARE_ENDED：立即回调 onPageError 并清空所有展示数据
    const endedPage: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [
        {
          id: 'pg_1',
          title: '失效页',
          widgets: [
            {
              id: 'wg_end',
              type: 'kpi',
              v: 1,
              span: 12,
              props: { title: '失效指标' },
              binding: { plan_id: 'pl_ended', rows: 'total', value: 'ou_net' },
            },
          ],
        },
      ],
    }

    const { wrapper: w2 } = mountRenderer({
      context: { kind: 'share', shareId: 'sh_1' },
      page: endedPage,
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
      readonlyGuest: true,
      onPageError,
    })

    await waitForQueries()
    expect(onPageError).toHaveBeenCalledWith('SHARE_ENDED')
    expect(w2.find('[data-widget-id="wg_end"]').attributes('data-widget-state')).toBe('blocked')
    w2.unmount()

    // 验证版本上下文收到 DATA_VERSION_CHANGED 也会立即回调 onPageError 并清空数据
    server.use(
      http.post('/api/v1/versions/:versionId/plans/:planId/data', () =>
        HttpResponse.json(
          {
            code: 'DATA_VERSION_CHANGED',
            title: '数据已更新',
            status: 409,
            detail: '文件版本已切换，请重载页面',
            retryable: false,
          },
          { status: 409 },
        ),
      ),
    )
    const { wrapper: w3 } = mountRenderer({
      context: { kind: 'version', versionId: 'vr_2', bindingNo: 1 },
      page: {
        schema: 'tao.page/1.0',
        pages: [
          {
            id: 'pg_1',
            title: '折线图版本切换',
            widgets: [
              {
                id: 'wg_line',
                type: 'chart',
                v: 1,
                span: 12,
                props: { title: '趋势折线', variant: 'line' },
                binding: { plan_id: 'pl_trend', rows: 'groups', category: 'ou_month', values: ['ou_net'] },
              },
            ],
          },
        ],
      },
      interaction: { schema: 'tao.interaction/1.0', variables: [], rules: [] },
      onPageError,
    })
    await waitForQueries()
    expect(onPageError).toHaveBeenCalledWith('DATA_VERSION_CHANGED')
    expect(w3.find('[data-widget-id="wg_line"]').attributes('data-widget-state')).toBe('blocked')
    w3.unmount()
  })
})
