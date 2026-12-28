/**
 * 对话分析领域类型与 Vercel AI SDK 消息映射工具。
 *
 * 将后端 OpenAPI 生成的 9 种 `data-*` 片段类型绑定到 `ai` 的 `UIMessage`，
 * 并提供历史消息（`ChatMessage`）与运行时 `TaoUIMessage` 的无损转换及中文状态标签映射。
 */
import type { DataUIPart, UIMessage } from 'ai'
import type { components } from '@/api/schema'

type Schemas = components['schemas']

/** 推理强度档位。 */
export type ReasoningEffort = 'off' | 'low' | 'medium' | 'high'

/** Vercel AI SDK UIMessage 的全部 9 种 `data-*` 片段映射（使用精确对象类型以启用联合类型收窄）。 */
export type TaoUIDataTypes = {
  process: Schemas['StreamProcess']
  task: Schemas['StreamTask']
  questions: Schemas['StreamQuestions']
  clarification: Schemas['StreamClarification']
  'admin-request': Schemas['StreamAdminRequest']
  verification: Schemas['StreamVerification']
  result: Schemas['StreamResult']
  draft: Schemas['StreamDraft']
  usage: Schemas['StreamUsage']
}

/** 附加在 `TaoUIMessage` 上的业务元数据。 */
export interface TaoMessageMetadata {
  /** 消息创建时间（ISO-8601）。 */
  createdAt?: string
  /** 服务端记录的消息状态。 */
  status?: Schemas['ChatMessage']['status']
  /** 关联任务编号。 */
  taskId?: string | null
  /** 客户端幂等编号，用于续聊失败重试复用。 */
  clientMessageId?: string
}

/** 绑定 Tao Agent 全部 9 种 `data-*` 片段的强类型 AI SDK UI 消息。 */
export type TaoUIMessage = UIMessage<TaoMessageMetadata, TaoUIDataTypes>

/** `TaoUIMessage` 中的任一 `data-*` 片段类型。 */
export type TaoDataPart = DataUIPart<TaoUIDataTypes>

/** 带编号的追问记录（兼顾历史接口 `OpenClarification` 与流事件 `data-clarification`）。 */
export type TrackedClarification = Schemas['StreamClarification'] & {
  /** 追问编号。 */
  id: string
}

/** 带编号的等待处理记录（来自流或历史中的 `data-admin-request`）。 */
export type TrackedAdminRequest = Schemas['StreamAdminRequest'] & {
  /** 请求编号。 */
  id: string
}

/** 带编号的核对结论记录（来自 `data-verification`）。 */
export type TrackedVerification = Schemas['StreamVerification'] & {
  /** 执行编号（片段 `id`）。 */
  id: string
}

/**
 * 将历史消息接口返回的 `ChatMessage` 转为 AI SDK `TaoUIMessage`。
 * 保留全部 9 种 `data-*` 片段与 `id`，以便后续 SSE 重放按 `id` 原地合并。
 */
export function chatMessageToUIMessage(message: Schemas['ChatMessage']): TaoUIMessage {
  const parts: TaoUIMessage['parts'] = message.parts.map((part) => {
    if (part.type === 'text') {
      return {
        type: 'text',
        text: part.text,
        state: message.status === 'streaming' ? 'streaming' : 'done',
      }
    }
    return part
  })
  return {
    id: message.id,
    role: message.role,
    parts,
    metadata: {
      createdAt: message.created_at,
      status: message.status,
      taskId: message.task_id,
    },
  }
}

/** 从一条 `TaoUIMessage` 中提取全部纯文本内容。 */
export function extractMessageText(message: TaoUIMessage): string {
  return message.parts
    .filter((part): part is Extract<TaoUIMessage['parts'][number], { type: 'text' }> => {
      return part.type === 'text'
    })
    .map((part) => part.text)
    .join('')
}

/** 从历史或当前消息列表中提取最近一次有效的 `data-usage` 片段。 */
export function extractLatestUsage(messages: readonly TaoUIMessage[]): Schemas['StreamUsage'] | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i]
    if (!msg) continue
    for (let j = msg.parts.length - 1; j >= 0; j--) {
      const part = msg.parts[j]
      if (part?.type === 'data-usage') return part.data
    }
  }
  return null
}

/** 判断用量片段是否包含可展示的真实上下文数据（缺失时不伪造、不显示）。 */
export function hasRenderableUsage(
  usage: Schemas['StreamUsage'] | null | undefined,
): usage is Schemas['StreamUsage'] & { used_tokens: number; total_tokens: number } {
  return (
    usage != null &&
    typeof usage.used_tokens === 'number' &&
    Number.isFinite(usage.used_tokens) &&
    typeof usage.total_tokens === 'number' &&
    Number.isFinite(usage.total_tokens) &&
    usage.total_tokens > 0
  )
}

/** 推理强度档位的中文名称。 */
export const REASONING_EFFORT_LABELS: Record<ReasoningEffort, string> = {
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
}

/** 任务执行阶段的中文名称。 */
export const TASK_STAGE_LABELS: Record<NonNullable<Schemas['StreamTask']['stage']>, string> = {
  understanding: '理解问题',
  searching: '检索目录',
  clarifying: '澄清口径',
  planning: '生成计划',
  validating: '校验计划',
  executing: '执行查询',
  verifying: '独立核对',
  composing: '更新画布',
}

/** 任务状态的中文名称与语义色。 */
export const TASK_STATUS_META: Record<
  Schemas['StreamTask']['status'],
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'info' | 'primary' | 'neutral'; active: boolean }
> = {
  queued: { label: '排队中', tone: 'info', active: true },
  running: { label: '分析中', tone: 'primary', active: true },
  waiting_user: { label: '待你确认', tone: 'warn', active: false },
  waiting_admin: { label: '待处理', tone: 'warn', active: false },
  finished: { label: '已完成', tone: 'ok', active: false },
  failed: { label: '执行失败', tone: 'danger', active: false },
  cancelled: { label: '已取消', tone: 'neutral', active: false },
}

/** 问题清单状态的中文名称与语义色。 */
export const QUESTION_STATUS_META: Record<
  Schemas['StreamQuestionItem']['status'],
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'info' | 'primary' | 'neutral' }
> = {
  pending: { label: '未处理', tone: 'neutral' },
  active: { label: '处理中', tone: 'primary' },
  waiting_user: { label: '待你确认', tone: 'warn' },
  waiting_admin: { label: '待负责人处理', tone: 'warn' },
  answered: { label: '已完成', tone: 'ok' },
  excluded: { label: '本轮不处理', tone: 'neutral' },
  terminated: { label: '已终止', tone: 'danger' },
}

/** 核对结论的中文名称与语义色。 */
export const VERIFICATION_STATUS_META: Record<
  Schemas['StreamVerification']['status'],
  { label: string; tone: 'ok' | 'warn' | 'danger' }
> = {
  passed: { label: '核对通过', tone: 'ok' },
  failed: { label: '核对失败', tone: 'danger' },
  inconclusive: { label: '结果未核实', tone: 'warn' },
  insufficient: { label: '缺少核对依据', tone: 'warn' },
}

/** 管理员/所有者等待请求类型的中文名称。 */
export const ADMIN_REQUEST_KIND_LABELS: Record<Schemas['StreamAdminRequest']['kind'], string> = {
  relation: '表间关系确认',
  business_key: '业务标识核实',
  structure: '数据结构变更确认',
}

/** 管理员/所有者等待请求状态的中文名称与语义色。 */
export const ADMIN_REQUEST_STATUS_META: Record<
  Schemas['StreamAdminRequest']['status'],
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'neutral' }
> = {
  open: { label: '待处理', tone: 'warn' },
  deferred: { label: '暂缓处理', tone: 'warn' },
  resolved: { label: '已处理', tone: 'ok' },
  rejected: { label: '已拒绝', tone: 'danger' },
  withdrawn: { label: '已撤回', tone: 'neutral' },
}

/** 上下文计数仅在展示时缩写，按十进制保留至多一位小数。 */
export function formatTokenCount(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value < 0) return '—'
  const count = Math.round(value)
  if (count < 1_000) return String(count)
  const thousands = Math.round(count / 100) / 10
  if (thousands < 1_000) return `${thousands}K`
  return `${Math.round(count / 100_000) / 10}M`
}
