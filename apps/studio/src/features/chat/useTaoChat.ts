/**
 * 基于 Vercel AI SDK 7 与 `@ai-sdk/vue` 4 的业务/数据源对话状态机。
 *
 * 职责：
 * - 用 `@ai-sdk/vue` 的 `useChat` 驱动实时 `UIMessageChunk` 流消费与断线重放合并；
 * - 用 `@/api/client` 负责历史分页、追问回答、问题排除/恢复、任务取消/重试和模型设置；
 * - 维护任务和问题等派生状态，公开进展随消息原地更新，并在断线或静默断流时按任务状态自动重连且不重复消息。
 */
import { useChat } from '@ai-sdk/vue'
import { computed, getCurrentScope, onScopeDispose, ref, shallowRef, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { api, call } from '@/api/client'
import { createIdempotencyKey } from '@/api/idempotency'
import { ApiProblem, isAbort, isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import { TaoChatTransport, type StreamFetchFn } from './taoChatTransport'
import {
  chatMessageToUIMessage,
  extractLatestUsage,
  type ReasoningEffort,
  type TaoDataPart,
  type TaoUIMessage,
  type TrackedAdminRequest,
  type TrackedClarification,
  type TrackedVerification,
} from './types'

type Schemas = components['schemas']

/** 仍在后台执行中的任务状态集合。 */
const ACTIVE_TASK_STATUSES = new Set<Schemas['StreamTask']['status']>(['queued', 'running'])

/** `useTaoChat` 配置项。 */
export interface UseTaoChatOptions {
  /** 会话编号（支持响应式 Ref/Getter）。 */
  conversationId: MaybeRefOrGetter<string | null>
  /** 是否在挂载与切换会话时自动加载历史并续接进行中的流。 @default true */
  autoLoad?: boolean
  /** 断线自动重连的基础退避毫秒数（测试可调小以加速）。 @default 600 */
  reconnectDelayMs?: number
  /** 单次断线最多自动重连次数。 @default 3 */
  maxReconnectAttempts?: number
  /** 收到 `data-draft` 片段时的回调，通知画布刷新草稿。 */
  onDraftUpdated?: (draft: Schemas['StreamDraft']) => void
  /** 收到 `data-verification` 片段时的回调。 */
  onVerificationUpdated?: (verification: Schemas['StreamVerification'], executionId: string) => void
  /** 收到 `data-task` 片段时的回调。 */
  onTaskUpdated?: (payload: { taskId: string; task: Schemas['StreamTask'] }) => void
  /** 可选自定义事件流 fetch（单测注入用）。 */
  streamFetch?: StreamFetchFn
}

/** 将消息列表按 `id` 合并去重，保持原有顺序并原地覆盖同 `id` 消息。 */
function mergeMessagesById(
  existing: readonly TaoUIMessage[],
  incoming: readonly TaoUIMessage[],
  mode: 'prepend' | 'append',
): TaoUIMessage[] {
  if (mode === 'prepend') {
    const incomingIds = new Set(incoming.map((item) => item.id))
    const tail = existing.filter((item) => !incomingIds.has(item.id))
    return [...incoming, ...tail]
  }
  const result = [...existing]
  for (const item of incoming) {
    const idx = result.findIndex((msg) => msg.id === item.id)
    if (idx !== -1) result[idx] = item
    else result.push(item)
  }
  return result
}

/**
 * 封装 `@ai-sdk/vue` `useChat` 与 Tao Agent 对话业务接口的组合式函数。
 */
export function useTaoChat(options: UseTaoChatOptions) {
  const autoLoad = options.autoLoad ?? true
  const reconnectDelayMs = options.reconnectDelayMs ?? 600
  const maxReconnectAttempts = options.maxReconnectAttempts ?? 3

  const conversationIdRef = computed(() => toValue(options.conversationId))

  /** 会话元信息（含 `assistant.available`、当前模型与推理强度）。 */
  const conversation = shallowRef<Schemas['ConversationDetail'] | null>(null)
  /** 最近一条任务摘要（来自历史接口或 `data-task` 片段）。 */
  const task = shallowRef<Schemas['TaskDetail'] | null>(null)
  /** 实时任务阶段/状态快照（来自 `data-task`）。 */
  const liveTask = shallowRef<Schemas['StreamTask'] | null>(null)
  /** 当前活跃任务编号。 */
  const currentTaskId = ref<string | null>(null)
  /** 多问题跟踪清单（来自历史接口或 `data-questions`）。 */
  const questions = shallowRef<Schemas['StreamQuestionItem'][]>([])
  /** 追问列表（按 `id` 原地更新）。 */
  const clarifications = shallowRef<TrackedClarification[]>([])
  /** 等待管理员/文件所有者处理记录（按 `id` 原地更新）。 */
  const adminRequests = shallowRef<TrackedAdminRequest[]>([])
  /** 核对结论列表（按执行编号原地更新）。 */
  const verifications = shallowRef<TrackedVerification[]>([])
  /** 最近一次真实上下文用量（缺失时保持 `null`，绝不伪造）。 */
  const latestUsage = shallowRef<Schemas['StreamUsage'] | null>(null)

  /** 历史加载状态与错误。 */
  const historyLoading = ref(false)
  const historyLoadingMore = ref(false)
  const historyError = shallowRef<unknown>(null)
  /** 更早一页历史游标，为 `null` 表示已到最早。 */
  const nextCursor = ref<string | null>(null)

  /** 业务动作级状态与错误（发消息、回答追问、取消、重试、切换模型等）。 */
  const actionPending = ref(false)
  const actionError = shallowRef<unknown>(null)
  /** 最近一次流内 `error` 帧报告的错误代码。 */
  const streamErrorCode = ref<string | null>(null)
  /** 正在执行断线重连标记。 */
  const reconnecting = ref(false)

  /** 续聊幂等缓存：同一文本失败重试沿用同一个 `client_message_id`。 */
  let pendingSendRetry: { text: string; clientMessageId: string } | null = null
  /** 追问回答幂等缓存：同一追问与选项/文本失败重试沿用同一个 `client_message_id`。 */
  const clarificationRetryKeys = new Map<string, string>()

  /** 流终态跟踪与自动重连定时器。 */
  let lastStreamSawTerminal = false
  let reconnectAttempts = 0
  let reconnectTimer: ReturnType<typeof setTimeout> | undefined
  let manualStopping = false
  let disposed = false
  let loadGeneration = 0

  function clearReconnectTimer() {
    if (reconnectTimer !== undefined) {
      clearTimeout(reconnectTimer)
      reconnectTimer = undefined
    }
    reconnecting.value = false
  }

  function upsertClarification(item: TrackedClarification) {
    const next = [...clarifications.value]
    const idx = next.findIndex((entry) => entry.id === item.id)
    if (idx !== -1) next[idx] = item
    else next.push(item)
    clarifications.value = next
  }

  function upsertAdminRequest(item: TrackedAdminRequest) {
    const next = [...adminRequests.value]
    const idx = next.findIndex((entry) => entry.id === item.id)
    if (idx !== -1) next[idx] = item
    else next.push(item)
    adminRequests.value = next
  }

  function upsertVerification(item: TrackedVerification) {
    const next = [...verifications.value]
    const idx = next.findIndex((entry) => entry.id === item.id)
    if (idx !== -1) next[idx] = item
    else next.push(item)
    verifications.value = next
  }

  /** 处理 AI SDK 消费到的每一条 `data-*` 片段，统一同步派生状态与外部回调。 */
  function handleDataPart(dataPart: TaoDataPart) {
    switch (dataPart.type) {
      case 'data-task': {
        const taskId = dataPart.id ?? currentTaskId.value ?? ''
        if (taskId) currentTaskId.value = taskId
        liveTask.value = dataPart.data
        if (task.value && (!taskId || task.value.id === taskId)) {
          task.value = {
            ...task.value,
            status: dataPart.data.status,
            stage: dataPart.data.stage ?? null,
          }
        }
        options.onTaskUpdated?.({ taskId, task: dataPart.data })
        break
      }
      case 'data-questions': {
        questions.value = [...dataPart.data.items]
        break
      }
      case 'data-clarification': {
        if (dataPart.id) {
          upsertClarification({ id: dataPart.id, ...dataPart.data })
        }
        break
      }
      case 'data-admin-request': {
        if (dataPart.id) {
          upsertAdminRequest({ id: dataPart.id, ...dataPart.data })
        }
        break
      }
      case 'data-verification': {
        const executionId = dataPart.id ?? dataPart.data.plan_id
        upsertVerification({ id: executionId, ...dataPart.data })
        options.onVerificationUpdated?.(dataPart.data, executionId)
        break
      }
      case 'data-draft': {
        options.onDraftUpdated?.(dataPart.data)
        break
      }
      case 'data-usage': {
        latestUsage.value = dataPart.data
        break
      }
      case 'data-result': {
        // 结果引用由消息卡片直接按 execution_id / output_id 呈现并供点击查看依据
        break
      }
    }
  }

  const transport = new TaoChatTransport({
    getConversationId: () => conversationIdRef.value,
    streamFetch: options.streamFetch,
    onMessageAccepted: (accepted) => {
      pendingSendRetry = null
      currentTaskId.value = accepted.task_id
      streamErrorCode.value = null
      reconnectAttempts = 0
    },
    onStreamErrorCode: (code) => {
      streamErrorCode.value = code
    },
    onStreamClosed: ({ sawTerminal }) => {
      lastStreamSawTerminal = sawTerminal
    },
  })

  const chat = useChat<TaoUIMessage>(() => ({
    id: conversationIdRef.value ?? 'draft',
    transport,
    onData: (part) => {
      handleDataPart(part as TaoDataPart)
    },
    onError: (err) => {
      if (!isAbort(err)) {
        actionError.value = err
      }
    },
    onFinish: ({ isAbort: aborted, isDisconnect, isError }) => {
      if (disposed || manualStopping || aborted) return
      // 收到正常终态帧则归零重连计数
      if (!isDisconnect && !isError && lastStreamSawTerminal) {
        reconnectAttempts = 0
        clearReconnectTimer()
        return
      }
      // 网络断开或未收到 finish/abort/error 就静默结束（如 10 分钟连接上限）时核查任务状态并重连
      if (isDisconnect || (!isError && !lastStreamSawTerminal)) {
        void checkTaskAndMaybeReconnect()
      }
    },
  }))

  /** 从已加载的消息列表中提取历史 `data-admin-request` 与 `data-verification` 片段。 */
  function hydratePartsFromMessages(messages: readonly TaoUIMessage[]) {
    const reqMap = new Map<string, TrackedAdminRequest>()
    const verMap = new Map<string, TrackedVerification>()
    for (const msg of messages) {
      for (const part of msg.parts) {
        if (part.type === 'data-admin-request' && part.id) {
          reqMap.set(part.id, { id: part.id, ...part.data })
        } else if (part.type === 'data-verification') {
          const id = part.id ?? part.data.plan_id
          verMap.set(id, { id, ...part.data })
        }
      }
    }
    adminRequests.value = Array.from(reqMap.values())
    verifications.value = Array.from(verMap.values())
    latestUsage.value = extractLatestUsage(messages)
  }

  /**
   * 断线或无终态结束后的恢复流程：
   * 1. 若有 `currentTaskId`，先请求 `GET /api/v1/tasks/{id}` 确认任务是否仍在运行；
   * 2. 任务仍在运行（`queued`/`running`）则延迟后调用 `chat.resumeStream()` 重放并原地覆盖；
   * 3. 任务已结束则静默刷新历史消息同步最终状态。
   */
  async function checkTaskAndMaybeReconnect() {
    if (disposed || manualStopping || !conversationIdRef.value) return
    const taskId = currentTaskId.value
    if (taskId) {
      try {
        const latest = await call(
          api.GET('/api/v1/tasks/{id}', { params: { path: { id: taskId } } }),
        )
        task.value = latest
        liveTask.value = {
          status: latest.status,
          stage: (latest.stage as Schemas['StreamTask']['stage']) ?? null,
        }
        if (latest.error_code) streamErrorCode.value = latest.error_code
        if (!ACTIVE_TASK_STATUSES.has(latest.status)) {
          clearReconnectTimer()
          await refreshHistory(false)
          return
        }
      } catch {
        // 查询任务状态也断网时，按剩余重试次数继续尝试重连
      }
    }

    if (reconnectAttempts >= maxReconnectAttempts) {
      clearReconnectTimer()
      return
    }

    reconnectAttempts += 1
    reconnecting.value = true
    const delay = reconnectDelayMs * reconnectAttempts
    clearReconnectTimer()
    reconnecting.value = true
    reconnectTimer = setTimeout(() => {
      reconnectTimer = undefined
      if (disposed || manualStopping) return
      void resumeStreamInternal()
    }, delay)
  }

  /** 调用 AI SDK `resumeStream` 续接当前流。 */
  async function resumeStreamInternal() {
    if (disposed || !conversationIdRef.value) return
    lastStreamSawTerminal = false
    try {
      await chat.resumeStream()
    } finally {
      reconnecting.value = false
    }
  }

  /** 加载最近一页历史消息；当服务端仍有进行中任务或流式消息时自动续接 SSE 流。 */
  async function loadHistory(resumeIfActive = true) {
    const convId = conversationIdRef.value
    if (!convId) return
    const gen = ++loadGeneration
    historyLoading.value = true
    historyError.value = null
    clearReconnectTimer()

    try {
      const history = await call(
        api.GET('/api/v1/conversations/{id}/messages', {
          params: { path: { id: convId } },
        }),
      )
      if (disposed || gen !== loadGeneration) return
      applyHistorySnapshot(history, true)
      // 历史已就绪。续接可能持续整轮，不能让骨架遮住已收到的事件。
      historyLoading.value = false
      if (resumeIfActive && shouldAutoResume(history)) {
        try {
          await resumeStreamInternal()
        } catch (error) {
          // 续接失败仍保留可读的历史与已到达的进展。
          if (!disposed && gen === loadGeneration && !isAbort(error)) actionError.value = error
        }
      }
    } catch (error) {
      if (disposed || gen !== loadGeneration || isAbort(error)) return
      historyError.value = error
    } finally {
      if (gen === loadGeneration) {
        historyLoading.value = false
      }
    }
  }

  /** 静默刷新历史快照（用于任务终态同步或操作后兜底）。 */
  async function refreshHistory(resumeIfActive = false) {
    const convId = conversationIdRef.value
    if (!convId) return
    try {
      const history = await call(
        api.GET('/api/v1/conversations/{id}/messages', {
          params: { path: { id: convId } },
        }),
      )
      if (disposed || convId !== conversationIdRef.value) return
      applyHistorySnapshot(history, false)
      if (resumeIfActive && shouldAutoResume(history)) {
        await resumeStreamInternal()
      }
    } catch {
      // 静默刷新失败时不覆盖已有消息
    }
  }

  function applyHistorySnapshot(history: Schemas['MessageHistory'], replaceMessages: boolean) {
    conversation.value = history.conversation
    task.value = history.task
    currentTaskId.value = history.task?.id ?? null
    liveTask.value = history.task
      ? {
          status: history.task.status,
          stage: (history.task.stage as Schemas['StreamTask']['stage']) ?? null,
        }
      : null
    if (history.task?.error_code) {
      streamErrorCode.value = history.task.error_code
    }
    questions.value = [...history.questions]
    clarifications.value = history.clarifications.map((item) => ({ ...item }))
    nextCursor.value = history.next_cursor ?? null

    const mapped = history.items.map(chatMessageToUIMessage)
    chat.messages.value = replaceMessages
      ? mapped
      : mergeMessagesById(chat.messages.value, mapped, 'append')
    hydratePartsFromMessages(chat.messages.value)
  }

  function shouldAutoResume(history: Schemas['MessageHistory']): boolean {
    if (history.task && ACTIVE_TASK_STATUSES.has(history.task.status)) return true
    return history.items.some((item) => item.role === 'assistant' && item.status === 'streaming')
  }

  /** 加载更早一页历史消息，按消息编号去重后前置拼入列表。 */
  async function loadEarlierMessages() {
    const convId = conversationIdRef.value
    const cursor = nextCursor.value
    if (!convId || !cursor || historyLoadingMore.value) return
    historyLoadingMore.value = true
    actionError.value = null
    try {
      const page = await call(
        api.GET('/api/v1/conversations/{id}/messages', {
          params: {
            path: { id: convId },
            query: { before: cursor },
          },
        }),
      )
      if (disposed || convId !== conversationIdRef.value) return
      nextCursor.value = page.next_cursor ?? null
      const earlier = page.items.map(chatMessageToUIMessage)
      chat.messages.value = mergeMessagesById(chat.messages.value, earlier, 'prepend')
      hydratePartsFromMessages(chat.messages.value)
    } catch (error) {
      if (!isAbort(error)) actionError.value = error
    } finally {
      historyLoadingMore.value = false
    }
  }

  /**
   * 发送续聊文本消息。
   * 同一内容提交失败后再次发送会沿用同一个 `client_message_id`，防止断网重试造成重复消息。
   */
  async function sendText(rawText: string): Promise<boolean> {
    const text = rawText.trim()
    if (!text || !conversationIdRef.value) return false
    if (conversation.value && !conversation.value.assistant.available) return false

    clearReconnectTimer()
    manualStopping = false
    actionError.value = null
    streamErrorCode.value = null
    lastStreamSawTerminal = false

    const clientMessageId =
      pendingSendRetry && pendingSendRetry.text === text
        ? pendingSendRetry.clientMessageId
        : createIdempotencyKey()
    pendingSendRetry = { text, clientMessageId }

    try {
      await chat.sendMessage(
        {
          text,
          metadata: { clientMessageId, createdAt: new Date().toISOString() },
        },
        {
          body: { clientMessageId },
        },
      )
      return true
    } catch (error) {
      // 提交尚未被服务端受理时移除乐观消息，保留文本供用户用同一 client_message_id 重试
      if (pendingSendRetry !== null) {
        chat.messages.value = chat.messages.value.filter(
          (msg) => msg.metadata?.clientMessageId !== clientMessageId,
        )
      }
      if (!isAbort(error)) {
        actionError.value = error
      }
      return false
    }
  }

  /**
   * 回答追问（点选口径选项或自由填写）。
   * 成功后将服务端返回的用户消息加入列表，并调用 `resumeStream()` 消费下一段新消息 ID 的助手流。
   */
  async function answerClarification(
    clarificationId: string,
    answer: { optionId?: string | null; text?: string | null },
  ): Promise<boolean> {
    if (!conversationIdRef.value || actionPending.value) return false
    const optionId = answer.optionId ?? null
    const text = answer.text?.trim() || null
    if (!optionId && !text) return false

    const retryKey = `${clarificationId}::${optionId ?? ''}::${text ?? ''}`
    const clientMessageId = clarificationRetryKeys.get(retryKey) ?? createIdempotencyKey()
    clarificationRetryKeys.set(retryKey, clientMessageId)

    actionPending.value = true
    actionError.value = null
    streamErrorCode.value = null
    manualStopping = false

    try {
      const answered = await call(
        api.POST('/api/v1/clarifications/{id}/answer', {
          params: { path: { id: clarificationId } },
          body: {
            client_message_id: clientMessageId,
            option_id: optionId,
            text,
          },
        }),
      )
      clarificationRetryKeys.delete(retryKey)
      currentTaskId.value = answered.task_id
      const userMsg = chatMessageToUIMessage(answered.message)
      chat.messages.value = mergeMessagesById(chat.messages.value, [userMsg], 'append')
      clarifications.value = clarifications.value.map((item) =>
        item.id === clarificationId ? { ...item, status: 'answered' } : item,
      )
      // 同步已渲染消息里的同编号追问卡片状态
      chat.messages.value = chat.messages.value.map((msg) => ({
        ...msg,
        parts: msg.parts.map((part) =>
          part.type === 'data-clarification' && part.id === clarificationId
            ? { ...part, data: { ...part.data, status: 'answered' as const } }
            : part,
        ),
      }))
      await resumeStreamInternal()
      return true
    } catch (error) {
      if (!isAbort(error)) actionError.value = error
      return false
    } finally {
      actionPending.value = false
    }
  }

  /** 将某个问题标记为「本轮不处理」或恢复处理。 */
  async function toggleQuestionExcluded(questionId: string, excluded: boolean): Promise<boolean> {
    if (actionPending.value) return false
    actionPending.value = true
    actionError.value = null
    try {
      const updated = await call(
        api.PATCH('/api/v1/questions/{id}', {
          params: { path: { id: questionId } },
          body: { excluded },
        }),
      )
      questions.value = questions.value.map((item) =>
        item.id === updated.question.id ? updated.question : item,
      )
      if (updated.task_id) {
        currentTaskId.value = updated.task_id
        await resumeStreamInternal()
      }
      return true
    } catch (error) {
      if (!isAbort(error)) actionError.value = error
      return false
    } finally {
      actionPending.value = false
    }
  }

  /**
   * 取消当前任务。
   * 严格按协议先调用 `POST /api/v1/tasks/{id}/cancel` 再关闭流，因为仅断开 SSE 不会终止后台任务。
   */
  async function cancelTask(): Promise<void> {
    manualStopping = true
    clearReconnectTimer()
    actionError.value = null
    const taskId = currentTaskId.value

    if (taskId) {
      actionPending.value = true
      try {
        const cancelled = await call(
          api.POST('/api/v1/tasks/{id}/cancel', {
            params: { path: { id: taskId } },
          }),
        )
        task.value = cancelled
        liveTask.value = {
          status: cancelled.status,
          stage: (cancelled.stage as Schemas['StreamTask']['stage']) ?? null,
        }
      } catch (error) {
        // 取消与完成竞态时任务已终态，静默拉取最新快照即可
        if (isProblem(error, 'TASK_ALREADY_FINISHED')) {
          await refreshHistory(false)
        } else if (!isAbort(error)) {
          actionError.value = error
        }
      } finally {
        actionPending.value = false
      }
    }

    await chat.stop()
  }

  /** 从断点重试失败的任务，并在入队后重新打开事件流。 */
  async function retryTask(explicitTaskId?: string): Promise<boolean> {
    const taskId = explicitTaskId ?? currentTaskId.value
    if (!taskId || actionPending.value) return false

    manualStopping = false
    clearReconnectTimer()
    actionPending.value = true
    actionError.value = null
    streamErrorCode.value = null
    reconnectAttempts = 0

    try {
      const retried = await call(
        api.POST('/api/v1/tasks/{id}/retry', {
          params: { path: { id: taskId } },
        }),
      )
      task.value = retried
      currentTaskId.value = retried.id
      liveTask.value = {
        status: retried.status,
        stage: (retried.stage as Schemas['StreamTask']['stage']) ?? null,
      }
      await resumeStreamInternal()
      return true
    } catch (error) {
      if (!isAbort(error)) actionError.value = error
      return false
    } finally {
      actionPending.value = false
    }
  }

  /** 更新本会话使用的模型与推理强度（省略的项不改，传 `null` 恢复默认）。 */
  async function updateModelSettings(patch: {
    modelId?: string | null
    reasoningEffort?: ReasoningEffort | null
  }): Promise<boolean> {
    const convId = conversationIdRef.value
    if (!convId) return false
    const body: Schemas['ConversationUpdate'] = {}
    if ('modelId' in patch) body.model_id = patch.modelId
    if ('reasoningEffort' in patch) body.reasoning_effort = patch.reasoningEffort

    actionError.value = null
    try {
      const updated = await call(
        api.PATCH('/api/v1/conversations/{id}', {
          params: { path: { id: convId } },
          body,
        }),
      )
      conversation.value = updated
      return true
    } catch (error) {
      if (!isAbort(error)) actionError.value = error
      return false
    }
  }

  /** 当前是否处于流式回复或活动任务中。 */
  const isStreaming = computed(() => {
    if (chat.status.value === 'submitted' || chat.status.value === 'streaming') return true
    return liveTask.value != null && ACTIVE_TASK_STATUSES.has(liveTask.value.status)
  })

  /** 当前任务是否失败且可从断点重试。 */
  const canRetryTask = computed(() => {
    if (!currentTaskId.value) return false
    return liveTask.value?.status === 'failed' || task.value?.status === 'failed'
  })

  /** 当前错误对象（聚合动作错误、AI SDK 聊天错误与流内错误码）。 */
  const displayError = computed<unknown>(() => {
    if (actionError.value) return actionError.value
    if (chat.error.value) return chat.error.value
    if (streamErrorCode.value) {
      return new ApiProblem({
        code: streamErrorCode.value as ApiProblem['code'],
        title: '对话执行中断',
        status: 0,
        detail: `任务因 ${streamErrorCode.value} 中断，可按提示处理后重试`,
        retryable: true,
      })
    }
    return null
  })

  // 会话编号切换时重置全部局部状态并重新加载历史
  watch(
    conversationIdRef,
    (nextId, prevId) => {
      if (nextId !== prevId) {
        clearReconnectTimer()
        conversation.value = null
        task.value = null
        liveTask.value = null
        currentTaskId.value = null
        questions.value = []
        clarifications.value = []
        adminRequests.value = []
        verifications.value = []
        latestUsage.value = null
        nextCursor.value = null
        actionError.value = null
        streamErrorCode.value = null
        pendingSendRetry = null
        clarificationRetryKeys.clear()
        reconnectAttempts = 0
        manualStopping = false
      }
      if (autoLoad && nextId) {
        void loadHistory(true)
      }
    },
    { immediate: true },
  )

  if (getCurrentScope()) {
    onScopeDispose(() => {
      disposed = true
      clearReconnectTimer()
      void chat.stop()
    })
  }

  return {
    /** AI SDK 响应式消息列表。 */
    messages: chat.messages,
    /** AI SDK 流式状态（`ready` / `submitted` / `streaming` / `error`）。 */
    status: chat.status,
    /** AI SDK 底层错误引用。 */
    chatError: chat.error,
    /** 当前会话详情（含 `assistant.available`、模型与推理强度）。 */
    conversation,
    /** 最近任务详情。 */
    task,
    /** 实时任务状态与阶段。 */
    liveTask,
    /** 当前任务编号。 */
    currentTaskId,
    /** 问题清单。 */
    questions,
    /** 追问记录。 */
    clarifications,
    /** 等待管理员/文件所有者处理记录。 */
    adminRequests,
    /** 核对结论记录。 */
    verifications,
    /** 最近一次真实上下文用量。 */
    latestUsage,
    /** 是否正在首次加载历史。 */
    historyLoading,
    /** 是否正在加载更早历史。 */
    historyLoadingMore,
    /** 历史加载失败错误。 */
    historyError,
    /** 更早一页历史游标。 */
    nextCursor,
    /** 是否有进行中的交互动作（回答追问、排除问题、取消、重试）。 */
    actionPending,
    /** 合并后的可展示错误。 */
    displayError,
    /** 最近一次流内错误代码。 */
    streamErrorCode,
    /** 是否正在断线重连。 */
    reconnecting,
    /** 是否正在流式输出或有活动任务。 */
    isStreaming,
    /** 当前失败任务是否支持断点重试。 */
    canRetryTask,
    /** 暴露给外部与测试的加载历史方法。 */
    loadHistory,
    /** 加载更早一页消息。 */
    loadEarlierMessages,
    /** 发送续聊文本。 */
    sendText,
    /** 回答追问。 */
    answerClarification,
    /** 标记问题本轮不处理或恢复。 */
    toggleQuestionExcluded,
    /** 取消当前任务并停止流。 */
    cancelTask,
    /** 从断点重试失败任务。 */
    retryTask,
    /** 手动触发断线重连（调用 AI SDK `resumeStream`）。 */
    reconnect: resumeStreamInternal,
    /** 切换本会话模型与推理强度。 */
    updateModelSettings,
    /** 清除当前错误提示。 */
    clearError: () => {
      actionError.value = null
      streamErrorCode.value = null
      chat.clearError()
    },
  }
}
