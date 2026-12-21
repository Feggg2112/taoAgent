/** 后端 REST API 客户端封装，基于 Axios 统一处理请求配置、JSON 编解码与 FastAPI 错误提示提取。 */
import axios, { AxiosError, type Method } from 'axios'
import type {
  DashboardSchema,
  DatasetColumnMeta,
  DatasetQueryPayload,
  DatasetQueryResponse,
  ProtocolValidationResult,
} from '@/protocol'

/** 平台登录用户信息。 */
export interface PlatformUser {
  id: string
  username: string
  displayName: string
  role: 'user' | 'admin'
  isActive: boolean
  themeAccent: 'violet' | 'blue' | 'emerald' | 'amber'
  themeAppearance: 'light' | 'dark' | 'system'
  createdAt?: string
}

/** 个人上传文件记录（与后端 `files.py` 序列化字段严格一致）。 */
export interface UploadedFileRecord {
  id: string
  name: string
  fileExt: string
  byteSize: number
  sheets: Array<{ name: string; rowCount: number; columns: DatasetColumnMeta[] }>
  status: string
  errorMessage?: string
  createdAt: string
}

/** 统一数据集记录（个人文件或管理员开放系统数据集）。 */
export interface PlatformDatasetRecord {
  id: string
  name: string
  description: string
  sourceType: 'file' | 'external'
  isSystem: boolean
  fileId: string | null
  sheetName: string
  allowedColumns: string[]
  schema: DatasetColumnMeta[]
  rowCount: number
  isActive: boolean
  createdAt: string
}

/** 平台智能体记录（内置或个人）。 */
export interface PlatformAgentRecord {
  id: string
  name: string
  description: string
  systemPrompt: string
  knowledge: string[]
  fieldAliases: Record<string, string>
  modelId: string
  tools: string[]
  defaultPageSize: number
  isBuiltin: boolean
  isActive: boolean
  createdAt: string
}

/** 看板多段对话会话记录。 */
export interface ConversationRecord {
  id: string
  dashboardId: string | null
  title: string
  agentId: string | null
  createdAt: string
  updatedAt: string
}

/** 对话消息记录。 */
export interface ConversationMessageRecord {
  id: string
  conversationId: string
  role: 'user' | 'assistant' | 'error'
  content: string
  patch?: { themeAction?: { accent?: string; appearance?: string } } | null
  appliedRevision: number | null
  createdAt: string
}

/** 发送看板对话消息的响应。 */
export interface SendMessageResponse {
  conversation: ConversationRecord
  userMessage: ConversationMessageRecord
  assistantMessage: ConversationMessageRecord
  schema: DashboardSchema | null
  clarify: string | null
  summary: string
  themeAction: {
    accent?: 'violet' | 'blue' | 'emerald' | 'amber'
    appearance?: 'light' | 'dark' | 'system'
  } | null
  revision: number | null
}

/** 外部数据源连接摘要（凭据永不回显）。 */
export interface AdminDataSourceRecord {
  id: string
  name: string
  dbType: 'postgresql' | 'mysql'
  host: string
  port: number
  databaseName: string
  username: string
  secretEnv: string
  hasSecret: boolean
  isActive: boolean
  createdAt: string
}

/** 系统模型摘要（管理员视图，密钥脱敏）。 */
export interface AdminModelRecord {
  id: string
  name: string
  baseUrl: string
  model: string
  keyEnv: string
  hasApiKey: boolean
  timeout: number
  isDefault: boolean
  isActive: boolean
  createdAt: string
}

/** 携带 HTTP 状态码与结构化 detail 的接口异常，供 409 冲突与 403 停用精确识别。 */
export class ApiHttpError extends Error {
  status: number
  detail: unknown

  constructor(message: string, status: number, detail: unknown) {
    super(message)
    this.name = 'ApiHttpError'
    this.status = status
    this.detail = detail
  }
}

/** 看板不可变发布版本摘要。 */
export interface DashboardVersionRecord {
  id: string
  dashboardId: string
  versionNumber: number
  datasetRefs: string[]
  publishedAccent: 'violet' | 'blue' | 'emerald' | 'amber'
  publishedMode: 'light' | 'dark'
  createdAt: string
}

/** 看板只读分享记录（所有者视角）。 */
export interface DashboardShareRecord {
  id: string
  dashboardId: string
  dashboardTitle: string
  versionId: string
  versionNumber: number
  publishedAccent: 'violet' | 'blue' | 'emerald' | 'amber'
  publishedMode: 'light' | 'dark'
  hasPassword: boolean
  status: 'active' | 'expired' | 'revoked'
  expiresAt: string | null
  revokedAt: string | null
  shareUrl: string
  shareToken?: string
  createdAt: string
}

/** 访客只读分享页加载响应。 */
export interface PublicSharePayload {
  requiresPassword: boolean
  dashboardTitle: string
  versionNumber: number
  publishedAccent: 'violet' | 'blue' | 'emerald' | 'amber'
  publishedMode: 'light' | 'dark'
  frozenAt?: string
  schema?: DashboardSchema
  datasetsMeta?: Record<
    string,
    {
      id: string
      name: string
      isActive: boolean
      allowedColumns: string[]
      schema: DatasetColumnMeta[]
    }
  >
}

/** 后端返回的看板元数据与草稿结构。 */
export interface DashboardRecord {
  id: string
  title: string
  protocolVersion: string
  revision: number
  publishedVersionId: string | null
  publishStatus: 'unpublished' | 'published' | 'published_with_draft'
  activeShareCount: number
  themeAccent: string
  themeAppearance: string
  createdAt: string
  updatedAt: string
  schema?: DashboardSchema
}

/** FastAPI Pydantic 参数校验错误条目结构。 */
interface ValidationErrorItem {
  /** 错误字段路径数组，首项通常为 body / query / path。 */
  loc: Array<string | number>
  /** 错误说明文案。 */
  msg: string
}

const AUTH_TOKEN_KEY = 'agent-studio:auth-token'

/** 读取本地会话 Bearer 令牌（辅助 HttpOnly Cookie 双重兼容）。 */
export function getStoredAuthToken(): string {
  try {
    return localStorage.getItem(AUTH_TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

/** 保存或清空会话令牌。 */
export function setStoredAuthToken(token: string) {
  try {
    if (token) localStorage.setItem(AUTH_TOKEN_KEY, token)
    else localStorage.removeItem(AUTH_TOKEN_KEY)
  } catch {
    // 隐私模式降级依赖 Cookie
  }
}

/** 共享 Axios 实例；不设全局短超时，避免截断后端最长 180 秒的模型请求。 */
export const httpClient = axios.create({
  baseURL: '/api',
  withCredentials: true,
  headers: { 'Content-Type': 'application/json' },
})

httpClient.interceptors.request.use((config) => {
  const token = getStoredAuthToken()
  if (token) {
    config.headers = config.headers ?? {}
    if (!config.headers.Authorization) {
      config.headers.Authorization = `Bearer ${token}`
    }
  }
  return config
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
      if (detail && typeof detail === 'object' && 'message' in detail) {
        const msg = (detail as { message?: unknown }).message
        if (typeof msg === 'string' && msg) return msg
      }
    }
    return `请求失败（${error.response.status}）`
  }
  return error instanceof Error ? error.message : '请求失败'
}

httpClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const message = extractErrorMessage(error)
    if (error instanceof AxiosError && error.response) {
      const data = error.response.data
      const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
      return Promise.reject(new ApiHttpError(message, error.response.status, detail))
    }
    return Promise.reject(new Error(message))
  },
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
  method: Extract<Method, 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'> = 'GET',
  body?: unknown,
  params?: Record<string, string | number | boolean | undefined>,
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
  /** 获取多页看板页面协议 v1.0 元数据、12 类组件注册表与标准 JSON Schema。 */
  getDashboardProtocol: () =>
    apiRequest<{
      protocolVersion: string
      gridColumns: number
      components: Array<Record<string, unknown>>
      jsonSchema: Record<string, unknown>
    }>('dashboards/protocol'),

  /** 提交看板协议至服务端按当前账号身份执行结构、语义与数据集权限复验。 */
  validateDashboard: (schema: unknown) =>
    apiRequest<ProtocolValidationResult>('dashboards/validate', 'POST', { schema }),

  /** 获取当前登录用户的全部看板列表。 */
  listDashboards: () => apiRequest<DashboardRecord[]>('dashboards'),

  /** 新建个人看板草稿。 */
  createDashboard: (payload: {
    title: string
    schema?: DashboardSchema
    themeAccent?: string
    themeAppearance?: string
  }) => apiRequest<DashboardRecord>('dashboards', 'POST', payload),

  /** 读取指定看板完整草稿与修订号。 */
  getDashboard: (id: string) => apiRequest<DashboardRecord>(`dashboards/${encodeURIComponent(id)}`),

  /** 更新本人看板草稿（携带 `expectedRevision` 防止跨窗口静默覆盖）。 */
  updateDashboard: (
    id: string,
    payload: {
      title?: string
      schema?: DashboardSchema
      expectedRevision: number
      themeAccent?: string
      themeAppearance?: string
    },
  ) => apiRequest<DashboardRecord>(`dashboards/${encodeURIComponent(id)}`, 'PUT', payload),

  /** 删除本人看板。 */
  deleteDashboard: (id: string) =>
    apiRequest<{ deleted: boolean }>(`dashboards/${encodeURIComponent(id)}`, 'DELETE'),

  /** 执行统一数据集只读查询（文件走 DuckDB，外部库走 SQLAlchemy）。 */
  queryDataset: (datasetId: string, payload: DatasetQueryPayload) =>
    apiRequest<DatasetQueryResponse>(
      `datasets/${encodeURIComponent(datasetId)}/query`,
      'POST',
      payload,
    ),

  // -------- 多用户认证与主题 --------
  register: (payload: { username: string; password: string; displayName?: string }) =>
    apiRequest<{ token: string; user: PlatformUser }>('auth/register', 'POST', payload),
  login: (payload: { username: string; password: string }) =>
    apiRequest<{ token: string; user: PlatformUser }>('auth/login', 'POST', payload),
  logout: () => apiRequest<{ ok: boolean }>('auth/logout', 'POST'),
  session: () =>
    apiRequest<{ authenticated: boolean; user: PlatformUser | null; reason: string | null }>(
      'auth/session',
    ),
  me: () => apiRequest<PlatformUser>('auth/me'),
  updateMyTheme: (payload: {
    accent: 'violet' | 'blue' | 'emerald' | 'amber'
    appearance: 'light' | 'dark' | 'system'
  }) => apiRequest<PlatformUser>('auth/me/theme', 'PUT', payload),

  // -------- 个人文件与数据集 --------
  listFiles: () => apiRequest<UploadedFileRecord[]>('files'),
  uploadFile: async (file: File) => {
    const form = new FormData()
    form.append('file', file)
    const { data } = await httpClient.post<UploadedFileRecord>('files', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return data
  },
  previewFile: (fileId: string, sheet?: string, limit = 20) =>
    apiRequest<{
      columns: string[]
      rows: Array<Array<string | number | boolean | null>>
      total: number
      page: number
      pageSize: number
    }>(`files/${encodeURIComponent(fileId)}/preview`, 'GET', undefined, { sheet, limit }),
  deleteFile: (fileId: string) =>
    apiRequest<{ deleted: boolean }>(`files/${encodeURIComponent(fileId)}`, 'DELETE'),

  listDatasets: () => apiRequest<PlatformDatasetRecord[]>('datasets'),
  createFileDataset: (payload: {
    name: string
    description?: string
    fileId: string
    sheetName?: string
  }) => apiRequest<PlatformDatasetRecord>('datasets', 'POST', payload),
  deleteDataset: (datasetId: string) =>
    apiRequest<{ deleted: boolean }>(`datasets/${encodeURIComponent(datasetId)}`, 'DELETE'),

  // -------- 多用户智能体 --------
  listPlatformAgents: () => apiRequest<PlatformAgentRecord[]>('platform/agents'),
  createPlatformAgent: (payload: {
    name: string
    description?: string
    systemPrompt?: string
    knowledge?: string[]
    fieldAliases?: Record<string, string>
    modelId?: string
    defaultPageSize?: number
  }) => apiRequest<PlatformAgentRecord>('platform/agents', 'POST', payload),
  updatePlatformAgent: (
    agentId: string,
    payload: {
      name: string
      description?: string
      systemPrompt?: string
      knowledge?: string[]
      fieldAliases?: Record<string, string>
      modelId?: string
      defaultPageSize?: number
    },
  ) =>
    apiRequest<PlatformAgentRecord>(
      `platform/agents/${encodeURIComponent(agentId)}`,
      'PUT',
      payload,
    ),
  deletePlatformAgent: (agentId: string) =>
    apiRequest<{ deleted: boolean }>(`platform/agents/${encodeURIComponent(agentId)}`, 'DELETE'),

  // -------- 看板多段对话与消息 --------
  listConversations: (dashboardId: string) =>
    apiRequest<ConversationRecord[]>(`dashboards/${encodeURIComponent(dashboardId)}/conversations`),
  createConversation: (
    dashboardId: string,
    payload?: { title?: string; agentId?: string | null },
  ) =>
    apiRequest<ConversationRecord>(
      `dashboards/${encodeURIComponent(dashboardId)}/conversations`,
      'POST',
      payload ?? {},
    ),
  renameConversation: (conversationId: string, title: string) =>
    apiRequest<ConversationRecord>(`conversations/${encodeURIComponent(conversationId)}`, 'PATCH', {
      title,
    }),
  deleteConversation: (conversationId: string) =>
    apiRequest<{ deleted: boolean }>(
      `conversations/${encodeURIComponent(conversationId)}`,
      'DELETE',
    ),
  listMessages: (conversationId: string) =>
    apiRequest<ConversationMessageRecord[]>(
      `conversations/${encodeURIComponent(conversationId)}/messages`,
    ),
  sendMessage: (
    conversationId: string,
    payload: {
      content: string
      activePageId?: string | null
      agentId?: string | null
      currentSchema?: DashboardSchema
      applyToDraft?: boolean
      expectedRevision?: number
    },
  ) =>
    apiRequest<SendMessageResponse>(
      `conversations/${encodeURIComponent(conversationId)}/messages`,
      'POST',
      payload,
    ),

  // -------- 系统管理（仅管理员） --------
  adminListUsers: () => apiRequest<PlatformUser[]>('admin/users'),
  adminUpdateUserStatus: (userId: string, isActive: boolean) =>
    apiRequest<PlatformUser>(`admin/users/${encodeURIComponent(userId)}`, 'PATCH', { isActive }),
  adminListDataSources: () => apiRequest<AdminDataSourceRecord[]>('admin/data-sources'),
  adminCreateDataSource: (payload: {
    name: string
    dbType: 'postgresql' | 'mysql'
    host: string
    port: number
    databaseName: string
    username: string
    password?: string
    secretEnv?: string
  }) => apiRequest<AdminDataSourceRecord>('admin/data-sources', 'POST', payload),
  adminTestDataSource: (sourceId: string) =>
    apiRequest<{ ok: boolean }>(`admin/data-sources/${encodeURIComponent(sourceId)}/test`, 'POST'),
  adminDeleteDataSource: (sourceId: string) =>
    apiRequest<{ deleted: boolean }>(
      `admin/data-sources/${encodeURIComponent(sourceId)}`,
      'DELETE',
    ),
  adminListSourceTables: (sourceId: string) =>
    apiRequest<string[]>(`admin/data-sources/${encodeURIComponent(sourceId)}/tables`),
  adminListSourceColumns: (sourceId: string, tableName: string) =>
    apiRequest<DatasetColumnMeta[]>(
      `admin/data-sources/${encodeURIComponent(sourceId)}/tables/${encodeURIComponent(tableName)}/columns`,
    ),
  adminListDatasets: () => apiRequest<PlatformDatasetRecord[]>('admin/datasets'),
  adminCreateDataset: (payload: {
    name: string
    description?: string
    dataSourceId: string
    tableName: string
    allowedColumns: string[]
  }) => apiRequest<PlatformDatasetRecord>('admin/datasets', 'POST', payload),
  adminDeleteDataset: (datasetId: string) =>
    apiRequest<{ deleted: boolean }>(`admin/datasets/${encodeURIComponent(datasetId)}`, 'DELETE'),
  adminListModels: () => apiRequest<AdminModelRecord[]>('admin/models'),
  adminCreateModel: (payload: {
    name: string
    baseUrl: string
    model: string
    apiKey?: string
    keyEnv?: string
    timeout?: number
    isDefault?: boolean
  }) => apiRequest<AdminModelRecord>('admin/models', 'POST', payload),
  adminDeleteModel: (modelId: string) =>
    apiRequest<{ deleted: boolean }>(`admin/models/${encodeURIComponent(modelId)}`, 'DELETE'),
  adminTestModel: (modelId: string) =>
    apiRequest<{ ms: number }>(`admin/models/${encodeURIComponent(modelId)}/test`, 'POST'),
  adminListAgents: () => apiRequest<PlatformAgentRecord[]>('admin/agents'),
  adminCreateAgent: (payload: {
    name: string
    description?: string
    systemPrompt?: string
    modelId?: string
  }) => apiRequest<PlatformAgentRecord>('admin/agents', 'POST', payload),
  adminDeleteAgent: (agentId: string) =>
    apiRequest<{ deleted: boolean }>(`admin/agents/${encodeURIComponent(agentId)}`, 'DELETE'),

  // -------- 不可变版本与只读快照分享（阶段五） --------
  listDashboardVersions: (dashboardId: string) =>
    apiRequest<DashboardVersionRecord[]>(`dashboards/${encodeURIComponent(dashboardId)}/versions`),
  publishDashboard: (
    dashboardId: string,
    payload: { accent: 'violet' | 'blue' | 'emerald' | 'amber'; resolvedMode: 'light' | 'dark' },
  ) =>
    apiRequest<{
      version: DashboardVersionRecord
      publishedVersionId: string
      publishStatus: 'published'
    }>(`dashboards/${encodeURIComponent(dashboardId)}/publish`, 'POST', payload),
  restoreDashboardVersion: (dashboardId: string, versionId: string) =>
    apiRequest<{
      id: string
      title: string
      revision: number
      publishedVersionId: string | null
      restoredFromVersion: number
      schema: DashboardSchema
    }>(
      `dashboards/${encodeURIComponent(dashboardId)}/versions/${encodeURIComponent(versionId)}/restore`,
      'POST',
    ),

  listShares: () => apiRequest<DashboardShareRecord[]>('shares'),
  createDashboardShare: (
    dashboardId: string,
    payload: { versionId?: string; password?: string; expiresInDays?: number | null },
  ) =>
    apiRequest<DashboardShareRecord>(
      `dashboards/${encodeURIComponent(dashboardId)}/shares`,
      'POST',
      payload,
    ),
  updateShare: (
    shareId: string,
    payload: {
      password?: string
      clearPassword?: boolean
      expiresInDays?: number | null
      clearExpiry?: boolean
    },
  ) => apiRequest<DashboardShareRecord>(`shares/${encodeURIComponent(shareId)}`, 'PATCH', payload),
  revokeShare: (shareId: string) =>
    apiRequest<DashboardShareRecord>(`shares/${encodeURIComponent(shareId)}/revoke`, 'POST'),
  deleteShare: (shareId: string) =>
    apiRequest<{ deleted: boolean }>(`shares/${encodeURIComponent(shareId)}`, 'DELETE'),

  // -------- 访客只读公开接口（免登录） --------
  getPublicShare: async (token: string, shareSession = '') => {
    const { data } = await httpClient.get<PublicSharePayload>(
      `public/shares/${encodeURIComponent(token)}`,
      {
        headers: shareSession ? { 'X-Share-Session': shareSession } : undefined,
      },
    )
    return data
  },
  verifyPublicSharePassword: (token: string, password: string) =>
    apiRequest<{ shareSession: string }>(
      `public/shares/${encodeURIComponent(token)}/verify`,
      'POST',
      { password },
    ),
  queryPublicShare: async (
    token: string,
    payload: DatasetQueryPayload & { datasetId: string },
    shareSession = '',
  ) => {
    const { data } = await httpClient.post<DatasetQueryResponse>(
      `public/shares/${encodeURIComponent(token)}/query`,
      payload,
      {
        headers: shareSession ? { 'X-Share-Session': shareSession } : undefined,
      },
    )
    return data
  },
}
