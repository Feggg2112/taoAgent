/**
 * Tao Agent 自定义 Vercel AI SDK `ChatTransport`。
 *
 * 严格遵循《05 对话分析 · 对话事件流》与前后端解耦设计：
 * - 提交与接收分离：首发调用 `POST /api/v1/boards`（客户端生成并重试复用 `client_message_id`），
 *   续聊调用 `POST /api/v1/conversations/{id}/messages`，随后连接 `GET /api/v1/conversations/{id}/stream`；
 * - 事件流采用 `withTimeout(0)`（不限时），消费 `x-vercel-ai-ui-message-stream: v1` 的 UIMessageChunk SSE 流；
 * - 声明 `resumeStreamIsReplay = true`：服务端每次重连都从当前助手消息开头重放，
 *   由 AI SDK 7 重置该消息流态并按同一 `messageId` 原地覆盖、`data-*` 按 `id` 原地更新，保证断线重连后消息绝不重复。
 */
import type { ChatRequestOptions, ChatTransport, UIMessageChunk } from 'ai'
import { api, call, withTimeout } from '@/api/client'
import { createIdempotencyKey } from '@/api/idempotency'
import { clientProblem, isAbort, isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import { extractMessageText, type ReasoningEffort, type TaoUIMessage } from './types'

type Schemas = components['schemas']

/** 首发创建看板时的附加配置。 */
export interface FirstSendConfig {
  /** 所选单一数据源编号。 */
  sourceId: string
  /** 可选指定模型编号。 */
  modelId?: string | null
  /** 可选推理强度。 */
  reasoningEffort?: ReasoningEffort | null
}

/** 单次发送请求通过 `ChatRequestOptions.body` 透传的扩展参数。 */
export interface TaoSendBodyOptions {
  /** 本次发送的客户端幂等编号（失败重试沿用同一编号）。 */
  clientMessageId?: string
  /** 显式传入时按首发模式调用 `POST /api/v1/boards`。 */
  firstSend?: FirstSendConfig
}

/** 流解析期间的事件回调，用于驱动断线重连与错误码感知。 */
export interface StreamParseHooks {
  /** 收到流内 `error` 帧时通知上层服务端错误代码（如 `MODEL_UNAVAILABLE`）。 */
  onStreamErrorCode?: (code: string) => void
  /** 流结束时上报是否收到了终态帧（`finish` / `abort` / `error`），用于判断异常断流。 */
  onStreamClosed?: (info: { sawTerminal: boolean; sawStart: boolean }) => void
}

/** 事件流请求函数签名（与 `withTimeout(0)` 及浏览器 `fetch` 兼容）。 */
export type StreamFetchFn = typeof fetch

/** `TaoChatTransport` 初始化参数。 */
export interface TaoChatTransportOptions {
  /** 动态取得当前会话编号；首发模式下初始可为空，创建看板后由内部自动更新。 */
  getConversationId: () => string | null
  /** 首发模式创建看板与会话成功后的回调。 */
  onBoardCreated?: (created: Schemas['BoardCreated'], clientMessageId: string) => void
  /** 续聊消息被服务端受理后的回调。 */
  onMessageAccepted?: (accepted: Schemas['MessageAccepted'], clientMessageId: string) => void
  /** 流内收到 `error` 事件代码时的回调。 */
  onStreamErrorCode?: (code: string) => void
  /** 流关闭时的回调，帮助上层识别未收到终态帧的静默断线。 */
  onStreamClosed?: (info: { sawTerminal: boolean; sawStart: boolean }) => void
  /** `sendMessages` 后流返回 204（当前无进行中回复）时的回调。 */
  onStreamEmpty?: () => void
  /** 可选自定义 fetch，默认使用 `withTimeout(0)`（无超时限制并带凭证与 401 联动）。 */
  streamFetch?: StreamFetchFn
}

/** 构造已关闭的空 `UIMessageChunk` 流，用于提交成功但服务端无进行中流（204）的场景。 */
function createEmptyChunkStream(): ReadableStream<UIMessageChunk> {
  return new ReadableStream<UIMessageChunk>({
    start(controller) {
      controller.close()
    },
  })
}

/**
 * 将单条 SSE `data:` JSON 负载规范化为 AI SDK 7 可消费的 `UIMessageChunk`。
 * 兼容后端 `{"type":"error","code":"MODEL_UNAVAILABLE"}` 与标准 AI SDK `errorText` 两种错误格式。
 */
function normalizeChunk(
  raw: unknown,
  hooks?: StreamParseHooks,
): { chunk: UIMessageChunk; terminal: boolean; isStart: boolean } | null {
  if (typeof raw !== 'object' || raw === null || !('type' in raw)) return null
  const record = raw as Record<string, unknown>
  const type = record.type
  if (typeof type !== 'string') return null

  if (type === 'error') {
    const code =
      typeof record.code === 'string'
        ? record.code
        : typeof record.errorText === 'string'
          ? record.errorText
          : 'INTERNAL'
    hooks?.onStreamErrorCode?.(code)
    const errorText = typeof record.errorText === 'string' ? record.errorText : code
    return {
      chunk: { type: 'error', errorText } as UIMessageChunk,
      terminal: true,
      isStart: false,
    }
  }

  return {
    chunk: record as unknown as UIMessageChunk,
    terminal: type === 'finish' || type === 'abort',
    isStart: type === 'start',
  }
}

/**
 * 解析 Tao Agent 的 `text/event-stream`（`x-vercel-ai-ui-message-stream: v1`）字节流，
 * 输出标准 `ReadableStream<UIMessageChunk>` 供 Vercel AI SDK `AbstractChat` 消费。
 */
export function parseTaoUIMessageStream(
  body: ReadableStream<Uint8Array>,
  hooks?: StreamParseHooks,
): ReadableStream<UIMessageChunk> {
  const decoder = new TextDecoder()
  let buffer = ''
  let dataLines: string[] = []
  let sawTerminal = false
  let sawStart = false
  let closedReported = false

  function reportClosed() {
    if (closedReported) return
    closedReported = true
    hooks?.onStreamClosed?.({ sawTerminal, sawStart })
  }

  function flushEvent(controller: ReadableStreamDefaultController<UIMessageChunk>) {
    if (!dataLines.length) return
    const payload = dataLines.join('\n').trim()
    dataLines = []
    if (!payload || payload === '[DONE]') return

    let parsed: unknown
    try {
      parsed = JSON.parse(payload)
    } catch (error) {
      throw clientProblem('BAD_RESPONSE', { cause: error })
    }

    const normalized = normalizeChunk(parsed, hooks)
    if (!normalized) return
    if (normalized.isStart) sawStart = true
    if (normalized.terminal) sawTerminal = true
    controller.enqueue(normalized.chunk)
  }

  function processLine(
    rawLine: string,
    controller: ReadableStreamDefaultController<UIMessageChunk>,
  ) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    // 空行代表一条 SSE 事件结束
    if (line === '') {
      flushEvent(controller)
      return
    }
    // 忽略 `: ping` 等 SSE 注释行
    if (line.startsWith(':')) return
    if (line.startsWith('data:')) {
      const value = line.slice(5)
      dataLines.push(value.startsWith(' ') ? value.slice(1) : value)
    }
  }

  const reader = body.getReader()
  return new ReadableStream<UIMessageChunk>({
    async pull(controller) {
      try {
        const { done, value } = await reader.read()
        if (done) {
          buffer += decoder.decode()
          if (buffer.length > 0) {
            processLine(buffer, controller)
            buffer = ''
          }
          flushEvent(controller)
          reportClosed()
          controller.close()
          return
        }
        if (value) {
          buffer += decoder.decode(value, { stream: true })
          let newlineIndex = buffer.indexOf('\n')
          while (newlineIndex !== -1) {
            const line = buffer.slice(0, newlineIndex)
            buffer = buffer.slice(newlineIndex + 1)
            processLine(line, controller)
            newlineIndex = buffer.indexOf('\n')
          }
        }
      } catch (error) {
        reportClosed()
        controller.error(error)
      }
    },
    async cancel(reason) {
      reportClosed()
      await reader.cancel(reason).catch(() => {})
    },
  })
}

/**
 * 适配 Tao Agent 后端对话接口的 Vercel AI SDK `ChatTransport`。
 */
export class TaoChatTransport implements ChatTransport<TaoUIMessage> {
  /**
   * 声明服务端断线重连时会从当前助手消息开头完整重放事件，
   * 指示 AI SDK 7 在收到首个 `start` 帧时重置工作态并按 `messageId` 原地替换，避免重复消息。
   */
  readonly resumeStreamIsReplay = true

  private readonly options: TaoChatTransportOptions
  private readonly streamFetch: StreamFetchFn
  private activeConversationId: string | null = null

  constructor(options: TaoChatTransportOptions) {
    this.options = options
    this.streamFetch = options.streamFetch ?? withTimeout(0)
  }

  /** 解析本次应连接的会话编号（优先外部 getter，其次首发刚创建的编号）。 */
  private resolveConversationId(chatId?: string): string | null {
    const fromGetter = this.options.getConversationId()
    if (fromGetter) return fromGetter
    if (this.activeConversationId) return this.activeConversationId
    if (chatId && chatId !== 'draft') return chatId
    return null
  }

  /**
   * 发送用户消息并打开 SSE 事件流。
   * - 当 `body.firstSend` 存在时调用 `POST /api/v1/boards`（首发创建看板、草稿、会话与任务）；
   * - 否则调用 `POST /api/v1/conversations/{id}/messages`（续聊）；
   * - 提交完成后通过 `GET /api/v1/conversations/{id}/stream` 消费 UIMessageChunk 流。
   */
  async sendMessages(
    options: {
      trigger: 'submit-message' | 'regenerate-message'
      chatId: string
      messageId: string | undefined
      messages: TaoUIMessage[]
      abortSignal: AbortSignal | undefined
    } & ChatRequestOptions,
  ): Promise<ReadableStream<UIMessageChunk>> {
    const extraBody = (options.body ?? {}) as TaoSendBodyOptions
    const lastUserMessage = [...options.messages].reverse().find((item) => item.role === 'user')
    const text = lastUserMessage ? extractMessageText(lastUserMessage).trim() : ''
    if (!text) {
      throw clientProblem('BAD_RESPONSE')
    }

    const clientMessageId =
      extraBody.clientMessageId ?? lastUserMessage?.metadata?.clientMessageId ?? createIdempotencyKey()

    let conversationId = this.resolveConversationId(options.chatId)

    if (extraBody.firstSend) {
      const created = await call(
        api.POST('/api/v1/boards', {
          body: {
            source_id: extraBody.firstSend.sourceId,
            client_message_id: clientMessageId,
            text,
            model_id: extraBody.firstSend.modelId ?? null,
            reasoning_effort: extraBody.firstSend.reasoningEffort ?? null,
          },
          signal: options.abortSignal,
        }),
      )
      conversationId = created.conversation_id
      this.activeConversationId = conversationId
      this.options.onBoardCreated?.(created, clientMessageId)
    } else {
      if (!conversationId) {
        throw clientProblem('BAD_RESPONSE')
      }
      const accepted = await call(
        api.POST('/api/v1/conversations/{id}/messages', {
          params: { path: { id: conversationId } },
          body: {
            client_message_id: clientMessageId,
            text,
          },
          signal: options.abortSignal,
        }),
      )
      this.options.onMessageAccepted?.(accepted, clientMessageId)
    }

    const stream = await this.openConversationStream(conversationId, options.abortSignal)
    if (!stream) {
      this.options.onStreamEmpty?.()
      return createEmptyChunkStream()
    }
    return stream
  }

  /**
   * 重连当前会话的 SSE 事件流。
   * 服务端无进行中回复（204）时返回 `null`，否则返回从当前助手消息开头重放的 `UIMessageChunk` 流。
   */
  async reconnectToStream(
    options: {
      chatId: string
      abortSignal?: AbortSignal
    } & ChatRequestOptions,
  ): Promise<ReadableStream<UIMessageChunk> | null> {
    const conversationId = this.resolveConversationId(options.chatId)
    if (!conversationId) return null
    return this.openConversationStream(conversationId, options.abortSignal)
  }

  /** 以 `withTimeout(0)` 打开 `GET /api/v1/conversations/{id}/stream` 并转为 `UIMessageChunk` 流。 */
  private async openConversationStream(
    conversationId: string,
    abortSignal?: AbortSignal,
  ): Promise<ReadableStream<UIMessageChunk> | null> {
    const url = `/api/v1/conversations/${encodeURIComponent(conversationId)}/stream`
    try {
      const response = await this.streamFetch(url, {
        method: 'GET',
        headers: { Accept: 'text/event-stream' },
        signal: abortSignal,
      })
      if (response.status === 204) return null
      if (!response.body) {
        throw clientProblem('BAD_RESPONSE', { status: response.status })
      }
      return parseTaoUIMessageStream(response.body, {
        onStreamErrorCode: this.options.onStreamErrorCode,
        onStreamClosed: this.options.onStreamClosed,
      })
    } catch (error) {
      if (isAbort(error) || isProblem(error)) throw error
      throw clientProblem('NETWORK_ERROR', { cause: error })
    }
  }
}
