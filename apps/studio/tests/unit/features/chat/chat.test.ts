/**
 * AI 对话（Vercel AI SDK 7 + `@ai-sdk/vue` 4）、输入框底栏与新建看板首页单元测试（P-03 / P-07 / P-08）。
 *
 * 覆盖：
 * - 自定义 `TaoChatTransport` + `useTaoChat` 消费 `x-vercel-ai-ui-message-stream: v1` SSE 流与全部 9 种 `data-*` 片段；
 * - 断线后 `reconnectToStream` 从头重放并按同一 `messageId` 与 `data-*` 的 `id` 原地合并，消息不重复；
 * - 追问选项/自由输入回答、问题清单排除与恢复、任务取消与断点重试、加载更早一页历史、未授权 AI 锁态；
 * - `ModelComposer` 动态隐藏空 `reasoning_levels` 与真实上下文用量圆环（缺失不伪造）；
 * - `NewBoardHomeView` 单源互斥首发、失败重试复用同一个 `client_message_id` 与助手离线提示。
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
import { resetMockState, setMockSystemStatus, setMockUser } from '@/mocks/data'
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import ChatMarkdown from '@/features/chat/ChatMarkdown.vue'
import ChatRail from '@/features/chat/ChatRail.vue'
import ModelComposer from '@/features/chat/ModelComposer.vue'
import NewBoardHomeView from '@/features/chat/NewBoardHomeView.vue'
import { formatTokenCount } from '@/features/chat/types'

type Schemas = components['schemas']

let mounted: VueWrapper | null = null

/** 构造标准 `text/event-stream`（`x-vercel-ai-ui-message-stream: v1`）响应。 */
function sseResponse(lines: string[], extraHeaders: Record<string, string> = {}, hold?: Promise<void>): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      for (const block of lines) {
        controller.enqueue(encoder.encode(block))
      }
      if (hold) await hold
      controller.close()
    },
  })
  return new Response(stream, {
    status: 200,
    headers: {
      'Content-Type': 'text/event-stream',
      'x-vercel-ai-ui-message-stream': 'v1',
      ...extraHeaders,
    },
  })
}

function sseData(id: string, payload: unknown): string {
  return `id: ${id}\ndata: ${JSON.stringify(payload)}\n\n`
}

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

describe('ChatRail 与 Vercel AI SDK 7 + @ai-sdk/vue 4 对话流（P-07 / P-08）', () => {
  it('业务助手将模型与档位写入当前会话，失败时恢复服务端选择', async () => {
    setMockUser('linxia')
    const patches: Schemas['ConversationUpdate'][] = []
    server.use(
      http.patch('/api/v1/conversations/cv_sales_q4', async ({ request }) => {
        const patch = (await request.json()) as Schemas['ConversationUpdate']
        patches.push(patch)
        if (patches.length === 2) return problemResponse('INTERNAL', '模拟保存失败')
        return HttpResponse.json({
          id: 'cv_sales_q4', kind: 'business', board_id: 'bd_sales_q4', source_id: 'sr_pg_sales',
          ...patch, assistant: { available: true, reason: null },
        })
      }),
    )
    const wrapper = mount(ChatRail, {
      props: { conversationId: 'cv_sales_q4' },
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper
    const model = () => wrapper.get<HTMLSelectElement>('[data-model-select]')
    const effort = () => wrapper.get<HTMLSelectElement>('[data-reasoning-select]')
    await vi.waitFor(() => {
      expect(model().element.disabled).toBe(false)
      expect(effort().element.value).toBe('medium')
    })
    await model().setValue('md_deepseek_reasoner')
    await vi.waitFor(() => {
      expect(patches[0]).toEqual({ model_id: 'md_deepseek_reasoner', reasoning_effort: 'medium' })
      expect(model().element.disabled).toBe(false)
    })
    await effort().setValue('high')
    await vi.waitFor(() => {
      expect(patches[1]).toEqual({ model_id: 'md_deepseek_reasoner', reasoning_effort: 'high' })
      expect(effort().element.value).toBe('medium')
    })
  })

  it('消费 UIMessageChunk SSE 流并完整渲染全部 9 种 data-* 片段与回调', async () => {
    setMockUser('linxia')

    server.use(
      http.get('/api/v1/conversations/cv_all_parts/messages', () =>
        HttpResponse.json<Schemas['MessageHistory']>({
          conversation: {
            id: 'cv_all_parts',
            kind: 'business',
            board_id: 'bd_sales_q4',
            source_id: 'sr_pg_sales',
            model_id: 'md_deepseek_chat',
            reasoning_effort: 'medium',
            assistant: { available: true, reason: null },
          },
          items: [],
          questions: [],
          clarifications: [],
          task: null,
          next_cursor: null,
        }),
      ),
      http.post('/api/v1/conversations/cv_all_parts/messages', () =>
        HttpResponse.json<Schemas['MessageAccepted']>(
          { message_id: 'mg_u_1', task_id: 'tk_all_1' },
          { status: 202 },
        ),
      ),
      http.get('/api/v1/conversations/cv_all_parts/stream', () =>
        sseResponse([
          sseData('mg_a_1:1', { type: 'start', messageId: 'mg_a_1' }),
          sseData('mg_a_1:2', {
            type: 'data-task',
            id: 'tk_all_1',
            data: { status: 'running', stage: 'understanding' },
          }),
          sseData('mg_a_1:2a', { type: 'data-process', id: 'pr_1',
            data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '已收到模型回复。' } }),
          sseData('mg_a_1:2b', { type: 'data-process', id: 'pr_2',
            data: { kind: 'tool', state: 'running', title: '执行分析', summary: '等待返回。' } }),
          sseData('mg_a_1:2c', { type: 'data-process', id: 'pr_2',
            data: { kind: 'tool', state: 'failed', title: '执行分析', summary: '计划未通过校验。' } }),
          sseData('mg_a_1:3', {
            type: 'data-questions',
            id: 'cv_all_parts',
            data: {
              items: [
                { id: 'qs_1', text: '本月各区销售额', window: '2026-12', status: 'waiting_user' },
                { id: 'qs_2', text: '上上月退订单', window: '2026-10', status: 'waiting_admin' },
              ],
            },
          }),
          ': ping\n\n',
          sseData('mg_a_1:4', { type: 'text-start', id: 't1' }),
          sseData('mg_a_1:5', { type: 'text-delta', id: 't1', delta: '收到两个问题，请先确认口径。**ou_net**' }),
          sseData('mg_a_1:6', { type: 'text-end', id: 't1' }),
          sseData('mg_a_1:7', {
            type: 'data-clarification',
            id: 'cl_01',
            data: {
              kind: 'choice',
              prompt: '销售额按哪种口径计算？',
              options: [
                {
                  id: 'op_net',
                  label: '实收，扣除退款',
                  lines: [{ item: '计算公式', text: '实付金额 - 退款金额' }],
                },
              ],
              free_text: true,
              question_ids: ['qs_1'],
              status: 'open',
            },
          }),
          sseData('mg_a_1:8', {
            type: 'data-admin-request',
            id: 'rq_01',
            data: {
              ticket_no: 501,
              kind: 'relation',
              handled_by: 'admin',
              message: '退款表与订单表的关联关系尚未确认',
              question_ids: ['qs_2'],
              status: 'open',
            },
          }),
          sseData('mg_a_1:9', {
            type: 'data-verification',
            id: 'ex_01',
            data: { plan_id: 'pl_sales', status: 'passed' },
          }),
          sseData('mg_a_1:10', {
            type: 'data-result',
            id: 'rs_01',
            data: { execution_id: 'ex_01', output_id: 'ou_net', label: '净额', rows: 'total' },
          }),
          sseData('mg_a_1:11', {
            type: 'data-draft',
            id: 'bd_sales_q4',
            data: { revision: 5, widget_ids: ['wg_kpi_net', 'wg_bar_region'] },
          }),
          sseData('mg_a_1:12', {
            type: 'data-usage',
            id: 'usg_1',
            data: { used_tokens: 32000, total_tokens: 128000, cached_tokens: 16000 },
          }),
          // 同 id 原地覆盖 data-task 为终态
          sseData('mg_a_1:13', {
            type: 'data-task',
            id: 'tk_all_1',
            data: { status: 'finished', stage: null },
          }),
          sseData('mg_a_1:14', { type: 'finish' }),
          'data: [DONE]\n\n',
        ]),
      ),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(ChatRail, {
      props: {
        conversationId: 'cv_all_parts',
        sourceName: '销售订单库',
      },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    await vi.waitFor(() => {
      const input = wrapper.find('[data-composer-input]')
      expect(input.exists()).toBe(true)
      expect((input.element as HTMLTextAreaElement).disabled).toBe(false)
    })

    await wrapper.find('[data-composer-input]').setValue('本月各区销售额是多少，上上月退订单多少')
    await wrapper.find('[data-composer-submit]').trigger('click')

    // 校验 9 种 data-* 片段全部正确渲染
    await vi.waitFor(() => {
      expect(wrapper.find('[data-message-id="mg_a_1"]').exists()).toBe(true)
      expect(wrapper.find('[data-part-task="tk_all_1"]').text()).toContain('已完成')
      expect(wrapper.find('[data-part-questions="cv_all_parts"]').exists()).toBe(true)
      expect(wrapper.find('[data-part-clarification="cl_01"]').text()).toContain('实付金额 - 退款金额')
      expect(wrapper.find('[data-part-admin-request="rq_01"]').text()).toContain('#501')
      expect(wrapper.find('[data-part-verification="ex_01"]').text()).toContain('核对通过')
      expect(wrapper.get('[data-message-role="assistant"] [data-part-text] strong').text()).toBe('净额')
      expect(wrapper.get('[data-part-result="rs_01"]').text()).toContain('净额')
      expect(wrapper.get('[data-part-result="rs_01"]').text()).not.toMatch(/ou_net|ex_01/)
      expect(wrapper.find('[data-part-draft="bd_sales_q4"]').text()).toContain('修订 #5')
      expect(wrapper.find('[data-usage-ring]').exists()).toBe(true)
    })

    // data-task 同 id 仅存在 1 份（原地更新）
    expect(wrapper.findAll('[data-part-task="tk_all_1"]')).toHaveLength(1)
    // data-draft 触发画布刷新回调
    expect(wrapper.emitted('draft-updated')?.[0]?.[0]).toEqual({
      revision: 5,
      widget_ids: ['wg_kpi_net', 'wg_bar_region'],
    })
    // 点击结果引用触发查看依据回调
    const progress = wrapper.findAll('[data-process]')
    expect(progress.map(p => p.attributes('data-state'))).toEqual(['succeeded', 'failed'])
    expect(progress[0]!.text()).toContain('进展')
    const button = wrapper.get('[data-process-block] button')
    expect(button.text()).toContain('操作失败')
    expect(progress[0]!.element.closest('[hidden]')).not.toBeNull()
    expect(wrapper.get('[data-part-result]').isVisible()).toBe(true)
    expect(button.attributes('aria-expanded')).toBe('false')
    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(progress[0]!.isVisible()).toBe(true)
    expect(progress[1]!.get('p').text()).toBe('计划未通过校验。')
    expect(wrapper.text()).not.toContain('本轮共')
    await wrapper.find('[data-part-result="rs_01"]').trigger('click')
    expect(wrapper.emitted('open-execution')?.[0]?.[0]).toEqual({
      execution_id: 'ex_01',
      output_id: 'ou_net',
      label: '净额',
      rows: 'total',
    })
  })

  it('断线重连后从头重放流按同一 messageId 与 data-* id 原地覆盖，不产生重复消息', async () => {
    setMockUser('linxia')
    let streamCalls = 0
    let release!: () => void
    const hold = new Promise<void>(resolve => { release = resolve })

    server.use(
      http.get('/api/v1/conversations/cv_reconnect/messages', () =>
        HttpResponse.json<Schemas['MessageHistory']>({
          conversation: {
            id: 'cv_reconnect',
            kind: 'business',
            board_id: 'bd_sales_q4',
            source_id: 'sr_pg_sales',
            model_id: 'md_deepseek_chat',
            reasoning_effort: 'medium',
            assistant: { available: true, reason: null },
          },
          items: [
            {
              id: 'mg_user_0',
              role: 'user',
              status: 'complete',
              task_id: 'tk_rc_1',
              created_at: '2026-12-27T10:00:00+08:00',
              parts: [{ type: 'text', text: '查询 12 月销售 ou_region' }],
            },
          ],
          questions: [],
          clarifications: [],
          task: {
            id: 'tk_rc_1',
            kind: 'business_turn',
            status: 'running',
            stage: 'executing',
            conversation_id: 'cv_reconnect',
            source_id: 'sr_pg_sales',
            error_code: null,
            result: null,
            cancel_requested_at: null,
            created_at: '2026-12-27T10:00:00+08:00',
            started_at: '2026-12-27T10:00:01+08:00',
            finished_at: null,
          },
          next_cursor: null,
        }),
      ),
      http.get('/api/v1/tasks/tk_rc_1', () =>
        HttpResponse.json<Schemas['TaskDetail']>({
          id: 'tk_rc_1',
          kind: 'business_turn',
          status: streamCalls < 2 ? 'running' : 'finished',
          stage: streamCalls < 2 ? 'composing' : null,
          conversation_id: 'cv_reconnect',
          source_id: 'sr_pg_sales',
          error_code: null,
          result: null,
          cancel_requested_at: null,
          created_at: '2026-12-27T10:00:00+08:00',
          started_at: '2026-12-27T10:00:01+08:00',
          finished_at: streamCalls < 2 ? null : '2026-12-27T10:00:10+08:00',
        }),
      ),
      http.get('/api/v1/conversations/cv_reconnect/stream', () => {
        streamCalls += 1
        if (streamCalls === 1) {
          // 第一次流推送一半后静默断开（无 finish）
          return sseResponse([
            sseData('mg_a_rc:1', { type: 'start', messageId: 'mg_a_rc' }),
            sseData('mg_a_rc:2', {
              type: 'data-task',
              id: 'tk_rc_1',
              data: { status: 'running', stage: 'executing' },
            }),
            sseData('mg_a_rc:2p', { type: 'data-process', id: 'pr_0',
              data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '收到回复。', notes: ['公开说明。\n第二行。'] } }),
            sseData('mg_a_rc:2a', { type: 'data-process', id: 'pr_1',
              data: { kind: 'tool', state: 'running', title: '搜索目录', summary: '等待响应。' } }),
            sseData('mg_a_rc:3', { type: 'text-start', id: 't1' }),
            sseData('mg_a_rc:4', { type: 'text-delta', id: 't1', delta: '正在执行查询，' }),
          ], {}, hold)
        }
        // 第二次重连从同一 messageId 开头完整重放并补充后半段
        return sseResponse([
          sseData('mg_a_rc:1', { type: 'start', messageId: 'mg_a_rc' }),
          sseData('mg_a_rc:2', {
            type: 'data-task',
            id: 'tk_rc_1',
            data: { status: 'running', stage: 'executing' },
          }),
          sseData('mg_a_rc:2p', { type: 'data-process', id: 'pr_0',
              data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '收到回复。', notes: ['公开说明。\n第二行。'] } }),
            sseData('mg_a_rc:2a', { type: 'data-process', id: 'pr_1',
              data: { kind: 'tool', state: 'running', title: '搜索目录', summary: '等待响应。' } }),
            sseData('mg_a_rc:3', { type: 'text-start', id: 't1' }),
          sseData('mg_a_rc:4', { type: 'text-delta', id: 't1', delta: '正在执行查询，' }),
          sseData('mg_a_rc:4a', { type: 'text-end', id: 't1' }),
          sseData('mg_a_rc:4b', { type: 'data-process', id: 'pr_2',
            data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '已收到回复。' } }),
          sseData('mg_a_rc:4c', { type: 'data-process', id: 'pr_3',
            data: { kind: 'tool', state: 'succeeded', title: '执行分析', summary: '完成。', debug: ['工具 submit_plan'] } }),
          sseData('mg_a_rc:4d', { type: 'text-start', id: 't2' }),
          sseData('mg_a_rc:5', { type: 'text-delta', id: 't2', delta: '核对已通过并生成图表。' }),
          sseData('mg_a_rc:6', { type: 'text-end', id: 't2' }),
          sseData('mg_a_rc:7', {
            type: 'data-task',
            id: 'tk_rc_1',
            data: { status: 'finished', stage: null },
          }),
          sseData('mg_a_rc:7a', { type: 'data-process', id: 'pr_1',
            data: { kind: 'tool', state: 'succeeded', title: '搜索目录', summary: '已搜索目录。' } }),
          sseData('mg_a_rc:8', { type: 'finish' }),
          'data: [DONE]\n\n',
        ])
      }),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(ChatRail, {
      props: { conversationId: 'cv_reconnect' },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    // 首次进入已有任务时让流保持打开，确认事件在终态之前已可见、可展开。
    try {
      await vi.waitFor(() => {
        expect(wrapper.get('[data-message-role="user"]').text()).toContain('ou_region')
        expect(wrapper.get('[data-process="pr_1"]').text()).toContain('进行中')
        expect(wrapper.get('[data-process="pr_1"]').text()).toContain('搜索目录')
        expect(wrapper.get('[data-message-role="assistant"] [data-part-text]').text()).toBe('正在执行查询，')
      })
      expect(wrapper.get('[data-process-block] button').text()).toBe('正在调用「搜索目录」')
      expect(streamCalls).toBe(1)
      await wrapper.get('[data-process-block] button').trigger('click')
    } finally {
      release()
    }
    // 等待自动重连完成并接收到终态
    await vi.waitFor(
      () => {
        expect(streamCalls).toBeGreaterThanOrEqual(2)
        expect(wrapper.find('[data-part-task="tk_rc_1"]').text()).toContain('已完成')
      },
      { timeout: 4000 },
    )

    // 关键断言：重放后仅保留 1 条助手消息，且正文不重复
    expect(wrapper.findAll('[data-process="pr_1"]')).toHaveLength(1)
    expect(wrapper.get('[data-process="pr_1"]').attributes('data-state')).toBe('succeeded')
    expect(wrapper.get('[data-process-block] button').attributes('aria-expanded')).toBe('true')
    const assistantMessages = wrapper.findAll('[data-message-id="mg_a_rc"]')
    expect(assistantMessages).toHaveLength(1)
    const turn = assistantMessages[0]!
    expect(turn.findAll('[data-process-block], [data-part-text]').map(el =>
      el.attributes('data-process-block') != null ? '过程' : el.text()
    )).toEqual(['过程', '正在执行查询，', '过程', '核对已通过并生成图表。'])
    const toggles = turn.findAll('[data-process-block] button')
    expect(toggles.map(el => el.attributes('aria-expanded'))).toEqual(['true', 'false'])
    expect(turn.get('[data-provider-notes] p').text()).toBe('公开说明。\n第二行。')
    await toggles[1]!.trigger('click')
    await toggles[0]!.trigger('click')
    expect(turn.get('[data-process="pr_3"]').isVisible()).toBe(true)
    expect(turn.get('[data-process="pr_3"]').text()).toContain('submit_plan')
    expect(turn.get('[data-process="pr_1"]').element.closest('[hidden]')).not.toBeNull()
    expect(wrapper.findAll('[data-part-task="tk_rc_1"]')).toHaveLength(1)
  })

  it('支持追问回答后继续拉流、问题本轮不处理/恢复、以及未授权 AI 时隐藏输入框', async () => {
    setMockUser('linxia')
    let excludedState = false
    let answeredOption: string | null = null

    server.use(
      http.get('/api/v1/conversations/cv_interactive/messages', () =>
        HttpResponse.json<Schemas['MessageHistory']>({
          conversation: {
            id: 'cv_interactive',
            kind: 'business',
            board_id: 'bd_sales_q4',
            source_id: 'sr_pg_sales',
            model_id: 'md_deepseek_chat',
            reasoning_effort: null,
            assistant: { available: true, reason: null },
          },
          items: [
            {
              id: 'mg_clar_1',
              role: 'assistant',
              status: 'complete',
              task_id: 'tk_int_1',
              created_at: '2026-12-27T10:00:00+08:00',
              parts: [
                {
                  type: 'data-result', id: 'rs_old_a',
                  data: { execution_id: 'ex_old', output_id: 'ou_unknown_a', rows: 'groups' },
                },
                {
                  type: 'data-result', id: 'rs_old_b',
                  data: { execution_id: 'ex_old', output_id: 'ou_unknown_b', rows: 'groups', label: 'ou_unknown_b' },
                },
                {
                  type: 'data-clarification',
                  id: 'cl_99',
                  data: {
                    kind: 'choice',
                    prompt: '请选择口径',
                    options: [
                      {
                        id: 'op_gross',
                        label: '下单金额',
                        lines: [{ item: '字段', text: '订单表.应收金额' }],
                      },
                    ],
                    free_text: true,
                    question_ids: ['qs_10'],
                    status: 'open',
                  },
                },
              ],
            },
          ],
          questions: [
            { id: 'qs_10', text: '本月销售额', window: '2026-12', status: 'waiting_user' },
            { id: 'qs_11', text: '上上月退单', window: '2026-10', status: 'pending' },
          ],
          clarifications: [],
          task: {
            id: 'tk_int_1',
            kind: 'business_turn',
            status: 'waiting_user',
            stage: 'clarifying',
            conversation_id: 'cv_interactive',
            source_id: 'sr_pg_sales',
            error_code: null,
            result: null,
            cancel_requested_at: null,
            created_at: '2026-12-27T10:00:00+08:00',
            started_at: '2026-12-27T10:00:01+08:00',
            finished_at: null,
          },
          next_cursor: null,
        }),
      ),
      http.patch('/api/v1/questions/qs_11', async ({ request }) => {
        const body = (await request.json()) as { excluded: boolean }
        excludedState = body.excluded
        return HttpResponse.json<Schemas['QuestionUpdated']>({
          question: {
            id: 'qs_11',
            text: '上上月退单',
            window: '2026-10',
            status: excludedState ? 'excluded' : 'pending',
          },
          task_id: null,
        })
      }),
      http.post('/api/v1/clarifications/cl_99/answer', async ({ request }) => {
        const body = (await request.json()) as Schemas['ClarificationAnswer']
        answeredOption = body.option_id ?? null
        return HttpResponse.json<Schemas['ClarificationAnswered']>({
          task_id: 'tk_int_1',
          message: {
            id: 'mg_u_ans',
            role: 'user',
            status: 'complete',
            task_id: 'tk_int_1',
            created_at: '2026-12-27T10:02:00+08:00',
            parts: [{ type: 'text', text: '下单金额' }],
          },
        })
      }),
      http.get('/api/v1/conversations/cv_interactive/stream', () =>
        sseResponse([
          sseData('mg_a_next:1', { type: 'start', messageId: 'mg_a_next' }),
          sseData('mg_a_next:2', { type: 'text-start', id: 't2' }),
          sseData('mg_a_next:3', { type: 'text-delta', id: 't2', delta: '已按「下单金额」完成统计。' }),
          sseData('mg_a_next:4', { type: 'text-end', id: 't2' }),
          sseData('mg_a_next:5', { type: 'finish' }),
          'data: [DONE]\n\n',
        ]),
      ),
      http.get('/api/v1/conversations/cv_locked/messages', () =>
        HttpResponse.json<Schemas['MessageHistory']>({
          conversation: {
            id: 'cv_locked',
            kind: 'admin',
            board_id: null,
            source_id: 'sr_ms_paused',
            model_id: null,
            reasoning_effort: null,
            assistant: { available: false, reason: 'AI_SCOPE_EMPTY' },
          },
          items: [],
          questions: [],
          clarifications: [],
          task: null,
          next_cursor: null,
        }),
      ),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(ChatRail, {
      props: { conversationId: 'cv_interactive' },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    // 在消息内标记 qs_11「本轮不处理」
    await vi.waitFor(() => {
      expect(wrapper.find('[data-message-id] [data-question-exclude="qs_11"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-questions-bar]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('本轮共')
    expect(wrapper.get('[data-part-result="rs_old_a"]').text()).toContain('分组结果 1')
    expect(wrapper.get('[data-part-result="rs_old_b"]').text()).toContain('分组结果 2')
    expect(wrapper.text()).not.toContain('ou_unknown')
    await wrapper.find('[data-question-exclude="qs_11"]').trigger('click')
    await vi.waitFor(() => {
      expect(excludedState).toBe(true)
      expect(wrapper.find('[data-question-restore="qs_11"]').exists()).toBe(true)
    })

    // 点击追问选项回答并拉取下一段新 messageId 流
    await wrapper.find('[data-clarification-option="op_gross"]').trigger('click')
    await vi.waitFor(() => {
      expect(answeredOption).toBe('op_gross')
      expect(wrapper.find('[data-message-id="mg_u_ans"]').exists()).toBe(true)
      expect(wrapper.find('[data-message-id="mg_a_next"]').text()).toContain('已按「下单金额」完成统计')
    })

    // 切换至未授权 AI 的数据源助手会话：清晰提示并隐藏输入框
    await wrapper.setProps({ conversationId: 'cv_locked', mode: 'admin' })
    await vi.waitFor(() => {
      expect(wrapper.find('[data-assistant-unavailable]').exists()).toBe(true)
      expect(wrapper.find('[data-model-composer]').exists()).toBe(false)
    })
  })

  it('支持加载更早一页历史消息、取消任务（先调取消接口）及失败任务断点重试', async () => {
    setMockUser('linxia')
    let cancelledTaskId: string | null = null
    let retriedTaskId: string | null = null
    let beforeCursorSeen: string | null = null

    server.use(
      http.get('/api/v1/conversations/cv_history_ops/messages', ({ request }) => {
        const before = new URL(request.url).searchParams.get('before')
        if (before) {
          beforeCursorSeen = before
          return HttpResponse.json<Schemas['MessageHistory']>({
            conversation: {
              id: 'cv_history_ops',
              kind: 'business',
              board_id: 'bd_sales_q4',
              source_id: 'sr_pg_sales',
              model_id: 'md_deepseek_chat',
              reasoning_effort: 'medium',
              assistant: { available: true, reason: null },
            },
            items: [
              {
                id: 'mg_old_1',
                role: 'user',
                status: 'complete',
                task_id: null,
                created_at: '2026-12-26T09:00:00+08:00',
                parts: [{ type: 'text', text: '更早的历史提问' }],
              },
            ],
            questions: [],
            clarifications: [],
            task: null,
            next_cursor: null,
          })
        }
        return HttpResponse.json<Schemas['MessageHistory']>({
          conversation: {
            id: 'cv_history_ops',
            kind: 'business',
            board_id: 'bd_sales_q4',
            source_id: 'sr_pg_sales',
            model_id: 'md_deepseek_chat',
            reasoning_effort: 'medium',
            assistant: { available: true, reason: null },
          },
          items: [
            {
              id: 'mg_saved', role: 'assistant', task_id: null, status: 'complete',
              created_at: '2026-12-27T09:00:00+08:00',
              parts: [
                { type: 'data-process', id: 'pr_1', data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '已返回。' } },
                { type: 'data-process', id: 'pr_2', data: { kind: 'tool', state: 'succeeded', title: '搜索目录', summary: '完成。' } },
                { type: 'text', text: '中间回复' },
                { type: 'data-process', id: 'pr_3', data: { kind: 'progress', state: 'succeeded', title: '处理对话', summary: '已返回。' } },
                { type: 'data-process', id: 'pr_4', data: { kind: 'tool', state: 'succeeded', title: '更新画布', summary: '完成。' } },
                { type: 'text', text: '最终回复' },
              ],
            },
            {
              id: 'mg_recent_1',
              role: 'assistant',
              status: 'failed',
              task_id: 'tk_fail_1',
              created_at: '2026-12-27T10:00:00+08:00',
              parts: [
                {
                  type: 'data-task',
                  id: 'tk_fail_1',
                  data: { status: 'failed', stage: 'executing' },
                },
              ],
            },
          ],
          questions: [],
          clarifications: [],
          task: {
            id: 'tk_fail_1',
            kind: 'business_turn',
            status: 'failed',
            stage: 'executing',
            conversation_id: 'cv_history_ops',
            source_id: 'sr_pg_sales',
            error_code: 'MODEL_UNAVAILABLE',
            result: null,
            cancel_requested_at: null,
            created_at: '2026-12-27T10:00:00+08:00',
            started_at: '2026-12-27T10:00:01+08:00',
            finished_at: '2026-12-27T10:00:05+08:00',
          },
          next_cursor: 'cur_page_1',
        })
      }),
      http.post('/api/v1/tasks/tk_fail_1/retry', () => {
        retriedTaskId = 'tk_fail_1'
        return HttpResponse.json<Schemas['TaskDetail']>(
          {
            id: 'tk_fail_1',
            kind: 'business_turn',
            status: 'running',
            stage: 'executing',
            conversation_id: 'cv_history_ops',
            source_id: 'sr_pg_sales',
            error_code: null,
            result: null,
            cancel_requested_at: null,
            created_at: '2026-12-27T10:00:00+08:00',
            started_at: '2026-12-27T10:00:06+08:00',
            finished_at: null,
          },
          { status: 202 },
        )
      }),
      http.post('/api/v1/tasks/tk_fail_1/cancel', () => {
        cancelledTaskId = 'tk_fail_1'
        return HttpResponse.json<Schemas['TaskDetail']>({
          id: 'tk_fail_1',
          kind: 'business_turn',
          status: 'cancelled',
          stage: null,
          conversation_id: 'cv_history_ops',
          source_id: 'sr_pg_sales',
          error_code: null,
          result: null,
          cancel_requested_at: '2026-12-27T10:00:07+08:00',
          created_at: '2026-12-27T10:00:00+08:00',
          started_at: '2026-12-27T10:00:06+08:00',
          finished_at: '2026-12-27T10:00:07+08:00',
        })
      }),
      http.get('/api/v1/conversations/cv_history_ops/stream', () => new Response(null, { status: 204 })),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mount(ChatRail, {
      props: { conversationId: 'cv_history_ops' },
      global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    // 1. 加载更早一页历史消息
    await vi.waitFor(() => {
      expect(wrapper.find('[data-load-earlier-btn]').exists()).toBe(true)
    })
    await wrapper.find('[data-load-earlier-btn]').trigger('click')
    await vi.waitFor(() => {
      expect(beforeCursorSeen).toBe('cur_page_1')
      expect(wrapper.find('[data-message-id="mg_old_1"]').text()).toContain('更早的历史提问')
    })

    const saved = wrapper.get('[data-message-id="mg_saved"]')
    expect(saved.findAll('[data-process-block], [data-part-text]').map(el =>
      el.attributes('data-process-block') != null ? el.findAll('[data-process]').length : el.text()
    )).toEqual([2, '中间回复', 2, '最终回复'])
    expect(saved.findAll('button').map(el => el.attributes('aria-expanded'))).toEqual(['false', 'false'])
    // 2. 点击断点重试失败任务 -> 进入 running 并显示取消按钮
    await wrapper.find('[data-chat-retry-task]').trigger('click')
    await vi.waitFor(() => {
      expect(retriedTaskId).toBe('tk_fail_1')
      expect(wrapper.find('[data-composer-cancel]').exists()).toBe(true)
    })

    // 3. 点击取消按钮 -> 必须先调 POST /tasks/:id/cancel
    await wrapper.find('[data-composer-cancel]').trigger('click')
    await vi.waitFor(() => {
      expect(cancelledTaskId).toBe('tk_fail_1')
      expect(wrapper.find('[data-chat-task-status]').text()).toContain('已取消')
    })
  })
})

describe('ModelComposer 推理强度动态隐藏与真实上下文用量（P-03 / P-06 / P-23）', () => {
  it('按十进制缩写上下文计数，舍入进位到 M，未知值与零分开显示', () => {
    expect([0, 999, 1_000, 1_050, 128_000].map(formatTokenCount)).toEqual([
      '0', '999', '1K', '1.1K', '128K',
    ])
    expect([999_949, 999_950, 1_000_000, 1_250_000].map(formatTokenCount)).toEqual([
      '999.9K', '1M', '1M', '1.3M',
    ])
    for (const unknown of [null, undefined, NaN, Infinity, -1]) {
      expect(formatTokenCount(unknown)).toBe('—')
    }
  })

  const TEST_MODELS: Schemas['ModelOption'][] = [
    {
      id: 'md_plain',
      display_name: '基础对话模型',
      provider_name: 'OpenAI',
      is_default: true,
      reasoning_levels: [],
      default_effort: 'off',
      context_window: 64_000,
    },
    {
      id: 'md_reason',
      display_name: '深度推理模型',
      provider_name: 'DeepSeek',
      is_default: false,
      reasoning_levels: ['low', 'medium', 'high'],
      default_effort: 'high',
      context_window: 128_000,
    },
  ]

  it('首页只显示配置的上下文窗口，不估算用量或暗选首个模型', async () => {
    const wrapper = mount(ModelComposer, {
      props: { landing: true, models: TEST_MODELS },
    })
    mounted = wrapper
    expect(wrapper.find('[data-usage-ring]').exists()).toBe(false)
    await wrapper.get('[data-usage-trigger]').trigger('focus')
    expect(wrapper.get('[data-usage-tooltip]').text()).toContain('64K tokens')
    expect(wrapper.get('[data-usage-tooltip]').text()).toContain('未开放推理档位')
    expect(wrapper.find('[data-usage-cache]').exists()).toBe(false)
    await wrapper.get('[data-usage-trigger]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-usage-tooltip]').exists()).toBe(false)
    await wrapper.setProps({ models: TEST_MODELS.map(model => ({ ...model, is_default: false })) })
    expect(wrapper.get<HTMLSelectElement>('[data-model-select]').element.value).toBe('')
    expect(wrapper.find('[data-context-window]').exists()).toBe(false)
  })

  it('所选模型 reasoning_levels 为空时隐藏推理强度，缺失用量时不伪造不显示圆环', async () => {
    const wrapper = mount(ModelComposer, {
      props: {
        models: TEST_MODELS,
        modelId: 'md_plain',
        usage: null,
      },
    })
    mounted = wrapper

    // 不支持推理档位时必须完全隐藏
    expect(wrapper.find('[data-reasoning-wrapper]').exists()).toBe(false)
    // 无用量数据时必须隐藏用量圆环，不伪造
    expect(wrapper.find('[data-usage-ring]').exists()).toBe(false)

    // 传入不完整用量（used_tokens 为 null）同样不显示
    await wrapper.setProps({
      usage: { used_tokens: null, total_tokens: 128000, cached_tokens: null },
    })
    expect(wrapper.find('[data-usage-ring]').exists()).toBe(false)

    // 切换到支持推理档位的模型后显示推理强度选择
    await wrapper.find('[data-model-select]').setValue('md_reason')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-reasoning-select]').exists()).toBe(true)
    })

    // 传入真实用量与缓存命中后显示圆环，悬停展示已用/总量/剩余与缓存命中率
    await wrapper.setProps({
      usage: { used_tokens: 40000, total_tokens: 100000, cached_tokens: 10000 },
    })
    expect(wrapper.find('[data-usage-ring]').exists()).toBe(true)
    await wrapper.find('[data-usage-ring]').trigger('mouseenter')
    const tooltip = wrapper.find('[data-usage-tooltip]')
    expect(tooltip.exists()).toBe(true)
    expect(tooltip.text()).toContain('40%')
    expect(tooltip.text()).toContain('40K')
    expect(tooltip.text()).toContain('100K')
    expect(tooltip.text()).toContain('60K')
    expect(tooltip.find('[data-usage-cache]').text()).toContain('10K')
    expect(tooltip.find('[data-usage-cache]').text()).toContain('25.0%')
  })
})

describe('NewBoardHomeView 首发 client_message_id 去重与异常提示（P-03）', () => {
  it('未选源不创建看板；首发失败重试严格沿用同一个 client_message_id 并跳转编辑页', async () => {
    setMockUser('linxia')
    const submittedIds: string[] = []
    const submitted: Schemas['BoardCreate'][] = []
    let attempts = 0

    server.use(
      http.post('/api/v1/boards', async ({ request }) => {
        const body = (await request.json()) as Schemas['BoardCreate']
        submittedIds.push(body.client_message_id)
        submitted.push(body)
        attempts += 1
        if (attempts === 1) {
          return problemResponse('INTERNAL', '模拟网络抖动失败')
        }
        return HttpResponse.json<Schemas['BoardCreated']>(
          {
            board_id: 'bd_sales_q4',
            conversation_id: 'cv_sales_q4',
            message_id: 'mg_first_1',
            task_id: 'tk_first_1',
          },
          { status: 201 },
        )
      }),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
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
      expect(wrapper.findComponent(NewBoardHomeView).exists()).toBe(true)
      const trigger = wrapper.find('[data-source-menu-trigger]')
      expect(trigger.exists()).toBe(true)
      expect((trigger.element as HTMLButtonElement).disabled).toBe(false)
    })

    // 未选数据源直接发送：自动展开菜单，不请求 POST /boards
    await wrapper.find('[data-composer-input]').setValue('本月各区销售额是多少？')
    await wrapper.find('[data-composer-submit]').trigger('click')
    expect(wrapper.find('[data-source-menu]').exists()).toBe(true)
    expect(submittedIds).toHaveLength(0)

    // 选择单源「销售订单库」后，+ 按钮应变为禁用状态
    await wrapper.find('[data-source-option="sr_pg_sales"]').trigger('click')
    expect(wrapper.find('[data-selected-source-chip]').text()).toContain('销售订单库')
    expect((wrapper.find('[data-source-menu-trigger]').element as HTMLButtonElement).disabled).toBe(
      true,
    )

    await wrapper.get('[data-model-select]').setValue('md_deepseek_reasoner')
    await wrapper.get('[data-reasoning-select]').setValue('high')
    // 第一次首发失败：保留原文并展示重试按钮
    await wrapper.find('[data-composer-submit]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-first-send-error]').exists()).toBe(true)
    })
    expect((wrapper.find('[data-composer-input]').element as HTMLTextAreaElement).value).toBe(
      '本月各区销售额是多少？',
    )

    // 点击重试发送：复用完全相同的 client_message_id，成功后跳转看板编辑器
    await wrapper.find('[data-retry-first-send]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('board-editor')
      expect(router.currentRoute.value.params.boardId).toBe('bd_sales_q4')
    })

    expect(submitted[0]).toMatchObject({ model_id: 'md_deepseek_reasoner', reasoning_effort: 'high' })
    expect(submittedIds).toHaveLength(2)
    expect(submittedIds[0]).toBeTruthy()
    expect(submittedIds[1]).toBe(submittedIds[0])
  })

  it('新用户没有来源时可从加号选择文件，复用上传校验，不自动提交', async () => {
    setMockUser('linxia')
    server.use(http.get('/api/v1/sources', () => HttpResponse.json({ items: [], next_cursor: null })))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    await router.isReady()
    const wrapper = mount(NewBoardHomeView, {
      attachTo: document.body,
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient }], router] },
    })
    mounted = wrapper
    await vi.waitFor(() => expect(wrapper.find('[data-empty-sources-notice]').exists()).toBe(true))
    await wrapper.get('[data-source-menu-trigger]').trigger('click')
    expect(wrapper.find('[data-pick-upload]').exists()).toBe(true)
    const input = wrapper.get('[data-landing-upload]')
    Object.defineProperty(input.element, 'files', { value: [new File([''], '空表.xlsx')] })
    await input.trigger('change')
    await vi.waitFor(() => {
      expect(document.querySelector('[data-file-client-error]')?.textContent).toContain('为空')
    })
    expect(router.currentRoute.value.name).toBe('home')
  })

  it('助手 Worker 离线时在首页展示提示但不阻塞导航', async () => {
    setMockUser('linxia')
    setMockSystemStatus({ worker: { online: false } })

    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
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
      expect(wrapper.find('[data-worker-offline-notice]').exists()).toBe(true)
    })
  })
})

it('流式增量和终态仅渲染固定 Markdown 节点，表格和代码块独立滚动', async () => {
  const view = mount(ChatMarkdown, { props: { text: '**正在', streaming: true } })
  await view.setProps({ text: '**正在核对**' })
  await vi.waitFor(() => expect(view.find('strong').text()).toBe('正在核对'))
  await view.setProps({ streaming: false, text: [
    '**完成** 和 `plan`', '', '- 第一项', '  - 子项', '', '|区域|金额|','|---|---:|','|甲|10|',
    '', '```html','<script>alert(1)</script>', '```', '', '<img src=x onerror=alert(1)>',
    '', '[危险](javascript:alert(1)) ![图片](https://example.invalid/x)',
  ].join('\n') })
  expect(view.find('strong').text()).toBe('完成')
  expect(view.find('code').text()).toBe('plan')
  expect(view.find('li li').text()).toBe('子项')
  expect(view.find('.md-scroll table tbody td').text()).toBe('甲')
  expect(view.find('pre code').text()).toContain('<script>')
  expect(view.find('img,script,a,[onerror]').exists()).toBe(false)
  view.unmount()
})

it('助手正文解析后替换编号，保留 Markdown、代码块和普通词，标签只当纯文本显示', async () => {
  const view = mount(ChatMarkdown, { props: {
    text: '**ou_region** 与 `wg_table_0`，wg_chart_1，foo_ou_region。\n\n```sql\nou_region\n```',
    labels: { ou_region: '大区', wg_table_0: '分区统计 · 明细表' },
  } })
  expect(view.get('strong').text()).toBe('大区')
  expect(view.get('p code').text()).toBe('分区统计 · 明细表')
  expect(view.get('p').text()).toContain('图表，foo_ou_region')
  expect(view.get('pre code').text()).toBe('ou_region')
  await view.setProps({ labels: { ou_region: '<img src=x>' } })
  expect(view.get('strong').text()).toBe('<img src=x>')
  expect(view.find('img').exists()).toBe(false)
  expect(view.get('p code').text()).toBe('明细表')
  view.unmount()
})
