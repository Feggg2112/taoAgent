/** 接口错误。后端统一返回 RFC 9457 格式，前端只按 `code` 判断，不匹配文字。 */

/** 《接口契约 · 错误代码》里登记的代码。 */
export type ServerErrorCode =
  | 'UNAUTHENTICATED'
  | 'LOGIN_FAILED'
  | 'ACCOUNT_DISABLED'
  | 'FORBIDDEN'
  | 'NOT_FOUND'
  | 'VALIDATION_FAILED'
  | 'IDEMPOTENCY_MISMATCH'
  | 'PRECONDITION_REQUIRED'
  | 'REVISION_CONFLICT'
  | 'STATE_CONFLICT'
  | 'ACCESS_REVOKED'
  | 'SAMPLING_NOT_ALLOWED'
  | 'SOURCE_PAUSED'
  | 'SOURCE_UNAVAILABLE'
  | 'SOURCE_BUSY'
  | 'STRUCTURE_CHANGED'
  | 'PLAN_INVALID'
  | 'CROSS_SOURCE'
  | 'CALIBER_INPUT_MISSING'
  | 'CALIBER_UNCONFIRMED'
  | 'DATA_VERSION_CHANGED'
  | 'DATA_DETACHED'
  | 'BOARD_ARCHIVED'
  | 'FILE_IN_USE'
  | 'RELATION_UNCONFIRMED'
  | 'RELATION_REJECTED'
  | 'PARAM_INVALID'
  | 'RESULT_TOO_LARGE'
  | 'QUERY_TIMEOUT'
  | 'VERIFICATION_FAILED'
  | 'VERIFICATION_INCONCLUSIVE'
  | 'VERIFICATION_INSUFFICIENT'
  | 'SAVE_BLOCKED'
  | 'TASK_ALREADY_FINISHED'
  | 'MODEL_UNAVAILABLE'
  | 'AI_SCOPE_EMPTY'
  | 'MODEL_INPUT_BLOCKED'
  | 'SHARE_ENDED'
  | 'SHARE_SETTINGS_REQUIRED'
  | 'SHARE_PAUSED'
  | 'SHARE_DETACHED'
  | 'SHARE_PASSWORD_REQUIRED'
  | 'SHARE_PASSWORD_WRONG'
  | 'SHARE_LOCKED'
  | 'HANDOVER_FAILED'
  | 'RATE_LIMITED'
  | 'INTERNAL'

/**
 * 只在浏览器里产生的代码，后端不会返回。
 * - `NETWORK_ERROR`：请求没有到达服务，或连接中断
 * - `TIMEOUT`：超过本次请求允许的时间。写请求可能已经生效
 * - `BAD_RESPONSE`：返回的不是约定格式，例如代理自己的 502 页面
 * - `SESSION_CHANGED`：同一浏览器里换了登录账号，当前页面还是上一个账号的
 */
export type ClientErrorCode = 'NETWORK_ERROR' | 'TIMEOUT' | 'BAD_RESPONSE' | 'SESSION_CHANGED'

/** 全部错误代码。 */
export type ErrorCode = ServerErrorCode | ClientErrorCode

/** 错误响应的正文。 */
export interface ProblemBody {
  /** 错误代码，唯一的判断依据。 */
  code: ErrorCode
  /** 简短标题。 */
  title: string
  /** HTTP 状态。浏览器端产生的错误为 0。 */
  status: number
  /** 用户能看懂的原因，可以直接显示。 */
  detail: string
  /** 原样重试是否可能成功。 */
  retryable: boolean
  /** 请求编号，供排查。 */
  request_id?: string | null
  /** 结构化补充信息，内容随代码而定。 */
  details?: Record<string, unknown>
}

/** 接口请求失败时抛出的唯一错误类型。 */
export class ApiProblem extends Error {
  override readonly name = 'ApiProblem'
  /** 错误代码。 */
  readonly code: ErrorCode
  /** HTTP 状态，浏览器端产生的错误为 0。 */
  readonly status: number
  /** 简短标题。 */
  readonly title: string
  /** 用户能看懂的原因，与 `message` 相同。 */
  readonly detail: string
  /** 原样重试是否可能成功。 */
  readonly retryable: boolean
  /** 结构化补充信息。 */
  readonly details: Record<string, unknown>
  /** 还要等多少秒，没有要求等待时为 `null`。 */
  readonly retryAfter: number | null
  /** 请求编号，供排查。 */
  readonly requestId: string | null

  constructor(body: ProblemBody, retryAfter: number | null = null, cause?: unknown) {
    super(body.detail, { cause })
    this.code = body.code
    this.status = body.status
    this.title = body.title
    this.detail = body.detail
    this.retryable = body.retryable
    this.details = body.details ?? {}
    this.retryAfter = retryAfter
    this.requestId = body.request_id ?? null
  }
}

/** 是否为指定代码的接口错误。 */
export function isProblem(error: unknown, ...codes: ErrorCode[]): error is ApiProblem {
  return error instanceof ApiProblem && (!codes.length || codes.includes(error.code))
}

const CLIENT_PROBLEMS: Record<ClientErrorCode, Omit<ProblemBody, 'code' | 'status'>> = {
  NETWORK_ERROR: {
    title: '网络连接失败',
    detail: '没有连上服务，请检查网络后重试',
    retryable: true,
  },
  TIMEOUT: {
    title: '等待超时',
    detail: '服务迟迟没有返回，请稍后重试',
    retryable: true,
  },
  BAD_RESPONSE: {
    title: '服务暂时不可用',
    detail: '服务返回了无法识别的内容，请稍后重试',
    retryable: true,
  },
  SESSION_CHANGED: {
    title: '登录账号已变化',
    detail: '这个浏览器已经换了登录账号，请刷新页面后再操作',
    retryable: false,
  },
}

/** 生成浏览器端的错误。 */
export function clientProblem(
  code: ClientErrorCode,
  options: { status?: number; requestId?: string | null; cause?: unknown } = {},
): ApiProblem {
  const { status = 0, requestId = null, cause } = options
  return new ApiProblem(
    { code, status, request_id: requestId, ...CLIENT_PROBLEMS[code] },
    null,
    cause,
  )
}

/** `Retry-After` 可以是秒数，也可以是日期。无法识别时返回 `null`。 */
export function parseRetryAfter(value: string | null, now = Date.now()): number | null {
  if (!value) return null
  const seconds = /^\d+$/.test(value.trim())
    ? Number(value)
    : Math.ceil((Date.parse(value) - now) / 1000)
  return Number.isFinite(seconds) ? Math.max(0, seconds) : null
}

/** 把失败的响应读成 `ApiProblem`。正文不是约定格式时返回 `BAD_RESPONSE`。 */
export async function readProblem(response: Response): Promise<ApiProblem> {
  const requestId = response.headers.get('X-Request-Id')
  const body: unknown = await response.json().catch(() => null)
  if (!isProblemBody(body)) {
    return clientProblem('BAD_RESPONSE', { status: response.status, requestId })
  }
  return new ApiProblem(
    { ...body, request_id: body.request_id ?? requestId },
    parseRetryAfter(response.headers.get('Retry-After')),
  )
}

function isProblemBody(body: unknown): body is ProblemBody {
  if (typeof body !== 'object' || body === null) return false
  const { code, detail } = body as Partial<ProblemBody>
  return typeof code === 'string' && typeof detail === 'string'
}

/**
 * 把请求过程中抛出的任何错误统一成 `ApiProblem`。
 * 调用方主动取消的（`AbortError`）原样返回，它不是失败，不应提示用户。
 */
export function toProblem(error: unknown): unknown {
  if (error instanceof ApiProblem || isAbort(error)) return error
  if (nameOf(error) === 'TimeoutError') return clientProblem('TIMEOUT', { cause: error })
  // 响应成功但正文不是 JSON
  if (error instanceof SyntaxError) return clientProblem('BAD_RESPONSE', { cause: error })
  return clientProblem('NETWORK_ERROR', { cause: error })
}

/** 是否为调用方主动取消。 */
export function isAbort(error: unknown): boolean {
  return nameOf(error) === 'AbortError'
}

function nameOf(error: unknown): string {
  return typeof error === 'object' && error !== null && 'name' in error ? String(error.name) : ''
}
