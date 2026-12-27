/**
 * 唯一的请求入口。
 *
 * ```ts
 * const status = await call(api.GET('/api/v1/system/status'))
 * const { data, revision } = await callWithRevision(api.GET('/api/v1/boards/{board_id}/draft', …))
 * await call(api.PUT('/api/v1/…', { body, headers: ifMatch(revision) }))
 * ```
 *
 * 这里统一处理 CSRF、超时、401 和错误格式。失败时一律抛出 `ApiProblem`，
 * 调用方主动取消时抛出 `AbortError`。
 */
import createClient from 'openapi-fetch'
import type { PendingPaths } from './pending'
import { ApiProblem, clientProblem, isProblem, readProblem, toProblem } from './problem'
import type { paths } from './schema'

/** 已导出的接口优先，没有导出的用各功能补充的声明。 */
type Paths = paths & Omit<PendingPaths, keyof paths>

/** 登录会话里与请求有关的部分。 */
export interface SessionTokens {
  /** 当前账号，未登录为 `null`。 */
  user: { id: string } | null
  /** 写请求要带的令牌。未登录时也有，登录和注册同样要带。 */
  csrf_token: string
}

/** 会话接口。登录、注册、读取和退出都在这个地址上。 */
const SESSION_PATH = '/api/v1/session'

/** 默认超时。取数、保存版本、上传等更久的请求用 `withTimeout` 单独指定。 */
const DEFAULT_TIMEOUT_MS = 30_000

/**
 * 读页取数的超时。来源最多排队 30 秒，数据库来源可能执行两轮，
 * 要比代理的 100 秒略长，让代理先给出结果。
 */
export const QUERY_TIMEOUT_MS = 105_000

const READ_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

let tokens: SessionTokens | null = null
let pendingTokens: Promise<SessionTokens> | null = null
let onSignedOut: () => void = () => {}

/** 记下会话里的令牌。登录、注册、读取会话后都要调用，因为登录会更换令牌。 */
export function rememberTokens(next: SessionTokens | null): void {
  tokens = next
}

/** 登记登录失效时的处理。由会话 store 清空状态，再由路由转到登录页。 */
export function onUnauthenticated(handler: () => void): void {
  onSignedOut = handler
}

/** 读取令牌。并发的写请求共用同一次读取。 */
function loadTokens(): Promise<SessionTokens> {
  pendingTokens ??= (async () => {
    const response = await transmit(new Request(absolute(SESSION_PATH)), DEFAULT_TIMEOUT_MS)
    if (!response.ok) throw await readProblem(response)
    tokens = (await response.json()) as SessionTokens
    return tokens
  })().finally(() => {
    pendingTokens = null
  })
  return pendingTokens
}

/** 发出请求，并把超时和断网转成 `ApiProblem`。`timeoutMs` 为 0 表示不限时，用于事件流。 */
async function transmit(request: Request, timeoutMs: number): Promise<Response> {
  const signal = timeoutMs
    ? AbortSignal.any([request.signal, AbortSignal.timeout(timeoutMs)])
    : request.signal
  try {
    return await fetch(request, { signal, credentials: 'same-origin' })
  } catch (error) {
    throw toProblem(error)
  }
}

function withCsrf(request: Request, token: string): Request {
  const next = request.clone()
  next.headers.set('X-CSRF-Token', token)
  return next
}

/**
 * 发送写请求。令牌过期时后端返回 `FORBIDDEN`，与角色不允许是同一个代码，
 * 两种情况都没有执行，所以换新令牌再发一次是安全的。
 */
async function sendWrite(request: Request, timeoutMs: number): Promise<Response> {
  const before = tokens ?? (await loadTokens())
  const response = await transmit(withCsrf(request, before.csrf_token), timeoutMs)
  if (response.status !== 403 || !isProblem(await readProblem(response.clone()), 'FORBIDDEN')) {
    return response
  }
  const after = await loadTokens()
  // 期间换了账号就不能代替新账号提交
  if (after.user?.id !== before.user?.id) {
    if (after.user) throw clientProblem('SESSION_CHANGED')
    onSignedOut()
    return response
  }
  return transmit(withCsrf(request, after.csrf_token), timeoutMs)
}

async function send(request: Request, timeoutMs: number): Promise<Response> {
  const response = READ_METHODS.has(request.method)
    ? await transmit(request, timeoutMs)
    : await sendWrite(request, timeoutMs)
  if (response.ok) return response
  const problem = await readProblem(response)
  if (problem.code === 'UNAUTHENTICATED') onSignedOut()
  throw problem
}

/**
 * 指定超时，单位毫秒，0 表示不限时。
 *
 * ```ts
 * api.POST('/api/v1/…/data', { body, fetch: withTimeout(QUERY_TIMEOUT_MS) })
 * ```
 *
 * 返回的函数与浏览器的 `fetch` 用法一致，也可以直接交给事件流使用。
 */
export function withTimeout(timeoutMs: number) {
  return (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const target = input instanceof Request ? input : absolute(input)
    return send(new Request(target, init), timeoutMs)
  }
}

function absolute(url: string | URL): URL {
  return new URL(url, window.location.origin)
}

/** 类型化客户端。路径、参数和返回值都由后端导出的契约推出，结果要用 `call` 取出。 */
export const api = createClient<Paths>({
  baseUrl: window.location.origin,
  fetch: withTimeout(DEFAULT_TIMEOUT_MS),
})

/** 取出成功时的正文，失败时抛出 `ApiProblem`。 */
export async function call<T>(request: Promise<{ data?: T; response: Response }>): Promise<T> {
  return (await settle(request)).data as T
}

/** 取出正文和修订号。修订号来自 `ETag`，更新时用 `ifMatch` 带回。 */
export async function callWithRevision<T>(
  request: Promise<{ data?: T; response: Response }>,
): Promise<{ data: T; revision: string }> {
  const { data, response } = await settle(request)
  const revision = response.headers.get('ETag')
  // 没有修订号就无法安全更新，按返回格式不对处理
  if (!revision) throw clientProblem('BAD_RESPONSE', { status: response.status })
  return { data: data as T, revision }
}

async function settle<T>(request: Promise<T>): Promise<T> {
  try {
    return await request
  } catch (error) {
    throw toProblem(error)
  }
}

/** 更新可编辑资源时带回的修订号，接受 `callWithRevision` 返回的原值或数字。 */
export function ifMatch(revision: string | number): { 'If-Match': string } {
  return { 'If-Match': typeof revision === 'number' ? `"${revision}"` : revision }
}

export { ApiProblem, isProblem }
