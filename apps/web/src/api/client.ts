/** 后端 REST API 客户端封装，基于 Axios 统一处理请求配置、JSON 编解码与 FastAPI 错误提示提取。 */
import axios, { AxiosError, type Method } from 'axios'
import type {
  AgentItem,
  AgentPayload,
  ModelItem,
  ModelPayload,
  PlanRequest,
  PlanResponse,
} from '@/types/spec'

/** FastAPI Pydantic 参数校验错误条目结构。 */
interface ValidationErrorItem {
  /** 错误字段路径数组，首项通常为 body / query / path。 */
  loc: Array<string | number>
  /** 错误说明文案。 */
  msg: string
}

/** 共享 Axios 实例；不设全局短超时，避免截断后端最长 180 秒的模型请求。 */
export const httpClient = axios.create({
  baseURL: '/api',
  headers: { 'Content-Type': 'application/json' },
})

/**
 * 从 Axios 错误对象中提取面向用户的中文错误文案。
 * 兼容 FastAPI 字符串/数组两种 `detail` 格式，以及超时、断网与非 JSON 响应。
 */
function extractErrorMessage(error: unknown): string {
  if (error instanceof AxiosError) {
    if (error.code === 'ECONNABORTED') {
      return '请求超时，请稍后重试'
    }
    if (!error.response) {
      return '网络异常或服务未启动，请稍后重试'
    }
    const data = error.response.data
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail?: unknown }).detail
      // 兼容 FastAPI 参数校验返回的数组形式 detail 与业务异常的字符串 detail
      if (Array.isArray(detail)) {
        return detail
          .map((e: ValidationErrorItem) => `${e.loc.slice(1).join('.')} ${e.msg}`)
          .join(' / ')
      }
      if (typeof detail === 'string' && detail) {
        return detail
      }
    }
    return `请求失败（${error.response.status}）`
  }
  return error instanceof Error ? error.message : '请求失败'
}

httpClient.interceptors.response.use(
  (response) => response,
  (error) => Promise.reject(new Error(extractErrorMessage(error))),
)

/**
 * 发起 `/api/` 下的 JSON HTTP 请求。
 * @param path 相对于 `/api/` 的接口路径，不含前导斜杠。
 * @param method HTTP 请求方法。 @default 'GET'
 * @param body 可选请求体，传入后自动序列化为 JSON。
 * @param params 可选查询参数对象，自动编码拼接至 URL。
 * @returns 解析后的响应 JSON 数据。
 * @throws 请求失败时抛出携带服务端 `detail`（含 Pydantic 校验定位）或网络兜底文案的 Error。
 */
export async function apiRequest<T>(
  path: string,
  method: Extract<Method, 'GET' | 'POST' | 'PUT' | 'DELETE'> = 'GET',
  body?: unknown,
  params?: Record<string, string | boolean | undefined>,
): Promise<T> {
  const { data } = await httpClient.request<T>({
    url: path,
    method,
    data: body,
    params,
  })
  return data
}

/** 面向业务的后端 API 集合，与 `docs/接口契约.md` 一一对应。 */
export const api = {
  /** 获取全部智能体配置列表。 */
  listAgents: () => apiRequest<AgentItem[]>('agents'),
  /** 新建智能体配置。 */
  createAgent: (payload: AgentPayload) => apiRequest<AgentItem>('agents', 'POST', payload),
  /** 更新指定 ID 的智能体配置。 */
  updateAgent: (id: string, payload: AgentPayload) =>
    apiRequest<AgentItem>(`agents/${encodeURIComponent(id)}`, 'PUT', payload),
  /** 删除指定 ID 的智能体配置。 */
  deleteAgent: (id: string) =>
    apiRequest<{ deleted: boolean }>(`agents/${encodeURIComponent(id)}`, 'DELETE'),

  /** 获取全部模型配置列表（密钥已脱敏为 `hasApiKey`）。 */
  listModels: () => apiRequest<ModelItem[]>('models'),
  /** 新建模型配置。 */
  createModel: (payload: ModelPayload) => apiRequest<ModelItem>('models', 'POST', payload),
  /**
   * 更新指定模型配置。
   * @param keepKey 为 true 且未输入新密钥时，由后端沿用原有已保存密钥。
   */
  updateModel: (id: string, payload: ModelPayload, keepKey = false) =>
    apiRequest<ModelItem>(
      `models/${encodeURIComponent(id)}`,
      'PUT',
      payload,
      keepKey ? { keepKey: true } : undefined,
    ),
  /** 删除指定 ID 的模型配置。 */
  deleteModel: (id: string) =>
    apiRequest<{ deleted: boolean }>(`models/${encodeURIComponent(id)}`, 'DELETE'),
  /**
   * 测试模型连接与 JSON 输出能力。
   * @param savedId 复用已保存密钥时传入对应模型 ID。
   */
  testModel: (payload: ModelPayload, savedId = '') =>
    apiRequest<{ ms: number }>('models/test', 'POST', payload, savedId ? { savedId } : undefined),

  /** 提交自然语言指令与当前 PageSpec，获取规划后的新配置或澄清问题。 */
  plan: (payload: PlanRequest) => apiRequest<PlanResponse>('plan', 'POST', payload),
}
