/**
 * AI 模型配置预设模板、中文语义标签与后台任务轮询工具。
 *
 * 预设供应商只是在弹窗中帮助预填协议与地址的模板，提交后与自定义供应商完全一致。
 */
import { api, call } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']

/** 支持的模型供应商协议类型。 */
export type ModelProtocol = Schemas['ModelProviderDetail']['protocol']
/** 推理强度档位。 */
export type ModelEffort = Schemas['ModelProviderDetail']['default_effort']
/** 单项能力检测状态。 */
export type CheckStatus = Schemas['ModelChecks']['chat']

/** 预设供应商模板。 */
export interface ProviderPreset {
  /** 模板标识。 */
  id: string
  /** 展示名称与默认供应商名。 */
  name: string
  /** 简短说明。 */
  summary: string
  /** 通信协议。 */
  protocol: ModelProtocol
  /** 预填接口地址。 */
  baseUrl: string
  /** 推荐默认推理档位。 */
  defaultEffort: ModelEffort
}

/** 常用预设供应商清单（OpenAI / Anthropic / Gemini / DeepSeek / 通义千问 / 智谱）。 */
export const PROVIDER_PRESETS: readonly ProviderPreset[] = [
  {
    id: 'openai',
    name: 'OpenAI',
    summary: 'GPT-4.1 / o3 / o4-mini 官方接口',
    protocol: 'openai_compatible',
    baseUrl: 'https://api.openai.com/v1',
    defaultEffort: 'medium',
  },
  {
    id: 'anthropic',
    name: 'Anthropic',
    summary: 'Claude 系列原生 Messages 协议',
    protocol: 'anthropic_messages',
    baseUrl: 'https://api.anthropic.com',
    defaultEffort: 'medium',
  },
  {
    id: 'gemini',
    name: 'Google Gemini',
    summary: 'Gemini 原生接口',
    protocol: 'gemini',
    baseUrl: 'https://generativelanguage.googleapis.com',
    defaultEffort: 'medium',
  },
  {
    id: 'deepseek',
    name: 'DeepSeek',
    summary: 'DeepSeek V3 / R1 兼容接口',
    protocol: 'openai_compatible',
    baseUrl: 'https://api.deepseek.com/v1',
    defaultEffort: 'medium',
  },
  {
    id: 'qwen',
    name: '通义千问（DashScope）',
    summary: '阿里云百炼 OpenAI 兼容模式',
    protocol: 'openai_compatible',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    defaultEffort: 'off',
  },
  {
    id: 'zhipu',
    name: '智谱 GLM',
    summary: '智谱开放平台 OpenAI 兼容模式',
    protocol: 'openai_compatible',
    baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
    defaultEffort: 'off',
  },
]

/** 协议中文名称。 */
export const PROTOCOL_LABELS: Record<ModelProtocol, string> = {
  openai_compatible: 'OpenAI 兼容',
  anthropic_messages: 'Anthropic Messages',
  gemini: 'Google Gemini',
}

/** 全部可选推理档位顺序。 */
export const ALL_EFFORTS: readonly ModelEffort[] = ['off', 'low', 'medium', 'high']

/** 推理强度中文名称。 */
export const EFFORT_LABELS: Record<ModelEffort, string> = {
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
}

/** 单项能力检测状态中文文案与语义色。 */
export const CHECK_STATUS_META: Record<
  CheckStatus,
  { label: string; tone: 'ok' | 'danger' | 'neutral' }
> = {
  passed: { label: '通过', tone: 'ok' },
  failed: { label: '失败', tone: 'danger' },
  untested: { label: '未检测', tone: 'neutral' },
}

const TERMINAL_TASK_STATUSES = new Set<Schemas['TaskDetail']['status']>([
  'finished',
  'failed',
  'cancelled',
])

/**
 * 轮询后台任务（`GET /api/v1/tasks/{id}`）直到任务进入终态或超时/取消。
 * 用于拉取模型列表与模型三项能力检测等异步 Worker 任务。
 */
export async function pollTaskUntilSettled(
  taskId: string,
  options: { intervalMs?: number; maxAttempts?: number; signal?: AbortSignal } = {},
): Promise<Schemas['TaskDetail']> {
  const intervalMs = options.intervalMs ?? 800
  const maxAttempts = options.maxAttempts ?? 45

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    if (options.signal?.aborted) {
      throw new DOMException('已取消任务轮询', 'AbortError')
    }
    const detail = await call(
      api.GET('/api/v1/tasks/{id}', {
        params: { path: { id: taskId } },
        signal: options.signal,
      }),
    )
    if (TERMINAL_TASK_STATUSES.has(detail.status)) {
      return detail
    }
    if (attempt < maxAttempts - 1) {
      await waitWithSignal(intervalMs, options.signal)
    }
  }

  return call(
    api.GET('/api/v1/tasks/{id}', {
      params: { path: { id: taskId } },
      signal: options.signal,
    }),
  )
}

function waitWithSignal(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('已取消等待', 'AbortError'))
      return
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    function onAbort() {
      clearTimeout(timer)
      reject(new DOMException('已取消等待', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}
