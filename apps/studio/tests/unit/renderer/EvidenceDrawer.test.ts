/** `EvidenceDrawer` 执行依据抽屉单元测试。 */
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { HttpResponse, http } from 'msw'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { rememberTokens } from '@/api/client'
import { server } from '@/mocks/server'
import EvidenceDrawer from '@/renderer/EvidenceDrawer.vue'
import type { ExecutionDetail, VerificationDiff } from '@/renderer/types'

function createDiffs(count: number): VerificationDiff[] {
  return Array.from({ length: count }, (_, idx) => ({
    group: [`区域-${idx + 1}`],
    values: [
      {
        label: '实收',
        baseline: `${100 + idx}.00`,
        actual: `${110 + idx}.00`,
        delta: '10.00',
      },
    ],
  }))
}

const RICH_EXECUTION: ExecutionDetail = {
  id: 'ex_detail_99',
  board_id: 'bd_1',
  version_id: null,
  version_no: null,
  plan_id: 'pl_sales',
  plan_title: '各区实收核对',
  purpose: 'preview',
  actor: { kind: 'user', name: '林夏' },
  process: 'web',
  source: { id: 'src_excel', name: 'Q4 销售台账.xlsx', file_version_no: 2 },
  params: {},
  window: { from: '2026-12-01T00:00:00', to: '2027-01-01T00:00:00' },
  status: 'succeeded',
  error_code: null,
  reason_code: 'MISMATCH_FIRST',
  verification: 'failed',
  round: 2,
  retry_of: 'ex_detail_98',
  read_mode: 'file',
  row_count: 25,
  queued_at: '2026-12-26T12:00:00+08:00',
  read_at: '2026-12-26T12:00:03+08:00',
  finished_at: '2026-12-26T12:00:04+08:00',
  calibers: [
    {
      caliber_id: 'cb_net',
      term: '实收',
      statement: '实际支付金额减退款金额',
      lines: [
        {
          item: '退款金额',
          text: '退款表的“退款金额”',
          changed_from: '退款表的“申请金额”',
        },
      ],
    },
  ],
  fields: [
    {
      table_name: '订单表',
      table_physical_name: 'orders',
      name: '实付金额',
      physical_name: 'paid_amount',
    },
    {
      table_name: 'CSV 数据',
      table_physical_name: null,
      name: '退款金额',
      physical_name: 'refund_amount',
    },
  ],
  checks: [
    {
      code: 'totals',
      label: '总额核对',
      result: 'passed',
      baseline: '170.00',
      actual: '170.00',
      note: null,
    },
    {
      code: 'group_values',
      label: '分组金额核对',
      result: 'failed',
      baseline: '甲 70 / 乙 100',
      actual: '甲 100 / 乙 70',
      note: '退款关联系错位',
    },
  ],
  unverified: ['外键唯一性未验证'],
  // 故意传入 25 组，验证前端截断为最多 20 组
  diff: createDiffs(25),
}

function mountDrawer(props: { executionId: string | null; open: boolean; outputId?: string }) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 0 } },
  })
  return mount(EvidenceDrawer, {
    props,
    global: {
      plugins: [[VueQueryPlugin, { queryClient }]],
    },
  })
}

async function waitForFetch() {
  await flushPromises()
  await new Promise((r) => setTimeout(r, 40))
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
})

afterAll(() => {
  server.close()
})

describe('EvidenceDrawer 执行依据抽屉', () => {
  it('关闭时不发请求，打开后完整展示来源、文件版本、口径、双语字段、总额巧合相等提示、未验证项与最多 20 组差异', async () => {
    let calls = 0
    server.use(
      http.get('/api/v1/executions/:executionId', () => {
        calls += 1
        return HttpResponse.json(RICH_EXECUTION)
      }),
    )

    const wrapper = mountDrawer({ executionId: 'ex_detail_99', open: false })
    await waitForFetch()
    expect(calls).toBe(0)
    expect(wrapper.find('[data-testid="evidence-drawer"]').exists()).toBe(false)

    await wrapper.setProps({ open: true })
    await waitForFetch()
    expect(calls).toBe(1)

    const text = wrapper.text()
    expect(text).toContain('Q4 销售台账.xlsx')
    expect(text).toContain('F2')
    expect(text).toContain('2026-12-26 12:00:03')
    expect(text).toContain('固定文件版本读取')
    expect(text).toContain('第 2 轮')
    // 口径与变更前后
    expect(text).toContain('实际支付金额减退款金额')
    expect(text).toContain('变更前：退款表的“申请金额”')
    // 真实字段名 + 中文业务名（含 CSV 无表名场景）
    expect(text).toContain('orders.paid_amount')
    expect(text).toContain('订单表 · 实付金额')
    expect(text).toContain('refund_amount')
    expect(text).toContain('CSV 数据 · 退款金额')
    // 总额巧合相等提示
    expect(wrapper.find('[data-testid="evidence-coincidental-totals"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="evidence-coincidental-totals"]').text()).toContain('总额巧合相等')
    // 未验证项
    expect(wrapper.find('[data-testid="evidence-unverified"]').text()).toContain('外键唯一性未验证')
    // 差异表最多 20 组
    expect(wrapper.findAll('[data-testid="evidence-diff-row"]')).toHaveLength(20)

    // 点击关闭按钮发出 update:open 与 close
    await wrapper.find('[data-testid="evidence-drawer-close"]').trigger('click')
    expect(wrapper.emitted('update:open')?.[0]).toEqual([false])
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('支持 Esc 快捷键关闭与实时数据库无文件版本展示', async () => {
    server.use(
      http.get('/api/v1/executions/:executionId', () =>
        HttpResponse.json({
          ...RICH_EXECUTION,
          id: 'ex_live_1',
          verification: 'passed',
          read_mode: 'live',
          round: 1,
          source: { id: 'src_db', name: '销售订单主库', file_version_no: null },
          checks: [
            {
              code: 'totals',
              label: '总额核对',
              result: 'passed',
              baseline: '170.00',
              actual: '170.00',
              note: null,
            },
          ],
          unverified: [],
          diff: [],
        }),
      ),
    )

    const wrapper = mountDrawer({ executionId: 'ex_live_1', open: true })
    await waitForFetch()

    expect(wrapper.text()).toContain('独立核对通过')
    expect(wrapper.text()).toContain('实时数据库（无文件版本）')
    expect(wrapper.text()).toContain('实时依次读取（不保证同一时点）')
    expect(wrapper.find('[data-testid="evidence-coincidental-totals"]').exists()).toBe(false)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('接口报错时呈现错误态且不崩溃', async () => {
    server.use(
      http.get('/api/v1/executions/:executionId', () =>
        HttpResponse.json(
          {
            code: 'NOT_FOUND',
            title: '执行记录不存在',
            status: 404,
            detail: '找不到对应的执行依据',
            retryable: false,
          },
          { status: 404 },
        ),
      ),
    )

    const wrapper = mountDrawer({ executionId: 'ex_missing', open: true })
    await waitForFetch()

    expect(wrapper.find('[data-testid="evidence-error"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('找不到对应的执行依据')
  })
})

it('结果引用使用原参数重查当前草稿，合计仅取服务端结果', async () => {
  let body: unknown
  server.use(
    http.get('/api/v1/executions/:executionId', () => HttpResponse.json({
      ...RICH_EXECUTION, verification: 'passed', params: { area: '东' },
    })),
    http.post('/api/v1/boards/bd_1/draft/plans/pl_sales/data', async ({ request }) => {
      body = await request.json()
      return HttpResponse.json({ plan_id: 'pl_sales', verification: 'passed', read_at: '2026-12-27T23:39:55Z',
        columns: [{ id: 'ou_region', label: '区域', type: 'text' },{ id: 'ou_due', label: '应收', type: 'decimal' }],
        rows: [['东','12.34']], totals: [null,'56.78'], truncated: true })
    }),
  )
  const wrapper = mountDrawer({ executionId: 'ex_detail_99', open: true, outputId: 'ou_due' })
  await waitForFetch()
  expect(body).toEqual({ purpose: 'render', params: { area: '东' } })
  expect(wrapper.get('[data-execution-result] tbody').text()).toContain('12.34')
  expect(wrapper.get('[data-execution-result] tfoot').text()).toContain('合计56.78')
  wrapper.unmount()
})
